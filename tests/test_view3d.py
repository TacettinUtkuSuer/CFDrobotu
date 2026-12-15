"""3B onizleme / sonuc / akiskan hacmi cikarma testleri (plotly ve build123d varsa; Docker imajinda vardir)."""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

HAS_PLOTLY = importlib.util.find_spec("plotly") is not None
HAS_B123D = importlib.util.find_spec("build123d") is not None


def _cube():
    v = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]], float)
    f = np.array([[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6],
                  [1, 2, 6], [1, 6, 5], [0, 4, 7], [0, 7, 3]])
    return v, f


@unittest.skipUnless(HAS_PLOTLY, "plotly yok")
class TestView3d(unittest.TestCase):
    def test_preview_roundtrip_and_figure(self):
        from core import view3d as V
        from core.cad import _write_preview
        v, f = _cube()
        labels = np.array(["inlet", "inlet"] + ["wall"] * 8 + ["outlet", "outlet"], dtype=object)
        meta = {"flow": "internal", "bbox_min": [0, 0, 0], "bbox_max": [1e-3] * 3, "volume_m3": 1e-9,
                "surface_area_m2": 6e-6, "n_triangles": 12, "dh_m": 1e-3, "inlet_dir_used": "-z",
                "outlet_dirs_used": "-x", "ports": {
                    "inlet": {"center": [5e-4, 5e-4, 0], "normal_out": [0, 0, -1], "dh_m": 1e-3, "area_m2": 1e-6},
                    "outlet": {"center": [0, 5e-4, 5e-4], "normal_out": [-1, 0, 0], "dh_m": 1e-3, "area_m2": 1e-6}}}
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "pv.npz"
            _write_preview(str(p), v * 1e-3, f, labels, ["inlet", "outlet", "wall"], meta)
            d = V.load_preview(p)
            self.assertEqual(d["names"], ["inlet", "outlet", "wall"])
            fig = V.preview_figure(d)
            names = {t.name for t in fig.data}
            self.assertTrue({"inlet", "outlet", "wall"} <= names)
            self.assertEqual(len(V.preview_table(meta)), 2)
            out = V.export_html(p, Path(td) / "pv.html")
            self.assertIn("plotly", out.read_text()[:200000].lower())

    def test_result_figure_layers_and_symmetric_pressure(self):
        from core import view3d as V
        v, f = _cube()
        data = {"info": {"flow": "internal"}, "wall_v": v, "wall_f": f, "wall_p": np.linspace(-2, 5, 8),
                "s2_v": v, "s2_f": f, "s2_U": np.linspace(0, 3, 8), "s2_p": np.linspace(-1, 4, 8),
                "stream_v": np.array([[0, 0, 0], [1, 1, 1], [np.nan] * 3, [0, 1, 0], [1, 0, 1]], float),
                "stream_u": np.array([1, 2, np.nan, 2, 3], float)}
        self.assertEqual(V.available_layers(data), ["wall", "s2", "stream"])
        fig = V.result_figure(data, field="p", layers=["wall", "s2", "stream"], clip_pct=0)
        meshes = [t for t in fig.data if t.type == "mesh3d"]
        self.assertEqual(meshes[0].cmin, -meshes[0].cmax)  # basinc olcegi sifir merkezli
        self.assertEqual(sum(1 for t in fig.data if getattr(t, "showscale", False)), 1)  # tek renk cubugu
        fig = V.result_figure(data, field="U")
        self.assertTrue(any(t.type == "scatter3d" for t in fig.data))


@unittest.skipUnless(HAS_B123D, "build123d yok")
class TestExtractFluid(unittest.TestCase):
    def test_hollow_tube_gives_bore_volume(self):
        from build123d import Cylinder
        from core.cad import _extract_fluid
        tube = (Cylinder(radius=12, height=100) - Cylinder(radius=10, height=100)).solids()[0]
        fluid, info = _extract_fluid(tube, "auto")
        self.assertIsNotNone(info)
        self.assertEqual(info["openings"], 2)
        self.assertAlmostEqual(fluid.volume, np.pi * 10 ** 2 * 100, delta=np.pi * 100 * 100 * 0.01)

    def test_solid_fluid_volume_untouched_in_auto(self):
        from build123d import Cylinder
        from core.cad import _Fail, _extract_fluid
        rod = Cylinder(radius=10, height=100).solids()[0]
        same, info = _extract_fluid(rod, "auto")
        self.assertIsNone(info)
        self.assertIs(same, rod)
        with self.assertRaises(_Fail):
            _extract_fluid(rod, "on")


if __name__ == "__main__":
    unittest.main()
