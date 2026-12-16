#!/usr/bin/env python3
"""CFD_ENGINE ana CLI: ask | run | opt | sweep | batch | compare | export | export3d | presets | validate | clean

Örnekler:
  python cfd_tool.py run geometries/test_pipe_internal.step --vel 2
  python cfd_tool.py run geometries/test_manifold_2outlet.step --vel 2 --inlet-dir -x --outlet-dir +y,-y
  python cfd_tool.py run geometries/test_body_external.step --vel 10 --flow external
  python cfd_tool.py opt --script geometries/parametric_elbow.py --min 15,16 --max 60,24 --vel 2 --evals 12
  python cfd_tool.py sweep --script geometries/parametric_elbow.py --values "20,20;40,20" --vel 2
  python cfd_tool.py run geometries/test_manifold_hollow.step --vel 2 --inlet-dir -x --outlet-dir +y,-y
  python cfd_tool.py run geometries/test_pipe_internal.step --vel 2 --preview-out runs/_ui/onizleme.npz
  python cfd_tool.py export3d test_pipe_internal
  python cfd_tool.py compare pipe_a pipe_b
  python cfd_tool.py run geometries/kanal.step --preset su-borusu --flow-rate 30lpm
  python cfd_tool.py batch vakalar.csv
  python cfd_tool.py export test_pipe_internal --pdf --xlsx
  python cfd_tool.py clean --days 7
  python cfd_tool.py ask "borudan dakikada 30 litre su geçiyor, basınç kaybı?" -g geometries/test_pipe_internal.step
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import (ROOT, RUNS_DIR, STOP_EVENT, WORK_ROOT, CFDError, install_signal_handlers,  # noqa: E402
                  kill_all_active)
from core import advisor as AD  # noqa: E402
from core import assistant as AS  # noqa: E402
from core import cfd as C  # noqa: E402
from core import design as D  # noqa: E402
from core import presets as PS  # noqa: E402
from core import physics as PH  # noqa: E402
from core import report as R  # noqa: E402

PENALTY = 1e12
RAM_PER_CASE_GB = {"fast": 1.0, "medium": 2.5, "fine": 6.0}  # paralel vaka sayısı için kaba bellek payi

_OUT_LOCK = threading.Lock()
_TL = threading.local()


def echo(msg: str = "") -> None:
    """Is parçacığı güvenli çıktı; paralel vakalarda her satırın başına vaka etiketi eklenir."""
    pre = getattr(_TL, "prefix", "")
    text = str(msg)
    if pre:
        text = "\n".join(f"{pre}{ln}" if ln.strip() else ln for ln in text.split("\n"))
    with _OUT_LOCK:
        print(text, flush=True)


# =============================================================================
# ortak argüman tanımları
# =============================================================================
def add_physics_args(p: argparse.ArgumentParser, quality_default: str) -> None:
    p.add_argument("--preset", choices=PS.names(),
                   help="Hazır ayar (uygulama türü varsayılanları; açık bayraklar ezer). Liste: cfd_tool presets")
    g = p.add_argument_group("sınır koşulları (birini seçin)")
    g.add_argument("--vel", type=float, help="Giriş / serbest akış hızı [m/s]")
    g.add_argument("--mach", type=float, help="Serbest akış / giriş Mach sayısı (hız = Ma x ses hızı(T_in))")
    g.add_argument("--flow-rate", help="Giriş debisi: 12lpm, 0.5m3/h, 2e-4 (m3/s), 0.02kg/s, 30kg/h ... (iç akış)")
    g.add_argument("--dp", type=float, help="Basınç farkı [Pa]: giriş toplam basıncı - çıkış basıncı (iç akış)")
    g.add_argument("--dp-type", choices=["total", "static"], default="total",
                   help="--dp girişte toplam (varsayılan, rezervuar) veya statik basınç olarak uygulanır")
    g.add_argument("--outlet-p", default="",
                   help="Çıkış statik basınçları [Pa, gösterge]: 150 (hepsi) veya outlet_1=200,outlet_2=0")
    g.add_argument("--fan-curve", default="",
                   help="Girişte fan: 'Q:dp,...' (L/dk : Pa; ör. 0:300,20:200,40:0). Çalışma noktası çözümden çıkar")
    g.add_argument("--inlet-table", default="",
                   help="Zamanla değişen giriş çarpanı (--transient): '0:0,0.5:1' | 'puls:0.3,2' (genlik,Hz) | 'rampa:0.5'")
    x = p.add_argument_group("duvar ve gözenekli ortam")
    x.add_argument("--roughness", type=float, help="Duvar eşdeğer kum pürüzlülüğü ks [mm] (çelik ~0.045, döküm ~0.26)")
    x.add_argument("--porous", default="",
                   help="Gözenekli bölge: 'box=x0,y0,z0,x1,y1,z1;d=1e7;f=100' veya 'box=...;dp=50@1,180@2;len=20;dir=x' "
                        "(box/len mm, dp Pa @ yüzey hızı m/s)")
    p.add_argument("--flow", choices=["internal", "external", "closed"], default="internal",
                   help="internal: STEP akışkan hacmidir | external: STEP katı cisimdir (rüzgâr tüneli) | "
                        "closed: kapalı hacim (giriş/çıkış yok; doğal taşınım, --gravity ile)")
    p.add_argument("--flow-dir", default="+x", help="Dış akış yönü (+x,-x,+y,-y,+z,-z)")
    p.add_argument("--fluid", choices=list(PH.GASES), default="air",
                   help="Akışkan: air, water (sıvı) veya gaz ön ayarı (n2, o2, co2, he, h2, ch4, ar)")
    p.add_argument("--rho", type=float, help="Yoğunluk [kg/m3] (akışkan varsayılanını ezer)")
    p.add_argument("--nu", type=float, help="Kinematik viskozite [m2/s]")
    p.add_argument("--scale", type=float, default=0.001, help="Geometri -> metre çarpanı (mm: 0.001)")
    p.add_argument("--force-scale", action="store_true", help="Birim sigortasını (1 mm - 50 m) atla")
    p.add_argument("--quality", choices=list(C.QUALITY), default=quality_default)
    p.add_argument("--turb", choices=list(C.TURB_MODELS), default="kOmegaSST")
    p.add_argument("--iter", type=int, default=500, dest="iters")
    p.add_argument("--cores", default="auto")
    p.add_argument("--timeout", type=float, default=None,
                   help="Çözücü sert sınırı [sn] (varsayılan 300; fine: 900). CAD/Mesh orantılı ölçeklenir")
    p.add_argument("--inlet-dir", help="Giriş yüzeyi yönü (örn. -x)")
    p.add_argument("--outlet-dir", help="Çıkış yönleri (örn. +x veya +y,-y)")
    p.add_argument("--wait", type=float, default=0.0, help="Başka analiz çalışıyorsa bu kadar sn bekle")
    p.add_argument("--force", action="store_true", help="Önbelleği yok say, yeniden çöz")
    p.add_argument("--resume", action="store_true",
                   help="Kaldığı yerden devam: aynı --name vakasının ağı + son çözümü (kararlı: --iter kadar ek iterasyon)")
    p.add_argument("--init-from", default="",
                   help="Başlangıç alanı: önceki vakanın son çözümü (mapFields; ör. kaba ağ çözümü -> ince ağ)")
    p.add_argument("--extract-fluid", choices=["auto", "on", "off"], default="auto",
                   help="Cidarlı (içi boş) parçadan iç akışkan hacmini çıkar (auto: delikli uç yüzey varsa)")
    p.add_argument("--simplify", choices=["off", "auto", "full"], default="auto",
                   help="Geometri sadeleştirme (STEP): dış/vida yüzeyleri, küçük radyus ve pah; full: küçük delikler de")
    p.add_argument("--simplify-size", type=float, default=None,
                   help="Sadeleştirme eşiği [model birimi, genelde mm] (varsayılan: köşegenin auto %%1, full %%2'si)")
    p.add_argument("--mesh-parallel", choices=["auto", "on", "off"], default="auto",
                   help="snappyHexMesh'i MPI ile paralel çalıştır (auto: >60k hücre ve >1 çekirdek)")
    g = p.add_argument_group("fizik modeli / ısı transferi")
    g.add_argument("--model", choices=list(PH.MODELS), default="incompressible",
                   help="incompressible (simpleFoam/pimpleFoam) | compressible (ideal gaz + enerji: rhoSimpleFoam/"
                        "rhoPimpleFoam) | highmach (rhoCentralFoam, transonik/süpersonik) | auto (Mach'a göre)")
    g.add_argument("--t-in", type=float, default=293.15, help="Giriş / serbest akış sıcaklığı [K]")
    g.add_argument("--p-op", type=float, default=101325.0, help="Çalışma (çıkış / serbest akış) mutlak basıncı [Pa]")
    g.add_argument("--wall-t", help="Duvar sıcaklığı [K]: 350 (tüm duvarlar) veya yön bazlı \"-x=310,+x=290\" "
                                    "(düz duvarlar; diğerleri adyabatik)")
    g.add_argument("--gravity", default="",
                   help="Kaldırma kuvveti / doğal taşınım: yerçekimi yönü -z (9.81 m/s2) veya 0,0,-9.81 "
                        "(buoyantSimpleFoam / buoyantPimpleFoam; sıvıda Boussinesq)")
    g.add_argument("--wall-q", type=float, help="Duvar ısı akısı [W/m2] (pozitif: akışkana ısı)")
    g.add_argument("--gas-mw", type=float, help="Özel gaz: mol kütlesi [kg/kmol]")
    g.add_argument("--gas-cp", type=float, help="Özel gaz: cp [J/kgK]")
    g.add_argument("--gas-mu", type=float, help="Özel gaz: dinamik viskozite [Pa s]")
    g.add_argument("--gas-pr", type=float, help="Özel gaz: Prandtl sayısı")
    g.add_argument("--solid", default="",
                   help="Eşlenik ısı (CHT, dış akış): cisim ısı ileten katı bölge olur. Malzeme: aluminum|copper|steel|"
                        "plastic veya \"k=16,rho=7900,cp=500\"")
    g.add_argument("--solid-q", type=float, default=0.0, help="Katıda üretilen toplam ısı [W] (--solid ile)")
    g.add_argument("--vof", default="",
                   help="İki fazlı su/hava (interFoam, --gravity gerekir): başlangıç su kutusu "
                        "\"box=x0,y0,z0,x1,y1,z1\" (mm) ve/veya \";inlet=water|air\" (giriş fazı)")
    g = p.add_argument_group("zamana bağlı")
    g.add_argument("--transient", action="store_true", help="Zamana bağlı çözüm (pimpleFoam / rhoPimpleFoam)")
    g.add_argument("--end-time", type=float, help="Benzetim süresi [s] (varsayılan: dış akış 100 Lref/U, iç akış 5 geçiş)")
    g.add_argument("--max-co", type=float, help="En büyük Courant sayısı (varsayılan 0.9; highmach 0.2)")
    g = p.add_argument_group("dönen bölge (MRF)")
    g.add_argument("--rpm", type=float, dest="rot_rpm", help="Dönme hızı [dev/dk] (sağ el kuralı, eksen yönünde)")
    g.add_argument("--rot-axis", help="Dönme ekseni: x, -y, z veya 0,0,1 (varsayılan: akış yönü)")
    g.add_argument("--rot-origin", help="Eksen üzerindeki nokta [model birimi] (varsayılan: sınır kutusu merkezi)")
    g.add_argument("--rot-radius", type=float, help="Dönen bölge yarıçapı [model birimi] (varsayılan: parçayı kapsar)")
    g.add_argument("--rot-length", type=float, help="Dönen bölge boyu [model birimi]")
    g.add_argument("--rot-mode", choices=["mrf", "ami"], default="mrf",
                   help="mrf: dönen referans çerçevesi (kararlı, hızlı) | ami: kayan ağ (gerçek dönme, zamana bağlı; "
                        "rotor-stator etkileşimi, darbeli yükler)")
    p.add_argument("--quasi-2d", action="store_true",
                   help="Dış akış, yarı-2B: tünel en uzun dik eksende cismin içinde biter (silindir/kanat kesiti)")


def bc_fields(a) -> dict:
    """--vel / --mach / --flow-rate / --dp -> RunConfig sınır koşulu alanları (tek seçim)."""
    given = [k for k in ("vel", "mach", "flow_rate", "dp", "fan_curve") if getattr(a, k, None) not in (None, "")]
    if getattr(a, "flow", "") == "closed" and not given:
        return {"bc": "none", "vel": None}
    if len(given) > 1:
        raise CFDError("PREFLIGHT", "Birden fazla sınır koşulu verildi: " + ", ".join("--" + g.replace("_", "-")
                       for g in given), code="BAD_OPTION", hint="--vel, --mach, --flow-rate, --dp veya --fan-curve'den yalnızca birini verin.")
    if not given:
        raise CFDError("PREFLIGHT", "Sınır koşulu eksik.", code="BAD_OPTION",
                       hint="--vel 2 | --mach 2 | --flow-rate 12lpm | --dp 250 seçeneklerinden birini verin.")
    out = {"bc": "velocity", "vel": a.vel}
    if a.mach is not None:
        tmp = C.RunConfig(source="", fluid=a.fluid, t_in=a.t_in, p_op=a.p_op, gas_mw=a.gas_mw, gas_cp=a.gas_cp,
                          model="compressible")
        out["vel"] = float(a.mach) * PH.gas_props(tmp)["c"]
    elif a.flow_rate:
        q, kind = PH.parse_flow_rate(a.flow_rate)
        out.update({"bc": "flow_rate", "flow_rate": q, "flow_rate_kind": kind, "vel": None})
    elif a.dp is not None:
        out.update({"bc": "pressure", "dp": float(a.dp), "vel": None})
    elif getattr(a, "fan_curve", ""):
        PH.parse_fan_curve(a.fan_curve)
        out.update({"bc": "fan", "fan_curve": a.fan_curve.strip(), "vel": None})
    return out


def make_cfg(a, source: str, name: str | None, mode: str, param_value: str = "", keep_mesh: bool = True) -> C.RunConfig:
    bc = bc_fields(a)
    return C.RunConfig(source=source, flow=a.flow, flow_dir=a.flow_dir, fluid=a.fluid, rho=a.rho,
                       nu=a.nu, scale=a.scale, force_scale=a.force_scale, quality=a.quality, turb=a.turb,
                       iters=a.iters, cores=a.cores, timeout=resolve_timeout(a), inlet_dir=a.inlet_dir,
                       outlet_dir=a.outlet_dir, name=name, keep_mesh=keep_mesh, param_value=param_value,
                       mode=mode, force=a.force, extract_fluid=a.extract_fluid, simplify=a.simplify,
                       simplify_size=a.simplify_size, mesh_parallel=a.mesh_parallel, **bc,
                       dp_type=a.dp_type if bc["bc"] == "pressure" else "total",
                       outlet_p=(a.outlet_p or "").strip(), model=a.model, t_in=a.t_in, p_op=a.p_op,
                       wall_t=_wall_t(a)[0], wall_q=a.wall_q, wall_t_map=_wall_t(a)[1],
                       gravity=(getattr(a, "gravity", "") or "").strip(), vof=(getattr(a, "vof", "") or "").strip(),
                       solid=(getattr(a, "solid", "") or "").strip(), solid_q=float(getattr(a, "solid_q", 0.0) or 0.0), gas_mw=a.gas_mw, gas_cp=a.gas_cp, gas_mu=a.gas_mu,
                       gas_pr=a.gas_pr, transient=a.transient, end_time=a.end_time, max_co=a.max_co,
                       rot_rpm=a.rot_rpm, rot_axis=a.rot_axis, rot_origin=a.rot_origin, rot_radius=a.rot_radius,
                       rot_length=a.rot_length, rot_mode=getattr(a, "rot_mode", "mrf") or "mrf", quasi2d=a.quasi_2d,
                       mesh_scale=float(getattr(a, "mesh_scale", 1.0) or 1.0),
                       roughness=getattr(a, "roughness", None), inlet_table=(getattr(a, "inlet_table", "") or "").strip(),
                       porous=(getattr(a, "porous", "") or "").strip(),
                       init_from=(getattr(a, "init_from", "") or "").strip(), resume=bool(getattr(a, "resume", False)))


def _wall_t(a) -> tuple[float | None, str]:
    """--wall-t: sayı -> tüm duvarlar; 'yön=K,...' -> yön bazlı harita."""
    v = getattr(a, "wall_t", None)
    if v in (None, ""):
        return None, ""
    try:
        return float(v), ""
    except (TypeError, ValueError):
        PH.parse_wall_t_map(v)
        return None, str(v).strip()


def resolve_timeout(a) -> float:
    if a.timeout:
        return float(a.timeout)
    return 900.0 if a.quality == "fine" else 300.0


# =============================================================================
# şeffaflık kutusu + preflight
# =============================================================================
def transparency_box(cfg: C.RunConfig, meta: dict, plan: dict, name: str, h: str, cached: bool) -> str:
    rho, nu = cfg.resolved_rho(), cfg.resolved_nu()
    phys = C.physics_values(meta, cfg, plan)
    prof = phys["prof"]
    if cfg.flow == "external":
        geo = f"Aref {meta['aref_m2'] * 1e4:.4g} cm2 | Lref {meta['lref_m'] * 1e3:.4g} mm | akış {cfg.flow_dir}"
    elif cfg.flow == "closed":
        geo = f"kapalı hacim | duvarlar: {', '.join(meta['patches'])} | L {meta['dh_m'] * 1e3:.4g} mm"
    else:
        ports = ", ".join(meta["patches"][:-1] if meta["patches"][-1] == "wall" else meta["patches"])
        dirs = f"{meta.get('inlet_dir_used', '?')} -> {meta.get('outlet_dirs_used', '?')}"
        geo = f"Dh {meta['dh_m'] * 1e3:.4g} mm | {ports} ({dirs})"
        if meta.get("fluid_extracted"):
            geo += " | cidarlı parça -> akışkan hacmi çıkarıldı"
    if meta.get("simplified"):
        geo += f" | sadeleştirildi ({cfg.simplify})"
    cores = C.resolve_cores(cfg.cores, plan["estimate"])
    par_mesh = "paralel" if C.use_parallel_mesh(cfg, plan, cores) else "seri"
    tc, tm, ts = (cfg.stage_timeout(s) for s in ("CAD", "MESH", "SOLVER"))
    tv = PH.time_values(meta, cfg, prof, plan)
    if prof["transient"]:
        solver_txt = f"{prof['app']} t_son {tv['end_time']:.4g} s, maxCo {tv['max_co']:g}"
    else:
        solver_txt = ("potentialFoam+" if prof["potential"] else "") + f"{prof['app']} {cfg.iters} iter"
    thermo = ""
    if prof["compressible"]:
        wall = (f"duvar T {cfg.wall_t_map} K" if cfg.wall_t_map else
                f"duvar T={cfg.wall_t:g} K" if cfg.wall_t is not None else
                f"duvar q={cfg.wall_q:g} W/m2" if cfg.wall_q is not None else "adyabatik duvar")
        thermo = f"\n| ISIL   : {prof['gas']['label']} | T_in={cfg.t_in:g} K | p_op={cfg.p_op:g} Pa | {wall} | Ma~{prof['mach']:.2f}"
    if prof.get("cht"):
        sd = PH.parse_solid(cfg.solid)
        thermo += (f"\n| KATI   : cisim = {sd['label']} (k {sd['k']:g} W/mK, rho {sd['rho']:g}, cp {sd['cp']:g}) | "
                   f"ısı üretimi {cfg.solid_q:g} W | eşlenik (chtMultiRegionSimpleFoam)")
    elif prof.get("vof"):
        vf = PH.parse_vof(cfg.vof, cfg.scale)
        thermo += (f"\n| VOF    : su/hava (interFoam) | g {C.vec(PH.parse_gravity(cfg.gravity))} | başlangıç su kutusu "
                   f"{'yok' if not vf['box'] else C.vec([round(x * 1e3, 4) for x in vf['box']]) + ' mm'} | giriş {vf['inlet']}")
    elif prof.get("buoyant"):
        bs = PH.buoyancy_scale(meta, cfg)
        thermo += (f"\n| KALDIRMA: g {C.vec(PH.parse_gravity(cfg.gravity))} | dT {bs['dt']:.3g} K | L {bs['L'] * 1e3:.3g} mm | "
                   f"Ra = {bs['ra']:.3g}{' (türbülanslı > 1e9)' if bs['ra'] > 1e9 else ''} | U_b ~ {bs['u']:.3g} m/s")
    rot = ""
    if prof["rotating"]:
        rv = PH.rotor_values(meta, cfg, plan)
        rot = (f"\n| DÖNEN  : {'AMI kayan ağ' if cfg.rot_mode == 'ami' else 'MRF'} {cfg.rot_rpm:g} dev/dk (omega {rv['omega']:.4g} rad/s) | eksen {C.vec(rv['axis'])} | "
               f"r={rv['radius'] * 1e3:.4g} mm boy {rv['length'] * 1e3:.4g} mm")
    extra = []
    if cfg.roughness:
        extra.append(f"pürüzlülük ks={cfg.roughness:g} mm" + (" (laminerde etkisiz)" if cfg.turb in ("laminar", "inviscid") else ""))
    if cfg.porous:
        por = PH.parse_porous(cfg.porous, cfg.scale)
        fd = meta.get("flow_dir") if cfg.flow == "external" else meta.get("inlet_inward")
        g = prof["gas"]
        rho_p = g["rho"] if prof["compressible"] else rho
        d, f, ln = PH.porous_coeffs(por, rho_p, g["mu"] if prof["compressible"] else rho * nu, fd)
        extra.append(f"gözenekli d={d:.3g} 1/m2 f={f:.3g} 1/m L={ln * 1e3:.3g} mm")
    if extra:
        rot += "\n| ORTAM  : " + " | ".join(extra)
    lines = [
        f"+-- CFD_ENGINE | vaka: {name} | imza {h} " + "-" * 20,
        f"| FİZİK  : {cfg.flow} | {PH.model_label(prof)} | {cfg.fluid} rho={rho:.4g} nu={nu:.4g} | {cfg.turb} | "
        f"{PH.bc_label(cfg)} | U_ref={phys['u_ref']:.4g} m/s | Re={phys['reynolds']:,.0f}{thermo}{rot}",
        f"| ÖLÇEK  : --scale {cfg.scale:g} | en uzun kenar {meta['longest_edge_m']:.4g} m | {geo}",
        f"| AĞ     : {cfg.quality} | arka plan {plan['n'][0]}x{plan['n'][1]}x{plan['n'][2]} | yüzey seviye "
        f"({plan['lmin']} {plan['lmax']}) | katman {'var' if plan['layers'] else 'yok'} | ~{plan['estimate'] / 1000:.0f}k hücre tahmini | snappy {par_mesh}",
        f"| ÇÖZÜCÜ : {solver_txt} | {cores} çekirdek | timeout CAD {tc:.0f} / Mesh {tm:.0f} / Solver {ts:.0f} sn",
        f"| ÇIKTI  : runs/{name}/report.html | önbellek: {'VAR (çözücü atlanacak)' if cached else 'yok'}",
        "+" + "-" * 70,
    ]
    return "\n".join(lines)


def check_openfoam() -> None:
    if not C.openfoam_available():
        raise CFDError("PREFLIGHT", "OpenFOAM ikilileri (simpleFoam, snappyHexMesh) bulunamadı.", code="NO_OPENFOAM",
                       hint="Komutu Docker motoru içinde çalıştırın: cfd.bat ... veya docker compose exec cfd ...")


# =============================================================================
# tek vaka (run / opt / sweep ortak)
# =============================================================================
def run_one(cfg: C.RunConfig, lock: C.RunLock | None, dry_run: bool = False, quiet_box: bool = False,
            preview_out: str | None = None) -> dict | None:
    """Tek vakayı uçtan uca çalıştırır. Başarıda summary sözlüğü, başarısızlıkta None döner (asla çökmez)."""
    name = C.safe_name(cfg.name or Path(cfg.source).stem)
    runs = C.runs_dir()
    dest = runs / name
    h = "-"
    try:
        if not Path(cfg.source).exists():
            raise CFDError("PREFLIGHT", f"Girdi bulunamadı: {cfg.source}", code="NO_INPUT",
                           hint="Yolu proje köküne göre verin (örn. geometries/parca.step).")
        h = C.run_hash(cfg)
        cached = None if (cfg.force or cfg.resume or dry_run) else R.find_cached(h, runs)
        if cached:
            s = json.loads((runs / cached["case_name"] / "summary.json").read_text(encoding="utf-8"))
            echo(f"[CACHE] {name}: aynı geometri+parametre (imza {h}) daha önce çözüldü -> runs/{cached['case_name']}/")
            if "confidence" not in s:  # eski özet: güven puanını şimdi hesapla
                s["confidence"] = R.confidence(s, runs)
            return s
        if not dry_run:
            check_openfoam()
        t0 = time.time()
        if dry_run:  # kilitsiz, ayrı çalışma klasörü: çalışan analizle çakışmaz
            case, meta = C.prepare_case(cfg, echo, None, preview_file=preview_out, work_suffix="__dry")
        else:
            case, meta = C.prepare_case(cfg, echo, lock)
        plan = C.plan_mesh(meta, cfg)
        prof = PH.solver_profile(cfg, meta)
        PH.validate_options(cfg, meta, prof)
        if prof["notes"]:
            meta.setdefault("notes", []).extend(prof["notes"])
        cfg.model = prof["model"]  # 'auto' / ısıl geçiş çözüldü: rapor ve birim dönüşümleri tutarlı
        if not quiet_box or dry_run:
            echo(transparency_box(cfg, meta, plan, name, h, False))
        advice = AD.pre_advice(cfg, meta, prof, C.physics_values(meta, cfg, plan)["reynolds"], plan)
        if not quiet_box or dry_run:
            for t in advice:
                echo(f"[TAVSİYE] {t}")
        for n in meta.get("notes", []):
            echo(f"[INFO] {n}")
        for w in meta.get("warnings", []) + plan["warnings"]:
            echo(f"[WARN] {w}")
        if dry_run:
            of = "var" if C.openfoam_available() else "YOK (Docker dışında)"
            shutil.rmtree(case, ignore_errors=True)
            echo(f"PREFLIGHT OK  ({time.time() - t0:.1f} sn) | kapalı katı: evet | birim: uygun | "
                 f"locationInMesh: doğrulandı | yamalar: {', '.join(meta['patches'])} | OpenFOAM: {of}")
            if preview_out:
                echo(f"[OK] 3B önizleme verisi: {preview_out}")
            return {"preflight": True, "meta": meta, "advice": advice}
        res = C.run_prepared(cfg, case, meta, echo)
        echo("  [REPORT] metrikler, sağlık denetimleri, grafikler")
        m = R.collect_metrics(res, cfg)
        warnings = res.warnings + R.health_checks(m, cfg)
        plots = R.make_plots(m, cfg)
        slices, serr = R.slice_images(res.case_dir, meta, cfg, timeout=20)
        if serr:
            echo(f"[WARN] Kesit resimleri atlandı: {serr}")
        dest.mkdir(parents=True, exist_ok=True)
        verr = R.view3d_data(res.case_dir, meta, cfg, dest / "view3d.npz", timeout=90)
        if verr:
            echo(f"[WARN] Etkileşimli 3B sonuç verisi atlandı: {verr}")
        advice += AD.post_advice(m, warnings, cfg)
        s = R.build_summary(name, cfg, res, m, warnings, plots, slices, serr, h, advice=advice, runs=runs)
        C.finalize_case(res, dest, keep_mesh=cfg.keep_mesh)
        (dest / "error.json").unlink(missing_ok=True)
        R.write_report(dest, s)
        R.write_summary(dest, s)
        R.append_result(R.csv_row(s, cfg), echo=echo)
        print_result(s, time.time() - t0)
        return s
    except KeyboardInterrupt:
        kill_all_active()
        err = CFDError("ABORT", "Kullanıcı tarafindan durduruldu.", code="INTERRUPTED", hint="Yeniden başlatabilirsiniz.")
        _record_failure(name, cfg, h, err, dest, dry_run)
        raise
    except CFDError as err:
        _record_failure(name, cfg, h, err, dest, dry_run)
        return None
    except Exception as e:  # noqa: BLE001 - hicbir hata araci cokertmez
        import traceback
        tb = [ln for ln in traceback.format_exc().splitlines() if ln.strip()]
        err = CFDError("INTERNAL", f"{type(e).__name__}: {e}", code="EXCEPTION", last_lines=tb[-3:],
                       hint="Beklenmeyen hata; runs/<vaka>/error.json ve loglari inceleyin.")
        _record_failure(name, cfg, h, err, dest, dry_run)
        return None


def _record_failure(name, cfg, h, err: CFDError, dest: Path, dry_run: bool) -> None:
    digest = R.error_digest(err, name)
    echo(digest)
    if dry_run:
        shutil.rmtree(WORK_ROOT / f"{name}__dry", ignore_errors=True)
        return
    try:
        if C.save_failure_logs(name, dest, keep_partial=cfg.keep_mesh):
            echo(f"[INFO] Kısmi çözüm saklandı: runs/{name}/case -> aynı komuta --resume ekleyerek kaldığı yerden "
                 "devam edebilirsiniz.")
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "error.json").write_text(json.dumps({"stage": err.stage, "code": err.code, "reason": err.reason,
                                                     "hint": err.hint, "last_lines": err.last_lines,
                                                     "digest": digest}, indent=1), encoding="utf-8")
        R.append_result(R.failed_row(name, cfg, h, err), echo=echo)
    except Exception as e:  # noqa: BLE001
        echo(f"[WARN] Hata kaydı yazılamadı: {e}")


def print_result(s: dict, dt: float) -> None:
    m = s["metrics"]
    echo("+-- SONUÇ " + "-" * 61)
    if s["settings"]["flow"] == "external":
        echo(f"| Cd = {R.fmt(m.get('cd'), 4)} | Fd = {R.fmt(m.get('fd_n'), 4, 'N')} | Re = {m['reynolds']:,.0f}")
    else:
        echo(f"| dP_total = {R.fmt(m.get('delta_p_total_pa'), 4, 'Pa')} | dP_static = "
             f"{R.fmt(m.get('delta_p_static_pa'), 4, 'Pa')} | Q = {R.fmt(m.get('flow_lpm'), 4, 'L/dk')} | "
             f"kütle hatası %{R.fmt(m.get('mass_err_pct'), 2)}")
        if len(m.get("outlets", [])) > 1:
            echo("| Çıkışlar: " + ", ".join(f"{o['name']} %{o['share_pct']:.1f}" for o in m["outlets"]))
    extra = []
    if m.get("mass_flow_kgs") is not None and m.get("model", "incompressible") != "incompressible" \
            and s["settings"]["flow"] == "internal":
        extra.append(f"m = {R.fmt(m['mass_flow_kgs'], 4, 'kg/s')}")
    if m.get("t_out_k") is not None:
        extra.append(f"T_çıkış = {R.fmt(m['t_out_k'], 5, 'K')} (dT {R.fmt(m.get('dt_k'), 3, 'K')})")
    if m.get("heat_w") is not None and abs(m["heat_w"]) > 1e-9:
        extra.append(f"Q_duvar = {R.fmt(m['heat_w'], 4, 'W')}")
    if m.get("mach_max") is not None:
        extra.append(f"max Ma = {R.fmt(m['mach_max'], 3)}")
    if m.get("strouhal") is not None:
        extra.append(f"St = {R.fmt(m['strouhal'], 4)} | Cl_rms = {R.fmt(m.get('cl_rms'), 3)}")
    if m.get("torque_nm") is not None:
        extra.append(f"tork = {R.fmt(m['torque_nm'], 4, 'N m')} | mil gücü = {R.fmt(m.get('shaft_power_w'), 4, 'W')}")
    if extra:
        echo("| " + " | ".join(extra))
    steps = (f"{m['iterations']} zaman adımı, t = {R.fmt(m.get('time_end_s'), 4, 's')}" if m.get("transient") else
             f"{m['iterations']} iter ({'yakınsadı' if m['converged'] else 'iter sınırı'})")
    echo(f"| {m['mesh_cells']:,} hücre | {steps} "
         f"| {dt:.0f} sn | runs/{s['case_name']}/report.html")
    for w in s["warnings"]:
        echo(f"| [UYARI] {w}")
    cf = s.get("confidence")
    if cf:
        echo(f"| GÜVEN: {cf['score']}/100 ({cf['level']}) | " + " | ".join(cf["reasons"]))
    echo("+" + "-" * 70)


# =============================================================================
# komutlar
# =============================================================================
def cmd_mesh_study(a) -> int:
    """3 ağ (kaba/orta/ince) + GCI raporu: runs/<vaka>_mesh_study.html."""
    from core import meshstudy as MS
    base = C.safe_name(a.name or Path(a.source).stem)
    levels = ("kaba", "orta", "ince")
    runs = []
    key, label = ("cd", "Cd") if a.flow == "external" else ("delta_p_total_pa", "dP_total [Pa]")
    if a.metric:
        key, label = a.metric, a.metric
    with C.RunLock(wait_s=a.wait) as lock:
        for lvl, sc in zip(levels, MS.SCALES):
            echo(f"\n[MESH-STUDY {levels.index(lvl) + 1}/3] {lvl} ağ (hücre boyutu x{sc:g})")
            a.mesh_scale = sc
            cfg = make_cfg(a, a.source, f"{base}_ms_{lvl}", "run", keep_mesh=False)
            try:
                s = run_one(cfg, lock, quiet_box=lvl != "kaba")
            except KeyboardInterrupt:
                echo("[MESH-STUDY] kullanıcı durdurdu")
                break
            v = (s or {}).get("metrics", {}).get(key)
            runs.append({"level": lvl, "scale": sc, "cells": (s or {}).get("metrics", {}).get("mesh_cells"),
                         "value": v, "case": cfg.name if s else None, "status": "OK" if s else "FAILED"})
    ok = [r for r in runs if r["status"] == "OK" and isinstance(r["value"], (int, float))]
    g = None
    if len(ok) == 3:
        g = MS.gci([ok[2]["value"], ok[1]["value"], ok[0]["value"]], [ok[2]["cells"], ok[1]["cells"], ok[0]["cells"]])
    out = MS.write_report(C.runs_dir() / f"{base}_mesh_study.html", base, key, label, runs, g)
    echo("\n+-- AĞ BAĞIMSIZLIĞI ÖZETİ " + "-" * 45)
    for r in runs:
        echo(f"| {r['level']:5s} x{r['scale']:<4g} {R.fmt(r['cells']):>10s} hücre | {label} = {R.fmt(r['value'], 5)}")
    if g:
        echo(f"| {g['type']} | p = {R.fmt(g.get('p'), 3)} | ekstrapolasyon = {R.fmt(g.get('f_ext'), 5)} | "
             f"GCI_ince = %{R.fmt(g.get('gci_fine_pct'), 3)}")
        echo(f"| KARAR: {MS.verdict(g)}")
    echo(f"| Rapor: runs/{out.name}")
    echo("+" + "-" * 70)
    return 0 if g else 1


def cmd_run(a) -> int:
    if getattr(a, "mesh_study", False):
        return cmd_mesh_study(a)
    cfg = make_cfg(a, a.source, a.name, "run", keep_mesh=True)
    if a.dry_run or a.preview_out:
        s = run_one(cfg, None, dry_run=True, preview_out=a.preview_out)
        return 0 if s else 1
    with C.RunLock(wait_s=a.wait) as lock:
        s = run_one(cfg, lock)
    return 0 if s else 1


def _parametric_case(a, base: str, tag: str, params: list[float], lock, quiet: bool,
                     cores: int | None = None) -> tuple[dict | None, str]:
    from core.cad import build_parametric
    pv = ",".join(f"{p:g}" for p in params)
    name = C.safe_name(f"{base}_{tag}")
    gen_dir = ROOT / "geometries" / "_gen" / base
    try:
        step = build_parametric(a.script, params, str(gen_dir), timeout=max(30.0, resolve_timeout(a) * 0.1))
    except CFDError as err:
        cfg = make_cfg(a, a.script, name, a.cmd, pv, keep_mesh=a.keep_mesh)
        _record_failure(name, cfg, "-", err, C.runs_dir() / name, False)
        return None, name
    cfg = make_cfg(a, step, name, a.cmd, pv, keep_mesh=a.keep_mesh)
    if cores:
        cfg.cores = cores
    return run_one(cfg, lock, quiet_box=quiet), name


def parallel_plan(a, n_jobs: int) -> tuple[int, int | None]:
    """(eşzamanlı vaka sayısı, vaka başına çekirdek). --parallel auto: fast kalitede çekirdek başına bir vaka,
    medium/fine'da iki çekirdeklik vakalar; boş bellekle de sınırlanır. 1 -> eski sıralı davranış."""
    if n_jobs <= 1:
        return 1, None
    usable = C.usable_cores()
    par = str(getattr(a, "parallel", "auto") or "auto").lower()
    if par == "auto":
        j = usable if a.quality == "fast" else max(1, usable // 2)
        try:
            import psutil
            avail = psutil.virtual_memory().available / 1e9
            j = min(j, max(1, int(avail / RAM_PER_CASE_GB.get(a.quality, 2.5))))
        except Exception:  # noqa: BLE001
            pass
    else:
        try:
            j = max(1, int(par))
        except ValueError:
            j = 1
    j = min(j, n_jobs)
    if j <= 1:
        return 1, None
    if str(a.cores).lower() in ("auto", ""):
        per = max(1, usable // j)
    else:
        per = max(1, int(a.cores))
    return j, per


def run_batch(a, base: str, jobs: list[tuple[str, list[float]]], lock, workers: int, per_case: int | None,
              on_done=None) -> dict[str, tuple[dict | None, str]]:
    """Parametrik vakaları esZamanli çalıştırır (is parçacığı + her vaka kendi alt süreçlerinde).

    jobs: [(etiket, parametreler)]. on_done(etiket, sonuç, vaka_adi) ana is parçacığında, bitiş sırasıyla çağrılır.
    """
    out: dict[str, tuple[dict | None, str]] = {}

    def work(i, tag, params):
        _TL.prefix = f"[{tag}] "
        try:
            return _parametric_case(a, base, tag, params, lock, quiet=i > 0, cores=per_case)
        finally:
            _TL.prefix = ""

    ex = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="cfdcase")
    futs = {ex.submit(work, i, tag, params): tag for i, (tag, params) in enumerate(jobs)}
    try:
        for fu in as_completed(futs):
            tag = futs[fu]
            try:
                res = fu.result()
            except Exception as e:  # noqa: BLE001 - run_one zaten yakalar; yine de arac cokmez
                echo(f"[WARN] {tag}: beklenmeyen hata {type(e).__name__}: {e}")
                res = (None, C.safe_name(f"{base}_{tag}"))
            out[tag] = res
            if on_done:
                on_done(tag, *res)
    except KeyboardInterrupt:
        STOP_EVENT.set()
        for fu in futs:
            fu.cancel()
        kill_all_active()
        ex.shutdown(wait=True, cancel_futures=True)
        raise
    ex.shutdown(wait=True)
    return out


class _Stop(Exception):
    pass


def _objective(a):
    try:
        return D.parse_objective(getattr(a, "objective", None), a.flow)
    except D.ObjectiveError as e:
        raise CFDError("PREFLIGHT", str(e), code="BAD_OPTION",
                       hint="Örnek: --objective dp | q:max | t_out:target=320 | share:outlet_1:target=50") from None


def cmd_opt(a) -> int:
    if getattr(a, "objectives", None):
        return cmd_pareto(a)
    import numpy as np
    from scipy.optimize import minimize, minimize_scalar
    from scipy.stats import qmc

    lo = [float(x) for x in a.min.split(",")]
    hi = [float(x) for x in a.max.split(",")]
    n = len(lo)
    if n != len(hi) or not 1 <= n <= 4 or any(h <= l for l, h in zip(lo, hi)):
        echo("[HATA] --min ve --max aynı sayida (1-4) olmalı ve her min < max olmalı.")
        return 2
    if a.step == "auto":
        steps = [max((h - l) * 0.01, 0.05) for l, h in zip(lo, hi)]
    else:
        st = [float(x) for x in a.step.split(",")]
        steps = st * n if len(st) == 1 else st
    base = C.safe_name(a.name or Path(a.script).stem + "_opt")
    budget = max(1, a.evals)
    obj = _objective(a)
    key = obj["label"]

    def quantize(x) -> tuple:
        q = []
        for xi, l, h, s in zip(np.atleast_1d(x), lo, hi, steps):
            v = l + round((float(xi) - l) / s) * s
            q.append(round(min(max(v, l), h), 10))
        return tuple(q)

    cache: dict[tuple, float] = {}
    log: list[dict] = []
    state = {"calls": 0, "real": 0, "local": False, "best_hist": []}

    def record(k: int, xq: tuple, s, name: str, shown: int | None = None) -> float:
        val, raw = D.score(s, obj)
        cache[xq] = val
        log.append({"eval": k, "params": list(xq), "value": val, "raw": raw,
                    "status": "OK" if val < PENALTY else "FAILED",
                    "case": name, "phase": "local" if state["local"] else "explore"})
        tag = f" (e{k:03d})" if shown else ""
        extra = f" (değer {raw:.6g})" if raw is not None and obj["sense"] != "min" else ""
        echo(f"[OPT {shown or k}/{budget}]{tag} {key} = "
             f"{'FAILED (1e12 ceza)' if val >= PENALTY else f'{val:.6g}'}{extra}")
        return val

    with C.RunLock(wait_s=a.wait) as lock:
        def f(x) -> float:
            state["calls"] += 1
            if state["calls"] > 25 * budget:
                raise _Stop("çağrı sınırı")
            xq = quantize(x)
            if xq in cache:
                return cache[xq]
            if state["real"] >= budget:
                raise _Stop("bütçe doldu")
            state["real"] += 1
            k = state["real"]
            echo(f"\n[OPT {k}/{budget}] {'yerel' if state['local'] else 'keşif'} | parametreler = {list(xq)}")
            s, name = _parametric_case(a, base, f"e{k:03d}", list(xq), lock, quiet=k > 1)
            val = record(k, xq, s, name)
            if state["local"] and val < PENALTY:
                # plato yalnızca yerel aşamada: başlangıç en iyisi + son 4 geçerli yerel değerlendirme
                hist = state["best_hist"]
                hist.append(min(hist[-1], val) if hist else val)
                if len(hist) >= 5:
                    b_old, b_new = hist[-5], hist[-1]
                    if abs(b_old - b_new) / max(abs(b_old), 1e-12) < 0.005:
                        raise _Stop("plato: son 4 geçerli değerlendirmede iyileşme < %0.5")
            return val

        stop_reason = "yerel arama tamamlandı"
        try:
            if budget >= 6:
                n_lhs = budget // 2
                sample = qmc.LatinHypercube(d=n, seed=a.seed).random(n_lhs)
                pts = qmc.scale(sample, lo, hi)
                workers, per = parallel_plan(a, n_lhs)
                if workers > 1:
                    echo(f"[OPT] Aşama 1: Latin Hypercube keşfi ({n_lhs} nokta, {workers} eşzamanlı vaka x "
                         f"{per} çekirdek)")
                    jobs, keys = [], {}
                    for p in pts:
                        xq = quantize(p)
                        if xq in cache or xq in keys.values() or state["real"] >= budget:
                            continue
                        state["real"] += 1
                        state["calls"] += 1
                        k = state["real"]
                        tag = f"e{k:03d}"
                        keys[tag] = xq
                        jobs.append((tag, list(xq)))
                        echo(f"[OPT] kuyruk {tag}: keşif | parametreler = {list(xq)}")
                    n_done = {"n": 0}

                    def done_cb(tag, s, name):
                        n_done["n"] += 1
                        record(int(tag[1:]), keys[tag], s, name, shown=n_done["n"])

                    run_batch(a, base, jobs, lock, workers, per, on_done=done_cb)
                    log.sort(key=lambda e: e["eval"])
                else:
                    echo(f"[OPT] Aşama 1: Latin Hypercube keşfi ({n_lhs} nokta)")
                    for p in pts:
                        f(p)
            state["local"] = True
            valid = [e for e in log if e["status"] == "OK"]
            if valid:
                best0 = min(valid, key=lambda e: e["value"])
                x0 = np.array(best0["params"], float)
                state["best_hist"] = [best0["value"]]
            else:
                x0 = (np.array(lo) + np.array(hi)) / 2
            echo(f"\n[OPT] Aşama 2: yerel iyileştirme, başlangıç {[float(v) for v in x0]}")
            if n == 1:
                w = (hi[0] - lo[0]) / max(2, budget // 2)
                bl, bh = max(lo[0], x0[0] - w), min(hi[0], x0[0] + w)
                minimize_scalar(lambda x: f([x]), bounds=(bl, bh), method="bounded",
                                options={"xatol": steps[0], "maxiter": max(1, budget - state["real"]) * 3})
            else:
                minimize(f, x0, method="Powell", bounds=list(zip(lo, hi)),
                         options={"maxfev": 25 * budget, "xtol": 1e-3, "ftol": 1e-3})
        except _Stop as e:
            stop_reason = str(e)
        except KeyboardInterrupt:
            stop_reason = "kullanıcı durdurdu"

    valid = sorted((e for e in log if e["status"] == "OK"), key=lambda e: e["value"])
    echo("\n+-- OPTİMİZASYON ÖZETİ " + "-" * 48)
    echo(f"| bitiş: {stop_reason} | gerçek değerlendirme: {state['real']} | önbellek çağrısı: "
         f"{state['calls'] - state['real']}")
    for e in log:
        mark = " <== EN İYİ" if valid and e is valid[0] else ""
        val = "FAILED" if e["status"] != "OK" else f"{e['value']:.6g}"
        echo(f"| {e['eval']:3d} {e['phase']:7s} {str(e['params']):30s} {key} = {val}{mark}")
    out = C.runs_dir() / f"{base}_report.html"
    R.write_opt_report(out, base, log, key, lo, hi, a)
    if valid:
        top = [C.runs_dir() / e["case"] for e in valid[:6] if (C.runs_dir() / e["case"] / "summary.json").exists()]
        if len(top) >= 2:
            R.compare_cases(top, C.runs_dir() / f"{base}_comparison.html")
        b = valid[0]
        raw = f" (değer {b['raw']:.6g})" if b.get("raw") is not None and obj["sense"] != "min" else ""
        echo(f"| EN İYİ: {b['params']} -> {key} = {b['value']:.6g}{raw} | runs/{b['case']}/report.html")
    echo(f"| Rapor: runs/{out.name}")
    echo("+" + "-" * 70)
    return 0 if valid else 1


def _parse_bounds(a) -> tuple[list[float], list[float]] | None:
    lo = [float(x) for x in a.min.split(",")]
    hi = [float(x) for x in a.max.split(",")]
    if len(lo) != len(hi) or not 1 <= len(lo) <= 4 or any(h <= l for l, h in zip(lo, hi)):
        echo("[HATA] --min ve --max aynı sayida (1-4) olmalı ve her min < max olmalı.")
        return None
    return lo, hi


def cmd_pareto(a) -> int:
    """Çok amaçlı: Latin Hypercube (paralel) + Pareto cephesi + uzlaşma noktası."""
    from scipy.stats import qmc
    try:
        objs = D.parse_objectives(a.objectives, a.flow)
    except D.ObjectiveError as e:
        echo(f"[HATA] {e}")
        return 2
    b = _parse_bounds(a)
    if not b:
        return 2
    lo, hi = b
    base = C.safe_name(a.name or Path(a.script).stem + "_pareto")
    n_pts = max(2, a.evals)
    pts = qmc.scale(qmc.LatinHypercube(d=len(lo), seed=a.seed).random(n_pts), lo, hi)
    jobs = [(f"e{k:03d}", [round(float(v), 6) for v in p]) for k, p in enumerate(pts, 1)]
    workers, per = parallel_plan(a, len(jobs))
    echo(f"[PARETO] {len(jobs)} tasarım (LHS) | amaçlar: " + ", ".join(o["spec"] for o in objs) +
         f" | {workers} eşzamanlı vaka")
    log = []
    with C.RunLock(wait_s=a.wait) as lock:
        try:
            if workers > 1:
                res = run_batch(a, base, jobs, lock, workers, per,
                                on_done=lambda t, s, n: echo(f"[PARETO] {t}: {'OK' if s else 'FAILED'}"))
            else:
                res = {}
                for i, (tag, params) in enumerate(jobs, 1):
                    echo(f"\n[PARETO {i}/{len(jobs)}] parametreler = {params}")
                    res[tag] = _parametric_case(a, base, tag, params, lock, quiet=i > 1)
        except KeyboardInterrupt:
            echo("[PARETO] kullanıcı durdurdu")
            res = {}
    for tag, params in jobs:
        s, name = res.get(tag, (None, C.safe_name(f"{base}_{tag}")))
        sc = [D.score(s, o) for o in objs]
        ok = all(v[0] < PENALTY for v in sc)
        log.append({"eval": int(tag[1:]), "params": params, "score": [v[0] for v in sc],
                    "raw": [v[1] for v in sc], "status": "OK" if ok else "FAILED", "case": name})
    ok = [e for e in log if e["status"] == "OK"]
    front = D.pareto_front([e["score"] for e in ok])
    knee = D.knee_point([e["score"] for e in ok], front)
    for i in front:
        ok[i]["pareto"] = True
    if knee is not None:
        ok[knee]["knee"] = True
    out = D.write_pareto_report(C.runs_dir() / f"{base}_pareto.html", base, log, objs, front, knee, a)
    echo("\n+-- PARETO ÖZETİ " + "-" * 54)
    for e in log:
        vals = "  ".join(f"{o['spec']}={R.fmt(v, 5)}" for o, v in zip(objs, e["raw"]))
        mark = " <== UZLAŞMA" if e.get("knee") else " * Pareto" if e.get("pareto") else ""
        echo(f"| e{e['eval']:03d} {str(e['params']):24s} {vals if e['status'] == 'OK' else 'FAILED'}{mark}")
    echo(f"| Pareto cephesi: {len(front)}/{len(ok)} geçerli tasarım | Rapor: runs/{out.name}")
    echo("+" + "-" * 70)
    return 0 if ok else 1


def cmd_sens(a) -> int:
    """Hassasiyet (tornado): taban + her parametre için -/+ delta (tek seferde bir parametre)."""
    base_p = [float(x) for x in a.base.split(",")]
    names = [x.strip() for x in a.names.split(",")] if a.names else [f"p{i + 1}" for i in range(len(base_p))]
    if len(names) != len(base_p):
        echo("[HATA] --names sayısı --base ile aynı olmalı.")
        return 2
    obj = _objective(a)
    dl = a.delta / 100.0
    jobs = [("base", base_p)]
    for i in range(len(base_p)):
        for sgn, tag in ((-1, "lo"), (1, "hi")):
            p = list(base_p)
            p[i] = round(base_p[i] * (1 + sgn * dl) if base_p[i] else sgn * dl, 6)
            jobs.append((f"{tag}{i + 1}", p))
    base = C.safe_name(a.name or Path(a.script).stem + "_sens")
    workers, per = parallel_plan(a, len(jobs))
    echo(f"[SENS] {len(jobs)} vaka (taban + {len(base_p)} x 2) | ±%{a.delta:g} | amaç {obj['label']} | "
         f"{workers} eşzamanlı vaka")
    with C.RunLock(wait_s=a.wait) as lock:
        try:
            if workers > 1:
                res = run_batch(a, base, jobs, lock, workers, per,
                                on_done=lambda t, s, n: echo(f"[SENS] {t}: {'OK' if s else 'FAILED'}"))
            else:
                res = {}
                for i, (tag, params) in enumerate(jobs, 1):
                    echo(f"\n[SENS {i}/{len(jobs)}] {tag}: parametreler = {params}")
                    res[tag] = _parametric_case(a, base, tag, params, lock, quiet=i > 1)
        except KeyboardInterrupt:
            echo("[SENS] kullanıcı durdurdu")
            res = {}
    raw = {t: D.raw_value((res.get(t) or (None, ""))[0], obj["key"]) for t, _ in jobs}
    if raw["base"] is None:
        echo("[HATA] Taban vaka başarısız; hassasiyet hesaplanamadı.")
        return 1
    pm = dict(jobs)
    rows = D.tornado_rows(raw["base"], names, [raw[f"lo{i + 1}"] for i in range(len(names))],
                          [raw[f"hi{i + 1}"] for i in range(len(names))],
                          [pm[f"lo{i + 1}"][i] for i in range(len(names))], [pm[f"hi{i + 1}"][i] for i in range(len(names))])
    obj_raw = {**obj, "label": D.LABELS.get(obj["key"], obj["key"])}
    out = D.write_tornado_report(C.runs_dir() / f"{base}_tornado.html", base, obj_raw, base_p, raw["base"], rows,
                                 a.delta, a)
    echo("\n+-- HASSASİYET ÖZETİ (tornado) " + "-" * 40)
    echo(f"| taban {base_p} -> {obj_raw['label']} = {raw['base']:.6g}")
    for r in rows:
        echo(f"| {r['name']:12s} -%{a.delta:g}: {R.fmt(r['lo'], 5):>10s} | +%{a.delta:g}: {R.fmt(r['hi'], 5):>10s} | "
             f"salınım {R.fmt(r['swing'], 4)} (%{R.fmt(r['swing_pct'], 3)})")
    echo(f"| Rapor: runs/{out.name}")
    echo("+" + "-" * 70)
    return 0


def cmd_sweep(a) -> int:
    raw = a.values.strip()
    sets = [[float(v) for v in s.split(",") if v.strip()] for s in raw.split(";")] if ";" in raw \
        else [[float(v)] for v in raw.split(",") if v.strip()]
    base = C.safe_name(a.name or Path(a.script).stem + "_sweep")
    done = []
    tags = [f"s{i:02d}_" + "_".join(f"{p:g}" for p in params) for i, params in enumerate(sets, 1)]
    workers, per = parallel_plan(a, len(sets))
    with C.RunLock(wait_s=a.wait) as lock:
        if workers > 1:
            echo(f"[SWEEP] {len(sets)} set, {workers} eşzamanlı vaka x {per} çekirdek")
            finished = {"n": 0}

            def on_done(tag, s, name):
                finished["n"] += 1
                echo(f"[SWEEP {finished['n']}/{len(sets)}] {tag}: {'OK' if s else 'FAILED'}")

            try:
                res = run_batch(a, base, list(zip(tags, sets)), lock, workers, per, on_done=on_done)
            except KeyboardInterrupt:
                echo("[SWEEP] kullanıcı durdurdu")
                res = {}
            done = [C.runs_dir() / res[t][1] for t in tags if t in res and res[t][0]]
        else:
            for i, (tag, params) in enumerate(zip(tags, sets), 1):
                echo(f"\n[SWEEP {i}/{len(sets)}] parametreler = {params}")
                try:
                    s, name = _parametric_case(a, base, tag, params, lock, quiet=i > 1)
                except KeyboardInterrupt:
                    echo("[SWEEP] kullanıcı durdurdu")
                    break
                if s:
                    done.append(C.runs_dir() / name)
    echo("\n+-- TARAMA ÖZETİ " + "-" * 54)
    key = "cd" if a.flow == "external" else "delta_p_total_pa"
    for d in done:
        s = json.loads((d / "summary.json").read_text(encoding="utf-8"))
        echo(f"| {s['settings']['param_value']:>20s} -> {key} = {R.fmt(s['metrics'].get(key), 5)}")
    if len(done) >= 2:
        out = R.compare_cases(done, C.runs_dir() / f"{base}_comparison.html")
        echo(f"| Kıyaslama: runs/{out.name}")
    echo(f"| Başarılı: {len(done)}/{len(sets)}")
    echo("+" + "-" * 70)
    return 0 if done else 1


# =============================================================================
# toplu vaka (CSV)
# =============================================================================
TRUE_SET = {"1", "true", "evet", "yes", "on", "x"}


def batch_rows(path: Path) -> list[dict]:
    """CSV (virgül veya noktalı virgül ayraçlı, # yorum satırı). Sütunlar: name, source + CLI seçenek adları."""
    import csv
    text = path.read_text(encoding="utf-8-sig")
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        return []
    delim = ";" if lines[0].count(";") > lines[0].count(",") else ","
    rows = []
    for r in csv.DictReader(lines, delimiter=delim):
        rows.append({(k or "").strip().lstrip("-").replace("-", "_").lower(): (v or "").strip() for k, v in r.items()})
    return rows


def batch_argv(row: dict, csv_dir: Path, store_true: set[str]) -> tuple[str, list[str]]:
    src = row.get("source") or row.get("file") or row.get("dosya") or ""
    if not src:
        raise ValueError("'source' sütunu boş")
    sp = Path(src)
    if not sp.is_absolute() and not (ROOT / sp).exists() and (csv_dir / sp).exists():
        src = str(csv_dir / sp)
    name = row.get("name") or row.get("ad") or Path(src).stem
    argv = ["run", src, f"--name={C.safe_name(name)}"]
    for k, v in row.items():
        if k in ("source", "file", "dosya", "name", "ad", "") or v == "":
            continue
        opt = "--" + k.replace("_", "-")
        if k in store_true:
            if v.lower() in TRUE_SET:
                argv.append(opt)
        else:
            argv.append(f"{opt}={v}")
    return name, argv


def cmd_batch(a) -> int:
    """CSV'deki her satır bir 'run' vakası; paralel çözülür, toplu tablo + kıyaslama + Excel üretilir."""
    path = Path(a.csv)
    if not path.exists():
        echo(R.error_digest(CFDError("PREFLIGHT", f"CSV bulunamadı: {path}", code="NO_INPUT",
                                     hint="Örnek: docs/ornek_vakalar.csv"), path.name))
        return 1
    rows = batch_rows(path)
    if not rows:
        echo("[HATA] CSV'de vaka satırı yok.")
        return 2
    parser = build_parser()
    run_p = _subparser(parser, "run")
    store_true = {x.dest for x in run_p._actions if isinstance(x, argparse._StoreTrueAction)}
    jobs = []
    for i, row in enumerate(rows, 1):
        try:
            name, argv = batch_argv(row, path.parent, store_true)
            if a.force and "--force" not in argv:
                argv.append("--force")
            ns = parse_with_preset(argv)
            cfg = make_cfg(ns, ns.source, ns.name, "batch", keep_mesh=a.keep_mesh)
            jobs.append((name, cfg, None))
        except (ValueError, CFDError, SystemExit) as e:
            msg = e.reason if isinstance(e, CFDError) else ("geçersiz seçenek (yukarıdaki argparse iletisine bakın)"
                                                            if isinstance(e, SystemExit) else str(e))
            echo(f"[BATCH] satır {i}: atlandı -> {msg}")
            jobs.append((row.get("name") or f"satir{i}", None, msg))
    base = C.safe_name(a.name or path.stem)
    qual = "fine" if any(c and c.quality == "fine" for _, c, _ in jobs) else \
        "medium" if any(c and c.quality == "medium" for _, c, _ in jobs) else "fast"
    runnable = [(n, c) for n, c, _ in jobs if c]
    workers, per = parallel_plan(argparse.Namespace(quality=qual, parallel=a.parallel, cores=a.cores), len(runnable))
    echo(f"[BATCH] {len(runnable)}/{len(jobs)} vaka çözülecek | {workers} eşzamanlı" +
         (f" x {per} çekirdek" if per else ""))
    results: dict[str, dict | None] = {}
    with C.RunLock(wait_s=a.wait) as lock:
        def work(i, nm, cfg):
            _TL.prefix = f"[{nm}] " if workers > 1 else ""
            if per:
                cfg.cores = per
            try:
                if STOP_EVENT.is_set():
                    return None
                return run_one(cfg, lock, quiet_box=workers > 1 and i > 0)
            finally:
                _TL.prefix = ""
        try:
            if workers > 1:
                with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="cfdbatch") as ex:
                    futs = {ex.submit(work, i, n, c): n for i, (n, c) in enumerate(runnable)}
                    for k, fu in enumerate(as_completed(futs), 1):
                        n = futs[fu]
                        try:
                            results[n] = fu.result()
                        except Exception as e:  # noqa: BLE001
                            echo(f"[WARN] {n}: {type(e).__name__}: {e}")
                            results[n] = None
                        echo(f"[BATCH {k}/{len(runnable)}] {n}: {'OK' if results[n] else 'FAILED'}")
            else:
                for k, (n, c) in enumerate(runnable, 1):
                    echo(f"\n[BATCH {k}/{len(runnable)}] {n}")
                    results[n] = work(0, n, c)
        except KeyboardInterrupt:
            STOP_EVENT.set()
            kill_all_active()
            echo("[BATCH] kullanıcı durdurdu")
    cols = ["vaka", "durum", "akış", "model", "sınır koşulu", "dP_total [Pa]", "dP_static [Pa]", "Q [L/dk]",
            "Cd", "Fd [N]", "m [kg/s]", "T_çıkış [K]", "Q_duvar [W]", "max Ma", "tork [N m]", "hücre", "güven",
            "uyarılar"]
    table = [cols]
    ok_dirs = []
    for n, c, err in jobs:
        s = results.get(n) if c else None
        if not s:
            table.append([n, "ATLANDI: " + err if err else "BAŞARISIZ"] + [None] * (len(cols) - 2))
            continue
        m, st = s["metrics"], s["settings"]
        ok_dirs.append(C.runs_dir() / s["case_name"])
        label = n if s["case_name"] == C.safe_name(n) else f"{n} (önbellek: {s['case_name']})"
        table.append([label, "OK", st["flow"], st.get("model"), st.get("bc_detail"),
                      m.get("delta_p_total_pa"), m.get("delta_p_static_pa"), m.get("flow_lpm"), m.get("cd"),
                      m.get("fd_n"), m.get("mass_flow_kgs"), m.get("t_out_k"), m.get("heat_w"), m.get("mach_max"),
                      m.get("torque_nm"), m.get("mesh_cells"), (s.get("confidence") or {}).get("score"),
                      " | ".join(w.split(":")[0] for w in s["warnings"])])
    import csv as _csv
    out_csv = C.runs_dir() / f"{base}_batch.csv"
    with open(out_csv, "w", newline="", encoding="utf-8-sig") as f:
        _csv.writer(f, delimiter=";").writerows([[("" if v is None else v) for v in r] for r in table])
    from core import export as EX
    out_x = EX.write_xlsx(C.runs_dir() / f"{base}_batch.xlsx", {"Toplu vakalar": table})
    echo("\n+-- TOPLU VAKA ÖZETİ " + "-" * 50)
    for r in table[1:]:
        key = r[8] if r[2] == "external" else r[5]
        echo(f"| {str(r[0])[:28]:28s} {str(r[1])[:22]:22s} {('Cd' if r[2] == 'external' else 'dP') if r[1] == 'OK' else '':2s} "
             f"{R.fmt(key, 5) if r[1] == 'OK' else '':>10s}  güven {R.fmt(r[16]) if r[1] == 'OK' else '-'}")
    if len(ok_dirs) >= 2:
        out = R.compare_cases(ok_dirs, C.runs_dir() / f"{base}_comparison.html")
        echo(f"| Kıyaslama: runs/{out.name}")
    echo(f"| Tablo: runs/{out_csv.name} | Excel: runs/{out_x.name}")
    echo(f"| Başarılı: {len(ok_dirs)}/{len(jobs)}")
    echo("+" + "-" * 70)
    return 0 if len(ok_dirs) == len(jobs) else 1


def _case_dir(target: str) -> Path:
    p = Path(target)
    return p if (p / "summary.json").exists() else C.runs_dir() / C.safe_name(p.name)


def cmd_export(a) -> int:
    """Vaka -> PDF / Excel; --results: tüm results.csv -> Excel."""
    from core import export as EX
    if not (a.pdf or a.xlsx):
        a.pdf = a.xlsx = True
    done = []
    try:
        if a.results:
            rows = R.read_results()
            out = Path(a.out) if a.out else C.runs_dir() / "results.xlsx"
            done.append(EX.write_xlsx(out, EX.results_sheets(rows, R.CSV_COLUMNS)))
        for t in a.cases:
            d = _case_dir(t)
            sp = d / "summary.json"
            if not sp.exists():
                raise CFDError("EXPORT", f"summary.json yok: {d}", code="NO_SUMMARY",
                               hint="runs/ altındaki vaka adını verin veya önce 'run' çalıştırın.")
            s = json.loads(sp.read_text(encoding="utf-8"))
            if a.pdf:
                done.append(EX.write_pdf(d / f"{s['case_name']}.pdf", s))
            if a.xlsx:
                done.append(EX.write_xlsx(d / f"{s['case_name']}.xlsx", EX.case_sheets(s)))
    except CFDError as err:
        echo(R.error_digest(err, ",".join(a.cases) or "results"))
        return 1
    if not done:
        echo("[HATA] Vaka adı veya --results verin.")
        return 2
    for f in done:
        echo(f"[OK] {f.resolve().relative_to(ROOT) if f.resolve().is_relative_to(ROOT) else f}")
    return 0


def cmd_presets(a) -> int:
    echo(PS.listing())
    return 0


def cmd_compare(a) -> int:
    dirs = []
    for c in a.cases:
        p = Path(c)
        d = p if (p / "summary.json").exists() else C.runs_dir() / C.safe_name(p.name)
        dirs.append(d)
    try:
        out = R.compare_cases(dirs, Path(a.out) if a.out else C.runs_dir() / "comparison_report.html")
    except CFDError as err:
        echo(R.error_digest(err, ",".join(a.cases)))
        return 1
    echo(f"[OK] Kıyaslama raporu: {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")
    return 0


def cmd_clean(a) -> int:
    holder = C.RunLock().holder()
    removed = C.sweep_orphans(all_dirs=True) if holder is None else C.sweep_orphans()
    echo(f"[CLEAN] /tmp çalışma kalıntıları: {len(removed)} klasör silindi"
         + (" (aktif analiz korundu)" if holder else ""))
    if a.temp_only:
        return 0
    runs = C.runs_dir()
    freed, purged, light = 0, 0, 0
    now = time.time()
    for d in sorted(p for p in runs.iterdir() if p.is_dir()):
        if d.name in C.active_cases(holder):
            continue
        if a.purge_failed and not (d / "report.html").exists():
            freed += _du(d)
            shutil.rmtree(d, ignore_errors=True)
            purged += 1
            continue
        if a.purge_failed and (d / "error.json").exists():
            # klasörde önceki başarılı rapor var: yalnızca hata kalıntılarını sil
            (d / "error.json").unlink()
            purged += 1
        age_days = (now - d.stat().st_mtime) / 86400
        if age_days >= a.days:
            for heavy in ("case", "logs"):
                if (d / heavy).exists():
                    freed += _du(d / heavy)
                    shutil.rmtree(d / heavy, ignore_errors=True)
                    light += 1
    gen = ROOT / "geometries" / "_gen"
    if gen.exists() and not a.purge_failed:
        for g in gen.rglob("*.step"):
            if (now - g.stat().st_mtime) / 86400 >= a.days:
                freed += g.stat().st_size
                g.unlink()
    echo(f"[CLEAN] başarısız vaka silindi: {purged} | {a.days}+ günlük ağır klasör temizlendi: {light} | "
         f"kazanılan alan: {freed / 1e6:.1f} MB (report.html ve summary.json korundu)")
    return 0


def cmd_export3d(a) -> int:
    """Etkileşimli 3B sahneyi tek dosya, çevrimdışı HTML olarak yazar (paylaşım için)."""
    from core.view3d import export_html
    p = Path(a.target)
    if p.suffix == ".npz":
        npz = p
    else:
        d = p if p.is_dir() else C.runs_dir() / C.safe_name(p.name)
        npz = d / "view3d.npz"
    if not npz.exists():
        echo(R.error_digest(CFDError("EXPORT", f"3B veri yok: {npz}", code="NO_VIEW3D",
                                     hint="Vakayı bu sürümle yeniden çözün (--force) veya .npz yolu verin."), str(a.target)))
        return 1
    import numpy as np
    with np.load(str(npz)) as d:
        is_preview = "lab" in d.files
    fields = ["geo"] if is_preview else (["U", "p"] if a.field == "all" else [a.field])
    for fld in fields:
        out = Path(a.out) if a.out and len(fields) == 1 else npz.with_name(f"{npz.stem}_{fld}.html")
        export_html(npz, out, field="U" if fld == "geo" else fld)
        shown = out.resolve().relative_to(ROOT) if out.resolve().is_relative_to(ROOT) else out
        echo(f"[OK] 3B HTML (çevrimdışı): {shown}")
    return 0


def cmd_validate(a) -> int:
    """Doğrulama paketi: analitik/deneysel referanslara karşı sapma raporu (runs/validation_report.html)."""
    from core import validation as V
    allc = V.cases()
    if a.cases:
        want = [c.strip() for c in a.cases.split(",") if c.strip()]
        bad = [w for w in want if w not in {c["name"] for c in allc}]
        if bad:
            echo(f"[HATA] Bilinmeyen vaka: {', '.join(bad)}. Mevcut: {', '.join(c['name'] for c in allc)}")
            return 2
        sel = [c for c in allc if c["name"] in want]
        suite = "seçili"
    else:
        sel = [c for c in allc if c["quick"]] if a.quick else allc
        suite = "hızlı" if a.quick else "tam"
    echo(f"[VALIDATE] {len(sel)} vaka ({suite} paket): " + ", ".join(c["name"] for c in sel))
    V.ensure_geometries()
    rows, meta = [], {"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "suite": suite, "cases": {}}
    with C.RunLock(wait_s=a.wait) as lock:
        for i, c in enumerate(sel, 1):
            echo(f"\n[VALIDATE {i}/{len(sel)}] {c['name']}")
            kw = dict(c["cfg"])
            mach = kw.pop("mach", None)
            if mach:
                tmp = C.RunConfig(source="", fluid=kw.get("fluid", "air"), model="compressible")
                kw["vel"] = mach * PH.gas_props(tmp)["c"]
            if a.quality:
                kw["quality"] = a.quality
            if a.cores:
                kw["cores"] = a.cores
            cfg = C.RunConfig(name=f"val_{c['name']}", force=a.force, **kw)
            t0 = time.time()
            try:
                s = run_one(cfg, lock, quiet_box=False)
            except KeyboardInterrupt:
                echo("[VALIDATE] kullanıcı durdurdu")
                break
            d = C.runs_dir() / cfg.name
            r = c["eval"](s, d if s else None)
            rows += r
            meta["cases"][c["name"]] = {"status": "OK" if s else "FAILED", "seconds": time.time() - t0,
                                        "cells": (s or {}).get("metrics", {}).get("mesh_cells"),
                                        "case_dir": f"runs/{cfg.name}" if s else None}
            for row in r:
                dev = "-" if row["dev_pct"] is None else f"{row['dev_pct']:+.2f}%"
                echo(f"  [{row['status']}] {row['metric']}: CFD {R.fmt(row['cfd'], 4)} | ref {R.fmt(row['ref'], 4)} "
                     f"| sapma {dev} (tol ±{row['tol_pct']:g}%)")
    out = V.write_report(C.runs_dir() / "validation_report.html", rows, meta)
    n_pass = sum(r["status"] == "PASS" for r in rows)
    echo("\n+-- DOĞRULAMA ÖZETİ " + "-" * 51)
    for row in rows:
        dev = "-" if row["dev_pct"] is None else f"{row['dev_pct']:+.2f}%"
        echo(f"| {row['status']:4s} {row['case']:15s} {row['metric'][:38]:38s} {dev:>9s}")
    echo(f"| {n_pass}/{len(rows)} ölçüt geçti | Rapor: runs/{out.name}")
    echo("+" + "-" * 70)
    return 0 if rows and n_pass == len(rows) else 1


# =============================================================================
# ask: asistan (Türkçe anlatım -> eksik bilgi soruları -> gerekçeli ayarlar)
# =============================================================================
def _ask_value(q: dict, raw: str):
    """Komut satırı / klavye cevabını soru türüne göre (değer, birim) yapar."""
    raw = raw.strip()
    kind = q["kind"]
    if kind == "choice":
        keys = [k for k, _ in q["options"]]
        if raw.isdigit() and 1 <= int(raw) <= len(keys):
            return keys[int(raw) - 1], None
        if raw in keys:
            return raw, None
        raise ValueError(f"seçenekler: {', '.join(keys)}")
    if kind == "number":
        return float(raw.replace(",", ".")), None
    toks = raw.replace(",", " ").split()
    if kind == "dir_temp":
        d = next(t for t in toks if t in AS.DIRS)
        num = float(next(t for t in toks if t not in AS.DIRS and t.upper() not in ("C", "K")))
        unit = "K" if any(t.upper() == "K" for t in toks) else "C"
        return (d, num), unit
    num = float(toks[0])
    units = [u for u, _ in q["units"]]
    unit = toks[1] if len(toks) > 1 else q.get("unit_default")
    match = {u.lower(): u for u in units}
    if unit and unit.lower() in match:
        return num, match[unit.lower()]
    raise ValueError(f"birimler: {', '.join(units)}")


def cmd_ask(a) -> int:
    text = " ".join(a.text)
    st = AS.new_state()
    st = AS.add_message(st, text)
    src = a.geometry
    if src:
        try:
            from core.cad import probe_geometry
            st = AS.set_probe(st, src, probe_geometry(src))
        except CFDError as e:
            st = AS.set_probe(st, src, None)
            echo(f"[UYARI] Geometri incelenemedi: {e.reason}")
    for item in a.answer:
        qid, _, val = item.partition("=")
        q = next((x for x in AS.questions(st) if x["id"] == qid.strip()), None)
        if q is None:
            echo(f"[UYARI] '{qid}' şu an sorulan bir bilgi değil; atlandı.")
            continue
        if val.strip() in ("?", "bilmiyorum"):
            st = AS.answer_unknown(st, q["id"])
            continue
        v, u = _ask_value(q, val)
        st = AS.answer(st, q["id"], v, u)
    echo("ASİSTAN · anladıklarım")
    for name, val, srcl in AS.understood(st):
        echo(f"  {name:<22} {val}   [{srcl}]")
    for n in st["notes"]:
        echo(f"  NOT: {n.split(': ', 1)[-1]}")
    interactive = sys.stdin.isatty() and not a.yes
    guard = 0
    while AS.questions(st) and guard < 30:
        guard += 1
        q = AS.questions(st)[0]
        if not interactive:
            if a.yes:
                st = AS.answer_unknown(st, q["id"])
                echo(f"  [varsayıldı] {q['text']} -> {q['default_label']}")
                continue
            echo("\nEksik bilgi var; şu sorular cevaplanmalı (--answer id=değer, bilmiyorsanız id=? veya --yes):")
            for x in AS.questions(st):
                opts = ", ".join(k for k, _ in x["options"]) or ", ".join(u for u, _ in x["units"])
                echo(f"  {x['id']:<12} {x['text']}" + (f"  [{opts}]" if opts else "")
                     + f"  (bilmiyorum -> {x['default_label']})")
            return 2
        echo(f"\n? {q['text']}" + (f"\n  ({q['why']})" if q["why"] else ""))
        for i, (k, lbl) in enumerate(q["options"], 1):
            echo(f"   {i}) {lbl}")
        if q["units"]:
            echo("   birimler: " + ", ".join(u for u, _ in q["units"]))
        raw = input(f"  cevap (boş = bilmiyorum -> {q['default_label']}): ").strip()
        if not raw:
            st = AS.answer_unknown(st, q["id"])
            continue
        try:
            v, u = _ask_value(q, raw)
            st = AS.answer(st, q["id"], v, u)
        except (ValueError, StopIteration) as e:
            echo(f"  anlaşılamadı ({e}); tekrar deneyin.")
    if not src:
        echo("\nGeometri verilmedi: -g geometries/<dosya>.step ekleyin.")
        return 2
    prop = AS.decide(st)
    s = prop["settings"]
    if a.name:
        s["name"] = a.name
    echo("\nASİSTAN · kararlar ve gerekçeleri")
    for r in prop["reasons"]:
        echo(f"  • {r}")
    for x in prop["assumptions"]:
        echo(f"  ~ varsayıldı: {x}")
    est = prop["estimates"]
    echo(f"  Tahmini süre ~{est.get('minutes', '?')} dk (Re ≈ {AS._th(est['Re'])}, Ma ≈ {est['Ma']:.3f})")
    run_args = ["run", src, *AS.to_args(s), "--name", s["name"]]
    echo("\nEşdeğer komut:\n  python cfd_tool.py " + " ".join(f'"{x}"' if (" " in x or ";" in x) else x
                                                         for x in run_args))
    if a.run or a.dry_run:
        return main(run_args + (["--dry-run"] if a.dry_run and not a.run else []))
    return 0


def _du(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


# =============================================================================
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="cfd_tool", description="CFD_ENGINE - yerel sanal rüzgâr tüneli ve akış test masası")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ask", help="Asistan: Türkçe anlatımdan analiz kur (eksik bilgiyi sorar, modeli gerekçeyle seçer)")
    p.add_argument("text", nargs="+", help='Serbest Türkçe metin: "borudan 30 L/dk su geçiyor, basınç kaybı?"')
    p.add_argument("-g", "--geometry", help="Geometri dosyası (.step/.stl veya STL klasörü)")
    p.add_argument("-a", "--answer", action="append", default=[],
                   help="Soru cevabı: id=değer (ör. inflow=\"30 lpm\", fluid=water, hot_wall=\"-x 40 C\"); ? = bilmiyorum")
    p.add_argument("--yes", action="store_true", help="Cevaplanmayan sorularda varsayılanı kullan (varsayıldı olarak)")
    p.add_argument("--dry-run", action="store_true", help="Ayarları kurup ön kontrolü çalıştır")
    p.add_argument("--run", action="store_true", help="Ayarları kurup analizi başlat")
    p.add_argument("--name", help="Vaka adı (varsayılan: <dosya>_asistan)")

    p = sub.add_parser("run", help="Tekli analiz")
    p.add_argument("source", help=".step/.stl dosyası veya inlet/outlet/wall STL klasörü")
    add_physics_args(p, "medium")
    p.add_argument("--name", help="Vaka adı (varsayılan: dosya adı)")
    p.add_argument("--dry-run", action="store_true", help="Yalnızca ön uçuş doğrulaması (PREFLIGHT)")
    p.add_argument("--preview-out", help="Ön uçuş + 3B önizleme verisini (.npz) bu dosyaya yaz (--dry-run içerir)")
    p.add_argument("--mesh-study", action="store_true",
                   help="Ağ bağımsızlığı: 3 ağ (hücre x1.96/1.4/1.0) + GCI raporu (runs/<vaka>_mesh_study.html)")
    p.add_argument("--metric", help="Ağ çalışmasında izlenecek metrik (varsayılan: iç dP_total, dış cd; "
                                    "ör. mass_flow_kgs, t_out_k, torque_nm, strouhal)")

    for nm, hlp in (("opt", "Gürültü korumalı hibrit optimizasyon"), ("sweep", "Parametre taraması")):
        p = sub.add_parser(nm, help=hlp)
        p.add_argument("--script", required=True, help="build_geometry(*params) -> str içeren betik")
        if nm == "opt":
            p.add_argument("--min", required=True, help="Alt sınır(lar): a1 veya a1,a2")
            p.add_argument("--max", required=True, help="Üst sınır(lar): u1 veya u1,u2")
            p.add_argument("--step", default="auto", help="Kuantizasyon adımı (auto: aralık %%1, en az 0.05)")
            p.add_argument("--evals", type=int, default=12, help="Gerçek CFD değerlendirme bütçesi")
            p.add_argument("--seed", type=int, default=0)
            p.add_argument("--objective", help="Amaç: dp | cd | q:max | t_out:target=320 | share:outlet_1:target=50 "
                                               "(target = ters tasarım: hedef değere ulaşan geometri)")
            p.add_argument("--objectives", help="Çok amaçlı (Pareto): 'dp:min,q:max' -> LHS + Pareto cephesi raporu")
        else:
            p.add_argument("--values", required=True, help='"v1,v2,v3" (tek parametre) veya "10,5;20,10" (çoklu)')
        add_physics_args(p, "fast")
        p.add_argument("--parallel", default="auto",
                       help="Eşzamanlı vaka sayısı (auto: çekirdek ve belleğe göre; 1: sıralı)")
        p.add_argument("--name", help="Seri adı")
        p.add_argument("--keep-mesh", action="store_true", help="Ağ ve zaman klasörlerini sakla")

    p = sub.add_parser("sens", help="Hassasiyet analizi (tornado): her parametre ±delta")
    p.add_argument("--script", required=True, help="build_geometry(*params) -> str içeren betik")
    p.add_argument("--base", required=True, help="Taban parametreler: 30,20")
    p.add_argument("--delta", type=float, default=10.0, help="Değişim yüzdesi (varsayılan ±%%10)")
    p.add_argument("--names", help="Parametre adları: aci,yaricap")
    p.add_argument("--objective", help="İzlenen metrik (opt ile aynı sözdizimi; varsayılan dP_total / Cd)")
    add_physics_args(p, "fast")
    p.add_argument("--parallel", default="auto")
    p.add_argument("--name", help="Seri adı")
    p.add_argument("--keep-mesh", action="store_true")

    p = sub.add_parser("batch", help="Toplu vaka: CSV'deki her satır bir analiz (paralel) + toplu tablo/Excel")
    p.add_argument("csv", help="Vaka dosyası: name,source,vel,flow_rate,model,... (CLI seçenek adları sütun olur)")
    p.add_argument("--parallel", default="auto", help="Eşzamanlı vaka sayısı (auto | sayı | 1)")
    p.add_argument("--cores", default="auto", help="Vaka başına çekirdek (auto: paylaştırılır)")
    p.add_argument("--name", help="Toplu iş adı (varsayılan: CSV adı)")
    p.add_argument("--keep-mesh", action="store_true")
    p.add_argument("--force", action="store_true", help="Önbelleği yok say")
    p.add_argument("--wait", type=float, default=0.0)

    p = sub.add_parser("export", help="Vaka raporunu PDF / Excel'e aktar (veya --results: tüm sonuç tablosu)")
    p.add_argument("cases", nargs="*", help="runs/ altındaki vaka adları")
    p.add_argument("--pdf", action="store_true", help="PDF (özet + grafik + kesit sayfaları)")
    p.add_argument("--xlsx", action="store_true", help="Excel (özet, ayarlar, ağızlar, uyarılar, geçmiş)")
    p.add_argument("--results", action="store_true", help="results.csv -> runs/results.xlsx")
    p.add_argument("--out", help="--results için çıktı yolu")

    sub.add_parser("presets", help="Hazır ayarları listele (--preset)")

    p = sub.add_parser("compare", help="Tasarım kıyaslama")
    p.add_argument("cases", nargs="+", help="runs/ altındaki vaka adları veya klasörleri")
    p.add_argument("--out", help="Çıktı HTML (varsayılan runs/comparison_report.html)")

    p = sub.add_parser("export3d", help="Etkileşimli 3B sahneyi çevrimdışı HTML'e aktar")
    p.add_argument("target", help="runs/ altındaki vaka adı/klasörü veya .npz (sonuç ya da önizleme)")
    p.add_argument("--field", choices=["U", "p", "all"], default="all", help="Renk alanı")
    p.add_argument("--out", help="Çıktı HTML (tek alan için)")

    p = sub.add_parser("validate", help="Doğrulama paketi (analitik/deneysel referans sapma raporu)")
    p.add_argument("--quick", action="store_true", help="Hızlı paket: laminer boru, debi/basınç BC, ısı dengesi (~3 dk)")
    p.add_argument("--cases", help="Seçili vakalar (virgüllü): pipe_laminar,bc_flow_rate,bc_pressure,heat_balance,"
                                   "pipe_turbulent,sphere_cd,cone_mach2,cylinder_re100,rotating_sphere")
    p.add_argument("--quality", choices=list(C.QUALITY), help="Tüm vakalarda ağ kalitesini ez")
    p.add_argument("--cores", help="Çekirdek sayısı (varsayılan auto)")
    p.add_argument("--force", action="store_true", help="Önbelleği yok say")
    p.add_argument("--wait", type=float, default=0.0)

    p = sub.add_parser("clean", help="Disk ve önbellek temizliği")
    p.add_argument("--days", type=float, default=7, help="Bu günden eski vakaların ağır klasörlerini sil")
    p.add_argument("--temp-only", action="store_true", help="Yalnızca /tmp kalıntıları")
    p.add_argument("--purge-failed", action="store_true", help="Başarısız vaka klasörlerini tamamen sil")
    return ap


DIR_OPTS = ("--inlet-dir", "--outlet-dir", "--flow-dir", "--min", "--max", "--values", "--base", "--gravity",
            "--wall-t", "--rot-axis", "--vof")


def normalize_argv(argv: list[str]) -> list[str]:
    """'--inlet-dir -x' veya '--min -5,2' gibi eksiyle başlayan değerleri '--opt=-x' biçimine çevirir."""
    out, i = [], 0
    while i < len(argv):
        tok = argv[i]
        if tok in DIR_OPTS and i + 1 < len(argv) and argv[i + 1].startswith("-") and argv[i + 1] not in DIR_OPTS \
                and not argv[i + 1].startswith("--"):
            out.append(f"{tok}={argv[i + 1]}")
            i += 2
            continue
        out.append(tok)
        i += 1
    return out


def _subparser(ap: argparse.ArgumentParser, name: str) -> argparse.ArgumentParser:
    for act in ap._actions:
        if isinstance(act, argparse._SubParsersAction):
            return act.choices[name]
    raise KeyError(name)


def parse_with_preset(argv: list[str]) -> argparse.Namespace:
    """--preset varsa ilgili alt komutun varsayılanlarını önce değiştirir; açık bayraklar yine kazanır."""
    argv = normalize_argv(list(argv))
    ap = build_parser()
    pre = None
    for i, tok in enumerate(argv):
        if tok == "--preset" and i + 1 < len(argv):
            pre = argv[i + 1]
        elif tok.startswith("--preset="):
            pre = tok.split("=", 1)[1]
    if pre in PS.PRESETS and argv and argv[0] in ("run", "opt", "sweep", "sens"):
        PS.apply(_subparser(ap, argv[0]), pre)
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_with_preset(list(sys.argv[1:] if argv is None else argv))
    install_signal_handlers()
    os.chdir(ROOT)
    C.ensure_openfoam_env()
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    if R.merge_pending() > 0:
        echo("[INFO] results_pending.csv kayıtları results.csv ile birleştirildi.")
    if args.cmd != "clean":
        C.sweep_orphans()
    try:
        return {"ask": cmd_ask, "run": cmd_run, "opt": cmd_opt, "sweep": cmd_sweep, "compare": cmd_compare, "batch": cmd_batch, "sens": cmd_sens,
                "export": cmd_export, "presets": cmd_presets, "export3d": cmd_export3d, "clean": cmd_clean,
                "validate": cmd_validate}[args.cmd](args)
    except CFDError as err:
        echo(R.error_digest(err, getattr(args, "name", None) or "-"))
        return 1
    except KeyboardInterrupt:
        kill_all_active()
        echo("[ABORT] Durduruldu; alt süreçler temizlendi.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
