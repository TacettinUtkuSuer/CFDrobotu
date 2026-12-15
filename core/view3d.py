"""Etkilesimli 3B gorunumler (plotly): geometri onizleme ve sonuc sahnesi.

Veri kaynaklari (diskteki .npz, agir isleme yok):
  * onizleme: core.cad -> `run --preview-out X.npz`   (v, f, lab, names, meta, [ghost_v, ghost_f])
  * sonuc   : core.report -> runs/<vaka>/view3d.npz  (wall_*, s0/s1/s2_*, stream_*)
Plotly JS, Streamlit icinde gomuludur; HTML disa aktarimi JS'i dosyaya katar -> tamamen cevrimdisi calisir.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

PORT_COLORS = {"inlet": "#2da44e", "outlet": ["#d1242f", "#e16f24", "#bf3989", "#8250df", "#cf222e", "#9a6700"]}
WALL_COLOR = "#8c959f"
BODY_COLOR = "#4f81bd"
LAYER_LABELS = {"wall": "Duvar / cisim yuzeyi", "s0": "Kesit X (merkez)", "s1": "Kesit Y (merkez)",
                "s2": "Kesit Z (merkez)", "stream": "Akim cizgileri"}
FIELDS = {"U": ("|U| [m/s]", "Turbo"), "p": ("p [Pa]", "RdBu_r")}


def _go():
    import plotly.graph_objects as go
    return go


def _layout(fig, title: str):
    fig.update_layout(title=dict(text=title, x=0.01, font=dict(size=14)), height=620,
                      margin=dict(l=0, r=0, t=40, b=0), legend=dict(itemsizing="constant", x=0.01, y=0.95),
                      scene=dict(aspectmode="data", xaxis_title="x [mm]", yaxis_title="y [mm]", zaxis_title="z [mm]",
                                 camera=dict(eye=dict(x=1.4, y=-1.6, z=1.0))),
                      uirevision="keep")
    return fig


def _mesh(go, v, f, **kw):
    return go.Mesh3d(x=v[:, 0], y=v[:, 1], z=v[:, 2], i=f[:, 0], j=f[:, 1], k=f[:, 2], flatshading=False,
                     lighting=dict(ambient=0.55, diffuse=0.7, specular=0.15, roughness=0.8), **kw)


def _arrow(go, origin, direction, length, color, name, text=None):
    """Ok = cizgi + koni; etiketli."""
    o = np.asarray(origin, float)
    d = np.asarray(direction, float)
    d = d / (np.linalg.norm(d) or 1.0)
    tip = o + d * length
    tr = [go.Scatter3d(x=[o[0], tip[0]], y=[o[1], tip[1]], z=[o[2], tip[2]], mode="lines",
                       line=dict(color=color, width=7), name=name, showlegend=False, hoverinfo="skip"),
          go.Cone(x=[tip[0]], y=[tip[1]], z=[tip[2]], u=[d[0]], v=[d[1]], w=[d[2]], sizemode="absolute",
                  sizeref=length * 0.35, anchor="tip", showscale=False, colorscale=[[0, color], [1, color]],
                  name=name, hoverinfo="name")]
    if text:
        tr.append(go.Scatter3d(x=[tip[0]], y=[tip[1]], z=[tip[2]], mode="text", text=[text], showlegend=False,
                               textfont=dict(size=13, color=color), textposition="top center", hoverinfo="skip"))
    return tr


# =============================================================================
# onizleme
# =============================================================================
def load_preview(path: str | Path) -> dict:
    d = np.load(str(path), allow_pickle=False)
    out = {k: d[k] for k in d.files if k != "meta"}
    out["meta"] = json.loads(str(d["meta"]))
    out["names"] = [str(n) for n in d["names"]]
    return out


def preview_figure(data: dict, show_ghost: bool = True):
    go = _go()
    v, f, lab, names, meta = data["v"], data["f"], data["lab"], data["names"], data["meta"]
    traces = []
    out_k = 0
    for i, nm in enumerate(names):
        sel = f[lab == i]
        if not len(sel):
            continue
        if nm.startswith("inlet"):
            color, op = PORT_COLORS["inlet"], 1.0
        elif nm.startswith("outlet"):
            color, op = PORT_COLORS["outlet"][out_k % len(PORT_COLORS["outlet"])], 1.0
            out_k += 1
        elif nm == "body":
            color, op = BODY_COLOR, 1.0
        else:
            color, op = WALL_COLOR, 0.35
        traces.append(_mesh(go, v, sel, color=color, opacity=op, name=nm, showlegend=True, hoverinfo="name"))
    if show_ghost and "ghost_v" in data:
        traces.append(_mesh(go, data["ghost_v"], data["ghost_f"], color="#c9a227", opacity=0.12,
                            name="orijinal parca (cidar)", showlegend=True, hoverinfo="name"))
    size = float(np.linalg.norm(np.ptp(v, axis=0)))
    if meta.get("flow") == "external":
        d = np.array(meta.get("flow_dir", [1, 0, 0]), float)
        c = np.array(meta.get("body_center", v.mean(0) / 1000)) * 1000
        start = c - d * (0.5 * float(np.ptp(v @ d)) + 0.45 * size)
        traces += _arrow(go, start, d, 0.3 * size, "#0969da", "akis yonu", "akis")
    else:
        for nm, p in meta.get("ports", {}).items():
            c = np.array(p["center"]) * 1000
            n_out = np.array(p["normal_out"], float)
            L = max(p["dh_m"] * 1000 * 1.2, 0.08 * size)
            if nm.startswith("inlet"):
                traces += _arrow(go, c + n_out * L * 1.15, -n_out, L, PORT_COLORS["inlet"], nm, nm)
            else:
                idx = [k for k in meta["ports"] if k.startswith("outlet")].index(nm)
                traces += _arrow(go, c, n_out, L, PORT_COLORS["outlet"][idx % 6], nm, nm)
    fig = go.Figure(traces)
    return _layout(fig, "Geometri onizleme - yamalar ve akis yonu")


def preview_table(meta: dict) -> list[dict]:
    rows = []
    for nm, p in meta.get("ports", {}).items():
        c = np.array(p["center"]) * 1000
        rows.append({"yama": nm, "Dh [mm]": round(p["dh_m"] * 1000, 3), "alan [mm2]": round(p["area_m2"] * 1e6, 2),
                     "merkez [mm]": f"({c[0]:.1f}, {c[1]:.1f}, {c[2]:.1f})",
                     "dis normal": "(" + ", ".join(f"{x:+.2f}" for x in p["normal_out"]) + ")"})
    return rows


def preview_facts(meta: dict) -> dict:
    lo, hi = np.array(meta["bbox_min"]) * 1000, np.array(meta["bbox_max"]) * 1000
    ext = hi - lo
    facts = {"Boyutlar [mm]": f"{ext[0]:.4g} x {ext[1]:.4g} x {ext[2]:.4g}",
             "Hacim [cm3]": f"{meta['volume_m3'] * 1e6:.4g}",
             "Yuzey alani [cm2]": f"{meta['surface_area_m2'] * 1e4:.4g}",
             "Uclgen": f"{meta['n_triangles']:,}"}
    if meta.get("flow") == "external":
        facts["Aref [cm2]"] = f"{meta['aref_m2'] * 1e4:.4g}"
        facts["Lref [mm]"] = f"{meta['lref_m'] * 1e3:.4g}"
    else:
        facts["Dh giris [mm]"] = f"{meta['dh_m'] * 1e3:.4g}"
        facts["Yonler"] = f"{meta.get('inlet_dir_used', '?')} -> {meta.get('outlet_dirs_used', '?')}"
    x = meta.get("fluid_extracted")
    if x:
        facts["Akiskan hacmi"] = f"cikarildi ({x['openings']} agiz)"
    return facts


# =============================================================================
# sonuc sahnesi
# =============================================================================
def load_result(path: str | Path) -> dict:
    d = np.load(str(path), allow_pickle=False)
    out = {k: d[k] for k in d.files if k != "info"}
    out["info"] = json.loads(str(d["info"])) if "info" in d.files else {}
    return out


def available_layers(data: dict) -> list[str]:
    return [k for k in ("wall", "s0", "s1", "s2", "stream") if f"{k}_v" in data]


def default_layers(data: dict) -> list[str]:
    av = available_layers(data)
    if data.get("info", {}).get("flow") == "external":
        want = ["wall", "s1", "stream"]
    else:
        want = ["wall", "stream"] + ([max(("s0", "s1", "s2"), key=lambda k: len(data.get(f"{k}_f", [])))])
    return [k for k in want if k in av] or av[:2]


def result_figure(data: dict, field: str = "U", layers: list[str] | None = None, wall_opacity: float = 0.25,
                  clip_pct: float = 1.0):
    go = _go()
    layers = layers if layers is not None else default_layers(data)
    label, cscale = FIELDS[field]
    vals = []
    for k in layers:
        if k in ("s0", "s1", "s2") and f"{k}_{field}" in data:
            vals.append(data[f"{k}_{field}"])
        if k == "wall" and field == "p" and "wall_p" in data:
            vals.append(data["wall_p"])
        if k == "stream" and field == "U" and "stream_u" in data:
            vals.append(data["stream_u"])
    allv = np.concatenate([np.asarray(x, float).ravel() for x in vals]) if vals else np.array([0.0, 1.0])
    allv = allv[np.isfinite(allv)]
    if not len(allv):
        allv = np.array([0.0, 1.0])
    cmin, cmax = np.percentile(allv, [clip_pct, 100 - clip_pct]) if clip_pct > 0 else (allv.min(), allv.max())
    if field == "p" and cmin < 0 < cmax:
        m = max(-cmin, cmax)
        cmin, cmax = -m, m
    if cmax <= cmin:
        cmax = cmin + 1e-9
    cbar = dict(title=label, len=0.75)
    traces, bar_used = [], False

    def scalar_kw(values):
        nonlocal bar_used
        kw = dict(intensity=values, intensitymode="vertex", colorscale=cscale, cmin=cmin, cmax=cmax,
                  showscale=not bar_used, colorbar=cbar)
        bar_used = True
        return kw

    for k in layers:
        if f"{k}_v" not in data:
            continue
        if k == "wall":
            if field == "p" and "wall_p" in data:
                traces.append(_mesh(go, data["wall_v"], data["wall_f"], opacity=max(wall_opacity, 0.9),
                                    name=LAYER_LABELS[k], showlegend=True, hovertemplate="p=%{intensity:.4g} Pa",
                                    **scalar_kw(data["wall_p"])))
            else:
                traces.append(_mesh(go, data["wall_v"], data["wall_f"], color=WALL_COLOR, opacity=wall_opacity,
                                    name=LAYER_LABELS[k], showlegend=True, hoverinfo="name"))
        elif k == "stream":
            sv = data["stream_v"]
            line = dict(width=3)
            if field == "U":
                line.update(color=data["stream_u"], colorscale=cscale, cmin=cmin, cmax=cmax,
                            showscale=not bar_used, colorbar=cbar)
                bar_used = True
            else:
                line.update(color="#1f2328")
            traces.append(go.Scatter3d(x=sv[:, 0], y=sv[:, 1], z=sv[:, 2], mode="lines", line=line,
                                       name=LAYER_LABELS[k], showlegend=True, connectgaps=False, hoverinfo="name"))
        else:
            key = f"{k}_{field}"
            if key not in data:
                continue
            fmt = "|U|=%{intensity:.4g} m/s" if field == "U" else "p=%{intensity:.4g} Pa"
            tr = _mesh(go, data[f"{k}_v"], data[f"{k}_f"], opacity=1.0, name=LAYER_LABELS[k],
                       showlegend=True, hovertemplate=fmt, **scalar_kw(data[key]))
            tr.update(lighting=dict(ambient=1.0, diffuse=0.0, specular=0.0, fresnel=0.0))  # kesit: golgesiz, gercek renk
            traces.append(tr)
    fig = go.Figure(traces)
    return _layout(fig, f"Sonuc - {label}")


def figure_html(fig, title: str) -> str:
    """Tek dosya, cevrimdisi (plotly.js gomulu) HTML."""
    return fig.to_html(include_plotlyjs=True, full_html=True, config={"displaylogo": False},
                       default_width="100%", default_height="92vh").replace(
        "<head>", f"<head><meta charset='utf-8'><title>{title}</title>", 1)


def export_html(npz: Path, out: Path, field: str = "U") -> Path:
    """Sonuc (view3d.npz) veya onizleme (.npz) dosyasini bagimsiz HTML'e cevirir."""
    with np.load(str(npz), allow_pickle=False) as d:
        is_preview = "lab" in d.files
    if is_preview:
        fig = preview_figure(load_preview(npz))
    else:
        fig = result_figure(load_result(npz), field=field)
    out.write_text(figure_html(fig, out.stem), encoding="utf-8")
    return out
