"""Trace impedance: `forge.py calc microstrip | stripline | coplanar | diff-microstrip | diff-stripline`.

Seams under test
  * forgelib.tline     reading lengths, the closed formulas, and the five calculators (width in, Z0 out; Z0 in, width out)
  * forgelib.tline2d   the 2-D field solver, against exact results, published formulas and scaling laws
  * forge.py calc      command line in, table out, bad input refused without a traceback
No expected value comes from the code under test. The sources are: Cohn's exact stripline point where K(k) = K(k') (then
Z0 = 30 pi / sqrt(er) whatever the width), Pozar's and Wheeler's microstrip formulas, the IPC-2141 stripline and differential
formulas, the thick-substrate limit of a coplanar line, the parallel-plate limit of a wide strip, the speed of light, and
scaling laws (permittivity, size, mesh, box). The field solver is the reference for geometry the formulas do not cover, so it
is held to those sources first.

Run:  python3 -m unittest tests.test_tline        (about a minute: the field solver runs a few dozen times)
"""
import functools
import json
import math
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

from scipy.special import ellipk

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from forgelib import tline, tline2d  # noqa: E402

FORGE = str(ROOT / "scripts" / "forge.py")
# k = sech(pi w / 2b) = 1 / sqrt(2) makes K(k) = K(k'), so a thin strip of this width has Z0 = 30 pi / sqrt(er) exactly
W_OVER_B_EXACT = 2.0 * math.log(1.0 + math.sqrt(2.0)) / math.pi
PS_PER_MM_IN_VACUUM = 1e-3 / 299792458.0 * 1e12            # 3.3356 ps: light takes this long to cross 1 mm


def stripline_field(w, b, er, t, **kwargs):
    return tline2d.line([(b, er)], (-w / 2, w / 2, (b - t) / 2, (b + t) / 2), ymax=b, **kwargs)["z0"]


def pozar_microstrip(u, er):
    """Pozar, Microwave Engineering: the microstrip design formulas for a strip of no thickness, u = w / h."""
    eps = (er + 1) / 2 + (er - 1) / 2 / math.sqrt(1 + 12 / u)
    if u <= 1:
        return 60 / math.sqrt(eps) * math.log(8 / u + u / 4)
    return 120 * math.pi / (math.sqrt(eps) * (u + 1.393 + 0.667 * math.log(u + 1.444)))


def ipc_stripline(w, b, er, t):
    """IPC-2141: Z0 = 60 / sqrt(er) ln(4 b / (0.67 pi (0.8 w + t))), for w / (b - t) below about 0.35 and t / b below 0.25."""
    return 60 / math.sqrt(er) * math.log(4 * b / (0.67 * math.pi * (0.8 * w + t)))


def ipc_differential_microstrip(w, h, er, s, t=0.035):
    """IPC-2141: Zdiff = 2 Z0 (1 - 0.48 exp(-0.96 s / h))."""
    return 2 * tline.microstrip_z0(w, h, er, t)[0] * (1 - 0.48 * math.exp(-0.96 * s / h))


@functools.lru_cache(maxsize=None)
def micro_pair(w, s=0.15):
    return tline.diff_microstrip(h=0.2, er=4.2, s=s, w=w)


@functools.lru_cache(maxsize=None)
def cpw(t):
    """A 0.3 mm strip with 0.15 mm gaps on 0.5 mm of FR-4 over a ground plane, with copper of thickness t."""
    return tline.coplanar(h=0.5, er=4.2, s=0.15, w=0.3, t=t)


class Lengths(unittest.TestCase):
    def test_every_unit_is_converted_to_mm(self):
        cases = {"0.2mm": 0.2, "200um": 0.2, "200µm": 0.2, "8mil": 0.2032, "0.008in": 0.2032, "1cm": 10.0, "1.6": 1.6,
                 ".5mm": 0.5, "5.": 5.0, "62 mil": 1.5748, "1e-1mm": 0.1}
        for text, mm in cases.items():
            self.assertAlmostEqual(tline.length_mm(text), mm, places=9, msg=text)
        self.assertEqual(tline.length_mm(1.6), 1.6)

    def test_text_that_is_not_a_length_is_refused_and_names_the_parameter(self):
        for bad in ("abc", "3 furlongs", "", "nan", "--2", "mm"):
            with self.assertRaises(ValueError, msg=repr(bad)) as caught:
                tline.length_mm(bad, "h")
            self.assertIn("h:", str(caught.exception))
        for bad in (float("nan"), float("inf"), True):
            with self.assertRaises(ValueError, msg=repr(bad)):
                tline.length_mm(bad, "h")


class Formulas(unittest.TestCase):
    def test_microstrip_agrees_with_pozar_for_a_strip_of_no_thickness(self):
        """Two published fits to the same physics: they must agree within the 1% either claims."""
        for u, er in ((3.0, 4.4), (2.0, 3.5), (0.5, 4.4), (1.0, 9.8)):
            z, _ = tline.microstrip_z0(u, 1.0, er, t=0.0)
            self.assertAlmostEqual(z / pozar_microstrip(u, er), 1.0, delta=0.01, msg="w/h=%g er=%g" % (u, er))

    def test_microstrip_in_air_is_wheelers_air_line_and_has_eps_eff_one(self):
        for u in (0.25, 0.5, 1.0):
            z, eps = tline.microstrip_z0(u, 1.0, 1.0, t=0.0)
            self.assertAlmostEqual(eps, 1.0, places=6)
            self.assertAlmostEqual(z / (60 * math.log(8 / u + u / 4)), 1.0, delta=0.004, msg="w/h=%g" % u)

    def test_effective_permittivity_lies_between_air_and_the_substrate_and_grows_with_width(self):
        eps = [tline.microstrip_z0(u, 1.0, 4.4)[1] for u in (0.1, 1.0, 10.0)]
        self.assertTrue(1.0 < eps[0] < eps[1] < eps[2] < 4.4, eps)

    def test_impedance_falls_with_width_and_permittivity_and_rises_with_substrate_height(self):
        base = tline.microstrip_z0(1.0, 1.0, 4.4)[0]
        self.assertLess(tline.microstrip_z0(2.0, 1.0, 4.4)[0], base)
        self.assertLess(tline.microstrip_z0(1.0, 1.0, 6.0)[0], base)
        self.assertGreater(tline.microstrip_z0(1.0, 1.0, 3.0)[0], base)
        self.assertGreater(tline.microstrip_z0(1.0, 2.0, 4.4)[0], base)          # the same trace on a substrate twice as thick

    def test_copper_thickness_lowers_microstrip_impedance_by_a_few_percent(self):
        thin = tline.microstrip_z0(0.3, 0.2, 4.2, t=0.0)[0]
        copper = tline.microstrip_z0(0.3, 0.2, 4.2, t=0.035)[0]
        self.assertTrue(0.92 * thin < copper < 0.97 * thin, (thin, copper))

    def test_stripline_at_the_point_where_the_two_elliptic_integrals_are_equal_is_30_pi_over_root_er(self):
        for b, er in ((1.0, 4.0), (0.4, 2.2), (0.127, 3.66)):
            z = tline.stripline_z0(W_OVER_B_EXACT * b, b, er)
            self.assertAlmostEqual(z / (30 * math.pi / math.sqrt(er)), 1.0, places=6)

    def test_a_wide_stripline_approaches_the_parallel_plate_value_from_below_and_follows_the_elliptic_asymptote(self):
        """w / b = 20, er = 4: k = sech(10 pi) is 5e-14, where K(k) = pi / 2 and K(k') = ln(4 / k) to a part in 1e25."""
        z = tline.stripline_z0(20.0, 1.0, 4.0)
        pp = 30 * math.pi / 2.0 * (1.0 / 20.0)
        self.assertTrue(0.96 * pp < z < pp, z)
        k = 2.0 * math.exp(-10.0 * math.pi)
        self.assertAlmostEqual(z / (30 * math.pi / 2.0 * (math.pi / 2.0) / math.log(4.0 / k)), 1.0, places=9)
        for w in (1e-4, 1e4):                                    # and stays finite and positive at absurd widths
            self.assertTrue(0 < tline.stripline_z0(w, 1.0, 4.0) < 1e4)

    def test_coplanar_on_a_very_thick_substrate_is_the_textbook_line_with_eps_eff_half_the_sum(self):
        """With the ground plane far away: Z0 = 30 pi / sqrt((er + 1) / 2) * K(k') / K(k), k = a / b."""
        for w, s, er in ((0.3, 0.15, 4.2), (1.0, 0.2, 3.0)):
            z, eps = tline.coplanar_z0(w, s, 1000.0, er)
            k = (w / 2) / (w / 2 + s)
            reference = 30 * math.pi / math.sqrt((er + 1) / 2) * ellipk(1 - k * k) / ellipk(k * k)
            self.assertAlmostEqual(z / reference, 1.0, places=4)
            self.assertAlmostEqual(eps, (er + 1) / 2, places=4)

    def test_a_very_wide_coplanar_strip_on_a_thin_substrate_is_a_parallel_plate_line_with_eps_eff_near_er(self):
        """tanh(pi a / 2h) is exactly 1.0 in floating point here, which once gave NaN. Z0 = 376.73 / sqrt(er) * h / w,
        lowered about 1% by the edge fringing."""
        z, eps = tline.coplanar_z0(20.0, 5.0, 0.1, 4.0)
        pp = 376.730313668 / 2.0 * 0.1 / 20.0
        self.assertTrue(0.97 * pp < z < pp, (z, pp))
        self.assertTrue(3.9 < eps < 4.0, eps)
        self.assertTrue(tline.coplanar_z0(40.0, 0.5, 0.1, 4.0)[0] > 0)


class FieldSolver(unittest.TestCase):
    def test_strip_at_the_exact_point_has_z0_30_pi_over_root_er_and_halving_er_twice_halves_z0(self):
        z4 = stripline_field(W_OVER_B_EXACT, 1.0, 4.0, 0.0)
        z1 = stripline_field(W_OVER_B_EXACT, 1.0, 1.0, 0.0)
        self.assertAlmostEqual(z4 / (30 * math.pi / 2.0), 1.0, delta=0.004)
        self.assertAlmostEqual(z1 / (30 * math.pi), 1.0, delta=0.004)
        self.assertAlmostEqual(z1 / z4, 2.0, places=9)           # in one dielectric Z0 is exactly proportional to 1 / sqrt(er)

    def test_thin_stripline_matches_cohn_for_narrow_and_wide_strips(self):
        for w in (0.1, 2.0):
            self.assertAlmostEqual(stripline_field(w, 1.0, 4.0, 0.0) / tline.stripline_z0(w, 1.0, 4.0), 1.0, delta=0.004, msg="w/b=%g" % w)

    def test_scaling_every_length_by_three_leaves_z0_unchanged(self):
        self.assertAlmostEqual(stripline_field(3 * W_OVER_B_EXACT, 3.0, 4.0, 0.0) / stripline_field(W_OVER_B_EXACT, 1.0, 4.0, 0.0),
                               1.0, places=4)

    def test_a_thick_wide_strip_follows_the_parallel_plate_value_with_the_gap_reduced_by_the_copper(self):
        """Two plates a gap (b - t) / 2 away on each side: Z0 = 30 pi / sqrt(er) * (b - t) / w, fringing lowers it a little,
        and less so as the strip gets wider. Ignoring the copper would put the ratio near 1.5 here."""
        ratios = []
        for w in (20.0, 40.0):
            z = stripline_field(w, 1.0, 4.0, 0.4)
            ratios.append(z / (30 * math.pi / 2.0 * 0.6 / w))
        self.assertTrue(0.96 < ratios[0] < ratios[1] < 1.0, ratios)

    def test_thick_stripline_agrees_with_ipc_2141_inside_its_range_of_validity(self):
        for w, b, er, t in ((0.25, 1.0, 4.0, 0.035), (0.15, 0.6, 3.5, 0.0175), (0.3, 1.0, 2.2, 0.07), (0.1313, 0.4, 4.2, 0.035)):
            self.assertAlmostEqual(ipc_stripline(w, b, er, t) / stripline_field(w, b, er, t), 1.0, delta=0.03, msg=str((w, b, er, t)))

    def test_capacitance_matrix_is_symmetric_with_positive_self_and_negative_mutual_terms(self):
        c = tline2d.solve([(0.2, 4.2)], [(-0.45, -0.075, 0.2, 0.235), (0.075, 0.45, 0.2, 0.235)])
        self.assertAlmostEqual(c[0, 1] / c[1, 0], 1.0, places=6)
        self.assertAlmostEqual(c[0, 0] / c[1, 1], 1.0, places=6)         # the two traces mirror each other
        self.assertTrue(c[0, 0] > 0 and c[1, 1] > 0 and c[0, 1] < 0)

    def test_the_default_mesh_and_box_are_converged(self):
        layers, trace = [(0.2, 4.2)], (-0.15, 0.15, 0.2, 0.235)
        default = tline2d.line(layers, trace)["z0"]
        self.assertAlmostEqual(tline2d.line(layers, trace, fine=4.0)["z0"] / default, 1.0, delta=0.0005)       # measured 0.003%
        self.assertAlmostEqual(tline2d.line(layers, trace, xmax=24.0, ymax=24.235)["z0"] / default, 1.0, delta=0.0005)   # measured 0.014%

    def test_a_pair_far_apart_is_two_single_lines(self):
        single = tline2d.line([(0.2, 4.2)], (-0.15, 0.15, 0.2, 0.235))
        pair = tline2d.pair([(0.2, 4.2)], (-4.15, -3.85, 0.2, 0.235), (3.85, 4.15, 0.2, 0.235))
        for mode in ("z_even", "z_odd"):
            self.assertAlmostEqual(pair[mode] / single["z0"], 1.0, delta=0.01, msg=mode)


class Microstrip(unittest.TestCase):
    def test_fifty_ohms_on_1p6_mm_fr4_needs_a_trace_about_3_mm_wide(self):
        r = tline.microstrip(h=1.6, er=4.4, z0=50)
        self.assertTrue(2.8 < r["w_mm"] < 3.2, r["w_mm"])
        self.assertAlmostEqual(r["z0_ohm"], 50.0, places=4)
        self.assertTrue(3.2 < r["eps_eff"] < 3.4 and 5.9 < r["delay_ps_per_mm"] < 6.3)
        self.assertLess(abs(r["agreement_pct"]), 1.0)
        self.assertIsNone(r["warnings"])

    def test_the_width_found_for_an_impedance_gives_that_impedance_back(self):
        w = tline.microstrip(h=0.2, er=4.2, z0=65, check=False)["w_mm"]
        self.assertAlmostEqual(tline.microstrip(h=0.2, er=4.2, w=w, check=False)["z0_ohm"], 65.0, places=6)

    def test_lengths_may_be_given_in_other_units(self):
        mils = tline.microstrip(h="62mil", er=4.4, w="12mil", t="1.4mil", check=False)
        mm = tline.microstrip(h=1.5748, er=4.4, w=0.3048, t=0.03556, check=False)
        self.assertAlmostEqual(mils["z0_ohm"], mm["z0_ohm"], places=9)

    def test_the_field_solver_confirms_the_formula_with_thin_and_thick_copper(self):
        for h, er, w, t in ((0.2, 4.2, 0.3, 0.035), (1.6, 4.4, 3.0, 0.07), (0.1, 3.5, 0.15, 0.035)):
            r = tline.microstrip(h=h, er=er, w=w, t=t)
            self.assertLess(abs(r["agreement_pct"]), 0.5, (h, er, w, t))

    def test_a_trace_outside_the_checked_range_or_with_thick_copper_gets_a_warning(self):
        self.assertIn("outside", tline.microstrip(h=1.0, er=4.4, w=0.01, check=False)["warnings"])
        self.assertIn("copper is 50%", tline.microstrip(h=0.1, er=4.4, w=0.2, t=0.05, check=False)["warnings"])

    def test_impossible_or_ambiguous_requests_are_refused_with_a_reason(self):
        refused = {
            "exactly one": [dict(h=1.6, er=4.4), dict(h=1.6, er=4.4, w=1.0, z0=50)],
            "must be positive": [dict(h=0, er=4.4, w=1.0), dict(h=-1.6, er=4.4, w=1.0), dict(h=1.6, er=4.4, z0=-5)],
            "cannot read": [dict(h="abc", er=4.4, w=1.0), dict(h=1.6, er="x", w=1.0), dict(h=1.6, er=4.4, z0="fifty")],
            "er must be 1 or more": [dict(h=1.6, er=0.5, w=1.0)],
            "no width gives": [dict(h=1.6, er=4.4, z0=1000), dict(h=1.6, er=4.4, z0=0.05)],
        }
        for fragment, calls in refused.items():
            for kwargs in calls:
                with self.assertRaises(ValueError, msg=str(kwargs)) as caught:
                    tline.microstrip(check=False, **kwargs)
                self.assertIn(fragment, str(caught.exception), kwargs)

    def test_without_the_field_solver_the_formula_answer_comes_with_a_warning(self):
        with mock.patch.dict(sys.modules, {"skfem": None}):
            r = tline.microstrip(h=1.6, er=4.4, w=3.0)
        self.assertNotIn("z0_field_solver_ohm", r)
        self.assertIn("scikit-fem", r["warnings"])
        self.assertTrue(48 < r["z0_ohm"] < 52)


class Stripline(unittest.TestCase):
    def test_a_strip_of_no_thickness_at_the_exact_width_has_the_exact_impedance_and_delay(self):
        r = tline.stripline(b=1.0, er=4.0, w=W_OVER_B_EXACT, t=0)
        self.assertAlmostEqual(r["z0_thin_strip_formula_ohm"], 30 * math.pi / 2.0, places=5)
        self.assertAlmostEqual(r["z0_ohm"] / r["z0_thin_strip_formula_ohm"], 1.0, delta=0.004)
        self.assertLess(abs(r["thickness_effect_pct"]), 0.4)
        self.assertEqual(r["eps_eff"], 4.0)
        self.assertAlmostEqual(r["delay_ps_per_mm"], 2.0 * PS_PER_MM_IN_VACUUM, places=3)      # the wave moves at c / 2

    def test_fifty_ohms_between_planes_0p4_mm_apart_in_fr4_with_one_ounce_copper(self):
        r = tline.stripline(b=0.4, er=4.2, z0=50)
        self.assertTrue(0.12 < r["w_mm"] < 0.14, r["w_mm"])
        self.assertAlmostEqual(r["z0_ohm"], 50.0, delta=0.02)
        self.assertAlmostEqual(ipc_stripline(r["w_mm"], 0.4, 4.2, 0.035) / 50.0, 1.0, delta=0.03)      # an independent formula
        self.assertTrue(-22 < r["thickness_effect_pct"] < -13, r["thickness_effect_pct"])              # copper matters this much

    def test_a_strip_as_thick_as_the_gap_is_refused(self):
        with self.assertRaises(ValueError):
            tline.stripline(b=0.2, er=4.0, w=0.1, t=0.2)


class Coplanar(unittest.TestCase):
    def test_thin_conductors_agree_with_the_conformal_mapping_formula_where_it_applies(self):
        """The formula assumes a magnetic wall at the substrate surface: accurate once the substrate is thicker than about
        three gaps (here 0.5 mm against 0.15 mm), a percent or two off on a thin one. The solver is converged either way."""
        r = cpw(0)
        self.assertAlmostEqual(r["z0_ohm"] / r["z0_thin_conductor_formula_ohm"], 1.0, delta=0.005)
        self.assertAlmostEqual(r["eps_eff"] / r["eps_eff_thin_conductor_formula"], 1.0, delta=0.003)

    def test_copper_lowers_the_impedance_in_proportion_to_its_thickness(self):
        """The strip's side walls face the coplanar grounds across the gap, so Z0 falls by several percent; half the
        copper gives a little over half the effect."""
        thin, one_ounce, half_ounce = (cpw(t)["z0_ohm"] for t in (0, 0.035, 0.0175))
        self.assertTrue(0.87 * thin < one_ounce < 0.95 * thin, (thin, one_ounce))
        self.assertTrue(0.4 < (thin - half_ounce) / (thin - one_ounce) < 0.8)

    def test_fifty_ohm_line_with_a_0p15_mm_gap_on_0p2_mm_of_fr4(self):
        r = tline.coplanar(h=0.2, er=4.2, s=0.15, z0=50)
        self.assertTrue(0.27 < r["w_mm"] < 0.32, r["w_mm"])
        self.assertAlmostEqual(r["z0_ohm"], 50.0, delta=0.02)
        self.assertTrue(1.03 < r["z0_thin_conductor_formula_ohm"] / 50.0 < 1.15)      # the copper is what brings it down to 50


class Pairs(unittest.TestCase):
    def test_the_microstrip_pair_agrees_with_the_ipc_differential_formula(self):
        for w, h, er, s in ((0.2, 0.2, 4.2, 0.3), (0.15, 0.1, 4.2, 0.1), (0.2841, 0.2, 4.2, 0.15)):
            r = tline.diff_microstrip(h=h, er=er, s=s, w=w)
            self.assertAlmostEqual(ipc_differential_microstrip(w, h, er, s) / r["z_diff_ohm"], 1.0, delta=0.04, msg=str((w, h, s)))

    def test_odd_mode_is_below_and_even_mode_above_the_single_line_and_the_pair_is_coupled(self):
        r = micro_pair(0.3)
        single = tline.microstrip(h=0.2, er=4.2, w=0.3)["z0_field_solver_ohm"]
        self.assertTrue(r["z_odd_ohm"] < single < r["z_even_ohm"], (r["z_odd_ohm"], single, r["z_even_ohm"]))
        self.assertTrue(0.0 < r["coupling"] < 1.0)
        self.assertAlmostEqual(r["z_diff_ohm"], 2 * r["z_odd_ohm"], places=9)
        self.assertAlmostEqual(r["z_common_ohm"], r["z_even_ohm"] / 2, places=9)

    def test_on_microstrip_the_odd_mode_is_faster_than_the_even_mode(self):
        r = micro_pair(0.3)
        self.assertLess(r["delay_odd_ps_per_mm"], r["delay_even_ps_per_mm"])

    def test_in_one_dielectric_both_modes_travel_at_c_over_root_er(self):
        r = tline.diff_stripline(b=0.4, er=4.0, s=0.15, w=0.1)
        for key in ("delay_odd_ps_per_mm", "delay_even_ps_per_mm"):
            self.assertAlmostEqual(r[key] / (2.0 * PS_PER_MM_IN_VACUUM), 1.0, delta=0.001, msg=key)

    def test_spreading_the_traces_apart_weakens_the_coupling_and_raises_the_differential_impedance(self):
        close, far = micro_pair(0.3, 0.1), micro_pair(0.3, 0.4)
        self.assertGreater(close["coupling"], far["coupling"])
        self.assertLess(close["z_diff_ohm"], far["z_diff_ohm"])

    def test_90_ohm_differential_microstrip_is_confirmed_by_a_finer_mesh(self):
        r = tline.diff_microstrip(h=0.2, er=4.2, s=0.15, zdiff=90)
        self.assertTrue(0.25 < r["w_mm"] < 0.32, r["w_mm"])
        w, s, h = r["w_mm"], 0.15, 0.2
        finer = tline2d.pair([(h, 4.2)], (-s / 2 - w, -s / 2, h, h + 0.035), (s / 2, s / 2 + w, h, h + 0.035), fine=3.0)
        self.assertAlmostEqual(2 * finer["z_odd"], 90.0, delta=0.5)
        self.assertAlmostEqual(r["z_diff_ohm"], 90.0, delta=0.06)

    def test_100_ohm_differential_stripline_is_confirmed_by_a_finer_mesh(self):
        r = tline.diff_stripline(b=0.4, er=4.2, s=0.15, zdiff=100)
        self.assertTrue(0.06 < r["w_mm"] < 0.09, r["w_mm"])
        w, s, b, t = r["w_mm"], 0.15, 0.4, 0.035
        finer = tline2d.pair([(b, 4.2)], (-s / 2 - w, -s / 2, (b - t) / 2, (b + t) / 2), (s / 2, s / 2 + w, (b - t) / 2, (b + t) / 2),
                             ymax=b, fine=3.0)
        self.assertAlmostEqual(2 * finer["z_odd"], 100.0, delta=0.5)
        self.assertAlmostEqual(r["z_diff_ohm"], 100.0, delta=0.06)

    def test_impossible_pairs_are_refused_with_a_reason(self):
        for call, kwargs, fragment in ((tline.diff_microstrip, dict(h=0.2, er=4.2, s=0.15), "exactly one"),
                                       (tline.diff_microstrip, dict(h=0.2, er=4.2, s=0, w=0.2), "must be positive"),
                                       (tline.diff_stripline, dict(b=0.2, er=4.2, s=0.15, w=0.1, t=0.2), "smaller than"),
                                       (tline.diff_microstrip, dict(h=0.2, er=4.2, s=0.15, zdiff=-5), "must be positive")):
            with self.assertRaises(ValueError, msg=str(kwargs)) as caught:
                call(**kwargs)
            self.assertIn(fragment, str(caught.exception))


class CommandLine(unittest.TestCase):
    def calc(self, *args):
        return subprocess.run([sys.executable, FORGE, "calc"] + list(args), cwd=str(ROOT), capture_output=True, text=True, timeout=300)

    def test_the_commands_are_listed(self):
        out = self.calc("--help").stdout
        for name in ("microstrip", "stripline", "coplanar", "diff-microstrip", "diff-stripline"):
            self.assertIn(name, out)

    def test_a_width_is_designed_and_printed_as_a_table_or_as_json(self):
        table = self.calc("microstrip", "h=1.6mm", "er=4.4", "z0=50", "check=false")
        self.assertEqual(table.returncode, 0, table.stderr)
        self.assertRegex(table.stdout, r"w_mm\s+3\.01")
        as_json = json.loads(self.calc("--json", "microstrip", "h=1.6mm", "er=4.4", "z0=50", "check=false").stdout)
        self.assertTrue(2.8 < as_json["w_mm"] < 3.2)

    def test_units_on_the_command_line_are_kept(self):
        def z0(*args):
            return json.loads(self.calc("--json", "microstrip", "check=false", "er=4.4", *args).stdout)["z0_ohm"]
        self.assertAlmostEqual(z0("h=62mil", "w=12mil"), z0("h=1.5748", "w=0.3048"), places=9)
        self.assertAlmostEqual(z0("h=1600um", "w=3mm"), z0("h=1.6", "w=3"), places=9)

    def test_bad_input_is_refused_with_exit_status_2_and_a_reason_not_a_traceback(self):
        cases = [(["microstrip", "h=1.6", "er=4.4"], "exactly one"),
                 (["microstrip", "h=1.6", "er=4.4", "w=1", "z0=50"], "exactly one"),
                 (["microstrip", "h=abc", "er=4.4", "w=1"], "cannot read"),
                 (["microstrip", "h=1.6", "er=0.2", "w=1"], "er must be 1 or more"),
                 (["microstrip", "hh=1.6", "er=4.4", "w=1"], "Parameters"),
                 (["stripline", "b=0.4", "er=4.2", "z0=500"], "no width gives"),
                 (["diff-stripline", "b=0.4", "er=4.2", "s=0.15", "w=0.1", "t=0.5"], "smaller than")]
        for args, fragment in cases:
            run = self.calc(*args)
            self.assertEqual(run.returncode, 2, args)
            self.assertIn(fragment, run.stderr, args)
            self.assertNotIn("Traceback", run.stderr, args)

    def test_every_command_runs_with_lengths_in_millimetres_with_units(self):
        """The hyphenated names reach their functions and the length keys b, s, w and h keep their units."""
        expected = {("stripline", "b=0.4mm", "er=4.2", "w=0.1313mm"): ("z0_ohm", 49.0, 51.0),
                    ("coplanar", "h=0.2mm", "er=4.2", "s=0.15mm", "w=0.2958mm"): ("z0_ohm", 49.0, 51.0),
                    ("diff-microstrip", "h=0.2mm", "er=4.2", "s=0.15mm", "w=0.2841mm"): ("z_diff_ohm", 89.0, 91.0),
                    ("diff-stripline", "b=0.4mm", "er=4.2", "s=0.15mm", "w=0.0749mm"): ("z_diff_ohm", 99.0, 101.0)}
        for args, (key, low, high) in expected.items():
            run = self.calc("--json", *args)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertTrue(low < json.loads(run.stdout)[key] < high, (args, run.stdout))


if __name__ == "__main__":
    unittest.main()
