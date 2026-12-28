"""Variable-amplitude fatigue: rainflow counting, Palmgren-Miner damage, and the `forge.py fatigue` options.

Every expected value comes from a published table or from a hand calculation written out here, never from the code
under test.
  * ASTM E1049-85 (2017), section 5.4.4 worked example, history -2, 1, -3, 5, -1, 3, -4, 4, -2. The standard itself
    is paywalled. The cycle list below is the one pyYeti prints for "the example from the ASTM paper"
    (https://pyyeti.readthedocs.io/en/latest/modules/generated/pyyeti.cyclecount.rainflow.html, amplitude = range/2)
    and the one in the pawelkn/rainflow README (https://github.com/pawelkn/rainflow); both agree with a hand count
    of the three-point procedure: ranges 3: 0.5, 4: 1.5, 6: 0.5, 8: 1.0, 9: 0.5 cycles.
  * S-N line: Shigley ch. 6, Steel-S235 with ka = kb = 1: Sut 360 MPa, f = 0.9 so S(1e3) = 324 MPa, Se = 180 MPa at 1e6.

Run:  python3 -m unittest tests.test_fatigue_miner
"""
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
FORGE = str(ROOT / "scripts" / "forge.py")
STEEL = ("Steel-S235",)
SUT, S1, SE = 360.0, 324.0, 180.0
B = math.log10(SE / S1) / (6.0 - 3.0)           # slope of log S against log N between 1e3 and 1e6 cycles


def life(sar):
    """Cycles to failure at a fully reversed amplitude sar between Se and S(1e3): the S-N line written out."""
    return 10.0 ** (3.0 + (math.log10(sar) - math.log10(S1)) / B)


def forge(*args):
    return subprocess.run([sys.executable, FORGE] + list(args), cwd=str(ROOT), capture_output=True, text=True,
                          timeout=120)


def miner(cycles, **kw):
    from forgelib import fatigue
    return fatigue.miner(cycles, "Steel-S235", ka=1, kb=1, **kw)


class Rainflow(unittest.TestCase):
    def test_astm_e1049_worked_example(self):
        from forgelib import fatigue
        got = fatigue.rainflow([-2, 1, -3, 5, -1, 3, -4, 4, -2])
        self.assertEqual(sorted(got), sorted([(3, -0.5, 0.5), (4, -1.0, 0.5), (4, 1.0, 1.0), (8, 1.0, 0.5),
                                              (9, 0.5, 0.5), (8, 0.0, 0.5), (6, 1.0, 0.5)]))
        by_range = {}
        for rng, _, count in got:
            by_range[rng] = by_range.get(rng, 0.0) + count
        self.assertEqual(by_range, {3: 0.5, 4: 1.5, 6: 0.5, 8: 1.0, 9: 0.5})

    def test_points_that_are_not_turning_points_are_ignored(self):
        from forgelib import fatigue
        self.assertEqual(sorted(fatigue.rainflow([-2, -2, 0, 1, -3, 0, 5, 5, -1, 3, -4, 4, -2])),
                         sorted(fatigue.rainflow([-2, 1, -3, 5, -1, 3, -4, 4, -2])))

    def test_one_up_and_down_is_one_cycle_as_two_half_cycles(self):
        from forgelib import fatigue
        self.assertEqual(sum(c for _, _, c in fatigue.rainflow([0, 10, 0])), 1.0)


class MinerSum(unittest.TestCase):
    def test_block_spectrum_matches_a_hand_calculated_miner_sum(self):
        """Block 1: 250 MPa fully reversed, 2000 cycles. Block 2: 0 to 300 MPa, 10000 cycles: Sa = Sm = 150, so the
        Goodman amplitude is 150/(1 - 150/360) = 257.142857. Block 3: 100 MPa fully reversed, below Se: no damage."""
        sar2 = 150.0 / (1.0 - 150.0 / SUT)
        d = 2000.0 / life(250.0) + 10000.0 / life(sar2)
        r = miner([(500.0, 0.0, 2000.0), (300.0, 150.0, 10000.0), (200.0, 0.0, 1e6)])
        self.assertAlmostEqual(r["damage_per_repeat"], d, places=9)
        self.assertAlmostEqual(r["life_repeats"], 1.0 / d, places=6)
        self.assertEqual(r["verdict"], "pass" if d <= 1 else "fail")
        self.assertAlmostEqual(sum(c["share"] for c in r["cycles"]), 1.0, places=9)

    def test_repeats_scale_the_damage_and_decide_the_verdict(self):
        base = miner([(500.0, 0.0, 100.0)])
        d = 100.0 / life(250.0)
        self.assertAlmostEqual(base["damage"], d, places=12)
        self.assertEqual(base["verdict"], "pass")
        r = miner([(500.0, 0.0, 100.0)], repeats=2.0 / d)
        self.assertAlmostEqual(r["damage"], 2.0, places=9)
        self.assertEqual(r["verdict"], "fail")
        self.assertAlmostEqual(r["life_repeats"], 1.0 / d, places=6)

    def test_haibach_continues_the_line_below_the_endurance_strength(self):
        """100 MPa is below Se = 180. The slope exponent is k = -1/B; Haibach uses 2k - 1 below Se from N = 1e6."""
        k = -1.0 / B
        n = 1e6 * (100.0 / SE) ** (-(2.0 * k - 1.0))
        plain = miner([(200.0, 0.0, 1000.0)])
        self.assertEqual(plain["damage"], 0.0)
        self.assertIsNone(plain["life_repeats"])
        h = miner([(200.0, 0.0, 1000.0)], haibach=True)
        self.assertAlmostEqual(h["damage"], 1000.0 / n, places=12)

    def test_a_compressive_mean_is_not_credited(self):
        self.assertAlmostEqual(miner([(500.0, -100.0, 1.0)])["damage"], miner([(500.0, 0.0, 1.0)])["damage"], places=15)

    def test_constant_amplitude_history_gives_the_single_cycle_life(self):
        """A history that swings between -250 and 250 MPa must give the same life as `check` for that cycle."""
        from forgelib import fatigue
        single = fatigue.check(250, -250, "Steel-S235", ka=1, kb=1)["life_cycles"]
        cycles = fatigue.rainflow([-250, 250, -250])               # one cycle: two half cycles
        r = miner(cycles)
        self.assertAlmostEqual(r["life_repeats"], single, delta=single * 1e-12)
        self.assertAlmostEqual(r["life_repeats"], life(250.0), delta=single * 1e-12)
        # a 0 to 250 MPa cycle too, so the mean-stress path is the one `check` uses
        s2 = fatigue.check(250, 0, "Steel-S235", ka=1, kb=1)["life_cycles"]
        self.assertAlmostEqual(miner([(250.0, 125.0, 1.0)])["life_repeats"], s2, delta=s2 * 1e-12)

    def test_plastics_are_refused(self):
        from forgelib import fatigue
        r = fatigue.miner([(10.0, 0.0, 1.0)], "PLA")
        self.assertIsNone(r["verdict"])
        self.assertIn("plastic", r["warnings"][0])


class BadInput(unittest.TestCase):
    def test_bad_histories_are_refused(self):
        from forgelib import fatigue
        for bad in ([], [5], [3, 3, 3], [0, float("nan"), 1], [0, float("inf"), 1], [0, "x", 1], [0, True, 1]):
            with self.assertRaises(ValueError, msg=repr(bad)):
                fatigue.rainflow(bad)

    def test_bad_blocks_are_refused(self):
        from forgelib import fatigue
        for bad in ("", ";", "1,2", "nan,0,1", "10,0,inf", "5,5,1", "0,10,1", "10,0,0", "10,0,-3", "a,b,c"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                fatigue.blocks_to_cycles(bad)

    def test_bad_options_are_refused(self):
        from forgelib import fatigue
        with self.assertRaises(ValueError):
            fatigue.miner([(10.0, 0.0, 1.0)], "Steel-S235", repeats=0)
        with self.assertRaises(ValueError):
            fatigue.miner([(10.0, 0.0, 1.0)], "Steel-S235", repeats=float("nan"))
        with self.assertRaises(ValueError):
            fatigue.miner([], "Steel-S235")


class Command(unittest.TestCase):
    def test_history_file_json_and_exit_status(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "h.csv"
            f.write_text("-250,250\n-250\n")
            r = forge("fatigue", "--history", str(f), "--material", "Steel-S235", "--ka", "1", "--kb", "1", "--json")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            j = json.loads(r.stdout)
            self.assertAlmostEqual(j["life_repeats"], life(250.0), delta=life(250.0) * 1e-9)
            f2 = Path(d) / "h.json"
            f2.write_text(json.dumps({"history": [-250, 250, -250]}))
            r = forge("fatigue", "--history", str(f2), "--material", "Steel-S235", "--ka", "1", "--kb", "1",
                      "--repeats", str(2 * life(250.0)))
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("fail", r.stdout)

    def test_blocks_and_refusals(self):
        r = forge("fatigue", "--blocks", "250,-250,10", "--material", "Steel-S235", "--ka", "1", "--kb", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("damage per repeat", r.stdout)
        for args in (["--blocks", "nan,0,1"], ["--blocks", "10,0,1", "--smax", "5"], ["--history", "/nonexistent.csv"],
                     ["--blocks", "10,0,1", "--history", "x"], []):
            r = forge("fatigue", "--material", "Steel-S235", *args)
            self.assertEqual(r.returncode, 2, (args, r.stdout))
            self.assertNotIn("Traceback", r.stdout + r.stderr)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "e.csv"
            f.write_text("")
            r = forge("fatigue", "--history", str(f), "--material", "Steel-S235")
            self.assertEqual(r.returncode, 2)
            f.write_text("1,2,nan\n")
            self.assertEqual(forge("fatigue", "--history", str(f), "--material", "Steel-S235").returncode, 2)


if __name__ == "__main__":
    unittest.main()
