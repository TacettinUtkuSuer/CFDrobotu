#!/usr/bin/env python3
"""CFD_ENGINE ana CLI: run | opt | sweep | compare | export3d | clean

Ornekler:
  python cfd_tool.py run geometries/test_pipe_internal.step --vel 2
  python cfd_tool.py run geometries/test_manifold_2outlet.step --vel 2 --inlet-dir -x --outlet-dir +y,-y
  python cfd_tool.py run geometries/test_body_external.step --vel 10 --flow external
  python cfd_tool.py opt --script geometries/parametric_elbow.py --min 15,16 --max 60,24 --vel 2 --evals 12
  python cfd_tool.py sweep --script geometries/parametric_elbow.py --values "20,20;40,20" --vel 2
  python cfd_tool.py run geometries/test_manifold_hollow.step --vel 2 --inlet-dir -x --outlet-dir +y,-y
  python cfd_tool.py run geometries/test_pipe_internal.step --vel 2 --preview-out runs/_ui/onizleme.npz
  python cfd_tool.py export3d test_pipe_internal
  python cfd_tool.py compare pipe_a pipe_b
  python cfd_tool.py clean --days 7
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import ROOT, RUNS_DIR, WORK_ROOT, CFDError, install_signal_handlers, kill_all_active  # noqa: E402
from core import cfd as C  # noqa: E402
from core import report as R  # noqa: E402

PENALTY = 1e12


def echo(msg: str = "") -> None:
    print(msg, flush=True)


# =============================================================================
# ortak arguman tanimlari
# =============================================================================
def add_physics_args(p: argparse.ArgumentParser, quality_default: str) -> None:
    p.add_argument("--vel", type=float, required=True, help="Giris / serbest akis hizi [m/s]")
    p.add_argument("--flow", choices=["internal", "external"], default="internal",
                   help="internal: STEP akiskan hacmidir | external: STEP kati cisimdir (ruzgar tuneli)")
    p.add_argument("--flow-dir", default="+x", help="Dis akis yonu (+x,-x,+y,-y,+z,-z)")
    p.add_argument("--fluid", choices=["air", "water"], default="air")
    p.add_argument("--rho", type=float, help="Yogunluk [kg/m3] (akiskan varsayilanini ezer)")
    p.add_argument("--nu", type=float, help="Kinematik viskozite [m2/s]")
    p.add_argument("--scale", type=float, default=0.001, help="Geometri -> metre carpani (mm: 0.001)")
    p.add_argument("--force-scale", action="store_true", help="Birim sigortasini (1 mm - 50 m) atla")
    p.add_argument("--quality", choices=list(C.QUALITY), default=quality_default)
    p.add_argument("--turb", choices=list(C.TURB_MODELS), default="kOmegaSST")
    p.add_argument("--iter", type=int, default=500, dest="iters")
    p.add_argument("--cores", default="auto")
    p.add_argument("--timeout", type=float, default=None,
                   help="Cozucu sert siniri [sn] (varsayilan 300; fine: 900). CAD/Mesh orantili olceklenir")
    p.add_argument("--inlet-dir", help="Giris yuzeyi yonu (orn. -x)")
    p.add_argument("--outlet-dir", help="Cikis yonleri (orn. +x veya +y,-y)")
    p.add_argument("--wait", type=float, default=0.0, help="Baska analiz calisiyorsa bu kadar sn bekle")
    p.add_argument("--force", action="store_true", help="Onbellegi yok say, yeniden coz")
    p.add_argument("--extract-fluid", choices=["auto", "on", "off"], default="auto",
                   help="Cidarli (ici bos) parcadan ic akiskan hacmini cikar (auto: delikli uc yuzey varsa)")


def make_cfg(a, source: str, name: str | None, mode: str, param_value: str = "", keep_mesh: bool = True) -> C.RunConfig:
    return C.RunConfig(source=source, vel=a.vel, flow=a.flow, flow_dir=a.flow_dir, fluid=a.fluid, rho=a.rho,
                       nu=a.nu, scale=a.scale, force_scale=a.force_scale, quality=a.quality, turb=a.turb,
                       iters=a.iters, cores=a.cores, timeout=resolve_timeout(a), inlet_dir=a.inlet_dir,
                       outlet_dir=a.outlet_dir, name=name, keep_mesh=keep_mesh, param_value=param_value,
                       mode=mode, force=a.force, extract_fluid=a.extract_fluid)


def resolve_timeout(a) -> float:
    if a.timeout:
        return float(a.timeout)
    return 900.0 if a.quality == "fine" else 300.0


# =============================================================================
# seffaflik kutusu + preflight
# =============================================================================
def transparency_box(cfg: C.RunConfig, meta: dict, plan: dict, name: str, h: str, cached: bool) -> str:
    rho, nu = cfg.resolved_rho(), cfg.resolved_nu()
    phys = C.physics_values(meta, cfg)
    if cfg.flow == "external":
        geo = f"Aref {meta['aref_m2'] * 1e4:.4g} cm2 | Lref {meta['lref_m'] * 1e3:.4g} mm | akis {cfg.flow_dir}"
    else:
        ports = ", ".join(meta["patches"][:-1] if meta["patches"][-1] == "wall" else meta["patches"])
        dirs = f"{meta.get('inlet_dir_used', '?')} -> {meta.get('outlet_dirs_used', '?')}"
        geo = f"Dh {meta['dh_m'] * 1e3:.4g} mm | {ports} ({dirs})"
        if meta.get("fluid_extracted"):
            geo += " | cidarli parca -> akiskan hacmi cikarildi"
    cores = C.resolve_cores(cfg.cores)
    tc, tm, ts = (cfg.stage_timeout(s) for s in ("CAD", "MESH", "SOLVER"))
    lines = [
        f"+-- CFD_ENGINE | vaka: {name} | imza {h} " + "-" * 20,
        f"| FIZIK  : {cfg.flow} | {cfg.fluid} rho={rho:g} nu={nu:g} | {cfg.turb} | U={cfg.vel:g} m/s | Re={phys['reynolds']:,.0f}",
        f"| OLCEK  : --scale {cfg.scale:g} | en uzun kenar {meta['longest_edge_m']:.4g} m | {geo}",
        f"| AG     : {cfg.quality} | arka plan {plan['n'][0]}x{plan['n'][1]}x{plan['n'][2]} | yuzey seviye "
        f"({plan['lmin']} {plan['lmax']}) | katman {'var' if plan['layers'] else 'yok'} | ~{plan['estimate'] / 1000:.0f}k hucre tahmini",
        f"| COZUCU : potentialFoam+simpleFoam {cfg.iters} iter | {cores} cekirdek | timeout CAD {tc:.0f} / Mesh {tm:.0f} / Solver {ts:.0f} sn",
        f"| CIKTI  : runs/{name}/report.html | onbellek: {'VAR (cozucu atlanacak)' if cached else 'yok'}",
        "+" + "-" * 70,
    ]
    return "\n".join(lines)


def check_openfoam() -> None:
    if not C.openfoam_available():
        raise CFDError("PREFLIGHT", "OpenFOAM ikilileri (simpleFoam, snappyHexMesh) bulunamadi.", code="NO_OPENFOAM",
                       hint="Komutu Docker motoru icinde calistirin: cfd.bat ... veya docker compose exec cfd ...")


# =============================================================================
# tek vaka (run / opt / sweep ortak)
# =============================================================================
def run_one(cfg: C.RunConfig, lock: C.RunLock | None, dry_run: bool = False, quiet_box: bool = False,
            preview_out: str | None = None) -> dict | None:
    """Tek vakayi uctan uca calistirir. Basarida summary sozlugu, basarisizlikta None doner (asla cokmez)."""
    name = C.safe_name(cfg.name or Path(cfg.source).stem)
    runs = C.runs_dir()
    dest = runs / name
    h = "-"
    try:
        if not Path(cfg.source).exists():
            raise CFDError("PREFLIGHT", f"Girdi bulunamadi: {cfg.source}", code="NO_INPUT",
                           hint="Yolu proje kokune gore verin (orn. geometries/parca.step).")
        h = C.run_hash(cfg)
        cached = None if (cfg.force or dry_run) else R.find_cached(h, runs)
        if cached:
            s = json.loads((runs / cached["case_name"] / "summary.json").read_text(encoding="utf-8"))
            echo(f"[CACHE] {name}: ayni geometri+parametre (imza {h}) daha once cozuldu -> runs/{cached['case_name']}/")
            return s
        if not dry_run:
            check_openfoam()
        t0 = time.time()
        if dry_run:  # kilitsiz, ayri calisma klasoru: calisan analizle cakismaz
            case, meta = C.prepare_case(cfg, echo, None, preview_file=preview_out, work_suffix="__dry")
        else:
            case, meta = C.prepare_case(cfg, echo, lock)
        plan = C.plan_mesh(meta, cfg)
        if not quiet_box or dry_run:
            echo(transparency_box(cfg, meta, plan, name, h, False))
        for n in meta.get("notes", []):
            echo(f"[INFO] {n}")
        for w in meta.get("warnings", []) + plan["warnings"]:
            echo(f"[WARN] {w}")
        if dry_run:
            of = "var" if C.openfoam_available() else "YOK (Docker disinda)"
            shutil.rmtree(case, ignore_errors=True)
            echo(f"PREFLIGHT OK  ({time.time() - t0:.1f} sn) | kapali kati: evet | birim: uygun | "
                 f"locationInMesh: dogrulandi | yamalar: {', '.join(meta['patches'])} | OpenFOAM: {of}")
            if preview_out:
                echo(f"[OK] 3B onizleme verisi: {preview_out}")
            return {"preflight": True, "meta": meta}
        res = C.run_prepared(cfg, case, meta, echo)
        echo("  [REPORT] metrikler, saglik denetimleri, grafikler")
        m = R.collect_metrics(res, cfg)
        warnings = res.warnings + R.health_checks(m, cfg)
        plots = R.make_plots(m, cfg)
        slices, serr = R.slice_images(res.case_dir, meta, cfg, timeout=20)
        if serr:
            echo(f"[WARN] Kesit resimleri atlandi: {serr}")
        dest.mkdir(parents=True, exist_ok=True)
        verr = R.view3d_data(res.case_dir, meta, cfg, dest / "view3d.npz", timeout=90)
        if verr:
            echo(f"[WARN] Etkilesimli 3B sonuc verisi atlandi: {verr}")
        s = R.build_summary(name, cfg, res, m, warnings, plots, slices, serr, h)
        C.finalize_case(res, dest, keep_mesh=cfg.keep_mesh)
        (dest / "error.json").unlink(missing_ok=True)
        R.write_report(dest, s)
        R.write_summary(dest, s)
        R.append_result(R.csv_row(s, cfg), echo=echo)
        print_result(s, time.time() - t0)
        return s
    except KeyboardInterrupt:
        kill_all_active()
        err = CFDError("ABORT", "Kullanici tarafindan durduruldu.", code="INTERRUPTED", hint="Yeniden baslatabilirsiniz.")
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
        C.save_failure_logs(name, dest)
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "error.json").write_text(json.dumps({"stage": err.stage, "code": err.code, "reason": err.reason,
                                                     "hint": err.hint, "last_lines": err.last_lines,
                                                     "digest": digest}, indent=1), encoding="utf-8")
        R.append_result(R.failed_row(name, cfg, h, err), echo=echo)
    except Exception as e:  # noqa: BLE001
        echo(f"[WARN] Hata kaydi yazilamadi: {e}")


def print_result(s: dict, dt: float) -> None:
    m = s["metrics"]
    echo("+-- SONUC " + "-" * 61)
    if s["settings"]["flow"] == "external":
        echo(f"| Cd = {R.fmt(m.get('cd'), 4)} | Fd = {R.fmt(m.get('fd_n'), 4, 'N')} | Re = {m['reynolds']:,.0f}")
    else:
        echo(f"| dP_total = {R.fmt(m.get('delta_p_total_pa'), 4, 'Pa')} | dP_static = "
             f"{R.fmt(m.get('delta_p_static_pa'), 4, 'Pa')} | Q = {R.fmt(m.get('flow_lpm'), 4, 'L/dk')} | "
             f"kutle hatasi %{R.fmt(m.get('mass_err_pct'), 2)}")
        if len(m.get("outlets", [])) > 1:
            echo("| Cikislar: " + ", ".join(f"{o['name']} %{o['share_pct']:.1f}" for o in m["outlets"]))
    echo(f"| {m['mesh_cells']:,} hucre | {m['iterations']} iter ({'yakinsadi' if m['converged'] else 'iter siniri'}) "
         f"| {dt:.0f} sn | runs/{s['case_name']}/report.html")
    for w in s["warnings"]:
        echo(f"| [UYARI] {w}")
    echo("+" + "-" * 70)


# =============================================================================
# komutlar
# =============================================================================
def cmd_run(a) -> int:
    cfg = make_cfg(a, a.source, a.name, "run", keep_mesh=True)
    if a.dry_run or a.preview_out:
        s = run_one(cfg, None, dry_run=True, preview_out=a.preview_out)
        return 0 if s else 1
    with C.RunLock(wait_s=a.wait) as lock:
        s = run_one(cfg, lock)
    return 0 if s else 1


def _parametric_case(a, base: str, tag: str, params: list[float], lock, quiet: bool) -> tuple[dict | None, str]:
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
    return run_one(cfg, lock, quiet_box=quiet), name


def _objective_value(s: dict | None, flow: str) -> float:
    if not s:
        return PENALTY
    v = s["metrics"].get("cd" if flow == "external" else "delta_p_total_pa")
    return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else PENALTY


class _Stop(Exception):
    pass


def cmd_opt(a) -> int:
    import numpy as np
    from scipy.optimize import minimize, minimize_scalar
    from scipy.stats import qmc

    lo = [float(x) for x in a.min.split(",")]
    hi = [float(x) for x in a.max.split(",")]
    n = len(lo)
    if n != len(hi) or not 1 <= n <= 4 or any(h <= l for l, h in zip(lo, hi)):
        echo("[HATA] --min ve --max ayni sayida (1-4) olmali ve her min < max olmali.")
        return 2
    if a.step == "auto":
        steps = [max((h - l) * 0.01, 0.05) for l, h in zip(lo, hi)]
    else:
        st = [float(x) for x in a.step.split(",")]
        steps = st * n if len(st) == 1 else st
    base = C.safe_name(a.name or Path(a.script).stem + "_opt")
    budget = max(1, a.evals)
    key = "Cd" if a.flow == "external" else "dP_total [Pa]"

    def quantize(x) -> tuple:
        q = []
        for xi, l, h, s in zip(np.atleast_1d(x), lo, hi, steps):
            v = l + round((float(xi) - l) / s) * s
            q.append(round(min(max(v, l), h), 10))
        return tuple(q)

    cache: dict[tuple, float] = {}
    log: list[dict] = []
    state = {"calls": 0, "real": 0, "local": False, "best_hist": []}

    with C.RunLock(wait_s=a.wait) as lock:
        def f(x) -> float:
            state["calls"] += 1
            if state["calls"] > 25 * budget:
                raise _Stop("cagri siniri")
            xq = quantize(x)
            if xq in cache:
                return cache[xq]
            if state["real"] >= budget:
                raise _Stop("butce doldu")
            state["real"] += 1
            k = state["real"]
            echo(f"\n[OPT {k}/{budget}] {'yerel' if state['local'] else 'kesif'} | parametreler = {list(xq)}")
            s, name = _parametric_case(a, base, f"e{k:03d}", list(xq), lock, quiet=k > 1)
            val = _objective_value(s, a.flow)
            cache[xq] = val
            log.append({"eval": k, "params": list(xq), "value": val, "status": "OK" if val < PENALTY else "FAILED",
                        "case": name, "phase": "local" if state["local"] else "explore"})
            echo(f"[OPT {k}/{budget}] {key} = {'FAILED (1e12 ceza)' if val >= PENALTY else f'{val:.6g}'}")
            if state["local"] and val < PENALTY:
                # plato yalnizca yerel asamada: baslangic en iyisi + son 4 gecerli yerel degerlendirme
                hist = state["best_hist"]
                hist.append(min(hist[-1], val) if hist else val)
                if len(hist) >= 5:
                    b_old, b_new = hist[-5], hist[-1]
                    if abs(b_old - b_new) / max(abs(b_old), 1e-12) < 0.005:
                        raise _Stop("plato: son 4 gecerli degerlendirmede iyilesme < %0.5")
            return val

        stop_reason = "yerel arama tamamlandi"
        try:
            if budget >= 6:
                n_lhs = budget // 2
                sample = qmc.LatinHypercube(d=n, seed=a.seed).random(n_lhs)
                pts = qmc.scale(sample, lo, hi)
                echo(f"[OPT] Asama 1: Latin Hypercube kesfi ({n_lhs} nokta)")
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
            echo(f"\n[OPT] Asama 2: yerel iyilestirme, baslangic {[float(v) for v in x0]}")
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
            stop_reason = "kullanici durdurdu"

    valid = sorted((e for e in log if e["status"] == "OK"), key=lambda e: e["value"])
    echo("\n+-- OPTIMIZASYON OZETI " + "-" * 48)
    echo(f"| bitis: {stop_reason} | gercek degerlendirme: {state['real']} | onbellek cagrisi: "
         f"{state['calls'] - state['real']}")
    for e in log:
        mark = " <== EN IYI" if valid and e is valid[0] else ""
        val = "FAILED" if e["status"] != "OK" else f"{e['value']:.6g}"
        echo(f"| {e['eval']:3d} {e['phase']:7s} {str(e['params']):30s} {key} = {val}{mark}")
    out = C.runs_dir() / f"{base}_report.html"
    R.write_opt_report(out, base, log, key, lo, hi, a)
    if valid:
        top = [C.runs_dir() / e["case"] for e in valid[:6] if (C.runs_dir() / e["case"] / "summary.json").exists()]
        if len(top) >= 2:
            R.compare_cases(top, C.runs_dir() / f"{base}_comparison.html")
        echo(f"| EN IYI: {valid[0]['params']} -> {key} = {valid[0]['value']:.6g} | runs/{valid[0]['case']}/report.html")
    echo(f"| Rapor: runs/{out.name}")
    echo("+" + "-" * 70)
    return 0 if valid else 1


def cmd_sweep(a) -> int:
    raw = a.values.strip()
    sets = [[float(v) for v in s.split(",") if v.strip()] for s in raw.split(";")] if ";" in raw \
        else [[float(v)] for v in raw.split(",") if v.strip()]
    base = C.safe_name(a.name or Path(a.script).stem + "_sweep")
    done = []
    with C.RunLock(wait_s=a.wait) as lock:
        for i, params in enumerate(sets, 1):
            tag = f"s{i:02d}_" + "_".join(f"{p:g}" for p in params)
            echo(f"\n[SWEEP {i}/{len(sets)}] parametreler = {params}")
            try:
                s, name = _parametric_case(a, base, tag, params, lock, quiet=i > 1)
            except KeyboardInterrupt:
                echo("[SWEEP] kullanici durdurdu")
                break
            if s:
                done.append(C.runs_dir() / name)
    echo("\n+-- TARAMA OZETI " + "-" * 54)
    key = "cd" if a.flow == "external" else "delta_p_total_pa"
    for d in done:
        s = json.loads((d / "summary.json").read_text(encoding="utf-8"))
        echo(f"| {s['settings']['param_value']:>20s} -> {key} = {R.fmt(s['metrics'].get(key), 5)}")
    if len(done) >= 2:
        out = R.compare_cases(done, C.runs_dir() / f"{base}_comparison.html")
        echo(f"| Kiyaslama: runs/{out.name}")
    echo(f"| Basarili: {len(done)}/{len(sets)}")
    echo("+" + "-" * 70)
    return 0 if done else 1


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
    echo(f"[OK] Kiyaslama raporu: {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")
    return 0


def cmd_clean(a) -> int:
    holder = C.RunLock().holder()
    removed = C.sweep_orphans(all_dirs=True) if holder is None else C.sweep_orphans()
    echo(f"[CLEAN] /tmp calisma kalintilari: {len(removed)} klasor silindi"
         + (" (aktif analiz korundu)" if holder else ""))
    if a.temp_only:
        return 0
    runs = C.runs_dir()
    freed, purged, light = 0, 0, 0
    now = time.time()
    for d in sorted(p for p in runs.iterdir() if p.is_dir()):
        if holder and d.name == holder.get("case"):
            continue
        if a.purge_failed and not (d / "report.html").exists():
            freed += _du(d)
            shutil.rmtree(d, ignore_errors=True)
            purged += 1
            continue
        if a.purge_failed and (d / "error.json").exists():
            # klasorde onceki basarili rapor var: yalnizca hata kalintilarini sil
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
    echo(f"[CLEAN] basarisiz vaka silindi: {purged} | {a.days}+ gunluk agir klasor temizlendi: {light} | "
         f"kazanilan alan: {freed / 1e6:.1f} MB (report.html ve summary.json korundu)")
    return 0


def cmd_export3d(a) -> int:
    """Etkilesimli 3B sahneyi tek dosya, cevrimdisi HTML olarak yazar (paylasim icin)."""
    from core.view3d import export_html
    p = Path(a.target)
    if p.suffix == ".npz":
        npz = p
    else:
        d = p if p.is_dir() else C.runs_dir() / C.safe_name(p.name)
        npz = d / "view3d.npz"
    if not npz.exists():
        echo(R.error_digest(CFDError("EXPORT", f"3B veri yok: {npz}", code="NO_VIEW3D",
                                     hint="Vakayi bu surumle yeniden cozun (--force) veya .npz yolu verin."), str(a.target)))
        return 1
    import numpy as np
    with np.load(str(npz)) as d:
        is_preview = "lab" in d.files
    fields = ["geo"] if is_preview else (["U", "p"] if a.field == "all" else [a.field])
    for fld in fields:
        out = Path(a.out) if a.out and len(fields) == 1 else npz.with_name(f"{npz.stem}_{fld}.html")
        export_html(npz, out, field="U" if fld == "geo" else fld)
        shown = out.resolve().relative_to(ROOT) if out.resolve().is_relative_to(ROOT) else out
        echo(f"[OK] 3B HTML (cevrimdisi): {shown}")
    return 0


def _du(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


# =============================================================================
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="cfd_tool", description="CFD_ENGINE - yerel sanal ruzgar tuneli ve akis test masasi")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("run", help="Tekli analiz")
    p.add_argument("source", help=".step/.stl dosyasi veya inlet/outlet/wall STL klasoru")
    add_physics_args(p, "medium")
    p.add_argument("--name", help="Vaka adi (varsayilan: dosya adi)")
    p.add_argument("--dry-run", action="store_true", help="Yalnizca on ucus dogrulamasi (PREFLIGHT)")
    p.add_argument("--preview-out", help="On ucus + 3B onizleme verisini (.npz) bu dosyaya yaz (--dry-run icerir)")

    for nm, hlp in (("opt", "Gurultu korumali hibrit optimizasyon"), ("sweep", "Parametre taramasi")):
        p = sub.add_parser(nm, help=hlp)
        p.add_argument("--script", required=True, help="build_geometry(*params) -> str iceren betik")
        if nm == "opt":
            p.add_argument("--min", required=True, help="Alt sinir(lar): a1 veya a1,a2")
            p.add_argument("--max", required=True, help="Ust sinir(lar): u1 veya u1,u2")
            p.add_argument("--step", default="auto", help="Kuantizasyon adimi (auto: aralik %%1, en az 0.05)")
            p.add_argument("--evals", type=int, default=12, help="Gercek CFD degerlendirme butcesi")
            p.add_argument("--seed", type=int, default=0)
        else:
            p.add_argument("--values", required=True, help='"v1,v2,v3" (tek parametre) veya "10,5;20,10" (coklu)')
        add_physics_args(p, "fast")
        p.add_argument("--name", help="Seri adi")
        p.add_argument("--keep-mesh", action="store_true", help="Ag ve zaman klasorlerini sakla")

    p = sub.add_parser("compare", help="Tasarim kiyaslama")
    p.add_argument("cases", nargs="+", help="runs/ altindaki vaka adlari veya klasorleri")
    p.add_argument("--out", help="Cikti HTML (varsayilan runs/comparison_report.html)")

    p = sub.add_parser("export3d", help="Etkilesimli 3B sahneyi cevrimdisi HTML'e aktar")
    p.add_argument("target", help="runs/ altindaki vaka adi/klasoru veya .npz (sonuc ya da onizleme)")
    p.add_argument("--field", choices=["U", "p", "all"], default="all", help="Renk alani")
    p.add_argument("--out", help="Cikti HTML (tek alan icin)")

    p = sub.add_parser("clean", help="Disk ve onbellek temizligi")
    p.add_argument("--days", type=float, default=7, help="Bu gunden eski vakalarin agir klasorlerini sil")
    p.add_argument("--temp-only", action="store_true", help="Yalnizca /tmp kalintilari")
    p.add_argument("--purge-failed", action="store_true", help="Basarisiz vaka klasorlerini tamamen sil")
    return ap


DIR_OPTS = ("--inlet-dir", "--outlet-dir", "--flow-dir", "--min", "--max", "--values")


def normalize_argv(argv: list[str]) -> list[str]:
    """'--inlet-dir -x' veya '--min -5,2' gibi eksiyle baslayan degerleri '--opt=-x' bicimine cevirir."""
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


def main(argv=None) -> int:
    args = build_parser().parse_args(normalize_argv(list(sys.argv[1:] if argv is None else argv)))
    install_signal_handlers()
    os.chdir(ROOT)
    C.ensure_openfoam_env()
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    if R.merge_pending() > 0:
        echo("[INFO] results_pending.csv kayitlari results.csv ile birlestirildi.")
    if args.cmd != "clean":
        C.sweep_orphans()
    try:
        return {"run": cmd_run, "opt": cmd_opt, "sweep": cmd_sweep, "compare": cmd_compare,
                "export3d": cmd_export3d, "clean": cmd_clean}[args.cmd](args)
    except CFDError as err:
        echo(R.error_digest(err, getattr(args, "name", None) or "-"))
        return 1
    except KeyboardInterrupt:
        kill_all_active()
        echo("[ABORT] Durduruldu; alt surecler temizlendi.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
