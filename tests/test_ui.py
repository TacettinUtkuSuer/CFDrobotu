"""Arayuz yardimcilari (Streamlit gerektirmez)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ui import components as ui  # noqa: E402


class TestUiComponents(unittest.TestCase):
    def test_turkish_number_format(self):
        self.assertEqual(ui.num(1.31745), "1,317")
        self.assertEqual(ui.num(16799), "16.799")
        self.assertEqual(ui.num(None), "—")
        self.assertIn("e-04", ui.num(6.4e-4))

    def test_progress_parsing(self):
        lines = ["  [CAD] geometri", "  [MESH] blockMesh", "  [SOLVE] iter   150  Ux 1e-3"]
        p = ui.parse_progress(lines, 500)
        self.assertEqual((p["stage"], p["iter"]), ("SOLVE", 150))
        self.assertAlmostEqual(p["frac"], 0.3)
        self.assertEqual(ui.parse_progress(["=== ERROR_DIGEST ==="], None)["state"], "error")
        self.assertEqual(ui.parse_progress(["[OPT 3/12] kesif"], None)["batch"], ("OPT", 3, 12))

    def test_note_and_escape(self):
        h = ui.note("YPLUS: <b>y+</b> yuksek")
        self.assertIn(">YPLUS<", h)
        self.assertNotIn("<b>", h)

    def test_dark_report_injects_css(self):
        self.assertIn("#0e0f11", ui.dark_report("<html><head></head><body></body></html>"))

    def test_css_exists(self):
        self.assertIn("--primary", ui.css())


if __name__ == "__main__":
    unittest.main()
