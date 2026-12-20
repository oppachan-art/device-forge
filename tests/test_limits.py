"""Per-design limit warnings (`forgelib.limits`, `forge.py limits`).

Seams under test
  * limits.scan(result=, netlist=, text=)   findings for one design: dicts with severity, code, limit, message
  * `forge.py limits`                       the text, json and exit status a person or a script sees
Every case is a small hand-made input (a result.json, a netlist, a sentence) with a known answer; nothing here
runs a simulation.

Run:  python3 -m unittest tests.test_limits
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from forgelib import limits  # noqa: E402

FORGE = str(ROOT / "scripts" / "forge.py")


def codes(found):
    return {f["code"] for f in found}


class ElectricalLimits(unittest.TestCase):
    def test_high_voltage_rail_is_flagged(self):
        nl = {"rails": {"GND": {"vmax": 0.0, "ground": True}, "HV": {"vmin": 0, "vmax": 60.0}}, "nets": {}, "parts": {}}
        self.assertIn("L01", codes(limits.scan(netlist=nl)))

    def test_low_voltage_rail_is_not_flagged(self):
        nl = {"rails": {"3V3": {"vmax": 3.3}}, "nets": {"3V3": []}, "parts": {}}
        self.assertNotIn("L01", codes(limits.scan(netlist=nl)))

    def test_usb_nets_and_radio_parts_are_flagged(self):
        nl = {"rails": {}, "nets": {"USB_DP": [], "USB_DM": []},
              "parts": {"U1": {"value": "ESP32-C3", "mpn": "", "footprint": "QFN-32"}}}
        got = codes(limits.scan(netlist=nl))
        self.assertTrue({"L03", "L04"} <= got)

    def test_mains_net_is_a_safety_limit(self):
        nl = {"rails": {}, "nets": {"AC_L": [], "AC_N": []}, "parts": {}}
        self.assertIn("L02", codes(limits.scan(netlist=nl)))

    def test_audio_line_nets_are_not_mistaken_for_mains(self):
        nl = {"rails": {}, "nets": {"LINE_IN_L": [], "LINE_IN_R": [], "HEADLINE": []}, "parts": {}}
        self.assertNotIn("L02", codes(limits.scan(netlist=nl)))
        self.assertIn("L02", codes(limits.scan(netlist={"rails": {}, "nets": {"LINE": [], "NEUTRAL": []}, "parts": {}})))

    def test_multi_cell_battery_rail_is_flagged(self):
        nl = {"rails": {"VBAT": {"vmax": 16.8}}, "nets": {}, "parts": {}}
        self.assertIn("L05", codes(limits.scan(netlist=nl)))

    def test_packages_are_listed_as_a_note(self):
        nl = {"rails": {}, "nets": {}, "parts": {"R1": {"footprint": "R_0603"}}}
        found = limits.scan(netlist=nl)
        self.assertIn("R_0603", [f for f in found if f["code"] == "L06"][0]["message"])

    def test_the_shipped_example_netlist_is_a_low_voltage_board_with_notes_only(self):
        """The sensor node (3.0 to 4.2 V, I2C and a programming pin, no radio) has nothing at LIMIT level
        except what its nets say: SCL/SDA are not high-speed, so it must give notes and no limits."""
        nl = json.loads((ROOT / "examples" / "sensor_node" / "netlist.json").read_text())
        found = limits.scan(netlist=nl)
        self.assertEqual([f for f in found if f["severity"] == "LIMIT"], [], found)
        self.assertTrue({"L06", "L07"} <= codes(found))


class MechanicalLimits(unittest.TestCase):
    def result(self, **kw):
        base = {"metrics": {"cad.volume_mm3": 1000.0, "cad.area_mm2": 1000.0, "cad.bbox_x": 100, "cad.bbox_y": 50,
                            "cad.bbox_z": 10},
                "cases": {"load": {"type": "static", "material": {"name": "Al6061-T6"},
                                   "conditions": {"loads": []}}}}
        base["metrics"].update(kw.get("metrics", {}))
        return base

    def test_thin_walled_large_part(self):
        self.assertIn("L10", codes(limits.scan(result=self.result())))     # t = 2 mm, diagonal 112 mm

    def test_thick_part_is_not_flagged(self):
        r = self.result(metrics={"cad.volume_mm3": 50000.0})
        self.assertNotIn("L10", codes(limits.scan(result=r)))

    def test_slender_part_without_buckling_case(self):
        r = self.result(metrics={"cad.bbox_x": 200, "cad.bbox_y": 10, "cad.bbox_z": 10})
        self.assertIn("L11", codes(limits.scan(result=r)))
        r["cases"]["buck"] = {"type": "buckling", "material": {"name": "Al6061-T6"}}
        self.assertNotIn("L11", codes(limits.scan(result=r)))

    def test_impact_as_static_g_load_and_plastic_creep(self):
        r = self.result()
        r["cases"]["drop"] = {"type": "static", "material": {"name": "PETG"},
                              "conditions": {"loads": [{"accel_g": [0, 0, -50]}]}}
        got = codes(limits.scan(result=r))
        self.assertTrue({"L12", "L13"} <= got)

    def test_static_g_load_message_points_to_the_impact_case(self):
        r = self.result()
        r["cases"]["drop"] = {"type": "static", "material": {"name": "Al6061-T6"},
                              "conditions": {"loads": [{"accel_g": [0, 0, -50]}]}}
        msg = [f["message"] for f in limits.scan(result=r) if f["code"] == "L12"][0]
        self.assertIn('"type": "impact"', msg)

    def test_yielding_static_case_points_to_the_nonlinear_case(self):
        r = self.result()
        r["cases"]["load"]["metrics"] = {"sf_p99": 0.7}
        found = [f for f in limits.scan(result=r) if f["code"] == "L16"]
        self.assertEqual(len(found), 1)
        self.assertIn("nonlinear", found[0]["message"])
        r["cases"]["load"]["metrics"] = {"sf_p99": 2.5}
        self.assertNotIn("L16", codes(limits.scan(result=r)))

    def test_nonlinear_and_impact_cases_say_what_they_do_not_model(self):
        r = self.result()
        r["cases"]["crush"] = {"type": "nonlinear", "plastic": True, "metrics": {"converged": 1.0},
                               "conditions": {"contact": [{"plane": {"normal": [0, 0, 1]}}]}}
        r["cases"]["drop"] = {"type": "impact", "plastic": False, "metrics": {},
                              "conditions": {"contact": [{"plane": {"normal": [0, 0, 1]}}], "drop_height_mm": 300}}
        found = limits.scan(result=r)
        self.assertTrue({"L17", "L18"} <= codes(found))
        text = " ".join(f["message"] for f in found if f["code"] in ("L17", "L18")).lower()
        for word in ("friction", "rigid", "strain rate", "fracture", "tetrahedral"):
            self.assertIn(word, text)

    def test_elastic_nonlinear_case_does_not_talk_about_plasticity(self):
        r = self.result()
        r["cases"]["big"] = {"type": "nonlinear", "plastic": False, "metrics": {"converged": 1.0}, "conditions": {}}
        text = " ".join(f["message"] for f in limits.scan(result=r) if f["code"] == "L17").lower()
        self.assertNotIn("limit load", text)

    def test_a_design_with_nothing_to_report_is_clean(self):
        r = {"metrics": {"cad.volume_mm3": 50000.0, "cad.area_mm2": 5000.0, "cad.bbox_x": 40, "cad.bbox_y": 40,
                         "cad.bbox_z": 40}, "cases": {}}
        self.assertEqual(limits.scan(result=r), [])


class BriefLimits(unittest.TestCase):
    def test_safety_critical_words(self):
        for text in ("a drone frame", "bracket for a medical device", "powered from 230 V mains"):
            self.assertIn("L20", codes(limits.scan(text=text)), text)

    def test_ordinary_brief_is_clean(self):
        self.assertNotIn("L20", codes(limits.scan(text="a desk organiser for pens")))

    def test_a_repeating_load_points_to_the_fatigue_command(self):
        found = [f for f in limits.scan(text="a hinge that is opened 50,000 times") if f["code"] == "L21"]
        self.assertEqual(len(found), 1)
        self.assertIn("forge.py fatigue", found[0]["message"])
        self.assertEqual(found[0]["severity"], "NOTE")
        for quiet in ("a desk organiser for pens", "a bicycle bell bracket"):
            self.assertNotIn("L21", codes(limits.scan(text=quiet)), quiet)


class Ordering(unittest.TestCase):
    def test_limits_come_before_notes_and_repeats_are_dropped(self):
        nl = {"rails": {"HV": {"vmax": 60.0}}, "nets": {}, "parts": {"R1": {"footprint": "R_0603"}}}
        found = limits.scan(netlist=nl, text="a medical device. a medical device.")
        severities = [f["severity"] for f in found]
        self.assertEqual(severities, sorted(severities, key=lambda s: {"LIMIT": 0, "NOTE": 1}[s]))
        self.assertEqual(len([f for f in found if f["code"] == "L20"]), 1)


class EvalSummary(unittest.TestCase):
    def _res(self, **metrics):
        base = {"cad.mass_g": 2.7, "cad.volume_mm3": 50000.0, "cad.area_mm2": 5000.0, "cad.bbox_x": 40, "cad.bbox_y": 40,
                "cad.bbox_z": 40}
        base.update(metrics)
        return {"ok": True, "params": {"a": 1.0}, "metrics": base, "cases": {}, "warnings": [], "seconds": 1.0}

    def test_the_eval_summary_names_the_limits_it_touches_and_stays_quiet_otherwise(self):
        from forgelib import evaluate
        thin = evaluate.summarize(self._res(**{"cad.volume_mm3": 1000.0, "cad.area_mm2": 1000.0, "cad.bbox_x": 100,
                                               "cad.bbox_y": 50, "cad.bbox_z": 10}))
        self.assertIn("L10 thin walls", thin)
        self.assertIn("forge.py limits", thin)
        self.assertNotIn("forge.py limits", evaluate.summarize(self._res()))


class ReportSection(unittest.TestCase):
    """The report carries the findings, so a reader of the report cannot take an unchecked area for a checked one."""

    def _compose(self, result, notes_text, netlist=None):
        import argparse
        import trimesh
        from forgelib import report
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            trimesh.creation.box().export(root / "part.stl")
            result = dict(result, ok=True, files={"stl": "part.stl"})
            (root / "result.json").write_text(json.dumps(result))
            note = root / "notes.md"
            note.write_text(notes_text)
            args = argparse.Namespace(run=root, notes=[note], title="Test model", netlist=netlist, spice=[], image=[])
            static = root / "print.html"
            html = report.compose(args, print_source=static)
            return html, static.read_text()

    def has(self, view, text):
        self.assertTrue(text in view, "%r is missing from the report" % text)      # not assertIn: it would print the page

    def test_findings_from_the_result_and_the_notes_appear_in_the_screen_and_print_views(self):
        thin = {"metrics": {"cad.volume_mm3": 1000.0, "cad.area_mm2": 1000.0, "cad.bbox_x": 100, "cad.bbox_y": 50,
                            "cad.bbox_z": 10}, "cases": {}}
        for view in self._compose(thin, "A bracket for a medical pump."):
            for text in ("Limits of this design", "L10", "thin walls", "L20", "not verified"):
                self.has(view, text)

    def test_a_design_with_nothing_to_report_says_so_instead_of_leaving_the_section_out(self):
        clean = {"metrics": {"cad.volume_mm3": 50000.0, "cad.area_mm2": 5000.0, "cad.bbox_x": 40, "cad.bbox_y": 40,
                             "cad.bbox_z": 40}, "cases": {}}
        for view in self._compose(clean, "A desk organiser for pens."):
            self.has(view, "Limits of this design")
            self.has(view, "No limits found")

    def test_the_netlist_is_scanned_too(self):
        view = self._compose({"metrics": {}, "cases": {}}, "A sensor board.",
                             netlist=str(ROOT / "examples" / "sensor_node" / "netlist.json"))[0]
        self.has(view, "L06")
        self.has(view, "L07")


def forge(*args):
    return subprocess.run([sys.executable, FORGE, "limits"] + list(args), cwd=str(ROOT), capture_output=True,
                          text=True, timeout=120)


class Command(unittest.TestCase):
    """Exit 0: nothing at LIMIT level. Exit 1: at least one limit (the design touches something that is not
    checked, which is not the same as wrong). Exit 2: an input could not be read."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, data):
        path = self.dir / name
        path.write_text(json.dumps(data) if not isinstance(data, str) else data)
        return str(path)

    def test_a_limit_gives_exit_1_and_names_its_code_and_area(self):
        res = self.write("result.json", {"metrics": {"cad.volume_mm3": 1000.0, "cad.area_mm2": 1000.0,
                                                     "cad.bbox_x": 100, "cad.bbox_y": 50, "cad.bbox_z": 10}, "cases": {}})
        r = forge("--result", res)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("L10", r.stdout)
        self.assertIn("thin walls", r.stdout)

    def test_notes_alone_give_exit_0(self):
        r = forge("--netlist", str(ROOT / "examples" / "sensor_node" / "netlist.json"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("NOTE", r.stdout)

    def test_a_clean_design_says_so(self):
        res = self.write("result.json", {"metrics": {"cad.volume_mm3": 50000.0, "cad.area_mm2": 5000.0, "cad.bbox_x": 40,
                                                     "cad.bbox_y": 40, "cad.bbox_z": 40}, "cases": {}})
        r = forge("--result", res)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("no limits", r.stdout.lower())

    def test_a_brief_from_a_file_and_json_output(self):
        brief = self.write("brief.md", "A bracket for a medical pump, opened 10,000 times.")
        r = forge("--text-file", brief, "--json")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        found = json.loads(r.stdout)
        self.assertTrue({"L20", "L21"} <= {f["code"] for f in found})

    def test_an_unreadable_input_is_an_error_not_a_traceback(self):
        r = forge("--result", str(self.dir / "missing.json"))
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertIn("missing.json", r.stdout + r.stderr)

    def test_with_no_input_it_says_what_to_give(self):
        r = forge()
        self.assertEqual(r.returncode, 2)
        self.assertIn("--result", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
