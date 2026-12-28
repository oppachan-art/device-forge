#!/usr/bin/env python3
"""Footprint review sheet (`forge.py pcb footprints --sheet`). Expected values are worked out from the pad coordinates in the
bundled data (1.27 mm SOIC pitch, 0603 pad centres, SOT-23 rows), not read back from the code under test."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from forgelib import footprints, fpsheet, kicadlib


class Measure(unittest.TestCase):
    def test_soic8_from_library_pads(self):
        """KiCad's SOIC-8: two columns of four pads, 1.27 mm apart. Take every number from the coordinates."""
        fp = kicadlib.lookup_exact("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
        m = fpsheet.measure(fp)
        ys = sorted({p["y"] for p in fp.pads})
        xs = sorted({p["x"] for p in fp.pads})
        self.assertAlmostEqual(m["pitch"], ys[1] - ys[0], places=4)
        self.assertAlmostEqual(m["pitch"], 1.27, places=3)
        self.assertEqual(m["pitch_axis"], "y")
        self.assertAlmostEqual(m["centre_x"], xs[-1] - xs[0], places=4)
        self.assertAlmostEqual(m["centre_y"], ys[-1] - ys[0], places=4)
        self.assertAlmostEqual(m["centre_y"], 3 * 1.27, places=3)
        w, h = fp.pads[0]["w"], fp.pads[0]["h"]
        self.assertAlmostEqual(m["outer_x"], xs[-1] - xs[0] + w, places=4)
        self.assertAlmostEqual(m["outer_y"], ys[-1] - ys[0] + h, places=4)
        self.assertEqual(m["pads"], 8)
        self.assertEqual(m["pin1"]["where"], "top left")

    def test_generated_0603_resistor(self):
        """R_0603: pads at x = -0.825 and +0.825, 0.8 x 0.95 each (table in footprints.py)."""
        m = fpsheet.measure(footprints.get("R_0603"))
        self.assertAlmostEqual(m["pitch"], 1.65, places=4)
        self.assertAlmostEqual(m["centre_x"], 1.65, places=4)
        self.assertAlmostEqual(m["outer_x"], 1.65 + 0.8, places=4)
        self.assertAlmostEqual(m["outer_y"], 0.95, places=4)
        self.assertEqual(m["centre_y"], 0)
        self.assertEqual([(g["w"], g["h"]) for g in m["pad_groups"]], [(0.8, 0.95)])

    def test_sot23_rows_are_0p95_apart(self):
        m = fpsheet.measure(footprints.get("SOT-23"))
        self.assertAlmostEqual(m["pitch"], 0.95, places=4)
        self.assertAlmostEqual(m["centre_y"], 1.9, places=4)
        self.assertAlmostEqual(m["centre_x"], 1.875, places=4)
        self.assertEqual(m["pads"], 3)

    def test_through_hole_drill_and_single_pad(self):
        m = fpsheet.measure(footprints.get("PinHeader_1x02_P2.54mm"))
        self.assertEqual(m["drills"], [1.0])
        self.assertAlmostEqual(m["pitch"], 2.54, places=4)
        tp = fpsheet.measure(footprints.get("TP_D1.5mm"))
        self.assertIsNone(tp["pitch"])
        self.assertEqual(tp["centre_x"], 0)
        self.assertAlmostEqual(tp["outer_x"], 1.5, places=4)


class Drawing(unittest.TestCase):
    def test_one_shape_per_pad_and_dimension_text_from_the_data(self):
        for name in ("SOIC-8", "R_0603", "SOT-23", "PinHeader_1x02_P2.54mm", "TP_D1.5mm"):
            fp = footprints.get(name)
            s = fpsheet.svg(fp)
            self.assertEqual(len(re.findall(r'<(?:rect|circle) class="pad', s)), len(fp.pads), name)
            self.assertEqual(s.count("pad pin1"), 1, name)
            self.assertEqual(s.count('class="hole"'), sum(1 for p in fp.pads if p["drill"] > 0), name)
        s = fpsheet.svg(footprints.get("SOIC-8"))
        self.assertIn("pitch 1.27", s)
        self.assertIn("outer edges 6.925", s)

    def test_no_external_references(self):
        pk = _packages({"SOIC-8": ["U1"], "R_0603": ["R1"], "SOT-23": ["U2"]})
        page = fpsheet.page("t", pk)
        for bad in ("http", "src=", "href", "url(", "@import", "<link", "<script", "<img"):
            self.assertNotIn(bad, page)


def _packages(spec):
    rows = {n: {"fp": footprints.get(n), "parts": [(r, {"value": "v", "mpn": "M-1", "mfr": "Maker"}) for r in refs]} for n, refs in spec.items()}
    return fpsheet.package_list(rows)


class Page(unittest.TestCase):
    def test_check_difference_is_shown_and_only_there(self):
        pk = _packages({"SOT-23": ["U1"], "R_0603": ["R1"]})
        cards = fpsheet.page("t", pk).split('<section class="card')
        sot = [c for c in cards if 'id="SOT-23"' in c][0]
        res = [c for c in cards if 'id="R_0603"' in c][0]
        self.assertTrue(sot.startswith(" check"))
        self.assertIn("CHECK", sot)
        self.assertIn("KiCad snapshot", sot)
        self.assertNotIn("CHECK", res)
        self.assertNotIn("KiCad snapshot</th>", res)

    def test_card_has_refs_mpn_blank_datasheet_cells_and_sign_off(self):
        page = fpsheet.page("t", _packages({"SOIC-8": ["U1", "U2"]}))
        self.assertIn("U1, U2", page)
        self.assertIn("Maker M-1", page)
        self.assertIn("Checked by", page)
        self.assertIn('<td class="blank"></td>', page)
        self.assertIn('<span class="box"></span>', page)
        self.assertIn("1.27", page)

    def test_json_matches_measure(self):
        pk = _packages({"SOIC-8": ["U1"]})
        d = fpsheet.as_json(pk)["SOIC-8"]
        self.assertEqual(d["measured_mm"], fpsheet.measure(footprints.get("SOIC-8")))
        self.assertEqual(d["refs"], ["U1"])
        json.dumps(d)


class Cli(unittest.TestCase):
    def test_sheet_svg_and_json_from_a_netlist(self):
        nl = {"name": "t", "parts": {"U1": {"value": "x", "footprint": "SOIC-8", "mpn": "A1", "mfr": "M", "pins": {}}}, "nets": {}}
        with tempfile.TemporaryDirectory() as d:
            n = os.path.join(d, "n.json")
            with open(n, "w") as f:
                json.dump(nl, f)
            out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "forge.py"), "pcb", "footprints", n, "--sheet", os.path.join(d, "s.html"),
                                  "--svg-dir", os.path.join(d, "svg"), "--json", os.path.join(d, "m.json")], capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            def read(*p):
                with open(os.path.join(d, *p)) as f:
                    return f.read()
            self.assertIn("SOIC-8", read("s.html"))
            self.assertTrue(read("svg", "SOIC-8.svg").startswith("<svg xmlns="))
            self.assertEqual(json.loads(read("m.json"))["SOIC-8"]["measured_mm"]["pitch"], 1.27)


if __name__ == "__main__":
    unittest.main()
