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
               "status", "model", "bc", "mass_flow_kgs", "t_out_k", "heat_w", "mach_max", "strouhal", "cl_rms",
               "torque_nm", "shaft_power_w", "confidence"]


# =============================================================================
# postProcessing okuma
# =============================================================================
def parse_dat_multi(case: Path, fo_name: str) -> tuple[list[str], list[list]]:
    """Zaman başına birden çok satırlı dosyalar (yPlus, wallHeatFlux: yama başına satır)."""
    return parse_dat(case, fo_name, multi=True)


def parse_dat(case: Path, fo_name: str, file_stem: str | None = None,
              multi: bool = False) -> tuple[list[str], list[list]]:
    """postProcessing/<fo>/<t>/*.dat -> (sütun adları, satırlar). Yeniden başlatılan koşumlar birleştirilir.
    file_stem: aynı klasörde birden çok dosya varsa (forces: force.dat / moment.dat) yalnızca o dosya."""
    base = case / "postProcessing" / fo_name
    if not base.exists():   # çok bölgeli (CHT): postProcessing/<bölge>/<fo>
        base = next((d / fo_name for d in sorted((case / "postProcessing").glob("*"))
                     if (d / fo_name).is_dir()), base) if (case / "postProcessing").is_dir() else base
    if base.exists() and not any(_isnum(d.name) for d in base.iterdir() if d.is_dir()):
        sub = [d for d in base.iterdir() if d.is_dir()]   # postProcessing/<fo>/<bölge>/<t>
        base = sub[0] if len(sub) == 1 else base
    if not base.exists():
        return [], []
    cols: list[str] = []
    rows: dict[float, list] = {}
    starts = sorted((d for d in base.iterdir() if d.is_dir()), key=lambda d: float(d.name) if _isnum(d.name) else 0)
    for sd in starts:
        files = sorted(sd.glob("*.dat"))
        if file_stem:
            files = [f for f in files if f.stem == file_stem]
        elif fo_name.startswith("forces"):
            files = [f for f in files if f.stem == "force"]
        for f in files:
            for line in f.read_text(errors="replace").splitlines():
                if line.startswith("#"):
                    # v2406 forces: başlık sekme grupları içinde boşlukla ayrılır ("total_x total_y total_z")
                    parts = [w for p in line[1:].split("\t") for w in (p.split() if "(" not in p else [p.strip()])
                             if w.strip()]
                    if parts and parts[0] == "Time":
                        cols = parts
                    continue
                parts = [p.strip() for p in line.split("\t") if p.strip()]
                if len(parts) == 1 and "(" not in parts[0]:
                    parts = parts[0].split()  # yalnızca boşlukla ayrılmış satır (forces moment.dat)
                if not parts or not _isnum(parts[0]):
                    continue
                vals = [float(p) if _isnum(p) else p for p in parts]
                rows.setdefault(vals[0], [])
                rows[vals[0]].append(vals)
    out = []
    for t in sorted(rows):
        out.extend(rows[t] if (multi or fo_name == "yPlus") else rows[t][-1:])
    return cols, out


def foam_view(case: Path) -> Path:
    """Çok bölgeli (CHT) vakada akışkan bölgesini tek bölgeli vaka gibi gösteren bağlantı klasörü (/tmp);
    kesit ve 3B görüntüleyici akışkan alanlarını okur. Tek bölgeli vakada vakanın kendisi."""
    case = Path(case)
    if not (case / "constant" / "fluid" / "polyMesh").exists():
        return case
    import tempfile
    view = Path(tempfile.mkdtemp(prefix="cfd_view_"))
    (view / "constant").mkdir()
    (view / "constant" / "polyMesh").symlink_to((case / "constant" / "fluid" / "polyMesh").resolve())
    (view / "system").symlink_to((case / "system").resolve())
    for d in case.iterdir():
        if d.is_dir() and _isnum(d.name) and (d / "fluid").is_dir():
            (view / d.name).symlink_to((d / "fluid").resolve())
    (view / "case.foam").touch()
    return view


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
def _window(series: list[tuple[float, float]], mode: str, t_end: float | None) -> float | None:
    """Kararlı: son değer; zamana bağlı: ikinci yarı ortalaması; highmach: son %10 ortalaması."""
    if not series:
        return None
    if mode == "steady":
        return series[-1][1]
    t_last = series[-1][0]
    t0 = (t_end or t_last) * (0.5 if mode == "transient" else 0.9)
    vals = [v for t, v in series if t >= t0] or [series[-1][1]]
    return sum(vals) / len(vals)


def strouhal(series: list[tuple[float, float]], t_start: float, length: float, u: float) -> tuple[float | None, float | None]:
    """Cl(t) -> (St, Cl_rms). Düzgün örnekleme + Hann penceresi + FFT tepe (parabolik ince ayar)."""
    pts = [(t, v) for t, v in series if t >= t_start]
    if len(pts) < 32 or not u or not length:
        return None, None
    import numpy as np
    t = np.array([p[0] for p in pts])
    v = np.array([p[1] for p in pts])
    tu = np.linspace(t[0], t[-1], 4096)
    vu = np.interp(tu, t, v)
    vu = vu - vu.mean()
    rms = float(np.sqrt(np.mean(vu ** 2)))
    if rms < 1e-6:
        return None, rms
    spec = np.abs(np.fft.rfft(vu * np.hanning(len(vu))))
    freqs = np.fft.rfftfreq(len(vu), tu[1] - tu[0])
    k = int(np.argmax(spec[1:]) + 1)
    if 1 <= k < len(spec) - 1:
        a, b, c = spec[k - 1], spec[k], spec[k + 1]
        den = a - 2 * b + c
        shift = 0.5 * (a - c) / den if den else 0.0
    else:
        shift = 0.0
    f = (k + shift) * (freqs[1] - freqs[0])
    n_cycles = f * (t[-1] - t[0])
    if n_cycles < 3:
        return None, rms
    return float(f * length / u), rms


def _cht_metrics(m: dict, case: Path, meta: dict, cfg, plan: dict, g: dict, per: dict, mode: str, t_end) -> None:
    """Eşlenik ısı: katı sıcaklıkları, arayüz ısısı (katı -> akışkan) ve kaynak dengesi, cisim Nusselt sayısı."""
    q_src = float(getattr(cfg, "solid_q", 0.0) or 0.0)
    m["solid_q_w"] = q_src
    for fo, col, key in (("solidTmax", "max(T)", "solid_t_max_k"), ("solidTavg", "volAverage(T)", "solid_t_avg_k"),
                         ("solidSurfaceT", "areaAverage(T)", "solid_surface_t_k")):
        c, r = parse_dat(case, fo)
        ser = _col(c, r, col) or _col(c, r, "T")
        if ser:
            m[key] = _window(ser, mode, t_end)
            m["history"][key] = ser
    q_if = per.get("fluid_to_solid")
    if q_if is not None:
        m["heat_interface_w"] = q_if
        if q_src > 0:
            m["cht_balance_err_pct"] = abs(abs(q_if) - q_src) / q_src * 100
    ts, area = m.get("solid_surface_t_k"), meta.get("surface_area_m2")
    if q_if is not None and ts is not None and area and g.get("cp"):
        k = g["mu"] * g["cp"] / g["Pr"]
        dt = ts - float(cfg.t_in)
        lref = float(plan.get("lref_m") or meta.get("lref_m") or 0.0)
        if abs(dt) > 1e-9 and lref > 0:
            m["h_body_w_m2k"] = abs(q_if) / (area * abs(dt))
            m["nusselt_body"] = m["h_body_w_m2k"] * lref / k


def _nusselt(per: dict, meta: dict, cfg, g: dict) -> dict | None:
    """Kapalı kavite: sıcak duvar (en yüksek T) ısısından ortalama Nu = Q L / (A k dT), L = sıcak-soğuk arası mesafe."""
    from core import physics as PH
    wmap = PH.parse_wall_t_map(getattr(cfg, "wall_t_map", ""))
    if len(wmap) < 2 or not g.get("cp"):
        return None
    hot = max(wmap, key=wmap.get)
    cold = min(wmap, key=wmap.get)
    area = (meta.get("patch_area") or {}).get(hot)
    if hot not in per or not area:
        return None
    ax = "xyz".index(hot[-1])
    L = meta["bbox_max"][ax] - meta["bbox_min"][ax]
    k = g["mu"] * g["cp"] / g["Pr"]
    dt = wmap[hot] - wmap[cold]
    if dt <= 0 or k <= 0:
        return None
    nu_hot = abs(per[hot]) * L / (area * k * dt)
    out = {"nusselt": nu_hot, "nusselt_patch": hot}
    if cold in per and (meta.get("patch_area") or {}).get(cold):
        out["nusselt_cold"] = abs(per[cold]) * L / (meta["patch_area"][cold] * k * dt)
    return out


def collect_metrics(res, cfg) -> dict:
    """CaseResult -> fiziksel metrikler (SI) + geçmiş serileri."""
    case, meta, plan = res.case_dir, res.meta, res.plan
    prof = res.phys.get("prof") or {"compressible": False, "transient": False, "highmach": False, "model":
                                     "incompressible", "app": "simpleFoam", "gas": {}, "rotating": False}
    comp, trans = prof["compressible"], prof["transient"]
    mode = "highmach" if prof["highmach"] else "transient" if trans else "steady"
    t_end = (res.phys.get("time") or {}).get("end_time")
    g = prof.get("gas") or {}
    rho = cfg.resolved_rho()
    p_op = float(getattr(cfg, "p_op", 101325.0))
    pfac, poff = (1.0, p_op) if comp else (rho, 0.0)  # şablon p -> gösterge Pa
    if prof.get("vof"):
        pfac, poff = 1.0, 0.0   # interFoam: p [Pa], pRefValue 0 -> gösterge
    u_ref = res.phys.get("u_ref") or cfg.vel or 0.0
    m: dict = {"flow_type": cfg.flow, "velocity_ms": u_ref, "rho": rho, "nu": cfg.resolved_nu(),
               "reynolds": res.phys["reynolds"], "mesh_cells": res.mesh["cells"], "iterations": res.solver["iter"],
               "converged": res.solver["converged"], "u_max_ms": res.solver.get("umax"),
               "cores": res.cores_used, "delta_p_total_pa": None, "delta_p_static_pa": None, "cd": None,
               "fd_n": None, "flow_lpm": None, "mass_err_pct": None, "y_plus_avg": None, "outlets": [],
               "history": {}, "residuals": res.solver.get("history", []), "model": prof["model"],
               "solver": prof["app"], "transient": trans, "time_end_s": res.solver.get("t") if trans else None,
               "mach_ref": prof.get("mach"), "mach_max": res.solver.get("mach_max"), "mass_flow_kgs": None}

    ports = [p for p in meta["patches"] if p.startswith(("inlet", "outlet"))] if cfg.flow != "external" \
        else ["inlet", "outlet"]
    q, ptot, pst, qmag, qhist, ptot_hist, temp = {}, {}, {}, {}, {}, {}, {}
    for p in ports:
        c, r = parse_dat(case, f"flow_{p}")
        s = _col(c, r, "sum(phi)")
        c2, r2 = parse_dat(case, f"flowmag_{p}")
        sm = _col(c2, r2, "sumMag(phi)")
        c3, r3 = parse_dat(case, f"press_{p}")
        pt = _col(c3, r3, "total(p)")
        ps = _col(c3, r3, "weightedAverage(p)")
        tt = _col(c3, r3, "weightedAverage(T)")
        if s:
            q[p], qhist[p] = _window(s, mode, t_end), dict(s)
        if sm:
            qmag[p] = _window(sm, mode, t_end)
        if pt:
            ptot[p] = _window(pt, mode, t_end) - poff
            ptot_hist[p] = {t: v - poff for t, v in pt}
        if ps:
            pst[p] = _window(ps, mode, t_end) * pfac - poff
        if tt:
            temp[p] = _window(tt, mode, t_end)
            if p.startswith("outlet") and mode != "steady":
                m["history"].setdefault("t_out_series", []).append(tt)

    inlets = [p for p in ports if p.startswith("inlet") and p in q]
    outlets = [p for p in ports if p.startswith("outlet") and p in q]
    # phi: sıkıştırılamazda m3/s, sıkıştırılabilirde kg/s
    def to_vol(phi_val: float, patch: str) -> float:
        if not comp:
            return phi_val
        if g.get("liquid"):
            return phi_val / g["rho"]
        p_abs = (pst.get(patch, 0.0) + p_op) if patch in pst else p_op
        t_k = temp.get(patch, float(cfg.t_in))
        return phi_val / (p_abs / (g["R"] * t_k))

    if inlets and outlets:
        q_in = -sum(q[p] for p in inlets)
        q_out = sum(q[p] for p in outlets)
        m["mass_err_pct"] = abs(q_in - q_out) / abs(q_in) * 100 if q_in else None
        qv_in = -sum(to_vol(q[p], p) for p in inlets)
        m["q_in_m3s"], m["q_out_m3s"] = qv_in, sum(to_vol(q[p], p) for p in outlets)
        m["flow_lpm"] = qv_in * 60000.0
        if mode != "steady":
            ts = sorted(set.intersection(*[set(qhist[p]) for p in inlets])) if all(p in qhist for p in inlets) else []
            fac = 1.0 if comp else 60000.0   # sıkıştırılabilir: kg/s, sıkıştırılamaz: L/dk
            m["history"]["q_in"] = [(t, -sum(qhist[p][t] for p in inlets) * fac) for t in ts]
            m["q_in_unit"] = "kg/s" if comp else "L/dk"
            hq = m["history"]["q_in"]
            step = max(1, len(hq) // 200)
            m["q_in_history"] = [(round(t, 9), v) for t, v in hq[::step]]   # summary.json'a girer (seyreltilmiş)
        m["mass_flow_kgs"] = q_in if comp else q_in * rho

        def mw(vals: dict, plist: list[str], sign: float) -> float | None:
            if not all(p in vals for p in plist):
                return None
            w = [sign * q[p] for p in plist]
            sw = sum(w)
            return sum(wi * vals[p] for wi, p in zip(w, plist)) / sw if sw else None

        if cfg.flow != "external":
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
            if comp and temp:
                t_in, t_out = mw(temp, inlets, -1), mw(temp, outlets, 1)
                m["t_in_k"], m["t_out_k"] = t_in, t_out
                if t_in is not None and t_out is not None:
                    m["dt_k"] = t_out - t_in
        for p in outlets:
            back = max(0.0, (qmag.get(p, q[p]) - q[p]) / 2)
            m["outlets"].append({"name": p, "flow_lpm": to_vol(q[p], p) * 60000.0,
                                 "share_pct": q[p] / q_out * 100 if q_out else 0.0,
                                 "backflow_pct": back / abs(q[p]) * 100 if q[p] else 0.0,
                                 "p_total_pa": ptot.get(p), "p_static_pa": pst.get(p), "t_k": temp.get(p)})
        m["inlets"] = [{"name": p, "flow_lpm": -to_vol(q[p], p) * 60000.0, "p_total_pa": ptot.get(p),
                        "p_static_pa": pst.get(p), "t_k": temp.get(p)} for p in inlets]

    rho_ref = g.get("rho", rho) if comp else rho
    if cfg.flow == "external":
        c, r = parse_dat(case, "forceCoeffs")
        cd = _col(c, r, "Cd")
        cl = _col(c, r, "Cl")
        aref = plan.get("aref_m2") or meta["aref_m2"]
        if cd:
            m["cd"] = _window(cd, mode, t_end)
            m["fd_n"] = m["cd"] * 0.5 * rho_ref * u_ref ** 2 * aref
            m["history"]["cd"] = cd
        if cl:
            m["cl"] = _window(cl, mode, t_end)
            m["history"]["cl"] = cl
            if trans and not prof["highmach"]:
                st, rms = strouhal(cl, (t_end or cl[-1][0]) * 0.5, plan.get("st_len_m") or meta["char_min_m"], u_ref)
                m["strouhal"], m["cl_rms"] = st, rms
        m["aref_m2"], m["lref_m"] = aref, plan.get("lref_m") or meta["lref_m"]

    if comp:
        c, r = parse_dat_multi(case, "wallHeatFlux")
        per: dict = {}
        if r:
            last_t = r[-1][0]
            tot = [row for row in r if row[0] >= (t_end or last_t) * 0.5] if trans else \
                [row for row in r if row[0] == last_t]
            if tot:
                n_t = len({row[0] for row in tot})
                m["heat_w"] = sum(row[-1] for row in tot if isinstance(row[-1], float)) / max(n_t, 1)
            per = {}
            for row in tot:
                if isinstance(row[-1], float) and len(row) > 2:
                    per[str(row[1])] = per.get(str(row[1]), 0.0) + row[-1] / max(n_t, 1)
            if per:
                m["wall_heat_w"] = {k: float(f"{v:.6g}") for k, v in sorted(per.items())}
            nu_ = _nusselt(per, meta, cfg, g)
            if nu_:
                m.update(nu_)
        if prof.get("cht"):
            _cht_metrics(m, case, meta, cfg, plan, g, per, mode, t_end)
        if m.get("dt_k") is not None and m.get("mass_flow_kgs") and m.get("heat_w") is not None and g.get("cp"):
            q_adv = m["mass_flow_kgs"] * g["cp"] * m["dt_k"]
            m["heat_adv_w"] = q_adv
            ref = max(abs(m["heat_w"]), abs(q_adv), 1e-12)
            m["energy_err_pct"] = abs(m["heat_w"] - q_adv) / ref * 100 if ref > 1e-9 else None

    rot = res.phys.get("rotor") or {}
    if rot:
        c, r = parse_dat(case, "forces_rotor", "moment")
        mx, my, mz = _col(c, r, "total_x"), _col(c, r, "total_y"), _col(c, r, "total_z")
        if mx and my and mz:
            ax = rot["axis"]
            tq = [(a[0], a[1] * ax[0] + b[1] * ax[1] + cc[1] * ax[2]) for a, b, cc in zip(mx, my, mz)]
            m["torque_nm"] = _window(tq, mode, t_end)
            m["shaft_power_w"] = -m["torque_nm"] * rot["omega"]
            m["history"]["torque_nm"] = tq
        m["rpm"] = cfg.rot_rpm

    c, r = parse_dat(case, "yPlus")
    if r:
        last_t = r[-1][0]
        vals = [row[-1] for row in r if row[0] == last_t and isinstance(row[-1], float)
                and str(row[1]).startswith(("wall", "body"))]
        if vals:
            m["y_plus_avg"] = sum(vals) / len(vals)
    # VOF: toplam sıvı hacmi (korunum), duvar ortalama basınçları (hidrostatik)
    if prof.get("vof"):
        c, r = parse_dat(case, "liquidVolume")
        lv = _col(c, r, "alpha.water")
        if lv:
            m["liquid_volume_m3"] = lv[-1][1]
            m["liquid_volume_start_m3"] = lv[0][1]
            if abs(lv[0][1]) > 1e-30:
                m["liquid_volume_change_pct"] = 100.0 * (lv[-1][1] - lv[0][1]) / lv[0][1]
            m["history"]["liquid_volume_m3"] = lv
    if cfg.flow == "closed":
        wp = {}
        for pn in meta["patches"]:
            if pn.startswith("wall"):
                c, r = parse_dat(case, f"pwall_{pn}")
                col = _col(c, r, "areaAverage(p)") or _col(c, r, "p")
                if col:
                    wp[pn] = _window(col, mode, t_end) * pfac + poff
        if wp:
            m["wall_p_avg_pa"] = {k: float(f"{v:.6g}") for k, v in sorted(wp.items())}
    # kavitasyon (sıvı): en düşük mutlak basınç vs buhar basıncı, kavitasyon sayısı sigma
    c, r = parse_dat(case, "pMinMax")
    pmin = _col(c, r, "min(p)")
    if pmin:
        from core import physics as PH
        p_abs = _window(pmin, mode, t_end) * pfac + poff + (0.0 if comp else p_op)
        if mode != "steady":
            p_abs = min(v for _, v in pmin) * pfac + poff + (0.0 if comp else p_op)
        pv = PH.vapor_pressure(cfg.fluid, float(getattr(cfg, "t_in", 293.15)))
        m["p_min_abs_pa"] = p_abs
        if pv is not None:
            m["p_vapor_pa"] = pv
            dyn = 0.5 * rho * max(u_ref, 1e-9) ** 2
            m["cavitation_sigma"] = (p_op - pv) / dyn
            m["cavitation_margin_pa"] = p_abs - pv
    return m


def health_checks(m: dict, cfg) -> list[str]:
    """Otomatik mühendislik sağlık uyarıları (yakınsama, kütle, Mach, geri akış, y+, enerji, zaman)."""
    w = []
    model = m.get("model", "incompressible")
    trans = bool(m.get("transient"))
    # 1) Yakınsama
    key = "cd" if cfg.flow == "external" else "delta_p_total_pa"
    hist = m["history"].get(key) or []
    if not trans:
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
    elif model == "highmach" and len(hist) >= 20:
        # yoğunluk tabanlı çözücü kararlı hale gelmeli: son %20 zamanda hedef metrik sabit mi?
        t_last = hist[-1][0]
        tail = [v for t, v in hist if t >= 0.8 * t_last]
        mean = sum(tail) / len(tail) if tail else 0
        if tail and mean and (max(tail) - min(tail)) / abs(mean) > 0.02:
            w.append(f"STEADY_STATE: son %20 sürede {key} %{(max(tail) - min(tail)) / abs(mean) * 100:.1f} "
                     "oynuyor; --end-time artırın (şok yapısı oturmamış olabilir).")
    if trans and m.get("dt_k") is not None:
        # sıcaklık sinyali ortalama penceresinde (son yarı) hâlâ kayıyor mu? (başlangıç ısıl dalgası çıkıştan geçiyor)
        for ser in m["history"].get("t_out_series") or []:
            t_last = ser[-1][0] if ser else 0
            frac = 0.9 if model == "highmach" else 0.5   # _window ile aynı ortalama penceresi
            win = [v for t, v in ser if t >= frac * (m.get("t_end") or t_last)]
            if len(win) >= 10:
                span = max(win) - min(win)
                if span > max(0.5, 0.2 * abs(m["dt_k"])):
                    w.append(f"STEADY_STATE: çıkış sıcaklığı ortalama penceresinde {span:.2f} K oynuyor (başlangıç "
                             "ısıl dalgası henüz çıkmamış olabilir); --end-time artırın (iç akışta >= 4 geçiş).")
                    break
    if trans and not m.get("converged"):
        w.append("END_TIME: benzetim istenen bitiş zamanına ulaşmadı (zaman aşımı); sonuçlar kısmi.")
    # 2) Kütle korunumu
    if m.get("mass_err_pct") is not None and m["mass_err_pct"] > 1.0:
        lim = "zamana bağlı çözümde anlık depolama etkisi olabilir; " if trans else ""
        w.append(f"MASS_BALANCE: giriş/çıkış debi farkı %{m['mass_err_pct']:.2f} (> %1); {lim}yakınsama veya ağ sorunu.")
    # 3) Mach
    gas = cfg.fluid != "water"
    if model == "incompressible" and gas and cfg.rho is None and (m.get("u_max_ms") or 0) > 100:
        w.append(f"MACH: max hız {m['u_max_ms']:.0f} m/s (> 100 m/s, Ma > 0.3); sıkıştırılamaz varsayım geçersiz. "
                 "--model compressible (veya auto) kullanın.")
    if model == "compressible" and (m.get("mach_max") or 0) > 0.8:
        w.append(f"MACH: max Ma = {m['mach_max']:.2f} (> 0.8); basınç tabanlı çözücü transonik bölgede "
                 "zorlanır. --model highmach önerilir.")
    # 4) Geri akış
    for o in m.get("outlets", []):
        if o["backflow_pct"] > 0.5:
            w.append(f"BACKFLOW: '{o['name']}' yüzeyinde %{o['backflow_pct']:.1f} ters akış; çıkış kanalini uzatin"
                     + (" veya çıkış basınçlarını (--outlet-p) kontrol edin." if cfg.outlet_p else "."))
    # 5) y+
    yp = m.get("y_plus_avg")
    if yp is not None and cfg.turb not in ("laminar", "inviscid"):
        if cfg.turb == "kEpsilon" and yp < 30:
            w.append(f"YPLUS: ortalama y+ = {yp:.1f}; kEpsilon duvar fonksiyonu için y+ > 30 olmalı.")
        elif 5 < yp < 30:
            w.append(f"YPLUS: ortalama y+ = {yp:.1f} tampon bölgede (5-30); sınır tabakası doğruluğu düşük.")
        elif yp > 300:
            w.append(f"YPLUS: ortalama y+ = {yp:.0f} (> 300); duvar ağı çok kaba.")
    # 6) Enerji dengesi (ısıl analiz)
    ee = m.get("energy_err_pct")
    if m.get("cht_balance_err_pct") is not None and m["cht_balance_err_pct"] > 5:
        w.append(f"CHT_BALANCE: katıda üretilen {m.get('solid_q_w', 0):.4g} W, arayüzden akışkana geçen "
                 f"{abs(m.get('heat_interface_w') or 0):.4g} W (fark %{m['cht_balance_err_pct']:.1f}); "
                 "katı sıcaklığı henüz oturmamış: --iter artırın.")
    if ee is not None and abs(m.get("heat_w") or 0) > 1e-6 and ee > 2.0 and not trans:
        w.append(f"ENERGY_BALANCE: duvar ısısı {m['heat_w']:.4g} W, akışkanın taşıdığı {m.get('heat_adv_w', 0):.4g} W "
                 f"(%{ee:.1f} fark > %2); --iter artırın.")
    # 6b) Kavitasyon (sıvı)
    if m.get("cavitation_margin_pa") is not None:
        if m["cavitation_margin_pa"] < 0:
            w.append(f"CAVITATION: en düşük mutlak basınç {m['p_min_abs_pa']:.0f} Pa < buhar basıncı "
                     f"{m['p_vapor_pa']:.0f} Pa; kavitasyon bekleniyor (tek fazlı sonuç geçersiz bölgede). "
                     "--p-op artırın, hızı düşürün veya geometriyi yumuşatın.")
        elif m["cavitation_margin_pa"] < 0.2 * max(float(getattr(cfg, "p_op", 101325.0)), 1.0):
            w.append(f"CAVITATION: en düşük mutlak basınç {m['p_min_abs_pa']:.0f} Pa buhar basıncına yakın "
                     f"(pay {m['cavitation_margin_pa']:.0f} Pa); kavitasyon başlangıcı riski.")
    # 7) Laminer varsayım
    re_ = m.get("reynolds") or 0
    if cfg.turb == "laminar" and cfg.flow == "internal" and re_ > 2300:
        w.append(f"LAMINAR_RE: Re = {re_:,.0f} > 2300; akış büyük olasılıkla türbülanslı (--turb kOmegaSST).")
    return w


# =============================================================================
# güven puanı (0-100): sağlık uyarıları + ağ kalitesi + ağ bağımsızlığı (GCI) + doğrulanmış fizik sınıfı
# =============================================================================
CONF_PENALTY = {"CAVITATION": 15, "CONVERGENCE": 20, "MASS_BALANCE": 20, "STEADY_STATE": 20, "END_TIME": 25, "MACH": 20,
                "BACKFLOW": 10, "YPLUS": 10, "ENERGY_BALANCE": 15, "LAMINAR_RE": 15, "CHT_BALANCE": 15}
QUALITY_PENALTY = {"fast": 15, "medium": 5, "fine": 0}


def validation_classes(st: dict) -> list[str]:
    """Bu vakanın fizik sınıfını kapsayan doğrulama vakaları (core/validation.py adlarıyla)."""
    flow, model, turb = st.get("flow"), st.get("model", "incompressible"), st.get("turb")
    lam = turb in ("laminar", "inviscid")
    bc = st.get("bc_detail", "") or ""
    out = []
    if st.get("rpm"):
        out.append("rotating_sphere")
    if st.get("porous_d_1m2") is not None:
        out.append("porous_plug")
    if bc.startswith("fan"):
        out.append("fan_curve")
    if st.get("inlet_table"):
        out.append("inlet_ramp")
    if st.get("roughness_mm"):
        out.append("pipe_rough")
    if model == "highmach":
        out.append("cone_mach2" if flow == "external" else "nozzle_ma2")
    elif model == "compressible":
        out.append("heat_balance")
    elif flow == "external":
        out.append("cylinder_re100" if st.get("end_time_s") else ("sphere_cd" if lam else "pipe_turbulent"))
    else:
        out += ["pipe_laminar", "bc_flow_rate", "bc_pressure"] if lam else ["pipe_turbulent"]
    return out


def _validation_status(runs: Path | None) -> dict:
    if not runs:
        return {}
    p = runs / "validation_report.json"
    try:
        rows = json.loads(p.read_text(encoding="utf-8")).get("rows", [])
    except (OSError, ValueError):
        return {}
    st: dict[str, str] = {}
    for r in rows:
        prev = st.get(r["case"], "PASS")
        st[r["case"]] = "FAIL" if (r["status"] != "PASS" or prev == "FAIL") else "PASS"
    return st


def _gci_for(case: str, runs: Path | None) -> float | None:
    if not runs:
        return None
    base = case[:-8] if case.endswith("_ms_ince") else case
    p = runs / f"{base}_mesh_study.json"
    try:
        g = json.loads(p.read_text(encoding="utf-8")).get("gci") or {}
    except (OSError, ValueError):
        return None
    v = g.get("gci_fine_pct")
    return float(v) if isinstance(v, (int, float)) else None


def confidence(s: dict, runs: Path | None = None) -> dict:
    """Güven puanı: 100'den başlar; her uyarı türü bir kez düşer. Seviye: >=75 Yüksek, >=50 Orta, yoksa Düşük."""
    score, why = 100, []
    seen = set()
    for w in s.get("warnings", []):
        code = w.split(":")[0].strip()
        if code in seen:
            continue
        seen.add(code)
        pen = CONF_PENALTY.get(code, 5)
        score -= pen
        why.append(f"-{pen} {code}")
    st = s.get("settings", {})
    q = QUALITY_PENALTY.get(st.get("quality"), 5)
    if q:
        score -= q
        why.append(f"-{q} ağ kalitesi {st.get('quality')}")
    gci = _gci_for(s.get("case_name", ""), runs)
    if gci is not None:
        d = 5 if gci < 2 else 0 if gci < 5 else -5 if gci < 10 else -15
        score += d
        why.append(f"{d:+d} GCI %{gci:.2g}")
    vs = _validation_status(runs)
    cls = validation_classes(st)
    got = [vs[c] for c in cls if c in vs]
    if not got:
        score -= 5
        why.append("-5 fizik sınıfı doğrulanmamış (cfd.bat validate)")
    elif "FAIL" in got:
        score -= 10
        why.append("-10 benzer doğrulama vakası başarısız")
    else:
        score += 5
        why.append("+5 doğrulanmış fizik sınıfı (" + ", ".join(c for c in cls if c in vs) + ")")
    score = max(0, min(100, score))
    level = "Yüksek" if score >= 75 else "Orta" if score >= 50 else "Düşük"
    return {"score": score, "level": level, "reasons": why}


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
            xs = [it for it, r in res if f in r and r[f] > 0]
            ys = [r[f] for it, r in res if f in r and r[f] > 0]
            if not xs:
                continue
            ax.semilogy(xs, ys, label=f, lw=1.2)
        ax.set_xlabel("Zaman [s]" if m.get("transient") else "İterasyon")
        ax.set_ylabel("Başlangıç artığı")
        ax.set_title("Artıklar")
        ax.grid(True, which="both", alpha=0.3)
        if ax.get_legend_handles_labels()[0]:  # rhoCentralFoam artık yazmaz -> boş açıklama uyarısı verme
            ax.legend(fontsize=8, ncol=3)
        out["residuals"] = _png_b64(fig)
    key = "cd" if cfg.flow == "external" else "delta_p_total_pa"
    hist = m["history"].get(key) or []
    if hist:
        fig, ax = plt.subplots(figsize=(6.4, 3.4))
        ax.plot([t for t, _ in hist], [v for _, v in hist], color="#1f6feb", lw=1.4, label=key)
        ax.set_xlabel("Zaman [s]" if m.get("transient") else "İterasyon")
        ax.set_ylabel("Cd" if key == "cd" else "dP_total [Pa]")
        ax.set_title("Hedef metrik geçmişi")
        cl = m["history"].get("cl") if m.get("transient") else None
        if cl:
            ax2 = ax.twinx()
            ax2.plot([t for t, _ in cl], [v for _, v in cl], color="#d29922", lw=1.0, alpha=0.8)
            ax2.set_ylabel("Cl", color="#d29922")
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


def p_display(cfg) -> tuple[float, float]:
    """Şablon p -> gösterge Pa: sıkıştırılamazda rho ile çarp; sıkıştırılabilirde p_op çıkar.
    (run_one, 'auto' modeli çözülmüş modelle değiştirir.)"""
    if getattr(cfg, "model", "incompressible") != "incompressible":
        return 1.0, float(cfg.p_op)
    return cfg.resolved_rho(), 0.0


def slice_images(case: Path, meta: dict, cfg, timeout: float = 20.0) -> tuple[dict, str | None]:
    """Merkez düzlem U ve p konturlari. VTK sızıntısına karşı 20 sn zaman aşımlı ayrı süreçte."""
    pfac, poff = p_display(cfg)
    args = {"cmd": "slice", "case": str(case), "rho": pfac, "p_off": poff, "flow": cfg.flow,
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
    reader = pv.OpenFOAMReader(str(foam_view(case) / "case.foam"))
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
    for key, label, cmap in (("U", "|U| [m/s]", "turbo"), ("p", "p [Pa, gösterge]", "coolwarm"),
                             ("T", "T [K]", "inferno"), ("Ma", "Mach", "viridis")):
        if key not in sl.cell_data:
            continue
        v = np.asarray(sl.cell_data[key])
        if v.ndim == 2:
            v = np.linalg.norm(v, axis=1)
        elif key == "p":
            v = v * a["rho"] - a.get("p_off", 0.0)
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
    pfac, poff = p_display(cfg)
    args = {"cmd": "view3d", "case": str(case), "rho": pfac, "p_off": poff, "flow": cfg.flow,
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


def _poly_arrays(poly, fields: dict, rho: float, p_off: float = 0.0):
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
        vals[kind] = (np.linalg.norm(v, axis=1) if v.ndim == 2 else v * rho - p_off).astype(np.float32)
    return pts, tris, vals


def _view3d_worker(a: dict) -> dict:
    os.environ.setdefault("PYVISTA_OFF_SCREEN", "true")
    import numpy as np
    import pyvista as pv

    case = Path(a["case"])
    rho = float(a["rho"])
    reader = pv.OpenFOAMReader(str(foam_view(case) / "case.foam"))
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
            if nm.startswith(("wall", "body", "fluid_to_solid")) and bnd[nm] is not None and bnd[nm].n_cells:
                walls.append(bnd[nm].extract_surface())
    if walls:
        surf = walls[0].merge(walls[1:]) if len(walls) > 1 else walls[0]
        surf = surf.extract_surface()
        pts, tris, vals = _poly_arrays(surf, {"p": "p"}, rho, a.get("p_off", 0.0))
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
            pts, tris, vals = _poly_arrays(sl, fields, rho, a.get("p_off", 0.0))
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


def _phys_settings(cfg, res) -> dict:
    """Faz 8 ayarları: model/çözücü, sınır koşulu, ısıl, zaman, MRF (yalnızca anlamlı olanlar)."""
    from core import physics as PH
    prof = res.phys.get("prof") or {}
    out = {"model": prof.get("model", "incompressible"), "solver": prof.get("app", "simpleFoam"),
           "bc": getattr(cfg, "bc", "velocity"), "bc_detail": PH.bc_label(cfg)}
    if getattr(cfg, "outlet_p", ""):
        out["outlet_p"] = cfg.outlet_p
    if prof.get("compressible"):
        g = prof["gas"]
        out.update({"gas": g.get("label"), "t_in_k": cfg.t_in, "p_op_pa": cfg.p_op, "gamma": round(g["gamma"], 4),
                    "cp": g["cp"], "mu": g["mu"],
                    "wall_thermal": (f"T {cfg.wall_t_map} K" if getattr(cfg, "wall_t_map", "") else
                                     f"T={cfg.wall_t:g} K" if cfg.wall_t is not None else
                                     f"q={cfg.wall_q:g} W/m2" if cfg.wall_q is not None else "adyabatik")})
    tv = res.phys.get("time") or {}
    if prof.get("transient"):
        out.update({"end_time_s": tv.get("end_time"), "max_co": tv.get("max_co"), "dt0_s": tv.get("dt")})
    rot = res.phys.get("rotor") or {}
    if rot:
        out.update({"rpm": cfg.rot_rpm, "rot_axis": rot["axis"], "rot_origin_m": rot["origin"],
                    "rot_radius_m": rot["radius"], "rot_length_m": rot["length"]})
    if getattr(cfg, "quasi2d", False):
        out["quasi2d"] = True
    if getattr(cfg, "mesh_scale", 1.0) != 1.0:
        out["mesh_scale"] = cfg.mesh_scale
    if getattr(cfg, "roughness", None):
        out["roughness_mm"] = cfg.roughness
    if getattr(cfg, "inlet_table", ""):
        out["inlet_table"] = PH.parse_inlet_table(cfg.inlet_table)["label"]
    por = res.phys.get("porous")
    if por:
        out.update({"porous_d_1m2": float(f"{por['d']:.4g}"), "porous_f_1m": float(f"{por['f']:.4g}"),
                    "porous_len_m": float(f"{por['length_m']:.4g}"), "porous_cells": res.mesh.get("porous_cells")})
    if getattr(cfg, "fan_curve", ""):
        out["fan_curve"] = cfg.fan_curve
    if prof.get("buoyant"):
        bs = PH.buoyancy_scale(res.meta, cfg)
        out.update({"gravity": cfg.gravity, "rayleigh": float(f"{bs['ra']:.4g}"), "buoy_dt_k": bs["dt"],
                    "buoy_len_m": bs["L"]})
    return out


def build_summary(name: str, cfg, res, m: dict, warnings: list[str], plots: dict, slices: dict,
                  slice_err: str | None, run_hash: str, advice: list[str] | None = None,
                  runs: Path | None = None) -> dict:
    s = {
        "case_name": name, "run_hash": run_hash, "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "status": "OK", "settings": {
            "source": str(cfg.source), "flow": cfg.flow, "flow_dir": cfg.flow_dir, "fluid": cfg.fluid,
            "rho": cfg.resolved_rho(), "nu": cfg.resolved_nu(), "scale": cfg.scale, "quality": cfg.quality,
            "turb": cfg.turb, "iters": cfg.iters, "cores": res.cores_used,
            "velocity_ms": res.phys.get("u_ref") or cfg.vel,
            "inlet_dir": res.meta.get("inlet_dir_used"), "outlet_dir": res.meta.get("outlet_dirs_used"),
            "param_value": cfg.param_value, "mesh_levels": [res.plan["lmin"], res.plan["lmax"]],
            "background_cells": res.plan["n"], "layers": res.mesh.get("layers"),
            "extract_fluid": getattr(cfg, "extract_fluid", "auto"),
            "fluid_extracted": res.meta.get("fluid_extracted"),
            "simplify": getattr(cfg, "simplify", "auto"), "simplified": res.meta.get("simplified"),
            "mesh_parallel": res.mesh.get("parallel", 1), **_phys_settings(cfg, res)},
        "notes": list(res.meta.get("notes", [])),
        "metrics": {k: v for k, v in m.items() if k not in ("history", "residuals")},
        "mesh": {k: v for k, v in res.mesh.items() if k != "patch_faces"},
        "warnings": warnings, "slice_error": slice_err,
        "images": {**{f"plot_{k}": v for k, v in plots.items()}, **{f"slice_{k}": v for k, v in slices.items()}},
        "advice": list(advice or []),
    }
    s["confidence"] = confidence(s, runs)
    return s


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
    if m.get("mass_flow_kgs") is not None and st.get("model", "incompressible") != "incompressible" and not ext:
        cards.append(("Kütle debisi", fmt(m["mass_flow_kgs"], 4, "kg/s")))
    if m.get("t_out_k") is not None:
        cards.append(("T<sub>çıkış</sub> (ΔT)", f"{fmt(m['t_out_k'], 5, 'K')} ({fmt(m.get('dt_k'), 3, 'K')})"))
    if m.get("heat_w") is not None and abs(m["heat_w"]) > 1e-9:
        cards.append(("Duvar ısısı", fmt(m["heat_w"], 4, "W")))
    if m.get("nusselt") is not None:
        cards.append((f"Nusselt ({html.escape(m.get('nusselt_patch', ''))})", fmt(m["nusselt"], 4)))
    if st.get("rayleigh") is not None:
        cards.append(("Rayleigh", fmt(st["rayleigh"], 4)))
    if m.get("solid_t_max_k") is not None:
        cards += [("Katı T<sub>max</sub> / ort.", f"{fmt(m['solid_t_max_k'], 5, 'K')} / "
                                                  f"{fmt(m.get('solid_t_avg_k'), 5, 'K')}"),
                  ("Katı yüzey T<sub>ort</sub>", fmt(m.get("solid_surface_t_k"), 5, "K")),
                  ("Arayüz ısısı (kaynak)", f"{fmt(abs(m.get('heat_interface_w') or 0), 4, 'W')} "
                                            f"({fmt(m.get('solid_q_w'), 4, 'W')})")]
        if m.get("nusselt_body") is not None:
            cards.append(("Cisim Nu (h)", f"{fmt(m['nusselt_body'], 4)} ({fmt(m.get('h_body_w_m2k'), 4, 'W/m²K')})"))
    if m.get("liquid_volume_m3") is not None:
        cards.append(("Sıvı hacmi (değişim)", f"{fmt(m['liquid_volume_m3'] * 1e6, 5, 'cm³')} "
                                              f"({fmt(m.get('liquid_volume_change_pct'), 3, '%')})"))
    if m.get("wall_p_avg_pa"):
        lo_hi = sorted(m["wall_p_avg_pa"].items(), key=lambda kv: kv[1])
        cards.append(("Duvar p (min / max)", f"{html.escape(lo_hi[0][0])} {fmt(lo_hi[0][1], 4, 'Pa')} / "
                                             f"{html.escape(lo_hi[-1][0])} {fmt(lo_hi[-1][1], 4, 'Pa')}"))
    if m.get("mach_max") is not None:
        cards.append(("max Mach", fmt(m["mach_max"], 3)))
    if m.get("strouhal") is not None:
        cards.append(("Strouhal St", fmt(m["strouhal"], 4)))
    if m.get("cl_rms") is not None:
        cards.append(("C<sub>l</sub> rms", fmt(m["cl_rms"], 3)))
    if m.get("torque_nm") is not None:
        cards += [("Rotor torku", fmt(m["torque_nm"], 4, "N·m")), ("Mil gücü", fmt(m.get("shaft_power_w"), 4, "W"))]
    if m.get("p_min_abs_pa") is not None:
        cav = f" (σ {fmt(m.get('cavitation_sigma'), 3)})" if m.get("cavitation_sigma") is not None else ""
        cards.append(("p<sub>min</sub> mutlak / p<sub>v</sub>", f"{fmt(m['p_min_abs_pa'], 4, 'Pa')} / "
                      f"{fmt(m.get('p_vapor_pa'), 3, 'Pa')}{cav}"))
    cards += [("Reynolds", fmt(m.get("reynolds"), 4)), ("max |U|", fmt(m.get("u_max_ms"), 3, "m/s")),
              ("y+ ort.", fmt(m.get("y_plus_avg"), 3)), ("Hücre", fmt(m.get("mesh_cells", 0)))]
    cf = s.get("confidence")
    if cf:
        cards.insert(0, ("Güven puanı", f"{cf['score']} / 100 ({cf['level']})"))
    card_html = "".join(f'<div class="card"><div class="k">{k}</div><div class="v">{v}</div></div>' for k, v in cards)
    conf_html = ""
    if cf:
        conf_html = ('<div class="sub">Güven puanı dökümü: ' + html.escape(" | ".join(cf["reasons"]) or "kesinti yok")
                     + "</div>")
    adv_html = "".join(f'<div class="sub">[TAVSİYE] {html.escape(a)}</div>' for a in s.get("advice", []))
    warn_html = "".join(f'<div class="warn">{html.escape(w)}</div>' for w in s["warnings"]) or \
        '<div class="ok">Tüm sağlık denetimleri geçti (yakınsama, kütle, Mach, geri akış, y+, enerji).</div>'
    port_html = ""
    if not ext and m.get("outlets"):
        rows = "".join(f"<tr><td>{html.escape(i['name'])}</td><td>giriş</td><td>{fmt(i['flow_lpm'], 4)}</td><td>100</td>"
                       f"<td>{fmt(i.get('p_total_pa'), 4)}</td><td>{fmt(i.get('p_static_pa'), 4)}</td><td>-</td>"
                       f"<td>{fmt(i.get('t_k'), 5)}</td></tr>"
                       for i in m.get("inlets", []))
        rows += "".join(f"<tr><td>{html.escape(o['name'])}</td><td>çıkış</td><td>{fmt(o['flow_lpm'], 4)}</td>"
                        f"<td>{fmt(o['share_pct'], 3)}</td><td>{fmt(o.get('p_total_pa'), 4)}</td>"
                        f"<td>{fmt(o.get('p_static_pa'), 4)}</td><td>{fmt(o['backflow_pct'], 2)}</td>"
                        f"<td>{fmt(o.get('t_k'), 5)}</td></tr>"
                        for o in m["outlets"])
        port_html = ("<h2>Giriş / çıkış debi dağılımı</h2><table><tr><th>Yama</th><th>Tip</th><th>Debi [L/dk]</th>"
                     "<th>%Q</th><th>P<sub>0</sub> [Pa]</th><th>p [Pa]</th><th>Ters akış [%]</th><th>T [K]</th></tr>" + rows + "</table>")
    settings_rows = "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(str(v))}</td></tr>" for k, v in st.items())
    mesh = s["mesh"]
    imgs = s["images"]
    plot_html = "".join(f'<img src="data:image/png;base64,{imgs[k]}">' for k in
                        ("plot_metric", "plot_residuals", "plot_splits") if k in imgs)
    slice_html = "".join(f'<img src="data:image/png;base64,{imgs[k]}">' for k in ("slice_U", "slice_p", "slice_T", "slice_Ma")
                         if k in imgs)
    if s.get("slice_error"):
        slice_html += f'<div class="warn">[WARN] 3B kesit atlandı: {html.escape(s["slice_error"])}</div>'
    doc = f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8">
<title>CFD Raporu - {html.escape(s['case_name'])}</title><style>{CSS}</style></head><body><div class="wrap">
<h1>CFD Raporu: {html.escape(s['case_name'])}</h1>
<div class="sub">{html.escape(s['timestamp'])} &middot; {'Dış akış' if ext else 'İç akış'} &middot; {html.escape(st.get('solver', 'simpleFoam'))}
 &middot; {html.escape(st.get('bc_detail', ''))} &middot; {html.escape(st['fluid'])}
 &middot; {html.escape(st['turb'])} &middot; kalite {html.escape(st['quality'])} &middot; imza <code>{html.escape(s['run_hash'])}</code></div>
<div class="cards">{card_html}</div>
<h2>Sağlık denetimleri</h2>{warn_html}{conf_html}
{"<h2>Tavsiyeler</h2>" + adv_html if adv_html else ""}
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
kesit değişimlerinde yanıltıcı negatif değer vermeyen gerçek kayıptır. Basınçlar gösterge değeridir (çıkış ortamına göre;
sıkıştırılabilir modelde mutlak basınç - p<sub>op</sub>). Çıkış basıncı verilmediyse tüm çıkışlar p = 0'a açılır.</p>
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
            "turb_model": cfg.turb, "velocity_ms": m.get("velocity_ms", cfg.vel),
            "delta_p_total_pa": m.get("delta_p_total_pa"),
            "delta_p_static_pa": m.get("delta_p_static_pa"), "cd": m.get("cd"), "fd_n": m.get("fd_n"),
            "u_max_ms": m.get("u_max_ms"), "flow_lpm": m.get("flow_lpm"), "mass_err_pct": m.get("mass_err_pct"),
            "reynolds": m.get("reynolds"), "y_plus_avg": m.get("y_plus_avg"), "outlet_splits": splits,
            "mesh_cells": m.get("mesh_cells"), "warnings": " | ".join(w.split(":")[0] for w in s["warnings"]),
            "status": "OK", "model": s["settings"].get("model", "incompressible"),
            "bc": s["settings"].get("bc_detail", ""), "mass_flow_kgs": m.get("mass_flow_kgs"),
            "t_out_k": m.get("t_out_k"), "heat_w": m.get("heat_w"), "mach_max": m.get("mach_max"),
            "strouhal": m.get("strouhal"), "cl_rms": m.get("cl_rms"), "torque_nm": m.get("torque_nm"),
            "shaft_power_w": m.get("shaft_power_w"),
            "confidence": (s.get("confidence") or {}).get("score")}


def failed_row(name: str, cfg, run_hash: str, err: CFDError) -> dict:
    return {"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "run_hash": run_hash, "case_name": name,
            "flow_type": cfg.flow, "param_value": cfg.param_value, "fluid": cfg.fluid, "quality": cfg.quality,
            "turb_model": cfg.turb, "velocity_ms": cfg.vel, "warnings": f"{err.stage}:{err.code}",
            "status": "FAILED", "model": getattr(cfg, "model", "incompressible")}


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
