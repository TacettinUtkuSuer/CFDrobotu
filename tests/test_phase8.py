"""Faz 8 testleri: sınır koşulları, gaz/model seçimi, şablon katmanları (tüm çözücüler), MRF, GCI, doğrulama referansları."""
import math
import re
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import CFDError  # noqa: E402
from core import cfd as C  # noqa: E402
from core import physics as PH  # noqa: E402


def internal_meta():
    return {"flow": "internal", "patches": ["inlet_1", "inlet_2", "outlet", "wall"],
            "ports": {"inlet_1": {"area_m2": 1e-4, "center": [0, 0, 0], "normal_out": [-1, 0, 0], "dh_m": 0.01},
                      "inlet_2": {"area_m2": 3e-4, "center": [0, 0.05, 0], "normal_out": [-1, 0, 0], "dh_m": 0.02},
                      "outlet": {"area_m2": 4e-4, "center": [0.2, 0, 0], "normal_out": [1, 0, 0], "dh_m": 0.02}},
            "inlet_inward": [1, 0, 0], "dh_m": 0.01, "dh_min_m": 0.01, "location_in_mesh": [0.1, 0, 0],
            "bbox_min": [0, -0.01, -0.01], "bbox_max": [0.2, 0.06, 0.01], "volume_m3": 4e-5,
            "surface_area_m2": 0.02, "longest_edge_m": 0.2, "surface_file": "domain.stl", "surface_name": "domain"}


def external_meta():
    return {"flow": "external", "patches": ["body"], "ports": {}, "flow_dir": [1, 0, 0], "aref_m2": 7.85e-5,
            "lref_m": 0.01, "location_in_mesh": [-0.03, 0, 0], "dh_m": 0.01, "char_min_m": 0.01,
            "body_center": [0, 0, 0], "bbox_min": [-0.005, -0.005, -0.02], "bbox_max": [0.005, 0.005, 0.02],
            "volume_m3": 3e-6, "surface_area_m2": 1.3e-3, "longest_edge_m": 0.04, "surface_file": "domain.stl",
            "surface_name": "domain"}


class TestParsing(unittest.TestCase):
    def test_flow_units(self):
        self.assertAlmostEqual(PH.parse_flow_rate("12lpm")[0], 2e-4)
        self.assertAlmostEqual(PH.parse_flow_rate("3.6 m3/h")[0], 1e-3)
        self.assertEqual(PH.parse_flow_rate("0.02kg/s"), (0.02, "mass"))
        self.assertEqual(PH.parse_flow_rate("5e-4")[1], "vol")
        for bad in ("abc", "-1lpm", "3 furlongs"):
            with self.assertRaises(CFDError):
                PH.parse_flow_rate(bad)

    def test_outlet_p(self):
        self.assertEqual(PH.parse_outlet_p("150"), {"*": 150.0})
        self.assertEqual(PH.parse_outlet_p("outlet_1=200, outlet_2=0"), {"outlet_1": 200.0, "outlet_2": 0.0})
        with self.assertRaises(CFDError):
            PH.parse_outlet_p("outlet_1=yüz")

    def test_vec(self):
        self.assertEqual(PH.parse_vec("-y"), [0, -1.0, 0])
        self.assertEqual(PH.parse_vec("1,2,3", 0.001), [0.001, 0.002, 0.003])


class TestGasAndModel(unittest.TestCase):
    def test_air_ideal_gas(self):
        g = PH.gas_props(C.RunConfig(source="", model="compressible"))
        self.assertAlmostEqual(g["rho"], 1.2041, places=3)
        self.assertAlmostEqual(g["gamma"], 1.40, places=2)
        self.assertAlmostEqual(g["c"], 343.2, delta=0.5)

    def test_helium_and_water(self):
        he = PH.gas_props(C.RunConfig(source="", fluid="he", model="compressible"))
        self.assertAlmostEqual(he["gamma"], 5 / 3, places=2)
        w = PH.gas_props(C.RunConfig(source="", fluid="water", model="compressible"))
        self.assertTrue(w["liquid"])
        self.assertEqual(w["rho"], 998.0)

    def test_auto_model(self):
        m = external_meta()
        for vel, want in ((10, "incompressible"), (150, "compressible"), (600, "highmach")):
            cfg = C.RunConfig(source="", vel=vel, model="auto", flow="external")
            self.assertEqual(PH.resolve_model(cfg, m)[0], want)
        cfg = C.RunConfig(source="", vel=1, wall_q=500)
        self.assertEqual(PH.resolve_model(cfg, internal_meta())[0], "compressible")

    def test_solver_apps(self):
        m = internal_meta()
        cases = [({}, "simpleFoam"), ({"transient": True}, "pimpleFoam"), ({"model": "compressible"}, "rhoSimpleFoam"),
                 ({"model": "compressible", "transient": True}, "rhoPimpleFoam"), ({"model": "highmach"}, "rhoCentralFoam")]
        for kw, app in cases:
            self.assertEqual(PH.solver_profile(C.RunConfig(source="", vel=2, **kw), m)["app"], app)

    def test_ref_velocity(self):
        m = internal_meta()
        cfg = C.RunConfig(source="", bc="flow_rate", flow_rate=4e-4)
        self.assertAlmostEqual(PH.ref_velocity(m, cfg), 1.0)
        cfg = C.RunConfig(source="", bc="pressure", dp=0.6)
        self.assertAlmostEqual(PH.ref_velocity(m, cfg), 1.0)

    def test_conflicting_options(self):
        m, e = internal_meta(), external_meta()
        bad = [(C.RunConfig(source="", bc="flow_rate", flow_rate=1e-3, flow="external", vel=None), e),
               (C.RunConfig(source="", vel=2, turb="inviscid"), m),
               (C.RunConfig(source="", vel=500, model="highmach", rot_rpm=100), m),
               (C.RunConfig(source="", vel=2, outlet_p="outlet_9=5"), m),
               (C.RunConfig(source="", vel=2, wall_t=300, wall_q=10, model="compressible"), m)]
        for cfg, meta in bad:
            with self.assertRaises(CFDError):
                PH.validate_options(cfg, meta, PH.solver_profile(cfg, meta))


class TestBoundaryValues(unittest.TestCase):
    def test_flow_rate_split_by_area(self):
        m = internal_meta()
        cfg = C.RunConfig(source="", bc="flow_rate", flow_rate=4e-4)
        v = PH.boundary_values(m, cfg, PH.solver_profile(cfg, m), [1, 0, 0])
        q = {k: float(x) for k, x in re.findall(r"(inlet_\d)\n\s*\{[^}]*volumetricFlowRate (\S+);", v["U_PATCH_BC"])}
        self.assertAlmostEqual(q["inlet_1"], 1e-4)
        self.assertAlmostEqual(q["inlet_2"], 3e-4)

    def test_mass_flow_compressible(self):
        m = internal_meta()
        cfg = C.RunConfig(source="", bc="flow_rate", flow_rate=0.01, flow_rate_kind="mass", model="compressible")
        v = PH.boundary_values(m, cfg, PH.solver_profile(cfg, m), [1, 0, 0])
        self.assertIn("massFlowRate    0.0025;", v["U_PATCH_BC"])

    def test_dp_kinematic_and_outlet_override(self):
        m = internal_meta()
        cfg = C.RunConfig(source="", bc="pressure", dp=120.0, outlet_p="outlet=30")
        v = PH.boundary_values(m, cfg, PH.solver_profile(cfg, m), [1, 0, 0])
        self.assertIn("totalPressure", v["P_INLET_BC"])
        self.assertIn("p0              uniform 100;", v["P_INLET_BC"])  # 120 Pa / 1.2
        self.assertIn("uniform 25;", v["P_PATCH_BC"])                     # 30 Pa / 1.2
        self.assertIn("pressureInletOutletVelocity", v["U_INLET_BC"])

    def test_compressible_absolute_pressure_and_wall_flux(self):
        m = internal_meta()
        cfg = C.RunConfig(source="", vel=2, model="compressible", wall_q=800, outlet_p="50", p_op=2e5)
        v = PH.boundary_values(m, cfg, PH.solver_profile(cfg, m), [2, 0, 0])
        self.assertEqual(v["P_DIMS"], "[1 -1 -2 0 0 0 0]")
        self.assertIn("uniform 200050;", v["P_OUTLET_BC"])
        self.assertIn("externalWallHeatFluxTemperature", v["T_WALL_BC"])
        self.assertEqual(v["THERMO_TYPE"], "heRhoThermo")

    def test_supersonic_external(self):
        m = external_meta()
        cfg = C.RunConfig(source="", vel=700, model="highmach", flow="external", turb="inviscid")
        v = PH.boundary_values(m, cfg, PH.solver_profile(cfg, m), [700, 0, 0])
        self.assertIn("fixedValue", v["P_INLET_BC"])
        self.assertIn("zeroGradient", v["P_OUTLET_BC"])
        self.assertEqual(v["U_WALL"], "slip")
        self.assertEqual(v["MU"], "0")
        self.assertEqual(v["THERMO_TYPE"], "hePsiThermo")


class TestTemplatesAllSolvers(unittest.TestCase):
    """Her çözücü katmanı eksiksiz render edilir (doldurulmamış {{...}} kalmaz) ve doğru dosyaları içerir."""

    def _setup(self, meta, **kw):
        cfg = C.RunConfig(source="", **kw)
        plan = C.plan_mesh(meta, cfg)
        d = Path(tempfile.mkdtemp())
        phys = C.setup_case(d, meta, cfg, plan, 2, False)
        return d, phys

    def test_render_matrix(self):
        mi, me = internal_meta(), external_meta()
        matrix = [
            (mi, {"vel": 2}, "simpleFoam", False),
            (mi, {"bc": "flow_rate", "flow_rate": 1e-3, "outlet_p": "outlet=10"}, "simpleFoam", False),
            (mi, {"bc": "pressure", "dp": 50, "transient": True}, "pimpleFoam", False),
            (mi, {"vel": 5, "model": "compressible", "wall_t": 350}, "rhoSimpleFoam", True),
            (mi, {"vel": 5, "model": "compressible", "transient": True, "turb": "laminar"}, "rhoPimpleFoam", True),
            (mi, {"bc": "pressure", "dp": 5e4, "model": "highmach", "turb": "laminar"}, "rhoCentralFoam", True),
            (me, {"vel": 686, "model": "highmach", "flow": "external", "turb": "inviscid"}, "rhoCentralFoam", True),
            (me, {"vel": 0.15, "flow": "external", "transient": True, "quasi2d": True, "turb": "laminar"},
             "pimpleFoam", False),
            (mi, {"vel": 1, "rot_rpm": 300, "rot_axis": "x", "rot_radius": 5}, "simpleFoam", False),
        ]
        for meta, kw, app, comp in matrix:
            with self.subTest(app=app, kw=kw):
                d, phys = self._setup(meta, **kw)
                cd = (d / "system" / "controlDict").read_text()
                self.assertIn(f"application     {app};", cd)
                for f in d.rglob("*"):
                    if f.is_file():
                        self.assertNotIn("{{", f.read_text(), f"{f}")
                self.assertEqual((d / "0.orig" / "T").exists(), comp)
                self.assertEqual((d / "constant" / "thermophysicalProperties").exists(), comp)
                self.assertEqual((d / "constant" / "transportProperties").exists(), not comp)
                self.assertEqual((d / "constant" / "MRFProperties").exists(), bool(kw.get("rot_rpm")))
                if kw.get("transient") or app == "rhoCentralFoam":
                    self.assertIn("adjustTimeStep  yes;", cd)
                    self.assertIn("fieldAverage", cd) if app != "rhoCentralFoam" else None

    def test_mrf_values(self):
        cfg = C.RunConfig(source="", vel=1, rot_rpm=600, rot_axis="z", rot_origin="0,0,0", rot_radius=10, rot_length=40)
        r = PH.rotor_values(internal_meta(), cfg, {})
        self.assertAlmostEqual(r["omega"], 20 * math.pi)
        self.assertAlmostEqual(r["radius"], 0.01)
        self.assertAlmostEqual(r["length"], 0.04)
        self.assertEqual(r["patch"], "wall_rotor")

    def test_quasi2d_plan(self):
        me = external_meta()
        plan = C.plan_mesh(me, C.RunConfig(source="", vel=0.15, flow="external", quasi2d=True))
        span = plan["hi"][2] - plan["lo"][2]
        self.assertAlmostEqual(span, 0.005, places=6)          # 0.5 D
        self.assertAlmostEqual(plan["aref_m2"], 0.01 * 0.005)  # D x açıklık
        self.assertEqual(plan["lift_ax"], 1)

    def test_mesh_scale(self):
        mi = internal_meta()
        p1 = C.plan_mesh(mi, C.RunConfig(source="", vel=1))
        p2 = C.plan_mesh(mi, C.RunConfig(source="", vel=1, mesh_scale=1.4))
        self.assertAlmostEqual(p2["d0"] / p1["d0"], 1.4)
        self.assertEqual((p1["lmin"], p1["lmax"]), (p2["lmin"], p2["lmax"]))


class TestHashCompat(unittest.TestCase):
    def test_new_defaults_do_not_change_hash(self):
        with tempfile.NamedTemporaryFile(suffix=".stl", delete=False) as fh:
            fh.write(b"solid x\nendsolid x\n")
        a = C.run_hash(C.RunConfig(source=fh.name, vel=2.0))
        b = C.run_hash(C.RunConfig(source=fh.name, vel=2.0, model="incompressible", bc="velocity", outlet_p=""))
        c = C.run_hash(C.RunConfig(source=fh.name, vel=2.0, model="compressible"))
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)


class TestReferences(unittest.TestCase):
    def test_taylor_maccoll_naca(self):
        from core.validation import taylor_maccoll
        r = taylor_maccoll(2.0, 15.0)
        self.assertAlmostEqual(r["beta_deg"], 33.9, delta=0.1)   # NACA 1135
        self.assertAlmostEqual(r["mach_cone"], 1.71, delta=0.02)

    def test_shah_limits(self):
        from core.validation import shah_fapp_re
        self.assertAlmostEqual(shah_fapp_re(10.0), 16.0, delta=0.1)  # tam gelişmiş: f Re = 16

    def test_colebrook_and_rotating_sphere(self):
        from core.validation import RS, colebrook_f, rotating_sphere_torque
        self.assertAlmostEqual(colebrook_f(1e5), 0.0180, delta=0.0003)
        self.assertAlmostEqual(rotating_sphere_torque(1.0, 1.0, 1.0), 8 * math.pi)
        self.assertAlmostEqual(RS["omega"] * RS["R"] ** 2 / RS["nu"], 0.1)

    def test_gci_textbook(self):
        from core.meshstudy import gci
        # Celik et al. (2008, ASME JFE) Tablo 1, 1. sütun (2B ağ): p = 1.53, f_ext = 6.1685, GCI = %2.2
        g = gci([6.063, 5.972, 5.863], [18000, 8000, 4500], dim=2)
        self.assertEqual(g["type"], "monoton")
        self.assertAlmostEqual(g["p"], 1.53, delta=0.02)
        self.assertAlmostEqual(g["f_ext"], 6.1685, delta=0.002)
        self.assertAlmostEqual(g["gci_fine_pct"], 2.2, delta=0.05)

    def test_strouhal_from_sine(self):
        from core.report import strouhal
        f, D, U = 2.5, 0.01, 0.15
        series = [(t / 1000, 0.3 * math.sin(2 * math.pi * f * t / 1000)) for t in range(0, 8000)]
        st, rms = strouhal(series, 2.0, D, U)
        self.assertAlmostEqual(st, f * D / U, delta=0.002)
        self.assertAlmostEqual(rms, 0.3 / math.sqrt(2), delta=0.01)


class TestCli(unittest.TestCase):
    def _ns(self, **kw):
        base = dict(vel=None, mach=None, flow_rate=None, dp=None, dp_type="total", fluid="air", t_in=293.15,
                    p_op=101325.0, gas_mw=None, gas_cp=None)
        base.update(kw)
        return Namespace(**base)

    def test_bc_fields(self):
        import cfd_tool as T
        self.assertEqual(T.bc_fields(self._ns(flow_rate="6lpm"))["bc"], "flow_rate")
        self.assertAlmostEqual(T.bc_fields(self._ns(mach=2.0))["vel"], 686.5, delta=1.0)
        with self.assertRaises(CFDError):
            T.bc_fields(self._ns(vel=2, dp=100))
        with self.assertRaises(CFDError):
            T.bc_fields(self._ns())


class TestDatParse(unittest.TestCase):
    def test_moment_dat_space_separated(self):
        import tempfile
        from core.report import parse_dat
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "postProcessing" / "forces_rotor" / "0"
            d.mkdir(parents=True)
            (d / "moment.dat").write_text(
                "# Moment\n# CofR          : (0 0 0)\n#\n"
                "# Time          \ttotal_x total_y total_z\tpressure_x pressure_y pressure_z\n"
                "1                -5.0e-06 1.0e-08 -2.0e-08 -1.0e-09 4.0e-09 -1.0e-08\n"
                "2                -6.5e-07 1.0e-08 -2.0e-08 -1.0e-09 4.0e-09 -1.0e-08\n")
            (d / "force.dat").write_text("# Time\ttotal_x\n1\t9\n")
            cols, rows = parse_dat(Path(td), "forces_rotor", "moment")
            self.assertEqual(cols[:4], ["Time", "total_x", "total_y", "total_z"])
            self.assertAlmostEqual(rows[-1][1], -6.5e-07)
            self.assertEqual(len(rows), 2)


if __name__ == "__main__":
    unittest.main()
