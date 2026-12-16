"""Faz 7 testleri: geometri sadeleştirme (diş/radyus/pah/delik), paralel plan, çok vakalı kilit, çekirdek seçimi."""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

HAS_B123D = importlib.util.find_spec("build123d") is not None


def _thread(r_minor, r_major, pitch, z0, length):
    from build123d import Helix, Plane, Polygon, sweep
    h = Helix(pitch=pitch, height=length, radius=r_minor - 0.05, center=(0, 0, z0))
    d = r_major - r_minor + 0.05
    prof = Polygon((0, -0.42 * pitch), (d, -0.04 * pitch), (d, 0.04 * pitch), (0, 0.42 * pitch), align=None)
    return sweep(Plane(origin=h.position_at(0), x_dir=(1, 0, 0), z_dir=(0, 1, 0)) * prof, path=h, is_frenet=True)


def _solid(shape):
    from build123d import Solid
    s = shape.solids()[0]
    return s if isinstance(s, Solid) else Solid(s.wrapped)


@unittest.skipUnless(HAS_B123D, "build123d yok")
class TestSimplify(unittest.TestCase):
    def test_external_thread_filled_to_major_diameter(self):
        from build123d import Align, Cylinder
        from core.simplify import simplify
        bolt = _solid(Cylinder(4, 30, align=(Align.CENTER, Align.CENTER, Align.MIN)) + _thread(4.0, 5.0, 1.5, 3.0, 24.0))
        out, info = simplify(bolt, "auto")
        self.assertIsNotNone(info)
        self.assertEqual(info["threads"], 1)
        self.assertTrue(out.is_valid)
        self.assertLess(len(out.faces()), len(bolt.faces()))
        self.assertFalse(any("BSPLINE" in str(f.geom_type) for f in out.faces()))
        bb = out.bounding_box()
        self.assertAlmostEqual(bb.size.X, 10.0, delta=0.1)  # anma çapı M10

    def test_internal_thread_becomes_plain_bore(self):
        from build123d import Align, Cylinder
        from core.simplify import simplify
        base = (Align.CENTER, Align.CENTER, Align.MIN)
        tp = Cylinder(9, 50, align=base) - Cylinder(6, 50, align=base)
        tp = _solid(tp - _thread(6.0, 7.0, 1.5, 0.5, 8.0))
        out, info = simplify(tp, "auto")
        self.assertEqual(info["threads"], 1)
        self.assertEqual(len(out.faces()), 4)  # dış silindir + delik + iki uç: düz boru
        import math
        self.assertAlmostEqual(out.volume, math.pi * (81 - 36) * 50, delta=5.0)

    def test_small_features_full_mode_and_auto_keeps_holes(self):
        from build123d import Axis, Box, Cylinder, Pos, chamfer, fillet
        from core.simplify import simplify
        b = Box(40, 20, 10)
        b = chamfer(b.edges().group_by(Axis.Z)[-1], 0.3)
        b = fillet(b.edges().filter_by(Axis.Z), 0.3)
        for x in (-12, 0, 12):
            b = b - Pos(x, 0, 0) * Cylinder(0.4, 10)
        b = _solid(b)
        _, ia = simplify(b, "auto")
        self.assertEqual(ia["holes"], 0)
        self.assertGreater(ia["fillets"], 0)
        out, info = simplify(b, "full")
        self.assertEqual(info["holes"], 3)
        self.assertGreater(info["chamfers"], 0)
        self.assertEqual(len(out.faces()), 6)  # sade kutu
        self.assertLess(abs(info["volume_change_pct"]), 1.0)

    def test_plain_part_untouched(self):
        from build123d import Box
        from core.simplify import simplify
        b = _solid(Box(10, 10, 10))
        out, info = simplify(b, "full")
        self.assertIsNone(info)
        self.assertIs(out, b)


class TestCoresAndHash(unittest.TestCase):
    def test_auto_cores_scale_with_mesh(self):
        from core import cfd as C
        with mock.patch.object(C, "usable_cores", return_value=15):
            self.assertEqual(C.default_cores(30_000), 1)
            self.assertEqual(C.default_cores(100_000), 5)
            self.assertEqual(C.default_cores(5_000_000), 15)
            self.assertEqual(C.resolve_cores("6", 10), 6)

    def test_env_cap(self):
        from core import cfd as C
        with mock.patch.dict(os.environ, {"CFD_MAX_CORES": "2"}):
            self.assertLessEqual(C.usable_cores(), 2)

    def test_parallel_mesh_rule(self):
        from core import cfd as C
        cfg = C.RunConfig(source="x", vel=1)
        self.assertFalse(C.use_parallel_mesh(cfg, {"estimate": 500_000}, 1))
        self.assertFalse(C.use_parallel_mesh(cfg, {"estimate": 20_000}, 4))
        self.assertTrue(C.use_parallel_mesh(cfg, {"estimate": 200_000}, 4))
        cfg.mesh_parallel = "on"
        self.assertTrue(C.use_parallel_mesh(cfg, {"estimate": 1_000}, 2))
        cfg.mesh_parallel = "off"
        self.assertFalse(C.use_parallel_mesh(cfg, {"estimate": 900_000}, 8))

    def test_hash_defaults_keep_old_signatures(self):
        from core import cfd as C
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "a.stl"
            f.write_text("solid a\nendsolid a\n")
            a = C.RunConfig(source=str(f), vel=1)
            b = C.RunConfig(source=str(f), vel=1, mesh_parallel="on", cores=7)
            self.assertEqual(C.run_hash(a), C.run_hash(b))
            self.assertNotEqual(C.run_hash(a), C.run_hash(C.RunConfig(source=str(f), vel=1, simplify="off")))
            self.assertNotEqual(C.run_hash(a), C.run_hash(C.RunConfig(source=str(f), vel=1, simplify_size=0.5)))


class TestParallelPlanAndLock(unittest.TestCase):
    def _args(self, **kw):
        d = {"parallel": "auto", "quality": "fast", "cores": "auto"}
        d.update(kw)
        return Namespace(**d)

    def test_parallel_plan(self):
        import cfd_tool as T
        with mock.patch.object(T.C, "usable_cores", return_value=8):
            self.assertEqual(T.parallel_plan(self._args(), 1), (1, None))
            j, per = T.parallel_plan(self._args(parallel="4"), 10)
            self.assertEqual((j, per), (4, 2))
            j, per = T.parallel_plan(self._args(parallel="4", cores="3"), 2)
            self.assertEqual((j, per), (2, 3))
            self.assertEqual(T.parallel_plan(self._args(parallel="1"), 6), (1, None))
            j, _ = T.parallel_plan(self._args(quality="medium"), 10)
            self.assertLessEqual(j, 4)

    def test_lock_protects_all_parallel_cases(self):
        from core import cfd as C
        with tempfile.TemporaryDirectory() as td:
            lp = Path(td) / "l.lock"
            with C.RunLock(path=lp) as lk:
                for c in ("opt_e001", "opt_e002", "opt_e003"):
                    lk.set_case(c)
                info = json.loads(lp.read_text())
                self.assertEqual(C.active_cases(info), {"opt_e001", "opt_e002", "opt_e003"})
            self.assertFalse(lp.exists())

    def test_thread_prefixed_echo(self):
        import io
        from contextlib import redirect_stdout
        import cfd_tool as T
        buf = io.StringIO()
        with redirect_stdout(buf):
            T._TL.prefix = "[e002] "
            try:
                T.echo("  [MESH] blockMesh\nikinci satır")
            finally:
                T._TL.prefix = ""
            T.echo("düz")
        self.assertEqual(buf.getvalue().splitlines(), ["[e002]   [MESH] blockMesh", "[e002] ikinci satır", "düz"])


class TestTurkishProgress(unittest.TestCase):
    def test_parse_progress_accepts_turkish_and_ascii(self):
        from ui.components import parse_progress
        self.assertEqual(parse_progress(["+-- SONUÇ ----"], 10)["state"], "done")
        self.assertEqual(parse_progress(["+-- SONUC ----"], 10)["state"], "done")
        self.assertEqual(parse_progress(["+-- OPTİMİZASYON ÖZETİ ---"], 10)["state"], "done")
        self.assertEqual(parse_progress(["[e003] [OPT 2/6] (e003) dP = 1"], 10)["batch"], ("OPT", 2, 6))


if __name__ == "__main__":
    unittest.main()
