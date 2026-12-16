"""Doğrulama paketi: analitik / deneysel referanslara karşı CFD sapma raporu.

Vakalar (geometriler geometries/_validation/ altına build123d ile, izole alt süreçte üretilir):
  pipe_laminar    Re=500 laminer boru, gelişen akış statik dP          <-> Shah (1978) görünür sürtünme
  pipe_turbulent  Re=20000 türbülanslı boru, L/D=40 statik dP          <-> Colebrook (pürüzsüz) Darcy-Weisbach
  sphere_cd       Re=100 küre Cd (laminer, kararlı)                     <-> Schiller-Naumann / deney ~1.09
  bc_flow_rate    --flow-rate + --outlet-p: debi ve çıkış basıncı BC doğruluğu
  bc_pressure     --dp (toplam basınç): giriş P0 doğruluğu ve Shah ile beklenen debi
  heat_balance    ideal gaz, duvar ısı akısı: q*A, enerji dengesi, ideal gaz yoğunluğu
  cone_mach2      Ma=2, 15° koni, Euler (rhoCentralFoam): yüzey basıncı <-> Taylor-Maccoll
  cylinder_re100  yarı-2B silindir, Re=100, zamana bağlı: St ve Cd     <-> Williamson / Henderson
  rotating_sphere Stokes akışında dönen küre (MRF): tork               <-> analitik 8 pi mu R^3 Omega

Kullanım: python cfd_tool.py validate [--quick] [--cases a,b]  -> runs/validation_report.html
"""
from __future__ import annotations

import html
import json
import math
import os
import sys
import time
import traceback
from pathlib import Path

from core import ROOT, call_python_module, emit_error, emit_json

VAL_DIR = ROOT / "geometries" / "_validation"
AIR_RHO, AIR_NU = 1.2, 1.5e-5


# =============================================================================
# analitik referanslar
# =============================================================================
def shah_fapp_re(x_plus: float) -> float:
    """Shah (1978): gelişen laminer boru akışı, düzgün giriş. Görünür Fanning sürtünme x Re."""
    return 3.44 / math.sqrt(x_plus) + (1.25 / (4 * x_plus) + 16 - 3.44 / math.sqrt(x_plus)) / (1 + 0.00021 / x_plus ** 2)


def shah_dp(u: float, d: float, length: float, rho: float = AIR_RHO, nu: float = AIR_NU) -> float:
    re = u * d / nu
    f_app = shah_fapp_re(length / (d * re)) / re
    return 4 * f_app * (length / d) * 0.5 * rho * u * u


def colebrook_f(re: float, rel_rough: float = 0.0) -> float:
    """Darcy sürtünme katsayısı (Colebrook-White, sabit nokta iterasyonu)."""
    f = 0.25 / math.log10(rel_rough / 3.7 + 5.74 / re ** 0.9) ** 2  # Swamee-Jain başlangıç
    for _ in range(50):
        f = (-2 * math.log10(rel_rough / 3.7 + 2.51 / (re * math.sqrt(f)))) ** -2
    return f


def rotating_sphere_torque(mu: float, radius: float, omega: float) -> float:
    """Sonsuz ortamda dönen küre, Stokes limiti (Re = Omega R^2 / nu << 1): T = 8 pi mu R^3 Omega.
    Düzeltme O(Re^2); duvar etkisi (R/h)^3 mertebesinde."""
    return 8 * math.pi * mu * radius ** 3 * omega


def taylor_maccoll(mach: float, cone_deg: float, gamma: float = 1.4) -> dict:
    """Süpersonik koni akışı: şok açısı, yüzey Mach ve p_c/p_inf (Taylor-Maccoll ODE + kök bulma)."""
    from scipy.integrate import solve_ivp
    from scipy.optimize import brentq
    g = gamma
    tc = math.radians(cone_deg)

    def post_shock(beta):
        mn1 = mach * math.sin(beta)
        mn2 = math.sqrt((1 + 0.5 * (g - 1) * mn1 ** 2) / (g * mn1 ** 2 - 0.5 * (g - 1)))
        delta = math.atan(2 / math.tan(beta) * (mach ** 2 * math.sin(beta) ** 2 - 1)
                          / (mach ** 2 * (g + math.cos(2 * beta)) + 2))
        m2 = mn2 / math.sin(beta - delta)
        return mn1, delta, m2

    def rhs(th, y):
        vr, vt = y
        a = 0.5 * (g - 1) * (1 - vr * vr - vt * vt)
        return [vt, (vt * vt * vr - a * (2 * vr + vt / math.tan(th))) / (a - vt * vt)]

    def cone_angle(beta):
        _, delta, m2 = post_shock(beta)
        v = (2 / ((g - 1) * m2 ** 2) + 1) ** -0.5
        y0 = [v * math.cos(beta - delta), -v * math.sin(beta - delta)]
        ev = lambda th, y: y[1]  # noqa: E731
        ev.terminal, ev.direction = True, 1
        sol = solve_ivp(rhs, [beta, 1e-4], y0, events=ev, rtol=1e-10, atol=1e-12, max_step=1e-3)
        if not sol.t_events[0].size:
            return 0.0, None
        return float(sol.t_events[0][0]), [float(c) for c in sol.y_events[0][0]]

    mu = math.asin(1 / mach)
    betas = [mu + 1e-4 + i * (math.radians(65) - mu) / 400 for i in range(400)]
    vals = [cone_angle(b)[0] for b in betas]
    k = next(i for i in range(1, len(betas)) if vals[i] >= tc)
    beta = brentq(lambda b: cone_angle(b)[0] - tc, betas[k - 1], betas[k], xtol=1e-10)
    mn1, delta, m2 = post_shock(beta)
    _, yc = cone_angle(beta)
    vc = yc[0]
    mc = math.sqrt(2 / (g - 1) * vc * vc / (1 - vc * vc))
    p21 = 1 + 2 * g / (g + 1) * (mn1 ** 2 - 1)
    p0_2 = (1 + 0.5 * (g - 1) * m2 ** 2) ** (g / (g - 1))
    pc_p0 = (1 + 0.5 * (g - 1) * mc ** 2) ** (-g / (g - 1))
    return {"beta_deg": math.degrees(beta), "mach_cone": mc, "pc_pinf": pc_p0 * p0_2 * p21}


# =============================================================================
# geometri üretimi (build123d, izole alt süreç)
# =============================================================================
GEOMS = {"pipe_lam": "pipe_D10_L200.step", "pipe_turb": "pipe_D20_L800.step", "sphere": "sphere_D50.step",
         "cone": "cone15_L50.step", "cyl2d": "cylinder_D10_L40.step"}
CONE_L, CONE_DEG = 50.0, 15.0


def _build_worker(out: str) -> dict:
    from build123d import Cone, Cylinder, Pos, Rot, Sphere, export_step
    o = Path(out)
    o.mkdir(parents=True, exist_ok=True)

    def cyl_x(r, length):
        return Pos(length / 2, 0, 0) * Rot(0, 90, 0) * Cylinder(r, length)

    shapes = {"pipe_lam": cyl_x(5, 200), "pipe_turb": cyl_x(10, 800), "sphere": Sphere(25),
              "cone": Rot(0, -90, 0) * Cone(CONE_L * math.tan(math.radians(CONE_DEG)), 0, CONE_L),
              "cyl2d": Cylinder(5, 40)}
    written = []
    for k, shp in shapes.items():
        p = o / GEOMS[k]
        export_step(shp, str(p))
        written.append(str(p))
    return {"files": written}


def ensure_geometries(timeout: float = 120.0) -> Path:
    if all((VAL_DIR / f).exists() for f in GEOMS.values()):
        return VAL_DIR
    call_python_module("core.validation", {"cmd": "build", "out": str(VAL_DIR)}, timeout=timeout, stage="CAD")
    return VAL_DIR


def geom(key: str) -> str:
    return str((VAL_DIR / GEOMS[key]).relative_to(ROOT))


# =============================================================================
# koni yüzey basıncı (pyvista, izole alt süreç)
# =============================================================================
def _cone_worker(a: dict) -> dict:
    os.environ.setdefault("PYVISTA_OFF_SCREEN", "true")
    import numpy as np
    import pyvista as pv
    case = Path(a["case"])
    reader = pv.OpenFOAMReader(str(case / "case.foam"))
    reader.set_active_time_value(reader.time_values[-1])
    reader.disable_all_patch_arrays()
    for nm in reader.patch_array_names:
        if "body" in nm:
            reader.enable_patch_array(nm)
    data = reader.read()
    bnd = data["boundary"]
    surf = None
    for nm in bnd.keys():
        if nm.startswith("body") and bnd[nm] is not None and bnd[nm].n_cells:
            surf = bnd[nm].extract_surface()
    if surf is None:
        raise RuntimeError("body yaması okunamadı")
    surf = surf.compute_normals(cell_normals=True, point_normals=False, auto_orient_normals=True)
    sz = surf.compute_cell_sizes(length=False, area=True, volume=False)
    area = np.asarray(sz.cell_data["Area"])
    nrm = np.asarray(surf.cell_data["Normals"])
    cen = np.asarray(surf.cell_centers().points)
    p = np.asarray(surf.cell_data["p"])
    x0, x1 = a["x_tip"], a["x_base"]
    frac = (cen[:, 0] - x0) / (x1 - x0)
    sel = (nrm[:, 0] < -0.1) & (nrm[:, 0] > -0.6) & (frac > 0.3) & (frac < 0.85)
    if sel.sum() < 5:
        raise RuntimeError(f"koni yüzeyinde yeterli yüz yok ({int(sel.sum())})")
    return {"p_mean": float((p[sel] * area[sel]).sum() / area[sel].sum()), "n_faces": int(sel.sum())}


# =============================================================================
# vaka tanımları
# =============================================================================
def _row(case, metric, cfd, ref, tol_pct, unit="", note=""):
    dev = None if cfd is None or ref in (None, 0) else (cfd - ref) / abs(ref) * 100
    ok = dev is not None and abs(dev) <= tol_pct
    return {"case": case, "metric": metric, "cfd": cfd, "ref": ref, "dev_pct": dev, "tol_pct": tol_pct,
            "unit": unit, "status": "PASS" if ok else "FAIL", "note": note}


def _m(s, k):
    return (s or {}).get("metrics", {}).get(k)


U_LAM = 0.75     # Re = 500 (D = 10 mm, hava)
DP_LAM_TOTAL = shah_dp(U_LAM, 0.01, 0.2) + 0.5 * AIR_RHO * U_LAM ** 2
Q_BC = 2.5e-3 / 60          # 2.5 L/dk
RS = {"R": 0.025, "nu": 1e-3, "re": 0.1}   # dönen küre: Re_dönme = Omega R^2 / nu
RS["omega"] = RS["re"] * RS["nu"] / RS["R"] ** 2
RS["rpm"] = RS["omega"] * 60 / (2 * math.pi)


def _eval_pipe_lam(s, _d):
    ref = shah_dp(U_LAM, 0.01, 0.2)
    return [_row("pipe_laminar", "dP statik (Re=500, L/D=20)", _m(s, "delta_p_static_pa"), ref, 10, "Pa",
                 "Shah (1978) gelişen laminer akış")]


def _eval_pipe_turb(s, _d):
    re = 15 * 0.02 / AIR_NU
    f = colebrook_f(re)
    ref = f * 40 * 0.5 * AIR_RHO * 15 ** 2
    return [_row("pipe_turbulent", "dP statik (Re=20000, L/D=40)", _m(s, "delta_p_static_pa"), ref, 15, "Pa",
                 f"Colebrook f={f:.4f}, tam gelişmiş (giriş bölgesi +%5-10 beklenir)")]


SPH_RE = 100.0


def _eval_sphere(s, _d):
    ref = 24 / SPH_RE * (1 + 0.15 * SPH_RE ** 0.687)   # Schiller-Naumann; deney (Roos & Willmarth) ~1.09
    return [_row("sphere_cd", f"Cd (Re={SPH_RE:.0f})", _m(s, "cd"), ref, 10, "",
                 "Schiller-Naumann korelasyonu (deneyle %5 içinde), kararlı eksenel simetrik laminer akış")]


def _eval_bc_flow(s, _d):
    q = _m(s, "flow_lpm")
    outs = _m(s, "outlets") or [{}]
    return [_row("bc_flow_rate", "giriş debisi", q, Q_BC * 60000, 1, "L/dk", "flowRateInletVelocity"),
            _row("bc_flow_rate", "çıkış statik basıncı", outs[0].get("p_static_pa"), 50.0, 0.5, "Pa", "--outlet-p 50")]


def _eval_bc_dp(s, _d):
    from scipy.optimize import brentq
    u = brentq(lambda v: shah_dp(v, 0.01, 0.2) + 0.5 * AIR_RHO * v * v - DP_LAM_TOTAL, 1e-3, 10)
    q_ref = u * math.pi * 0.005 ** 2 * 60000
    ins = _m(s, "inlets") or [{}]
    return [_row("bc_pressure", "giriş toplam basıncı", ins[0].get("p_total_pa"), DP_LAM_TOTAL, 0.5, "Pa",
                 "totalPressure BC"),
            _row("bc_pressure", "sonuç debisi", _m(s, "flow_lpm"), q_ref, 10, "L/dk",
                 "dP = dP_Shah(U) + rho U^2/2 çözümü")]


def _eval_heat(s, _d):
    from core.physics import GASES, R_UNIVERSAL
    q_ref = 500.0 * math.pi * 0.01 * 0.2
    rows = [_row("heat_balance", "duvar ısısı q*A", _m(s, "heat_w"), q_ref, 2, "W", "externalWallHeatFlux (akı)")]
    rows.append(_row("heat_balance", "enerji dengesi m*cp*dT", _m(s, "heat_adv_w"), _m(s, "heat_w"), 2, "W",
                     "1. yasa: duvar ısısı = taşınan entalpi"))
    g = GASES["air"]
    rho = 101325.0 / (R_UNIVERSAL / g["M"] * 293.15)
    rows.append(_row("heat_balance", "kütle debisi (ideal gaz)", _m(s, "mass_flow_kgs"),
                     rho * 2.0 * math.pi * 0.005 ** 2, 2, "kg/s", "rho = p/(R T) x U x A"))
    return rows


def _eval_cone(s, d):
    tm = taylor_maccoll(2.0, CONE_DEG)
    ratio = None
    note = f"Taylor-Maccoll: şok {tm['beta_deg']:.2f} derece, yüzey Ma {tm['mach_cone']:.3f}"
    if s and d:
        try:
            r = call_python_module("core.validation", {"cmd": "cone", "case": str(d / "case"),
                                                       "x_tip": -CONE_L / 2 * 1e-3, "x_base": CONE_L / 2 * 1e-3},
                                   timeout=120, stage="REPORT")
            ratio = r["p_mean"] / 101325.0
            note += f" ({r['n_faces']} yüz, koni boyunun %30-85'i)"
        except Exception as e:  # noqa: BLE001
            note += f" | ölçüm hatası: {e}"
    return [_row("cone_mach2", "koni yüzey basıncı p_c/p_inf", ratio, tm["pc_pinf"], 5, "", note)]


def _eval_cyl(s, _d):
    return [_row("cylinder_re100", "Strouhal St", _m(s, "strouhal"), 0.165, 10, "", "Williamson (1989) 2B, Re=100"),
            _row("cylinder_re100", "ortalama Cd", _m(s, "cd"), 1.33, 15, "",
                 "Henderson (1995); %6 blokaj Cd'yi biraz artırır")]


def _eval_rs(s, _d):
    ref = rotating_sphere_torque(AIR_RHO * RS["nu"], RS["R"], RS["omega"])
    t = _m(s, "torque_nm")
    return [_row("rotating_sphere", "küre torku |T|", abs(t) if t is not None else None, ref, 8, "N m",
                 f"Stokes: T = 8 pi mu R^3 Omega, Re_dönme = {RS['re']:g}; MRF bölgesi + duvar dönüşü")]


def cases() -> list[dict]:
    """Her vaka: ad, kısa açıklama, RunConfig alanları, değerlendirici, hızlı pakette mi."""
    base = {"fluid": "air", "iters": 1000, "timeout": 900.0}
    return [
        {"name": "pipe_laminar", "quick": True, "eval": _eval_pipe_lam,
         "cfg": {**base, "source": geom("pipe_lam"), "vel": U_LAM, "turb": "laminar", "quality": "medium"}},
        {"name": "bc_flow_rate", "quick": True, "eval": _eval_bc_flow,
         "cfg": {**base, "source": geom("pipe_lam"), "bc": "flow_rate", "flow_rate": Q_BC, "flow_rate_kind": "vol",
                 "outlet_p": "50", "turb": "laminar", "quality": "fast", "iters": 600}},
        {"name": "bc_pressure", "quick": True, "eval": _eval_bc_dp,
         "cfg": {**base, "source": geom("pipe_lam"), "bc": "pressure", "dp": round(DP_LAM_TOTAL, 6),
                 "turb": "laminar", "quality": "medium"}},
        {"name": "heat_balance", "quick": True, "eval": _eval_heat,
         "cfg": {**base, "source": geom("pipe_lam"), "vel": 2.0, "model": "compressible", "wall_q": 500.0,
                 "turb": "laminar", "quality": "fast", "iters": 1500}},
        {"name": "pipe_turbulent", "quick": False, "eval": _eval_pipe_turb,
         "cfg": {**base, "source": geom("pipe_turb"), "vel": 15.0, "turb": "kOmegaSST", "quality": "medium"}},
        {"name": "sphere_cd", "quick": False, "eval": _eval_sphere,
         "cfg": {**base, "source": geom("sphere"), "vel": SPH_RE * AIR_NU / 0.05, "flow": "external",
                 "turb": "laminar", "quality": "medium", "iters": 1500}},
        {"name": "cone_mach2", "quick": False, "eval": _eval_cone,
         "cfg": {**base, "source": geom("cone"), "vel": None, "mach": 2.0, "flow": "external", "model": "highmach",
                 "turb": "inviscid", "quality": "medium", "timeout": 1800.0}},
        {"name": "cylinder_re100", "quick": False, "eval": _eval_cyl,
         "cfg": {**base, "source": geom("cyl2d"), "vel": 100 * AIR_NU / 0.01, "flow": "external", "turb": "laminar",
                 "quality": "medium", "transient": True, "end_time": 120 * 0.01 / (100 * AIR_NU / 0.01),
                 "quasi2d": True, "flow_dir": "+x", "timeout": 2400.0}},
        {"name": "rotating_sphere", "quick": False, "eval": _eval_rs,
         "cfg": {**base, "source": geom("sphere"), "vel": 1e-4, "flow": "external", "turb": "laminar",
                 "quality": "medium", "nu": RS["nu"], "rho": AIR_RHO, "rot_rpm": RS["rpm"], "rot_axis": "z",
                 "iters": 1500}},
    ]


# =============================================================================
# rapor
# =============================================================================
def _dev(r: dict) -> str:
    return "-" if r["dev_pct"] is None else f"{r['dev_pct']:+.2f} %"


def write_report(out: Path, rows: list[dict], meta: dict) -> Path:
    from core.report import CSS, fmt
    n_pass = sum(r["status"] == "PASS" for r in rows)
    body = "".join(
        f"<tr><td>{html.escape(r['case'])}</td><td>{html.escape(r['metric'])}</td>"
        f"<td>{fmt(r['cfd'], 4, r['unit'])}</td><td>{fmt(r['ref'], 4, r['unit'])}</td>"
        f"<td>{_dev(r)}</td>"
        f"<td>± {r['tol_pct']:g} %</td>"
        f"<td class=\"{'okc' if r['status'] == 'PASS' else 'failc'}\">{r['status']}</td>"
        f"<td class=\"sub\">{html.escape(r['note'])}</td></tr>" for r in rows)
    times = "".join(f"<tr><td>{html.escape(k)}</td><td>{v.get('status')}</td><td>{fmt(v.get('seconds'), 3, 's')}</td>"
                    f"<td>{fmt(v.get('cells'))}</td><td>{html.escape(v.get('case_dir') or '-')}</td></tr>"
                    for k, v in meta.get("cases", {}).items())
    doc = f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8"><title>Doğrulama raporu</title>
<style>{CSS}.okc{{color:#1a7f37;font-weight:600}}.failc{{color:#cf222e;font-weight:600}}</style></head>
<body><div class="wrap"><h1>Doğrulama raporu</h1>
<div class="sub">{html.escape(meta.get('timestamp', ''))} &middot; {n_pass}/{len(rows)} ölçüt geçti &middot; paket: {html.escape(meta.get('suite', ''))}</div>
<div class="{'ok' if n_pass == len(rows) else 'warn'}" style="margin-top:14px">Sapma = (CFD - referans) / referans. Tolerans,
seçilen ağ kalitesinde beklenen modelleme + ağ hatasını yansıtır (laminer analitik vakalar dar, RANS vakaları geniş).</div>
<h2>Sonuçlar</h2><table><tr><th>Vaka</th><th>Ölçüt</th><th>CFD</th><th>Referans</th><th>Sapma</th><th>Tolerans</th>
<th>Durum</th><th>Not</th></tr>{body}</table>
<h2>Koşumlar</h2><table><tr><th>Vaka</th><th>Durum</th><th>Süre</th><th>Hücre</th><th>Klasör</th></tr>{times}</table>
<p class="sub">Referanslar: Shah R.K. (1978) J. Fluids Eng.; Colebrook (1939); Achenbach (1972) küre; Taylor &amp; Maccoll (1933);
Williamson (1989), Henderson (1995) silindir; Couette analitik çözümü. Ayrıntı: docs/04_VALIDATION.md</p>
</div></body></html>"""
    out.write_text(doc, encoding="utf-8")
    (out.with_suffix(".json")).write_text(json.dumps({"rows": rows, **meta}, indent=1, default=str), encoding="utf-8")
    return out


def _main() -> int:
    a = json.loads(sys.argv[1])
    try:
        if a["cmd"] == "build":
            emit_json(_build_worker(a["out"]))
            return 0
        if a["cmd"] == "cone":
            emit_json(_cone_worker(a))
            return 0
        emit_error("BAD_CMD", f"bilinmeyen komut {a['cmd']}")
        return 2
    except Exception as e:  # noqa: BLE001
        emit_error("VALIDATION_FAIL", f"{type(e).__name__}: {e}", "", traceback.format_exc().splitlines()[-3:])
        return 2


if __name__ == "__main__":
    sys.exit(_main())
