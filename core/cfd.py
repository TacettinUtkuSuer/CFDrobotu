"""CFD çalıştırma motoru: PID kilidi, /tmp hızlı koşum, ağ bütçesi, checkMesh denetimi, çözücü seçimi
(simpleFoam | pimpleFoam | rhoSimpleFoam | rhoPimpleFoam | rhoCentralFoam, MRF), ıraksama bekçisi, sert zaman
aşımları, MPI yedeği, disk temizliği, SHA256 önbellek.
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

from core import (ACTIVE_PROCS, check_stop, LOCK_FILE, RUNS_DIR, TEMPLATE_DIR, WORK_ROOT, CFDError,
                  kill_process_group)
from core import physics as PH

# ----------------------------------------------------------------------------- sabitler
QUALITY = {
    #           arka plan  yüzey   katman  Dh başına  dış akış: en küçük  toplam hücre
    #           bütçesi    seviye          hücre      boyut başına hücre  üst sınırı
    "fast":   {"bg": 15000, "lv": (1, 2), "layers": False, "n_dh": 10, "n_ext": 12, "çap": 90_000},
    "medium": {"bg": 35000, "lv": (2, 3), "layers": False, "n_dh": 16, "n_ext": 20, "çap": 220_000},
    "fine":   {"bg": 75000, "lv": (3, 4), "layers": True, "n_dh": 24, "n_ext": 30, "çap": 450_000},
}
FLUIDS = {"air": {"rho": 1.2, "nu": 1.5e-5}, "water": {"rho": 998.0, "nu": 1.0e-6}}
TURB_MODELS = ("kOmegaSST", "kEpsilon", "laminar", "inviscid")
BASE_TIMEOUT = {"CAD": 30.0, "MESH": 180.0, "SOLVER": 300.0}
SKEW_MAX, NONORTH_MAX = 8.0, 85.0
STALL_SECONDS = 120.0
CELLS_PER_CORE = 20_000      # otomatik çekirdek: bu kadar hücreye 1 MPI süreci (altı verimsiz)
MAX_AUTO_CORES = 32          # otomatik üst sınır (CFD_MAX_CORES ortam değişkeniyle ezilir)
PAR_MESH_MIN_CELLS = 60_000  # --mesh-parallel auto: bu tahminin altında seri snappy daha hızlı
ORPHAN_AGE_S = 3600.0
FACE_KEYS = ("XMIN", "XMAX", "YMIN", "YMAX", "ZMIN", "ZMAX")


@dataclass
class RunConfig:
    source: str
    vel: float | None = None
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
    simplify: str = "auto"
    simplify_size: float | None = None
    mesh_parallel: str = "auto"
    # --- faz 8: model, sınır koşulları, ısıl, zamana bağlı, dönen bölge, ağ çalışması
    model: str = "incompressible"      # incompressible | compressible | highmach | auto
    bc: str = "velocity"               # velocity | flow_rate | pressure
    flow_rate: float | None = None     # SI: m3/s (vol) veya kg/s (mass)
    flow_rate_kind: str = "vol"
    dp: float | None = None            # Pa (giriş - çıkış)
    dp_type: str = "total"             # total | static
    outlet_p: str = ""                 # "150" veya "outlet_1=200,outlet_2=0" [Pa gösterge]
    t_in: float = 293.15               # K
    p_op: float = 101325.0             # Pa mutlak (çalışma / çıkış basıncı)
    wall_t: float | None = None        # K
    wall_q: float | None = None        # W/m2 (pozitif: akışkana ısı)
    gas_mw: float | None = None
    gas_cp: float | None = None
    gas_mu: float | None = None
    gas_pr: float | None = None
    transient: bool = False
    end_time: float | None = None      # s (None: otomatik)
    max_co: float | None = None
    rot_rpm: float | None = None
    rot_axis: str | None = None
    rot_origin: str | None = None      # model birimi
    rot_radius: float | None = None    # model birimi
    rot_length: float | None = None    # model birimi
    solid: str = ""                    # eşlenik ısı: cisim katı bölge (malzeme adı | 'k=..,rho=..,cp=..')
    solid_q: float = 0.0               # katıda üretilen toplam ısı [W]
    vof: str = ""                      # iki fazlı: 'box=x0,y0,z0,x1,y1,z1[;inlet=water|air]' (interFoam)
    rot_mode: str = "mrf"              # mrf (dönen referans çerçevesi) | ami (kayan ağ, zamana bağlı)
    quasi2d: bool = False
    mesh_scale: float = 1.0
    # --- faz 9: pürüzlülük, zamanla değişen giriş, gözenekli bölge, fan eğrisi
    roughness: float | None = None     # eşdeğer kum pürüzlülüğü ks [mm]
    inlet_table: str = ""              # "t:f,..." | "puls:A,f" | "rampa:t"
    porous: str = ""                   # "box=...;d=..;f=.." | "box=...;dp=Pa@m/s,..;len=mm"
    fan_curve: str = ""                # "Q:dp,..." (L/dk : Pa)
    gravity: str = ""                  # kaldırma kuvveti: '-z' veya '0,0,-9.81' (buoyantSimple/PimpleFoam)
    wall_t_map: str = ""               # yön bazlı duvar sıcaklığı: '-x=310,+x=290' [K]
    init_from: str = ""                # başlangıç alanı: önceki vakanın son çözümü (mapFields)
    resume: bool = False               # kaldığı yerden devam: aynı ağ + son zaman klasörü (imzaya girmez)

    def resolved_rho(self) -> float:
        if self.rho is not None:
            return float(self.rho)
        if self.fluid in FLUIDS and self.model == "incompressible":
            return float(FLUIDS[self.fluid]["rho"])
        return float(PH.gas_props(self)["rho"])

    def resolved_nu(self) -> float:
        if self.nu is not None:
            return float(self.nu)
        if self.fluid in FLUIDS and self.model == "incompressible":
            return float(FLUIDS[self.fluid]["nu"])
        return float(PH.gas_props(self)["mu"]) / self.resolved_rho()

    def stage_timeout(self, stage: str) -> float:
        """--timeout çözücü süresidir; CAD ve Mesh aynı oranda ölçeklenir (CAD en az 30 sn)."""
        f = max(self.timeout, 1.0) / BASE_TIMEOUT["SOLVER"]
        t = BASE_TIMEOUT[stage] * f
        if stage == "CAD":
            # sadeleştirme kendi 40 sn bütçesini kullanır (OCC işlemleri ayrıca sert sınırlı)
            return max(t, 30.0) + (60.0 if self.simplify != "off" else 0.0)
        return t


# ----------------------------------------------------------------------------- yardımcılar
def usable_cores() -> int:
    """Fiziksel çekirdek - 1 (arayüz/işletim sistemi için bir çekirdek boş kalır), üst sınır MAX_AUTO_CORES."""
    try:
        import psutil
        phys = psutil.cpu_count(logical=False) or os.cpu_count() or 1
    except Exception:  # noqa: BLE001
        phys = os.cpu_count() or 1
    cap = MAX_AUTO_CORES
    try:
        cap = max(1, int(os.environ.get("CFD_MAX_CORES", cap)))
    except ValueError:
        pass
    return max(1, min(cap, phys - 1))


def default_cores(estimate: int | None = None) -> int:
    """Otomatik çekirdek: ağ tahminine göre (~20k hücre/çekirdek), kullanılabilir çekirdekle sınırlı."""
    n = usable_cores()
    if estimate:
        n = min(n, max(1, int(estimate) // CELLS_PER_CORE))
    return n


def resolve_cores(c, estimate: int | None = None) -> int:
    if c in (None, "auto", ""):
        return default_cores(estimate)
    return max(1, int(c))


def safe_name(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", s).strip("._")
    return s[:80] or "case"


OF_BASHRC = Path("/usr/lib/openfoam/openfoam2406/etc/bashrc")


def ensure_openfoam_env() -> bool:
    """OpenFOAM ortamı yüklü değilse (örn. `docker compose exec`) bashrc'yi argümansız yükleyip
    ortam değişkenlerini bu sürece aktarır. Başarıda True."""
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
    """Önbellek imzası için geometri baytları. STEP başlığındaki zaman damgası atılır."""
    h = hashlib.sha256()
    files = sorted(p for p in path.iterdir() if p.is_file()) if path.is_dir() else [path]
    for p in files:
        data = p.read_bytes()
        if p.suffix.lower() in (".step", ".stp"):
            data = b"\n".join(ln for ln in data.splitlines() if not ln.startswith(b"FILE_NAME"))
        h.update(p.name.encode() + b"\0" + data)
    return h.digest()


HASH_DEFAULTS = (("extract_fluid", "auto"), ("simplify", "auto"), ("simplify_size", None),
                 ("model", "incompressible"), ("bc", "velocity"), ("flow_rate", None), ("flow_rate_kind", "vol"),
                 ("dp", None), ("dp_type", "total"), ("outlet_p", ""), ("t_in", 293.15), ("p_op", 101325.0),
                 ("wall_t", None), ("wall_q", None), ("gas_mw", None), ("gas_cp", None), ("gas_mu", None),
                 ("gas_pr", None), ("transient", False), ("end_time", None), ("max_co", None), ("rot_rpm", None),
                 ("rot_axis", None), ("rot_origin", None), ("rot_radius", None), ("rot_length", None),
                 ("quasi2d", False), ("mesh_scale", 1.0), ("roughness", None), ("inlet_table", ""), ("porous", ""),
                 ("fan_curve", ""), ("init_from", ""), ("gravity", ""), ("wall_t_map", ""), ("rot_mode", "mrf"), ("vof", ""), ("solid", ""),
                 ("solid_q", 0.0))


def run_hash(cfg: RunConfig) -> str:
    p = asdict(cfg)
    for k in ("source", "name", "keep_mesh", "param_value", "mode", "force", "cores", "timeout", "resume"):
        p.pop(k, None)
    p["rho"], p["nu"] = cfg.resolved_rho(), cfg.resolved_nu()
    p.pop("mesh_parallel", None)  # yürütme ayrıntısı (çekirdek sayısı gibi)
    for k, default in HASH_DEFAULTS:
        if p.get(k) == default:
            p.pop(k)  # varsayılan: eski önbellek imzaları geçerli kalır
    h = hashlib.sha256(_normalized_geometry_bytes(Path(cfg.source)))
    h.update(json.dumps(p, sort_keys=True).encode())
    return h.hexdigest()[:16]


def render(text: str, values: dict) -> str:
    def rep(m):
        key = m.group(1)
        if key not in values:
            raise CFDError("SETUP", f"Şablon yer tutucusu doldurulmadi: {{{{{key}}}}}", code="TEMPLATE",
                           hint="setup_tool.py ile master_template/ klasörünü yeniden kurun.")
        return str(values[key])
    return re.sub(r"\{\{([A-Z0-9_]+)\}\}", rep, text)


def vec(v) -> str:
    return "(" + " ".join(f"{x:.9g}" for x in v) + ")"


# ----------------------------------------------------------------------------- kilit + süpürücü
class RunLock:
    """/tmp/cfd_active.lock: aynı anda tek ağır analiz süreci. PID + başlangıç zamani ile doğrulanır.

    Paralel optimizasyonda aynı sürecin birden çok vakası olur: hepsi "cases" listesinde tutulur ve
    sweep_orphans / clean bunların hiçbirine dokunmaz.
    """

    def __init__(self, wait_s: float = 0.0, path: Path = LOCK_FILE):
        self.wait_s, self.path, self.owned = wait_s, Path(path), False
        self._mx = threading.Lock()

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
                raise CFDError("LOCK", f"Başka bir analiz çalışıyor (PID {h['pid']}, vaka '{h.get('case', '?')}').",
                               code="BUSY", hint="Bitmesini bekleyin, arayüzden durdurun veya --wait <sn> verin.")
            time.sleep(2.0)
        me = psutil.Process(os.getpid())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"pid": os.getpid(), "ctime": me.create_time(), "case": "", "t": time.time()}))
        os.replace(tmp, self.path)
        self.owned = True
        return self

    def set_case(self, case: str) -> None:
        if not self.owned:
            return
        with self._mx:
            try:
                info = json.loads(self.path.read_text())
                info["case"] = case
                cases = [c for c in info.get("cases", []) if c != case][-63:]
                info["cases"] = cases + [case]
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(info))
                os.replace(tmp, self.path)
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


def active_cases(holder: dict | None) -> set[str]:
    """Kilit sahibinin korunan vaka adları (tekli: "case", paralel: "cases")."""
    if not holder:
        return set()
    return {c for c in [holder.get("case", ""), *holder.get("cases", [])] if c}


def sweep_orphans(max_age_s: float = ORPHAN_AGE_S, all_dirs: bool = False) -> list[str]:
    """/tmp/cfd_work altındaki sahipsiz (1 saatten eski) yarım koşum klasörlerini siler."""
    removed = []
    if not WORK_ROOT.exists():
        return removed
    active = RunLock().holder()
    protected = active_cases(active)
    now = time.time()
    for d in WORK_ROOT.iterdir():
        if not d.is_dir() or d.name in protected:
            continue
        try:
            age = now - d.stat().st_mtime
        except FileNotFoundError:
            continue
        if all_dirs and not active or age > max_age_s:
            shutil.rmtree(d, ignore_errors=True)
            removed.append(d.name)
    return removed


# ----------------------------------------------------------------------------- süreç çalıştırıcı
class StageRunner:
    """OpenFOAM komutlarini log'a yazarak, sert zaman aşımı + takılma + ıraksama bekçisiyle çalıştırır."""

    def __init__(self, case: Path, echo=print):
        self.case = case
        self.echo = echo
        self.current: subprocess.Popen | None = None
        self.last_reason: str | None = None

    def run(self, cmd: list[str], log_name: str, stage: str, timeout: float,
            watchdog=None, progress=None, ok_codes=(0,), raise_on_fail=True) -> tuple[int, list[str]]:
        check_stop()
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
                reason = f"sert zaman aşımı ({timeout:.0f} sn) aşıldı"
            elif time.time() - last_line_t[0] > max(STALL_SECONDS, timeout * 0.5):
                reason = f"{STALL_SECONDS:.0f}+ sn çıktı yok (asılı kalma)"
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
                               code="DIVERGED" if "ıraksama" in reason or "NaN" in reason else "TIMEOUT",
                               last_lines=_key_lines(lines), hint=_hint_for(stage, reason))
            return -1, lines
        rc = proc.returncode
        if rc not in ok_codes and raise_on_fail:
            raise CFDError(stage, f"{prog} hata kodu {rc}", code="OF_ERROR",
                           last_lines=_key_lines(lines), hint=_hint_for(stage, " ".join(lines[-10:])))
        return rc, lines


def _key_lines(lines: list[str]) -> list[str]:
    """En kritik 3 satır: FOAM FATAL / error / exception içerenler, yoksa son 3 satır."""
    keys = [ln.strip() for ln in lines if re.search(r"FATAL|[Ee]rror|[Ee]xception|nan|Failed|cannot|Cannot", ln)]
    picked = keys[-3:] if keys else [ln.strip() for ln in lines[-3:]]
    return [p[:160] for p in picked]


def _hint_for(stage: str, text: str) -> str:
    t = text.lower()
    if "zaman aşımı" in t or "asılı" in t:
        return "Daha kaba kalite (--quality fast), daha az --iter veya daha büyük --timeout deneyin."
    if "ıraksama" in t or "nan" in t or "floating point" in t:
        return "Ağ kalitesi düşük olabilir: --quality fine deneyin, çıkış kanalini uzatin veya hızı düşürün."
    if stage == "MESH":
        return "CAD'de çok ince boşluk/küçük yüzey olabilir; --quality değiştirin veya geometriyi sadeleştirin."
    if "mpi" in t or "mpirun" in t:
        return "MPI sorunu: --cores 1 ile tekrar deneyin."
    return "Log dosyalarını (runs/<vaka>/logs) inceleyin."


# ----------------------------------------------------------------------------- ağ bütçesi
def plan_mesh(meta: dict, cfg: RunConfig) -> dict:
    """Arka plan hücre boyutunu hacim bütçesinden, yüzey seviyesini Dh / cisim boyutundan türetir."""
    q = QUALITY[cfg.quality]
    bmin, bmax = meta["bbox_min"], meta["bbox_max"]
    ext = [bmax[i] - bmin[i] for i in range(3)]
    warnings: list[str] = []
    lmin_def, lmax_def = q["lv"]
    refine_regions: list[str] = []
    extra_geom: list[str] = []
    names = {}

    aref, lref, st_len = meta.get("aref_m2"), meta.get("lref_m"), None
    if cfg.flow == "external":
        L = max(ext)
        d = meta["flow_dir"]
        ax = max(range(3), key=lambda i: abs(d[i]))
        sgn = 1 if d[ax] > 0 else -1
        cross = [i for i in range(3) if i != ax]
        lift_ax = 2 if ax != 2 else 1
        st_len = ext[lift_ax]  # Strouhal boyu: kaldırma yönündeki cisim boyu
        span_ax = None
        prof = PH.solver_profile(cfg, meta)
        if cfg.quasi2d:
            # yarı-2B: en uzun dik eksen açıklık yönüdür; tünel o yönde cismin içinde biter (kaygan duvar)
            span_ax = max(cross, key=lambda i: ext[i])
            lift_ax = next(i for i in cross if i != span_ax)
            L = max(ext[ax], ext[lift_ax])
            up, down, side = 5 * L, 15 * L, 8 * L
            st_len = ext[lift_ax]
        elif prof["highmach"]:
            up, down, side = 1.0 * L, 4 * L, 2 * L  # süpersonikte bozulma yukarı akmaz: küçük tünel
        else:
            up, down, side = 3 * L, 8 * L, 3 * L
        lo, hi = [], []
        for i in range(3):
            if i == ax:
                if sgn > 0:
                    lo.append(bmin[i] - up), hi.append(bmax[i] + down)
                else:
                    lo.append(bmin[i] - down), hi.append(bmax[i] + up)
            elif i == span_ax:
                c0 = (bmin[i] + bmax[i]) / 2
                span = min(0.5 * ext[lift_ax], 0.9 * ext[i])
                lo.append(c0 - span / 2), hi.append(c0 + span / 2)
            else:
                lo.append(bmin[i] - side), hi.append(bmax[i] + side)
        # tünel içinde, cismin yukarı akışında güvenli nokta (küçültülmüş tünelde CAD noktası dışarıda kalabilir)
        loc = [(bmin[i] + bmax[i]) / 2 + (1.37e-5, 2.11e-5, 1.73e-5)[i] for i in range(3)]
        loc[ax] = (bmin[ax] - 0.5 * up) if sgn > 0 else (bmax[ax] + 0.5 * up)
        if span_ax is not None:
            span = hi[span_ax] - lo[span_ax]
            aref, lref = ext[lift_ax] * span, ext[lift_ax]
            warnings.append(f"QUASI_2D: açıklık ekseni {'xyz'[span_ax]}, tünel kalınlığı {span * 1e3:.3g} mm "
                            f"(kaygan yan duvar); Aref = D x açıklık = {aref * 1e4:.4g} cm2.")
        size = [hi[i] - lo[i] for i in range(3)]
        vbox = size[0] * size[1] * size[2]
        d0 = (vbox / q["bg"]) ** (1 / 3)
        target = meta["char_min_m"] / q["n_ext"]
        lmax = max(lmax_def, math.ceil(math.log2(max(d0 / target, 1.0))))
        lmax = min(lmax, 7)
        lmin = max(lmin_def, lmax - 1)
        # iz bölgesi: cisimden 0.5L önce, 3L sonra, yanlarda 0.6L
        wlo, whi = [], []
        for i in range(3):
            if i == ax:
                a, b = (bmin[i] - 0.5 * L, bmax[i] + 3 * L) if sgn > 0 else (bmin[i] - 3 * L, bmax[i] + 0.5 * L)
            elif i == span_ax:
                a, b = lo[i] - d0, hi[i] + d0
            else:
                a, b = bmin[i] - 0.6 * L, bmax[i] + 0.6 * L
            wlo.append(a), whi.append(b)
        wake_level = max(1, lmin - 1)

        surf_area = meta["surface_area_m2"]
        if span_ax is not None:  # cismin yalnızca tünel içindeki kısmı ağlanır
            surf_area *= (hi[span_ax] - lo[span_ax]) / max(ext[span_ax], 1e-30)

        def estimate(lmx, lmn, wl):
            wv = math.prod(min(whi[i], hi[i]) - max(wlo[i], lo[i]) for i in range(3))
            return 0.9 * (q["bg"] + wv / (d0 / 2 ** wl) ** 3
                          + 3 * surf_area / (d0 / 2 ** lmx) ** 2)
        while estimate(lmax, lmin, wake_level) > q["çap"] and lmax > lmax_def:
            lmax -= 1
            lmin = max(lmin_def, lmax - 1)
            wake_level = max(1, lmin - 1)
        while estimate(lmax, lmin, wake_level) > q["çap"] and wake_level > 1:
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
            warnings.append(f"MESH_RESOLUTION: cisim yüzeyinde hücre {resolved*1e3:.2g} mm (hedef {target*1e3:.2g} mm); "
                            "Cd yalnızca göreli kıyas için kullanılmalı.")
        if cfg.quality == "fast":
            warnings.append("FAST_QUALITY: fast modda Cd/Fd yalnızca göreli kıyas içindir.")
    else:
        dh = meta.get("dh_min_m") or meta["dh_m"]
        # Bütçe akışkan hacmine göre: L-dirsek gibi seyrek geometride sınır kutusu çoğunlukla boştur.
        vraw = max(math.prod(ext), 1e-30)
        d0 = (max(meta["volume_m3"], 1e-30) / q["bg"]) ** (1 / 3)
        d0 = max(d0, (vraw / 3.0e6) ** (1 / 3))  # blockMesh kutusu en fazla ~3M hücre (RAM koruması)
        pad = 1.5 * d0 + 0.02 * max(ext)
        lo = [bmin[i] - pad for i in range(3)]
        hi = [bmax[i] + pad for i in range(3)]
        size = [hi[i] - lo[i] for i in range(3)]
        # İç akışta arka plan hücresi zaten Dh'ye göre boyutlanır; yüzey seviyesi Dh hedefinden türetilir
        # (kalite seviyeleri burada üst sınırdır; aksi halde ince borularda ağ gereksiz yere patlar).
        target = dh / q["n_dh"]
        lmax = min(max(lmax_def - 1, 1, math.ceil(math.log2(max(d0 / target, 1.0)))), 6)
        lmin = max(0, lmax - 1)
        inner = 0  # hacim zaten arka plan hücresiyle çözülüyor; inceltme yalnızca duvar bandında

        def estimate(lmx, inn):
            # 0.45: snappy kesilen hücreleri atar (boru/manifold ölçümleriyle kalibre edildi)
            return 0.45 * (meta["volume_m3"] / (d0 / 2 ** inn) ** 3
                           + 2 * meta["surface_area_m2"] / (d0 / 2 ** lmx) ** 2)
        while estimate(lmax, inner) > q["çap"] and inner > 0:
            inner -= 1
        while estimate(lmax, inner) > q["çap"] and lmax > 1:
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
            warnings.append(f"MESH_RESOLUTION: Dh başına ~{dh/resolved:.1f} hücre (hedef {q['n_dh']}); "
                            "daha ince kalite (--quality fine) önerilir.")

    ms = float(getattr(cfg, "mesh_scale", 1.0) or 1.0)
    if ms != 1.0:  # ağ bağımsızlığı: tüm hücreler aynı oranla ölçeklenir (seviyeler sabit -> düzgün oran r)
        d0 *= ms
        est /= ms ** 3
    n = [max(1 if cfg.quasi2d else 3, round(size[i] / d0)) for i in range(3)]
    return {"lo": lo, "hi": hi, "n": n, "d0": d0, "lmin": lmin, "lmax": lmax, "names": names,
            "refine_regions": refine_regions, "extra_geom": extra_geom, "estimate": int(est),
            "layers": q["layers"], "warnings": warnings, "aref_m2": aref, "lref_m": lref, "st_len_m": st_len,
            "mesh_scale": ms, "lift_ax": lift_ax if cfg.flow == "external" else None,
            "location_in_mesh": loc if cfg.flow == "external" else meta["location_in_mesh"]}


# ----------------------------------------------------------------------------- vaka kurulumu
def physics_values(meta: dict, cfg: RunConfig, plan: dict | None = None) -> dict:
    prof = PH.solver_profile(cfg, meta)
    g = prof["gas"]
    rho, nu = cfg.resolved_rho(), cfg.resolved_nu()
    U = prof["u_ref"]
    if cfg.flow == "external":
        u_vec = [U * c for c in meta["flow_dir"]]
        intensity, mix = 0.01, 0.07 * meta["lref_m"]
        char = (plan or {}).get("lref_m") or meta["lref_m"]
        u_init = vec(u_vec)
    else:
        u_vec = [U * c for c in meta["inlet_inward"]]
        intensity, mix = 0.05, 0.07 * meta["dh_m"]
        char = meta["dh_m"]
        u_init = "(0 0 0)"
    k = max(1.5 * (U * intensity) ** 2, 1e-10)
    cmu = 0.09
    omega = math.sqrt(k) / (cmu ** 0.25 * mix)
    eps = cmu ** 0.75 * k ** 1.5 / mix
    laminar = cfg.turb in ("laminar", "inviscid")
    vals = {"U_INLET": vec(u_vec), "U_INIT": u_init, "K_INIT": f"{k:.6g}", "OMEGA_INIT": f"{omega:.6g}",
            "EPSILON_INIT": f"{eps:.6g}", "TURB_INTENSITY": intensity, "MIX_LENGTH": f"{mix:.6g}",
            "NUT_WALL": "calculated" if laminar else (
                f"nutkRoughWallFunction;\n        Ks              uniform {cfg.roughness * 1e-3:.6g};\n"
                f"        Cs              uniform 0.5" if cfg.roughness else "nutkWallFunction"), "NU": f"{nu:.6g}", "RHO": f"{rho:.6g}",
            "SIMULATION_TYPE": "laminar" if laminar else "RAS",
            "RAS_MODEL": "kOmegaSST" if laminar else cfg.turb,
            "reynolds": U * char / nu if nu > 0 else float("inf"), "u_vec": u_vec, "u_ref": U,
            "mach": prof["mach"], "prof": prof}
    vals.update(PH.boundary_values(meta, cfg, prof, u_vec, plan))
    return vals


def _render_tree(src_root: Path, dst_root: Path, values: dict) -> None:
    for sub in ("0.orig", "constant", "system"):
        base = src_root / sub
        if not base.exists():
            continue
        for src in base.rglob("*"):
            if src.is_dir() or src.name.startswith("."):
                continue
            dst = dst_root / sub / src.relative_to(base)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(render(src.read_text(), values), encoding="utf-8", newline="\n")


def _rotor_geometry(rot: dict) -> str:
    return (f"    rotorZone\n    {{\n        type    searchableCylinder;\n        point1  {rot['ROT_P1']};\n"
            f"        point2  {rot['ROT_P2']};\n        radius  {rot['ROT_RADIUS']};\n    }}")


def _rotor_surface(plan: dict) -> str:
    """MRF bölgesi: silindir yüzeyi iç faceZone + içi cellZone 'rotor' (yüzler silindire oturur)."""
    lv = max(int(plan["lmin"]) - 1, 1)
    return (f"        rotorZone\n        {{\n            level ({lv} {lv});\n            faceZone rotor;\n"
            f"            cellZone rotor;\n            cellZoneInside inside;\n        }}")


def setup_case(case: Path, meta: dict, cfg: RunConfig, plan: dict, cores: int, add_layers: bool) -> dict:
    """master_template/ -> çalışma klasörü; çözücü katmanı (variants/<grup>) üstüne kopyalanır,
    tüm {{...}} alanları doldurulur."""
    phys = physics_values(meta, cfg, plan)
    prof = phys["prof"]
    tpl = TEMPLATE_DIR
    snip = {p.stem: p.read_text() for p in (tpl / "snippets").glob("*.tmpl")}
    fo = PH.function_object_values(cfg, prof, cfg.resolved_rho())
    patch_fo = "\n".join(render(snip["patch_functions"], {"PATCH": p, **fo})
                         for p in ([*meta["patches"]] if cfg.flow != "external" else ["inlet", "outlet"])
                         if p.startswith(("inlet", "outlet")))
    extra = []
    if cfg.turb not in ("laminar", "inviscid"):
        extra.append(snip["yplus"])
    if cfg.flow == "external":
        d = meta["flow_dir"]
        ax = max(range(3), key=lambda i: abs(d[i]))
        lift = [0.0, 0.0, 0.0]
        lift[plan.get("lift_ax") if plan.get("lift_ax") is not None else (2 if ax != 2 else 1)] = 1.0
        pitch = [lift[1] * d[2] - lift[2] * d[1], lift[2] * d[0] - lift[0] * d[2], lift[0] * d[1] - lift[1] * d[0]]
        extra.append(render(snip["forcecoeffs"], {
            **fo, "U_MAG": f"{phys['u_ref']:.9g}", "LREF": f"{plan.get('lref_m') or meta['lref_m']:.9g}",
            "AREF": f"{plan.get('aref_m2') or meta['aref_m2']:.9g}", "COFR": vec(meta["body_center"]),
            "DRAG_DIR": vec(d), "LIFT_DIR": vec(lift), "PITCH_AXIS": vec(pitch)}))
    if prof["compressible"]:
        extra.append(snip["mach"])
        extra.append(snip["wallheat"])
    if (prof["gas"].get("liquid") or cfg.fluid == "water") and not prof.get("vof"):
        extra.append(snip["pmin"])
    if prof.get("vof"):
        extra.append(snip["vof"])
    if cfg.flow == "closed":   # kapalı hacim: duvar başına ortalama basınç (hidrostatik denetim, sızdırmazlık)
        extra += [render(snip["wallp"], {"PATCH": pn}) for pn in meta["patches"] if pn.startswith("wall")]   # kavitasyon göstergesi: en düşük (işaretli) basınç
    cht = bool(prof.get("cht"))
    if cht:
        extra.append(snip["cht_functions"])
    rot = PH.rotor_values(meta, cfg, plan) if prof["rotating"] else {}
    ami = bool(rot) and prof.get("ami")
    if rot:
        extra.append(render(snip["forces_rotor"], {**fo, **rot}))
    if ami:  # dönen duvar ağla birlikte hareket eder: duvar hızı ağ hızından
        phys["U_PATCH_BC"] = "\n".join(x for x in (phys.get("U_PATCH_BC"), (
            f"    {rot['patch']}\n    {{\n        type            movingWallVelocity;\n"
            f"        value           uniform (0 0 0);\n    }}")) if x)
    tv = PH.time_values(meta, cfg, prof, plan)
    if prof["transient"]:
        avg = ["U", "p"] + (["T"] if prof["compressible"] else [])
        extra.append(render(snip["fieldaverage"], {
            "AVG_START": f"{tv['end_time'] * 0.5:.6g}",
            "AVG_FIELDS": "\n".join(f"            {f} {{ mean on; prime2Mean off; base time; }}" for f in avg)}))

    regions = [p for p in meta["patches"]]
    geom_regions = "\n".join(f"            {r} {{ name {r}; }}" for r in regions)
    surf_regions = "\n".join(
        f"                {r}\n                {{\n                    level ({plan['lmin']} {plan['lmax']});\n"
        f"                    patchInfo {{ type {'wall' if r.startswith(('wall', 'body')) else 'patch'}; }}\n"
        f"                }}" for r in regions)
    lo, hi, n = plan["lo"], plan["hi"], plan["n"]
    values = {
        "APPLICATION": prof["app"], **{k: v for k, v in tv.items() if k.isupper()}, **fo,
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
        "EXTRA_GEOMETRY": "\n".join(plan["extra_geom"] + ([_rotor_geometry(rot)] if rot else [])),
        "EXTRA_SURFACES": _rotor_surface(plan) if rot else "",
        "SURFACE_ZONE": ("            faceZone solid;\n            cellZone solid;\n            cellZoneInside inside;\n"
                         if cht else ""),
        "LOCATION_IN_MESH": vec(plan.get("location_in_mesh") or meta["location_in_mesh"]),
        "ADD_LAYERS": "true" if add_layers else "false",
        "MAX_LOCAL_CELLS": 2_000_000, "MAX_GLOBAL_CELLS": 4_000_000, "N_CORES": cores,
        **{k: v for k, v in phys.items() if k.isupper()},
        **{k: v for k, v in rot.items() if k.isupper()},
    }
    _render_tree(tpl, case, values)
    for layer in prof["overlays"]:
        _render_tree(tpl / "variants" / layer, case, values)
    if prof["compressible"]:
        (case / "constant" / "transportProperties").unlink(missing_ok=True)
    else:
        for f in ("0.orig/T", "0.orig/alphat", "constant/thermophysicalProperties"):
            (case / f).unlink(missing_ok=True)
    # ek bölgeler: dönen (MRF) ve gözenekli (Darcy-Forchheimer) -> tek topoSetDict
    por = PH.parse_porous(cfg.porous, cfg.scale) if cfg.porous else None
    actions, fv = [], []
    if rot:
        actions.append(render(snip["toposet_rotor"], values))
    if cht:
        actions.append(snip["toposet_cht"])
    if por:
        flow_dir = meta.get("flow_dir") if cfg.flow == "external" else meta.get("inlet_inward")
        g = prof["gas"]
        rho_p = g["rho"] if prof["compressible"] else cfg.resolved_rho()
        mu_p = rho_p * cfg.resolved_nu() if not prof["compressible"] else g["mu"]
        d, f, plen = PH.porous_coeffs(por, rho_p, mu_p, flow_dir)
        pv = PH.porous_values(por, d, f, flow_dir)
        actions.append(render(snip["toposet_porous"], pv))
        fv.append(render(snip["fvoptions_porous"], pv))
        phys["porous"] = {"d": d, "f": f, "length_m": plen, "box": por["box"], "dir": por["dir"],
                          "curve": por["curve"]}
    ev = {**values, "TOPOSET_ACTIONS": "\n".join(actions), "FV_OPTIONS": "\n".join(fv)}
    files = ((["system/createPatchDict", "system/createBafflesDict", "constant/dynamicMeshDict"] if ami else
              ["constant/MRFProperties", "system/createPatchDict"]) if rot else []) + \
        (["system/topoSetDict"] if actions else []) + (["system/fvOptions"] if fv else [])
    for rel in files:
        (case / rel).write_text(render((tpl / "extras" / rel).read_text(), ev), encoding="utf-8", newline="\n")
    for rel in ("constant/MRFProperties", "system/createPatchDict", "system/topoSetDict", "system/fvOptions",
                "system/createBafflesDict", "constant/dynamicMeshDict"):
        if rel not in files:
            (case / rel).unlink(missing_ok=True)
    if cht:
        sd = PH.parse_solid(cfg.solid)
        phys["solid"] = {**sd, "q_w": float(cfg.solid_q or 0.0)}
        if (case / "constant" / "solid" / "polyMesh").exists():   # bölgeler ayrıldıktan sonra
            _cht_regions(case, {**ev, "SOLID_K": f"{sd['k']:.9g}", "SOLID_RHO": f"{sd['rho']:.9g}",
                                "SOLID_CP": f"{sd['cp']:.9g}", "SOLID_Q": f"{float(cfg.solid_q or 0.0):.9g}",
                                "SOLID_LABEL": sd["label"]}, snip)
    (case / "case.foam").touch()
    phys["time"] = tv
    phys["rotor"] = rot
    return phys


_CHT_KEEP = ("g", "regionProperties", "polyMesh", "triSurface", "extendedFeatureEdgeMesh", "fluid", "solid")


def _cht_regions(case: Path, values: dict, snip: dict) -> None:
    """Tek bölgeli işlenmiş sözlükleri akışkan bölgesine (fluid/) taşır, katı bölge sözlüklerini yazar.
    Arayüz yaması fluid_to_solid duvar gibi davranır (regex gruplarına eklenir), T eşlenik sınır koşuludur."""
    for sub, keep in (("0.orig", ("fluid", "solid")), ("constant", _CHT_KEEP), ("system", None)):
        root = case / sub
        dst = root / "fluid"
        if sub == "0.orig":
            shutil.rmtree(dst, ignore_errors=True)
            shutil.rmtree(root / "solid", ignore_errors=True)
        dst.mkdir(parents=True, exist_ok=True)
        if sub == "system":
            items = [root / "fvSchemes", root / "fvSolution"]
        else:
            items = [f for f in root.iterdir() if f.is_file() and f.name not in keep]
        for f in items:
            if f.exists():
                shutil.move(str(f), str(dst / f.name))
    _render_tree(TEMPLATE_DIR / "extras" / "cht", case, values)
    wall_re = re.compile(r'(?<=[(|])body(?=[|)])')
    for f in (case / "0.orig" / "fluid").iterdir():
        txt = wall_re.sub("body|fluid_to_solid", f.read_text())
        if f.name == "T":
            i = txt.rindex("}", 0, txt.rindex("// ****")) if "// ****" in txt else txt.rindex("}")
            txt = txt[:i] + snip["cht_interface_t"] + txt[i:]
        f.write_text(txt, encoding="utf-8", newline="\n")
    fvs = case / "system" / "fluid" / "fvSolution"
    txt = fvs.read_text()
    if '"rho.*"' not in txt:
        txt = txt.replace("solvers\n{\n", 'solvers\n{\n    "rho.*"\n    {\n        solver          PCG;\n'
                          '        preconditioner  DIC;\n        tolerance       1e-7;\n        relTol          0;\n'
                          '    }\n\n', 1)
    fvs.write_text(txt, encoding="utf-8", newline="\n")
    # işlev nesneleri: bölgesi yazılmamış olanlar akışkan bölgesinde; cisim yaması = arayüz
    cd = case / "system" / "controlDict"
    lines = cd.read_text().splitlines()
    out = []
    for k, line in enumerate(lines):
        out.append(line)
        nxt = lines[k + 1] if k + 1 < len(lines) else ""
        if re.match(r"\s+libs\s+\(", line) and "region" not in nxt:
            out.append(re.match(r"\s+", line).group(0) + "region          fluid;")
    txt = "\n".join(out)
    txt = wall_re.sub("body|fluid_to_solid", txt).replace('"body.*"', '"(body|fluid_to_solid).*"')
    cd.write_text(txt + "\n", encoding="utf-8", newline="\n")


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
    return read_boundary_file(case / "constant" / "polyMesh" / "boundary")


def read_boundary_file(path: Path) -> dict[str, int]:
    text = path.read_text(errors="replace")
    return {m.group(1): int(m.group(2))
            for m in re.finditer(r"^\s*(\w+)\s*\{[^}]*?nFaces\s+(\d+);", text, re.M | re.S)}


def _cellzone_size(case: Path, zone: str) -> int:
    """constant/polyMesh/cellZones içindeki bölgenin hücre sayısı (ascii veya binary başlık)."""
    path = case / "constant" / "polyMesh" / "cellZones"
    try:
        data = path.read_bytes()
    except OSError:
        return 0
    m = re.search(rb"\b" + zone.encode() + rb"\s*\{[^}]*?cellLabels\s+List<label>\s+(\d+)", data, re.S)
    if m:
        return int(m.group(1))
    m = re.search(rb"\b" + zone.encode() + rb"\s*\{[^}]*?cellLabels\s+List<label>\s*(\d*)\s*\(", data, re.S)
    return int(m.group(1)) if m and m.group(1) else 0


def make_watchdog(u_ref: float):
    """simpleFoam satırlarını inceler; ıraksama görürse sebep döndürür (süreç anında durdurulur)."""
    u_limit = max(50.0 * abs(u_ref), 100.0)
    pat_umax = re.compile(r"max\(mag\(U\)\) = ([^\s]+)")
    pat_cont = re.compile(r"sum local = ([^\s,]+)")
    n_cont = [0]  # süreklilik satırı sayacı: ilk adımlarda (U = 0 başlangıç, sıkıştırılabilir) büyük hata doğaldır

    def check(line: str):
        low = line.lower()
        if ("floating point exception" in low or "sigfpe::sighandler" in low) and "trapping" not in low:
            return "ıraksama: Floating point exception"
        if "residual = nan" in low or "= -nan" in low or " nan," in low:
            return "ıraksama: NaN artık"
        m = pat_cont.search(line)
        if m:
            try:
                v = float(m.group(1))
                n_cont[0] += 1
                if not math.isfinite(v) or v > (1.0 if n_cont[0] > 90 else 1.0e3):
                    return f"ıraksama: süreklilik hatası {v:.3g}"
            except ValueError:
                return "ıraksama: süreklilik hatası okunamadı (NaN)"
        m = pat_umax.search(line)
        if m:
            try:
                v = float(m.group(1))
                if not math.isfinite(v) or v > u_limit:
                    return f"ıraksama: max|U| = {v:.3g} m/s (> {u_limit:.0f})"
            except ValueError:
                return "ıraksama: max|U| NaN"
        return None
    return check


# ----------------------------------------------------------------------------- ana akış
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
    """Yalnızca 0/ ve son yakınsamış zaman klasörü kalır (%80 disk tasarrufu)."""
    tds = time_dirs(case)
    for d in tds[1:-1]:
        shutil.rmtree(d, ignore_errors=True)
    for p in case.glob("processor*"):
        shutil.rmtree(p, ignore_errors=True)


def use_parallel_mesh(cfg: RunConfig, plan: dict, cores: int) -> bool:
    """--mesh-parallel on|off|auto. auto: çekirdek > 1 ve ağ tahmini PAR_MESH_MIN_CELLS üzerinde."""
    mode = (cfg.mesh_parallel or "auto").lower()
    if cores <= 1 or mode == "off":
        return False
    return mode == "on" or plan.get("estimate", 0) >= PAR_MESH_MIN_CELLS


def _snappy_parallel(case: Path, cores: int, runner: "StageRunner", remaining) -> bool:
    """decomposePar -> mpirun snappyHexMesh -parallel -> reconstructParMesh -constant.

    Başarıda True. MPI/ayrıştırma hatasında False (çağıran seri snappy'ye düşer); zaman aşımı ise
    CFDError olarak yükselir (seri tekrar daha da uzun sürerdi).
    """
    def clean_proc():
        for p in case.glob("processor*"):
            shutil.rmtree(p, ignore_errors=True)

    clean_proc()
    rc, _ = runner.run(["decomposePar", "-force"], "decomposePar.mesh", "MESH", min(120, remaining()),
                       raise_on_fail=False)
    if rc != 0:
        if runner.last_reason and "zaman" in runner.last_reason:
            raise CFDError("MESH", f"decomposePar: {runner.last_reason}", code="TIMEOUT",
                           hint=_hint_for("MESH", runner.last_reason))
        clean_proc()
        return False
    rc, lines = runner.run(["mpirun", "--oversubscribe", "-np", str(cores), "snappyHexMesh", "-overwrite",
                            "-parallel"], "snappyHexMesh", "MESH", remaining(), raise_on_fail=False)
    if rc != 0:
        reason = runner.last_reason
        if reason:  # zaman aşımı / takılma: seri tekrar anlamsız
            clean_proc()
            raise CFDError("MESH", f"snappyHexMesh: {reason}", code="TIMEOUT",
                           last_lines=_key_lines(lines), hint=_hint_for("MESH", reason))
        (case / "log.snappyHexMesh").rename(case / "log.snappyHexMesh.mpi_failed")
        clean_proc()
        return False
    rc, _ = runner.run(["reconstructParMesh", "-constant"], "reconstructParMesh", "MESH", remaining(),
                       raise_on_fail=False)
    clean_proc()
    if rc != 0:
        return False
    return True


def mesh_case(case: Path, meta: dict, cfg: RunConfig, plan: dict, cores: int, runner: StageRunner,
              echo=print) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    t_mesh = cfg.stage_timeout("MESH")
    t0 = time.time()

    def remaining():
        left = t_mesh - (time.time() - t0)
        if left <= 0:
            raise CFDError("MESH", f"Ağ aşaması {t_mesh:.0f} sn sert sınırını aştı", code="TIMEOUT",
                           hint="--quality fast veya daha büyük --timeout deneyin.")
        return left

    add_layers = plan["layers"] and not getattr(cfg, "solid", "")   # CHT: cisim yüzeyi iç yüz bölgesi
    par_mesh = use_parallel_mesh(cfg, plan, cores)
    for attempt in (1, 2):
        for d in ("polyMesh",):
            shutil.rmtree(case / "constant" / d, ignore_errors=True)
        setup_case(case, meta, cfg, plan, cores, add_layers)
        echo(f"  [MESH] blockMesh ({plan['n'][0]}x{plan['n'][1]}x{plan['n'][2]})")
        runner.run(["blockMesh"], "blockMesh", "MESH", remaining())
        echo("  [MESH] surfaceFeatureExtract (includedAngle 150)")
        runner.run(["surfaceFeatureExtract"], "surfaceFeatureExtract", "MESH", remaining())
        lv = f"yüzey seviye {plan['lmin']}-{plan['lmax']}, katman {'var' if add_layers else 'yok'}"
        if par_mesh:
            echo(f"  [MESH] snappyHexMesh paralel ({cores} çekirdek, {lv})")
            if not _snappy_parallel(case, cores, runner, remaining):
                par_mesh = False
                warnings.append("MESH_MPI_FALLBACK: paralel snappyHexMesh başarısız; seri snappyHexMesh kullanıldı.")
                echo(f"  [MESH] paralel ağ başarısız -> seri snappyHexMesh ({lv})")
                runner.run(["snappyHexMesh", "-overwrite"], "snappyHexMesh", "MESH", remaining())
        else:
            echo(f"  [MESH] snappyHexMesh ({lv})")
            runner.run(["snappyHexMesh", "-overwrite"], "snappyHexMesh", "MESH", remaining())
        _, lines = runner.run(["checkMesh", "-constant"], "checkMesh", "MESH", remaining(), ok_codes=(0, 1))
        info = parse_checkmesh((case / "log.checkMesh").read_text(errors="replace").splitlines())
        if info["bad"] and add_layers and attempt == 1:
            warnings.append("LAYERS_DROPPED: sınır tabakalı ağ checkMesh denetiminden geçemedi; katmansız ağ kullanıldı.")
            echo("  [MESH] katmanlı ağ kötü -> addLayers false ile yeniden üretiliyor")
            add_layers = False
            (case / "log.snappyHexMesh").rename(case / "log.snappyHexMesh.layers")
            (case / "log.checkMesh").rename(case / "log.checkMesh.layers")
            for lf in ("blockMesh", "surfaceFeatureExtract", "decomposePar.mesh", "reconstructParMesh"):
                (case / f"log.{lf}").unlink(missing_ok=True)
            continue
        break
    if info["bad"]:
        raise CFDError("MESH", f"checkMesh denetimi başarısız (hücre {info['cells']}, skewness {info['max_skew']:.2f}, "
                       f"non-ortho {info['max_nonortho']:.1f})", code="BAD_MESH",
                       last_lines=_key_lines(lines), hint="Geometriyi sadeleştirin veya farklı --quality deneyin.")
    bnd = read_boundary(case)
    cht = bool(getattr(cfg, "solid", ""))
    for p in meta["patches"]:
        if cht and p.startswith("body"):
            continue                      # CHT: cisim yüzeyi iç yüz bölgesi (bölgeler ayrılınca arayüz olur)
        if p not in bnd or bnd[p] == 0:
            raise CFDError("MESH", f"'{p}' yaması ağda oluşmadı (0 yüz).", code="PATCH_MISSING",
                           hint="Ağız çok küçük olabilir: --quality fine deneyin veya giriş/çıkış yönlerini kontrol edin.")
    if cfg.flow != "external":
        leak = sum(v for k, v in bnd.items() if k.startswith("background"))
        if leak > 0:
            raise CFDError("MESH", f"Ağ sızıntısı: dış kutu yüzeyleri ağda kaldı ({leak} yüz).", code="MESH_LEAK",
                           hint="Geometri kapalı değil veya locationInMesh hacim dışında; CAD'i kontrol edin.")
    if cfg.porous and not cfg.rot_rpm:
        echo("  [MESH] gözenekli bölge: topoSet boxToCell -> 'porous' hücre bölgesi")
        runner.run(["topoSet"], "topoSet", "MESH", remaining())
        info["porous_cells"] = _cellzone_size(case, "porous")
        if info["porous_cells"] == 0:
            raise CFDError("MESH", "Gözenekli bölge kutusu hiç hücre içermiyor.", code="POROUS_EMPTY",
                           hint="--porous box=x0,y0,z0,x1,y1,z1 değerlerini (model birimi, mm) akışkan içinde verin.")
    if cfg.rot_rpm:
        rot = PH.rotor_values(meta, cfg, plan)
        echo(f"  [MESH] dönen bölge ({'AMI kayan ağ' if getattr(cfg, 'rot_mode', 'mrf') == 'ami' else 'MRF'}): uyumlu silindir bölge r={rot['radius'] * 1e3:.4g} mm, "
             f"boy {rot['length'] * 1e3:.4g} mm -> '{rot['patch']}' yaması")
        runner.run(["topoSet"], "topoSet", "MESH", remaining())
        runner.run(["createPatch", "-overwrite"], "createPatch", "MESH", remaining())
        if getattr(cfg, "rot_mode", "mrf") == "ami":
            echo("  [MESH] kayan ağ (AMI): rotor yüzey bölgesi -> AMI1/AMI2 cyclicAMI çifti (createBaffles)")
            runner.run(["createBaffles", "-overwrite"], "createBaffles", "MESH", remaining())
        bnd = read_boundary(case)
        info["rotor_faces"] = bnd.get(rot["patch"], 0)
        zone_cells = _cellzone_size(case, "rotor")
        info["rotor_cells"] = zone_cells
        if zone_cells == 0:
            raise CFDError("MESH", "Dönen bölge (MRF) silindiri hiç hücre içermiyor.", code="ROTOR_EMPTY",
                           hint="--rot-origin / --rot-radius / --rot-length değerlerini (model birimi) kontrol edin.")
        if cfg.porous:
            info["porous_cells"] = _cellzone_size(case, "porous")
        if info["rotor_faces"] == 0:
            warnings.append("ROTOR_NO_WALL: dönen bölgede duvar yüzü yok; tork hesaplanamaz (yalnızca akışkan döner).")
    if cht:
        echo("  [MESH] eşlenik ısı: topoSet 'fluid' bölgesi + splitMeshRegions (akışkan / katı)")
        info["solid_cells"] = _cellzone_size(case, "solid")
        if info["solid_cells"] == 0:
            raise CFDError("MESH", "Katı bölge (cisim içi) hiç hücre içermiyor.", code="SOLID_EMPTY",
                           hint="Cisim ağ çözünürlüğüne göre çok ince olabilir: --quality fine deneyin.")
        runner.run(["topoSet"], "topoSet", "MESH", remaining())
        for d in ("fluid", "solid"):
            shutil.rmtree(case / "constant" / d, ignore_errors=True)
        runner.run(["splitMeshRegions", "-cellZonesOnly", "-overwrite"], "splitMeshRegions", "MESH", remaining())
        rb = case / "constant" / "fluid" / "polyMesh" / "boundary"
        if not rb.exists() or "fluid_to_solid" not in rb.read_text(errors="replace"):
            raise CFDError("MESH", "Akışkan/katı arayüzü oluşmadı (splitMeshRegions).", code="CHT_SPLIT",
                           last_lines=_key_lines((case / "log.splitMeshRegions").read_text(
                               errors="replace").splitlines()), hint="Cismin kapalı katı olduğunu kontrol edin.")
        bnd = {k: v for k, v in read_boundary_file(rb).items()}
        info["fluid_cells"] = info["cells"] - info["solid_cells"]
        echo(f"  [MESH] akışkan {info['fluid_cells']} hücre, katı {info['solid_cells']} hücre, "
             f"arayüz {bnd.get('fluid_to_solid', 0)} yüz")
    info["patch_faces"] = bnd
    info["layers"] = add_layers
    info["parallel"] = cores if par_mesh else 1
    echo(f"  [MESH] OK: {info['cells']} hücre, max skewness {info['max_skew']:.2f}, max non-ortho {info['max_nonortho']:.1f}")
    return info, warnings


def solve_case(case: Path, cfg: RunConfig, phys: dict, cores: int, runner: StageRunner,
               echo=print, init: str | None = None) -> tuple[dict, int, list[str]]:
    """init: None | 'resume' (son zaman klasörü kopyalandı) | <kaynak vaka yolu> (mapFields ile eşle)."""
    warnings: list[str] = []
    _reset_zero(case)
    mapped = init == "resume"
    if phys["prof"].get("vof") and init != "resume":
        echo("  [SOLVE] setFields: başlangıç sıvı bölgesi (alpha.water = 1)")
        runner.run(["setFields"], "setFields", "SOLVER", 120)
    if init and init != "resume":
        echo(f"  [SOLVE] mapFields: başlangıç alanı {init} son çözümünden eşleniyor")
        rc, mlines = runner.run(["mapFields", init, "-consistent", "-sourceTime", "latestTime"], "mapFields",
                                "SOLVER", 300, raise_on_fail=False)
        if rc == 0:
            mapped = True
            phys.setdefault("notes", []).append(f"Başlangıç alanı eşlendi (mapFields): {init}")
        else:
            warnings.append("MAPFIELDS_SKIPPED: mapFields başarısız (yama adları farklı olabilir); standart "
                            "başlangıç alanı kullanıldı.")
            _reset_zero(case)
    prof = phys["prof"]
    app = prof["app"]
    tv = phys.get("time") or {}
    transient = prof["transient"]
    t_end = float(tv.get("end_time") or cfg.iters)
    t_solve = cfg.stage_timeout("SOLVER")
    watchdog = make_watchdog(phys.get("u_ref") or cfg.vel or 1.0)
    state = {"iter": 0, "res": {}, "converged": False, "umax": None, "history": [], "t": 0.0, "co_max": None,
             "mach_max": None, "transient": transient, "end_time": t_end, "app": app}
    pat_time = re.compile(r"^Time = ([0-9.eE+-]+)s?$")
    pat_res = re.compile(r"Solving for (\w+), Initial residual = ([^\s,]+)")
    pat_umax = re.compile(r"max\(mag\(U\)\) = ([^\s]+)")
    pat_ma = re.compile(r"max\((?:mag\()?Ma\)?\) = ([^\s]+)")
    pat_co = re.compile(r"Courant Number mean: [^\s]+ max: ([^\s]+)|Mean and max Courant Numbers = [^\s]+ ([^\s]+)")
    every = max(1, cfg.iters // 10)
    nxt = {"f": 0.1}

    def progress(line):
        m = pat_time.match(line)
        if m:
            try:
                t = float(m.group(1))
            except ValueError:
                return
            if state["iter"] and state["res"]:
                state["history"].append((state["t"] if transient else state["iter"], dict(state["res"])))
            state["iter"] += 1 if transient else 0
            if not transient:
                state["iter"] = int(t)
            state["t"] = t
            r = state["res"]
            if transient:
                f = t / t_end if t_end else 0.0
                if f >= nxt["f"]:
                    nxt["f"] = math.floor(f * 10 + 1e-9) / 10 + 0.1
                    co = f"  Co {state['co_max']:.2f}" if state["co_max"] is not None else ""
                    ma = f"  Ma {state['mach_max']:.2f}" if state["mach_max"] is not None else ""
                    echo(f"  [SOLVE] t = {t:.4g} s  (%{min(f, 1) * 100:.0f}){co}{ma}")
            elif state["iter"] % every == 0:
                echo(f"  [SOLVE] iter {state['iter']:5d}  " + "  ".join(f"{k} {v:.2e}" for k, v in list(r.items())[:4]))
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
            return
        m = pat_ma.search(line)
        if m:
            try:
                state["mach_max"] = float(m.group(1))
            except ValueError:
                pass
            return
        m = pat_co.search(line)
        if m:
            try:
                state["co_max"] = float(m.group(1) or m.group(2))
            except (TypeError, ValueError):
                pass
            return
        if "solution converged" in line and "SIMPLE" in line:
            state["converged"] = True

    def par(cmd):
        return ["mpirun", "--oversubscribe", "-np", str(cores), *cmd, "-parallel"] if cores > 1 else cmd

    def clean_proc():
        for p in case.glob("processor*"):
            shutil.rmtree(p, ignore_errors=True)

    t0 = time.time()
    used = cores
    if prof.get("cht") and cores > 1:
        used = cores = 1     # çok bölgeli çözüm seri (bölge başına ayrıştırma gerekmez; ağ zaten paralel)
        phys.setdefault("notes", []).append("CHT çözümü tek çekirdekte koşuldu (ağ üretimi paralel).")
    if cores > 1:
        rc, lines = runner.run(["decomposePar", "-force"], "decomposePar", "SOLVER", 120, raise_on_fail=False)
        if rc != 0:
            warnings.append("MPI_FALLBACK: decomposePar başarısız; tek çekirdeğe düşüldü.")
            used = 1
    if prof["potential"] and not mapped:
        echo("  [SOLVE] potentialFoam (başlangıç alanı yumuşatma)")
        rc, _ = runner.run(par(["potentialFoam"]) if used > 1 else ["potentialFoam"], "potentialFoam", "SOLVER",
                           min(120, t_solve), raise_on_fail=False)
        if rc != 0 and used > 1:
            # MPI hatası olabilir: tek çekirdekte potentialFoam'u yeniden dene
            clean_proc()
            warnings.append("MPI_FALLBACK: paralel potentialFoam başarısız; tek çekirdeğe düşüldü.")
            used = 1
            _reset_zero(case)
            rc, _ = runner.run(["potentialFoam"], "potentialFoam.serial", "SOLVER", min(120, t_solve),
                               raise_on_fail=False)
        if rc != 0:
            warnings.append("POTENTIAL_SKIPPED: potentialFoam başarısız; standart başlangıç alanı kullanıldı.")
            if used == 1:
                _reset_zero(case)
            else:
                clean_proc()
                _reset_zero(case)
                runner.run(["decomposePar", "-force"], "decomposePar.retry", "SOLVER", 120)

    if transient:
        what = f"t_son {t_end:.4g} s, maxCo {tv.get('max_co', 0):g}"
    else:
        what = f"{cfg.iters} iter"
    turb = cfg.turb if cfg.turb != "inviscid" else "viskozitesiz (Euler)"
    echo(f"  [SOLVE] {app} ({PH.model_label(prof)}, {turb}, {what}, {used} çekirdek)")
    left = max(t_solve - (time.time() - t0), 10)
    rc, lines = runner.run(par([app]) if used > 1 else [app], app, "SOLVER", left,
                           watchdog=watchdog, progress=progress, raise_on_fail=False)
    if rc != 0 and used > 1 and not runner.last_reason and state["iter"] < 2:
        warnings.append(f"MPI_FALLBACK: paralel {app} başlatılamadı; tek çekirdekte yeniden koşuldu.")
        used = 1
        clean_proc()
        shutil.rmtree(case / "postProcessing", ignore_errors=True)
        _reset_zero(case)
        state.update({"iter": 0, "res": {}, "history": [], "t": 0.0})
        nxt["f"] = 0.1
        left = max(t_solve - (time.time() - t0), 10)
        (case / f"log.{app}").rename(case / f"log.{app}.mpi_failed")
        rc, lines = runner.run([app], app, "SOLVER", left, watchdog=watchdog, progress=progress)
    elif rc != 0:
        reason = runner.last_reason
        raise CFDError("SOLVER", f"{app}: {reason or 'çözücü durdu (zaman aşımı / hata)'}",
                       code="DIVERGED" if reason else "SOLVER_FAIL", last_lines=_key_lines(lines),
                       hint=_hint_for("SOLVER", reason or "zaman aşımı"))
    if state["res"]:
        state["history"].append((state["t"] if transient else state["iter"], dict(state["res"])))
    if transient:
        state["converged"] = state["t"] >= t_end * (1 - 1e-6)
    if used > 1:
        runner.run(["reconstructPar", "-latestTime"], "reconstructPar", "SOLVER", 180)
    if transient:
        echo(f"  [SOLVE] OK: {state['iter']} zaman adımı, t = {state['t']:.4g} s")
    else:
        echo(f"  [SOLVE] OK: {state['iter']} iterasyon, {'yakınsadı' if state['converged'] else 'iter sınırı'}")
    return state, used, warnings


def prepare_case(cfg: RunConfig, echo=print, lock: RunLock | None = None,
                 preview_file: str | None = None, work_suffix: str = "") -> tuple[Path, dict]:
    """Çalışma klasörünü (/tmp/cfd_work/<vaka>) açar ve geometriyi izole alt süreçte hazırlar."""
    from core.cad import prepare_geometry

    name = safe_name(cfg.name or Path(cfg.source).stem) + work_suffix
    case = WORK_ROOT / name
    shutil.rmtree(case, ignore_errors=True)
    case.mkdir(parents=True)
    if lock:
        lock.set_case(name)
    echo("  [CAD] geometri hazırlanıyor (izole alt süreç)")
    meta = prepare_geometry(cfg.source, str(case / "constant" / "triSurface"), cfg.flow, cfg.scale,
                            cfg.force_scale, cfg.inlet_dir, cfg.outlet_dir, cfg.flow_dir,
                            timeout=cfg.stage_timeout("CAD"), extract_fluid=cfg.extract_fluid,
                            preview_file=preview_file, simplify=cfg.simplify, simplify_size=cfg.simplify_size,
                            split_walls=bool(cfg.wall_t_map) or cfg.flow == "closed")
    return case, meta


def latest_time(case: Path) -> Path | None:
    """Sıfırdan büyük en son zaman klasörü (yoksa None)."""
    tds = [t for t in time_dirs(case) if float(t.name) > 0] if case.exists() else []
    return tds[-1] if tds else None


def resolve_init_source(ref: str) -> Path:
    """--init-from: vaka adı, runs/<vaka> veya case klasörü -> çözüm içeren case klasörü."""
    p = Path(ref)
    for c in (p, p / "case", runs_dir() / safe_name(p.name) / "case", RUNS_DIR.parent / p, RUNS_DIR.parent / p / "case"):
        if (c / "constant" / "polyMesh").exists() and latest_time(c):
            return c.resolve()
    raise CFDError("PREFLIGHT", f"Başlangıç alanı kaynağı bulunamadı veya çözüm içermiyor: {ref}",
                   code="NO_INIT_SOURCE",
                   hint="Ağı saklanmış bir vaka verin (run varsayılanı saklar; opt/sweep için --keep-mesh).")


def resume_source(cfg: RunConfig) -> Path:
    src = runs_dir() / safe_name(cfg.name or Path(cfg.source).stem) / "case"
    if not ((src / "constant" / "polyMesh").exists() and latest_time(src)):
        raise CFDError("PREFLIGHT", f"Devam edilecek çözüm yok: {src.relative_to(RUNS_DIR.parent)}",
                       code="NO_RESUME", hint="Önce aynı --name ile çalıştırın (ağ saklanmalı) veya --resume "
                       "olmadan yeniden başlatın. Zaman aşımına uğrayan vakalar otomatik saklanır.")
    return src


def _set_end_time(case: Path, end: float, steady: bool) -> None:
    cd = case / "system" / "controlDict"
    t = cd.read_text()
    t = re.sub(r"^endTime\s+[^;]+;", f"endTime         {end:.10g};", t, flags=re.M)
    if steady:
        t = re.sub(r"^writeInterval\s+[^;]+;", f"writeInterval   {max(int((end) // 5), 1)};", t, flags=re.M)
    cd.write_text(t)


def run_prepared(cfg: RunConfig, case: Path, meta: dict, echo=print) -> CaseResult:
    """Hazır geometri ile ağ + çözüm (isteğe bağlı: --resume aynı ağdan devam, --init-from mapFields)."""
    runner = StageRunner(case, echo)
    plan = plan_mesh(meta, cfg)
    prof = PH.solver_profile(cfg, meta)
    PH.validate_options(cfg, meta, prof)
    cores = resolve_cores(cfg.cores, plan["estimate"])
    rsrc = resume_source(cfg) if cfg.resume else None
    init_src = str(resolve_init_source(cfg.init_from)) if (cfg.init_from and not rsrc) else None
    if rsrc and (rsrc / "mesh_info.json").exists():
        shutil.rmtree(case / "constant" / "polyMesh", ignore_errors=True)
        shutil.copytree(rsrc / "constant" / "polyMesh", case / "constant" / "polyMesh")
        mesh, mwarn = json.loads((rsrc / "mesh_info.json").read_text(encoding="utf-8")), []
        echo(f"  [MESH] önceki ağ yeniden kullanıldı ({mesh.get('cells', '?')} hücre)")
    else:
        mesh, mwarn = mesh_case(case, meta, cfg, plan, cores, runner, echo)
    (case / "mesh_info.json").write_text(json.dumps(mesh, default=str), encoding="utf-8")
    phys = setup_case(case, meta, cfg, plan, cores, mesh.get("layers", False))
    init = init_src
    if rsrc:
        last = latest_time(rsrc)
        t_last = float(last.name)
        shutil.copytree(last, case / last.name)
        tv = phys.setdefault("time", {})
        end = float(tv.get("end_time") or cfg.iters)
        if not prof["transient"]:
            end = t_last + cfg.iters          # devam: --iter kadar ek iterasyon
        elif t_last >= end * (1 - 1e-6):
            end = t_last + end                # süre zaten doldu: aynı süre kadar uzat
        tv["end_time"] = end
        _set_end_time(case, end, not prof["transient"])
        echo(f"  [SOLVE] devam: {'iter' if not prof['transient'] else 't'} = {t_last:g} -> {end:.6g}")
        init = "resume"
        meta.setdefault("notes", []).append(f"Önceki çözümden devam edildi ({'iter' if not prof['transient'] else 't'}"
                                            f" = {t_last:g}).")
    solver, used, swarn = solve_case(case, cfg, phys, cores, runner, echo, init=init)
    return CaseResult(case, meta, plan, phys, mesh, solver, used,
                      warnings=list(meta.get("warnings", [])) + plan["warnings"] + mwarn + swarn)


def run_case(cfg: RunConfig, echo=print, lock: RunLock | None = None) -> CaseResult:
    case, meta = prepare_case(cfg, echo, lock)
    return run_prepared(cfg, case, meta, echo)


def finalize_case(res: CaseResult, dest: Path, keep_mesh: bool) -> None:
    """Sonuçları /tmp'den runs/<vaka>'ya aktarır; ara zamanlari ve (istenirse) ağı siler."""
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
        for item in ["0", "constant", "system", "case.foam", "mesh_info.json",
                     *[t.name for t in time_dirs(case)[-1:]]]:
            src = case / item
            if not src.exists() or (tgt / item).exists():
                continue
            if src.is_dir():
                shutil.copytree(src, tgt / item, ignore=shutil.ignore_patterns("*.eMesh", "*.obj"))
            else:
                shutil.copy2(src, tgt / item)
    shutil.rmtree(case, ignore_errors=True)


def save_failure_logs(name: str, dest: Path, keep_partial: bool = True) -> bool:
    """Logları saklar; çözüm ilerlemişse (zaman klasörü > 0) ağ + son zamanı runs/<vaka>/case'e kaydeder
    (--resume ile kaldığı yerden devam). Döndürür: devam edilebilir kayıt yapıldı mı."""
    case = WORK_ROOT / safe_name(name)
    if not case.exists():
        return False
    logs = dest / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    for lf in case.glob("log.*"):
        lines = lf.read_text(errors="replace").splitlines()
        (logs / lf.name).write_text("\n".join(lines[-500:]) + "\n", encoding="utf-8")
    kept = False
    if keep_partial and (case / "constant" / "polyMesh").exists():
        try:
            if (case / "processor0").exists() and not latest_time(case):
                subprocess.run(["reconstructPar", "-latestTime"], cwd=case, capture_output=True, timeout=180)
            last = latest_time(case)
            if last:
                tgt = dest / "case"
                shutil.rmtree(tgt, ignore_errors=True)
                tgt.mkdir(parents=True)
                for item in ("0", "constant", "system", "case.foam", "mesh_info.json", last.name):
                    src = case / item
                    if src.is_dir():
                        shutil.copytree(src, tgt / item, ignore=shutil.ignore_patterns("*.eMesh", "*.obj"))
                    elif src.exists():
                        shutil.copy2(src, tgt / item)
                kept = True
        except (OSError, subprocess.SubprocessError):
            kept = False
    shutil.rmtree(case, ignore_errors=True)
    return kept


def runs_dir() -> Path:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    return RUNS_DIR
