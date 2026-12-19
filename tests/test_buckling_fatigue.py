"""Fatigue check and linear buckling: every expected value is a hand calculation from a textbook (Shigley,
"Mechanical Engineering Design", ch. 6) or a closed form (Euler column), never the output of the code under test.

Seams under test
  * forgelib.fatigue.check(...)   the dict in, dict out of the fatigue check, and the `forge.py fatigue` command
  * fem.run_case(model, {"type": "buckling", ...}, material)   the buckling eigenvalue case
What the tests do not do: look inside either module.

Run:  python3 -m unittest tests.test_buckling_fatigue   (the buckling part needs the simulation toolchain)
"""
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
FORGE = str(ROOT / "scripts" / "forge.py")


def forge(*args):
    return subprocess.run([sys.executable, FORGE] + list(args), cwd=str(ROOT), capture_output=True, text=True,
                          timeout=120)
HAS_SIM = all(importlib.util.find_spec(m) for m in ("numpy", "scipy", "skfem", "cadquery"))


class Goodman(unittest.TestCase):
    def test_fully_reversed_steel_matches_the_hand_calculation(self):
        """S235: Sut 360 MPa. Se' = 0.5*360 = 180; with ka = kb = 1 nothing else reduces it.
        Fully reversed 100 MPa: Sa = 100, Sm = 0, so 1/n = 100/180 and n = 1.8, with infinite life."""
        from forgelib import fatigue
        r = fatigue.check(100, -100, "Steel-S235", ka=1, kb=1)
        self.assertAlmostEqual(r["Se_MPa"], 180.0, places=6)
        self.assertAlmostEqual(r["sf_goodman"], 1.8, places=6)
        self.assertIsNone(r["life_cycles"])

    def test_tensile_mean_stress_costs_safety_factor_and_compressive_mean_is_not_credited(self):
        """Same steel, ka = kb = 1. Zero to 200 MPa: Sa = 100, Sm = 100, 1/n = 100/180 + 100/360 = 5/6, n = 1.2.
        Zero to -200 MPa has the same amplitude but a compressive mean; Goodman gives no credit for it,
        so it must equal the fully reversed 100 MPa answer, n = 1.8."""
        from forgelib import fatigue
        self.assertAlmostEqual(fatigue.check(200, 0, "Steel-S235", ka=1, kb=1)["sf_goodman"], 1.2, places=6)
        self.assertAlmostEqual(fatigue.check(0, -200, "Steel-S235", ka=1, kb=1)["sf_goodman"], 1.8, places=6)

    def test_a_notch_lowers_the_endurance_limit_by_the_fatigue_concentration_factor(self):
        """Stress concentration kt = 2 with notch sensitivity q = 0.8 (the default): kf = 1 + 0.8 (2 - 1) = 1.8,
        so Se = 180 / 1.8 = 100 and the fully reversed 100 MPa case drops from n = 1.8 to n = 1.0.
        With q = 1 the notch is fully effective: kf = 2, Se = 90."""
        from forgelib import fatigue
        r = fatigue.check(100, -100, "Steel-S235", ka=1, kb=1, kt=2)
        self.assertAlmostEqual(r["Se_MPa"], 100.0, places=6)
        self.assertAlmostEqual(r["sf_goodman"], 1.0, places=6)
        self.assertAlmostEqual(fatigue.check(100, -100, "Steel-S235", ka=1, kb=1, kt=2, q=1)["Se_MPa"], 90.0, places=6)


class EnduranceLimit(unittest.TestCase):
    def test_aluminium_uses_the_5e8_cycle_strength_and_the_default_machined_surface(self):
        """Aluminium has no true endurance limit. Shigley: Se' = 0.4 Sut at 5e8 cycles, so 6061-T6 (Sut 310 MPa)
        gives 124 MPa. The default surface is machined, ka = 4.51 Sut^-0.265 = 0.986 (Shigley), so
        Se = 0.986 * 124 = 122.3 MPa."""
        from forgelib import fatigue
        r = fatigue.check(100, -100, "Al6061-T6")
        self.assertAlmostEqual(r["Se_MPa"], 122.3, delta=0.1)
        self.assertAlmostEqual(r["sf_goodman"], 122.3 / 100.0, delta=0.002)
        self.assertEqual(r["life_basis_cycles"], 5e8)


class MarinFactors(unittest.TestCase):
    def test_load_and_reliability_factors_multiply_the_endurance_limit(self):
        """Axial loading kc = 0.85 and 90 % reliability ke = 0.897 (Shigley's values): with ka = kb = 1 the
        steel's 180 MPa becomes 180 * 0.85 * 0.897 = 137.241 MPa."""
        from forgelib import fatigue
        r = fatigue.check(100, -100, "Steel-S235", ka=1, kb=1, kc=0.85, ke=0.897)
        self.assertAlmostEqual(r["Se_MPa"], 137.241, places=3)


class FiniteLife(unittest.TestCase):
    """The S-N line is the straight line on log-log paper from f*Sut at 1e3 cycles (f = 0.9 below 483 MPa) to the
    endurance strength Se at 1e6 cycles for steel, 5e8 for aluminium. Worked by hand for 6061-T6 (Sut 310 MPa,
    f*Sut = 279 MPa, Se = 122.3 MPa at 5e8): the line drops log10(122.3/279) = -0.358 over 5.699 decades."""

    def test_stress_above_the_endurance_strength_gives_a_life_read_from_the_s_n_line(self):
        from forgelib import fatigue
        high = fatigue.check(180, -180, "Al6061-T6")["life_cycles"]
        mid = fatigue.check(140, -140, "Al6061-T6")["life_cycles"]
        self.assertAlmostEqual(high / 1.067e6, 1.0, delta=0.03)
        self.assertAlmostEqual(mid / 5.81e7, 1.0, delta=0.03)
        self.assertGreater(mid, high)

    def test_stress_below_the_endurance_strength_has_no_life_limit(self):
        from forgelib import fatigue
        self.assertIsNone(fatigue.check(100, -100, "Al6061-T6")["life_cycles"])

    def test_mean_stress_shortens_the_life_through_the_goodman_equivalent_amplitude(self):
        """6061-T6, 50 to 250 MPa: Sa = 100, Sm = 150. The equivalent fully reversed amplitude is
        100 / (1 - 150/310) = 193.75 MPa, which reads 3.3e5 cycles off the line, while the same 100 MPa
        amplitude with no mean stress is below the endurance strength and lasts indefinitely."""
        from forgelib import fatigue
        r = fatigue.check(250, 50, "Al6061-T6")
        self.assertAlmostEqual(r["life_cycles"] / 3.307e5, 1.0, delta=0.03)
        self.assertAlmostEqual(r["equivalent_amplitude_MPa"], 193.75, places=6)

    def test_a_load_beyond_the_line_reports_a_short_life_and_a_warning_instead_of_failing(self):
        """The S-N line only exists between 1e3 cycles and the endurance strength. 6061-T6 at 50 to 650 MPa has a
        mean stress (350 MPa) above its tensile strength (310 MPa): static failure on the first cycle. Fully
        reversed 300 MPa is above the 1e3-cycle strength f*Sut = 279 MPa: also under a thousand cycles."""
        from forgelib import fatigue
        for smax, smin in ((650, 50), (300, -300)):
            r = fatigue.check(smax, smin, "Al6061-T6")
            self.assertLess(r["sf_goodman"], 1.0)
            self.assertLessEqual(r["life_cycles"], 1000.0)
            self.assertTrue(any("1000 cycles" in w for w in r["warnings"]), r["warnings"])


class StrengthFraction(unittest.TestCase):
    def test_the_1000_cycle_strength_falls_with_the_tensile_strength(self):
        """Shigley's f is 0.9 up to 483 MPa and 0.86 at 690 MPa. A 690 MPa steel (Se = 345 MPa) fully reversed at
        450 MPa: the line runs from 0.86 * 690 = 593.4 MPa at 1e3 cycles to 345 MPa at 1e6, and reads 3.4e4 cycles.
        With f = 0.9 it would read 4.4e4."""
        from forgelib import fatigue
        steel = {"base": "Steel-S235", "uts_MPa": 690, "yield_MPa": 620}
        r = fatigue.check(450, -450, steel, ka=1, kb=1)
        self.assertAlmostEqual(r["Se_MPa"], 345.0, places=6)
        self.assertAlmostEqual(r["life_cycles"] / 3.39e4, 1.0, delta=0.01)


class BadInput(unittest.TestCase):
    def test_inputs_that_cannot_describe_a_stress_cycle_are_refused(self):
        from forgelib import fatigue
        for kwargs in ({"smax": -100, "smin": 100},          # swapped: a negative amplitude
                       {"smax": 50, "smin": 50, "kt": 0.5},  # a notch cannot reduce stress
                       {"smax": 50, "smin": -50, "q": 1.5},  # notch sensitivity runs from 0 to 1
                       {"smax": 50, "smin": -50, "ka": 0},   # a factor of zero
                       {"smax": 0, "smin": 0}):              # no stress at all
            args = dict(kwargs)
            smax, smin = args.pop("smax"), args.pop("smin")
            with self.assertRaises(ValueError, msg=str(kwargs)):
                fatigue.check(smax, smin, "Al6061-T6", **args)

    def test_a_steady_stress_is_a_static_check_against_the_tensile_strength(self):
        """No amplitude, only a 155 MPa mean in 6061-T6 (Sut 310): 1/n = 155/310, n = 2."""
        from forgelib import fatigue
        self.assertAlmostEqual(fatigue.check(155, 155, "Al6061-T6")["sf_goodman"], 2.0, places=6)


class YieldingPeak(unittest.TestCase):
    def test_the_peak_stress_is_compared_with_yield_and_a_peak_above_yield_is_flagged(self):
        """6061-T6 yields at 276 MPa. The peak of -100 to 200 MPa is 200 MPa: 276/200 = 1.38. A 0 to 300 MPa
        cycle peaks above yield (276/300 = 0.92); the S-N line then does not describe the part, because it
        yields on the first cycle."""
        from forgelib import fatigue
        ok = fatigue.check(200, -100, "Al6061-T6")
        self.assertAlmostEqual(ok["sf_yield"], 1.38, places=6)
        self.assertFalse(any("yield" in w for w in ok["warnings"]), ok["warnings"])
        bad = fatigue.check(300, 0, "Al6061-T6")
        self.assertAlmostEqual(bad["sf_yield"], 0.92, places=6)
        self.assertTrue(any("yield" in w for w in bad["warnings"]), bad["warnings"])


class Plastics(unittest.TestCase):
    def test_every_plastic_and_the_pcb_laminate_in_the_database_is_refused_with_the_reason(self):
        """A printed or moulded plastic has no endurance limit worth quoting: its fatigue life depends on the
        process, the layer direction, the frequency (self-heating) and the environment. The check says so and
        points at a test of the part instead of returning a number that looks like an answer."""
        from forgelib import fatigue
        for name in ("PLA", "PETG", "ABS", "ASA", "PA12", "PA-CF", "PC", "PC-ABS", "POM", "PP", "Resin-std", "FR4"):
            r = fatigue.check(20, 0, name)
            self.assertIsNone(r["sf_goodman"], name)
            self.assertIsNone(r["Se_MPa"], name)
            self.assertIsNone(r["life_cycles"], name)
            self.assertTrue(any("test the part" in w for w in r["warnings"]), (name, r["warnings"]))

    def test_a_metal_is_not_refused(self):
        from forgelib import fatigue
        self.assertIsNotNone(fatigue.check(20, 0, "Al6061-T6")["sf_goodman"])


def _box_model(dx, dy, dz, h):
    import cadquery as cq
    from forgelib import fem, meshing
    shape = cq.Workplane("XY").box(dx, dy, dz, centered=(False, False, False)).val()
    nodes, tets, info = meshing.mesh_shape(shape, h)
    return fem.Model(nodes, tets, info["geom_tol"], info)


CLAMP_X0 = [{"region": {"plane": {"axis": "x", "at": 0.0}}}]


def _column(force_x, n_modes=2):
    return {"type": "buckling", "n_modes": n_modes, "fixed": CLAMP_X0,
            "loads": [{"region": {"plane": {"axis": "x", "at": 100.0}}, "force": [force_x, 0.0, 0.0]}]}


@unittest.skipUnless(HAS_SIM, "the simulation dependencies are required (forge.py doctor --install)")
class BucklingColumn(unittest.TestCase):
    def test_cantilever_column_buckles_at_the_euler_load(self):
        """A 100 x 10 x 10 mm 6061-T6 column clamped at one end, loaded by 1000 N at the free end. Euler:
        P_cr = pi^2 E I / (2 L)^2 with I = 10^4 / 12 mm^4 = 14.2 kN, so the load factor is 14.2. The square
        section has two equal bending axes, so the first two modes are a pair with the same factor."""
        from forgelib import fem, materials
        mat = materials.resolve("Al6061-T6")
        euler = math.pi ** 2 * mat["E"] * (10.0 ** 4 / 12.0) / (2.0 * 100.0) ** 2
        res = fem.run_case(_box_model(100, 10, 10, 4.0), _column(-1000.0), mat)
        self.assertEqual(res["type"], "buckling")
        self.assertAlmostEqual(res["metrics"]["critical_load_N"] / euler, 1.0, delta=0.03)
        self.assertAlmostEqual(res["metrics"]["buckling_factor_1"], euler / 1000.0, delta=0.03 * euler / 1000.0)
        self.assertAlmostEqual(res["factors"][1] / res["factors"][0], 1.0, delta=0.01)


    def test_a_tension_load_has_nothing_to_buckle(self):
        from forgelib import fem, materials
        with self.assertRaisesRegex(ValueError, "no buckling mode"):
            fem.run_case(_box_model(100, 10, 10, 5.0), _column(+1000.0), materials.resolve("Al6061-T6"))

    def test_the_critical_load_does_not_depend_on_the_size_of_the_applied_load_and_overload_is_flagged(self):
        """Linear buckling scales the load: 20 kN is above the 14.2 kN Euler load, so its factor is 0.71 (below 1,
        flagged), and the critical load it reports is still the same 14.2 kN."""
        from forgelib import fem, materials
        mat = materials.resolve("Al6061-T6")
        euler = math.pi ** 2 * mat["E"] * (10.0 ** 4 / 12.0) / (2.0 * 100.0) ** 2
        res = fem.run_case(_box_model(100, 10, 10, 5.0), _column(-20000.0, n_modes=1), mat, keep_fields=True)
        self.assertAlmostEqual(res["metrics"]["critical_load_N"] / euler, 1.0, delta=0.04)
        self.assertLess(res["metrics"]["buckling_factor_1"], 1.0)
        self.assertTrue(any("buckles under the applied load" in w for w in res["warnings"]), res["warnings"])
        mode = res["fields"]["mode1_U"]
        self.assertEqual(mode.shape[0], 3)
        self.assertLess(abs(mode[0]).max(), 0.2 * abs(mode[1:]).max())       # sideways bending, not shortening


COLUMN_DESIGN = '''
import cadquery as cq
PARAMS = {"L": 100.0, "a": 10.0}
MATERIAL = "Al6061-T6"
def build(p):
    return cq.Workplane("XY").box(p["L"], p["a"], p["a"], centered=False)
def cases(p):
    return {"column": {"type": "buckling", "n_modes": 2, "mesh": {"h": 5.0},
                       "fixed": [{"region": {"plane": {"axis": "x", "at": 0.0}}}],
                       "loads": [{"region": {"plane": {"axis": "x", "at": p["L"]}}, "force": [-1000.0, 0, 0]}]}}
'''


@unittest.skipUnless(HAS_SIM, "the simulation dependencies are required (forge.py doctor --install)")
class BucklingPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import tempfile
        from forgelib import evaluate, render
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        (root / "design.py").write_text(COLUMN_DESIGN)
        cls.out = root / "run"
        cls.res = evaluate.evaluate(str(root / "design.py"), out_dir=str(cls.out), keep_fields=True, export=False)
        cls.files = render.render_result(cls.res, str(cls.out)) if cls.res["ok"] else {}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_case_runs_inside_a_design_and_its_metrics_are_flattened(self):
        self.assertTrue(self.res["ok"], self.res.get("error"))
        self.assertIn("column.critical_load_N", self.res["metrics"])
        self.assertIn("column.buckling_factor_1", self.res["metrics"])

    def test_the_summary_states_the_factors_and_the_limits_of_the_number(self):
        from forgelib import evaluate
        text = evaluate.summarize(self.res)
        self.assertIn("buckling factors", text)
        self.assertIn("critical load", text)
        self.assertIn("perfect part", text)

    def test_the_mode_shape_picture_is_drawn(self):
        self.assertIn("column_mode1", self.files)
        self.assertGreater(Path(self.files["column_mode1"]).stat().st_size, 5000)


class FatigueCommand(unittest.TestCase):
    """`forge.py fatigue`: exit 0 when the part passes the Goodman line, 1 when it does not, 2 when no verdict
    can be given (a plastic, bad input)."""

    def test_a_part_inside_the_goodman_line_passes(self):
        r = forge("fatigue", "--smax", "100", "--smin", "-100", "--material", "Steel-S235", "--ka", "1", "--kb", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("1.80", r.stdout)

    def test_a_part_outside_the_goodman_line_fails_with_a_finite_life(self):
        r = forge("fatigue", "--smax", "200", "--smin", "-200", "--material", "Steel-S235", "--ka", "1", "--kb", "1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("0.90", r.stdout)
        self.assertIn("cycles", r.stdout)

    def test_a_plastic_gets_no_verdict_and_the_reason_and_json_is_machine_readable(self):
        r = forge("fatigue", "--smax", "20", "--smin", "0", "--material", "PETG")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("test the part", r.stdout)
        j = forge("fatigue", "--smax", "100", "--smin", "-100", "--material", "Steel-S235", "--ka", "1", "--kb", "1",
                  "--json")
        self.assertEqual(j.returncode, 0, j.stdout + j.stderr)
        self.assertAlmostEqual(json.loads(j.stdout)["sf_goodman"], 1.8, places=6)

    def test_an_unknown_material_is_an_error_not_a_traceback(self):
        r = forge("fatigue", "--smax", "20", "--smin", "0", "--material", "Unobtainium")
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertIn("Unobtainium", r.stdout)


if __name__ == "__main__":
    unittest.main()
