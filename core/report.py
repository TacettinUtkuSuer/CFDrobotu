"""Raporlama: dP_total/static, çoklu çıkış debi dağılımı, Cd/Fd, 5 sağlık uyarısı, grafikler,
izole sıfır-GPU kesitler, tek dosya report.html + summary.json, Excel kilidine dayanıklı atomik results.csv,
ERROR_DIGEST ve compare raporu.
"""
from __future__ import annotations

import base64
import csv
import html
import io
import json
import math
import os
import sys
import threading
import time
import traceback
from pathlib import Path

from core import RESULTS_CSV, CFDError, call_python_module, emit_error, emit_json

CSV_COLUMNS = ["timestamp", "run_hash", "case_name", "flow_type", "param_value", "fluid", "quality",
               "turb_model", "velocity_ms", "delta_p_total_pa", "delta_p_static_pa", "cd", "fd_n", "u_max_ms",
               "flow_lpm", "mass_err_pct", "reynolds", "y_plus_avg", "outlet_splits", "mesh_cells", "warnings",
               "status"]


# =============================================================================
# postProcessing okuma
# =============================================================================
def parse_dat(case: Path, fo_name: str) -> tuple[list[str], list[list]]:
    """postProcessing/<fo>/<t>/*.dat -> (sütun adları, satırlar). Yeniden başlatılan koşumlar birleştirilir."""
    base = case / "postProcessing" / fo_name
    if not base.exists():
        return [], []
    cols: list[str] = []
    rows: dict[float, list] = {}
    starts = sorted((d for d in base.iterdir() if d.is_dir()), key=lambda d: float(d.name) if _isnum(d.name) else 0)
    for sd in starts:
        for f in sorted(sd.glob("*.dat")):
            for line in f.read_text(errors="replace").splitlines():
                if line.startswith("#"):
                    parts = [p.strip() for p in line[1:].split("\t") if p.strip()]
                    if parts and parts[0] == "Time":
                        cols = parts
                    continue
                parts = [p.strip() for p in line.split("\t") if p.strip()]
                if not parts or not _isnum(parts[0]):
                    continue
                vals = [float(p) if _isnum(p) else p for p in parts]
                rows.setdefault(vals[0], [])
                rows[vals[0]].append(vals)
    out = []
    for t in sorted(rows):
        out.extend(rows[t] if fo_name == "yPlus" else rows[t][-1:])
    return cols, out


def _isnum(s: str) -> bool:
    try:
        float(s)
        return True
    except (TypeError, ValueError):
        return False


def _col(cols: list[str], rows: list[list], name_part: str) -> list[tuple[float, float]]:
    idx = next((i for i, c in enumerate(cols) if c == name_part), None)
    if idx is None:
        idx = next((i for i, c in enumerate(cols) if name_part in c), None)
    if idx is None:
        return []
    return [(r[0], r[idx]) for r in rows if len(r) > idx and isinstance(r[idx], float)]


# =============================================================================
# metrikler + sağlık
# =============================================================================
def collect_metrics(res, cfg) -> dict:
    """CaseResult -> fiziksel metrikler (SI) + geçmiş serileri."""
    case, meta = res.case_dir, res.meta
    rho = cfg.resolved_rho()
    m: dict = {"flow_type": cfg.flow, "velocity_ms": cfg.vel, "rho": rho, "nu": cfg.resolved_nu(),
               "reynolds": res.phys["reynolds"], "mesh_cells": res.mesh["cells"], "iterations": res.solver["iter"],
               "converged": res.solver["converged"], "u_max_ms": res.solver.get("umax"),
               "cores": res.cores_used, "delta_p_total_pa": None, "delta_p_static_pa": None, "cd": None,
               "fd_n": None, "flow_lpm": None, "mass_err_pct": None, "y_plus_avg": None, "outlets": [],
               "history": {}, "residuals": res.solver.get("history", [])}

    ports = [p for p in meta["patches"] if p.startswith(("inlet", "outlet"))] if cfg.flow == "internal" \
        else ["inlet", "outlet"]
    q, ptot, pst, qmag, qhist, ptot_hist, pst_hist = {}, {}, {}, {}, {}, {}, {}
    for p in ports:
        c, r = parse_dat(case, f"flow_{p}")
        s = _col(c, r, "sum(phi)")
        c2, r2 = parse_dat(case, f"flowmag_{p}")
        sm = _col(c2, r2, "sumMag(phi)")
        c3, r3 = parse_dat(case, f"press_{p}")
        pt = _col(c3, r3, "total(p)")
        ps = _col(c3, r3, "weightedAverage(p)")
        if s:
            q[p], qhist[p] = s[-1][1], dict(s)
        if sm:
            qmag[p] = sm[-1][1]
        if pt:
            ptot[p], ptot_hist[p] = pt[-1][1], dict(pt)
        if ps:
            pst[p], pst_hist[p] = ps[-1][1] * rho, {t: v * rho for t, v in ps}

    inlets = [p for p in ports if p.startswith("inlet") and p in q]
    outlets = [p for p in ports if p.startswith("outlet") and p in q]
    if inlets and outlets:
        q_in = -sum(q[p] for p in inlets)
        q_out = sum(q[p] for p in outlets)
        m["q_in_m3s"], m["q_out_m3s"] = q_in, q_out
        m["flow_lpm"] = q_in * 60000.0
        m["mass_err_pct"] = abs(q_in - q_out) / abs(q_in) * 100 if q_in else None

        def mw(vals: dict, plist: list[str], sign: float) -> float | None:
            if not all(p in vals for p in plist):
                return None
            w = [sign * q[p] for p in plist]
            sw = sum(w)
            return sum(wi * vals[p] for wi, p in zip(w, plist)) / sw if sw else None

        if cfg.flow == "internal":
            p0_in, p0_out = mw(ptot, inlets, -1), mw(ptot, outlets, 1)
            ps_in, ps_out = mw(pst, inlets, -1), mw(pst, outlets, 1)
            if p0_in is not None and p0_out is not None:
                m["delta_p_total_pa"] = p0_in - p0_out
            if ps_in is not None and ps_out is not None:
                m["delta_p_static_pa"] = ps_in - ps_out
            times = sorted(set.intersection(*[set(ptot_hist[p]) for p in inlets + outlets])) \
                if all(p in ptot_hist for p in inlets + outlets) else []
            hist = []
            for t in times:
                wi = [-qhist[p].get(t, q[p]) for p in inlets]
                wo = [qhist[p].get(t, q[p]) for p in outlets]
                if sum(wi) and sum(wo):
                    a = sum(w * ptot_hist[p][t] for w, p in zip(wi, inlets)) / sum(wi)
                    b = sum(w * ptot_hist[p][t] for w, p in zip(wo, outlets)) / sum(wo)
                    hist.append((t, a - b))
            m["history"]["delta_p_total_pa"] = hist
        for p in outlets:
            back = max(0.0, (qmag.get(p, q[p]) - q[p]) / 2)
            m["outlets"].append({"name": p, "flow_lpm": q[p] * 60000.0,
                                 "share_pct": q[p] / q_out * 100 if q_out else 0.0,
                                 "backflow_pct": back / abs(q[p]) * 100 if q[p] else 0.0,
                                 "p_total_pa": ptot.get(p), "p_static_pa": pst.get(p)})
        m["inlets"] = [{"name": p, "flow_lpm": -q[p] * 60000.0, "p_total_pa": ptot.get(p),
                        "p_static_pa": pst.get(p)} for p in inlets]

    if cfg.flow == "external":
        c, r = parse_dat(case, "forceCoeffs")
        cd = _col(c, r, "Cd")
        cl = _col(c, r, "Cl")
        if cd:
            m["cd"] = cd[-1][1]
            m["fd_n"] = m["cd"] * 0.5 * rho * cfg.vel ** 2 * meta["aref_m2"]
            m["history"]["cd"] = cd
        if cl:
            m["cl"] = cl[-1][1]
        m["aref_m2"], m["lref_m"] = meta["aref_m2"], meta["lref_m"]

    c, r = parse_dat(case, "yPlus")
    if r:
        last_t = r[-1][0]
        vals = [row[-1] for row in r if row[0] == last_t and isinstance(row[-1], float)
                and str(row[1]).startswith(("wall", "body"))]
        if vals:
            m["y_plus_avg"] = sum(vals) / len(vals)
    return m


def health_checks(m: dict, cfg) -> list[str]:
    """5 otomatik mühendislik sağlık uyarısı."""
    w = []
    # 1) Yakınsama
    key = "cd" if cfg.flow == "external" else "delta_p_total_pa"
    hist = m["history"].get(key) or []
    tail = [v for _, v in hist[-50:]]
    if len(tail) >= 10:
        mean = sum(tail) / len(tail)
        span = max(tail) - min(tail)
        if mean and span / abs(mean) > 0.01:
            w.append(f"CONVERGENCE: son 50 iterasyonda {key} %{span / abs(mean) * 100:.1f} değişiyor; "
                     "--iter artırın veya ağı iyileştirin.")
    res = m.get("residuals") or []
    if res:
        last = res[-1][1]
        big = {k: v for k, v in last.items() if v > 1e-3}
        if big:
            w.append("CONVERGENCE: son artıklar 1e-3 üstünde (" +
                     ", ".join(f"{k}={v:.1e}" for k, v in big.items()) + ").")
    # 2) Kütle korunumu
    if m.get("mass_err_pct") is not None and m["mass_err_pct"] > 1.0:
        w.append(f"MASS_BALANCE: giriş/çıkış debi farkı %{m['mass_err_pct']:.2f} (> %1); yakınsama veya ağ sorunu.")
    # 3) Mach
    if cfg.fluid == "air" and cfg.rho is None and (m.get("u_max_ms") or 0) > 100:
        w.append(f"MACH: max hız {m['u_max_ms']:.0f} m/s (> 100 m/s, Ma > 0.3); sıkıştırılamaz varsayım geçersiz.")
    # 4) Geri akış
    for o in m.get("outlets", []):
        if o["backflow_pct"] > 0.5:
            w.append(f"BACKFLOW: '{o['name']}' yüzeyinde %{o['backflow_pct']:.1f} ters akış; çıkış kanalini uzatin.")
    # 5) y+
    yp = m.get("y_plus_avg")
    if yp is not None and cfg.turb != "laminar":
        if cfg.turb == "kEpsilon" and yp < 30:
            w.append(f"YPLUS: ortalama y+ = {yp:.1f}; kEpsilon duvar fonksiyonu için y+ > 30 olmalı.")
        elif 5 < yp < 30:
            w.append(f"YPLUS: ortalama y+ = {yp:.1f} tampon bölgede (5-30); sınır tabakası doğruluğu düşük.")
        elif yp > 300:
            w.append(f"YPLUS: ortalama y+ = {yp:.0f} (> 300); duvar ağı çok kaba.")
    return w


# =============================================================================
# grafikler (ana süreç, Agg) + kesitler (izole alt süreç)
# =============================================================================
def _png_b64(fig) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=110, bbox_inches="tight")
    import matplotlib.pyplot as plt
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def make_plots(m: dict, cfg) -> dict:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    out = {}
    res = m.get("residuals") or []
    if res:
        fig, ax = plt.subplots(figsize=(6.4, 3.4))
        fields = sorted({k for _, r in res for k in r})
        for f in fields:
            xs = [it for it, r in res if f in r]
            ys = [r[f] for it, r in res if f in r]
            ax.semilogy(xs, ys, label=f, lw=1.2)
        ax.set_xlabel("İterasyon")
        ax.set_ylabel("Başlangıç artığı")
        ax.set_title("Artıklar")
        ax.grid(True, which="both", alpha=0.3)
        ax.legend(fontsize=8, ncol=3)
        out["residuals"] = _png_b64(fig)
    key = "cd" if cfg.flow == "external" else "delta_p_total_pa"
    hist = m["history"].get(key) or []
    if hist:
        fig, ax = plt.subplots(figsize=(6.4, 3.4))
        ax.plot([t for t, _ in hist], [v for _, v in hist], color="#1f6feb", lw=1.4)
        ax.set_xlabel("İterasyon")
        ax.set_ylabel("Cd" if key == "cd" else "dP_total [Pa]")
        ax.set_title("Hedef metrik geçmişi")
        ax.grid(True, alpha=0.3)
        if len(hist) > 20:
            vals = [v for _, v in hist[len(hist) // 5:]]
            lo, hi = min(vals), max(vals)
            pad = (hi - lo) * 0.2 or abs(hi) * 0.05 or 1
            ax.set_ylim(lo - pad, hi + pad)
        out["metric"] = _png_b64(fig)
    if m.get("outlets") and len(m["outlets"]) > 1:
        fig, ax = plt.subplots(figsize=(6.4, 3.0))
        names = [o["name"] for o in m["outlets"]]
        shares = [o["share_pct"] for o in m["outlets"]]
        bars = ax.bar(names, shares, color="#2da44e")
        for b, s in zip(bars, shares):
            ax.text(b.get_x() + b.get_width() / 2, b.get_height(), f"%{s:.1f}", ha="center", va="bottom", fontsize=9)
        ax.set_ylabel("Debi payi [%]")
        ax.set_title("Çıkış debi dağılımı")
        ax.grid(True, axis="y", alpha=0.3)
        out["splits"] = _png_b64(fig)
    return out


def slice_images(case: Path, meta: dict, cfg, timeout: float = 20.0) -> tuple[dict, str | None]:
    """Merkez düzlem U ve p konturlari. VTK sızıntısına karşı 20 sn zaman aşımlı ayrı süreçte."""
    args = {"cmd": "slice", "case": str(case), "rho": cfg.resolved_rho(), "flow": cfg.flow,
            "bbox_min": meta["bbox_min"], "bbox_max": meta["bbox_max"],
            "flow_dir": meta.get("flow_dir"), "out": str(case / "slices")}
    try:
        r = call_python_module("core.report", args, timeout=timeout, stage="REPORT")
        imgs = {}
        for k, p in r.get("images", {}).items():
            imgs[k] = base64.b64encode(Path(p).read_bytes()).decode()
        return imgs, None
    except CFDError as e:
        return {}, e.reason
    except Exception as e:  # noqa: BLE001
        return {}, f"{type(e).__name__}: {e}"


def _slice_worker(a: dict) -> dict:
    os.environ.setdefault("PYVISTA_OFF_SCREEN", "true")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    import pyvista as pv
    from matplotlib.tri import Triangulation

    case = Path(a["case"])
    reader = pv.OpenFOAMReader(str(case / "case.foam"))
    times = reader.time_values
    if len(times) == 0:
        raise RuntimeError("zaman klasörü yok")
    reader.set_active_time_value(times[-1])
    reader.disable_all_patch_arrays()
    reader.enable_patch_array("internalMesh")
    data = reader.read()
    mesh = data["internalMesh"] if "internalMesh" in data.keys() else data[0]
    bmin, bmax = np.array(a["bbox_min"]), np.array(a["bbox_max"])
    ext = bmax - bmin
    if a["flow"] == "external":
        fd = int(np.argmax(np.abs(a["flow_dir"])))
        cand = [i for i in range(3) if i != fd]
        normal_ax = 2 if 2 in cand else cand[-1]
    else:
        normal_ax = int(np.argmin(ext))
    normal = np.zeros(3)
    normal[normal_ax] = 1
    origin = (bmin + bmax) / 2 + np.array([1.37e-5, 2.11e-5, 1.73e-5])
    sl = mesh.slice(normal=normal, origin=origin).triangulate()
    if sl.n_cells == 0:
        raise RuntimeError("kesit boş")
    axes = [i for i in range(3) if i != normal_ax]
    pts = np.asarray(sl.points)
    tris = np.asarray(sl.faces).reshape(-1, 4)[:, 1:]
    tri = Triangulation(pts[:, axes[0]] * 1000, pts[:, axes[1]] * 1000, tris)
    out = Path(a["out"])
    out.mkdir(parents=True, exist_ok=True)
    images = {}
    xl, yl = "xyz"[axes[0]] + " [mm]", "xyz"[axes[1]] + " [mm]"
    if a["flow"] == "external":
        lim_lo = bmin - ext * 0.5
        lim_hi = bmax + ext * np.where(np.abs(np.array(a["flow_dir"])) > 0.5, 3.0, 0.8)
    else:
        lim_lo, lim_hi = bmin, bmax
    for key, label, cmap in (("U", "|U| [m/s]", "turbo"), ("p", "p [Pa]", "coolwarm")):
        if key not in sl.cell_data:
            continue
        v = np.asarray(sl.cell_data[key])
        v = np.linalg.norm(v, axis=1) if v.ndim == 2 else v * a["rho"]
        fig, ax = plt.subplots(figsize=(7.0, 4.2))
        tp = ax.tripcolor(tri, facecolors=v, cmap=cmap, shading="flat")
        fig.colorbar(tp, ax=ax, label=label, shrink=0.85)
        ax.set_aspect("equal")
        ax.set_xlim(lim_lo[axes[0]] * 1000, lim_hi[axes[0]] * 1000)
        ax.set_ylim(lim_lo[axes[1]] * 1000, lim_hi[axes[1]] * 1000)
        ax.set_xlabel(xl)
        ax.set_ylabel(yl)
        ax.set_title(f"Merkez kesit ({'xyz'[normal_ax]} = {origin[normal_ax] * 1000:.1f} mm): {label}")
        p = out / f"slice_{key}.png"
        fig.savefig(p, dpi=110, bbox_inches="tight")
        plt.close(fig)
        images[key] = str(p)
    return {"images": images}


def view3d_data(case: Path, meta: dict, cfg, out: Path, timeout: float = 90.0) -> str | None:
    """Etkileşimli 3B sonuç verisi (duvar basıncı, 3 eksen kesiti, akım çizgileri) -> view3d.npz.

    Ayrı, zaman aşımlı alt süreçte çalışır; başarısızlık yalnızca uyarı döndürür (analizi bozmaz).
    """
    args = {"cmd": "view3d", "case": str(case), "rho": cfg.resolved_rho(), "flow": cfg.flow,
            "bbox_min": meta["bbox_min"], "bbox_max": meta["bbox_max"], "flow_dir": meta.get("flow_dir"),
            "ports": meta.get("ports", {}), "inlet_inward": meta.get("inlet_inward"), "out": str(out)}
    try:
        call_python_module("core.report", args, timeout=timeout, stage="REPORT")
        return None
    except CFDError as e:
        return e.reason
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {e}"


V3D_MAX_TRI = 120_000


def _poly_arrays(poly, fields: dict, rho: float):
    """PolyData -> (noktalar [mm] float32, üçgenler int32, {alan: değer float32}) ."""
    import numpy as np
    poly = poly.triangulate()
    if poly.n_cells > V3D_MAX_TRI:
        dec = poly.decimate(1.0 - V3D_MAX_TRI / poly.n_cells)
        poly = dec.sample(poly) if dec.n_points else poly
    pts = (np.asarray(poly.points) * 1000).astype(np.float32)
    tris = np.asarray(poly.faces).reshape(-1, 4)[:, 1:].astype(np.int32)
    vals = {}
    for key, kind in fields.items():
        if key not in poly.point_data:
            continue
        v = np.asarray(poly.point_data[key])
        vals[kind] = (np.linalg.norm(v, axis=1) if v.ndim == 2 else v * rho).astype(np.float32)
    return pts, tris, vals


def _view3d_worker(a: dict) -> dict:
    os.environ.setdefault("PYVISTA_OFF_SCREEN", "true")
    import numpy as np
    import pyvista as pv

    case = Path(a["case"])
    rho = float(a["rho"])
    reader = pv.OpenFOAMReader(str(case / "case.foam"))
    if len(reader.time_values) == 0:
        raise RuntimeError("zaman klasörü yok")
    reader.set_active_time_value(reader.time_values[-1])
    reader.enable_all_patch_arrays()
    reader.cell_to_point_creation = True
    data = reader.read()
    mesh = data["internalMesh"]
    bnd = data["boundary"] if "boundary" in data.keys() else None
    bmin, bmax = np.array(a["bbox_min"]), np.array(a["bbox_max"])
    ext = bmax - bmin
    ext_flow = a["flow"] == "external"
    if ext_flow:
        fd = np.array(a["flow_dir"], float)
        lo = bmin - ext * 0.6
        hi = bmax + ext * np.where(np.abs(fd) > 0.5, 2.5, 0.6)
        crop = [lo[0], hi[0], lo[1], hi[1], lo[2], hi[2]]
    else:
        crop = None
    out: dict = {}
    fields = {"U": "U", "p": "p"}

    # duvar / cisim yüzeyi (basınç renkli)
    walls = []
    if bnd is not None:
        for nm in bnd.keys():
            if nm.startswith(("wall", "body")) and bnd[nm] is not None and bnd[nm].n_cells:
                walls.append(bnd[nm].extract_surface())
    if walls:
        surf = walls[0].merge(walls[1:]) if len(walls) > 1 else walls[0]
        surf = surf.extract_surface()
        pts, tris, vals = _poly_arrays(surf, {"p": "p"}, rho)
        out.update({"wall_v": pts, "wall_f": tris, **{f"wall_{k}": v for k, v in vals.items()}})

    # eksen kesitleri (merkezden)
    center = (bmin + bmax) / 2 + np.array([1.37e-5, 2.11e-5, 1.73e-5])
    for ax in range(3):
        nrm = np.zeros(3)
        nrm[ax] = 1
        try:
            sl = mesh.slice(normal=nrm, origin=center)
            if crop is not None and sl.n_cells:
                sl = sl.clip_box(crop, invert=False).extract_surface()
            if sl.n_cells == 0:
                continue
            pts, tris, vals = _poly_arrays(sl, fields, rho)
            out.update({f"s{ax}_v": pts, f"s{ax}_f": tris, **{f"s{ax}_{k}": v for k, v in vals.items()}})
        except Exception:  # noqa: BLE001 - bir kesit basarisizsa digerleri devam eder
            continue

    # akım çizgileri
    try:
        rng = np.random.default_rng(1)
        if ext_flow:
            d = np.array(a["flow_dir"], float)
            ax = int(np.argmax(np.abs(d)))
            others = [i for i in range(3) if i != ax]
            g = [np.linspace(bmin[i] - 0.25 * ext[i], bmax[i] + 0.25 * ext[i], 9) for i in others]
            uu, vv = np.meshgrid(*g, indexing="ij")
            seeds = np.zeros((uu.size, 3))
            seeds[:, others[0]], seeds[:, others[1]] = uu.ravel(), vv.ravel()
            seeds[:, ax] = (bmin[ax] - 0.5 * ext[ax]) if d[ax] > 0 else (bmax[ax] + 0.5 * ext[ax])
        else:
            seeds = []
            inward = np.array(a.get("inlet_inward") or [0, 0, 0], float)
            for nm, pinfo in a.get("ports", {}).items():
                if not nm.startswith("inlet") or bnd is None or nm not in bnd.keys():
                    continue
                cc = np.asarray(bnd[nm].cell_centers().points)
                pick = cc[rng.choice(len(cc), min(len(cc), 40), replace=False)]
                c = np.array(pinfo["center"])
                pick = c + (pick - c) * 0.92 + inward * 0.02 * pinfo["dh_m"]
                seeds.append(pick)
            # iç hacimden rastgele tohumlar (iki yönlü): çarpma/ayrılma bölgelerinde kopan çizgileri tamamlar
            cc = np.asarray(mesh.cell_centers().points)
            seeds.append(cc[rng.choice(len(cc), min(len(cc), 80), replace=False)])
            seeds = np.vstack(seeds)
        if len(seeds):
            sm = mesh.cell_data_to_point_data() if "U" not in mesh.point_data else mesh
            if crop is not None:
                sm = sm.clip_box(crop, invert=False)
            st = sm.streamlines_from_source(pv.PolyData(seeds), vectors="U",
                                            integration_direction="forward" if ext_flow else "both",
                                            max_steps=3000, max_length=float(np.linalg.norm(ext)) * 6,
                                            initial_step_length=0.2, step_unit="cl")
            if st.n_points:
                pts = np.asarray(st.points)
                spd = np.linalg.norm(np.asarray(st.point_data["U"]), axis=1)
                conn = np.asarray(st.lines)
                diag = float(np.linalg.norm(ext))
                try:  # izleyici alan dışına adım atabilir: hacim dışındaki noktalar çizgiyi keser
                    ok_pt = np.asarray(sm.find_containing_cell(pts)) >= 0
                except Exception:  # noqa: BLE001
                    ok_pt = np.ones(len(pts), bool)
                xyz, sp, i = [], [], 0
                while i < len(conn):
                    n = int(conn[i])
                    ids = conn[i + 1:i + 1 + n]
                    i += n + 1
                    if n < 2:
                        continue
                    seg = pts[ids]
                    # büyük sıçramaları (alan dışına tasan / birleşik çizgi parçası) kes
                    jump = np.linalg.norm(np.diff(seg, axis=0), axis=1) > 0.04 * diag
                    for part in np.split(np.arange(n), np.where(jump)[0] + 1):
                        part = part[ok_pt[ids][part]]
                        if len(part) < 3:
                            continue
                        xyz.append(seg[part] * 1000)
                        sp.append(spd[ids][part])
                        xyz.append(np.full((1, 3), np.nan))
                        sp.append(np.full(1, np.nan))
                if xyz:
                    out["stream_v"] = np.vstack(xyz).astype(np.float32)
                    out["stream_u"] = np.concatenate(sp).astype(np.float32)
    except Exception:  # noqa: BLE001 - akim cizgisi istege bagli
        pass

    if not out:
        raise RuntimeError("3B veri üretilemedi (yüzey/kesit boş)")
    info = {"flow": a["flow"], "rho": rho, "units": "mm", "layers": sorted(k for k in out)}
    dst = Path(a["out"])
    dst.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(dst, info=json.dumps(info), **out)
    return {"path": str(dst), "keys": sorted(out)}


# =============================================================================
# HTML / JSON
# =============================================================================
CSS = """body{font-family:Segoe UI,Arial,sans-serif;margin:0;background:#f6f8fa;color:#1f2328}
.wrap{max-width:1100px;margin:0 auto;padding:24px}h1{font-size:22px;margin:0 0 4px}
h2{font-size:16px;margin:28px 0 10px;border-bottom:1px solid #d0d7de;padding-bottom:6px}
.sub{color:#59636e;font-size:13px}.cards{display:flex;flex-wrap:wrap;gap:12px;margin-top:16px}
.card{background:#fff;border:1px solid #d0d7de;border-radius:8px;padding:12px 16px;min-width:150px}
.card .v{font-size:20px;font-weight:600}.card .k{font-size:12px;color:#59636e}
table{border-collapse:collapse;background:#fff;width:100%;font-size:13px}
td,th{border:1px solid #d0d7de;padding:6px 8px;text-align:left}th{background:#f0f3f6}
.warn{background:#fff8c5;border:1px solid #d4a72c;border-radius:6px;padding:8px 12px;margin:6px 0;font-size:13px}
.ok{background:#dafbe1;border:1px solid #4ac26b;border-radius:6px;padding:8px 12px;font-size:13px}
.fail{background:#ffebe9;border:1px solid #ff8182;border-radius:6px;padding:8px 12px;font-size:13px}
img{max-width:100%;border:1px solid #d0d7de;border-radius:6px;background:#fff}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:12px}
code{background:#eef1f4;padding:1px 4px;border-radius:4px}"""


def fmt(v, nd=3, unit=""):
    """Anlamlı basamaklı gösterim: 1.318 / 37.55 / 2,662 / 3.2e-07."""
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "-"
    if isinstance(v, (int, float)):
        a = abs(v)
        if a >= 1000:
            s = f"{v:,.0f}"
        else:
            s = f"{v:.{nd}g}"
        return s + (f" {unit}" if unit else "")
    return html.escape(str(v))


def build_summary(name: str, cfg, res, m: dict, warnings: list[str], plots: dict, slices: dict,
                  slice_err: str | None, run_hash: str) -> dict:
    return {
        "case_name": name, "run_hash": run_hash, "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "status": "OK", "settings": {
            "source": str(cfg.source), "flow": cfg.flow, "flow_dir": cfg.flow_dir, "fluid": cfg.fluid,
            "rho": cfg.resolved_rho(), "nu": cfg.resolved_nu(), "scale": cfg.scale, "quality": cfg.quality,
            "turb": cfg.turb, "iters": cfg.iters, "cores": res.cores_used, "velocity_ms": cfg.vel,
            "inlet_dir": res.meta.get("inlet_dir_used"), "outlet_dir": res.meta.get("outlet_dirs_used"),
            "param_value": cfg.param_value, "mesh_levels": [res.plan["lmin"], res.plan["lmax"]],
            "background_cells": res.plan["n"], "layers": res.mesh.get("layers"),
            "extract_fluid": getattr(cfg, "extract_fluid", "auto"),
            "fluid_extracted": res.meta.get("fluid_extracted"),
            "simplify": getattr(cfg, "simplify", "auto"), "simplified": res.meta.get("simplified"),
            "mesh_parallel": res.mesh.get("parallel", 1)},
        "notes": list(res.meta.get("notes", [])),
        "metrics": {k: v for k, v in m.items() if k not in ("history", "residuals")},
        "mesh": {k: v for k, v in res.mesh.items() if k != "patch_faces"},
        "warnings": warnings, "slice_error": slice_err,
        "images": {**{f"plot_{k}": v for k, v in plots.items()}, **{f"slice_{k}": v for k, v in slices.items()}},
    }


def write_report(dest: Path, s: dict) -> Path:
    m, st = s["metrics"], s["settings"]
    ext = st["flow"] == "external"
    cards = []
    if ext:
        cards += [("Sürükleme katsayısı C<sub>d</sub>", fmt(m.get("cd"), 4)),
                  ("Sürükleme kuvveti F<sub>d</sub>", fmt(m.get("fd_n"), 4, "N")),
                  ("A<sub>ref</sub>", fmt((m.get("aref_m2") or 0) * 1e4, 4, "cm²"))]
    else:
        cards += [("&Delta;P<sub>total</sub> (ana metrik)", fmt(m.get("delta_p_total_pa"), 4, "Pa")),
                  ("&Delta;P<sub>static</sub>", fmt(m.get("delta_p_static_pa"), 4, "Pa")),
                  ("Debi", fmt(m.get("flow_lpm"), 4, "L/dk")),
                  ("Kütle hatası", fmt(m.get("mass_err_pct"), 2, "%"))]
    cards += [("Reynolds", fmt(m.get("reynolds"), 4)), ("max |U|", fmt(m.get("u_max_ms"), 3, "m/s")),
              ("y+ ort.", fmt(m.get("y_plus_avg"), 3)), ("Hücre", fmt(m.get("mesh_cells", 0)))]
    card_html = "".join(f'<div class="card"><div class="k">{k}</div><div class="v">{v}</div></div>' for k, v in cards)
    warn_html = "".join(f'<div class="warn">{html.escape(w)}</div>' for w in s["warnings"]) or \
        '<div class="ok">Tüm sağlık denetimleri geçti (yakınsama, kütle, Mach, geri akış, y+).</div>'
    port_html = ""
    if not ext and m.get("outlets"):
        rows = "".join(f"<tr><td>{html.escape(i['name'])}</td><td>giriş</td><td>{fmt(i['flow_lpm'], 4)}</td><td>100</td>"
                       f"<td>{fmt(i.get('p_total_pa'), 4)}</td><td>{fmt(i.get('p_static_pa'), 4)}</td><td>-</td></tr>"
                       for i in m.get("inlets", []))
        rows += "".join(f"<tr><td>{html.escape(o['name'])}</td><td>çıkış</td><td>{fmt(o['flow_lpm'], 4)}</td>"
                        f"<td>{fmt(o['share_pct'], 3)}</td><td>{fmt(o.get('p_total_pa'), 4)}</td>"
                        f"<td>{fmt(o.get('p_static_pa'), 4)}</td><td>{fmt(o['backflow_pct'], 2)}</td></tr>"
                        for o in m["outlets"])
        port_html = ("<h2>Giriş / çıkış debi dağılımı</h2><table><tr><th>Yama</th><th>Tip</th><th>Debi [L/dk]</th>"
                     "<th>%Q</th><th>P<sub>0</sub> [Pa]</th><th>p [Pa]</th><th>Ters akış [%]</th></tr>" + rows + "</table>")
    settings_rows = "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(str(v))}</td></tr>" for k, v in st.items())
    mesh = s["mesh"]
    imgs = s["images"]
    plot_html = "".join(f'<img src="data:image/png;base64,{imgs[k]}">' for k in
                        ("plot_metric", "plot_residuals", "plot_splits") if k in imgs)
    slice_html = "".join(f'<img src="data:image/png;base64,{imgs[k]}">' for k in ("slice_U", "slice_p") if k in imgs)
    if s.get("slice_error"):
        slice_html += f'<div class="warn">[WARN] 3B kesit atlandı: {html.escape(s["slice_error"])}</div>'
    doc = f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8">
<title>CFD Raporu - {html.escape(s['case_name'])}</title><style>{CSS}</style></head><body><div class="wrap">
<h1>CFD Raporu: {html.escape(s['case_name'])}</h1>
<div class="sub">{html.escape(s['timestamp'])} &middot; {'Dış akış' if ext else 'İç akış'} &middot; {html.escape(st['fluid'])}
 &middot; {html.escape(st['turb'])} &middot; kalite {html.escape(st['quality'])} &middot; imza <code>{html.escape(s['run_hash'])}</code></div>
<div class="cards">{card_html}</div>
<h2>Sağlık denetimleri</h2>{warn_html}
{"".join(f'<div class="sub">[INFO] {html.escape(n)}</div>' for n in s.get("notes", []))}
{port_html}
<h2>Grafikler</h2><div class="grid">{plot_html or '<div class="sub">Grafik verisi yok.</div>'}</div>
<h2>Merkez kesitler</h2><div class="grid">{slice_html or '<div class="sub">Kesit yok.</div>'}</div>
<h2>Ağ</h2><table><tr><th>Hücre</th><td>{mesh.get('cells')}</td></tr>
<tr><th>Max skewness</th><td>{fmt(mesh.get('max_skew'), 3)}</td></tr>
<tr><th>Max non-orthogonality</th><td>{fmt(mesh.get('max_nonortho'), 3)}</td></tr>
<tr><th>Sınır tabakası</th><td>{'var' if mesh.get('layers') else 'yok'}</td></tr></table>
<h2>Ayarlar (tam şeffaflık)</h2><table>{settings_rows}</table>
<p class="sub">P<sub>0</sub>: kütle ağırlıklı toplam basınç (p&middot;&rho; + &frac12;&rho;|U|&sup2;). &Delta;P<sub>total</sub> difüzör ve
kesit değişimlerinde yanıltıcı negatif değer vermeyen gerçek kayıptır. Çıkışlarda p = 0 (aynı ortam basıncı) varsayılır.</p>
</div></body></html>"""
    p = dest / "report.html"
    _atomic_write_text(p, doc)
    return p


def write_summary(dest: Path, s: dict) -> Path:
    p = dest / "summary.json"
    _atomic_write_text(p, json.dumps(s, indent=1, default=_json_default))
    return p


def _json_default(o):
    if hasattr(o, "item"):
        return o.item()
    return str(o)


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# =============================================================================
# results.csv (Excel kilidine dayanıklı)
# =============================================================================
def _pending_path(main: Path) -> Path:
    return main.with_name("results_pending.csv")


def _read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def _write_csv_atomic(path: Path, rows: list[dict]) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in CSV_COLUMNS})
    try:
        os.replace(tmp, path)
    except PermissionError:
        tmp.unlink(missing_ok=True)
        raise


def merge_pending(main: Path = RESULTS_CSV) -> int:
    """Bekleyen kayıtları (Excel kilidi kalkinca) ana results.csv'ye taşır."""
    pend = _pending_path(main)
    if not pend.exists():
        return 0
    try:
        rows = _read_csv(main) + _read_csv(pend)
        _write_csv_atomic(main, rows)
        pend.unlink()
        return len(rows)
    except PermissionError:
        return -1


_CSV_LOCK = threading.Lock()  # paralel vakalar aynı süreçte results.csv'ye yazar


def append_result(row: dict, main: Path = RESULTS_CSV, echo=print) -> str:
    """Satırı atomik ekler (is parçacığı güvenli). Dosya kilitliyse results_pending.csv'ye yazar; asla çökmez."""
    with _CSV_LOCK:
        return _append_result(row, main, echo)


def _append_result(row: dict, main: Path, echo) -> str:
    row = {k: _csv_val(row.get(k, "")) for k in CSV_COLUMNS}
    merge_pending(main)
    try:
        rows = _read_csv(main)
        rows.append(row)
        _write_csv_atomic(main, rows)
        return str(main)
    except (PermissionError, OSError):
        pend = _pending_path(main)
        new = not pend.exists()
        try:
            with open(pend, "a", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
                if new:
                    w.writeheader()
                w.writerow(row)
            echo(f"[WARN] {main.name} kilitli (Excel açık?); kayıt {pend.name} dosyasına yazıldı, sonra birleştirilecek.")
            return str(pend)
        except OSError as e:
            echo(f"[WARN] Sonuç kaydı yazılamadı: {e}")
            return ""


def _csv_val(v):
    if v is None:
        return ""
    if isinstance(v, float):
        return "" if not math.isfinite(v) else f"{v:.6g}"
    return str(v).replace("\n", " ")


def read_results(main: Path = RESULTS_CSV) -> list[dict]:
    merge_pending(main)
    return _read_csv(main) + _read_csv(_pending_path(main))


def find_cached(run_hash: str, runs_dir: Path, main: Path = RESULTS_CSV) -> dict | None:
    for r in reversed(read_results(main)):
        if r.get("run_hash") == run_hash and r.get("status") == "OK":
            d = runs_dir / r["case_name"]
            if (d / "report.html").exists() and (d / "summary.json").exists():
                try:  # klasör aynı adla farklı parametrelerle ezilmiş olabilir: imza eşleşmeli
                    if json.loads((d / "summary.json").read_text(encoding="utf-8")).get("run_hash") == run_hash:
                        return r
                except (OSError, ValueError):
                    continue
    return None


def csv_row(s: dict, cfg) -> dict:
    m = s["metrics"]
    splits = ";".join(f"{o['name']}:{o['share_pct']:.1f}%" for o in m.get("outlets", []))
    return {"timestamp": s["timestamp"], "run_hash": s["run_hash"], "case_name": s["case_name"],
            "flow_type": cfg.flow, "param_value": cfg.param_value, "fluid": cfg.fluid, "quality": cfg.quality,
            "turb_model": cfg.turb, "velocity_ms": cfg.vel, "delta_p_total_pa": m.get("delta_p_total_pa"),
            "delta_p_static_pa": m.get("delta_p_static_pa"), "cd": m.get("cd"), "fd_n": m.get("fd_n"),
            "u_max_ms": m.get("u_max_ms"), "flow_lpm": m.get("flow_lpm"), "mass_err_pct": m.get("mass_err_pct"),
            "reynolds": m.get("reynolds"), "y_plus_avg": m.get("y_plus_avg"), "outlet_splits": splits,
            "mesh_cells": m.get("mesh_cells"), "warnings": " | ".join(w.split(":")[0] for w in s["warnings"]),
            "status": "OK"}


def failed_row(name: str, cfg, run_hash: str, err: CFDError) -> dict:
    return {"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "run_hash": run_hash, "case_name": name,
            "flow_type": cfg.flow, "param_value": cfg.param_value, "fluid": cfg.fluid, "quality": cfg.quality,
            "turb_model": cfg.turb, "velocity_ms": cfg.vel, "warnings": f"{err.stage}:{err.code}",
            "status": "FAILED"}


# =============================================================================
# ERROR_DIGEST
# =============================================================================
def error_digest(err: CFDError, case: str) -> str:
    last = " | ".join(ln.strip()[:110] for ln in (err.last_lines or [])[-3:]) or "-"
    reason = f"{err.code}: {err.reason}" if err.code else err.reason
    return ("=== ERROR_DIGEST ===\n"
            f"STAGE     : {err.stage}\n"
            f"CASE      : {case}\n"
            f"REASON    : {reason}\n"
            f"LAST_LINES: {last}\n"
            f"FIX_HINT  : {err.hint or 'runs/' + case + '/logs içindeki log dosyalarını inceleyin.'}")


# =============================================================================
# compare
# =============================================================================
def compare_cases(case_dirs: list[Path], out: Path) -> Path:
    sums = []
    for d in case_dirs:
        p = d / "summary.json"
        if not p.exists():
            raise CFDError("COMPARE", f"summary.json yok: {d}", code="NO_SUMMARY",
                           hint="Vaka adını kontrol edin (runs/ altındaki klasör adı) veya önce 'run' çalıştırın.")
        sums.append(json.loads(p.read_text(encoding="utf-8")))
    ext = all(s["settings"]["flow"] == "external" for s in sums)
    rows = [("Akış", lambda s: s["settings"]["flow"]), ("Hız [m/s]", lambda s: s["settings"]["velocity_ms"]),
            ("Parametre", lambda s: s["settings"].get("param_value") or "-"),
            ("Kalite", lambda s: s["settings"]["quality"]), ("Türbülans", lambda s: s["settings"]["turb"])]
    key = "cd" if ext else "delta_p_total_pa"
    metric_rows = ([("C<sub>d</sub>", "cd", 4), ("F<sub>d</sub> [N]", "fd_n", 4)] if ext else
                   [("&Delta;P<sub>total</sub> [Pa]", "delta_p_total_pa", 4),
                    ("&Delta;P<sub>static</sub> [Pa]", "delta_p_static_pa", 4),
                    ("Debi [L/dk]", "flow_lpm", 4), ("Kütle hatası [%]", "mass_err_pct", 2)]) + \
        [("Reynolds", "reynolds", 4), ("max |U| [m/s]", "u_max_ms", 3), ("y+ ort.", "y_plus_avg", 3),
         ("Hücre", "mesh_cells", 6)]
    vals = [s["metrics"].get(key) for s in sums]
    valid = [v for v in vals if isinstance(v, (int, float))]
    best = min(valid) if valid else None
    head = "<tr><th></th>" + "".join(f"<th>{html.escape(s['case_name'])}</th>" for s in sums) + "</tr>"
    body = "".join("<tr><th>" + lbl + "</th>" + "".join(f"<td>{html.escape(str(fn(s)))}</td>" for s in sums) + "</tr>"
                   for lbl, fn in rows)
    for lbl, k, nd in metric_rows:
        cells = []
        for s in sums:
            v = s["metrics"].get(k)
            style = ' style="background:#dafbe1;font-weight:600"' if k == key and v is not None and v == best else ""
            cells.append(f"<td{style}>{fmt(v, nd)}</td>")
        body += f"<tr><th>{lbl}</th>{''.join(cells)}</tr>"
    if not ext:
        body += "<tr><th>Çıkış paylari</th>" + "".join(
            "<td>" + ", ".join(f"{o['name']} %{o['share_pct']:.1f}" for o in s["metrics"].get("outlets", [])) + "</td>"
            for s in sums) + "</tr>"
    body += "<tr><th>Uyarılar</th>" + "".join(
        "<td>" + (html.escape(", ".join(w.split(":")[0] for w in s["warnings"])) or "yok") + "</td>" for s in sums) + "</tr>"
    img_rows = ""
    for k, lbl in (("slice_U", "Hız kesiti"), ("slice_p", "Basınç kesiti"), ("plot_metric", "Hedef metrik")):
        if any(k in s["images"] for s in sums):
            img_rows += f"<h2>{lbl}</h2><div class='grid'>" + "".join(
                f"<div><div class='sub'>{html.escape(s['case_name'])}</div>" +
                (f"<img src='data:image/png;base64,{s['images'][k]}'>" if k in s["images"] else "<div class='sub'>yok</div>")
                + "</div>" for s in sums) + "</div>"
    doc = f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8"><title>CFD Kıyaslama</title>
<style>{CSS}</style></head><body><div class="wrap"><h1>Tasarım kıyaslaması</h1>
<div class="sub">{time.strftime('%Y-%m-%d %H:%M')} &middot; {len(sums)} vaka &middot; yesil: en iyi {'Cd' if ext else 'dP_total'}</div>
<h2>Metrikler</h2><table>{head}{body}</table>{img_rows}</div></body></html>"""
    out.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(out, doc)
    return out


def write_opt_report(out: Path, base: str, log: list[dict], key: str, lo, hi, args) -> Path:
    """Optimizasyon geçmişi: değerlendirme tablosu + hedef/en iyi eğrisi."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    valid = [e for e in log if e["status"] == "OK"]
    img = ""
    if valid:
        fig, ax = plt.subplots(figsize=(7, 3.4))
        ax.plot([e["eval"] for e in valid], [e["value"] for e in valid], "o", color="#1f6feb", label="değerlendirme")
        best, xs, ys = None, [], []
        for e in log:
            if e["status"] == "OK":
                best = e["value"] if best is None else min(best, e["value"])
            if best is not None:
                xs.append(e["eval"])
                ys.append(best)
        ax.step(xs, ys, where="post", color="#2da44e", label="en iyi")
        n_exp = sum(1 for e in log if e["phase"] == "explore")
        if n_exp:
            ax.axvline(n_exp + 0.5, color="#888", ls="--", lw=1)
            ax.text(n_exp + 0.6, ax.get_ylim()[1], "yerel arama", va="top", fontsize=8, color="#555")
        ax.set_xlabel("Değerlendirme")
        ax.set_ylabel(key)
        ax.grid(True, alpha=0.3)
        ax.legend(fontsize=8)
        img = f'<img src="data:image/png;base64,{_png_b64(fig)}">'
    best_e = min(valid, key=lambda e: e["value"]) if valid else None
    hl = ' style="background:#dafbe1;font-weight:600"'
    rows = "".join(
        f"<tr{hl if e is best_e else ''}><td>{e['eval']}</td>"
        f"<td>{'keşif (LHS)' if e['phase'] == 'explore' else 'yerel'}</td><td>{html.escape(str(e['params']))}</td>"
        f"<td>{'FAILED' if e['status'] != 'OK' else fmt(e['value'], 6)}</td>"
        f"<td><a href='{html.escape(e['case'])}/report.html'>{html.escape(e['case'])}</a></td></tr>" for e in log)
    doc = f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8"><title>Optimizasyon - {html.escape(base)}</title>
<style>{CSS}</style></head><body><div class="wrap"><h1>Optimizasyon: {html.escape(base)}</h1>
<div class="sub">{html.escape(str(args.script))} &middot; sınırlar {lo} - {hi} &middot; hedef: {html.escape(key)} (minimize)
 &middot; bütçe {args.evals} &middot; kalite {args.quality}</div>
<h2>Geçmiş</h2>{img or '<div class="sub">Geçerli değerlendirme yok.</div>'}
<h2>Değerlendirmeler</h2><table><tr><th>#</th><th>Aşama</th><th>Parametreler</th><th>{html.escape(key)}</th><th>Rapor</th></tr>{rows}</table>
</div></body></html>"""
    _atomic_write_text(out, doc)
    return out


def _main() -> int:
    a = json.loads(sys.argv[1])
    try:
        if a["cmd"] == "slice":
            emit_json(_slice_worker(a))
            return 0
        if a["cmd"] == "view3d":
            emit_json(_view3d_worker(a))
            return 0
        emit_error("BAD_CMD", f"bilinmeyen komut {a['cmd']}")
        return 2
    except Exception as e:  # noqa: BLE001
        emit_error("SLICE_FAIL", f"{type(e).__name__}: {e}", "", traceback.format_exc().splitlines()[-3:])
        return 2


if __name__ == "__main__":
    sys.exit(_main())
