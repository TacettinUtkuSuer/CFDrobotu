"""Asistan (core/assistant.py): Türkçe çözümleme, sorular, karar, karşılaştırma, yorum. OpenFOAM gerekmez."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import assistant as A  # noqa: E402


def _end(area, holed=False, frac=0.5):
    return {"n": 1, "area": area, "holed": holed, "box_frac": frac, "port_area": area}


PIPE = {"kind": "step", "ends": {"+x": _end(314.16, frac=0.785), "-x": _end(314.16, frac=0.785)},
        "bbox_min": [0, -10, -10], "bbox_max": [200, 10, 10], "volume": 62831.0, "area": 13194.0}
SPHERE = {"kind": "step", "ends": {}, "bbox_min": [-30, -30, -30], "bbox_max": [30, 30, 30], "volume": 1.0,
          "area": 11309.0}
BOX = {"kind": "step", "ends": {d: _end(2500.0, frac=1.0) for d in A.DIRS}, "bbox_min": [-25] * 3,
       "bbox_max": [25] * 3, "volume": 125000.0, "area": 15000.0}
MANIFOLD = {"kind": "step", "ends": {"-x": _end(201.0, True, .04), "+y": _end(314.0, True, .05),
                                     "-y": _end(314.0, True, .05)},
            "bbox_min": [0, -60, -12], "bbox_max": [112, 60, 12], "volume": 1.0, "area": 26704.0}


def flow(text, probe, src="geometries/x.step", unknown=True):
    st = A.set_probe(A.add_message(A.new_state(), text), src, probe)
    n = 0
    while unknown and A.questions(st) and n < 20:
        st = A.answer_unknown(st, A.questions(st)[0]["id"])
        n += 1
    return st


class TestParse(unittest.TestCase):
    def test_fold(self):
        self.assertEqual(A.fold("Işık İÇİNDE ğüşöç"), "isik icinde gusoc")

    def test_flow_rate_units(self):
        for txt, q, u in (("dakikada 30 litre su", 30, "lpm"), ("30 L/dk", 30, "lpm"), ("2,5 m³/saat hava", 2.5, "m3/h"),
                          ("0.2 kg/s", 0.2, "kg/s"), ("30 litre dakika", 30, "lpm")):
            f = A.parse_text(txt)["facts"]
            self.assertAlmostEqual(f["q"], q, msg=txt)
            self.assertEqual(f["qu"], u, msg=txt)

    def test_speed_pressure_temperature(self):
        f = A.parse_text("72 km/h rüzgâr")["facts"]
        self.assertAlmostEqual(f["vel"], 20.0)
        self.assertEqual(f["fluid"], "air")
        self.assertAlmostEqual(A.parse_text("2 bar basınç farkı")["facts"]["dp"], 2e5)
        self.assertNotIn("dp", A.parse_text("basınç kaybı 3 bar olur mu")["facts"])
        self.assertAlmostEqual(A.parse_text("hat basıncı 3 bar")["facts"]["p_op"], 3e5 + 101325)
        f = A.parse_text("giriş suyu 15 derece, boru yüzeyi 80 °C")["facts"]
        self.assertAlmostEqual(f["t_in"], 288.15)
        self.assertAlmostEqual(f["wall_t"], 353.15)

    def test_walls_with_directions(self):
        w = A.parse_text("sol duvar 40 derece sağ duvar 10 derece")["facts"]["walls"]
        self.assertEqual([(x["dir"], round(x["t"], 2)) for x in w], [("-x", 313.15), ("+x", 283.15)])

    def test_flow_type_and_goals(self):
        r = A.parse_text("Bu borudan su geçecek, basınç kaybını öğrenmek istiyorum")
        self.assertEqual((r["facts"]["flow"], r["facts"]["fluid"]), ("internal", "water"))
        self.assertIn("dp", r["goals"])
        self.assertEqual(A.parse_text("arabanın etrafından hava")["facts"]["flow"], "external")
        self.assertEqual(A.parse_text("kapalı kutu, doğal taşınım")["facts"]["flow"], "closed")
        self.assertIn("temp", A.parse_text("çipin sıcaklığı kaç olur")["goals"])

    def test_negation_and_scope(self):
        self.assertNotIn("rotating", A.parse_text("içinde dönen parça yok")["facts"])
        r = A.parse_text("yanma odasındaki akış")
        self.assertTrue(any(n.startswith("KAPSAM") for n in r["notes"]))

    def test_custom_liquid_and_rpm(self):
        f = A.parse_text("hidrolik yağ, pompa çarkı 1450 devir/dk")["facts"]
        self.assertEqual(f["fluid"], "custom")
        self.assertAlmostEqual(f["rpm"], 1450)
        self.assertTrue(f["rotating"])

    def test_vof_fill(self):
        f = A.parse_text("tank %30 dolu su, çalkalanma")["facts"]
        self.assertTrue(f["vof"])
        self.assertAlmostEqual(f["vof_frac"], 0.3)


class TestDialogue(unittest.TestCase):
    def test_pipe_asks_only_flow_amount(self):
        st = A.set_probe(A.add_message(A.new_state(), "Bu borudan su geçecek, basınç kaybını öğrenmek istiyorum"),
                         "geometries/p.step", PIPE)
        self.assertEqual([q["id"] for q in A.questions(st)], ["inflow"])
        st = A.answer(st, "inflow", 30, "lpm")
        self.assertTrue(A.ready(st))
        p = A.decide(st)
        s = p["settings"]
        self.assertEqual((s["flow"], s["fluid"], s["bc"], s["qu"], s["inlet_dir"], s["outlet_dir"]),
                         ("internal", "water", "flow", "lpm", "-x", "+x"))
        self.assertEqual(s["turb"], "kOmegaSST")   # Re ~ 32 000
        self.assertGreater(p["estimates"]["Re"], 2e4)
        self.assertIn("--flow-rate", A.to_args(s))

    def test_unknown_marks_assumed(self):
        st = flow("borudan su geçiyor", PIPE)
        p = A.decide(st)
        self.assertTrue(any("varsayılan" in a or "1" in a for a in p["assumptions"]))
        self.assertEqual(st["facts"]["vel"]["src"], "varsayıldı")

    def test_manifold_asks_inlet(self):
        st = A.set_probe(A.add_message(A.new_state(), "manifolda 20 m3/h hava, dağılım"), "g/m.step", MANIFOLD)
        self.assertEqual(A.questions(st)[0]["id"], "inlet_dir")
        st = A.answer(st, "inlet_dir", "-x")
        s = A.decide(st)["settings"]
        self.assertEqual(sorted(s["outlet_dir"].split(",")), ["+y", "-y"])

    def test_flow_conflict_question(self):
        st = A.set_probe(A.add_message(A.new_state(), "kapalı tank, doğal taşınım"), "g/m.step", MANIFOLD)
        self.assertEqual(A.questions(st)[0]["id"], "flow_conflict")

    def test_closed_cavity(self):
        st = flow("kapalı kutuda sol duvar 40 derece sağ duvar 10 derece", BOX)
        s = A.decide(st)["settings"]
        self.assertEqual((s["flow"], s["wall"], s["model"], s["turb"]), ("closed", "map", "compressible", "laminar"))
        self.assertEqual(s["wall_map"], "-x=313.15,+x=283.15")
        a = A.to_args(s)
        self.assertIn("--gravity", a)
        self.assertNotIn("--vel", a)

    def test_vof_tank(self):
        s = A.decide(flow("tank yarısı su dolu, çalkalanma", BOX))["settings"]
        self.assertEqual((s["model"], s["fluid"]), ("incompressible", "water"))
        self.assertTrue(s["vof"].startswith("box=") and s["vof"].endswith(",0"))

    def test_cht_and_highmach(self):
        s = A.decide(flow("alüminyum çip 5 W ısı üretiyor, etrafından 2 m/s hava, sıcaklığı?", SPHERE))["settings"]
        self.assertEqual((s["solid"], s["solid_q"], s["model"]), ("aluminum", 5.0, "compressible"))
        s = A.decide(flow("etrafından mach 2 süpersonik hava", SPHERE))["settings"]
        self.assertEqual((s["model"], s["turb"], s["bc_ext"]), ("highmach", "inviscid", "mach"))

    def test_laminar_low_re(self):
        s = A.decide(flow("borudan 0.05 m/s yağ geçiyor", PIPE))["settings"]
        self.assertEqual(s["turb"], "laminar")
        self.assertIn("--nu", A.to_args(s))

    def test_scale_question_when_ambiguous(self):
        tiny = dict(SPHERE, bbox_min=[-1, -1, -1], bbox_max=[1, 1, 1])
        st = A.set_probe(A.add_message(A.new_state(), "etrafından 5 m/s hava"), "g/t.step", tiny)
        self.assertIn("scale", [q["id"] for q in A.questions(st)])


class TestDiffAndInterpret(unittest.TestCase):
    def test_manual_fields_not_preselected(self):
        cur = {"turb": "laminar", "flow": "internal", "quality": "medium", "iters": 500}
        prop = {"turb": "kOmegaSST", "flow": "internal", "quality": "fine", "iters": 1000}
        rows = A.diff_rows(cur, prop, {"turb": "elle", "quality": "varsayılan", "iters": "hazır ayar"})
        by = {r["field"]: r for r in rows}
        self.assertNotIn("flow", by)
        self.assertFalse(by["turb"]["apply"])
        self.assertTrue(by["turb"]["manual"])
        self.assertTrue(by["quality"]["apply"])
        self.assertFalse(by["iters"]["apply"])
        self.assertTrue(A.conflict_warnings(cur, prop, {"turb": "elle"}))

    def test_float_equality_ignored(self):
        self.assertEqual(A.diff_rows({"vel": 2.0}, {"vel": 2.0000000001}, {}), [])

    def test_interpret_and_digest(self):
        summ = {"metrics": {"delta_p_total_pa": 1800.0, "flow_lpm": 30.0, "outlets": []},
                "settings": {"flow": "internal", "quality": "medium", "iters": 500},
                "confidence": {"score": 88}, "warnings": ["BACKFLOW: x"]}
        r = A.interpret(summ, ["dp"])
        self.assertIn("1 800", r["answer"][0])
        self.assertIn("güvenilir", r["confidence"])
        self.assertIn("ters akış", r["issues"][0])
        self.assertTrue(any(c.get("quality") == "fine" for _, c in r["next"]))
        d = A.parse_digest(["=== ERROR_DIGEST ===", "STAGE     : CAD", "CASE      : a",
                            "REASON    : UNIT_SANITY_CHECK: en uzun kenar 200 m", "LAST_LINES: -", "FIX_HINT  : --scale"])
        self.assertEqual(d["code"], "UNIT_SANITY_CHECK")
        self.assertEqual(A.explain_error(d["code"])["ask"], "scale")


if __name__ == "__main__":
    unittest.main()
