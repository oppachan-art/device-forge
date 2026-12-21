"""`forge.py kicad-check`: KiCad's own design-rule check and footprint comparison of a generated board.

Seams under test
  * kicadcheck.parse_drc(report)          KiCad's json report in, errors / unconnected items / warnings out
  * kicadcheck.compare_pads(board, lib)   the pads of a board footprint against KiCad's library copy
  * kicadcheck.find_kicad(root, path)     where KiCad is, or a message saying how to install it
  * `forge.py kicad-check`                a board in, text and exit status out (runs KiCad itself; skipped when
                                          KiCad is not installed here)
The json fixture has the shape of a real KiCad 9.0.8 report. The footprint numbers are those of a 0603 resistor and
an 8-pin SOIC as KiCad's library draws them.

Run:  python3 -m unittest tests.test_kicadcheck
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from forgelib import kicadcheck  # noqa: E402

FORGE = str(ROOT / "scripts" / "forge.py")


def item(text, x, y):
    return {"description": text, "pos": {"x": x, "y": y}, "uuid": "00000000-0000-0000-0000-000000000000"}


CLEARANCE = {"type": "clearance", "severity": "error",
             "description": "Clearance violation (netclass 'Default' clearance 0.2000 mm; actual 0.1000 mm)",
             "items": [item("Track [3V3] on F.Cu, length 3.0000 mm", 10.0, -5.0), item("Pad 1 [GND] of U1", 10.2, -5.0)]}
SILK = {"type": "silk_overlap", "severity": "warning", "description": "Silkscreen overlap",
        "items": [item("Reference field of R3", 33.3, -3.1), item("Reference field of LED1", 35.4, -3.1)]}
LIBRARY = {"type": "lib_footprint_mismatch", "severity": "warning",
           "description": "Footprint 'R_0603_1608Metric' does not match copy in library 'Resistor_SMD'.",
           "items": [item("Footprint R1", 1.0, 2.0)]}
MISSING = {"type": "unconnected_items", "severity": "error", "description": "Missing connection between items",
           "items": [item("Track [GND] on F.Cu, length 0.5483 mm", 6.0, -10.175), item("Pad 2 [GND] of C1", 9.6, -7.4)]}


def report(violations=(), unconnected=()):
    return {"$schema": "https://schemas.kicad.org/drc.v1.json", "coordinate_units": "mm", "kicad_version": "9.0.8",
            "included_severities": ["error", "warning"], "source": "board.kicad_pcb", "violations": list(violations),
            "unconnected_items": list(unconnected), "schematic_parity": []}


def pad(number, x, y, w, h, shape="rect", drill=0.0, kind="smd", layers=(0, 1, 13)):
    return {"number": number, "x": x, "y": y, "w": w, "h": h, "shape": shape, "drill": drill, "type": kind,
            "layers": list(layers)}


RESISTOR = [pad("1", -0.825, 0.0, 0.8, 0.95), pad("2", 0.825, 0.0, 0.8, 0.95)]


def library_copy(pads):
    return [dict(p) for p in pads]


class ParseDrc(unittest.TestCase):
    def test_errors_missing_connections_and_warnings_are_counted_apart(self):
        out = kicadcheck.parse_drc(report([CLEARANCE, SILK, LIBRARY], [MISSING]))
        self.assertEqual((out["n_errors"], out["n_unconnected"], out["n_warnings"]), (1, 1, 2))
        self.assertEqual(out["warnings_by_type"], {"silk_overlap": 1, "lib_footprint_mismatch": 1})
        self.assertEqual(out["kicad_version"], "9.0.8")
        self.assertFalse(out["ok"])

    def test_an_error_says_what_it_is_and_where(self):
        err = kicadcheck.parse_drc(report([CLEARANCE]))["errors"][0]
        self.assertEqual(err["type"], "clearance")
        self.assertIn("actual 0.1000 mm", err["message"])
        self.assertEqual(err["at"], (10.0, -5.0))
        self.assertEqual(err["items"], ["Track [3V3] on F.Cu, length 3.0000 mm", "Pad 1 [GND] of U1"])

    def test_a_missing_connection_names_the_net_and_the_place(self):
        miss = kicadcheck.parse_drc(report(unconnected=[MISSING]))["unconnected"][0]
        self.assertEqual(miss["at"], (6.0, -10.175))
        self.assertIn("[GND]", miss["items"][0])

    def test_a_clean_report_is_ok(self):
        out = kicadcheck.parse_drc(report())
        self.assertTrue(out["ok"])
        self.assertEqual((out["n_errors"], out["n_unconnected"], out["n_warnings"]), (0, 0, 0))

    def test_warnings_alone_are_ok_but_an_error_or_a_missing_connection_is_not(self):
        self.assertTrue(kicadcheck.parse_drc(report([SILK, LIBRARY]))["ok"])
        self.assertFalse(kicadcheck.parse_drc(report([SILK, CLEARANCE]))["ok"])
        self.assertFalse(kicadcheck.parse_drc(report([SILK], [MISSING]))["ok"])

    def test_excluded_violations_are_neither_errors_nor_warnings(self):
        excluded = dict(CLEARANCE, severity="exclusion")
        out = kicadcheck.parse_drc(report([excluded]))
        self.assertEqual((out["n_errors"], out["n_warnings"]), (0, 0))
        self.assertTrue(out["ok"])

    def test_something_that_is_not_a_kicad_report_is_refused(self):
        with self.assertRaises(ValueError):
            kicadcheck.parse_drc({"hello": 1})
        with self.assertRaises(ValueError):
            kicadcheck.parse_drc([])


class ComparePads(unittest.TestCase):
    def test_identical_pads_match(self):
        out = kicadcheck.compare_pads(RESISTOR, library_copy(RESISTOR))
        self.assertEqual(out["status"], "match")
        self.assertEqual(out["differences"], [])

    def test_a_rectangle_and_a_rounded_rectangle_are_the_same_copper(self):
        lib = [dict(p, shape="roundrect") for p in RESISTOR]
        self.assertEqual(kicadcheck.compare_pads(RESISTOR, lib)["status"], "match")

    def test_an_oval_with_equal_sides_is_a_circle(self):
        board = [pad("2", 0.0, 2.54, 1.7, 1.7, shape="oval", drill=1.0, kind="pth", layers=(0, 2))]
        lib = [pad("2", 0.0, 2.54, 1.7, 1.7, shape="circle", drill=1.0, kind="pth", layers=(0, 2))]
        self.assertEqual(kicadcheck.compare_pads(board, lib)["status"], "match")

    def test_a_small_size_difference_is_reported_but_is_not_a_problem(self):
        board = [pad("1", -2.475, -1.905, 1.975, 0.6)]
        lib = [pad("1", -2.475, -1.905, 1.95, 0.6)]
        out = kicadcheck.compare_pads(board, lib)
        self.assertEqual(out["status"], "match")
        self.assertAlmostEqual(out["max_size_diff_mm"], 0.025, places=6)

    def test_a_moved_pad_needs_a_check(self):
        lib = library_copy(RESISTOR)
        lib[0]["x"] += 0.2
        out = kicadcheck.compare_pads(RESISTOR, lib)
        self.assertEqual(out["status"], "check")
        found = out["differences"][0]
        self.assertEqual((found["kind"], found["pad"]), ("position", "1"))
        self.assertAlmostEqual(found["amount_mm"], 0.2, places=6)

    def test_the_tolerance_is_a_tenth_of_a_millimetre_by_default(self):
        near, far = library_copy(RESISTOR), library_copy(RESISTOR)
        near[0]["y"] += 0.09
        far[0]["y"] += 0.11
        self.assertEqual(kicadcheck.compare_pads(RESISTOR, near)["status"], "match")
        self.assertEqual(kicadcheck.compare_pads(RESISTOR, far)["status"], "check")
        self.assertEqual(kicadcheck.compare_pads(RESISTOR, far, tolerance=0.2)["status"], "match")

    def test_a_pad_that_is_much_larger_needs_a_check(self):
        board = [pad("1", 0, 0, 0.95, 0.95)]
        lib = [pad("1", 0, 0, 0.8, 0.95)]
        out = kicadcheck.compare_pads(board, lib)
        self.assertEqual((out["status"], out["differences"][0]["kind"]), ("check", "size"))
        self.assertAlmostEqual(out["differences"][0]["amount_mm"], 0.15, places=6)

    def test_a_different_drill_needs_a_check(self):
        board = [pad("1", 0, 0, 1.7, 1.7, shape="rect", drill=1.0, kind="pth", layers=(0, 2))]
        lib = [pad("1", 0, 0, 1.7, 1.7, shape="rect", drill=1.2, kind="pth", layers=(0, 2))]
        out = kicadcheck.compare_pads(board, lib)
        self.assertEqual((out["status"], out["differences"][0]["kind"]), ("check", "drill"))
        self.assertAlmostEqual(out["differences"][0]["amount_mm"], 0.2, places=6)

    def test_a_missing_pad_needs_a_check(self):
        lib = library_copy(RESISTOR) + [pad("3", 0.0, 1.0, 0.5, 0.5)]
        out = kicadcheck.compare_pads(RESISTOR, lib)
        self.assertEqual(out["status"], "check")
        self.assertEqual(out["differences"][0]["kind"], "pad count")

    def test_a_pad_number_the_library_does_not_have_needs_a_check(self):
        board = [pad("1", -0.825, 0.0, 0.8, 0.95), pad("7", 0.825, 0.0, 0.8, 0.95)]
        out = kicadcheck.compare_pads(board, RESISTOR)
        self.assertEqual(out["status"], "check")
        self.assertIn("pad number", {d["kind"] for d in out["differences"]})

    def test_a_rectangle_against_an_oval_of_the_same_size_needs_a_check(self):
        board = [pad("1", 0, 0, 1.0, 2.0, shape="rect")]
        lib = [pad("1", 0, 0, 1.0, 2.0, shape="oval")]
        out = kicadcheck.compare_pads(board, lib)
        self.assertEqual((out["status"], out["differences"][0]["kind"]), ("check", "shape"))

    def test_a_pad_without_paste_or_mask_needs_a_check(self):
        board = [dict(p, layers=[0]) for p in RESISTOR]
        out = kicadcheck.compare_pads(board, RESISTOR)
        self.assertEqual(out["status"], "check")
        self.assertEqual(out["differences"][0]["kind"], "layers")

    def test_pads_without_numbers_are_paired_by_position(self):
        board = [pad("", 0.0, 0.0, 2.7, 2.7, shape="circle", kind="npth"), pad("", 5.0, 0.0, 2.7, 2.7, shape="circle", kind="npth")]
        lib = [dict(board[1]), dict(board[0])]
        self.assertEqual(kicadcheck.compare_pads(board, lib)["status"], "match")

    def test_a_footprint_that_is_not_in_the_library_is_reported_as_such(self):
        out = kicadcheck.compare_pads(RESISTOR, None)
        self.assertEqual(out["status"], "not in library")


class FindKiCad(unittest.TestCase):
    @staticmethod
    def fake_root(directory):
        exe = Path(directory, "usr", "bin", "kicad-cli")
        exe.parent.mkdir(parents=True)
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)

    def test_a_chroot_with_kicad_cli_is_found(self):
        with tempfile.TemporaryDirectory() as temp:
            self.fake_root(temp)
            found = kicadcheck.find_kicad(root=temp, path="", env={})
            self.assertEqual((found.mode, str(found.root)), ("chroot", temp))

    def test_the_environment_names_the_chroot_when_no_root_is_given(self):
        with tempfile.TemporaryDirectory() as temp:
            self.fake_root(temp)
            found = kicadcheck.find_kicad(path="", env={"DEVICE_FORGE_KICAD_ROOT": temp})
            self.assertEqual((found.mode, str(found.root)), ("chroot", temp))

    def test_a_root_that_was_asked_for_but_has_no_kicad_is_an_error_naming_the_installer(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(kicadcheck.KiCadMissing) as caught:
                kicadcheck.find_kicad(root=temp, path="", env={})
            text = str(caught.exception)
            self.assertIn("install_kicad.sh", text)
            self.assertIn(temp, text)

    def test_with_no_kicad_anywhere_the_message_says_what_to_install(self):
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.object(kicadcheck, "DEFAULT_ROOT", os.path.join(temp, "nothing-here")):
                with self.assertRaises(kicadcheck.KiCadMissing) as caught:
                    kicadcheck.find_kicad(path="", env={})
        self.assertIn("KiCad 8 or newer", str(caught.exception))
        self.assertIn("install_kicad.sh", str(caught.exception))


def forge(*args, env=None):
    return subprocess.run([sys.executable, FORGE, "kicad-check", *args], capture_output=True, text=True,
                          env=dict(os.environ, **(env or {})), timeout=600)


class Command(unittest.TestCase):
    def test_a_board_that_does_not_exist_is_an_error_not_a_traceback(self):
        r = forge("/nonexistent/board.kicad_pcb")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertIn("board.kicad_pcb", r.stdout)

    def test_without_kicad_the_command_says_how_to_install_it(self):
        with tempfile.TemporaryDirectory() as temp:
            board = Path(temp, "board.kicad_pcb")
            board.write_text("(kicad_pcb (version 20240108))\n")
            r = forge(str(board), env={"DEVICE_FORGE_KICAD_ROOT": str(Path(temp, "none"))})
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertNotIn("Traceback", r.stdout + r.stderr)
            self.assertIn("install_kicad.sh", r.stdout)


try:
    KICAD = kicadcheck.find_kicad()
except kicadcheck.KiCadMissing:
    KICAD = None


def without_the_pour(text):
    """The board text with its (zone ...) block cut out, to make a board whose ground pour is missing."""
    start = text.index("(zone")
    depth = 0
    for end in range(start, len(text)):
        depth += (text[end] == "(") - (text[end] == ")")
        if depth == 0:
            return text[:start] + text[end + 1:]
    raise ValueError("unbalanced zone block")


@unittest.skipUnless(KICAD, "KiCad 8 or newer is not installed here (scripts/tools/install_kicad.sh)")
class WithKiCad(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.temp.name, "pcb")
        made = subprocess.run(["sh", str(ROOT / "examples" / "sensor_node" / "make_pcb.sh"), str(cls.out)],
                              capture_output=True, text=True, timeout=300)
        if made.returncode:
            raise RuntimeError("could not make the example board: " + made.stdout + made.stderr)
        cls.board = next(cls.out.glob("*.kicad_pcb"))

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_the_example_board_passes_kicads_own_check_after_its_pour_is_filled(self):
        r = forge(str(self.out))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("errors 0", r.stdout)
        self.assertIn("missing connections 0", r.stdout)
        self.assertIn("built-in DRC: clean", r.stdout)

    def test_the_json_compares_every_footprint_with_kicads_library(self):
        r = forge(str(self.board), "--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        data = json.loads(r.stdout)
        status = {f["name"]: f["status"] for f in data["footprints"]}
        self.assertEqual(status["R_0603_1608Metric"], "match")
        self.assertEqual(status["SOIC-14_3.9x8.7mm_P1.27mm"], "match")
        self.assertEqual(set(status.values()), {"match"}, status)
        soic = next(f for f in data["footprints"] if f["name"] == "SOIC-8_3.9x4.9mm_P1.27mm")
        self.assertAlmostEqual(soic["max_size_diff_mm"], 0.025, delta=0.002)   # 1.975 mm here, 1.95 mm in KiCad's copy
        self.assertEqual(data["drc"]["n_errors"], 0)
        self.assertEqual(data["drc"]["n_unconnected"], 0)
        self.assertTrue(data["zones"] and data["zones"][0]["net"] == "GND")

    def test_a_board_whose_ground_pour_is_missing_is_caught(self):
        broken = Path(self.temp.name, "broken.kicad_pcb")
        broken.write_text(without_the_pour(self.board.read_text()))
        r = forge(str(broken))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("missing connections", r.stdout)
        self.assertIn("[GND]", r.stdout)
        self.assertIn("learn lessons add", r.stdout)

    def test_a_footprint_the_library_does_not_have_is_named_and_is_not_an_error(self):
        odd = Path(self.temp.name, "odd.kicad_pcb")
        odd.write_text(self.board.read_text().replace('"Resistor_SMD:R_0603_1608Metric"', '"Resistor_SMD:R_9999_Custom"'))
        r = forge(str(odd), "--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        status = {f["name"]: f["status"] for f in json.loads(r.stdout)["footprints"]}
        self.assertEqual(status["R_9999_Custom"], "not in library")


if __name__ == "__main__":
    unittest.main()
