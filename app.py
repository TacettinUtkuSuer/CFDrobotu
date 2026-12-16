"""CFD_ENGINE masaüstü arayüzü (ince Streamlit sarmalayici, koyu mühendislik teması).

İçinde CFD fiziği yoktur: tüm işler `cfd_tool.py` alt süreci ile yapılır. Çıktı diskteki run.log'a yazılır,
ekranda yalnızca son 80 satırı tutan halka tampon (deque(maxlen=80)) gösterilir -> uzun analizlerde sekme dönmez.
Tema: .streamlit/config.toml (renk + gömülü yazı tipleri) ve ui/theme.css; HTML parçaları ui/components.py.
Başlatma:  streamlit run app.py   (Docker içinde otomatik; Windows'ta baslat.bat)
"""
from __future__ import annotations

import copy
import json
import os
import signal
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from core import LOCK_FILE, RESULTS_CSV, RUNS_DIR, WORK_ROOT  # noqa: E402
from core import assistant as AS  # noqa: E402
from core import presets as PS  # noqa: E402
from ui import components as ui  # noqa: E402

GEOM_DIR = ROOT / "geometries"
UI_DIR = RUNS_DIR / "_ui"
LOG_FILE = UI_DIR / "run.log"
JOB_FILE = UI_DIR / "job.json"
DIRS = ["+x", "-x", "+y", "-y", "+z", "-z"]
SCALES = {"mm": 0.001, "m": 1.0, "inç": 0.0254}
FLOW_LBL = {"internal": "İç akış", "external": "Dış akış", "closed": "Kapalı hacim"}
FLUID_LBL = {"air": "Hava", "water": "Su", "n2": "Azot (N₂)", "o2": "Oksijen (O₂)", "co2": "CO₂", "he": "Helyum",
             "h2": "Hidrojen", "ch4": "Metan", "ar": "Argon"}
MODEL_LBL = {"incompressible": "Sıkıştırılamaz", "compressible": "İdeal gaz / ısıl", "highmach": "Yüksek Mach",
             "auto": "Otomatik"}
BC_LBL = {"vel": "Hız", "flow": "Debi", "dp": "Basınç farkı", "fan": "Fan eğrisi"}
EXT_BC_LBL = {"vel": "Hız", "mach": "Mach"}
FLOW_UNITS = ["lpm", "m3/h", "m3/s", "l/s", "kg/s", "kg/h", "g/s", "gpm", "cfm"]
WALL_LBL = {"adiabatic": "Adyabatik", "t": "Sıcaklık", "q": "Isı akısı", "map": "Yön bazlı T"}
SOLID_LBL = {"": "Yok (cisim adyabatik duvar)", "aluminum": "Alüminyum", "copper": "Bakır", "steel": "Paslanmaz çelik",
             "plastic": "Plastik (ABS)"}
ROT_LBL = {"mrf": "MRF (kararlı)", "ami": "AMI kayan ağ"}
QUAL_LBL = {"fast": "Hızlı", "medium": "Orta", "fine": "İnce"}
TURB_LBL = {"kOmegaSST": "k-ω SST", "kEpsilon": "k-ε", "laminar": "Laminer", "inviscid": "Viskozitesiz (Euler)"}
XF_LBL = {"auto": "Otomatik", "on": "Zorla", "off": "Kapalı"}
SIMP_LBL = {"off": "Kapalı", "auto": "Otomatik", "full": "Tam"}
MPAR_LBL = {"auto": "Otomatik", "on": "Açık", "off": "Kapalı"}

st.set_page_config(page_title="CFD_ENGINE", page_icon="🌀", layout="wide", initial_sidebar_state="expanded")
st.markdown(ui.css(), unsafe_allow_html=True)


def html(s: str) -> None:
    st.markdown(s, unsafe_allow_html=True)


# =============================================================================
# iş (job) yönetimi
# =============================================================================
def load_job() -> dict | None:
    try:
        return json.loads(JOB_FILE.read_text())
    except Exception:  # noqa: BLE001
        return None


def job_running(job: dict | None) -> bool:
    if not job:
        return False
    try:
        import psutil
        p = psutil.Process(int(job["pid"]))
        return p.is_running() and p.status() != psutil.STATUS_ZOMBIE and abs(p.create_time() - job["ctime"]) < 2
    except Exception:  # noqa: BLE001
        return False


def start_job(args: list[str], label: str) -> None:
    import psutil
    if job_running(load_job()):
        st.toast("Zaten çalışan bir analiz var. Önce bitmesini bekleyin veya durdurun.", icon=":material/hourglass_top:")
        return
    UI_DIR.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-u", str(ROOT / "cfd_tool.py"), *args]
    with open(LOG_FILE, "w", encoding="utf-8") as fh:
        fh.write(f"$ cfd_tool.py {' '.join(args)}\n")
    with open(LOG_FILE, "a", encoding="utf-8") as log:
        proc = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    job = {"pid": proc.pid, "ctime": psutil.Process(proc.pid).create_time(), "label": label,
           "args": args, "started": time.time()}
    JOB_FILE.write_text(json.dumps(job))
    st.session_state["last_job"] = job


def stop_job() -> str:
    """Alt süreç grubunu durdurur; cfd_tool SIGTERM'de mpirun/snappy dahil çocuklarını temizler."""
    import psutil
    job = load_job()
    msg = "Çalışan analiz yok."
    if job_running(job):
        pid = int(job["pid"])
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except ProcessLookupError:
            pass
        for _ in range(50):
            if not job_running(job):
                break
            time.sleep(0.1)
        if job_running(job):
            try:
                os.killpg(os.getpgid(pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
        msg = "Analiz durduruldu."
    # Yedek: /tmp/cfd_work içinde çalışan sahipsiz OpenFOAM süreçlerini temizle
    killed = 0
    for p in psutil.process_iter(["pid", "cwd", "name"]):
        try:
            if p.info["cwd"] and str(p.info["cwd"]).startswith(str(WORK_ROOT)) and p.pid != os.getpid():
                p.kill()
                killed += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    if killed:
        msg += f" ({killed} sahipsiz süreç temizlendi)"
    with open(LOG_FILE, "a", encoding="utf-8") as fh:
        fh.write(f"\n[UI] {msg}\n")
    return msg


def tail_lines(path: Path, n: int = 80) -> list[str]:
    """Dosyanın yalnızca sonundan okur; halka tampon (deque) ile son n satır."""
    if not path.exists():
        return []
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - 64 * 1024))
        data = fh.read().decode("utf-8", errors="replace")
    ring: deque[str] = deque(data.splitlines(), maxlen=n)
    return list(ring)


def lock_holder() -> dict | None:
    try:
        return json.loads(LOCK_FILE.read_text()) if LOCK_FILE.exists() else None
    except Exception:  # noqa: BLE001
        return None


def _iters_from_args(args: list[str]) -> int | None:
    for i, a in enumerate(args):
        if a == "--iter" and i + 1 < len(args):
            try:
                return int(args[i + 1])
            except ValueError:
                return None
    return None


def _last_case_from_log(lines: list[str]) -> str | None:
    for ln in reversed(lines):
        if "runs/" in ln and "report.html" in ln:
            part = ln.split("runs/")[-1]
            return part.split("/report.html")[0].strip()
    return None


# =============================================================================
# canlı panel
# =============================================================================
@st.fragment(run_every=1.0)
def live_panel() -> None:
    job = load_job()
    running = job_running(job)
    lines = tail_lines(LOG_FILE, 80)
    with st.container(border=True, key="card_1"):
        c1, c2 = st.columns([5, 1.2], vertical_alignment="center")
        prog = ui.parse_progress(lines, _iters_from_args(job.get("args", [])) if job else None)
        if running:
            el = time.time() - job["started"]
            badge = ui.pill(f"Çalışıyor · {el:.0f} sn", "run")
        elif job and prog["state"] == "error":
            badge = ui.pill("Hata ile bitti", "err")
        elif job and prog["state"] in ("done", "preflight"):
            badge = ui.pill("Tamamlandı", "ok")
        elif job:
            badge = ui.pill("Durdu", "idle")
        else:
            badge = ui.pill("Boşta", "idle")
        title = job["label"] if job else "Henüz iş başlatılmadı"
        c1.markdown(ui.card_head("Canlı çıktı", title, "terminal") + badge, unsafe_allow_html=True)
        with c2:
            if running and st.button("Durdur", icon=":material/stop_circle:", key="stop_live", use_container_width=True):
                st.toast(stop_job())
        if job and prog["state"] != "preflight":
            html(ui.stepper(prog["stage"], finished=(not running and prog["state"] == "done")))
            if running and prog["batch"]:
                kind, k, n = prog["batch"]
                html(ui.progress(k / max(n, 1), f"{'Optimizasyon' if kind == 'OPT' else 'Tarama'} vakası {k}/{n}",
                                 f"%{100 * k / max(n, 1):.0f}"))
            if running and prog["frac"] is not None:
                html(ui.progress(prog["frac"], f"simpleFoam iterasyon {prog['iter']} / {prog['iters']}",
                                 f"%{100 * prog['frac']:.0f}"))
        st.markdown('<div class="terminal">', unsafe_allow_html=True)
        st.code("\n".join(lines) if lines else "Henüz çıktı yok. Bir analiz başlatın.", language="text")
        st.markdown("</div>", unsafe_allow_html=True)
        if job and not running and lines:
            case = _last_case_from_log(lines)
            if case and (RUNS_DIR / case / "summary.json").exists():
                if st.button(f"Sonuçları aç: {case}", icon=":material/insights:", type="primary",
                             key=f"show_{case}_{job['started']}"):
                    st.session_state["show_report"] = case
                    st.rerun(scope="app")


# =============================================================================
# sonuç paneli (KPI + uyarı + 3B + rapor)
# =============================================================================
def show_report(case: str, height: int = 1000) -> None:
    p = RUNS_DIR / case / "report.html"
    if p.exists():
        st.components.v1.html(ui.dark_report(p.read_text(encoding="utf-8")), height=height, scrolling=True)
    else:
        html(ui.note(f"Rapor bulunamadı: runs/{case}/report.html", "err"))


def case_kpis(case: str) -> None:
    try:
        s = json.loads((RUNS_DIR / case / "summary.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return
    m, stt = s["metrics"], s["settings"]
    conv = "yakınsadı" if m.get("converged") else "iterasyon sınırı"
    if stt["flow"] == "closed":
        items = [("Nusselt", ui.num(m.get("nusselt"), 4), "", f"sıcak duvar {m.get('nusselt_patch', '')}", "#1fa198"),
                 ("Rayleigh", ui.num(stt.get("rayleigh")), "", f"ΔT {ui.num(stt.get('buoy_dt_k'), 3)} K", "#8fa7bd"),
                 ("max |U|", ui.num(m.get("u_max_ms")), "m/s", "kaldırma kaynaklı", "#8c8f97")]
    elif stt["flow"] == "external":
        items = [("Cd", ui.num(m.get("cd")), "", "sürükleme katsayısı", "#1fa198"),
                 ("Fd", ui.num(m.get("fd_n")), "N", "sürükleme kuvveti", "#8fa7bd"),
                 ("Reynolds", ui.num(float(m.get("reynolds") or 0)), "", f"U = {ui.num(stt['velocity_ms'])} m/s", "#8c8f97")]
    else:
        items = [("ΔP toplam", ui.num(m.get("delta_p_total_pa")), "Pa", "ana metrik (enerji kaybı)", "#1fa198"),
                 ("ΔP statik", ui.num(m.get("delta_p_static_pa")), "Pa", "", "#8fa7bd"),
                 ("Debi", ui.num(m.get("flow_lpm")), "L/dk", f"kütle hatası %{ui.num(m.get('mass_err_pct'), 2)}", "#4cae7f")]
    items += [("Hücre", ui.num(int(m.get("mesh_cells") or 0)), "", f"{QUAL_LBL.get(stt['quality'], stt['quality'])} kalite", "#d6a243"),
              ("İterasyon", ui.num(int(m.get("iterations") or 0)), "", conv, "#b0a58f")]
    html(ui.kpis(items))
    extra = []
    if stt.get("model", "incompressible") != "incompressible":
        extra.append(("Model", MODEL_LBL.get(stt["model"], stt["model"]), "", stt.get("solver", ""), "#8c8f97"))
    if m.get("mass_flow_kgs") is not None and stt["flow"] == "internal" and stt.get("model", "incompressible") != "incompressible":
        extra.append(("Kütle debisi", ui.num(m["mass_flow_kgs"]), "kg/s", "", "#4cae7f"))
    if m.get("t_out_k") is not None:
        extra.append(("T çıkış", ui.num(m["t_out_k"], 5), "K", f"ΔT {ui.num(m.get('dt_k'), 3)} K", "#d6a243"))
    if stt["flow"] == "closed" and m.get("wall_heat_w"):
        hot = max(m["wall_heat_w"].items(), key=lambda kv: kv[1])
        extra.append(("Sıcak duvar ısısı", ui.num(hot[1]), "W", f"{hot[0]} · net {ui.num(m.get('heat_w'))} W", "#dc6a5f"))
    elif m.get("heat_w") is not None and abs(m["heat_w"]) > 1e-9:
        extra.append(("Duvar ısısı", ui.num(m["heat_w"]), "W", f"enerji dengesi %{ui.num(m.get('energy_err_pct'), 2)}", "#dc6a5f"))
    if m.get("mach_max") is not None:
        extra.append(("max Mach", ui.num(m["mach_max"], 3), "", f"Ma_ref {ui.num(m.get('mach_ref'), 3)}", "#8fa7bd"))
    if m.get("strouhal") is not None:
        extra.append(("Strouhal", ui.num(m["strouhal"], 4), "", f"Cl rms {ui.num(m.get('cl_rms'), 3)}", "#1fa198"))
    if m.get("torque_nm") is not None:
        extra.append(("Rotor torku", ui.num(m["torque_nm"]), "N·m", f"mil gücü {ui.num(m.get('shaft_power_w'))} W", "#1fa198"))
    if m.get("solid_t_max_k") is not None:
        extra.append(("Katı T max", ui.num(m["solid_t_max_k"], 5), "K",
                      f"ort. {ui.num(m.get('solid_t_avg_k'), 5)} K · yüzey {ui.num(m.get('solid_surface_t_k'), 5)} K", "#dc6a5f"))
        extra.append(("Arayüz ısısı", ui.num(abs(m.get("heat_interface_w") or 0)), "W",
                      f"kaynak {ui.num(m.get('solid_q_w'))} W · Nu {ui.num(m.get('nusselt_body'), 4)}", "#d6a243"))
    if m.get("liquid_volume_m3") is not None:
        extra.append(("Sıvı hacmi", ui.num(m["liquid_volume_m3"] * 1e6, 5), "cm³",
                      f"değişim %{ui.num(m.get('liquid_volume_change_pct'), 3)}", "#4cae7f"))
    if m.get("p_min_abs_pa") is not None:
        extra.append(("p min (mutlak)", ui.num(m["p_min_abs_pa"]), "Pa",
                      f"buhar {ui.num(m.get('p_vapor_pa'))} Pa · σ {ui.num(m.get('cavitation_sigma'), 3)}", "#8fa7bd"))
    conf = s.get("confidence") or {}
    if conf:
        tone = {"Yüksek": "#4cae7f", "Orta": "#d6a243"}.get(conf.get("level"), "#dc6a5f")
        extra.insert(0, ("Güven puanı", f"{conf.get('score', '-')}/100", "", conf.get("level", ""), tone))
    if extra:
        html(ui.kpis(extra))
    if conf.get("reasons"):
        st.caption("Güven puanı düşüşleri: " + " · ".join(conf["reasons"]))
    for a in s.get("advice") or []:
        html(ui.note(f"Tavsiye: {a}", "info"))
    outs = m.get("outlets") or []
    if len(outs) > 1:
        html(ui.kpis([(o["name"], f"%{o['share_pct']:.1f}", "", f"{ui.num(o['flow_lpm'])} L/dk · geri akış %{o['backflow_pct']:.1f}",
                       "#8fa7bd") for o in outs]))
    warns = s.get("warnings") or []
    for w in warns:
        html(ui.note(w, "warn"))
    if not warns:
        html(ui.note("OK: sağlık denetimlerinin tamamı temiz (yakınsama, kütle, Mach, geri akış, y+, enerji).", "ok"))


def export_buttons(case: str, key: str) -> None:
    """PDF / Excel üret (cfd_tool export) ve indir."""
    d = RUNS_DIR / case
    c = st.columns([1, 1, 1, 1], vertical_alignment="bottom")
    for i, (fmt, ext, mime, icon) in enumerate((("--pdf", "pdf", "application/pdf", ":material/picture_as_pdf:"),
                                                 ("--xlsx", "xlsx", "application/vnd.openxmlformats-officedocument."
                                                  "spreadsheetml.sheet", ":material/table_view:"))):
        f = d / f"{case}.{ext}"
        if c[2 * i].button(f"{ext.upper()} oluştur", icon=icon, key=f"{key}_mk_{ext}", use_container_width=True):
            with st.spinner(f"{ext.upper()} hazırlanıyor…"):
                r = subprocess.run([sys.executable, str(ROOT / "cfd_tool.py"), "export", case, fmt], cwd=ROOT,
                                   capture_output=True, text=True, timeout=300)
            if r.returncode != 0:
                st.code((r.stdout + r.stderr)[-1500:], language="text")
        if f.exists():
            c[2 * i + 1].download_button(f"{ext.upper()} indir", f.read_bytes(), file_name=f.name, mime=mime,
                                         key=f"{key}_dl_{ext}", use_container_width=True, icon=":material/download:")


def case_dashboard(case: str, key: str) -> None:
    html(ui.page_head(f"Sonuç · {case}", "Özet metrikler, sağlık denetimleri, etkileşimli 3B sahne ve tam rapor"))
    case_kpis(case)
    export_buttons(case, key)
    t3d, trep = st.tabs([":material/view_in_ar: 3B görünüm", ":material/description: Tam rapor"])
    with t3d:
        result_viewer(case, key)
    with trep:
        show_report(case)


# =============================================================================
# yardımcı listeler
# =============================================================================
def list_geometries() -> list[str]:
    GEOM_DIR.mkdir(exist_ok=True)
    items = sorted(str(p.relative_to(ROOT)) for p in GEOM_DIR.rglob("*")
                   if p.suffix.lower() in (".step", ".stp", ".stl")
                   and not any(part.startswith("_") for part in p.relative_to(GEOM_DIR).parts[:-1]))
    dirs = sorted(str(d.relative_to(ROOT)) for d in GEOM_DIR.iterdir()
                  if d.is_dir() and not d.name.startswith("_") and any(d.glob("*.stl")))
    return items + dirs


def list_scripts() -> list[str]:
    return sorted(str(p.relative_to(ROOT)) for p in GEOM_DIR.glob("*.py"))


def list_cases() -> list[str]:
    if not RUNS_DIR.exists():
        return []
    return sorted((d.name for d in RUNS_DIR.iterdir() if (d / "summary.json").exists()),
                  key=lambda n: -(RUNS_DIR / n / "summary.json").stat().st_mtime)


def _seg(label: str, options: dict, key: str, default: str, help: str | None = None) -> str:
    v = st.segmented_control(label, list(options), format_func=options.get, default=default, key=key,
                             selection_mode="single", help=help, width="stretch")
    return v or default


# =============================================================================
# fizik formu (3 kart)
# =============================================================================
def _idx(options, value) -> int:
    opts = list(options)
    return opts.index(value) if value in opts else 0


def physics_form(prefix: str, quality_default: str) -> list[str]:
    pc = st.columns([2, 3], vertical_alignment="bottom")
    preset = pc[0].selectbox("Hazır ayar", [""] + PS.names(), key=f"{prefix}_preset",
                             format_func=lambda n: "— yok (elle ayarla)" if not n else n,
                             help="Uygulama türüne göre akıllı varsayılanlar; her alan yine elle değiştirilebilir")
    P = PS.PRESETS[preset]["set"] if preset else {}
    if preset:
        pc[1].caption(f"{PS.PRESETS[preset]['desc']} · önerilen sınır koşulu: `{PS.PRESETS[preset]['bc']}`")
    k = f"{prefix}_{preset or 'x'}"   # hazır ayar değişince alanlar yeni varsayılanla yeniden kurulur
    c1, c2, c3 = st.columns(3, gap="medium")
    with c1.container(border=True, key=f"card_{prefix}_2", height="stretch"):
        html(ui.card_head("Akış ve akışkan", "Hız, akış tipi ve fizik modeli", "wind"))
        flow = _seg("Akış tipi", FLOW_LBL, f"{k}_flow", P.get("flow", "internal"),
                    "İç akış: STEP akışkan hacmi veya cidarlı parça · Dış akış: katı cisim (rüzgâr tüneli) · "
                    "Kapalı hacim: giriş/çıkışsız kutu/oda (doğal taşınım, VOF)")
        a, b = st.columns(2)
        fluid = a.selectbox("Akışkan", list(FLUID_LBL), format_func=FLUID_LBL.get, key=f"{k}_fluid",
                            index=_idx(FLUID_LBL, P.get("fluid")))
        model = b.selectbox("Fizik modeli", list(MODEL_LBL), format_func=MODEL_LBL.get, key=f"{k}_model",
                            index=_idx(MODEL_LBL, P.get("model")),
                            help="Sıkıştırılamaz: simpleFoam/pimpleFoam · İdeal gaz: rhoSimpleFoam/rhoPimpleFoam (enerji, "
                                 "ısı transferi) · Yüksek Mach: rhoCentralFoam (transonik/süpersonik, şok) · Otomatik: Mach'a göre")
        turb = st.selectbox("Türbülans modeli", list(TURB_LBL), format_func=TURB_LBL.get, key=f"{k}_turb",
                            index=_idx(TURB_LBL, P.get("turb")),
                            help="Viskozitesiz yalnızca ideal gaz / yüksek Mach modellerinde")
    with c2.container(border=True, key=f"card_{prefix}_3", height="stretch"):
        html(ui.card_head("Geometri ve yönler", "Birim, ağızlar ve akış yönü", "compass"))
        a, b = st.columns(2)
        scale_lbl = a.selectbox("CAD birimi", list(SCALES), key=f"{prefix}_sc")
        if flow == "external":
            fdir = b.selectbox("Akış yönü", DIRS, key=f"{prefix}_fd")
            ind, outd, xf = "", "", "auto"
            q2d = st.toggle("Yarı-2B (uzun silindir/kanat kesiti)", value=bool(P.get("quasi_2d")), key=f"{k}_q2d",
                            help="Açıklık yönünde ince dilim + kayma tünel duvarları: girdap kopması (Strouhal) için hızlı")
            st.caption("Tünel otomatik kurulur: önde 3L, arkada 8L, yanlarda 3L (yüksek Mach: 1L/4L/2L).")
        elif flow == "closed":
            fdir, ind, outd = "+x", "", ""
            xf = _seg("Akışkan hacmi (cidarlı parça)", XF_LBL, f"{prefix}_xf", "auto")
            st.caption("Giriş/çıkış yok: düz duvarlar yönlerine göre wall_px, wall_mx, … olarak ayrılır "
                       "(yön bazlı duvar sıcaklığı için).")
        else:
            fdir = "+x"
            ind = b.selectbox("Giriş yönü", ["otomatik"] + DIRS, key=f"{prefix}_in")
            outd = st.text_input("Çıkış yön(ler)i", "", key=f"{prefix}_out", placeholder="otomatik · örn. +y,-y")
            xf = _seg("Akışkan hacmi (cidarlı parça)", XF_LBL, f"{prefix}_xf", "auto",
                      "Otomatik: delikli düz uçlu (içi boş) parçada iç hacmi çıkarır · Zorla · Kapalı: STEP zaten akışkan hacmi")
        simp = _seg("Sadeleştirme", SIMP_LBL, f"{prefix}_simp", "auto",
                    "Otomatik: diş/vida yüzeyleri, küçük radyus ve pahlar · Tam: küçük delikler de kapanır · "
                    "Kapalı: geometri olduğu gibi (yalnızca STEP)")
        ssize = st.number_input("Sadeleştirme eşiği [mm] (0: otomatik)", 0.0, 1000.0, 0.0, 0.1,
                                key=f"{prefix}_ssize", disabled=simp == "off",
                                help="Bu boyuttan küçük radyus/pah (Tam modda delik çapı) kaldırılır")
    with c3.container(border=True, key=f"card_{prefix}_4", height="stretch"):
        html(ui.card_head("Ağ ve çözücü", "Kalite, iterasyon ve kaynaklar", "cpu"))
        qual = _seg("Ağ kalitesi", QUAL_LBL, f"{k}_q", P.get("quality", quality_default),
                    "Hızlı: opt/tarama · Orta: tasarım kararı · İnce: son doğrulama (sınır tabakası)")
        iters = st.number_input("İterasyon", 20, 20000, int(P.get("iters", 500 if quality_default != "fast" else 300)),
                                50, key=f"{k}_it")
        with st.expander("Gelişmiş ayarlar", icon=":material/tune:"):
            a, b = st.columns(2)
            cores = a.text_input("Çekirdek", "auto", key=f"{prefix}_cores")
            timeout = b.number_input("Timeout [sn] (0: otomatik)", 0, 36000, 0, 60, key=f"{prefix}_to")
            rho = a.number_input("ρ [kg/m³] (0: varsayılan)", 0.0, 20000.0, 0.0, key=f"{prefix}_rho")
            nu = b.number_input("ν [m²/s] (0: varsayılan)", 0.0, 1.0, 0.0, format="%.3e", key=f"{prefix}_nu")
            mpar = _seg("Paralel ağ (snappyHexMesh)", MPAR_LBL, f"{prefix}_mpar", "auto",
                        "Otomatik: >60k hücre ve >1 çekirdekte MPI ile paralel ağ")
            force = st.toggle("Önbelleği yok say (--force)", key=f"{prefix}_force")
            fscale = st.toggle("Birim sigortasını atla (--force-scale)", key=f"{prefix}_fs")
    args = bc_form(prefix, flow, model, P, k)
    args += ["--flow", flow, "--fluid", fluid, "--quality", qual, "--turb", turb,
             "--iter", str(int(iters)), "--scale", f"{SCALES[scale_lbl]:g}"]
    if model != "incompressible":
        args += ["--model", model]
    if flow == "external":
        args.append(f"--flow-dir={fdir}")
        if q2d:
            args.append("--quasi-2d")
    elif flow == "internal":
        if ind and ind != "otomatik":
            args.append(f"--inlet-dir={ind}")
        if outd.strip():
            args.append(f"--outlet-dir={outd.strip()}")
    if flow != "external" and xf != "auto":
        args += ["--extract-fluid", xf]
    if simp != "auto":
        args += ["--simplify", simp]
    if ssize and simp != "off":
        args += ["--simplify-size", f"{ssize:g}"]
    if mpar != "auto":
        args += ["--mesh-parallel", mpar]
    args += ["--cores", cores or "auto"]
    if timeout:
        args += ["--timeout", str(int(timeout))]
    if rho:
        args += ["--rho", f"{rho:g}"]
    if nu:
        args += ["--nu", f"{nu:g}"]
    if force:
        args.append("--force")
    if fscale:
        args.append("--force-scale")
    return args


def bc_form(prefix: str, flow: str, model: str, P: dict | None = None, k: str | None = None) -> list[str]:
    """2. satır: sınır koşulları | ısıl + zamana bağlı + dönen bölge; 3. satır: gelişmiş fizik. CLI argümanları."""
    P, k = P or {}, k or prefix
    args: list[str] = []
    c1, c2 = st.columns(2, gap="medium")
    with c1.container(border=True, key=f"card_{prefix}_14", height="stretch"):
        html(ui.card_head("Sınır koşulları", "Giriş: hız, debi, basınç farkı, fan eğrisi · çıkış basınçları", "login"))
        if flow == "closed":
            html(ui.note("Kapalı hacimde giriş/çıkış yoktur: akış kaldırma kuvvetiyle (sıcak/soğuk duvar) veya "
                         "serbest yüzeyle (VOF) oluşur. Yerçekimi zorunludur.", "info"))
            grav = st.text_input("Yerçekimi yönü", "-z", key=f"{prefix}_gravc",
                                 help="-z (aşağı = -z) veya vektör 0,0,-9.81 [m/s²]")
            args += ["--gravity", (grav or "-z").strip()]
        elif flow == "external":
            mode = _seg("Serbest akış", EXT_BC_LBL, f"{prefix}_bcx", "vel")
            if mode == "mach":
                v = st.number_input("Mach sayısı", 0.05, 10.0, 2.0, 0.1, key=f"{prefix}_mach",
                                    help="Hız = Ma × ses hızı(T_giriş). Ma ≥ 0.7: Yüksek Mach modeli önerilir")
                args += ["--mach", f"{v:g}"]
            else:
                v = st.number_input("Hız [m/s]", 0.001, 5000.0, 10.0, 0.5, key=f"{prefix}_velx")
                args += ["--vel", f"{v:g}"]
        else:
            mode = _seg("Giriş koşulu", BC_LBL, f"{prefix}_bc", "vel",
                        "Hız: sabit giriş hızı · Debi: hacimsel/kütlesel debi (çoklu girişte alan oranında) · "
                        "Basınç farkı: giriş toplam basıncı − çıkış basıncı, debi sonuç olarak çıkar · "
                        "Fan eğrisi: debi-basınç eğrisi, çalışma noktası sonuçtan okunur")
            a, b = st.columns([3, 2])
            if mode == "flow":
                q = a.number_input("Debi", 1e-9, 1e9, 10.0, format="%.6g", key=f"{prefix}_q")
                unit = b.selectbox("Birim", FLOW_UNITS, key=f"{prefix}_qu")
                args += ["--flow-rate", f"{q:g}{unit}"]
            elif mode == "dp":
                dp = a.number_input("ΔP [Pa]", 1e-6, 1e9, 250.0, format="%.6g", key=f"{prefix}_dp")
                dpt = b.selectbox("Giriş basıncı", ["total", "static"], key=f"{prefix}_dpt",
                                  format_func={"total": "Toplam (rezervuar)", "static": "Statik"}.get)
                args += ["--dp", f"{dp:g}", "--dp-type", dpt]
            elif mode == "fan":
                fc = st.text_input("Fan eğrisi (debi L/dk : basınç Pa)", "0:300,20:200,40:0", key=f"{prefix}_fan",
                                   help="Üretici eğrisi noktaları; kapalı vanada (0 debi) en yüksek basınç")
                args += ["--fan-curve", fc.replace(" ", "")]
            else:
                v = a.number_input("Hız [m/s]", 0.001, 5000.0, 2.0, 0.1, key=f"{prefix}_vel")
                args += ["--vel", f"{v:g}"]
            op = st.text_input("Çıkış basınçları [Pa, gösterge]", "", key=f"{prefix}_op",
                               placeholder="boş: hepsi 0 · örn. 150 veya outlet_1=200,outlet_2=0")
            if op.strip():
                args += ["--outlet-p", op.strip().replace(" ", "")]
    with c2.container(border=True, key=f"card_{prefix}_15", height="stretch"):
        html(ui.card_head("Isıl, zaman ve dönen bölge", "Enerji, kaldırma, zamana bağlı çözüm, MRF/AMI", "thermostat"))
        comp = model != "incompressible"
        a, b, c = st.columns(3)
        t_in = a.number_input("T giriş/başlangıç [K]", 1.0, 5000.0, 293.15, 1.0, key=f"{prefix}_tin")
        p_op = b.number_input("p çalışma [Pa, mutlak]", 1.0, 1e9, 101325.0, 1000.0, key=f"{prefix}_pop")
        wall = c.selectbox("Duvar ısıl", list(WALL_LBL), format_func=WALL_LBL.get, key=f"{prefix}_wall",
                           help="Sıcaklık/ısı akısı enerji denklemini açar (model otomatik ideal gaza geçer) · "
                                "Yön bazlı: düz duvarlara ayrı sıcaklık (sıcak/soğuk duvar)")
        if wall == "t":
            tw = st.number_input("Duvar sıcaklığı [K]", 1.0, 5000.0, 350.0, 1.0, key=f"{prefix}_tw")
            args += ["--wall-t", f"{tw:g}"]
        elif wall == "q":
            qw = st.number_input("Isı akısı [W/m²] (+: akışkana)", -1e8, 1e8, 1000.0, 100.0, key=f"{prefix}_qw")
            args += ["--wall-q", f"{qw:g}"]
        elif wall == "map":
            wm = st.text_input("Yön bazlı duvar sıcaklıkları [K]", "-x=310,+x=290", key=f"{prefix}_wmap",
                               help="Düz duvar yönü = sıcaklık; verilmeyen duvarlar adyabatik")
            args += ["--wall-t", wm.replace(" ", "")]
        if comp or wall != "adiabatic" or abs(t_in - 293.15) > 1e-9 or abs(p_op - 101325.0) > 1e-6:
            args += ["--t-in", f"{t_in:g}", "--p-op", f"{p_op:g}"]
        if flow == "internal":
            grav = st.text_input("Yerçekimi / kaldırma kuvveti (boş: yok)", "", key=f"{prefix}_grav",
                                 placeholder="örn. -z · karışık taşınım (buoyantSimpleFoam)")
            if grav.strip():
                args += ["--gravity", grav.strip()]
        a, b, c = st.columns([1.2, 1, 1], vertical_alignment="bottom")
        trans = a.toggle("Zamana bağlı", key=f"{k}_tr", value=bool(P.get("transient")),
                         help="pimpleFoam / rhoPimpleFoam (Yüksek Mach, AMI, VOF zaten zamana bağlı)")
        t_end = b.number_input("Süre [s] (0: oto)", 0.0, 1e6, 0.0, format="%.4g", key=f"{prefix}_tend",
                               disabled=not trans and model != "highmach")
        co = c.number_input("maxCo (0: oto)", 0.0, 20.0, float(P.get("max_co", 0.0)), 0.1, key=f"{k}_co",
                            disabled=not trans and model != "highmach")
        if trans:
            args.append("--transient")
        if (trans or model == "highmach") and t_end:
            args += ["--end-time", f"{t_end:g}"]
        if (trans or model == "highmach") and co:
            args += ["--max-co", f"{co:g}"]
        if flow != "closed":
            tab = st.text_input("Zamanla değişen giriş (yalnızca zamana bağlı)", "", key=f"{prefix}_itab",
                                disabled=not trans, placeholder="rampa:0.5 · 0:0,1:1,2:0.5 (t:çarpan) · puls:0.2,5 (genlik,Hz)")
            if trans and tab.strip():
                args += ["--inlet-table", tab.replace(" ", "")]
        with st.expander("Dönen bölge (MRF / AMI)", icon=":material/autorenew:"):
            a, b = st.columns(2)
            rpm = a.number_input("Devir [dev/dk] (0: kapalı)", -1e6, 1e6, 0.0, 100.0, key=f"{prefix}_rpm")
            axis = b.text_input("Eksen", "", key=f"{prefix}_rax", placeholder="oto · x, -y, 0,0,1")
            org = a.text_input("Merkez [model birimi]", "", key=f"{prefix}_rorg", placeholder="oto · 0,0,0")
            rad = b.number_input("Yarıçap (0: oto)", 0.0, 1e6, 0.0, key=f"{prefix}_rrad")
            ln = a.number_input("Boy (0: oto)", 0.0, 1e6, 0.0, key=f"{prefix}_rlen")
            rmode = _seg("Yöntem", ROT_LBL, f"{prefix}_rmode", "mrf",
                         "MRF: dönen çerçeve, kararlı ve hızlı · AMI: ağ gerçekten döner (rotor-stator etkileşimi, "
                         "zamana bağlı, daha yavaş)")
            if rpm:
                args += ["--rpm", f"{rpm:g}"]
                if axis.strip():
                    args.append(f"--rot-axis={axis.strip()}")
                if org.strip():
                    args.append(f"--rot-origin={org.strip()}")
                if rad:
                    args += ["--rot-radius", f"{rad:g}"]
                if ln:
                    args += ["--rot-length", f"{ln:g}"]
                if rmode != "mrf":
                    args += ["--rot-mode", rmode]
    with st.container(border=True, key=f"card_{prefix}_17"):
        html(ui.card_head("Gelişmiş fizik", "Pürüzlülük, gözenekli bölge, iki faz (VOF), eşlenik ısı (CHT), "
                                            "devam / başlangıç alanı", "science"))
        c = st.columns(4, gap="medium")
        rough = c[0].number_input("Duvar pürüzü ks [mm] (0: pürüzsüz)", 0.0, 100.0, float(P.get("roughness", 0.0)),
                                  0.005, format="%.4g", key=f"{k}_rough",
                                  help="Türbülanslı modelde duvar fonksiyonuna eklenir (çelik ~0.045, döküm ~0.26). "
                                       "k-ε önerilir")
        if rough:
            args += ["--roughness", f"{rough:g}"]
        por = c[1].text_input("Gözenekli bölge (filtre / ızgara)", "", key=f"{prefix}_por",
                              disabled=flow == "closed",
                              placeholder="box=x0,y0,z0,x1,y1,z1;dp=50@1,180@2 (Pa@m/s) veya ;d=1e7;f=100",
                              help="Kutu model biriminde; d/f katsayıları veya hız-basınç eğrisi (otomatik uydurma)")
        if por.strip() and flow != "closed":
            args += ["--porous", por.replace(" ", "")]
        vof = c[2].text_input("İki faz su/hava (VOF)", "", key=f"{prefix}_vof", disabled=flow == "external",
                              placeholder="box=-50,-50,-50,50,50,-10;inlet=water",
                              help="Başlangıç su kutusu (model birimi) ve giriş fazı; yerçekimi gerekir (interFoam)")
        if vof.strip() and flow != "external":
            args += ["--vof", vof.replace(" ", "")]
            if flow == "internal" and "--gravity" not in args:
                args += ["--gravity", "-z"]
        solid = c[3].selectbox("Eşlenik ısı: cisim malzemesi", list(SOLID_LBL), format_func=SOLID_LBL.get,
                               key=f"{prefix}_solid", disabled=flow != "external",
                               help="Dış akışta cisim ısı ileten katı bölge olur (chtMultiRegionSimpleFoam)")
        sq = c[3].number_input("Katıda üretilen ısı [W]", 0.0, 1e7, 0.0, 0.1, key=f"{prefix}_sq",
                               disabled=flow != "external" or not solid)
        if solid and flow == "external":
            args += ["--solid", solid, "--solid-q", f"{sq:g}"]
        c = st.columns([1, 2], vertical_alignment="bottom")
        resume = c[0].toggle("Önceki çözümden devam (--resume)", key=f"{prefix}_resume",
                             help="Aynı vaka adının son zaman klasöründen ve ağından devam eder (ek iterasyon)")
        init = c[1].text_input("Başlangıç alanı başka vakadan (mapFields)", "", key=f"{prefix}_init",
                               placeholder="vaka adı · örn. kanal_fast (kaba ağ çözümünü ince ağa eşle)")
        if resume:
            args.append("--resume")
        elif init.strip():
            args += ["--init-from", init.strip()]
    return args


# =============================================================================
# kenar çubuğu ve üst bar
# =============================================================================
def status_now() -> tuple[str, str]:
    job = load_job()
    if job_running(job):
        return f"Çalışıyor · {job['label']}", "run"
    h = lock_holder()
    if h:
        return f"Terminalde: {h.get('case', '?')}", "warn"
    return "Motor hazır", "ok"


def topbar() -> None:
    txt, tone = status_now()
    n_cases = len(list_cases())
    html(ui.topbar(ui.pill(txt, tone), [("OpenFOAM", "v2406"), ("Çözücü", "CPU"), ("Vaka", str(n_cases))]))


def sidebar() -> None:
    with st.sidebar:
        html(f'<div class="cfd-brand" style="margin:.2rem 0 1rem"><div class="logo">{ui.LOGO_SVG}</div><div>'
             '<div class="name">CFD_ENGINE</div><div class="sub">yerel · çevrimdışı · GPU gerekmez</div></div></div>')
        job = load_job()
        txt, tone = status_now()
        rows = []
        if job_running(job):
            rows.append(("Süre", f"{time.time() - job['started']:.0f} sn"))
        rows.append(("Arşivdeki vaka", str(len(list_cases()))))
        rows.append(("Geometri", str(len(list_geometries()))))
        html('<div class="side-title">Durum</div>' + ui.side_card(rows, f'<div style="margin-bottom:.5rem">{ui.pill(txt, tone)}</div>'))
        if job_running(job):
            st.write("")
            if st.button("Analizi durdur", icon=":material/stop_circle:", use_container_width=True, key="stop_side"):
                st.toast(stop_job())
        html('<div class="side-title">Bakım</div>')
        if st.button("Geçici dosyaları temizle", icon=":material/cleaning_services:", use_container_width=True):
            r = subprocess.run([sys.executable, str(ROOT / "cfd_tool.py"), "clean", "--temp-only"], cwd=ROOT,
                               capture_output=True, text=True, timeout=120)
            st.toast((r.stdout or r.stderr).strip().splitlines()[-1] if (r.stdout or r.stderr) else "Temizlendi")
        days = st.number_input("Ağır klasör yaşı [gün]", 1, 365, 7)
        if st.button("Eski ağları sil", icon=":material/delete_sweep:", use_container_width=True,
                     help="report.html ve summary.json korunur"):
            r = subprocess.run([sys.executable, str(ROOT / "cfd_tool.py"), "clean", "--days", str(days)], cwd=ROOT,
                               capture_output=True, text=True, timeout=300)
            st.toast(r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "Tamam")
        html('<div class="side-foot"><div>Terminal</div><code>cfd.bat run &lt;dosya&gt; --vel 2</code>'
             '<div style="margin-top:.5rem">Belgeler</div><code>USAGE.md</code> <code>ROUTER.md</code></div>')


# =============================================================================
# 1. analiz
# =============================================================================
def tab_run() -> None:
    html(ui.page_head("Tekli analiz", "Geometriyi seçin veya yükleyin, 3B önizleyin, ardından analizi başlatın"))
    with st.container(border=True, key="card_5"):
        html(ui.card_head("Geometri", "STEP: akışkan hacmi, cidarlı parça veya dış akış cismi · klasör: inlet/outlet/wall STL", "cube"))
        c1, c2 = st.columns([3, 2], gap="medium", vertical_alignment="bottom")
        with c2:
            up = st.file_uploader("Dosya yükle", type=["step", "stp", "stl"], label_visibility="collapsed")
            if up is not None and st.session_state.get("uploaded_id") != up.file_id:
                GEOM_DIR.mkdir(exist_ok=True)
                dst = GEOM_DIR / Path(up.name).name
                dst.write_bytes(up.getbuffer())
                st.session_state["uploaded_id"] = up.file_id
                st.session_state["run_src"] = str(dst.relative_to(ROOT))
                st.session_state["auto_preview"] = True
        with c1:
            geoms = list_geometries()
            if st.session_state.get("run_src") not in geoms:
                st.session_state.pop("run_src", None)
            src = st.selectbox("Geometri dosyası (geometries/)", geoms, index=0 if geoms else None, key="run_src",
                               format_func=lambda s: s.replace("geometries/", ""))
    args = physics_form("run", "medium")
    with st.container(border=True, key="card_6"):
        c = st.columns([2.2, 1, 1, 1.2], gap="small", vertical_alignment="bottom")
        name = c[0].text_input("Vaka adı", "", key="run_name", placeholder="boş: dosya adı")
        mstudy = c[0].toggle("Ağ bağımsızlığı çalışması (3 ağ + GCI)", key="run_ms",
                             help="Aynı vakayı hücre boyutu ×1.96 / ×1.4 / ×1.0 ile çözer; Celik GCI belirsizliği raporlanır")
        if not src:
            html(ui.note("geometries/ klasörüne bir .step dosyası koyun veya yukarıdan yükleyin.", "info"))
            return
        base = ["run", src, *args] + (["--name", name] if name.strip() else [])
        st.session_state["run_base"] = base   # Asistan sekmesi analizi bu formdan başlatır
        if c[1].button("3B önizleme", icon=":material/view_in_ar:", use_container_width=True) \
                or st.session_state.pop("auto_preview", False):
            run_preview(src, args)
        if c[2].button("Ön kontrol", icon=":material/fact_check:", use_container_width=True,
                       help="~2 sn: kapalı katı, birim, ağızlar, locationInMesh"):
            start_job(base + ["--dry-run"], f"ön kontrol · {Path(src).name}")
        if c[3].button("Analizi başlat", icon=":material/play_arrow:", type="primary", use_container_width=True):
            if mstudy:
                start_job(base + ["--mesh-study"], f"ağ bağımsızlığı · {name or Path(src).stem}")
            else:
                start_job(base, f"analiz · {name or Path(src).stem}")
    ms_html = RUNS_DIR / f"{(name.strip() or Path(src).stem)}_mesh_study.html"
    if mstudy and ms_html.exists():
        with st.expander("Son ağ bağımsızlığı raporu", icon=":material/grid_on:"):
            st.components.v1.html(ui.dark_report(ms_html.read_text(encoding="utf-8")), height=620, scrolling=True)
    pv = st.session_state.get("preview")
    if pv and pv["src"] == src and not pv.get("asst"):
        render_preview(pv)
    batch_card()


def batch_card() -> None:
    with st.expander("Toplu vaka (CSV): her satır bir analiz, paralel çözüm + toplu Excel", icon=":material/table_rows:"):
        st.caption("Sütunlar: name, source ve CLI seçenek adları (vel, flow_rate, dp, model, fluid, quality, turb, iter, "
                   "wall_t, solid, …). Ayırıcı ; veya , · # ile başlayan satırlar yorum. Örnek: docs/ornek_vakalar.csv")
        c = st.columns([2.4, 1, 1, 1.2], vertical_alignment="bottom")
        up = c[0].file_uploader("Vaka dosyası (.csv)", type=["csv"], key="batch_up")
        par = c[1].text_input("Eşzamanlı vaka", "auto", key="batch_par")
        force = c[2].toggle("Önbelleği yok say", key="batch_force")
        sample = ROOT / "docs" / "ornek_vakalar.csv"
        if sample.exists():
            c[3].download_button("Örnek CSV", sample.read_bytes(), file_name="ornek_vakalar.csv", mime="text/csv",
                                 icon=":material/download:", use_container_width=True)
        if up is not None:
            UI_DIR.mkdir(parents=True, exist_ok=True)
            dst = UI_DIR / Path(up.name).name
            dst.write_bytes(up.getbuffer())
            try:
                import pandas as pd
                st.dataframe(pd.read_csv(dst, sep=None, engine="python", comment="#"), hide_index=True,
                             use_container_width=True, height=200)
            except Exception as e:  # noqa: BLE001
                html(ui.note(f"CSV önizlenemedi: {e}", "warn"))
            if st.button("Toplu işi başlat", icon=":material/rocket_launch:", type="primary", key="batch_go"):
                start_job(["batch", str(dst.relative_to(ROOT)), "--parallel", (par or "auto").strip()]
                          + (["--force"] if force else []), f"toplu · {dst.stem}")
            out = RUNS_DIR / f"{dst.stem}_batch.xlsx"
            if out.exists():
                st.download_button("Toplu sonuç (Excel)", out.read_bytes(), file_name=out.name, icon=":material/table_view:",
                                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def run_preview(src: str, args: list[str], store: str = "preview") -> None:
    """Kilitsiz ön uçuş + 3B önizleme verisi (çalışan analizi etkilemez)."""
    UI_DIR.mkdir(parents=True, exist_ok=True)
    npz = UI_DIR / ("preview.npz" if store == "preview" else f"{store}.npz")
    npz.unlink(missing_ok=True)
    cmd = [sys.executable, str(ROOT / "cfd_tool.py"), "run", src, *args, "--preview-out", str(npz)]
    with st.spinner("Geometri hazırlanıyor (izole CAD alt süreci)…"):
        try:
            r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=240)
            log, ok = (r.stdout + r.stderr).strip(), r.returncode == 0 and npz.exists()
        except subprocess.TimeoutExpired:
            log, ok = "Önizleme 240 sn içinde bitmedi (çok büyük geometri?).", False
    st.session_state[store] = {"src": src, "npz": str(npz), "log": log, "ok": ok, "t": time.time(),
                               "args": " ".join(args)}


def render_preview(pv: dict, kp: str = "pv") -> None:
    from core import view3d as V
    with st.container(border=True, key="card_7" if kp == "pv" else f"card_7_{kp}"):
        html(ui.card_head("Geometri önizleme", Path(pv["src"]).name + " · yamalar, ağızlar ve akış yönü", "layers"))
        if not pv["ok"]:
            html(ui.note("HATA: Ön kontrol başarısız; ayrıntı aşağıda. Ayarları değiştirip tekrar önizleyin.", "err"))
            st.code(pv["log"][-3000:], language="text")
            return
        try:
            data = V.load_preview(pv["npz"])
        except Exception as e:  # noqa: BLE001
            html(ui.note(f"Önizleme verisi okunamadı: {e}", "err"))
            return
        meta = data["meta"]
        html(ui.kpis([(k, v, "", "", "#383c44") for k, v in V.preview_facts(meta).items()], compact=True))
        for w in meta.get("notes", []):
            html(ui.note(w, "info"))
        for w in meta.get("warnings", []):
            html(ui.note(w, "warn"))
        ghost = "ghost_v" in data and st.toggle("Orijinal parçayı yarı saydam göster", True, key=f"{kp}_ghost")
        st.plotly_chart(V.preview_figure(data, show_ghost=ghost), config={"displaylogo": False}, key=f"{kp}_chart")
        rows = V.preview_table(meta)
        if rows:
            st.dataframe(rows, hide_index=True, use_container_width=True)
        with st.expander("Ön kontrol çıktısı (şeffaflık kutusu)", icon=":material/terminal:"):
            st.code(pv["log"][-4000:], language="text")
            st.caption(f"Ayarlar: {pv['args']}")


# =============================================================================
# 0. asistan (CFD bilmeyen kullanıcı: Türkçe anlatım -> sorular -> gerekçeli öneri -> onaylı uygulama)
# =============================================================================
_MISSING = "__yok__"
# asistan alanı -> Analiz formundaki widget anahtarı. "{k}" hazır ayara bağlı önek (run_<preset|x>).
FORM_KEYS = {"flow": "{k}_flow", "fluid": "{k}_fluid", "model": "{k}_model", "turb": "{k}_turb", "quality": "{k}_q",
             "iters": "{k}_it", "transient": "{k}_tr", "roughness": "{k}_rough", "quasi_2d": "{k}_q2d",
             "scale": "run_sc", "flow_dir": "run_fd", "inlet_dir": "run_in", "outlet_dir": "run_out", "bc": "run_bc",
             "vel": "run_vel", "q": "run_q", "qu": "run_qu", "dp": "run_dp", "bc_ext": "run_bcx", "vel_ext": "run_velx",
             "mach": "run_mach", "t_in": "run_tin", "p_op": "run_pop", "wall": "run_wall", "wall_t": "run_tw",
             "wall_q": "run_qw", "wall_map": "run_wmap", "gravity_c": "run_gravc", "gravity": "run_grav",
             "rpm": "run_rpm", "rot_axis": "run_rax", "rot_mode": "run_rmode", "vof": "run_vof", "solid": "run_solid",
             "solid_q": "run_sq", "rho": "run_rho", "nu": "run_nu", "src": "run_src", "name": "run_name"}
INT_FIELDS = {"iters"}
FLOAT_FIELDS = {"vel", "q", "dp", "vel_ext", "mach", "t_in", "p_op", "wall_t", "wall_q", "rpm", "roughness", "solid_q",
                "rho", "nu"}


def _form_prefix() -> tuple[str, dict]:
    preset = st.session_state.get("run_preset") or ""
    return f"run_{preset or 'x'}", (PS.PRESETS[preset]["set"] if preset else {})


def form_state() -> tuple[dict, dict, dict]:
    """Analiz formunun şu anki değerleri, her alanın kökeni ('elle', 'hazır ayar', 'asistan', 'varsayılan') ve
    alan -> widget anahtarı. Elle değiştirilen alanlar asistan önerisinde varsayılan olarak SEÇİLMEZ."""
    k, P = _form_prefix()
    ss = st.session_state
    applied = ss.get("asst_applied", {})
    geoms = list_geometries()
    cur, origin, keys = {}, {}, {}
    for f, (_lbl, dflt) in AS.FIELDS.items():
        key = FORM_KEYS[f].format(k=k)
        keys[f] = key
        base = P.get(f, dflt)
        if f == "src":
            base = geoms[0] if geoms else None
        v = ss.get(key, base)
        cur[f] = v
        if key in applied and applied[key] == v:
            origin[f] = "asistan"
        elif f in P and v == P[f]:
            origin[f] = "hazır ayar"
        elif key in ss and v != base:
            origin[f] = "elle"
        else:
            origin[f] = "varsayılan"
    return cur, origin, keys


def _coerce(field: str, v):
    if field in INT_FIELDS:
        return int(v)
    if field in FLOAT_FIELDS:
        return float(v)
    return v


def _asst_apply(fields: list[str], values: dict) -> None:
    """on_click geri çağrısı: seçili alanları forma yazar (widget'lar oluşmadan önce) ve geri alma kaydı tutar."""
    _cur, _org, keys = form_state()
    ss = st.session_state
    undo = {}
    applied = dict(ss.get("asst_applied", {}))
    for f in fields:
        key = keys[f]
        undo[key] = ss[key] if key in ss else _MISSING
        val = _coerce(f, values[f])
        ss[key] = val
        applied[key] = val
    ss["asst_undo"] = undo
    ss["asst_applied"] = applied
    ss["asst_msg"] = f"{len(fields)} ayar Analiz formuna uygulandı. İşaretlemediğiniz ayarlar olduğu gibi kaldı."


def _asst_undo() -> None:
    ss = st.session_state
    applied = dict(ss.get("asst_applied", {}))
    for key, v in (ss.get("asst_undo") or {}).items():
        if v == _MISSING:
            ss.pop(key, None)
        else:
            ss[key] = v
        applied.pop(key, None)
    ss["asst_applied"] = applied
    ss["asst_undo"] = None
    ss["asst_msg"] = "Geri alındı: form, uygulamadan önceki haline döndü."


def _asst_state() -> dict:
    if "asst" not in st.session_state:
        st.session_state["asst"] = AS.new_state()
    return st.session_state["asst"]


def _probe_cached(src: str) -> tuple[dict | None, str]:
    from core import CFDError
    from core.cad import probe_geometry
    p = ROOT / src
    sig = f"{src}:{p.stat().st_mtime if p.exists() else 0}"
    cache = st.session_state.setdefault("asst_probe_cache", {})
    if sig not in cache:
        try:
            cache[sig] = (probe_geometry(str(p)), "")
        except CFDError as e:
            cache[sig] = (None, f"{e.reason} {e.hint}".strip())
        except Exception as e:  # noqa: BLE001 - arayüz asla çökmez
            cache[sig] = (None, f"{type(e).__name__}: {e}")
    return cache[sig]


def _question_widget(q: dict, n: int) -> None:
    """Tek soruyu (seçim / sayı / miktar+birim / yön+sıcaklık) çizer; Cevapla / Bilmiyorum."""
    stt = _asst_state()
    kq = f"asst_q_{q['id']}_{n}"
    with st.container(border=True, key=f"card_asst_q_{n}"):
        html(ui.card_head("Eksik bilgi", f"{len(AS.questions(stt))} soru kaldı", "chat"))
        st.markdown(f"**{q['text']}**")
        if q["why"]:
            st.caption(q["why"])
        val, unit = None, None
        if q["kind"] == "choice":
            keys = [k for k, _ in q["options"]]
            lbl = dict(q["options"])
            val = st.radio("Seçim", keys, index=keys.index(q["default"]) if q["default"] in keys else 0,
                           format_func=lbl.get, key=kq, label_visibility="collapsed")
        elif q["kind"] == "number":
            val = st.number_input("Değer", value=float(q["default"]), key=kq, format="%.6g",
                                  label_visibility="collapsed")
        elif q["kind"] == "quantity":
            c = st.columns([2, 2])
            val = c[0].number_input("Değer", value=float(q["default"]), key=kq, format="%.6g", min_value=0.0)
            units = [u for u, _ in q["units"]]
            unit = c[1].selectbox("Birim", units, index=units.index(q["unit_default"]) if q["unit_default"] in units
                                  else 0, format_func=dict(q["units"]).get, key=kq + "_u")
        elif q["kind"] == "dir_temp":
            c = st.columns([2, 1.5, 1])
            keys = [k for k, _ in q["options"]]
            d0 = q["default"][0]
            dsel = c[0].selectbox("Duvar", keys, index=keys.index(d0) if d0 in keys else 0,
                                  format_func=dict(q["options"]).get, key=kq + "_d")
            tv = c[1].number_input("Sıcaklık", value=float(q["default"][1]), key=kq, format="%.6g")
            unit = c[2].selectbox("Birim", ["C", "K"], format_func={"C": "°C", "K": "K"}.get, key=kq + "_u")
            val = (dsel, tv)
        b = st.columns([1, 1, 3])
        if b[0].button("Cevapla", icon=":material/check:", type="primary", key=kq + "_ok", use_container_width=True):
            st.session_state["asst"] = AS.answer(stt, q["id"], val, unit)
            st.rerun()
        if b[1].button("Bilmiyorum", icon=":material/help:", key=kq + "_idk", use_container_width=True,
                       help=f"Makul bir değer kullanılır ve 'varsayıldı' diye işaretlenir: {q['default_label']}"):
            st.session_state["asst"] = AS.answer_unknown(stt, q["id"])
            st.rerun()
        b[2].caption(f"Bilmiyorsanız: {q['default_label']} (varsayıldı olarak işaretlenir)")


def _proposal_card(prop: dict) -> None:
    s = dict(prop["settings"])
    s.update(st.session_state.get("asst_extra") or {})
    cur, origin, _keys = form_state()
    rows = AS.diff_rows(cur, s, origin)
    for r in rows:   # geometri seçimini kullanıcı bu sekmede açıkça yaptı -> onay kutusu işaretli gelir
        if r["field"] == "src":
            r["apply"] = True
    est = prop["estimates"]
    with st.container(border=True, key="card_asst_prop"):
        html(ui.card_head("Hazır: şunu yapacağım", "Her seçimin gerekçesi aşağıda; ayarlar onayınızla Analiz formuna "
                                                   "yazılır", "check"))
        items = [("Reynolds", ui.num(est.get("Re", 0)), "", "akış rejimi", "#1fa198"),
                 ("Mach", ui.num(est.get("Ma", 0), 3), "", "sıkıştırılabilirlik", "#8fa7bd"),
                 ("Hız ölçeği", ui.num(est.get("U", 0), 4), "m/s", "", "#4cae7f"),
                 ("Tahmini süre", f"~{est.get('minutes', '?')}", "dk", "CPU, kaba tahmin", "#d6a243")]
        if est.get("Ra"):
            items.insert(0, ("Rayleigh", f"{est['Ra']:.2e}".replace(".", ","), "", "doğal taşınım", "#1fa198"))
        html(ui.kpis(items, compact=True))
        for r in prop["reasons"]:
            st.markdown(f"- {r}")
        for a in prop["assumptions"]:
            html(ui.note(f"VARSAYILDI: {a}", "info"))
        for n in prop["notes"]:
            html(ui.note(n, "warn" if n.startswith("KAPSAM") else "info"))
        for w in AS.conflict_warnings(cur, s, origin):
            html(ui.note(f"DİKKAT: {w}", "warn"))
        st.write("")
        if not rows:
            html(ui.note("OK: Analiz formu zaten bu ayarlarda; değiştirilecek bir şey yok.", "ok"))
        else:
            st.markdown(f"**Analiz formuyla karşılaştırma — {len(rows)} farklılık** "
                        "(✋ = sizin elle girdiğiniz / hazır ayardan gelen değer; işaretlemezseniz korunur)")
            sig = abs(hash(tuple((r["field"], r["proposed"]) for r in rows))) % 10 ** 8
            hdr = st.columns([0.6, 2, 2.6, 2.6])
            for c, t in zip(hdr, ["Uygula", "Ayar", "Şu anki", "Asistan önerisi"]):
                c.caption(t)
            chosen = []
            for r in rows:
                c = st.columns([0.6, 2, 2.6, 2.6], vertical_alignment="center")
                on = c[0].checkbox("uygula", value=r["apply"], key=f"asst_ck_{r['field']}_{sig}",
                                   label_visibility="collapsed")
                c[1].markdown(r["label"])
                mark = " ✋" if r["manual"] else ""
                c[2].markdown(f"`{r['current']}`{mark}" + (f"  \n<small>{r['origin']}</small>" if r["manual"] else ""),
                              unsafe_allow_html=True)
                c[3].markdown(f"**{r['proposed']}**")
                if on:
                    chosen.append(r["field"])
            vals = {r["field"]: r["value"] for r in rows}
            b = st.columns([1.3, 1.3, 1, 2])
            b[0].button("Seçilenleri uygula", icon=":material/playlist_add_check:", type="primary",
                        key=f"asst_apply_{sig}", use_container_width=True, disabled=not chosen,
                        on_click=_asst_apply, args=(chosen, vals))
            b[1].button("Hepsini uygula", icon=":material/done_all:", key=f"asst_all_{sig}", use_container_width=True,
                        on_click=_asst_apply, args=([r["field"] for r in rows], vals))
            if b[2].button("Vazgeç", icon=":material/close:", key=f"asst_no_{sig}", use_container_width=True):
                st.session_state["asst_msg"] = "Öneri uygulanmadı; form değişmedi."
        if st.session_state.get("asst_undo"):
            st.button("Geri al (son uygulamayı)", icon=":material/undo:", key="asst_undo_btn", on_click=_asst_undo)


def _launch_card(stt: dict) -> None:
    base = st.session_state.get("run_base")
    with st.container(border=True, key="card_asst_go"):
        html(ui.card_head("Başlat", "Analiz formundaki güncel ayarlarla (uyguladıklarınız + koruduklarınız)", "play"))
        if not base:
            html(ui.note("Analiz formunda geometri seçili değil.", "info"))
            return
        if base[1] != stt.get("src"):
            html(ui.note(f"DİKKAT: Analiz formundaki geometri ({Path(base[1]).name}) asistandakinden farklı; "
                         "önce 'Geometri' satırını uygulayın.", "warn"))
        c = st.columns([1, 1, 1, 2])
        if c[0].button("3B önizleme", icon=":material/view_in_ar:", key="asst_pv", use_container_width=True):
            run_preview(base[1], base[2:], store="asst_preview")
        if c[1].button("Ön kontrol", icon=":material/fact_check:", key="asst_dry", use_container_width=True):
            start_job(base + ["--dry-run"], f"asistan ön kontrol · {Path(base[1]).name}")
            st.session_state["asst_job"] = st.session_state.get("last_job", {}).get("started")
        if c[2].button("Analizi başlat", icon=":material/play_arrow:", type="primary", key="asst_go",
                       use_container_width=True):
            nm = base[base.index("--name") + 1] if "--name" in base else Path(base[1]).stem
            start_job(base, f"asistan · {nm}")
            st.session_state["asst_job"] = st.session_state.get("last_job", {}).get("started")
        with st.expander("Kullanılacak komut (şeffaflık)", icon=":material/terminal:"):
            st.code("python cfd_tool.py " + " ".join(base), language="bash")
    pv = st.session_state.get("asst_preview")
    if pv and pv["src"] == base[1]:
        render_preview(pv, kp="asstpv")


@st.fragment(run_every=2.0)
def _asst_outcome() -> None:
    """Asistanın başlattığı son işin sonucu: düz dilde hata açıklaması veya sonuç yorumu + sonraki adım.
    Parça (fragment) kendini 2 sn'de bir yeniler: iş bitince kart sayfa yenilenmeden görünür."""
    stt = _asst_state()
    job = load_job()
    if not job or not str(job.get("label", "")).startswith("asistan") or job_running(job):
        return
    lines = tail_lines(LOG_FILE, 200)
    dig = AS.parse_digest(lines)
    with st.container(border=True, key="card_asst_out"):
        if dig:
            ex = AS.explain_error(dig["code"], dig["detail"], dig["fix_hint"])
            html(ui.card_head("Analiz durdu", "Ne oldu ve nasıl düzeltilir", "tool"))
            html(ui.note(f"HATA: {ex['plain']}", "err"))
            st.caption(f"Ayrıntı: {dig['code']} — {dig['detail']}")
            if dig.get("fix_hint"):
                html(ui.note(f"ÖNERİ: {dig['fix_hint']}", "info"))
            if ex["ask"] and st.button("Bu bilgiyi yeniden sor", icon=":material/help:", key="asst_reask"):
                stt = copy.deepcopy(stt)
                stt["facts"].pop(ex["ask"], None)
                stt["dismissed"] = [d for d in stt["dismissed"] if d != ex["ask"]]
                st.session_state["asst"] = stt
                st.rerun(scope="app")
            return
        case = _last_case_from_log(lines)
        if "--dry-run" in job.get("args", []):
            if any("PREFLIGHT OK" in ln for ln in lines):
                html(ui.card_head("Ön kontrol temiz", "Geometri, birim, ağızlar ve ayarlar uyumlu", "check"))
                html(ui.note("OK: Analizi başlatabilirsiniz.", "ok"))
            return
        if not case or not (RUNS_DIR / case / "summary.json").exists():
            return
        try:
            summ = json.loads((RUNS_DIR / case / "summary.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return
        res = AS.interpret(summ, stt.get("goals"))
        html(ui.card_head(f"Sonuç · {case}", "Düz Türkçe yorum; ayrıntılı sayılar aşağıdaki sonuç panelinde", "chart"))
        for a in res["answer"]:
            st.markdown(f"- {a}")
        sc = (summ.get("confidence") or {}).get("score") or 0
        html(ui.note(f"GÜVEN: {res['confidence']}", "ok" if sc >= 80 else "info" if sc >= 60 else "warn"))
        for i in res["issues"]:
            html(ui.note(f"DİKKAT: {i}", "warn"))
        if res["next"]:
            st.caption("Önerilen sonraki adım (önce karşılaştırma tablosunda gösterilir, onayınızla uygulanır):")
            cols = st.columns(len(res["next"]))
            for c, (lbl, chg) in zip(cols, res["next"]):
                if c.button(lbl, key=f"asst_next_{lbl}", use_container_width=True):
                    st.session_state["asst_extra"] = {**(st.session_state.get("asst_extra") or {}), **chg}
                    st.rerun(scope="app")
        if st.button("Tüm sonuç panelini aç", icon=":material/insights:", key="asst_open"):
            st.session_state["show_report"] = case
            st.rerun(scope="app")


def tab_assistant() -> None:
    html(ui.page_head("Asistan", "Derdinizi Türkçe anlatın: eksik bilgiyi ben sorayım, modeli gerekçesiyle ben "
                                 "seçeyim. Çevrimdışı çalışır; elle yaptığınız ayarlar onayınız olmadan değişmez."))
    stt = _asst_state()
    c1, c2 = st.columns([1.15, 1], gap="medium")
    with c1.container(border=True, key="card_asst_geo"):
        html(ui.card_head("1 · Geometri", "Parçanızın STEP/STL dosyası", "cube"))
        up = st.file_uploader("Dosya yükle", type=["step", "stp", "stl"], key="asst_up", label_visibility="collapsed")
        if up is not None and st.session_state.get("asst_up_id") != up.file_id:
            GEOM_DIR.mkdir(exist_ok=True)
            dst = GEOM_DIR / Path(up.name).name
            dst.write_bytes(up.getbuffer())
            st.session_state["asst_up_id"] = up.file_id
            st.session_state["asst_src"] = str(dst.relative_to(ROOT))
        geoms = list_geometries()
        if st.session_state.get("asst_src") not in geoms:
            st.session_state.pop("asst_src", None)
        src = st.selectbox("Geometri", geoms, index=None, key="asst_src", placeholder="dosya seçin veya yükleyin",
                           format_func=lambda x: x.replace("geometries/", ""))
        if src and stt.get("src") != src:
            with st.spinner("Geometri inceleniyor (ağızlar, boyutlar)…"):
                probe, err = _probe_cached(src)
            stt = AS.set_probe(stt, src, probe)
            st.session_state["asst"] = stt
            if err:
                html(ui.note(f"Geometri okunamadı: {err}", "err"))
        pr = stt.get("probe")
        if pr:
            ext = [h - l for l, h in zip(pr["bbox_min"], pr["bbox_max"])]
            ends = pr.get("ends") or {}
            facts = {"Boyut [birim]": " × ".join(f"{e:.4g}" for e in ext),
                     "Düz uç yüzeyler": ", ".join(ends) or "yok",
                     "İçi boş ağız": ", ".join(d for d, e in ends.items() if e.get("holed")) or "yok"}
            html(ui.kpis([(k, v, "", "", "#383c44") for k, v in facts.items()], compact=True))
            g = stt.get("geom", {}).get("flow")
            if g:
                st.caption(f"Geometriden tahmin: {AS.FLOW_TR[g[0]]} — {g[1]}")
    with c2.container(border=True, key="card_asst_msg"):
        html(ui.card_head("2 · Anlatın", "Ne akıyor, ne kadar, ne öğrenmek istiyorsunuz?", "chat"))
        with st.form("asst_form", clear_on_submit=True, border=False):
            txt = st.text_area("Mesaj", height=110, label_visibility="collapsed", key="asst_txt",
                               placeholder="örn. Bu borudan dakikada 30 litre su geçecek, basınç kaybını öğrenmek "
                                           "istiyorum.  ·  Kutunun sol duvarı 40 °C, sağ duvarı 10 °C; içindeki hava "
                                           "nasıl dolaşır?  ·  Etrafından 72 km/sa rüzgâr esiyor, sürükleme kuvveti?")
            b = st.columns([1, 1])
            sent = b[0].form_submit_button("Gönder", icon=":material/send:", type="primary", use_container_width=True)
            reset = b[1].form_submit_button("Yeni konuşma", icon=":material/restart_alt:", use_container_width=True)
        if sent and txt.strip():
            st.session_state["asst"] = AS.add_message(stt, txt)
            st.session_state.pop("asst_extra", None)
            st.rerun()
        if reset:
            keep_src = stt.get("src"), stt.get("probe")
            st.session_state["asst"] = AS.set_probe(AS.new_state(), *keep_src) if keep_src[0] else AS.new_state()
            st.session_state.pop("asst_extra", None)
            st.rerun()
    if not stt["messages"] and not stt.get("src"):
        html(ui.note("BİLGİ: CFD bilgisi gerekmez. Parçanızı seçin ve ne öğrenmek istediğinizi kendi cümlelerinizle "
                     "yazın; eksik kalan her şeyi tek tek sade bir dille soracağım.", "info"))
        return
    if stt["messages"]:
        with st.container(border=True, key="card_asst_chat"):
            for m in stt["messages"][-6:]:
                with st.chat_message("user"):
                    st.write(m)
            with st.chat_message("assistant", avatar=":material/smart_toy:"):
                rows = AS.understood(stt)
                if rows:
                    st.markdown("**Anladıklarım:**")
                    st.dataframe([{"Bilgi": a, "Değer": b, "Kaynak": c} for a, b, c in rows], hide_index=True,
                                 use_container_width=True)
                else:
                    st.markdown("Henüz somut bir bilgi yakalayamadım; sorularla ilerleyelim.")
                for n in stt["notes"]:
                    html(ui.note(n, "warn" if n.startswith("KAPSAM") else "info"))
    qs = AS.questions(stt)
    if not stt.get("src"):
        html(ui.note("BİLGİ: Devam etmek için soldan geometri dosyasını seçin veya yükleyin.", "info"))
        return
    if qs:
        _question_widget(qs[0], len(stt["asked"]))
        return
    if not stt["messages"]:
        html(ui.note("BİLGİ: Şimdi ne öğrenmek istediğinizi yazın (sağdaki kutu).", "info"))
        return
    msg = st.session_state.pop("asst_msg", None)
    if msg:
        html(ui.note(f"OK: {msg}", "ok"))
    _proposal_card(AS.decide(stt))
    _launch_card(stt)
    _asst_outcome()


# =============================================================================
# 2. 3B sonuç
# =============================================================================
def list_view3d_cases() -> list[str]:
    return [c for c in list_cases() if (RUNS_DIR / c / "view3d.npz").exists()]


def result_viewer(case: str, key: str) -> None:
    """Etkileşimli 3B sonuç: alan, katmanlar, saydamlık, çevrimdışı HTML indirme."""
    from core import view3d as V
    npz = RUNS_DIR / case / "view3d.npz"
    if not npz.exists():
        html(ui.note("Bu vakada 3B sonuç verisi yok (eski sürüm). Yeniden çözmek için --force ile çalıştırın.", "info"))
        return
    try:
        data = V.load_result(npz)
    except Exception as e:  # noqa: BLE001
        html(ui.note(f"3B veri okunamadı: {e}", "err"))
        return
    av = V.available_layers(data)
    c = st.columns([1.3, 3, 1, 1], gap="medium", vertical_alignment="bottom")
    with c[0]:
        field = _seg("Renk alanı", {k: v[0] for k, v in V.FIELDS.items()}, f"{key}_fld", "U")
    layers = c[1].multiselect("Katmanlar", av, default=V.default_layers(data), format_func=V.LAYER_LABELS.get,
                              key=f"{key}_lay")
    op = c[2].slider("Duvar saydamlığı", 0.05, 1.0, 0.25, 0.05, key=f"{key}_op")
    clip = c[3].slider("Renk kırpma %", 0.0, 10.0, 1.0, 0.5, key=f"{key}_clip",
                       help="Uç değerleri (tekil noktalar) renk ölçeğinden atar")
    fig = V.result_figure(data, field=field, layers=layers, wall_opacity=op, clip_pct=clip)
    st.plotly_chart(fig, config={"displaylogo": False}, key=f"{key}_chart")
    c = st.columns([3, 1.4, 1], vertical_alignment="center")
    c[0].caption("Sol tuş: döndür · tekerlek: yakınlaştır · sağ tuş: kaydır · lejant: katman aç/kapat. "
                 "p seçiliyken duvar katmanı basınç dağılımını gösterir.")
    if c[1].button("Paylaşılabilir HTML hazırla", icon=":material/ios_share:", key=f"{key}_mk", use_container_width=True,
                   help="plotly.js gömülü tek dosya (~5 MB); internet olmadan her tarayıcıda açılır"):
        out = RUNS_DIR / case / f"view3d_{field}.html"
        out.write_text(V.figure_html(fig, f"{case}_3B"), encoding="utf-8")
        st.session_state[f"{key}_html"] = str(out)
    ready = st.session_state.get(f"{key}_html")
    if ready and Path(ready).exists() and Path(ready).parent.name == case:
        c[2].download_button("HTML indir", Path(ready).read_bytes(), file_name=f"{case}_{Path(ready).name}",
                             mime="text/html", key=f"{key}_dl", icon=":material/download:", use_container_width=True)


def tab_3d() -> None:
    html(ui.page_head("3B sonuç görüntüleyici", "Duvar basıncı, merkez kesitler ve hıza göre renkli akım çizgileri"))
    cases = list_view3d_cases()
    if not cases:
        html(ui.note("Henüz 3B veri içeren vaka yok. Bir analiz tamamlandığında burada görünür.", "info"))
        return
    with st.container(border=True, key="card_8"):
        pick = st.selectbox("Vaka", cases, key="v3d_case")
        case_kpis(pick)
        result_viewer(pick, "v3d")


# =============================================================================
# 3. optimizasyon / tarama
# =============================================================================
def tab_opt() -> None:
    html(ui.page_head("Optimizasyon ve tarama", "Parametrik build123d betiği ile hibrit optimizasyon (LHS + Powell) veya parametre taraması"))
    scripts = list_scripts()
    if not scripts:
        html(ui.note("geometries/ içine build_geometry(*params) içeren bir .py betiği koyun (docs/01_CAD_BUILDER.md).", "info"))
        return
    with st.container(border=True, key="card_9"):
        html(ui.card_head("Tasarım uzayı", "Betik, mod ve parametre sınırları", "sliders"))
        c = st.columns([2, 1.4], vertical_alignment="bottom")
        script = c[0].selectbox("Parametrik betik", scripts, format_func=lambda s: s.replace("geometries/", ""))
        with c[1]:
            mode = _seg("Mod", {"opt": "Optimizasyon", "sweep": "Tarama", "sens": "Hassasiyet"}, "opt_mode", "opt")
        if mode == "opt":
            c = st.columns(4)
            pmin = c[0].text_input("Alt sınır (a1,a2)", "15,16")
            pmax = c[1].text_input("Üst sınır (u1,u2)", "60,24")
            evals = c[2].number_input("CFD bütçesi", 1, 200, 12)
            step = c[3].text_input("Kuantizasyon adımı", "auto")
            extra = [f"--min={pmin}", f"--max={pmax}", "--evals", str(int(evals)), "--step", step]
            c = st.columns([1.2, 1.6])
            obj = c[0].text_input("Amaç (tek)", "", key="opt_obj",
                                  placeholder="boş: ΔP/Cd min · q:max · t_out:target=320 · share:outlet_1:target=50",
                                  help="target = ters tasarım: hedef değere ulaşan geometriyi arar")
            objs = c[1].text_input("Çok amaçlı (Pareto)", "", key="opt_objs", placeholder="örn. dp:min,q:max",
                                   help="Doluysa LHS + Pareto cephesi ve diz noktası raporu üretilir")
            if objs.strip():
                extra += [f"--objectives={objs.strip()}"]
            elif obj.strip():
                extra += [f"--objective={obj.strip()}"]
        elif mode == "sens":
            c = st.columns(4)
            base = c[0].text_input("Taban parametreler", "30,20", key="sens_base")
            delta = c[1].number_input("Değişim ±%", 0.1, 90.0, 10.0, 1.0, key="sens_delta")
            names = c[2].text_input("Parametre adları", "", key="sens_names", placeholder="aci,yaricap")
            obj = c[3].text_input("İzlenen metrik", "", key="sens_obj", placeholder="boş: ΔP / Cd")
            extra = [f"--base={base}", "--delta", f"{delta:g}"] + ([f"--names={names}"] if names.strip() else []) \
                + ([f"--objective={obj.strip()}"] if obj.strip() else [])
        else:
            vals = st.text_input('Değerler ("v1,v2,v3" veya "10,5;20,10")', "15,20;30,20;60,20")
            extra = [f"--values={vals}"]
    args = physics_form("opt", "fast")
    with st.container(border=True, key="card_10"):
        c = st.columns([2.0, 1.1, 1.4, 1.2], vertical_alignment="bottom")
        name = c[0].text_input("Seri adı", "", key="opt_name", placeholder="boş: betik adı")
        par = c[1].text_input("Eşzamanlı vaka", "auto", key="opt_par",
                              help="auto: çekirdek ve belleğe göre · 1: sıralı. Keşif (LHS) ve tarama vakaları aynı anda çözülür")
        keep = c[2].toggle("Ağ ve zaman klasörlerini sakla", help="--keep-mesh")
        if c[3].button("Başlat", icon=":material/rocket_launch:", type="primary", use_container_width=True):
            cmd = [mode, "--script", script, *extra, *args, "--parallel", (par or "auto").strip()]
            if name.strip():
                cmd += ["--name", name.strip()]
            if keep:
                cmd.append("--keep-mesh")
            start_job(cmd, f"{ {'opt': 'optimizasyon', 'sweep': 'tarama', 'sens': 'hassasiyet'}[mode]} · "
                           f"{Path(script).stem}")
    series = sorted(RUNS_DIR.glob("*_pareto.html")) + sorted(RUNS_DIR.glob("*_tornado.html")) if RUNS_DIR.exists() else []
    if series:
        with st.expander("Pareto / tornado raporları", icon=":material/insights:"):
            pick = st.selectbox("Rapor", [p.name for p in series], key="opt_rep")
            st.components.v1.html(ui.dark_report((RUNS_DIR / pick).read_text(encoding="utf-8")), height=760,
                                  scrolling=True)


# =============================================================================
# doğrulama
# =============================================================================
VAL_CASES = {"pipe_laminar": "Laminer boru (Shah)", "bc_flow_rate": "Debi + çıkış basıncı BC",
             "bc_pressure": "Basınç farkı BC", "heat_balance": "Isı dengesi / ideal gaz",
             "pipe_turbulent": "Türbülanslı boru (Colebrook)", "sphere_cd": "Küre Cd (Re 100)",
             "cone_mach2": "Ma 2 koni (Taylor-Maccoll)", "cylinder_re100": "Silindir Re=100 (St, Cd)",
             "rotating_sphere": "Dönen küre (MRF) torku", "porous_plug": "Gözenekli tapa (Darcy-Forchheimer)",
             "fan_curve": "Fan eğrisi çalışma noktası", "inlet_ramp": "Zamanla değişen giriş (rampa)",
             "pipe_rough": "Pürüzlü boru (Colebrook)", "nozzle_ma2": "Süpersonik lüle Ma 2 (izantropik)",
             "cavity_ra1e5": "Doğal taşınım kavite Ra 1e5", "vof_hydrostatic": "VOF hidrostatik + hacim korunumu",
             "rotating_sphere_ami": "Dönen küre (AMI kayan ağ)", "cht_sphere": "Eşlenik ısı: ısıtılan küre"}


def tab_validate() -> None:
    html(ui.page_head("Doğrulama", "Analitik ve deneysel referanslara karşı sapma raporu: aracın doğruluğunu kendi makinenizde görün"))
    with st.container(border=True, key="card_16"):
        html(ui.card_head("Doğrulama paketi", "Hızlı ~3 dk · tam paket ~30-60 dk (4 çekirdek)", "verified"))
        c = st.columns([2, 3, 1.2], vertical_alignment="bottom")
        suite = c[0].segmented_control("Paket", ["Hızlı", "Tam", "Seçili"], default="Hızlı", key="val_suite",
                                       width="stretch") or "Hızlı"
        sel = c[1].multiselect("Vakalar", list(VAL_CASES), format_func=VAL_CASES.get, key="val_sel",
                               disabled=suite != "Seçili", placeholder="vaka seçin")
        if c[2].button("Doğrulamayı başlat", icon=":material/verified:", type="primary", use_container_width=True,
                       disabled=suite == "Seçili" and not sel):
            cmd = ["validate"] + (["--quick"] if suite == "Hızlı" else []) + \
                (["--cases", ",".join(sel)] if suite == "Seçili" else [])
            start_job(cmd, f"doğrulama · {suite.lower()}")
    out = RUNS_DIR / "validation_report.html"
    if out.exists():
        try:
            data = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
            rows = data.get("rows", [])
            n_ok = sum(r["status"] == "PASS" for r in rows)
            html(ui.kpis([("Geçen ölçüt", f"{n_ok}/{len(rows)}", "", data.get("timestamp", ""),
                           "#4cae7f" if n_ok == len(rows) else "#d6a243"),
                          ("Vaka", ui.num(len(data.get("cases", {}))), "", f"paket: {data.get('suite', '')}", "#8c8f97")]))
        except Exception:  # noqa: BLE001
            pass
        st.components.v1.html(ui.dark_report(out.read_text(encoding="utf-8")), height=900, scrolling=True)
    else:
        html(ui.note("Henüz doğrulama raporu yok. Hızlı paket ile başlayın.", "info"))


# =============================================================================
# 4. kıyaslama
# =============================================================================
def tab_compare() -> None:
    html(ui.page_head("Tasarım kıyaslama", "İki veya daha fazla vakayı yan yana: metrikler ve kesit görselleri"))
    cases = list_cases()
    with st.container(border=True, key="card_11"):
        c = st.columns([4, 1], vertical_alignment="bottom")
        sel = c[0].multiselect("Vakalar", cases, max_selections=8, placeholder="vaka seçin (en az 2)")
        if c[1].button("Kıyasla", icon=":material/compare_arrows:", type="primary", disabled=len(sel) < 2,
                       use_container_width=True):
            r = subprocess.run([sys.executable, str(ROOT / "cfd_tool.py"), "compare", *sel], cwd=ROOT,
                               capture_output=True, text=True, timeout=120)
            if r.returncode == 0:
                st.session_state["cmp_ready"] = True
            else:
                st.code(r.stdout + r.stderr, language="text")
    out = RUNS_DIR / "comparison_report.html"
    if st.session_state.get("cmp_ready") and out.exists():
        st.components.v1.html(ui.dark_report(out.read_text(encoding="utf-8")), height=1100, scrolling=True)


# =============================================================================
# 5. arşiv
# =============================================================================
def tab_history() -> None:
    html(ui.page_head("Arşiv", "results.csv: tüm koşumların kalıcı kaydı"))
    if not RESULTS_CSV.exists():
        html(ui.note("Henüz kayıt yok.", "info"))
        return
    import pandas as pd
    try:
        df = pd.read_csv(RESULTS_CSV)
    except Exception as e:  # noqa: BLE001
        html(ui.note(f"results.csv okunamadı: {e}", "err"))
        return
    ok = int((df["status"] == "OK").sum()) if "status" in df else 0
    html(ui.kpis([("Toplam koşum", ui.num(len(df)), "", "", "#1fa198"),
                  ("Başarılı", ui.num(ok), "", "", "#4cae7f"),
                  ("Başarısız", ui.num(len(df) - ok), "", "", "#dc6a5f"),
                  ("Vaka", ui.num(df["case_name"].nunique() if "case_name" in df else 0), "", "", "#8c8f97")]))
    with st.container(border=True, key="card_12"):
        c = st.columns(3)
        status = c[0].multiselect("Durum", sorted(df["status"].dropna().unique()), placeholder="tümü")
        flow = c[1].multiselect("Akış", sorted(df["flow_type"].dropna().unique()), placeholder="tümü")
        text = c[2].text_input("Vaka adı içerir", "", placeholder="ara…")
        if status:
            df = df[df["status"].isin(status)]
        if flow:
            df = df[df["flow_type"].isin(flow)]
        if text:
            df = df[df["case_name"].astype(str).str.contains(text, case=False)]
        st.dataframe(df.iloc[::-1], use_container_width=True, height=360, hide_index=True,
                     column_config={"status": st.column_config.TextColumn("durum", width="small"),
                                    "case_name": st.column_config.TextColumn("vaka", width="medium")})
    c = st.columns([1, 1, 3], vertical_alignment="bottom")
    if c[0].button("Tümünü Excel'e aktar", icon=":material/table_view:", key="hist_xlsx", use_container_width=True):
        subprocess.run([sys.executable, str(ROOT / "cfd_tool.py"), "export", "--results"], cwd=ROOT,
                       capture_output=True, text=True, timeout=120)
    xl = RUNS_DIR / "results.xlsx"
    if xl.exists():
        c[1].download_button("results.xlsx indir", xl.read_bytes(), file_name="results.xlsx", key="hist_dl",
                             mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             icon=":material/download:", use_container_width=True)
    cases = [c for c in df["case_name"].astype(str).unique()[::-1] if (RUNS_DIR / c / "summary.json").exists()]
    pick = st.selectbox("Vaka sonucunu aç", ["—"] + cases, key="hist_pick")
    if pick != "—":
        case_dashboard(pick, "hist")


# =============================================================================
def main() -> None:
    sidebar()
    topbar()
    tabs = st.tabs([":material/smart_toy: Asistan", ":material/play_circle: Analiz", ":material/view_in_ar: 3B Sonuç",
                    ":material/model_training: Optimizasyon & Tarama", ":material/compare_arrows: Kıyaslama",
                    ":material/history: Arşiv", ":material/verified: Doğrulama"])
    with tabs[1]:
        tab_run()          # önce form: asistan güncel form değerlerini ve run_base'i görür
    with tabs[0]:
        tab_assistant()
    with tabs[2]:
        tab_3d()
    with tabs[3]:
        tab_opt()
    with tabs[4]:
        tab_compare()
    with tabs[5]:
        tab_history()
    with tabs[6]:
        tab_validate()
    st.write("")
    live_panel()
    if st.session_state.get("show_report"):
        st.write("")
        with st.container(border=True, key="card_13"):
            case_dashboard(st.session_state["show_report"], "last")


main()
