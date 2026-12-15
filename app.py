"""CFD_ENGINE masaustu arayuzu (ince Streamlit sarmalayici).

Icinde CFD fizigi yoktur: tum isler `cfd_tool.py` alt sureci ile yapilir. Cikti diskteki run.log'a yazilir,
ekranda yalnizca son 80 satiri tutan halka tampon (deque(maxlen=80)) gosterilir -> uzun analizlerde sekme donmaz.
Baslatma:  streamlit run app.py   (Docker icinde otomatik; Windows'ta baslat.bat)
"""
from __future__ import annotations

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

GEOM_DIR = ROOT / "geometries"
UI_DIR = RUNS_DIR / "_ui"
LOG_FILE = UI_DIR / "run.log"
JOB_FILE = UI_DIR / "job.json"
DIRS = ["+x", "-x", "+y", "-y", "+z", "-z"]
SCALES = {"mm (0.001)": 0.001, "m (1.0)": 1.0, "inc (0.0254)": 0.0254}

st.set_page_config(page_title="CFD_ENGINE", page_icon="🌀", layout="wide")


# =============================================================================
# is (job) yonetimi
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
        st.warning("Zaten calisan bir analiz var. Once bitmesini bekleyin veya durdurun.")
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
    """Alt surec grubunu durdurur; cfd_tool SIGTERM'de mpirun/snappy dahil cocuklarini temizler."""
    import psutil
    job = load_job()
    msg = "Calisan analiz yok."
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
    # Yedek: /tmp/cfd_work icinde calisan sahipsiz OpenFOAM sureclerini temizle
    killed = 0
    for p in psutil.process_iter(["pid", "cwd", "name"]):
        try:
            if p.info["cwd"] and str(p.info["cwd"]).startswith(str(WORK_ROOT)) and p.pid != os.getpid():
                p.kill()
                killed += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    if killed:
        msg += f" ({killed} sahipsiz surec temizlendi)"
    with open(LOG_FILE, "a", encoding="utf-8") as fh:
        fh.write(f"\n[UI] {msg}\n")
    return msg


def tail_lines(path: Path, n: int = 80) -> list[str]:
    """Dosyanin yalnizca sonundan okur; halka tampon (deque) ile son n satir."""
    if not path.exists():
        return []
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - 64 * 1024))
        data = fh.read().decode("utf-8", errors="replace")
    ring: deque[str] = deque(data.splitlines(), maxlen=n)
    return list(ring)


@st.fragment(run_every=1.0)
def live_panel() -> None:
    job = load_job()
    running = job_running(job)
    c1, c2 = st.columns([4, 1])
    with c1:
        if running:
            el = time.time() - job["started"]
            st.info(f"Calisiyor: **{job['label']}**  ·  {el:.0f} sn")
        elif job:
            st.caption(f"Son is: {job['label']}")
    with c2:
        if running and st.button("⏹ Analizi Durdur", type="primary", use_container_width=True, key="stop_live"):
            st.toast(stop_job())
    lines = tail_lines(LOG_FILE, 80)
    st.code("\n".join(lines) if lines else "Henuz cikti yok.", language="text")
    if job and not running and lines:
        case = _last_case_from_log(lines)
        if case and (RUNS_DIR / case / "report.html").exists():
            st.success(f"Tamamlandi: runs/{case}/report.html")
            if st.button("📄 Raporu goster", key=f"show_{case}_{job['started']}"):
                st.session_state["show_report"] = case
                st.rerun(scope="app")


def _last_case_from_log(lines: list[str]) -> str | None:
    for ln in reversed(lines):
        if "runs/" in ln and "report.html" in ln:
            part = ln.split("runs/")[-1]
            return part.split("/report.html")[0].strip()
    return None


def show_report(case: str, height: int = 1000) -> None:
    p = RUNS_DIR / case / "report.html"
    if p.exists():
        st.components.v1.html(p.read_text(encoding="utf-8"), height=height, scrolling=True)
    else:
        st.warning(f"Rapor bulunamadi: {p}")


# =============================================================================
# yardimci formlar
# =============================================================================
def list_geometries() -> list[str]:
    GEOM_DIR.mkdir(exist_ok=True)
    items = sorted(str(p.relative_to(ROOT)) for p in GEOM_DIR.rglob("*")
                   if p.suffix.lower() in (".step", ".stp", ".stl") and "_gen" not in p.parts)
    dirs = sorted(str(d.relative_to(ROOT)) for d in GEOM_DIR.iterdir()
                  if d.is_dir() and d.name != "_gen" and any(d.glob("*.stl")))
    return items + dirs


def list_scripts() -> list[str]:
    return sorted(str(p.relative_to(ROOT)) for p in GEOM_DIR.glob("*.py"))


def list_cases() -> list[str]:
    if not RUNS_DIR.exists():
        return []
    return sorted((d.name for d in RUNS_DIR.iterdir() if (d / "summary.json").exists()),
                  key=lambda n: -(RUNS_DIR / n / "summary.json").stat().st_mtime)


def physics_form(prefix: str, quality_default: str) -> list[str]:
    c = st.columns(4)
    vel = c[0].number_input("Hiz [m/s]", 0.01, 500.0, 2.0, 0.1, key=f"{prefix}_vel")
    flow = c[1].selectbox("Akis tipi", ["internal", "external"], key=f"{prefix}_flow",
                          help="internal: STEP akiskan hacmi | external: STEP kati cisim (ruzgar tuneli)")
    fluid = c[2].selectbox("Akiskan", ["air", "water"], key=f"{prefix}_fluid")
    qual = c[3].selectbox("Kalite", ["fast", "medium", "fine"], index=["fast", "medium", "fine"].index(quality_default),
                          key=f"{prefix}_q")
    c = st.columns(4)
    turb = c[0].selectbox("Turbulans", ["kOmegaSST", "kEpsilon", "laminar"], key=f"{prefix}_turb")
    iters = c[1].number_input("Iterasyon", 20, 5000, 500 if quality_default != "fast" else 300, 50, key=f"{prefix}_it")
    scale_lbl = c[2].selectbox("CAD birimi", list(SCALES), key=f"{prefix}_sc")
    if flow == "external":
        fdir = c[3].selectbox("Akis yonu", DIRS, key=f"{prefix}_fd")
        ind = outd = ""
    else:
        fdir = "+x"
        ind = c[3].selectbox("Giris yonu", ["(otomatik)"] + DIRS, key=f"{prefix}_in")
        c2 = st.columns([3, 2])
        outd = c2[0].text_input("Cikis yon(ler)i (bos: otomatik; coklu: +y,-y)", "", key=f"{prefix}_out")
        xf = c2[1].selectbox("Akiskan hacmi (cidarli parca)", ["auto", "on", "off"], key=f"{prefix}_xf",
                             help="auto: delikli uc yuzeyli (ici bos) parcada ic hacmi otomatik cikarir | "
                                  "on: zorla | off: STEP zaten akiskan hacmi")
    args = ["--vel", f"{vel:g}", "--flow", flow, "--fluid", fluid, "--quality", qual, "--turb", turb,
            "--iter", str(int(iters)), "--scale", f"{SCALES[scale_lbl]:g}"]
    if flow == "external":
        args.append(f"--flow-dir={fdir}")
    else:
        if ind and ind != "(otomatik)":
            args.append(f"--inlet-dir={ind}")
        if outd.strip():
            args.append(f"--outlet-dir={outd.strip()}")
        if xf != "auto":
            args += ["--extract-fluid", xf]
    with st.expander("Gelismis ayarlar"):
        c = st.columns(4)
        cores = c[0].text_input("Cekirdek", "auto", key=f"{prefix}_cores")
        timeout = c[1].number_input("Cozucu timeout [sn] (0: otomatik)", 0, 36000, 0, 60, key=f"{prefix}_to")
        rho = c[2].number_input("rho [kg/m3] (0: varsayilan)", 0.0, 20000.0, 0.0, key=f"{prefix}_rho")
        nu = c[3].number_input("nu [m2/s] (0: varsayilan)", 0.0, 1.0, 0.0, format="%.3e", key=f"{prefix}_nu")
        c = st.columns(3)
        force = c[0].checkbox("Onbellegi yok say (--force)", key=f"{prefix}_force")
        fscale = c[1].checkbox("Birim sigortasini atla (--force-scale)", key=f"{prefix}_fs")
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


# =============================================================================
# sayfa
# =============================================================================
def sidebar() -> None:
    with st.sidebar:
        st.markdown("## 🌀 CFD_ENGINE")
        st.caption("Yerel sanal ruzgar tuneli · OpenFOAM v2406 · CPU")
        job = load_job()
        holder = None
        try:
            holder = json.loads(LOCK_FILE.read_text()) if LOCK_FILE.exists() else None
        except Exception:  # noqa: BLE001
            holder = None
        if job_running(job):
            st.success(f"Aktif: {job['label']}")
            if st.button("⏹ Analizi Durdur", use_container_width=True, key="stop_side"):
                st.toast(stop_job())
        elif holder:
            st.warning(f"Terminalden calisan analiz: {holder.get('case', '?')}")
        else:
            st.info("Bosta")
        st.divider()
        if st.button("🧹 Gecici Dosyalari Temizle", use_container_width=True):
            r = subprocess.run([sys.executable, str(ROOT / "cfd_tool.py"), "clean", "--temp-only"], cwd=ROOT,
                               capture_output=True, text=True, timeout=120)
            st.toast((r.stdout or r.stderr).strip().splitlines()[-1] if (r.stdout or r.stderr) else "Temizlendi")
        days = st.number_input("Eski agir klasorler (gun)", 1, 365, 7)
        if st.button("🗑 Eski agi sil (raporlar korunur)", use_container_width=True):
            r = subprocess.run([sys.executable, str(ROOT / "cfd_tool.py"), "clean", "--days", str(days)], cwd=ROOT,
                               capture_output=True, text=True, timeout=300)
            st.toast(r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "Tamam")
        st.divider()
        st.caption("Terminal: `cfd.bat run <dosya> --vel 2`  ·  Rehber: USAGE.md")


def tab_run() -> None:
    st.subheader("Tekli analiz")
    c1, c2 = st.columns([3, 2])
    with c2:
        up = st.file_uploader("veya STEP/STL yukle", type=["step", "stp", "stl"])
        if up is not None and st.session_state.get("uploaded_id") != up.file_id:
            dst = GEOM_DIR / Path(up.name).name
            GEOM_DIR.mkdir(exist_ok=True)
            dst.write_bytes(up.getbuffer())
            st.session_state["uploaded_id"] = up.file_id
            st.session_state["run_src"] = str(dst.relative_to(ROOT))
            st.session_state["auto_preview"] = True
    with c1:
        geoms = list_geometries()
        if st.session_state.get("run_src") not in geoms:
            st.session_state.pop("run_src", None)
        src = st.selectbox("Geometri (geometries/)", geoms, index=0 if geoms else None, key="run_src",
                           help="STEP: akiskan hacmi, cidarli parca (ic hacim otomatik cikarilir) veya dis akis "
                                "cismi. Klasor: inlet.stl, outlet*.stl, wall.stl")
    args = physics_form("run", "medium")
    name = st.text_input("Vaka adi (bos: dosya adi)", "", key="run_name")
    c = st.columns(3)
    if not src:
        st.info("geometries/ klasorune bir .step dosyasi koyun veya yukleyin.")
        return
    base = ["run", src, *args] + (["--name", name] if name.strip() else [])
    if c[0].button("🧊 3B Onizleme", use_container_width=True) or st.session_state.pop("auto_preview", False):
        run_preview(src, args)
    if c[1].button("🔎 On kontrol (dry-run)", use_container_width=True):
        start_job(base + ["--dry-run"], f"on kontrol: {Path(src).name}")
    if c[2].button("▶ Analizi Baslat", type="primary", use_container_width=True):
        start_job(base, f"analiz: {name or Path(src).stem}")
    pv = st.session_state.get("preview")
    if pv and pv["src"] == src:
        render_preview(pv)


def run_preview(src: str, args: list[str]) -> None:
    """Kilitsiz on ucus + 3B onizleme verisi (calisan analizi etkilemez)."""
    UI_DIR.mkdir(parents=True, exist_ok=True)
    npz = UI_DIR / "preview.npz"
    npz.unlink(missing_ok=True)
    cmd = [sys.executable, str(ROOT / "cfd_tool.py"), "run", src, *args, "--preview-out", str(npz)]
    with st.spinner("Geometri hazirlaniyor (izole CAD alt sureci)..."):
        try:
            r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=240)
            log, ok = (r.stdout + r.stderr).strip(), r.returncode == 0 and npz.exists()
        except subprocess.TimeoutExpired:
            log, ok = "Onizleme 240 sn icinde bitmedi (cok buyuk geometri?).", False
    st.session_state["preview"] = {"src": src, "npz": str(npz), "log": log, "ok": ok, "t": time.time(),
                                   "args": " ".join(args)}


def render_preview(pv: dict) -> None:
    from core import view3d as V
    st.markdown("##### 🧊 Geometri onizleme")
    if not pv["ok"]:
        st.error("On kontrol basarisiz; ayrinti asagida. Ayarlari degistirip tekrar onizleyin.")
        st.code(pv["log"][-3000:], language="text")
        return
    try:
        data = V.load_preview(pv["npz"])
    except Exception as e:  # noqa: BLE001
        st.error(f"Onizleme verisi okunamadi: {e}")
        return
    meta = data["meta"]
    facts = V.preview_facts(meta)
    cols = st.columns(len(facts))
    for col, (k, v) in zip(cols, facts.items()):
        col.markdown(f"<div style='font-size:12px;color:#59636e'>{k}</div><div style='font-weight:600'>{v}</div>",
                     unsafe_allow_html=True)
    ghost = "ghost_v" in data and st.checkbox("Orijinal parcayi (cidar) yari saydam goster", True, key="pv_ghost")
    st.plotly_chart(V.preview_figure(data, show_ghost=ghost), config={"displaylogo": False}, key="pv_chart")
    rows = V.preview_table(meta)
    if rows:
        st.dataframe(rows, hide_index=True, use_container_width=True)
    for w in meta.get("notes", []):
        st.info(w)
    for w in meta.get("warnings", []):
        st.warning(w)
    with st.expander("On kontrol cikti (seffaflik kutusu)"):
        st.code(pv["log"][-4000:], language="text")
        st.caption(f"Ayarlar: {pv['args']}")


def tab_opt() -> None:
    st.subheader("Optimizasyon & tarama")
    scripts = list_scripts()
    if not scripts:
        st.info("geometries/ icine build_geometry(*params) iceren bir .py betigi koyun (docs/01_CAD_BUILDER.md).")
        return
    script = st.selectbox("Parametrik betik", scripts)
    mode = st.radio("Mod", ["opt (hibrit optimizasyon)", "sweep (parametre taramasi)"], horizontal=True)
    if mode.startswith("opt"):
        c = st.columns(4)
        pmin = c[0].text_input("--min (a1 veya a1,a2)", "15,16")
        pmax = c[1].text_input("--max (u1 veya u1,u2)", "60,24")
        evals = c[2].number_input("Degerlendirme butcesi", 1, 200, 12)
        step = c[3].text_input("Kuantizasyon adimi", "auto")
        extra = [f"--min={pmin}", f"--max={pmax}", "--evals", str(int(evals)), "--step", step]
    else:
        vals = st.text_input('Degerler ("v1,v2,v3" veya "10,5;20,10")', "15,20;30,20;60,20")
        extra = [f"--values={vals}"]
    args = physics_form("opt", "fast")
    c = st.columns(2)
    name = c[0].text_input("Seri adi (bos: betik adi)", "", key="opt_name")
    keep = c[1].checkbox("Ag ve zaman klasorlerini sakla (--keep-mesh)")
    if st.button("▶ Baslat", type="primary"):
        cmd = ["opt" if mode.startswith("opt") else "sweep", "--script", script, *extra, *args]
        if name.strip():
            cmd += ["--name", name.strip()]
        if keep:
            cmd.append("--keep-mesh")
        start_job(cmd, f"{cmd[0]}: {Path(script).stem}")


def tab_compare() -> None:
    st.subheader("Tasarim kiyaslama")
    cases = list_cases()
    sel = st.multiselect("Vakalar (summary.json olanlar)", cases, max_selections=8)
    if st.button("⚖ Kiyasla", disabled=len(sel) < 2):
        r = subprocess.run([sys.executable, str(ROOT / "cfd_tool.py"), "compare", *sel], cwd=ROOT,
                           capture_output=True, text=True, timeout=120)
        if r.returncode == 0:
            st.session_state["cmp_ready"] = True
        else:
            st.error(r.stdout + r.stderr)
    out = RUNS_DIR / "comparison_report.html"
    if st.session_state.get("cmp_ready") and out.exists():
        st.components.v1.html(out.read_text(encoding="utf-8"), height=1100, scrolling=True)


def list_view3d_cases() -> list[str]:
    return [c for c in list_cases() if (RUNS_DIR / c / "view3d.npz").exists()]


def result_viewer(case: str, key: str) -> None:
    """Etkilesimli 3B sonuc: alan, katmanlar, saydamlik, cevrimdisi HTML indirme."""
    from core import view3d as V
    npz = RUNS_DIR / case / "view3d.npz"
    if not npz.exists():
        st.info("Bu vakada 3B sonuc verisi yok (eski surum). Yeniden cozmek icin --force ile calistirin.")
        return
    try:
        data = V.load_result(npz)
    except Exception as e:  # noqa: BLE001
        st.error(f"3B veri okunamadi: {e}")
        return
    av = V.available_layers(data)
    c = st.columns([1, 3, 1, 1])
    field = c[0].radio("Renk alani", list(V.FIELDS), format_func=lambda f: V.FIELDS[f][0], key=f"{key}_fld")
    layers = c[1].multiselect("Katmanlar", av, default=V.default_layers(data), format_func=V.LAYER_LABELS.get,
                              key=f"{key}_lay")
    op = c[2].slider("Duvar saydamligi", 0.05, 1.0, 0.25, 0.05, key=f"{key}_op")
    clip = c[3].slider("Renk kirpma %", 0.0, 10.0, 1.0, 0.5, key=f"{key}_clip",
                       help="Uc degerleri (tekil noktalar) renk olceginden atar")
    fig = V.result_figure(data, field=field, layers=layers, wall_opacity=op, clip_pct=clip)
    st.plotly_chart(fig, config={"displaylogo": False}, key=f"{key}_chart")
    st.caption("Fare: sol tus dondur · tekerlek yakinlastir · sag tus kaydir · lejanttan katman ac/kapat. "
               "Duvar katmani p seciliyken duvar basinc dagilimini gosterir.")
    c = st.columns([1, 2])
    if c[0].button("📦 Paylasilabilir HTML hazirla", key=f"{key}_mk",
                   help="plotly.js gomulu tek dosya (~5 MB); internet olmadan her tarayicida acilir"):
        out = RUNS_DIR / case / f"view3d_{field}.html"
        out.write_text(V.figure_html(fig, f"{case}_3B"), encoding="utf-8")
        st.session_state[f"{key}_html"] = str(out)
    ready = st.session_state.get(f"{key}_html")
    if ready and Path(ready).exists() and Path(ready).parent.name == case:
        c[1].download_button("⬇ HTML indir", Path(ready).read_bytes(), file_name=f"{case}_{Path(ready).name}",
                             mime="text/html", key=f"{key}_dl")
        c[1].caption(f"Diskte: runs/{case}/{Path(ready).name}")


def tab_3d() -> None:
    st.subheader("3B sonuc goruntuleyici")
    cases = list_view3d_cases()
    if not cases:
        st.info("Henuz 3B veri iceren vaka yok. Bir analiz tamamlandiginda burada gorunur.")
        return
    pick = st.selectbox("Vaka", cases, key="v3d_case")
    result_viewer(pick, "v3d")


def tab_history() -> None:
    st.subheader("Arsiv")
    if not RESULTS_CSV.exists():
        st.info("Henuz kayit yok.")
        return
    import pandas as pd
    try:
        df = pd.read_csv(RESULTS_CSV)
    except Exception as e:  # noqa: BLE001
        st.error(f"results.csv okunamadi: {e}")
        return
    c = st.columns(3)
    status = c[0].multiselect("Durum", sorted(df["status"].dropna().unique()), default=None)
    flow = c[1].multiselect("Akis", sorted(df["flow_type"].dropna().unique()), default=None)
    text = c[2].text_input("Vaka adi icerir", "")
    if status:
        df = df[df["status"].isin(status)]
    if flow:
        df = df[df["flow_type"].isin(flow)]
    if text:
        df = df[df["case_name"].astype(str).str.contains(text, case=False)]
    st.dataframe(df.iloc[::-1], use_container_width=True, height=360, hide_index=True)
    cases = [c for c in df["case_name"].astype(str).unique()[::-1] if (RUNS_DIR / c / "report.html").exists()]
    pick = st.selectbox("Rapor goster", ["-"] + cases)
    if pick != "-":
        if (RUNS_DIR / pick / "view3d.npz").exists() and st.toggle("3B sonucu da goster", key="hist_3d"):
            result_viewer(pick, "hist")
        show_report(pick)


def main() -> None:
    sidebar()
    st.title("CFD_ENGINE")
    tabs = st.tabs(["1. Analiz (Run)", "2. 3B Sonuc", "3. Optimizasyon & Tarama (Opt / Sweep)",
                    "4. Kiyaslama (Compare)", "5. Arsiv (History)"])
    with tabs[0]:
        tab_run()
    with tabs[1]:
        tab_3d()
    with tabs[2]:
        tab_opt()
    with tabs[3]:
        tab_compare()
    with tabs[4]:
        tab_history()
    st.divider()
    st.markdown("#### Canli cikti (son 80 satir)")
    live_panel()
    if st.session_state.get("show_report"):
        case = st.session_state["show_report"]
        if (RUNS_DIR / case / "view3d.npz").exists():
            st.markdown(f"#### 🧊 3B sonuc: {case}")
            result_viewer(case, "last")
        show_report(case)


main()
