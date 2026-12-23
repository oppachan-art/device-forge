"""Pipe pressure drop, convection coefficients and box temperature: `forge.py calc pipe | convection | enclosure`.

Seams under test
  * forgelib.fluid   properties of air and water, the friction factor, the correlations and the three calculators
  * forge.py calc    command line in, table out, units written after values, bad input refused without a traceback
No expected value comes from the code under test. The sources are: property values computed with CoolProp 8.1 (IAPWS-95
water, Lemmon air) at temperatures between the rows of the tables, the Hagen-Poiseuille law, the Colebrook equation itself
and the Moody chart, the Blasius and von Karman friction laws, the textbook Churchill-Chu, McAdams, Pohlhausen, Gnielinski and
Dittus-Boelter correlations worked by hand, and the Stefan-Boltzmann law.

Run:  python3 -m unittest tests.test_fluid
"""
import json
import math
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from forgelib import fluid  # noqa: E402

FORGE = str(ROOT / "scripts" / "forge.py")
SIGMA = 5.670374419e-8
MU20, RHO20, K20 = 1.0016e-3, 998.21, 0.5980          # water at 20 C (CoolProp)


class Properties(unittest.TestCase):
    # deg C: density, viscosity, conductivity, heat capacity, expansion coefficient
    WATER = {12.5: (999.44, 1.2171e-3, 0.5839, 4191.5, 1.204e-4), 37.5: (993.15, 6.8462e-4, 0.6252, 4179.3, 3.660e-4),
             72.0: (976.61, 3.9274e-4, 0.6613, 4191.3, 5.957e-4), 97.0: (960.49, 2.9071e-4, 0.6760, 4212.3, 7.345e-4)}
    AIR = {5.0: (1.2697, 1.7468e-5, 0.02474, 1005.8), 25.0: (1.1843, 1.8448e-5, 0.02625, 1006.3),
           45.0: (1.1097, 1.9401e-5, 0.02772, 1007.2), 90.0: (0.9720, 2.1455e-5, 0.03093, 1010.3),
           175.0: (0.7874, 2.5049e-5, 0.03664, 1020.8)}

    def close(self, got, want, fraction, what):
        self.assertLessEqual(abs(got - want), fraction * abs(want), "%s: got %.6g, CoolProp %.6g" % (what, got, want))

    def test_water_between_the_table_rows(self):
        for t, (rho, mu, k, cp, beta) in self.WATER.items():
            p = fluid.water(t)
            for key, want, fraction in (("rho", rho, 0.0005), ("mu", mu, 0.0025), ("k", k, 0.001), ("cp", cp, 0.001),
                                        ("beta", beta, 0.01)):
                self.close(p[key], want, fraction, "%s of water at %g C" % (key, t))

    def test_air_between_the_table_rows(self):
        for t, (rho, mu, k, cp) in self.AIR.items():
            p = fluid.air(t)
            for key, want, fraction in (("rho", rho, 0.0015), ("mu", mu, 0.0015), ("k", k, 0.001), ("cp", cp, 0.001),
                                        ("beta", 1.0 / (t + 273.15), 1e-9)):
                self.close(p[key], want, fraction, "%s of air at %g C" % (key, t))
        self.assertAlmostEqual(fluid.air(25)["pr"], 0.707, delta=0.002)

    def test_temperatures_outside_the_tables_are_refused(self):
        for reading in (lambda: fluid.water(0.5), lambda: fluid.water(100), lambda: fluid.air(-30), lambda: fluid.air(250)):
            with self.assertRaisesRegex(ValueError, "tabulated"):
                reading()


class Friction(unittest.TestCase):
    def test_the_solution_satisfies_the_colebrook_equation(self):
        for re in (2.4e3, 1e4, 1e5, 1e6, 1e8):
            for rel in (0.0, 1e-5, 1e-3, 0.02, 0.05):
                f = fluid.colebrook(re, rel)
                residual = 1 / math.sqrt(f) + 2 * math.log10(rel / 3.7 + 2.51 / (re * math.sqrt(f)))
                self.assertAlmostEqual(residual, 0.0, places=9, msg="Re %g, e/D %g" % (re, rel))

    def test_the_moody_chart_and_its_limits(self):
        self.assertAlmostEqual(fluid.colebrook(1e5, 0.001), 0.0222, delta=0.0002)
        self.assertAlmostEqual(fluid.colebrook(1e5, 0.0), 0.0180, delta=0.0002)        # Blasius gives 0.0178 here
        von_karman = (-2 * math.log10(0.01 / 3.7)) ** -2                               # fully rough: 0.0379
        self.assertAlmostEqual(fluid.colebrook(1e9, 0.01) / von_karman, 1.0, delta=0.001)


class Pipe(unittest.TestCase):
    def test_a_laminar_tube_obeys_hagen_poiseuille(self):
        q, d, length = 1e-6, 2e-3, 1.0                                                 # 60 mL/min through 2 mm, 1 m
        want = 128 * MU20 * length * q / (math.pi * d ** 4)                            # 2551 Pa
        r = fluid.pipe(d_mm=2, length_m=1, flow_ml_min=60)
        self.assertEqual(r["regime"], "laminar")
        self.assertAlmostEqual(r["dp_pa"] / want, 1.0, delta=0.001)
        v = q / (math.pi * d * d / 4)
        self.assertAlmostEqual(r["velocity_m_s"], v, delta=1e-9)
        self.assertAlmostEqual(r["reynolds"] / (RHO20 * v * d / MU20), 1.0, delta=0.001)
        same = fluid.pipe(d_mm=2, length_m=1, velocity_m_s=v)
        self.assertAlmostEqual(same["dp_pa"] / r["dp_pa"], 1.0, delta=1e-9)
        self.assertAlmostEqual(same["flow_ml_min"], 60.0, delta=1e-6)

    def test_bends_and_fittings_add_k_velocity_heads(self):
        plain = fluid.pipe(d_mm=2, length_m=1, flow_ml_min=60)["dp_pa"]
        fitted = fluid.pipe(d_mm=2, length_m=1, flow_ml_min=60, k_minor=1.5)["dp_pa"]
        v = 1e-6 / (math.pi * 1e-6)
        self.assertAlmostEqual(fitted - plain, 1.5 * RHO20 * v * v / 2, delta=0.2)

    def test_a_turbulent_tube_agrees_with_blasius_and_adds_up(self):
        r = fluid.pipe(d_mm=8, length_m=5, flow_ml_min=2000, k_minor=1.5)
        q = 2e-3 / 60
        v = q / (math.pi * 0.004 ** 2)
        blasius = 0.316 * (RHO20 * v * 0.008 / MU20) ** -0.25                          # Re 5287
        self.assertEqual(r["regime"], "turbulent")
        self.assertAlmostEqual(r["friction_factor"] / blasius, 1.0, delta=0.02)
        self.assertAlmostEqual(r["dp_pa"] / ((blasius * 5 / 0.008 + 1.5) * RHO20 * v * v / 2), 1.0, delta=0.02)
        self.assertAlmostEqual(r["head_m"] * RHO20 * 9.80665 / r["dp_pa"], 1.0, delta=0.001)
        self.assertAlmostEqual(r["hydraulic_power_mw"] / (r["dp_pa"] * q * 1e3), 1.0, delta=1e-9)

    def test_a_rough_pipe_loses_more_than_a_smooth_one(self):
        smooth, steel = [fluid.pipe(d_mm=25, length_m=10, velocity_m_s=2, rough_mm=e)["dp_pa"] for e in (0.0015, 0.045)]
        self.assertGreater(steel, 1.1 * smooth)

    def test_flows_that_are_not_settled_are_flagged(self):
        transitional = fluid.pipe(d_mm=10, length_m=5, velocity_m_s=0.3)               # Re 2990
        self.assertEqual(transitional["regime"], "transitional")
        self.assertIn("laminar or turbulent", transitional["warnings"])
        self.assertIn("developing", fluid.pipe(d_mm=10, length_m=0.05, velocity_m_s=0.1)["warnings"])     # needs 0.5 m
        self.assertIn("atmospheric", fluid.pipe(d_mm=1, length_m=2, velocity_m_s=100, fluid="air")["warnings"])
        self.assertIsNone(fluid.pipe(d_mm=2, length_m=1, flow_ml_min=60)["warnings"])

    def test_impossible_inputs_are_refused(self):
        good = dict(d_mm=2, length_m=1, flow_ml_min=1)
        for change, why in ((dict(flow_ml_min=None), "exactly one"), (dict(velocity_m_s=1), "exactly one"),
                            (dict(d_mm=0), "d_mm"), (dict(length_m=-1), "length_m"), (dict(flow_ml_min="fast"), "flow_ml_min"),
                            (dict(rough_mm=-0.1), "rough_mm"), (dict(k_minor=-1), "k_minor"), (dict(fluid="oil"), "air or water"),
                            (dict(temp_c=150), "tabulated")):
            with self.assertRaisesRegex(ValueError, why, msg=str(change)):
                fluid.pipe(**dict(good, **change))


class NaturalConvection(unittest.TestCase):
    def test_a_vertical_wall_by_hand(self):
        # 100 mm wall at 55 C in air at 25 C: film 40 C, Ra 2.29e6, Nu 20.69, h = Nu k / L = 5.66
        r = fluid.convection("vertical", length_mm=100, t_fluid_c=25, t_surface_c=55)
        self.assertAlmostEqual(r["rayleigh"] / 2.29e6, 1.0, delta=0.01)
        self.assertAlmostEqual(r["h_w_m2k"], 5.66, delta=0.03)
        self.assertEqual(r["property_temp_c"], 40.0)

    def test_churchill_and_chu_at_ra_1e9_by_hand(self):
        self.assertAlmostEqual(fluid.nusselt_vertical(1e9, 0.71), 122.85, delta=0.1)

    def test_the_laminar_textbook_form_agrees_where_it_applies(self):
        for ra in (1e4, 1e5, 1e6, 1e7):
            laminar = 0.68 + 0.670 * ra ** 0.25 / (1 + (0.492 / 0.71) ** (9 / 16)) ** (4 / 9)
            self.assertAlmostEqual(fluid.nusselt_vertical(ra, 0.71) / laminar, 1.0, delta=0.08)

    def test_horizontal_plates_follow_mcadams(self):
        self.assertAlmostEqual(fluid.nusselt_horizontal(1e6, True), 17.08, delta=0.02)          # 0.54 Ra^(1/4)
        self.assertAlmostEqual(fluid.nusselt_horizontal(1e9, True), 150.0, delta=0.2)           # 0.15 Ra^(1/3)
        self.assertAlmostEqual(fluid.nusselt_horizontal(1e8, False), 27.0, delta=0.05)          # 0.27 Ra^(1/4)

    def test_no_correlation_jumps(self):
        # across a jump a sizing search can stop where no temperature balances the power
        laws = (lambda ra: fluid.nusselt_vertical(ra, 0.71), lambda ra: fluid.nusselt_horizontal(ra, True),
                lambda ra: fluid.nusselt_horizontal(ra, False))
        for ra in (1e4, 4.7e6, 1e7, 1e9, 1e11):
            for law in laws:
                self.assertAlmostEqual(law(ra * 1.0001) / law(ra * 0.9999), 1.0, delta=0.001, msg="Ra %g" % ra)

    def test_heat_leaves_best_from_a_hot_face_that_looks_up(self):
        warm = dict(length_mm=25, t_fluid_c=25, t_surface_c=55)
        cold = dict(length_mm=25, t_fluid_c=55, t_surface_c=25)
        up, down = [fluid.convection("horizontal_" + way, **warm) for way in ("up", "down")]
        self.assertAlmostEqual(up["h_w_m2k"], 8.13, delta=0.05)                        # 0.54 Ra^(1/4), Ra 3.58e4
        self.assertGreater(up["h_w_m2k"], 1.5 * down["h_w_m2k"])
        self.assertIn("strong", up["correlation"])
        self.assertIn("strong", fluid.convection("horizontal_down", **cold)["correlation"])
        self.assertIn("outside", down["warnings"])                                     # Ra is below the weak-side fit

    def test_water_that_these_correlations_cannot_describe_is_refused(self):
        for t_fluid, t_surface, why in ((1, 3, "4 C"), (2, 10, "4 C"), (10, 2, "4 C"), (4, 4.02, "4 C"), (20, 120, "boil")):
            with self.assertRaisesRegex(ValueError, why):
                fluid.convection("vertical", 100, t_fluid, t_surface_c=t_surface, fluid="water")
        self.assertGreater(fluid.convection("vertical", 100, 20, t_surface_c=40, fluid="water")["h_w_m2k"], 100)


class ForcedConvection(unittest.TestCase):
    def test_a_flat_plate_by_hand(self):
        # air at 1 m/s over 100 mm, film 40 C: Re 5880, Nu = 0.664 Re^(1/2) Pr^(1/3) = 45.3, h = 12.4
        r = fluid.convection("plate", 100, 25, t_surface_c=55, velocity_m_s=1)
        self.assertAlmostEqual(r["reynolds"], 5882, delta=30)
        self.assertAlmostEqual(r["h_w_m2k"], 12.4, delta=0.07)

    def test_the_turbulent_plate_and_the_switch(self):
        self.assertAlmostEqual(fluid.nusselt_plate(1e6, 0.7), 1299.5, delta=1.0)
        self.assertAlmostEqual(fluid.nusselt_plate(5.0001e5, 0.7) / fluid.nusselt_plate(4.9999e5, 0.7), 1.0, delta=0.002)

    def test_laminar_tube_flow(self):
        r = fluid.convection("pipe", 4, 20, velocity_m_s=0.1, fluid="water")           # Re 399, Pr 7.0
        self.assertEqual(r["nusselt"], 3.66)
        self.assertAlmostEqual(r["h_w_m2k"], 3.66 * K20 / 0.004, delta=1.0)
        self.assertEqual(fluid.convection("pipe", 4, 20, velocity_m_s=0.1, fluid="water", wall="flux")["nusselt"], 4.36)
        self.assertIn("559 mm", r["warnings"])                                         # thermal entrance, 0.05 Re Pr D

    def test_turbulent_tube_flow(self):
        self.assertAlmostEqual(fluid.nusselt_gnielinski(1e5, 7.0), 599.1, delta=0.5)
        r = fluid.convection("pipe", 10, 20, velocity_m_s=10.034, fluid="water")       # Re 1e5
        self.assertAlmostEqual(r["nusselt"] / 599.1, 1.0, delta=0.002)
        self.assertAlmostEqual(r["nusselt_dittus_boelter"] / 501.0, 1.0, delta=0.002)  # heating: Pr^0.4
        cooled = fluid.convection("pipe", 10, 20, velocity_m_s=10.034, fluid="water", t_surface_c=5)
        self.assertAlmostEqual(cooled["nusselt_dittus_boelter"] / 412.4, 1.0, delta=0.002)
        for t_surface in (60, 80):                  # the properties are those of the stream, whatever the wall is at
            hot = fluid.convection("pipe", 10, 20, velocity_m_s=10.034, fluid="water", t_surface_c=t_surface)
            self.assertEqual((hot["h_w_m2k"], hot["property_temp_c"]), (r["h_w_m2k"], 20.0))

    def test_flow_beyond_the_fitted_range_is_flagged(self):
        r = fluid.convection("pipe", 100, 20, velocity_m_s=60, fluid="water")          # Re 6e6
        self.assertIn("5e+06", r["warnings"])

    def test_between_laminar_and_turbulent_the_lower_value_is_shown(self):
        r = fluid.convection("pipe", 10, 20, velocity_m_s=0.3, fluid="water")          # Re 2990
        self.assertEqual(r["nusselt"], 3.66)
        self.assertIn("2300 and 4000", r["warnings"])

    def test_impossible_inputs_are_refused(self):
        for args, kwargs, why in ((("sideways", 10, 20), {}, "mode must be"),
                                  (("vertical", 10, 20), {}, "t_surface_c"),
                                  (("vertical", 10, 20), {"t_surface_c": 20}, "same temperature"),
                                  (("plate", 10, 20), {}, "velocity_m_s"),
                                  (("vertical", 10, 20), {"t_surface_c": 40, "velocity_m_s": 2}, "forced"),     # not silently ignored
                                  (("pipe", 10, 20), {"velocity_m_s": 1, "wall": "warm"}, "wall must be"),
                                  (("vertical", 0, 20), {"t_surface_c": 40}, "length_mm")):
            with self.assertRaisesRegex(ValueError, why, msg=str(args)):
                fluid.convection(*args, **kwargs)


class Radiation(unittest.TestCase):
    def test_the_linear_coefficient_is_the_stefan_boltzmann_law(self):
        self.assertAlmostEqual(fluid.radiation_h(76.85, 26.85, 1.0), 7.832, delta=0.001)        # 350 K to 300 K
        for ts, ta in ((30, 25), (90, -10)):
            exact = 0.8 * SIGMA * ((ts + 273.15) ** 4 - (ta + 273.15) ** 4)
            self.assertAlmostEqual(fluid.radiation_h(ts, ta, 0.8) * (ts - ta) / exact, 1.0, delta=1e-12)


class Enclosure(unittest.TestCase):
    BOX = dict(width_mm=100, depth_mm=100, height_mm=50, power_w=2)

    def test_a_small_box_losing_two_watts_is_about_five_kelvin_warm(self):
        # 0.04 m2 at about 4 (convection) + 5.6 (radiation) W/m2K: 2 / (10 x 0.04) = 5 K
        r = fluid.enclosure(**self.BOX)
        self.assertTrue(4.0 < r["rise_k"] < 6.0, r["rise_k"])
        self.assertAlmostEqual(r["area_m2"], 0.04)

    def test_the_heat_balances_and_the_radiated_part_is_stefan_boltzmann(self):
        r = fluid.enclosure(**self.BOX)
        self.assertAlmostEqual(r["convection_w"] + r["radiation_w"], 2.0, delta=1e-6)
        ts, ta = r["t_surface_c"] + 273.15, 25 + 273.15
        self.assertAlmostEqual(r["radiation_w"] / (0.9 * SIGMA * 0.04 * (ts ** 4 - ta ** 4)), 1.0, delta=1e-6)

    def test_the_balance_holds_wherever_a_correlation_changes(self):
        # a 0.8 m cabinet: as the power rises the sides pass Ra 1e9 and the top passes 1e7
        for power in range(20, 900, 7):
            r = fluid.enclosure(500, 500, 800, power)
            self.assertAlmostEqual((r["convection_w"] + r["radiation_w"]) / power, 1.0, delta=1e-6, msg="%g W" % power)

    def test_what_makes_a_box_hotter(self):
        base = fluid.enclosure(**self.BOX)["t_surface_c"]
        self.assertGreater(fluid.enclosure(**dict(self.BOX, power_w=4))["t_surface_c"], base + 3)
        self.assertGreater(fluid.enclosure(**self.BOX, emissivity=0.1)["t_surface_c"], base + 1)
        self.assertGreater(fluid.enclosure(**self.BOX, bottom="insulated")["t_surface_c"], base + 0.5)
        self.assertLess(fluid.enclosure(**dict(self.BOX, height_mm=100))["t_surface_c"], base)
        self.assertEqual(fluid.enclosure(**self.BOX, emissivity=0)["radiation_w"], 0.0)

    def test_impossible_boxes_are_refused(self):
        for change, why in ((dict(emissivity=1.5), "between 0 and 1"), (dict(bottom="open"), "exposed or insulated"),
                            (dict(power_w=5000), "250 C"), (dict(width_mm=-1), "width_mm"), (dict(power_w=0), "power_w"),
                            (dict(t_ambient_c=-40), "tabulated")):
            with self.assertRaisesRegex(ValueError, why, msg=str(change)):
                fluid.enclosure(**dict(self.BOX, **change))


class CommandLine(unittest.TestCase):
    def calc(self, *args):
        return subprocess.run([sys.executable, FORGE, "calc"] + list(args), cwd=str(ROOT), capture_output=True, text=True, timeout=120)

    def values(self, *args):
        out = self.calc("--json", *args)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_the_commands_are_listed_and_print_a_table(self):
        listing = self.calc("--help").stdout
        for name in ("pipe", "convection", "enclosure"):
            self.assertIn(name, listing)
        out = self.calc("pipe", "d_mm=2", "length_m=1", "flow_ml_min=60")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertRegex(out.stdout, r"dp_pa\s+2550")

    def test_a_unit_written_after_a_value_is_not_read_as_milli(self):
        plain = self.values("pipe", "d_mm=2", "length_m=1", "flow_ml_min=60", "temp_c=25")
        typed = self.values("pipe", "d_mm=2mm", "length_m=1m", "flow_ml_min=60ml/min", "temp_c=25C")
        self.assertEqual(typed["dp_pa"], plain["dp_pa"])
        self.assertEqual(self.values("battery", "capacity_mah=2000mAh", "avg_ma=10mA")["hours"],
                         self.values("battery", "capacity_mah=2000", "avg_ma=10")["hours"])
        for wrong in ("length_m=100cm", "length_m=2k"):
            out = self.calc("pipe", "d_mm=2", wrong, "flow_ml_min=60")
            self.assertEqual(out.returncode, 2, wrong)
            self.assertIn("length_m is in m", out.stderr)
        self.assertIn("t_fluid_c is in deg C", self.calc("convection", "mode=vertical", "length_mm=9", "t_fluid_c=300K").stderr)

    def test_words_stay_words(self):
        r = self.values("convection", "mode=pipe", "length_mm=4", "t_fluid_c=20", "velocity_m_s=0.1", "fluid=water", "wall=flux")
        self.assertEqual(r["nusselt"], 4.36)
        r = self.values("enclosure", "width_mm=100", "depth_mm=100", "height_mm=50", "power_w=2", "bottom=insulated")
        self.assertIsNone(r["h_conv_bottom_w_m2k"])

    def test_bad_input_is_refused_with_exit_status_2_and_a_reason_not_a_traceback(self):
        for args in (["pipe", "d_mm=2", "length_m=1"], ["convection", "mode=up", "length_mm=1", "t_fluid_c=20"],
                     ["enclosure", "width_mm=100"], ["pipe", "d_mm=two", "length_m=1", "flow_ml_min=1"]):
            out = self.calc(*args)
            self.assertEqual(out.returncode, 2, out.stdout)
            self.assertNotIn("Traceback", out.stderr)


if __name__ == "__main__":
    unittest.main()
