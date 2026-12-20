"""`forge.py validate`: the measured numbers of a built prototype against what the toolchain predicted.

Seams under test
  * validate.compare(predicted, measurements, tolerance)   rows and a verdict, from plain dicts
  * `forge.py validate`                                     files in, table and exit status out
  * the report                                              a "Measured against predicted" section from validation.json
Every expectation is a hand calculation on small numbers; nothing here runs a simulation.

Run:  python3 -m unittest tests.test_validate
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from forgelib import validate  # noqa: E402

FORGE = str(ROOT / "scripts" / "forge.py")
PREDICTED = {"static.max_disp_mm": 1.0, "static.sf_p99": 3.0, "modal.f1_Hz": 400.0, "cad.mass_g": 13.5}


def row(measured, metric="static.max_disp_mm", **extra):
    out = validate.compare(PREDICTED, [dict(metric=metric, value=measured, **extra)])
    return out["rows"][0], out["summary"]


class Compare(unittest.TestCase):
    def test_a_measurement_within_the_tolerance_agrees_and_the_error_is_relative_to_the_measurement(self):
        """Predicted 1.0 mm, measured 1.05 mm: (1.0 - 1.05) / 1.05 = -4.76 %, inside the default 15 %."""
        r, summary = row(1.05)
        self.assertTrue(r["agrees"])
        self.assertAlmostEqual(r["error_pct"], -4.7619, places=3)
        self.assertEqual(summary["n"], 1)
        self.assertEqual(summary["n_agree"], 1)

    def test_a_measurement_far_from_the_prediction_disagrees(self):
        r, summary = row(2.0)                                     # the part bends twice as far as predicted
        self.assertFalse(r["agrees"])
        self.assertAlmostEqual(r["error_pct"], -50.0, places=6)
        self.assertEqual(summary["n_agree"], 0)

    def test_measurement_uncertainty_widens_the_band_by_its_own_size(self):
        """|1.0 - 1.30| = 0.30. The band is 15 % of 1.30 = 0.195, so it fails; with +-0.2 mm on the gauge the band is
        0.195 + 0.2 = 0.395 and it agrees."""
        self.assertFalse(row(1.30)[0]["agrees"])
        self.assertTrue(row(1.30, uncertainty=0.2)[0]["agrees"])

    def test_a_tolerance_can_be_set_for_everything_or_for_one_row(self):
        self.assertTrue(validate.compare(PREDICTED, [{"metric": "static.max_disp_mm", "value": 1.3}],
                                         tolerance=0.30)["rows"][0]["agrees"])
        self.assertFalse(validate.compare(PREDICTED, [{"metric": "static.max_disp_mm", "value": 1.05,
                                                       "tolerance": 0.02}])["rows"][0]["agrees"])


class Direction(unittest.TestCase):
    def test_a_displacement_the_model_under_predicts_is_an_optimistic_model(self):
        r, summary = row(2.0)
        self.assertEqual(r["worse"], "higher")
        self.assertTrue(r["optimistic"])
        self.assertEqual(summary["optimistic"], ["static.max_disp_mm"])
        self.assertIn("optimistic", summary["verdict"])

    def test_a_displacement_the_model_over_predicts_is_pessimistic_not_optimistic(self):
        r, summary = row(0.5)                                     # stiffer in reality than the model says
        self.assertFalse(r["agrees"])
        self.assertFalse(r["optimistic"])
        self.assertEqual(summary["optimistic"], [])

    def test_a_safety_factor_the_model_over_predicts_is_optimistic(self):
        r, _ = row(1.5, metric="static.sf_p99")                   # predicted 3.0, the real part has half of it
        self.assertEqual(r["worse"], "lower")
        self.assertTrue(r["optimistic"])

    def test_a_frequency_has_no_unsafe_side_and_a_named_probe_needs_a_direction(self):
        self.assertIsNone(row(300.0, metric="modal.f1_Hz")[0]["optimistic"])
        predicted = {"static.probe.tip": 100.0}
        for worse, expected in (("higher", True), ("lower", False)):
            r = validate.compare(predicted, [{"metric": "static.probe.tip", "value": 200.0, "worse": worse}])["rows"][0]
            self.assertEqual(r["optimistic"], expected, worse)


class BadInput(unittest.TestCase):
    def test_an_unknown_metric_is_refused_with_the_closest_names(self):
        with self.assertRaisesRegex(ValueError, "static.max_disp_mm"):
            validate.compare(PREDICTED, [{"metric": "static.max_dispmm", "value": 1.0}])

    def test_a_measurement_must_be_a_finite_number(self):
        for bad in ("x", None, float("nan")):
            with self.assertRaises(ValueError, msg=repr(bad)):
                validate.compare(PREDICTED, [{"metric": "cad.mass_g", "value": bad}])

    def test_nothing_to_compare_is_refused(self):
        with self.assertRaises(ValueError):
            validate.compare(PREDICTED, [])

    def test_a_zero_measurement_agrees_only_inside_its_uncertainty(self):
        predicted = {"static.probe.x": 0.02}
        self.assertFalse(validate.compare(predicted, [{"metric": "static.probe.x", "value": 0.0}])["rows"][0]["agrees"])
        self.assertTrue(validate.compare(predicted, [{"metric": "static.probe.x", "value": 0.0,
                                                      "uncertainty": 0.05}])["rows"][0]["agrees"])


class Verdict(unittest.TestCase):
    def test_the_summary_counts_agreement_and_names_the_worst_row(self):
        out = validate.compare(PREDICTED, [{"metric": "cad.mass_g", "value": 13.6},
                                           {"metric": "static.max_disp_mm", "value": 2.0},
                                           {"metric": "modal.f1_Hz", "value": 390.0}])
        s = out["summary"]
        self.assertEqual((s["n"], s["n_agree"]), (3, 2))
        self.assertEqual(s["worst_metric"], "static.max_disp_mm")
        self.assertAlmostEqual(s["worst_error_pct"], -50.0, places=6)
        self.assertIn("static.max_disp_mm", s["verdict"])

    def test_all_in_agreement_says_so_with_the_band_used(self):
        s = validate.compare(PREDICTED, [{"metric": "cad.mass_g", "value": 13.6}])["summary"]
        self.assertIn("agreed", s["verdict"])
        self.assertIn("15", s["verdict"])


def forge(*args):
    return subprocess.run([sys.executable, FORGE, "validate"] + list(args), cwd=str(ROOT), capture_output=True,
                          text=True, timeout=120)


class Command(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "result.json").write_text(json.dumps({"ok": True, "metrics": PREDICTED, "cases": {}}))

    def tearDown(self):
        self.tmp.cleanup()

    def measured(self, rows, name="measured.json"):
        path = self.dir / name
        path.write_text(json.dumps({"measurements": rows}))
        return str(path)

    def run_cli(self, rows, *extra):
        return forge("--result", str(self.dir / "result.json"), "--measured", self.measured(rows), *extra)

    def test_agreement_gives_exit_0_and_writes_validation_json_next_to_the_result(self):
        r = self.run_cli([{"metric": "cad.mass_g", "value": 13.6}])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        saved = json.loads((self.dir / "validation.json").read_text())
        self.assertEqual(saved["summary"]["n_agree"], 1)
        self.assertIn("cad.mass_g", r.stdout)

    def test_disagreement_gives_exit_1_and_a_line_to_save_the_lesson(self):
        r = self.run_cli([{"metric": "static.max_disp_mm", "value": 2.0, "note": "dial gauge at the tip"}])
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("optimistic", r.stdout)
        self.assertIn("learn lessons add", r.stdout)

    def test_a_csv_file_works_like_the_json_file(self):
        path = self.dir / "measured.csv"
        path.write_text("metric,value,uncertainty,note\ncad.mass_g,13.6,0.1,kitchen scale\n")
        r = forge("--result", str(self.dir / "result.json"), "--measured", str(path), "--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads(r.stdout)["rows"][0]["uncertainty"], 0.1)

    def test_an_unknown_metric_or_missing_file_is_an_error_not_a_traceback(self):
        r = self.run_cli([{"metric": "static.max_dispmm", "value": 1.0}])
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertIn("static.max_disp_mm", r.stdout)
        r = forge("--result", str(self.dir / "result.json"), "--measured", str(self.dir / "nope.json"))
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stdout + r.stderr)


class ReportSection(unittest.TestCase):
    def test_the_report_shows_measured_against_predicted_when_validation_json_exists(self):
        import argparse
        import trimesh
        from forgelib import report
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            trimesh.creation.box().export(root / "part.stl")
            (root / "result.json").write_text(json.dumps({"ok": True, "files": {"stl": "part.stl"},
                                                         "metrics": PREDICTED, "cases": {}}))
            validation = validate.compare(PREDICTED, [{"metric": "static.max_disp_mm", "value": 2.0,
                                                       "note": "dial gauge at the tip"}])
            (root / "validation.json").write_text(json.dumps(validation))
            note = root / "notes.md"
            note.write_text("Notes.")
            args = argparse.Namespace(run=root, notes=[note], title="Test model", netlist=None, spice=[], image=[])
            static = root / "print.html"
            html = report.compose(args, print_source=static)
            for view in (html, static.read_text()):
                for text in ("Measured against predicted", "static.max_disp_mm", "dial gauge at the tip", "optimistic"):
                    self.assertTrue(text in view, "%r is missing from the report" % text)

    def test_without_measurements_the_report_says_nothing_was_measured(self):
        import argparse
        import trimesh
        from forgelib import report
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            trimesh.creation.box().export(root / "part.stl")
            (root / "result.json").write_text(json.dumps({"ok": True, "files": {"stl": "part.stl"}, "metrics": {}, "cases": {}}))
            note = root / "notes.md"
            note.write_text("Notes.")
            args = argparse.Namespace(run=root, notes=[note], title="Test model", netlist=None, spice=[], image=[])
            html = report.compose(args)
            self.assertTrue("Measured against predicted" in html)
            self.assertTrue("No measurements" in html)


if __name__ == "__main__":
    unittest.main()
