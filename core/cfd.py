"""CFD calistirma motoru: PID kilidi, /tmp hizli kosum, ag butcesi, checkMesh denetimi,
potentialFoam + simpleFoam iraksama bekcisi, sert zaman asimlari, MPI yedegi, disk temizligi, SHA256 onbellek.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path

from core import (ACTIVE_PROCS, LOCK_FILE, RUNS_DIR, TEMPLATE_DIR, WORK_ROOT, CFDError,
                  kill_process_group)

# ----------------------------------------------------------------------------- sabitler
QUALITY = {
    #           arka plan  yuzey   katman  Dh basina  dis akis: en kucuk  toplam hucre
    #           butcesi    seviye          hucre      boyut basina hucre  ust siniri
    "fast":   {"bg": 15000, "lv": (1, 2), "layers": False, "n_dh": 10, "n_ext": 12, "cap": 90_000},
    "medium": {"bg": 35000, "lv": (2, 3), "layers": False, "n_dh": 16, "n_ext": 20, "cap": 220_000},
    "fine":   {"bg": 75000, "lv": (3, 4), "layers": True, "n_dh": 24, "n_ext": 30, "cap": 450_000},
}
FLUIDS = {"air": {"rho": 1.2, "nu": 1.5e-5}, "water": {"rho": 998.0, "nu": 1.0e-6}}
TURB_MODELS = ("kOmegaSST", "kEpsilon", "laminar")
BASE_TIMEOUT = {"CAD": 30.0, "MESH": 180.0, "SOLVER": 300.0}
SKEW_MAX, NONORTH_MAX = 8.0, 85.0
STALL_SECONDS = 120.0
ORPHAN_AGE_S = 3600.0
FACE_KEYS = ("XMIN", "XMAX", "YMIN", "YMAX", "ZMIN", "ZMAX")


@dataclass
class RunConfig:
    source: str
    vel: float
    flow: str = "internal"
    flow_dir: str = "+x"
    fluid: str = "air"
    rho: float | None = None
    nu: float | None = None
    scale: float = 0.001
    force_scale: bool = False
    quality: str = "medium"
    turb: str = "kOmegaSST"
    iters: int = 500
    cores: int | str = "auto"
    timeout: float = 300.0
    inlet_dir: str | None = None
    outlet_dir: str | None = None
    name: str | None = None
    keep_mesh: bool = True
    param_value: str = ""
    mode: str = "run"
    force: bool = False
    extract_fluid: str = "auto"

    def resolved_rho(self) -> float:
        return float(self.rho if self.rho is not None else FLUIDS[self.fluid]["rho"])

    def resolved_nu(self) -> float:
        return float(self.nu if self.nu is not None else FLUIDS[self.fluid]["nu"])

    def stage_timeout(self, stage: str) -> float:
        """--timeout cozucu suresidir; CAD ve Mesh ayni oranda olceklenir (CAD en az 30 sn)."""
        f = max(self.timeout, 1.0) / BASE_TIMEOUT["SOLVER"]
        t = BASE_TIMEOUT[stage] * f
        return max(t, 30.0) if stage == "CAD" else t


# ----------------------------------------------------------------------------- yardimcilar
def default_cores() -> int:
    try:
        import psutil
        phys = psutil.cpu_count(logical=False) or os.cpu_count() or 1
    except Exception:  # noqa: BLE001
        phys = os.cpu_count() or 1
    return min(4, max(1, phys - 1))


def resolve_cores(c) -> int:
    if c in (None, "auto", ""):
        return default_cores()
    return max(1, int(c))


def safe_name(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", s).strip("._")
    return s[:80] or "case"


OF_BASHRC = Path("/usr/lib/openfoam/openfoam2406/etc/bashrc")


def ensure_openfoam_env() -> bool:
    """OpenFOAM ortami yuklu degilse (orn. `docker compose exec`) bashrc'yi argumansiz yukleyip
    ortam degiskenlerini bu surece aktarir. Basarida True."""
    if openfoam_available() and os.environ.get("WM_PROJECT_DIR"):
        return True
    if not OF_BASHRC.exists():
        return False
    try:
        out = subprocess.run(["bash", "-c", f'set --; source "{OF_BASHRC}" >/dev/null 2>&1; env -0'],
                             capture_output=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    for item in out.split(b"\0"):
        if b"=" in item:
            k, v = item.split(b"=", 1)
            key = k.decode(errors="replace")
            if key.startswith(("BASH_FUNC", "_")) or key in ("PWD", "SHLVL", "OLDPWD"):
                continue
            os.environ[key] = v.decode(errors="replace")
    return openfoam_available()


def openfoam_available() -> bool:
    return shutil.which("simpleFoam") is not None and shutil.which("snappyHexMesh") is not None


def _normalized_geometry_bytes(path: Path) -> bytes:
    """Onbellek imzasi icin geometri baytlari. STEP basligindaki zaman damgasi atilir."""
    h = hashlib.sha256()
    files = sorted(p for p in path.iterdir() if p.is_file()) if path.is_dir() else [path]
    for p in files:
        data = p.read_bytes()
        if p.suffix.lower() in (".step", ".stp"):
            data = b"\n".join(ln for ln in data.splitlines() if not ln.startswith(b"FILE_NAME"))
        h.update(p.name.encode() + b"\0" + data)
    return h.digest()


def run_hash(cfg: RunConfig) -> str:
    p = asdict(cfg)
    for k in ("source", "name", "keep_mesh", "param_value", "mode", "force", "cores", "timeout"):
        p.pop(k, None)
    p["rho"], p["nu"] = cfg.resolved_rho(), cfg.resolved_nu()
    if p.get("extract_fluid") == "auto":
        p.pop("extract_fluid")  # varsayilan: eski onbellek imzalari gecerli kalir
    h = hashlib.sha256(_normalized_geometry_bytes(Path(cfg.source)))
    h.update(json.dumps(p, sort_keys=True).encode())
    return h.hexdigest()[:16]


def render(text: str, values: dict) -> str:
    def rep(m):
        key = m.group(1)
        if key not in values:
            raise CFDError("SETUP", f"Sablon yer tutucusu doldurulmadi: {{{{{key}}}}}", code="TEMPLATE",
                           hint="setup_tool.py ile master_template/ klasorunu yeniden kurun.")
        return str(values[key])
    return re.sub(r"\{\{([A-Z0-9_]+)\}\}", rep, text)


def vec(v) -> str:
    return "(" + " ".join(f"{x:.9g}" for x in v) + ")"


# ----------------------------------------------------------------------------- kilit + supurucu
class RunLock:
    """/tmp/cfd_active.lock: ayni anda tek agir MPI analizi. PID + baslangic zamani ile dogrulanir."""

    def __init__(self, wait_s: float = 0.0, path: Path = LOCK_FILE):
        self.wait_s, self.path, self.owned = wait_s, Path(path), False

    @staticmethod
    def _alive(info: dict) -> bool:
        try:
            import psutil
            pid = int(info.get("pid", -1))
            if pid <= 0 or not psutil.pid_exists(pid):
                return False
            return abs(psutil.Process(pid).create_time() - float(info.get("ctime", 0))) < 2.0
        except Exception:  # noqa: BLE001
            return False

    def holder(self) -> dict | None:
        try:
            info = json.loads(self.path.read_text())
        except Exception:  # noqa: BLE001
            return None
        return info if self._alive(info) else None

    def __enter__(self):
        import psutil
        deadline = time.time() + self.wait_s
        while True:
            h = self.holder()
            if h is None or int(h["pid"]) == os.getpid():
                break
            if time.time() >= deadline:
                raise CFDError("LOCK", f"Baska bir analiz calisiyor (PID {h['pid']}, vaka '{h.get('case', '?')}').",
                               code="BUSY", hint="Bitmesini bekleyin, arayuzden durdurun veya --wait <sn> verin.")
            time.sleep(2.0)
        me = psutil.Process(os.getpid())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"pid": os.getpid(), "ctime": me.create_time(), "case": "", "t": time.time()}))
        os.replace(tmp, self.path)
        self.owned = True
        return self

    def set_case(self, case: str) -> None:
        if self.owned:
            try:
                info = json.loads(self.path.read_text())
                info["case"] = case
                self.path.write_text(json.dumps(info))
            except Exception:  # noqa: BLE001
                pass

    def __exit__(self, *exc):
        if self.owned:
            try:
                info = json.loads(self.path.read_text())
                if int(info.get("pid", -1)) == os.getpid():
                    self.path.unlink()
            except Exception:  # noqa: BLE001
                pass
        return False


def sweep_orphans(max_age_s: float = ORPHAN_AGE_S, all_dirs: bool = False) -> list[str]:
    """/tmp/cfd_work altindaki sahipsiz (1 saatten eski) yarim kosum klasorlerini siler."""
    removed = []
    if not WORK_ROOT.exists():
        return removed
    active = RunLock().holder()
    active_case = (active or {}).get("case", "")
    now = time.time()
    for d in WORK_ROOT.iterdir():
        if not d.is_dir() or (active and d.name == active_case):
            continue
        try:
            age = now - d.stat().st_mtime
        except FileNotFoundError:
            continue
        if all_dirs and not active or age > max_age_s:
            shutil.rmtree(d, ignore_errors=True)
            removed.append(d.name)
    return removed


# ----------------------------------------------------------------------------- surec calistirici
class StageRunner:
    """OpenFOAM komutlarini log'a yazarak, sert zaman asimi + takilma + iraksama bekcisiyle calistirir."""

    def __init__(self, case: Path, echo=print):
        self.case = case
        self.echo = echo
        self.current: subprocess.Popen | None = None
        self.last_reason: str | None = None

    def run(self, cmd: list[str], log_name: str, stage: str, timeout: float,
            watchdog=None, progress=None, ok_codes=(0,), raise_on_fail=True) -> tuple[int, list[str]]:
        log_path = self.case / f"log.{log_name}"
        tail: deque[str] = deque(maxlen=60)
        abort = {"reason": None}
        last_line_t = [time.time()]

        proc = subprocess.Popen(cmd, cwd=self.case, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, bufsize=1, start_new_session=True, errors="replace")
        self.current = proc
        ACTIVE_PROCS.add(proc)

        def reader():
            with open(log_path, "a", encoding="utf-8") as lf:
                for line in proc.stdout:
                    lf.write(line)
                    s = line.rstrip()
                    if s:
                        tail.append(s)
                    last_line_t[0] = time.time()
                    if watchdog and abort["reason"] is None:
                        r = watchdog(s)
                        if r:
                            abort["reason"] = r
                    if progress:
                        progress(s)

        th = threading.Thread(target=reader, daemon=True)
        th.start()
        t0 = time.time()
        reason = None
        while proc.poll() is None:
            time.sleep(0.2)
            if abort["reason"]:
                reason = abort["reason"]
            elif time.time() - t0 > timeout:
                reason = f"sert zaman asimi ({timeout:.0f} sn) asildi"
            elif time.time() - last_line_t[0] > max(STALL_SECONDS, timeout * 0.5):
                reason = f"{STALL_SECONDS:.0f}+ sn cikti yok (asili kalma)"
            if reason:
                kill_process_group(proc)
                break
        th.join(timeout=5)
        ACTIVE_PROCS.discard(proc)
        self.current = None
        lines = list(tail)
        if reason is None and abort["reason"]:
            reason = abort["reason"]
        self.last_reason = reason
        prog = cmd[4] if cmd[0] == "mpirun" else cmd[0]
        if reason:
            if raise_on_fail:
                raise CFDError(stage, f"{prog}: {reason}",
                               code="DIVERGED" if "iraksama" in reason or "NaN" in reason else "TIMEOUT",
                               last_lines=_key_lines(lines), hint=_hint_for(stage, reason))
            return -1, lines
        rc = proc.returncode
        if rc not in ok_codes and raise_on_fail:
            raise CFDError(stage, f"{prog} hata kodu {rc}", code="OF_ERROR",
                           last_lines=_key_lines(lines), hint=_hint_for(stage, " ".join(lines[-10:])))
        return rc, lines


def _key_lines(lines: list[str]) -> list[str]:
    """En kritik 3 satir: FOAM FATAL / error / exception icerenler, yoksa son 3 satir."""
    keys = [ln.strip() for ln in lines if re.search(r"FATAL|[Ee]rror|[Ee]xception|nan|Failed|cannot|Cannot", ln)]
    picked = keys[-3:] if keys else [ln.strip() for ln in lines[-3:]]
    return [p[:160] for p in picked]


def _hint_for(stage: str, text: str) -> str:
    t = text.lower()
    if "zaman asimi" in t or "asili" in t:
        return "Daha kaba kalite (--quality fast), daha az --iter veya daha buyuk --timeout deneyin."
    if "iraksama" in t or "nan" in t or "floating point" in t:
        return "Ag kalitesi dusuk olabilir: --quality fine deneyin, cikis kanalini uzatin veya hizi dusurun."
    if stage == "MESH":
        return "CAD'de cok ince bosluk/kucuk yuzey olabilir; --quality degistirin veya geometriyi sadelestirin."
    if "mpi" in t or "mpirun" in t:
        return "MPI sorunu: --cores 1 ile tekrar deneyin."
    return "Log dosyalarini (runs/<vaka>/logs) inceleyin."


# ----------------------------------------------------------------------------- ag butcesi
def plan_mesh(meta: dict, cfg: RunConfig) -> dict:
    """Arka plan hucre boyutunu hacim butcesinden, yuzey seviyesini Dh / cisim boyutundan turetir."""
    q = QUALITY[cfg.quality]
    bmin, bmax = meta["bbox_min"], meta["bbox_max"]
    ext = [bmax[i] - bmin[i] for i in range(3)]
    warnings: list[str] = []
    lmin_def, lmax_def = q["lv"]
    refine_regions: list[str] = []
    extra_geom: list[str] = []
    names = {}

    if cfg.flow == "external":
        L = max(ext)
        d = meta["flow_dir"]
        ax = max(range(3), key=lambda i: abs(d[i]))
        sgn = 1 if d[ax] > 0 else -1
        lo, hi = [], []
        for i in range(3):
            if i == ax:
                up, down = 3 * L, 8 * L
                if sgn > 0:
                    lo.append(bmin[i] - up), hi.append(bmax[i] + down)
                else:
                    lo.append(bmin[i] - down), hi.append(bmax[i] + up)
            else:
                lo.append(bmin[i] - 3 * L), hi.append(bmax[i] + 3 * L)
        size = [hi[i] - lo[i] for i in range(3)]
        vbox = size[0] * size[1] * size[2]
        d0 = (vbox / q["bg"]) ** (1 / 3)
        target = meta["char_min_m"] / q["n_ext"]
        lmax = max(lmax_def, math.ceil(math.log2(max(d0 / target, 1.0))))
        lmax = min(lmax, 7)
        lmin = max(lmin_def, lmax - 1)
        # iz bolgesi: cisimden 0.5L once, 3L sonra, yanlarda 0.6L
        wlo, whi = [], []
        for i in range(3):
            if i == ax:
                a, b = (bmin[i] - 0.5 * L, bmax[i] + 3 * L) if sgn > 0 else (bmin[i] - 3 * L, bmax[i] + 0.5 * L)
            else:
                a, b = bmin[i] - 0.6 * L, bmax[i] + 0.6 * L
            wlo.append(a), whi.append(b)
        wake_level = max(1, lmin - 1)

        def estimate(lmx, lmn, wl):
            wv = math.prod(whi[i] - wlo[i] for i in range(3))
            return 0.9 * (q["bg"] + wv / (d0 / 2 ** wl) ** 3
                          + 3 * meta["surface_area_m2"] / (d0 / 2 ** lmx) ** 2)
        while estimate(lmax, lmin, wake_level) > q["cap"] and lmax > lmax_def:
            lmax -= 1
            lmin = max(lmin_def, lmax - 1)
            wake_level = max(1, lmin - 1)
        while estimate(lmax, lmin, wake_level) > q["cap"] and wake_level > 1:
            wake_level -= 1
        extra_geom.append(f"    wakeBox\n    {{\n        type searchableBox;\n        min {vec(wlo)};\n        max {vec(whi)};\n    }}")
        refine_regions.append(f"        wakeBox\n        {{\n            mode inside;\n            levels ((1e15 {wake_level}));\n        }}")
        up_key = ("X", "Y", "Z")[ax] + ("MIN" if sgn > 0 else "MAX")
        dn_key = ("X", "Y", "Z")[ax] + ("MAX" if sgn > 0 else "MIN")
        for k in FACE_KEYS:
            names[k] = "inlet" if k == up_key else "outlet" if k == dn_key else f"tunnel_{k.lower()}"
        est = estimate(lmax, lmin, wake_level)
        resolved = d0 / 2 ** lmax
        if resolved > 1.5 * target:
            warnings.append(f"MESH_RESOLUTION: cisim yuzeyinde hucre {resolved*1e3:.2g} mm (hedef {target*1e3:.2g} mm); "
                            "Cd yalnizca goreli kiyas icin kullanilmali.")
        if cfg.quality == "fast":
            warnings.append("FAST_QUALITY: fast modda Cd/Fd yalnizca goreli kiyas icindir.")
    else:
        dh = meta.get("dh_min_m") or meta["dh_m"]
        # Butce akiskan hacmine gore: L-dirsek gibi seyrek geometride sinir kutusu cogunlukla bostur.
        vraw = max(math.prod(ext), 1e-30)
        d0 = (max(meta["volume_m3"], 1e-30) / q["bg"]) ** (1 / 3)
        d0 = max(d0, (vraw / 3.0e6) ** (1 / 3))  # blockMesh kutusu en fazla ~3M hucre (RAM korumasi)
        pad = 1.5 * d0 + 0.02 * max(ext)
        lo = [bmin[i] - pad for i in range(3)]
        hi = [bmax[i] + pad for i in range(3)]
        size = [hi[i] - lo[i] for i in range(3)]
        # Ic akista arka plan hucresi zaten Dh'ye gore boyutlanir; yuzey seviyesi Dh hedefinden turetilir
        # (kalite seviyeleri burada ust sinirdir; aksi halde ince borularda ag gereksiz yere patlar).
        target = dh / q["n_dh"]
        lmax = min(max(lmax_def - 1, 1, math.ceil(math.log2(max(d0 / target, 1.0)))), 6)
        lmin = max(0, lmax - 1)
        inner = 0  # hacim zaten arka plan hucresiyle cozuluyor; inceltme yalnizca duvar bandinda

        def estimate(lmx, inn):
            # 0.45: snappy kesilen hucreleri atar (boru/manifold olcumleriyle kalibre edildi)
            return 0.45 * (meta["volume_m3"] / (d0 / 2 ** inn) ** 3
                           + 2 * meta["surface_area_m2"] / (d0 / 2 ** lmx) ** 2)
        while estimate(lmax, inner) > q["cap"] and inner > 0:
            inner -= 1
        while estimate(lmax, inner) > q["cap"] and lmax > 1:
            lmax -= 1
            lmin = max(0, lmax - 1)
            inner = min(inner, lmin)
        if inner > 0:
            refine_regions.append(f"        {meta['surface_name']}\n        {{\n            mode inside;\n"
                                  f"            levels ((1e15 {inner}));\n        }}")
        for k in FACE_KEYS:
            names[k] = f"background_{k.lower()}"
        est = estimate(lmax, inner)
        resolved = d0 / 2 ** lmax
        if resolved > 1.5 * target:
            warnings.append(f"MESH_RESOLUTION: Dh basina ~{dh/resolved:.1f} hucre (hedef {q['n_dh']}); "
                            "daha ince kalite (--quality fine) onerilir.")

    n = [max(3, round(size[i] / d0)) for i in range(3)]
    return {"lo": lo, "hi": hi, "n": n, "d0": d0, "lmin": lmin, "lmax": lmax, "names": names,
            "refine_regions": refine_regions, "extra_geom": extra_geom, "estimate": int(est),
            "layers": q["layers"], "warnings": warnings}


# ----------------------------------------------------------------------------- vaka kurulumu
def physics_values(meta: dict, cfg: RunConfig) -> dict:
    rho, nu = cfg.resolved_rho(), cfg.resolved_nu()
    U = float(cfg.vel)
    if cfg.flow == "external":
        u_vec = [U * c for c in meta["flow_dir"]]
        intensity, mix = 0.01, 0.07 * meta["lref_m"]
        char = meta["lref_m"]
        u_init = vec(u_vec)
    else:
        u_vec = [U * c for c in meta["inlet_inward"]]
        intensity, mix = 0.05, 0.07 * meta["dh_m"]
        char = meta["dh_m"]
        u_init = "(0 0 0)"
    k = 1.5 * (U * intensity) ** 2
    cmu = 0.09
    omega = math.sqrt(k) / (cmu ** 0.25 * mix)
    eps = cmu ** 0.75 * k ** 1.5 / mix
    laminar = cfg.turb == "laminar"
    return {"U_INLET": vec(u_vec), "U_INIT": u_init, "K_INIT": f"{k:.6g}", "OMEGA_INIT": f"{omega:.6g}",
            "EPSILON_INIT": f"{eps:.6g}", "TURB_INTENSITY": intensity, "MIX_LENGTH": f"{mix:.6g}",
            "NUT_WALL": "calculated" if laminar else "nutkWallFunction", "NU": f"{nu:.6g}", "RHO": f"{rho:.6g}",
            "SIMULATION_TYPE": "laminar" if laminar else "RAS", "RAS_MODEL": "kOmegaSST" if laminar else cfg.turb,
            "reynolds": U * char / nu, "u_vec": u_vec}


def setup_case(case: Path, meta: dict, cfg: RunConfig, plan: dict, cores: int, add_layers: bool) -> dict:
    """master_template/ -> calisma klasoru; tum {{...}} alanlari doldurulur."""
    phys = physics_values(meta, cfg)
    tpl = TEMPLATE_DIR
    snip = {p.stem: p.read_text() for p in (tpl / "snippets").glob("*.tmpl")}
    patch_fo = "\n".join(render(snip["patch_functions"], {"PATCH": p})
                         for p in ([*meta["patches"]] if cfg.flow == "internal" else ["inlet", "outlet"])
                         if p.startswith(("inlet", "outlet")))
    extra = []
    if cfg.turb != "laminar":
        extra.append(snip["yplus"])
    if cfg.flow == "external":
        d = meta["flow_dir"]
        ax = max(range(3), key=lambda i: abs(d[i]))
        lift = [0, 0, 1] if ax != 2 else [0, 1, 0]
        pitch = [lift[1] * d[2] - lift[2] * d[1], lift[2] * d[0] - lift[0] * d[2], lift[0] * d[1] - lift[1] * d[0]]
        extra.append(render(snip["forcecoeffs"], {
            "RHO": phys["RHO"], "U_MAG": f"{cfg.vel:.9g}", "LREF": f"{meta['lref_m']:.9g}",
            "AREF": f"{meta['aref_m2']:.9g}", "COFR": vec(meta["body_center"]), "DRAG_DIR": vec(d),
            "LIFT_DIR": vec(lift), "PITCH_AXIS": vec(pitch)}))

    regions = [p for p in meta["patches"]]
    geom_regions = "\n".join(f"            {r} {{ name {r}; }}" for r in regions)
    surf_regions = "\n".join(
        f"                {r}\n                {{\n                    level ({plan['lmin']} {plan['lmax']});\n"
        f"                    patchInfo {{ type {'wall' if r.startswith(('wall', 'body')) else 'patch'}; }}\n"
        f"                }}" for r in regions)
    lo, hi, n = plan["lo"], plan["hi"], plan["n"]
    values = {
        "END_TIME": int(cfg.iters), "WRITE_INTERVAL": max(int(cfg.iters), 1),
        "PATCH_FUNCTIONS": patch_fo, "EXTRA_FUNCTIONS": "\n".join(extra),
        "RESIDUAL_P": "1e-4", "RESIDUAL_U": "1e-4",
        "XMIN": f"{lo[0]:.9g}", "YMIN": f"{lo[1]:.9g}", "ZMIN": f"{lo[2]:.9g}",
        "XMAX": f"{hi[0]:.9g}", "YMAX": f"{hi[1]:.9g}", "ZMAX": f"{hi[2]:.9g}",
        "NX": n[0], "NY": n[1], "NZ": n[2],
        **{f"NAME_{k}": plan["names"][k] for k in FACE_KEYS},
        "SURFACE_FILE": meta["surface_file"], "SURFACE_NAME": meta["surface_name"],
        "FEATURE_FILE": meta["surface_file"].replace(".stl", ".eMesh"), "FEATURE_LEVEL": plan["lmax"],
        "GEOMETRY_REGIONS": geom_regions, "SURFACE_REGIONS": surf_regions,
        "SURF_MIN": plan["lmin"], "SURF_MAX": plan["lmax"],
        "REFINEMENT_REGIONS": "\n".join(plan["refine_regions"]),
        "EXTRA_GEOMETRY": "\n".join(plan["extra_geom"]),
        "LOCATION_IN_MESH": vec(meta["location_in_mesh"]),
        "ADD_LAYERS": "true" if add_layers else "false",
        "MAX_LOCAL_CELLS": 2_000_000, "MAX_GLOBAL_CELLS": 4_000_000, "N_CORES": cores,
        **{k: v for k, v in phys.items() if k.isupper()},
    }
    for sub in ("0.orig", "constant", "system"):
        for src in (tpl / sub).rglob("*"):
            if src.is_dir() or src.name.startswith("."):
                continue
            dst = case / sub / src.relative_to(tpl / sub)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(render(src.read_text(), values), encoding="utf-8", newline="\n")
    (case / "case.foam").touch()
    return phys


def _reset_zero(case: Path) -> None:
    shutil.rmtree(case / "0", ignore_errors=True)
    shutil.copytree(case / "0.orig", case / "0")


# ----------------------------------------------------------------------------- denetimler
def parse_checkmesh(lines: list[str]) -> dict:
    text = "\n".join(lines)
    info = {"cells": 0, "max_skew": 0.0, "max_nonortho": 0.0, "failed": False}
    m = re.search(r"^\s*cells:\s+(\d+)", text, re.M)
    if m:
        info["cells"] = int(m.group(1))
    m = re.search(r"Max skewness = ([\d.eE+-]+)", text)
    if m:
        info["max_skew"] = float(m.group(1))
    m = re.search(r"non-orthogonality Max: ([\d.eE+-]+)", text)
    if m:
        info["max_nonortho"] = float(m.group(1))
    info["failed"] = bool(re.search(r"Failed \d+ mesh checks", text))
    info["bad"] = info["failed"] or info["max_skew"] > SKEW_MAX or info["max_nonortho"] > NONORTH_MAX \
        or info["cells"] == 0
    return info


def read_boundary(case: Path) -> dict[str, int]:
    path = case / "constant" / "polyMesh" / "boundary"
    text = path.read_text(errors="replace")
    return {m.group(1): int(m.group(2))
            for m in re.finditer(r"^\s*(\w+)\s*\{[^}]*?nFaces\s+(\d+);", text, re.M | re.S)}


def make_watchdog(u_ref: float):
    """simpleFoam satirlarini inceler; iraksama gorurse sebep dondurur (surec aninda durdurulur)."""
    u_limit = max(50.0 * abs(u_ref), 100.0)
    pat_umax = re.compile(r"max\(mag\(U\)\) = ([^\s]+)")
    pat_cont = re.compile(r"sum local = ([^\s,]+)")

    def check(line: str):
        low = line.lower()
        if ("floating point exception" in low or "sigfpe::sighandler" in low) and "trapping" not in low:
            return "iraksama: Floating point exception"
        if "residual = nan" in low or "= -nan" in low or " nan," in low:
            return "iraksama: NaN artik"
        m = pat_cont.search(line)
        if m:
            try:
                v = float(m.group(1))
                if not math.isfinite(v) or v > 1.0:
                    return f"iraksama: sureklilik hatasi {v:.3g}"
            except ValueError:
                return "iraksama: sureklilik hatasi okunamadi (NaN)"
        m = pat_umax.search(line)
        if m:
            try:
                v = float(m.group(1))
                if not math.isfinite(v) or v > u_limit:
                    return f"iraksama: max|U| = {v:.3g} m/s (> {u_limit:.0f})"
            except ValueError:
                return "iraksama: max|U| NaN"
        return None
    return check


# ----------------------------------------------------------------------------- ana akis
@dataclass
class CaseResult:
    case_dir: Path
    meta: dict
    plan: dict
    phys: dict
    mesh: dict
    solver: dict
    cores_used: int
    warnings: list[str] = field(default_factory=list)


def time_dirs(case: Path) -> list[Path]:
    out = []
    for d in case.iterdir():
        if d.is_dir():
            try:
                float(d.name)
                out.append(d)
            except ValueError:
                pass
    return sorted(out, key=lambda p: float(p.name))


def prune_time_dirs(case: Path) -> None:
    """Yalnizca 0/ ve son yakinsamis zaman klasoru kalir (%80 disk tasarrufu)."""
    tds = time_dirs(case)
    for d in tds[1:-1]:
        shutil.rmtree(d, ignore_errors=True)
    for p in case.glob("processor*"):
        shutil.rmtree(p, ignore_errors=True)


def mesh_case(case: Path, meta: dict, cfg: RunConfig, plan: dict, cores: int, runner: StageRunner,
              echo=print) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    t_mesh = cfg.stage_timeout("MESH")
    t0 = time.time()

    def remaining():
        left = t_mesh - (time.time() - t0)
        if left <= 0:
            raise CFDError("MESH", f"Ag asamasi {t_mesh:.0f} sn sert sinirini asti", code="TIMEOUT",
                           hint="--quality fast veya daha buyuk --timeout deneyin.")
        return left

    add_layers = plan["layers"]
    for attempt in (1, 2):
        for d in ("polyMesh",):
            shutil.rmtree(case / "constant" / d, ignore_errors=True)
        setup_case(case, meta, cfg, plan, cores, add_layers)
        echo(f"  [MESH] blockMesh ({plan['n'][0]}x{plan['n'][1]}x{plan['n'][2]})")
        runner.run(["blockMesh"], "blockMesh", "MESH", remaining())
        echo("  [MESH] surfaceFeatureExtract (includedAngle 150)")
        runner.run(["surfaceFeatureExtract"], "surfaceFeatureExtract", "MESH", remaining())
        echo(f"  [MESH] snappyHexMesh (yuzey seviye {plan['lmin']}-{plan['lmax']}, katman {'var' if add_layers else 'yok'})")
        runner.run(["snappyHexMesh", "-overwrite"], "snappyHexMesh", "MESH", remaining())
        _, lines = runner.run(["checkMesh", "-constant"], "checkMesh", "MESH", remaining(), ok_codes=(0, 1))
        info = parse_checkmesh((case / "log.checkMesh").read_text(errors="replace").splitlines())
        if info["bad"] and add_layers and attempt == 1:
            warnings.append("LAYERS_DROPPED: sinir tabakali ag checkMesh denetiminden gecemedi; katmansiz ag kullanildi.")
            echo("  [MESH] katmanli ag kotu -> addLayers false ile yeniden uretiliyor")
            add_layers = False
            (case / "log.snappyHexMesh").rename(case / "log.snappyHexMesh.layers")
            (case / "log.checkMesh").rename(case / "log.checkMesh.layers")
            (case / "log.blockMesh").unlink(missing_ok=True)
            (case / "log.surfaceFeatureExtract").unlink(missing_ok=True)
            continue
        break
    if info["bad"]:
        raise CFDError("MESH", f"checkMesh denetimi basarisiz (hucre {info['cells']}, skewness {info['max_skew']:.2f}, "
                       f"non-ortho {info['max_nonortho']:.1f})", code="BAD_MESH",
                       last_lines=_key_lines(lines), hint="Geometriyi sadelestirin veya farkli --quality deneyin.")
    bnd = read_boundary(case)
    for p in meta["patches"]:
        if p not in bnd or bnd[p] == 0:
            raise CFDError("MESH", f"'{p}' yamasi agda olusmadi (0 yuz).", code="PATCH_MISSING",
                           hint="Agiz cok kucuk olabilir: --quality fine deneyin veya giris/cikis yonlerini kontrol edin.")
    if cfg.flow == "internal":
        leak = sum(v for k, v in bnd.items() if k.startswith("background"))
        if leak > 0:
            raise CFDError("MESH", f"Ag sizintisi: dis kutu yuzeyleri agda kaldi ({leak} yuz).", code="MESH_LEAK",
                           hint="Geometri kapali degil veya locationInMesh hacim disinda; CAD'i kontrol edin.")
    info["patch_faces"] = bnd
    info["layers"] = add_layers
    echo(f"  [MESH] OK: {info['cells']} hucre, max skewness {info['max_skew']:.2f}, max non-ortho {info['max_nonortho']:.1f}")
    return info, warnings


def solve_case(case: Path, cfg: RunConfig, phys: dict, cores: int, runner: StageRunner,
               echo=print) -> tuple[dict, int, list[str]]:
    warnings: list[str] = []
    _reset_zero(case)
    t_solve = cfg.stage_timeout("SOLVER")
    watchdog = make_watchdog(cfg.vel)
    state = {"iter": 0, "res": {}, "converged": False, "umax": None, "history": []}
    pat_time = re.compile(r"^Time = (\d+)")
    pat_res = re.compile(r"Solving for (\w+), Initial residual = ([^\s,]+)")
    pat_umax = re.compile(r"max\(mag\(U\)\) = ([^\s]+)")
    every = max(1, cfg.iters // 10)

    def progress(line):
        m = pat_time.match(line)
        if m:
            it = int(m.group(1))
            if state["iter"] and state["res"]:
                state["history"].append((state["iter"], dict(state["res"])))
            state["iter"] = it
            if it % every == 0:
                r = state["res"]
                echo(f"  [SOLVE] iter {it:5d}  " + "  ".join(f"{k} {v:.2e}" for k, v in list(r.items())[:4]))
            return
        m = pat_res.search(line)
        if m:
            try:
                state["res"][m.group(1)] = float(m.group(2))
            except ValueError:
                pass
            return
        m = pat_umax.search(line)
        if m:
            try:
                state["umax"] = float(m.group(1))
            except ValueError:
                pass
        if "SIMPLE solution converged" in line:
            state["converged"] = True

    def par(cmd):
        return ["mpirun", "--oversubscribe", "-np", str(cores), *cmd, "-parallel"] if cores > 1 else cmd

    t0 = time.time()
    used = cores
    if cores > 1:
        rc, lines = runner.run(["decomposePar", "-force"], "decomposePar", "SOLVER", 120, raise_on_fail=False)
        if rc != 0:
            warnings.append("MPI_FALLBACK: decomposePar basarisiz; tek cekirdege dusuldu.")
            used = 1
    echo("  [SOLVE] potentialFoam (baslangic alani yumusatma)")
    rc, _ = runner.run(par(["potentialFoam"]) if used > 1 else ["potentialFoam"], "potentialFoam", "SOLVER",
                       min(120, t_solve), raise_on_fail=False)
    if rc != 0 and used > 1:
        # MPI hatasi olabilir: tek cekirdekte potentialFoam'u yeniden dene
        for p in case.glob("processor*"):
            shutil.rmtree(p, ignore_errors=True)
        warnings.append("MPI_FALLBACK: paralel potentialFoam basarisiz; tek cekirdege dusuldu.")
        used = 1
        _reset_zero(case)
        rc, _ = runner.run(["potentialFoam"], "potentialFoam.serial", "SOLVER", min(120, t_solve), raise_on_fail=False)
    if rc != 0:
        warnings.append("POTENTIAL_SKIPPED: potentialFoam basarisiz; standart baslangic alani kullanildi.")
        if used == 1:
            _reset_zero(case)
        else:
            for p in case.glob("processor*"):
                shutil.rmtree(p, ignore_errors=True)
            _reset_zero(case)
            runner.run(["decomposePar", "-force"], "decomposePar.retry", "SOLVER", 120)

    echo(f"  [SOLVE] simpleFoam ({cfg.turb}, {cfg.iters} iter, {used} cekirdek)")
    left = max(t_solve - (time.time() - t0), 10)
    rc, lines = runner.run(par(["simpleFoam"]) if used > 1 else ["simpleFoam"], "simpleFoam", "SOLVER", left,
                           watchdog=watchdog, progress=progress, raise_on_fail=False)
    if rc != 0 and used > 1 and not runner.last_reason and state["iter"] < 2:
        warnings.append("MPI_FALLBACK: paralel simpleFoam baslatilamadi; tek cekirdekte yeniden kosuldu.")
        used = 1
        for p in case.glob("processor*"):
            shutil.rmtree(p, ignore_errors=True)
        shutil.rmtree(case / "postProcessing", ignore_errors=True)
        _reset_zero(case)
        state.update({"iter": 0, "res": {}, "history": []})
        left = max(t_solve - (time.time() - t0), 10)
        (case / "log.simpleFoam").rename(case / "log.simpleFoam.mpi_failed")
        rc, lines = runner.run(["simpleFoam"], "simpleFoam", "SOLVER", left, watchdog=watchdog, progress=progress)
    elif rc != 0:
        reason = runner.last_reason
        raise CFDError("SOLVER", f"simpleFoam: {reason or 'cozucu durdu (zaman asimi / hata)'}",
                       code="DIVERGED" if reason else "SOLVER_FAIL", last_lines=_key_lines(lines),
                       hint=_hint_for("SOLVER", reason or "zaman asimi"))
    if state["res"]:
        state["history"].append((state["iter"], dict(state["res"])))
    if used > 1:
        runner.run(["reconstructPar", "-latestTime"], "reconstructPar", "SOLVER", 180)
    echo(f"  [SOLVE] OK: {state['iter']} iterasyon, {'yakinsadi' if state['converged'] else 'iter siniri'}")
    return state, used, warnings


def prepare_case(cfg: RunConfig, echo=print, lock: RunLock | None = None,
                 preview_file: str | None = None, work_suffix: str = "") -> tuple[Path, dict]:
    """Calisma klasorunu (/tmp/cfd_work/<vaka>) acar ve geometriyi izole alt surecte hazirlar."""
    from core.cad import prepare_geometry

    name = safe_name(cfg.name or Path(cfg.source).stem) + work_suffix
    case = WORK_ROOT / name
    shutil.rmtree(case, ignore_errors=True)
    case.mkdir(parents=True)
    if lock:
        lock.set_case(name)
    echo("  [CAD] geometri hazirlaniyor (izole alt surec)")
    meta = prepare_geometry(cfg.source, str(case / "constant" / "triSurface"), cfg.flow, cfg.scale,
                            cfg.force_scale, cfg.inlet_dir, cfg.outlet_dir, cfg.flow_dir,
                            timeout=cfg.stage_timeout("CAD"), extract_fluid=cfg.extract_fluid,
                            preview_file=preview_file)
    return case, meta


def run_prepared(cfg: RunConfig, case: Path, meta: dict, echo=print) -> CaseResult:
    """Hazir geometri ile ag + cozum."""
    runner = StageRunner(case, echo)
    cores = resolve_cores(cfg.cores)
    plan = plan_mesh(meta, cfg)
    mesh, mwarn = mesh_case(case, meta, cfg, plan, cores, runner, echo)
    phys = physics_values(meta, cfg)
    solver, used, swarn = solve_case(case, cfg, phys, cores, runner, echo)
    return CaseResult(case, meta, plan, phys, mesh, solver, used,
                      warnings=list(meta.get("warnings", [])) + plan["warnings"] + mwarn + swarn)


def run_case(cfg: RunConfig, echo=print, lock: RunLock | None = None) -> CaseResult:
    case, meta = prepare_case(cfg, echo, lock)
    return run_prepared(cfg, case, meta, echo)


def finalize_case(res: CaseResult, dest: Path, keep_mesh: bool) -> None:
    """Sonuclari /tmp'den runs/<vaka>'ya aktarir; ara zamanlari ve (istenirse) agi siler."""
    case = res.case_dir
    prune_time_dirs(case)
    dest.mkdir(parents=True, exist_ok=True)
    logs = dest / "logs"
    shutil.rmtree(logs, ignore_errors=True)
    logs.mkdir()
    for lf in case.glob("log.*"):
        lines = lf.read_text(errors="replace").splitlines()
        (logs / lf.name).write_text("\n".join(lines[-2000:]) + "\n", encoding="utf-8")
    shutil.rmtree(dest / "case", ignore_errors=True)
    if keep_mesh:
        tgt = dest / "case"
        tgt.mkdir()
        for item in ["0", "constant", "system", "case.foam", *[t.name for t in time_dirs(case)[-1:]]]:
            src = case / item
            if not src.exists() or (tgt / item).exists():
                continue
            if src.is_dir():
                shutil.copytree(src, tgt / item, ignore=shutil.ignore_patterns("*.eMesh", "*.obj"))
            else:
                shutil.copy2(src, tgt / item)
    shutil.rmtree(case, ignore_errors=True)


def save_failure_logs(name: str, dest: Path) -> None:
    case = WORK_ROOT / safe_name(name)
    if not case.exists():
        return
    logs = dest / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    for lf in case.glob("log.*"):
        lines = lf.read_text(errors="replace").splitlines()
        (logs / lf.name).write_text("\n".join(lines[-500:]) + "\n", encoding="utf-8")
    shutil.rmtree(case, ignore_errors=True)


def runs_dir() -> Path:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    return RUNS_DIR
