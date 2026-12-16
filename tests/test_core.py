"""OpenFOAM gerektirmeyen hızlı birim testleri:  python -m unittest discover -s tests -v"""
import csv
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import CFDError  # noqa: E402
from core import cfd as C  # noqa: E402
from core import report as R  # noqa: E402
import cfd_tool  # noqa: E402

CHECKMESH_OK = """
Mesh stats
    points:           70123
    cells:            64710
Checking geometry...
    Mesh non-orthogonality Max: 39.5 average: 6.1
    Non-orthogonality check OK.
    Max skewness = 1.27 OK.
Mesh OK.
"""
CHECKMESH_BAD = CHECKMESH_OK.replace("Max skewness = 1.27 OK.", "***Max skewness = 9.4, 12 highly skew faces") \
    .replace("Mesh OK.", "Failed 1 mesh checks.")


class TestWatchdog(unittest.TestCase):
    def setUp(self):
        self.w = C.make_watchdog(2.0)

    def test_trapfpe_banner_is_not_divergence(self):
        self.assertIsNone(self.w("trapFpe: Floating point exception trapping enabled (FOAM_SIGFPE)."))

    def test_fpe(self):
        self.assertIn("ıraksama", self.w("#0  Foam::error::printStack(Foam::Ostream&) Floating point exception"))

    def test_nan_residual(self):
        self.assertIn("NaN", self.w("smoothSolver:  Solving for Ux, Initial residual = nan, Final residual = nan"))

    def test_continuity_blowup(self):
        line = "time step continuity errors : sum local = %s, global = 1, cumulative = 3"
        # başlangıçta (ilk ~30 iterasyon) büyük süreklilik hatası doğal: sıkıştırılabilir çözücü toparlanır
        self.assertIsNone(self.w(line % "3.2"))
        self.assertIn("süreklilik", self.w(line % "5e3"))
        self.assertIn("ıraksama", self.w(line % "nan"))
        for _ in range(100):
            self.w(line % "0.001")
        self.assertIn("süreklilik", self.w(line % "12.5"))
        self.assertIsNone(self.w("time step continuity errors : sum local = 0.0019, global = -4e-06, cumulative = 0"))

    def test_velocity_blowup(self):
        self.assertIn("max|U|", self.w("    max(mag(U)) = 3.1e+05 in cell 1 at location (0 0 0)"))
        self.assertIsNone(self.w("    max(mag(U)) = 2.07 in cell 7967 at location (0.19 0 0) on processor 1"))


class TestCheckMesh(unittest.TestCase):
    def test_ok(self):
        info = C.parse_checkmesh(CHECKMESH_OK.splitlines())
        self.assertEqual(info["cells"], 64710)
        self.assertFalse(info["bad"])

    def test_bad(self):
        info = C.parse_checkmesh(CHECKMESH_BAD.splitlines())
        self.assertTrue(info["failed"])
        self.assertTrue(info["bad"])


class TestCsvAtomic(unittest.TestCase):
    def test_excel_lock_goes_pending_then_merges(self):
        with tempfile.TemporaryDirectory() as td:
            main = Path(td) / "results.csv"
            R.append_result({"case_name": "a", "status": "OK"}, main=main, echo=lambda *_: None)
            real_replace = os.replace

            def locked(src, dst):
                if Path(dst) == main:
                    raise PermissionError("Excel kilidi")
                return real_replace(src, dst)
            with mock.patch("core.report.os.replace", side_effect=locked):
                out = R.append_result({"case_name": "b", "status": "OK"}, main=main, echo=lambda *_: None)
            self.assertTrue(out.endswith("results_pending.csv"))
            self.assertEqual([r["case_name"] for r in R._read_csv(main)], ["a"])
            self.assertGreater(R.merge_pending(main), 0)
            self.assertFalse((Path(td) / "results_pending.csv").exists())
            with open(main, newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual([r["case_name"] for r in rows], ["a", "b"])
            self.assertEqual(list(rows[0].keys()), R.CSV_COLUMNS)


class TestDigestAndCli(unittest.TestCase):
    def test_digest_has_five_fields(self):
        d = R.error_digest(CFDError("MESH", "sızıntı", hint="CAD'i kontrol et", last_lines=["a", "b", "c", "d"],
                                    code="MESH_LEAK"), "boru")
        lines = d.splitlines()
        self.assertEqual(len(lines), 6)
        for key, line in zip(("STAGE", "CASE", "REASON", "LAST_LINES", "FIX_HINT"), lines[1:]):
            self.assertTrue(line.startswith(key))
        self.assertIn("b | c | d", d)

    def test_negative_direction_args(self):
        argv = ["run", "x.step", "--vel", "2", "--inlet-dir", "-x", "--outlet-dir", "+y,-y", "--min", "-5,2"]
        out = cfd_tool.normalize_argv(argv)
        self.assertIn("--inlet-dir=-x", out)
        self.assertIn("--outlet-dir", out)
        self.assertIn("--min=-5,2", out)
        a = cfd_tool.build_parser().parse_args(out[:-1])
        self.assertEqual((a.inlet_dir, a.outlet_dir), ("-x", "+y,-y"))

    def test_render_rejects_missing_placeholder(self):
        with self.assertRaises(CFDError):
            C.render("a {{MISSING}} b", {})
        self.assertEqual(C.render("v={{X}}", {"X": 3}), "v=3")


class TestHashAndLock(unittest.TestCase):
    def test_step_timestamp_ignored(self):
        with tempfile.TemporaryDirectory() as td:
            d1, d2 = Path(td) / "1", Path(td) / "2"
            d1.mkdir()
            d2.mkdir()
            (d1 / "a.step").write_bytes(b"ISO-10303-21;\nFILE_NAME('x','2026-01-01T00:00:00');\nDATA;#1=X;\n")
            (d2 / "a.step").write_bytes(b"ISO-10303-21;\nFILE_NAME('x','2027-05-05T11:11:11');\nDATA;#1=X;\n")
            h1 = C.run_hash(C.RunConfig(source=str(d1 / "a.step"), vel=2))
            self.assertEqual(h1, C.run_hash(C.RunConfig(source=str(d2 / "a.step"), vel=2)))
            self.assertNotEqual(h1, C.run_hash(C.RunConfig(source=str(d1 / "a.step"), vel=3)))
            (d2 / "a.step").write_bytes(b"ISO-10303-21;\nFILE_NAME('x','2027');\nDATA;#1=Y;\n")
            self.assertNotEqual(h1, C.run_hash(C.RunConfig(source=str(d2 / "a.step"), vel=2)))

    def test_lock_busy_and_release(self):
        with tempfile.TemporaryDirectory() as td:
            lp = Path(td) / "lock"
            with C.RunLock(path=lp) as lk:
                self.assertTrue(lp.exists())
                self.assertEqual(int(lk.holder()["pid"]), os.getpid())
            self.assertFalse(lp.exists())
            lp.write_text('{"pid": 999999, "ctime": 0}')
            with C.RunLock(path=lp):  # olu PID -> kilit devralinir
                pass


if __name__ == "__main__":
    unittest.main()
