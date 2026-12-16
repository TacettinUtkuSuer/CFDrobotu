"""Arayüz bileşenleri: saf HTML üreticileri (Streamlit'e bağımlı değil -> test edilebilir).

Tüm stiller ui/theme.css içindedir; burada yalnızca sınıf adları ve küçük satır içi SVG ikonlar kullanılır.
"""
from __future__ import annotations

import html
import math
import re
from pathlib import Path

CSS_FILE = Path(__file__).resolve().parent / "theme.css"

# Lucide tarzi 24x24 çizgi ikonlar (çevrimdışı, satır içi)
_ICONS = {
    "cube": '<path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><path d="m3.3 7 8.7 5 8.7-5"/><path d="M12 22V12"/>',
    "wind": '<path d="M17.7 7.7a2.5 2.5 0 1 1 1.8 4.3H2"/><path d="M9.6 4.6A2 2 0 1 1 11 8H2"/><path d="M12.6 19.4A2 2 0 1 0 14 16H2"/>',
    "compass": '<circle cx="12" cy="12" r="10"/><path d="m16.24 7.76-2.12 6.36-6.36 2.12 2.12-6.36z"/>',
    "cpu": '<rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M15 2v2M15 20v2M2 15h2M2 9h2M20 15h2M20 9h2M9 2v2M9 20v2"/>',
    "terminal": '<path d="m4 17 6-6-6-6"/><path d="M12 19h8"/>',
    "layers": '<path d="m12 2 10 5-10 5L2 7z"/><path d="m2 17 10 5 10-5"/><path d="m2 12 10 5 10-5"/>',
    "chart": '<path d="M3 3v18h18"/><path d="m19 9-5 5-4-4-3 3"/>',
    "sliders": '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
    "history": '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l4 2"/>',
    "compare": '<path d="M16 3h5v5"/><path d="M8 3H3v5"/><path d="M12 22v-8.3a4 4 0 0 0-1.17-2.83L3 3"/><path d="m15 9 6-6"/>',
    "file": '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/>',
    "login": '<path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"/><path d="m10 17 5-5-5-5"/><path d="M15 12H3"/>',
    "thermostat": '<path d="M14 4v10.54a4 4 0 1 1-4 0V4a2 2 0 0 1 4 0Z"/>',
    "verified": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10"/><path d="m9 12 2 2 4-4"/>',
    "chat": '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/><path d="M8 9h8M8 13h5"/>',
    "play": '<circle cx="12" cy="12" r="10"/><path d="m10 8 6 4-6 4z"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "tool": '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>',
}

LOGO_SVG = ('<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#e0f2fe" stroke-width="1.8" '
            'stroke-linecap="round"><path d="M2 8c3-3 6 3 10 0s7-3 10 0"/><path d="M2 13c3-3 6 3 10 0s7-3 10 0" '
            'opacity=".75"/><path d="M2 18c3-3 6 3 10 0s7-3 10 0" opacity=".5"/></svg>')


def icon(name: str, size: int = 16) -> str:
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            f'stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">{_ICONS.get(name, _ICONS["cube"])}</svg>')


def css() -> str:
    return f"<style>{CSS_FILE.read_text(encoding='utf-8')}</style>"


def esc(x) -> str:
    return html.escape(str(x))


def topbar(status_html: str, chips: list[tuple[str, str]]) -> str:
    chip_html = "".join(f'<span class="chip">{esc(k)} <b>{esc(v)}</b></span>' for k, v in chips)
    return (f'<div class="cfd-topbar"><div class="cfd-brand"><div class="logo">{LOGO_SVG}</div><div>'
            f'<div class="name">CFD_ENGINE</div><div class="sub">Sanal rüzgâr tüneli ve akış test masası</div>'
            f'</div></div><div class="meta">{chip_html}{status_html}</div></div>')


def pill(text: str, tone: str = "idle") -> str:
    return f'<span class="pill {tone}">{esc(text)}</span>'


def card_head(title: str, desc: str = "", ic: str = "cube") -> str:
    d = f'<div class="d">{esc(desc)}</div>' if desc else ""
    return f'<div class="card-head"><div class="ic">{icon(ic)}</div><div><div class="t">{esc(title)}</div>{d}</div></div>'


def page_head(title: str, desc: str = "") -> str:
    d = f'<div class="d">{esc(desc)}</div>' if desc else ""
    return f'<div class="page-head"><div class="t">{esc(title)}</div>{d}</div>'


def num(v, nd: int = 4) -> str:
    """Anlamlı basamaklı, Türkçe ondalık virgüllü gösterim."""
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "—"
    if isinstance(v, bool):
        return "evet" if v else "hayır"
    if isinstance(v, int) or (isinstance(v, float) and v.is_integer() and abs(v) >= 1000):
        return f"{int(v):,}".replace(",", ".")
    a = abs(v)
    if a != 0 and (a < 1e-3 or a >= 1e6):
        return f"{v:.2e}".replace(".", ",")
    digits = max(nd - 1 - int(math.floor(math.log10(a))), 0) if a else 2
    s = f"{v:,.{digits}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def kpis(items: list[tuple], compact: bool = False) -> str:
    """items: (etiket, değer, birim, alt_yazi, vurgu_rengi)"""
    out = []
    for it in items:
        k, v, unit, sub, accent = (list(it) + [""] * 5)[:5]
        style = f' style="--accent:{accent}"' if accent else ""
        u = f"<small>{esc(unit)}</small>" if unit else ""
        s = f'<div class="s">{esc(sub)}</div>' if sub else ""
        out.append(f'<div class="kpi"{style}><div class="k">{esc(k)}</div><div class="v">{esc(v)}{u}</div>{s}</div>')
    return f'<div class="kpis{" compact" if compact else ""}">{"".join(out)}</div>'


def note(text: str, tone: str = "warn") -> str:
    """'KOD: açıklama' biçimindeki uyarı -> etiketli satır."""
    m = re.match(r"^([A-Z_]{3,}):\s*(.*)$", str(text), re.S)
    tag, body = (m.group(1), m.group(2)) if m else ({"warn": "UYARI", "info": "BİLGİ", "ok": "OK", "err": "HATA"}[tone], text)
    return f'<div class="note {tone}"><span class="tag">{esc(tag)}</span><span>{esc(body)}</span></div>'


# ----------------------------------------------------------------------------- canlı is durumu
STAGES = [("CAD", "Geometri"), ("MESH", "Ağ"), ("SOLVE", "Çözüm"), ("REPORT", "Rapor")]
_RE_ITER = re.compile(r"\[SOLVE\] iter\s+(\d+)")
_RE_BATCH = re.compile(r"\[(OPT|SWEEP|VALIDATE|MESH-STUDY) (\d+)/(\d+)\]")
_RE_PCT = re.compile(r"\[SOLVE\] t = \S+ s\s+\(%(\d+)\)")


_FOLD = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def _fold(s: str) -> str:
    """Türkçe karakterleri ASCII'ye katlar (eski ve yeni log biçimleri aynı ayrıştırılsın)."""
    return s.translate(_FOLD).upper()


def parse_progress(lines: list[str], iters_total: int | None) -> dict:
    """Log kuyruğundan aşama, iterasyon ve toplu is (opt/sweep) ilerlemesini çıkarır."""
    stage, it, batch, state, pct = None, None, None, None, None
    for ln in lines:
        for key, _ in STAGES:
            if f"[{key}]" in ln:
                stage = key
        m = _RE_ITER.search(ln)
        if m:
            it = int(m.group(1))
        m = _RE_PCT.search(ln)
        if m:
            pct = int(m.group(1))
        m = _RE_BATCH.search(ln)
        if m:
            batch = (m.group(1), int(m.group(2)), int(m.group(3)))
        f = _fold(ln)
        if "=== ERROR_DIGEST ===" in ln:
            state = "error"
        elif "OPTIMIZASYON OZETI" in f or "TARAMA OZETI" in f or "DOGRULAMA OZETI" in f \
                or "AG BAGIMSIZLIGI OZETI" in f:  # katlanmis (ASCII) karsilastirma
            state = "done"
        elif "+-- SONUC" in f and batch is None:
            state = "done"
        elif "PREFLIGHT OK" in f or "ON KONTROL TAMAM" in f:
            state = "preflight"
    frac = None
    if stage == "SOLVE" and pct is not None:
        frac = min(pct / 100.0, 1.0)
    elif stage == "SOLVE" and it and iters_total:
        frac = min(it / iters_total, 1.0)
    return {"stage": stage, "iter": it, "iters": iters_total, "frac": frac, "batch": batch, "state": state}


def stepper(stage: str | None, finished: bool = False) -> str:
    keys = [k for k, _ in STAGES]
    cur = len(keys) if finished else (keys.index(stage) if stage in keys else -1)
    parts = []
    for i, (k, label) in enumerate(STAGES):
        cls = "done" if i < cur else "active" if i == cur else ""
        mark = "✓" if i < cur else str(i + 1)
        parts.append(f'<span class="step {cls}"><span class="n">{mark}</span>{esc(label)}</span>')
    return '<div class="stepper">' + '<span class="step-sep"></span>'.join(parts) + "</div>"


def progress(frac: float, left: str, right: str) -> str:
    pct = max(0.0, min(frac, 1.0)) * 100
    return (f'<div class="prog"><div style="width:{pct:.1f}%"></div></div>'
            f'<div class="prog-l"><span>{esc(left)}</span><span>{esc(right)}</span></div>')


def side_card(rows: list[tuple[str, str]], head_html: str = "") -> str:
    r = "".join(f'<div class="row"><span>{esc(k)}</span><b>{esc(v)}</b></div>' for k, v in rows)
    return f'<div class="side-card">{head_html}{r}</div>'


# ----------------------------------------------------------------------------- rapor (iframe) koyu kaplamasi
REPORT_DARK_CSS = """<style>
body{background:#0e0f11!important;color:#e9e9e6!important;font-family:Inter,Segoe UI,Arial,sans-serif}
.wrap{max-width:none!important}.sub,.card .k{color:#9a9da5!important}
h1{color:#e9e9e6}h2{color:#e9e9e6;border-bottom-color:#2a2d33!important}
.card{background:#16171a!important;border-color:#2a2d33!important;border-radius:12px!important}
table{background:#16171a!important;color:#e9e9e6}td,th{border-color:#2a2d33!important}th{background:#1c1e22!important}
.warn{background:rgba(214,162,67,.07)!important;border-color:rgba(214,162,67,.3)!important;color:#ecd6a6}
.ok{background:rgba(76,174,127,.07)!important;border-color:rgba(76,174,127,.3)!important;color:#c3e4d2}
.fail{background:rgba(220,106,95,.07)!important;border-color:rgba(220,106,95,.3)!important;color:#f0c7c1}
img{border-color:#2a2d33!important;border-radius:10px!important}
code{background:#1c1e22!important;color:#c7c9cc}a{color:#5cc3bb}
::-webkit-scrollbar{width:8px;height:8px}::-webkit-scrollbar-thumb{background:#383c44;border-radius:8px}
</style>"""


def dark_report(text: str) -> str:
    return text.replace("</head>", REPORT_DARK_CSS + "</head>", 1) if "</head>" in text else REPORT_DARK_CSS + text
