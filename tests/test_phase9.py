"""Faz 9 testleri: zamana bağlı giriş tablosu, gözenekli bölge, fan eğrisi, pürüz, lüle referansı, T kararlılık uyarısı."""
import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from core import CFDError  # noqa: E402
from core import cfd as C  # noqa: E402
from core import physics as PH  # noqa: E402
from core import report as R  # noqa: E402
from core import validation as V  # noqa: E402
from test_phase8 import internal_meta  # noqa: E402


class TestInletTable(unittest.TestCase):
    def test_forms(self):
        t = PH.parse_inlet_table("0:0,0.5:1,2:1")
        self.assertEqual(t["points"], [(0.0, 0.0), (0.5, 1.0), (2.0, 1.0)])
        self.assertFalse(t["repeat"])
        r = PH.parse_inlet_table("rampa:0.1")
        self.assertEqual(r["points"], [(0.0, 0.0), (0.1, 1.0)])
        p = PH.parse_inlet_table("puls:0.3,2")
        self.assertTrue(p["repeat"])
        self.assertEqual(len(p["points"]), 33)
        self.assertAlmostEqual(p["points"][-1][0], 0.5)
        self.assertAlmostEqual(max(v for _, v in p["points"]), 1.3)
        self.assertIsNone(PH.parse_inlet_table(""))
        for bad in ("abc", "1:2", "puls:1,0", "rampa:-1"):
            with self.subTest(bad=bad), self.assertRaises(CFDError):
                PH.parse_inlet_table(bad)

    def test_velocity_and_flow_rate_bc(self):
        m = internal_meta()
        cfg = C.RunConfig(source="", vel=2, transient=True, inlet_table="rampa:0.2")
        v = PH.boundary_values(m, cfg, PH.solver_profile(cfg, m), [2, 0, 0])
        self.assertIn("uniformFixedValue", v["U_INLET_BC"] + v["U_PATCH_BC"])
        self.assertIn("table", v["U_INLET_BC"] + v["U_PATCH_BC"])
        cfg = C.RunConfig(source="", bc="flow_rate", flow_rate=4e-4, transient=True, inlet_table="puls:0.2,5")
        v = PH.boundary_values(m, cfg, PH.solver_profile(cfg, m), [1, 0, 0])
        self.assertIn("outOfBounds     repeat;", v["U_PATCH_BC"])

    def test_requires_transient(self):
        m = internal_meta()
        cfg = C.RunConfig(source="", vel=2, inlet_table="rampa:0.2")
        with self.assertRaises(CFDError):
            PH.validate_options(cfg, m, PH.solver_profile(cfg, m))


class TestPorous(unittest.TestCase):
    def test_curve_fit(self):
        por = PH.parse_porous("box=90,-6,-6,110,6,6;dp=50@0.75,120@1.5;len=20", 1e-3)
        self.assertAlmostEqual(por["box"][0], 0.09)
        d, f, L = PH.porous_coeffs(por, 1.2, 1.8e-5, [1, 0, 0])
        self.assertAlmostEqual(L, 0.02)
        # dp/L = mu d U + rho f U^2 / 2 her iki noktayı tam sağlar
        for u, dp in ((0.75, 50), (1.5, 120)):
            self.assertAlmostEqual((1.8e-5 * d * u + 0.5 * 1.2 * f * u * u) * L, dp, places=6)
        self.assertAlmostEqual(d, 1.4815e8, delta=1e4)
        self.assertAlmostEqual(f, 1481.5, delta=1)

    def test_direct_and_values(self):
        por = PH.parse_porous("box=0,0,0,10,10,10;d=5e8;f=0;dir=x", 1e-3)
        d, f, L = PH.porous_coeffs(por, 1.2, 1.8e-5, [1, 0, 0])
        self.assertEqual((d, f), (5e8, 0.0))
        self.assertAlmostEqual(L, 0.01)
        pv = PH.porous_values(por, d, f, [1, 0, 0])
        self.assertIn("5e+11", pv["POR_D"])   # yanal yön x1e3
        for bad in ("box=1,1,1,0,0,0;d=1", "d=1", "box=0,0,0,1,1,1;d=0;f=0"):
            with self.subTest(bad=bad), self.assertRaises(CFDError):
                PH.parse_porous(bad, 1e-3)

    def test_render(self):
        m = internal_meta()
        cfg = C.RunConfig(source="", vel=1, porous="box=50,-10,-10,100,10,10;d=1e8;f=10")
        plan = C.plan_mesh(m, cfg)
        d = Path(tempfile.mkdtemp())
        C.setup_case(d, m, cfg, plan, 1, False)
        fv = (d / "system" / "fvOptions").read_text()
        self.assertIn("DarcyForchheimer", fv)
        self.assertIn("boxToCell", (d / "system" / "topoSetDict").read_text())
        self.assertFalse((d / "constant" / "MRFProperties").exists())
        for f in d.rglob("*"):
            if f.is_file():
                self.assertNotIn("{{", f.read_text(), str(f))


class TestFan(unittest.TestCase):
    def test_parse(self):
        pts = PH.parse_fan_curve("0:300,20:200,40:0")
        self.assertAlmostEqual(pts[1][0], 20 / 60000)
        self.assertEqual(pts[2][1], 0.0)
        self.assertAlmostEqual(PH.parse_fan_curve("0m3/h:250,100m3/h:0")[1][0], 100 / 3600)
        for bad in ("0:100", "0:100,10:200", "0kg/s:100,1kg/s:0", "x:1,y:2"):
            with self.subTest(bad=bad), self.assertRaises(CFDError):
                PH.parse_fan_curve(bad)

    def test_bc_and_rules(self):
        m = internal_meta()
        cfg = C.RunConfig(source="", bc="fan", fan_curve="0:300,20:0", vel=None)
        prof = PH.solver_profile(cfg, m)
        v = PH.boundary_values(m, cfg, prof, [1, 0, 0])
        self.assertIn("fanPressure", v["P_INLET_BC"] + v["P_PATCH_BC"])
        self.assertIn("fanCurve", v["P_INLET_BC"] + v["P_PATCH_BC"])
        cfg = C.RunConfig(source="", bc="fan", fan_curve="0:3e4,20:0", vel=None, model="highmach")
        with self.assertRaises(CFDError):
            PH.validate_options(cfg, m, PH.solver_profile(cfg, m))


class TestRoughnessAndHash(unittest.TestCase):
    def test_rough_wall(self):
        m = internal_meta()
        cfg = C.RunConfig(source="", vel=10, turb="kEpsilon", roughness=0.2)
        d = Path(tempfile.mkdtemp())
        C.setup_case(d, m, cfg, C.plan_mesh(m, cfg), 1, False)
        nut = (d / "0.orig" / "nut").read_text()
        self.assertIn("nutkRoughWallFunction", nut)
        self.assertIn("0.0002", nut)

    def test_hash_defaults(self):
        src = Path(tempfile.mkdtemp()) / "g.stl"
        src.write_text("solid a\nendsolid a\n")
        a = C.RunConfig(source=str(src), vel=1)
        b = C.RunConfig(source=str(src), vel=1, roughness=None, inlet_table="", porous="", fan_curve="")
        self.assertEqual(C.run_hash(a), C.run_hash(b))


class TestNozzleRef(unittest.TestCase):
    def test_isentropic(self):
        r = V.isentropic_exit(2.0)
        vals = list(r.values())
        self.assertTrue(any(abs(x - 2.197) < 1e-3 for x in vals))
        self.assertTrue(any(abs(x - 0.09393) < 1e-4 for x in vals))
        self.assertAlmostEqual(V.nozzle_radius(0.0), V.nozzle_radius(5.0))
        self.assertAlmostEqual((V.nozzle_radius(60.0) / V.nozzle_radius(30.0)) ** 2, 2.0, places=3)


class TestSteadyTemperatureWarning(unittest.TestCase):
    def _warn(self, series, model="compressible"):
        m = {"history": {"t_out_series": [series]}, "dt_k": 2.0, "t_end": series[-1][0], "model": model,
             "transient": True}
        cfg = C.RunConfig(source="", vel=1, model=model, transient=True)
        return [w for w in R.health_checks(m, cfg) if "sıcaklığı" in w]

    def test_flags_drift_only(self):
        drift = [(i * 0.01, 300 + i * 0.1) for i in range(100)]
        flat = [(i * 0.01, 300.0 + (0.05 if i % 2 else 0)) for i in range(100)]
        self.assertTrue(self._warn(drift))
        self.assertFalse(self._warn(flat))


if __name__ == "__main__":
    unittest.main()


# ----------------------------------------------------------------------------- G4: iş akışı
import cfd_tool as T  # noqa: E402
from core import advisor as AD  # noqa: E402
from core import export as EX  # noqa: E402
from core import presets as PS  # noqa: E402


class TestAdvisor(unittest.TestCase):
    def test_regimes(self):
        m = internal_meta()
        cfg = C.RunConfig(source="", vel=1, turb="kOmegaSST")
        adv = AD.pre_advice(cfg, m, {"model": "incompressible", "mach": 0.01}, 800)
        self.assertTrue(any("laminar" in a for a in adv))
        cfg = C.RunConfig(source="", vel=150, turb="laminar")
        adv = AD.pre_advice(cfg, m, {"model": "incompressible", "mach": 0.45}, 9000)
        self.assertTrue(any("kOmegaSST" in a for a in adv))
        self.assertTrue(any("compressible" in a for a in adv))

    def test_quasi2d_hint(self):
        me = {"bbox_min": [-5, -5, -40], "bbox_max": [5, 5, 40], "flow_dir": [1, 0, 0]}
        cfg = C.RunConfig(source="", vel=1, flow="external", turb="laminar", transient=True)
        adv = AD.pre_advice(cfg, me, {"model": "incompressible", "mach": 0.0}, 100)
        self.assertTrue(any("--quasi-2d" in a for a in adv))


class TestPresets(unittest.TestCase):
    def test_defaults_and_override(self):
        a = T.parse_with_preset(["run", "x.step", "--preset", "su-borusu", "--flow-rate", "30lpm"])
        self.assertEqual((a.fluid, a.turb, a.roughness), ("water", "kEpsilon", 0.045))
        a = T.parse_with_preset(["run", "x.step", "--preset=su-borusu", "--turb", "kOmegaSST", "--vel", "1"])
        self.assertEqual(a.turb, "kOmegaSST")
        a = T.parse_with_preset(["run", "x.step", "--preset", "girdap", "--vel", "0.1"])
        self.assertTrue(a.transient and a.quasi_2d and a.flow == "external")
        self.assertIn("isi-esanjoru", PS.listing())


class TestBatch(unittest.TestCase):
    def test_rows_and_argv(self):
        d = Path(tempfile.mkdtemp())
        (d / "g.step").write_text("x")
        f = d / "v.csv"
        f.write_text("# yorum\nname;source;vel;transient;inlet-dir;preset\nA;g.step;2;evet;-x;girdap\n", encoding="utf-8")
        rows = T.batch_rows(f)
        self.assertEqual(rows[0]["inlet_dir"], "-x")
        store = {x.dest for x in T._subparser(T.build_parser(), "run")._actions
                 if x.__class__.__name__ == "_StoreTrueAction"}
        name, argv = T.batch_argv(rows[0], d, store)
        self.assertEqual(name, "A")
        self.assertIn("--transient", argv)
        self.assertIn("--inlet-dir=-x", argv)
        ns = T.parse_with_preset(argv)
        self.assertEqual(ns.source, str(d / "g.step"))
        self.assertEqual(ns.vel, 2.0)
        self.assertTrue(ns.quasi_2d)


class TestConfidenceAndExport(unittest.TestCase):
    def _s(self, warnings, quality="medium"):
        return {"case_name": "c", "timestamp": "t", "run_hash": "abcdef0123456789", "warnings": warnings,
                "settings": {"flow": "internal", "model": "incompressible", "turb": "laminar", "quality": quality,
                             "fluid": "air", "bc_detail": "U 1 m/s"},
                "metrics": {"delta_p_total_pa": 12.5, "mesh_cells": 1000, "outlets": [
                    {"name": "outlet", "flow_lpm": 1, "share_pct": 100, "backflow_pct": 0}]},
                "mesh": {"cells": 1000}, "images": {}, "advice": ["deneme"]}

    def test_score(self):
        runs = Path(tempfile.mkdtemp())
        c = R.confidence(self._s([]), runs)
        self.assertEqual((c["score"], c["level"]), (90, "Yüksek"))    # -5 kalite, -5 doğrulanmamış
        (runs / "validation_report.json").write_text(
            '{"rows": [{"case": "pipe_laminar", "status": "PASS"}]}', encoding="utf-8")
        self.assertEqual(R.confidence(self._s([]), runs)["score"], 100)
        bad = R.confidence(self._s(["CONVERGENCE: a", "CONVERGENCE: b", "MASS_BALANCE: c"], "fast"), runs)
        self.assertEqual(bad["score"], 100 - 20 - 20 - 15 + 5)
        self.assertEqual(bad["level"], "Orta")

    def test_xlsx_roundtrip_and_pdf(self):
        d = Path(tempfile.mkdtemp())
        s = self._s(["YPLUS: x"])
        s["confidence"] = R.confidence(s, d)
        out = EX.write_xlsx(d / "a.xlsx", EX.case_sheets(s))
        rows = EX.read_xlsx_rows(out)
        self.assertEqual(rows[1], ["vaka", "c"])
        self.assertIn(["imza", "abcdef0123456789"], rows)  # 16 karakterlik imza metin kalır
        self.assertIn(["delta_p_total_pa", "12.5"], rows)
        pdf = EX.write_pdf(d / "a.pdf", s)
        self.assertTrue(pdf.read_bytes().startswith(b"%PDF"))


# ----------------------------------------------------------------------------- G5: tasarım çalışmaları, devam
from core import design as DS  # noqa: E402


class TestDesign(unittest.TestCase):
    def _s(self, dp, share=None):
        return {"metrics": {"delta_p_total_pa": dp, "outlets": [{"name": "outlet_1", "share_pct": share or 50}]}}

    def test_objectives(self):
        o = DS.parse_objective("", "internal")
        self.assertEqual((o["key"], o["sense"]), ("delta_p_total_pa", "min"))
        self.assertEqual(DS.parse_objective("", "external")["key"], "cd")
        o = DS.parse_objective("q:max", "internal")
        self.assertEqual((o["key"], o["sense"]), ("flow_lpm", "max"))
        o = DS.parse_objective("share:outlet_1:target=40", "internal")
        self.assertEqual(DS.score(self._s(10, 55), o), (15.0, 55.0))
        self.assertEqual(DS.score(self._s(10), DS.parse_objective("dp:max", "internal")), (-10.0, 10.0))
        self.assertEqual(DS.score(None, o)[0], DS.PENALTY)
        for bad in ("dp:target=abc", "share:a:b:c"):
            with self.subTest(bad=bad), self.assertRaises(DS.ObjectiveError):
                DS.parse_objective(bad, "internal")
        with self.assertRaises(DS.ObjectiveError):
            DS.parse_objectives("dp", "internal")

    def test_pareto_and_knee(self):
        pts = [[1, 5], [2, 2], [5, 1], [3, 3], [6, 6]]
        self.assertEqual(DS.pareto_front(pts), [0, 1, 2])
        self.assertEqual(DS.knee_point(pts, [0, 1, 2]), 1)

    def test_tornado(self):
        rows = DS.tornado_rows(10.0, ["a", "b"], [9.0, 5.0], [11.0, 16.0], [1, 2], [3, 4])
        self.assertEqual([r["name"] for r in rows], ["b", "a"])
        self.assertAlmostEqual(rows[0]["swing_pct"], 110.0)


class TestResume(unittest.TestCase):
    def test_hash_and_sources(self):
        src = Path(tempfile.mkdtemp()) / "g.stl"
        src.write_text("solid a\nendsolid a\n")
        a = C.RunConfig(source=str(src), vel=1)
        self.assertEqual(C.run_hash(a), C.run_hash(C.RunConfig(source=str(src), vel=1, resume=True)))
        self.assertNotEqual(C.run_hash(a), C.run_hash(C.RunConfig(source=str(src), vel=1, init_from="x")))
        with self.assertRaises(CFDError):
            C.resolve_init_source("/yok/vaka")
        with self.assertRaises(CFDError):
            C.resume_source(C.RunConfig(source=str(src), vel=1, name="yok_boyle_vaka_123"))

    def test_latest_time_and_end(self):
        d = Path(tempfile.mkdtemp())
        for t in ("0", "50", "120", "constant"):
            (d / t).mkdir()
        self.assertEqual(C.latest_time(d).name, "120")
        (d / "system").mkdir()
        (d / "system" / "controlDict").write_text("endTime         100;\nwriteInterval   100;\n")
        C._set_end_time(d, 220, True)
        t = (d / "system" / "controlDict").read_text()
        self.assertIn("endTime         220;", t)
        self.assertIn("writeInterval   44;", t)


def closed_meta():
    walls = ["wall_mx", "wall_px", "wall_my", "wall_py", "wall_mz", "wall_pz"]
    return {"flow": "closed", "patches": walls, "ports": {}, "inlet_inward": [1, 0, 0], "dh_m": 0.05,
            "dh_min_m": 0.05, "location_in_mesh": [0.001, 0.002, 0.003], "bbox_min": [-0.025] * 3,
            "bbox_max": [0.025] * 3, "volume_m3": 1.25e-4, "surface_area_m2": 0.015, "longest_edge_m": 0.05,
            "patch_area": {w: 0.0025 for w in walls}, "surface_file": "domain.stl", "surface_name": "domain"}


def _no_placeholders(tc, d):
    for f in d.rglob("*"):
        if f.is_file():
            tc.assertNotIn("{{", f.read_text(), str(f))


class TestBuoyancy(unittest.TestCase):
    def test_parsers(self):
        self.assertEqual(PH.parse_gravity("-z"), [0.0, 0.0, -PH.G0])
        self.assertEqual(PH.parse_gravity("0,0,-9.81"), [0.0, 0.0, -9.81])
        self.assertEqual(PH.parse_wall_t_map("-x=310,+x=290"), {"wall_mx": 310.0, "wall_px": 290.0})
        for bad in ("-q", "1,2"):
            with self.subTest(bad=bad), self.assertRaises(CFDError):
                PH.parse_gravity(bad)
        with self.assertRaises(CFDError):
            PH.parse_wall_t_map("-x=abc")

    def test_closed_render_and_rules(self):
        m = closed_meta()
        cfg = C.RunConfig(source="", flow="closed", bc="none", vel=None, gravity="-z",
                          wall_t_map="-x=297,+x=289", turb="laminar")
        d = Path(tempfile.mkdtemp())
        phys = C.setup_case(d, m, cfg, C.plan_mesh(m, cfg), 1, False)
        self.assertEqual(phys["prof"]["app"], "buoyantSimpleFoam")
        self.assertIn("fixedFluxPressure", (d / "0.orig" / "p_rgh").read_text())
        t = (d / "0.orig" / "T").read_text()
        self.assertIn("297", t)
        self.assertIn("289", t)
        self.assertIn("-9.80665", (d / "constant" / "g").read_text())
        self.assertIn("pwall_wall_mz", (d / "system" / "controlDict").read_text())
        _no_placeholders(self, d)
        sc = PH.buoyancy_scale(m, cfg)
        self.assertGreater(sc["ra"], 1e4)
        for bad in (dict(gravity=""), dict(bc="velocity", vel=1.0)):
            c2 = C.RunConfig(**{**dict(source="", flow="closed", bc="none", vel=None, gravity="-z",
                                       wall_t_map="-x=297,+x=289"), **bad})
            with self.subTest(bad=bad), self.assertRaises(CFDError):
                PH.validate_options(c2, m, PH.solver_profile(c2, m))

    def test_nusselt(self):
        m = closed_meta()
        cfg = C.RunConfig(source="", flow="closed", bc="none", gravity="-z", wall_t_map="-x=300,+x=290")
        g = PH.gas_props(cfg)
        k = g["mu"] * g["cp"] / g["Pr"]
        q = 4.0 * 0.0025 * k * 10 / 0.05     # Nu = 4
        out = R._nusselt({"wall_mx": q, "wall_px": -q}, m, cfg, g)
        self.assertAlmostEqual(out["nusselt"], 4.0, places=6)
        self.assertAlmostEqual(out["nusselt_cold"], 4.0, places=6)
        self.assertEqual(out["nusselt_patch"], "wall_mx")


class TestAmiVofCavitation(unittest.TestCase):
    def test_ami_render(self):
        from test_phase8 import external_meta
        m = external_meta()
        cfg = C.RunConfig(source="", vel=1.0, flow="external", turb="laminar", rot_rpm=100, rot_axis="z",
                          rot_mode="ami")
        d = Path(tempfile.mkdtemp())
        phys = C.setup_case(d, m, cfg, C.plan_mesh(m, cfg), 1, False)
        self.assertTrue(phys["prof"]["transient"])
        self.assertIn("rotatingMotion", (d / "constant" / "dynamicMeshDict").read_text())
        self.assertIn("cyclicAMI", (d / "system" / "createBafflesDict").read_text())
        self.assertIn("movingWallVelocity", (d / "0.orig" / "U").read_text())
        self.assertFalse((d / "constant" / "MRFProperties").exists())
        _no_placeholders(self, d)

    def test_vof_render_and_rules(self):
        m = closed_meta()
        cfg = C.RunConfig(source="", flow="closed", bc="none", vel=None, gravity="-z", turb="laminar",
                          vof="box=-30,-30,-30,30,30,0", transient=True, end_time=0.1)
        d = Path(tempfile.mkdtemp())
        phys = C.setup_case(d, m, cfg, C.plan_mesh(m, cfg), 1, False)
        self.assertEqual(phys["prof"]["app"], "interFoam")
        self.assertIn("boxToCell", (d / "system" / "setFieldsDict").read_text())
        self.assertIn("(0.03 0.03 0)", (d / "system" / "setFieldsDict").read_text())
        cd = (d / "system" / "controlDict").read_text()
        self.assertIn("maxAlphaCo", cd)
        self.assertIn("liquidVolume", cd)
        self.assertTrue((d / "0.orig" / "alpha.water").exists())
        _no_placeholders(self, d)
        bad = C.RunConfig(source="", flow="closed", bc="none", vof="box=0,0,0,1,1,1")
        with self.assertRaises(CFDError):
            PH.validate_options(bad, m, PH.solver_profile(bad, m))
        with self.assertRaises(CFDError):
            PH.parse_vof("box=1,2", 1e-3)

    def test_vapor_pressure_and_hash(self):
        self.assertAlmostEqual(PH.vapor_pressure("water", 293.15), 2339, delta=40)
        self.assertAlmostEqual(PH.vapor_pressure("water", 373.15), 101325, delta=1500)
        self.assertIsNone(PH.vapor_pressure("air", 293.15))
        self.assertAlmostEqual(V.vof_dp_ref(6.25e-5, 0.05), 9.80665 * (998 * 0.025 + 1.2 * 0.025), places=6)
        with tempfile.NamedTemporaryFile(suffix=".stl", delete=False) as f:
            f.write(b"solid a\nendsolid a\n")
        a = C.run_hash(C.RunConfig(source=f.name, vel=1))
        b = C.run_hash(C.RunConfig(source=f.name, vel=1, gravity="", wall_t_map="", rot_mode="mrf", vof=""))
        self.assertEqual(a, b)
        self.assertNotEqual(a, C.run_hash(C.RunConfig(source=f.name, vel=1, rot_mode="ami")))


class TestCHT(unittest.TestCase):
    def test_solid_parse(self):
        self.assertEqual(PH.parse_solid("alüminyum")["k"], 202.4)
        self.assertEqual(PH.parse_solid("k=16,rho=7900,cp=500")["cp"], 500.0)
        for bad in ("unobtainium", "k=-1"):
            with self.subTest(bad=bad), self.assertRaises(CFDError):
                PH.parse_solid(bad)
        self.assertAlmostEqual(V.whitaker_nu(100), 6.615, places=2)

    def test_render_and_split_layout(self):
        from test_phase8 import external_meta
        m = external_meta()
        cfg = C.RunConfig(source="", vel=0.03, flow="external", turb="laminar", solid="steel", solid_q=2.0)
        prof = PH.solver_profile(cfg, m)
        PH.validate_options(cfg, m, prof)
        self.assertEqual(prof["app"], "chtMultiRegionSimpleFoam")
        d = Path(tempfile.mkdtemp())
        plan = C.plan_mesh(m, cfg)
        C.setup_case(d, m, cfg, plan, 1, False)
        self.assertIn("cellZoneInside inside;", (d / "system" / "snappyHexMeshDict").read_text())
        self.assertIn("invert", (d / "system" / "topoSetDict").read_text())
        for sub in ("solid", "fluid"):
            (d / "constant" / sub / "polyMesh").mkdir(parents=True)
        C.setup_case(d, m, cfg, plan, 1, False)
        self.assertIn("turbulentTemperatureCoupledBaffleMixed", (d / "0.orig" / "fluid" / "T").read_text())
        self.assertIn("solid_to_fluid", (d / "0.orig" / "solid" / "T").read_text())
        self.assertIn("16.2", (d / "constant" / "solid" / "thermophysicalProperties").read_text())
        self.assertIn("(2 0)", (d / "system" / "solid" / "fvOptions").read_text())
        self.assertTrue((d / "system" / "fluid" / "fvSolution").exists())
        self.assertFalse((d / "0.orig" / "U").exists())
        cd = (d / "system" / "controlDict").read_text()
        self.assertIn("fluid_to_solid", cd)
        self.assertNotIn("region          fluid;\n        region", cd)
        _no_placeholders(self, d)
        for bad in (dict(flow="internal"), dict(transient=True), dict(gravity="-z"), dict(wall_t=350.0)):
            c2 = C.RunConfig(**{**dict(source="", vel=0.03, flow="external", solid="steel"), **bad})
            with self.subTest(bad=bad), self.assertRaises(CFDError):
                PH.validate_options(c2, m if c2.flow == "external" else {**m, "flow": "internal"},
                                    PH.solver_profile(c2, m))
