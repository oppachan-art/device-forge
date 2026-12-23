#!/usr/bin/env python3
"""Regression tests for inputs that used to be misread, accepted silently or answered with a traceback.
Run:  python3 tests/test_robustness.py"""
import copy
import importlib.util
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
FORGE = ROOT / "scripts" / "forge.py"
SENSOR = ROOT / "examples" / "sensor_node"
HAS_FEM = all(importlib.util.find_spec(m) for m in ("numpy", "scipy", "skfem", "tetgen", "trimesh"))
HAS_PCB = all(importlib.util.find_spec(m) for m in ("numpy", "scipy", "shapely"))
HAS_CAD = HAS_FEM and importlib.util.find_spec("cadquery") is not None


def forge(*args):
    return subprocess.run([sys.executable, str(FORGE), *map(str, args)], cwd=ROOT, capture_output=True, text=True, timeout=240)


def netlist():
    return json.loads((SENSOR / "netlist.json").read_text(encoding="utf-8"))


class Setup(unittest.TestCase):
    def test_optional_programs_do_not_block_the_first_run(self):
        import setup_runtime
        from forgelib import doctor
        good = {"modules": {"numpy": {"ok": True, "why": ""}}, "capabilities": {"fem": True, **dict.fromkeys(doctor.OPTIONAL, False)}}
        self.assertEqual(setup_runtime.blockers(good), {})
        bad = copy.deepcopy(good)
        bad["capabilities"]["fem"] = False
        bad["modules"]["numpy"] = {"ok": False, "why": "not installed"}
        self.assertEqual(setup_runtime.blockers(bad), {"numpy": "not installed", "fem": "not available"})

    def test_chrome_gets_no_sandbox_only_as_root(self):
        from forgelib import report
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "a.html", Path(tmp) / "a.pdf"
            source.write_text("x")
            target.write_bytes(b"%PDF-")
            for uid in (0, 1000):
                with (patch.object(report, "browser", return_value="chrome"), patch.object(report.os, "geteuid", return_value=uid, create=True),
                      patch.object(report.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as run):
                    report.print_pdf(source, target)
                self.assertEqual("--no-sandbox" in run.call_args.args[0], uid == 0)


class Values(unittest.TestCase):
    def test_parse_value(self):
        from forgelib.calc import parse_value
        for text, want in {"4.7k": 4700, "4k7": 4700, "2R2": 2.2, "3V3": 3.3, "1M5": 1.5e6, "100nF": 1e-7, "10mA": 0.01, "5V": 5, "1M": 1e6,
                           "1meg": 1e6, "1Megohm": 1e6, "4.7\u00b5F": 4.7e-6, "4.7\u03bcF": 4.7e-6, "10\u03a9": 10, ".5": 0.5, "1e-3": 1e-3}.items():
            self.assertAlmostEqual(parse_value(text) / want, 1.0, places=9, msg=text)
        for text in ("10mm", "10min", "100NF", "k", "1.2.3", ""):
            with self.assertRaises(ValueError, msg=text):
                parse_value(text)

    def test_capacitance_reads_past_the_rating(self):
        from forgelib.calc import capacitance
        for text, want in {"100nF": 1e-7, "4u7": 4.7e-6, "10uF 25V X7R": 1e-5, "0.1UF/50V": 1e-7, "10 uF": 1e-5, "22p": 22e-12}.items():
            self.assertAlmostEqual(capacitance(text) / want, 1.0, places=9, msg=text)
        for text in ("104", "0.1", "", None, "10uH", "n/a"):
            self.assertIsNone(capacitance(text), text)

    def test_calculators_refuse_impossible_inputs(self):
        for args, says in ((("ldo", "vin=3", "vout=3.3", "iout=100m"), "only steps down"), (("trace", "current=-1"), "current must be"),
                           (("trace", "current=0"), "current must be"), (("i2c", "vcc=3.3", "mode=turbo"), "mode must be"),
                           (("i2c", "vcc=0.3"), "vcc must be"), (("rc", "r=-1k", "c=1u"), "r must be"),
                           (("battery", "capacity_mah=2000", "avg_ma=-5"), "avg_ma must be"),
                           (("battery", "capacity_mah=2000", "avg_ma=5", "derate=80"), "derate is a fraction"),
                           (("divider", "vin=5", "vout=3.3", "series=E48"), "series must be"),
                           (("decoupling", "i=1", "dt=1u", "dv=-0.1"), "dv must be")):
            with self.subTest(args=args):
                r = forge("calc", *args)
                self.assertEqual(r.returncode, 2, r.stdout)
                self.assertIn(says, r.stderr)
                self.assertNotIn("Traceback", r.stderr)

    def test_fatigue_and_materials_refuse_nonsense(self):
        from forgelib import fatigue, materials
        for kw in ({"smax": math.nan, "smin": 0}, {"smax": 100, "smin": 0, "kt": math.nan}, {"smax": math.inf, "smin": 0}):
            with self.assertRaises(ValueError):
                fatigue.check(material="Al6061-T6", **kw)
        with self.assertRaises(ValueError):
            materials.resolve({"E_GPa": 0.01, "nu": 0.5, "density_kgm3": 1100})
        self.assertEqual(materials.resolve({"E_GPa": 0.01, "nu": 0.49, "density_kgm3": 1100})["nu"], 0.49)


class Electronics(unittest.TestCase):
    def test_erc_reports_a_missing_part_instead_of_crashing(self):
        from forgelib import erc
        nl = netlist()
        nl["nets"]["3V3"].append("U99.1")
        self.assertTrue([f for f in erc.run(nl) if f["code"] == "E01" and "U99.1" in f["message"]])

    def test_a_voltage_rating_does_not_hide_a_capacitor(self):
        from forgelib import erc
        rated = netlist()
        for part in rated["parts"].values():
            if part["kind"] == "cap":
                part["value"] += " 25V X7R"
        self.assertEqual(erc.run(rated), erc.run(netlist()))

    def test_power_names_an_unfed_net_and_a_loop(self):
        from forgelib import power
        cfg = json.loads((SENSOR / "power.json").read_text(encoding="utf-8"))
        unfed = copy.deepcopy(cfg)
        unfed["loads"][0]["net"] = "5V"
        with self.assertRaisesRegex(ValueError, "net 5V is fed by neither"):
            power.run(unfed)
        cfg["regulators"][0]["vin_net"] = cfg["regulators"][0]["net"]
        with self.assertRaisesRegex(ValueError, "loop"):
            power.run(cfg)

    @unittest.skipUnless(HAS_PCB, "PCB dependencies are not installed")
    def test_pcb_options_with_a_typo_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            board = os.path.join(tmp, "board.json")
            init = ("pcb", "init", SENSOR / "netlist.json", "--size", "45x30", "--out", board)
            r = forge(*init, "--set", "clearence=0.3")
            self.assertIn("no rule named 'clearence'", r.stderr)
            self.assertFalse(os.path.exists(board))
            self.assertEqual(forge(*init, "--set", "clearance=0.3").returncode, 0)
            self.assertEqual(json.loads(Path(board).read_text())["rules"]["clearance"], 0.3)
            for option, says in ((("--lock", "ZZ9=5,5,0"), "no part 'ZZ9'"), (("--lock", "U1=20,15,45"), "0, 90, 180 or 270"),
                                 (("--lock", "J1=5"), "must look like"), (("--edge", "J1=lft"), "--edge must be")):
                with self.subTest(option=option):
                    r = forge("pcb", "place", board, *option)
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn(says, r.stderr)
                    self.assertNotIn("Traceback", r.stderr)


class Commands(unittest.TestCase):
    def test_bad_files_and_arguments_end_in_one_line(self):
        for args in (("erc", "nofile.json"), ("bom", "nofile.json", "--out", "x.csv"), ("power", "nofile.json"), ("pcb", "drc", "nofile.json"),
                     ("optimize", "d.py", "--config", "nofile.json", "--out", "x"), ("eval", "d.py", "--set", "t"), ("erc", "README.md")):
            with self.subTest(args=args):
                r = forge(*args)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertTrue(r.stderr.startswith("error: "), r.stderr)
                self.assertEqual(len(r.stderr.strip().splitlines()), 1, r.stderr)

    def test_a_missing_package_points_to_the_launcher(self):
        r = subprocess.run([sys.executable, "-S", str(FORGE), "pcb", "auto", str(SENSOR / "netlist.json"), "--size", "40x30", "--out",
                            tempfile.gettempdir()], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("setup_runtime.py", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    @unittest.skipUnless(HAS_FEM, "simulation dependencies are not installed")
    def test_optimizer_refuses_a_configuration_it_would_misread(self):
        from forgelib import optimize
        good = json.loads((ROOT / "examples/cantilever_sizing/opt.json").read_text(encoding="utf-8"))
        optimize.check_config(good, {"b": 6, "h": 6, "L": 100})
        for path, value, says in ((("constraints", 0, "op"), "=<", "op must be"), (("variables", 0, "name"), "bb", "not a parameter"),
                                  (("variables", 0, "lo"), 50.0, "must be below"), (("objective", "sense"), "minimum", "min or max")):
            cfg = copy.deepcopy(good)
            node = cfg
            for key in path[:-1]:
                node = node[key]
            node[path[-1]] = value
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, says):
                optimize.check_config(cfg, {"b": 6, "h": 6, "L": 100})

    @unittest.skipUnless(HAS_CAD, "CAD dependencies are not installed")
    def test_eval_names_unknown_cases_and_parameters(self):
        from forgelib import evaluate
        design = str(ROOT / "examples/cantilever_sizing/design.py")
        r = evaluate.evaluate(design, only=["statc"], export=False)
        self.assertFalse(r["ok"])
        self.assertIn("no case named statc", r["error"])
        r = evaluate.evaluate(design, {"width": 9}, only=[], export=False)
        self.assertTrue([w for w in r["warnings"] if "width" in w and "PARAMS" in w], r["warnings"])


@unittest.skipUnless(HAS_FEM, "simulation dependencies are not installed")
class Solver(unittest.TestCase):
    """A 40 x 10 x 10 mm aluminium bar along x."""

    @classmethod
    def setUpClass(cls):
        import trimesh
        from forgelib import fem, materials, meshing
        box = trimesh.creation.box((40, 10, 10)).apply_translation((20, 0, 0)).subdivide()
        nodes, tets = meshing._tetgen(box.vertices, box.faces, 4.0)
        cls.model = fem.Model(nodes, tets, 1e-5, {"h_mm": 4.0})
        cls.mat = materials.resolve("Al6061-T6")
        cls.root = {"region": {"plane": {"axis": "x", "at": 0}}}
        cls.end = {"plane": {"axis": "x", "at": 40}}

    def run_case(self, **case):
        from forgelib import fem
        return fem.run_case(self.model, case, self.mat)

    def test_a_part_that_can_float_away_is_refused(self):
        load = [{"region": self.end, "force": [0, 0, 10]}]
        for dofs, ways in (("x", 3), ("xy", 1)):
            for kind in ("static", "buckling"):
                with self.subTest(dofs=dofs, kind=kind), self.assertRaisesRegex(ValueError, "in %d of 6 ways" % ways):
                    self.run_case(type=kind, fixed=[{**self.root, "dofs": dofs}], loads=load)

    def test_loads_without_a_net_force_balance(self):
        push = [self.root, {"region": self.end, "dofs": "x", "value": 0.05}]
        torque = [{"region": self.end, "torque": 1000, "axis": "x"}]
        couple = [{"region": self.end, "force": [0, 0, 10]}, {"region": {"plane": {"axis": "z", "at": 5}}, "force": [0, 0, -10]}]
        for name, fixed, loads in (("push", push, []), ("torque", [self.root], torque), ("couple", [self.root], couple)):
            with self.subTest(name):
                r = self.run_case(type="static", fixed=fixed, loads=loads)
                self.assertLess(r["metrics"]["equilibrium_err_pct"], 1e-6)
                self.assertEqual(r["warnings"], [])
        self.assertEqual(self.run_case(type="static", fixed=[self.root])["warnings"], ["no load was applied"])

    def test_free_bar_frequencies(self):
        f = self.run_case(type="modal", n_modes=6)["freq_Hz"]
        E, rho, nu, L = self.mat["E"], self.mat["rho"], self.mat["nu"], 40.0
        torsion = math.sqrt(E / (2 * (1 + nu)) * 0.8436 / rho) / (2 * L)      # square section: J = 0.1406 a^4, Ip = a^4 / 6
        stretch = math.sqrt(E / rho) / (2 * L)
        self.assertAlmostEqual(f[1] / f[0], 1.0, delta=0.005)                 # a square bar bends alike in y and in z
        self.assertAlmostEqual(f[2] / torsion, 1.0, delta=0.01)
        self.assertAlmostEqual(f[5] / stretch, 1.0, delta=0.02)

    def test_partly_held_bar_skips_the_motions_left_free(self):
        f = self.run_case(type="modal", n_modes=2, fixed=[{**self.root, "dofs": "x"}])["freq_Hz"]
        self.assertGreater(f[0], 1000.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
