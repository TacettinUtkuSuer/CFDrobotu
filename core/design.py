"""Tasarım çalışmaları: amaç tanımı (min / max / hedef), Pareto cephesi, hassasiyet (tornado) raporları.

Amaç sözdizimi (--objective / --objectives):
  dp | dp_static | cd | fd | q | mdot | t_out | dt | heat | torque | power | ma | st | cl | <metrics anahtarı>
  share:<çıkış>        çıkış debi payı [%]
  ':min' (varsayılan) | ':max' | ':target=<değer>' (ters tasarım: |f - hedef| en küçüklenir)
Örnek: 'dp:min,share:outlet_1:target=50'
"""
from __future__ import annotations

import html
import math
import time
from pathlib import Path

ALIASES = {"dp": "delta_p_total_pa", "dp_total": "delta_p_total_pa", "dp_static": "delta_p_static_pa",
           "cd": "cd", "fd": "fd_n", "q": "flow_lpm", "flow": "flow_lpm", "mdot": "mass_flow_kgs",
           "t_out": "t_out_k", "dt": "dt_k", "heat": "heat_w", "torque": "torque_nm", "power": "shaft_power_w",
           "ma": "mach_max", "st": "strouhal", "cl": "cl_rms", "umax": "u_max_ms"}
LABELS = {"delta_p_total_pa": "dP_total [Pa]", "delta_p_static_pa": "dP_static [Pa]", "cd": "Cd", "fd_n": "Fd [N]",
          "flow_lpm": "Q [L/dk]", "mass_flow_kgs": "m [kg/s]", "t_out_k": "T_çıkış [K]", "dt_k": "dT [K]",
          "heat_w": "Q_duvar [W]", "torque_nm": "tork [N m]", "shaft_power_w": "mil gücü [W]", "mach_max": "max Ma",
          "strouhal": "St", "cl_rms": "Cl_rms", "u_max_ms": "max |U| [m/s]"}
PENALTY = 1e12


class ObjectiveError(ValueError):
    pass


def parse_objective(spec: str | None, flow: str) -> dict:
    """Tek amaç: {'key', 'label', 'sense': min|max|target, 'target'}."""
    spec = (spec or "").strip()
    if not spec:
        key = "cd" if flow == "external" else "delta_p_total_pa"
        return {"key": key, "label": LABELS[key], "sense": "min", "target": None, "spec": key}
    parts = spec.split(":")
    sense, target = "min", None
    tail = parts[-1].lower()
    if tail in ("min", "max"):
        sense = tail
        parts = parts[:-1]
    elif tail.startswith("target=") or tail.startswith("hedef="):
        sense = "target"
        try:
            target = float(tail.split("=", 1)[1])
        except ValueError:
            raise ObjectiveError(f"Geçersiz hedef değeri: {spec}") from None
        parts = parts[:-1]
    if not parts or not parts[0]:
        raise ObjectiveError(f"Geçersiz amaç: {spec}")
    if parts[0].lower() == "share":
        if len(parts) != 2:
            raise ObjectiveError("Çıkış payı amacı 'share:<çıkış_adı>' biçiminde olmalı (ör. share:outlet_1).")
        key = f"share:{parts[1]}"
        label = f"{parts[1]} payı [%]"
    else:
        key = ALIASES.get(parts[0].lower(), parts[0])
        label = LABELS.get(key, key)
    if sense == "target":
        label = f"|{label} - {target:g}|"
    elif sense == "max":
        label = f"{label} (maks.)"
    return {"key": key, "label": label, "sense": sense, "target": target, "spec": spec}


def parse_objectives(text: str, flow: str) -> list[dict]:
    objs = [parse_objective(t, flow) for t in (text or "").split(",") if t.strip()]
    if len(objs) < 2:
        raise ObjectiveError("--objectives en az iki amaç içermeli (ör. 'dp:min,q:max').")
    return objs


def raw_value(s: dict | None, key: str) -> float | None:
    if not s:
        return None
    m = s.get("metrics", {})
    if key.startswith("share:"):
        nm = key.split(":", 1)[1]
        for o in m.get("outlets", []):
            if o["name"] == nm:
                return float(o["share_pct"])
        return None
    v = m.get(key)
    return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else None


def score(s: dict | None, obj: dict) -> tuple[float, float | None]:
    """(en küçüklenecek puan, ham değer). Başarısız / eksik -> (PENALTY, None)."""
    v = raw_value(s, obj["key"])
    if v is None:
        return PENALTY, None
    if obj["sense"] == "max":
        return -v, v
    if obj["sense"] == "target":
        return abs(v - obj["target"]), v
    return v, v


# =============================================================================
# Pareto
# =============================================================================
def pareto_front(points: list[list[float]]) -> list[int]:
    """En küçükleme yönünde baskın olmayan noktaların indeksleri (puanlar zaten min yönlü)."""
    idx = []
    for i, p in enumerate(points):
        dom = False
        for j, q in enumerate(points):
            if j != i and all(a <= b for a, b in zip(q, p)) and any(a < b for a, b in zip(q, p)):
                dom = True
                break
        if not dom:
            idx.append(i)
    return idx


def knee_point(points: list[list[float]], front: list[int]) -> int | None:
    """Uzlaşma noktası: normalize edilmiş ideal noktaya en yakın Pareto üyesi."""
    if not front:
        return None
    d = len(points[0])
    lo = [min(points[i][k] for i in front) for k in range(d)]
    hi = [max(points[i][k] for i in front) for k in range(d)]
    def dist(i):
        return math.sqrt(sum(((points[i][k] - lo[k]) / ((hi[k] - lo[k]) or 1.0)) ** 2 for k in range(d)))
    return min(front, key=dist)


def _css():
    from core.report import CSS
    return CSS


def write_pareto_report(out: Path, base: str, log: list[dict], objs: list[dict], front: list[int],
                        knee: int | None, args) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from core.report import _atomic_write_text, _png_b64, fmt
    ok = [e for e in log if e["status"] == "OK"]
    img = ""
    if len(objs) >= 2 and ok:
        fig, ax = plt.subplots(figsize=(6.4, 4.4))
        xs = [e["raw"][0] for e in ok]
        ys = [e["raw"][1] for e in ok]
        ax.scatter(xs, ys, s=28, color="#8c959f", label="değerlendirme", zorder=2)
        fr = sorted((e for e in ok if e.get("pareto")), key=lambda e: e["raw"][0])
        ax.plot([e["raw"][0] for e in fr], [e["raw"][1] for e in fr], "o-", color="#1f8a82", lw=1.6,
                label="Pareto cephesi", zorder=3)
        for e in ok:
            ax.annotate(f"e{e['eval']:02d}", (e["raw"][0], e["raw"][1]), fontsize=7, xytext=(3, 3),
                        textcoords="offset points", color="#57606a")
        kn = [e for e in ok if e.get("knee")]
        if kn:
            ax.scatter([kn[0]["raw"][0]], [kn[0]["raw"][1]], s=140, facecolors="none", edgecolors="#cf222e", lw=2,
                       label="uzlaşma noktası", zorder=4)
        ax.set_xlabel(objs[0]["label"].replace(" (maks.)", "") + f" ({objs[0]['sense']})")
        ax.set_ylabel(objs[1]["label"].replace(" (maks.)", "") + f" ({objs[1]['sense']})")
        ax.grid(True, alpha=0.3)
        ax.legend(fontsize=8)
        img = f'<img src="data:image/png;base64,{_png_b64(fig)}">'
    hl = ' style="background:#dafbe1;font-weight:600"'
    head = "".join(f"<th>{html.escape(o['spec'])}</th>" for o in objs)
    rows = "".join(
        f"<tr{hl if e.get('knee') else ''}><td>{e['eval']}</td><td>{html.escape(str(e['params']))}</td>"
        + "".join(f"<td>{fmt(v, 5)}</td>" for v in (e.get("raw") or [None] * len(objs)))
        + f"<td>{'evet' if e.get('pareto') else ''}</td>"
        f"<td><a href='{html.escape(e['case'])}/report.html'>{html.escape(e['case'])}</a></td></tr>"
        for e in log)
    doc = f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8"><title>Pareto - {html.escape(base)}</title>
<style>{_css()}</style></head><body><div class="wrap"><h1>Çok amaçlı tasarım: {html.escape(base)}</h1>
<div class="sub">{time.strftime('%Y-%m-%d %H:%M')} &middot; {html.escape(str(args.script))} &middot; {len(ok)} geçerli değerlendirme
 &middot; Pareto cephesi {sum(1 for e in ok if e.get('pareto'))} tasarım &middot; yeşil satır: uzlaşma noktası (normalize ideal noktaya en yakın)</div>
<h2>Amaç uzayı</h2>{img or '<div class="sub">Grafik için en az iki amaç ve bir geçerli değerlendirme gerekir.</div>'}
<h2>Değerlendirmeler</h2><table><tr><th>#</th><th>Parametreler</th>{head}<th>Pareto</th><th>Rapor</th></tr>{rows}</table>
<p class="sub">Pareto cephesi: hiçbir amaçta kötüleşmeden başka bir amacı iyileştirmenin mümkün olmadığı tasarımlar.
Değerler ham metriklerdir; 'target' amaçlarında baskınlık |değer - hedef| üzerinden hesaplanır.</p>
</div></body></html>"""
    _atomic_write_text(out, doc)
    return out


# =============================================================================
# Hassasiyet (tornado)
# =============================================================================
def tornado_rows(base_val: float, names: list[str], lo_vals: list, hi_vals: list, lo_p: list, hi_p: list) -> list[dict]:
    rows = []
    for nm, vl, vh, pl, ph in zip(names, lo_vals, hi_vals, lo_p, hi_p):
        dl = None if vl is None else vl - base_val
        dh = None if vh is None else vh - base_val
        swing = abs((vh if vh is not None else base_val) - (vl if vl is not None else base_val))
        rows.append({"name": nm, "lo_param": pl, "hi_param": ph, "lo": vl, "hi": vh, "d_lo": dl, "d_hi": dh,
                     "swing": swing, "swing_pct": swing / abs(base_val) * 100 if base_val else None})
    rows.sort(key=lambda r: -r["swing"])
    return rows


def write_tornado_report(out: Path, base: str, obj: dict, base_params: list[float], base_val: float,
                         rows: list[dict], delta_pct: float, args) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from core.report import _atomic_write_text, _png_b64, fmt
    img = ""
    if rows:
        fig, ax = plt.subplots(figsize=(7, 0.6 * len(rows) + 1.6))
        y = list(range(len(rows)))[::-1]
        for yi, r in zip(y, rows):
            if r["d_lo"] is not None:
                ax.barh(yi, r["d_lo"], color="#8c959f", height=0.55)
            if r["d_hi"] is not None:
                ax.barh(yi, r["d_hi"], color="#1f8a82", height=0.55)
        ax.axvline(0, color="#1f2328", lw=1)
        ax.set_yticks(y)
        ax.set_yticklabels([r["name"] for r in rows])
        ax.set_xlabel(f"{obj['label']} değişimi (taban {base_val:.5g})")
        ax.barh([], [], color="#8c959f", label=f"-%{delta_pct:g}")
        ax.barh([], [], color="#1f8a82", label=f"+%{delta_pct:g}")
        ax.legend(fontsize=8, loc="lower right")
        ax.grid(True, axis="x", alpha=0.3)
        img = f'<img src="data:image/png;base64,{_png_b64(fig)}">'
    body = "".join(
        f"<tr><td>{html.escape(r['name'])}</td><td>{fmt(r['lo_param'], 5)} / {fmt(r['hi_param'], 5)}</td>"
        f"<td>{fmt(r['lo'], 5)}</td><td>{fmt(r['hi'], 5)}</td><td>{fmt(r['swing'], 4)}</td>"
        f"<td>{fmt(r['swing_pct'], 3, '%')}</td></tr>" for r in rows)
    doc = f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8"><title>Hassasiyet - {html.escape(base)}</title>
<style>{_css()}</style></head><body><div class="wrap"><h1>Hassasiyet analizi: {html.escape(base)}</h1>
<div class="sub">{time.strftime('%Y-%m-%d %H:%M')} &middot; {html.escape(str(args.script))} &middot; taban {base_params}
 &middot; ±%{delta_pct:g} &middot; amaç {html.escape(obj['label'])} = {fmt(base_val, 5)}</div>
<h2>Tornado</h2>{img or '<div class="sub">Geçerli sonuç yok.</div>'}
<h2>Tablo (etki sırasına göre)</h2><table><tr><th>Parametre</th><th>-/+ değer</th><th>sonuç (-)</th><th>sonuç (+)</th>
<th>salınım</th><th>salınım / taban</th></tr>{body}</table>
<p class="sub">Tek seferde-bir-parametre (OAT) yöntemi: diğer parametreler taban değerde tutulur. Etkileşimleri görmek için
opt / sweep kullanın. Salınım, sayısal belirsizlikten (GCI) küçükse anlamlı değildir.</p></div></body></html>"""
    _atomic_write_text(out, doc)
    return out
