"""Nonlinear and impact cases (CalculiX): every expected value comes from a closed-form or numerically exact
solution that does not use the solver under test (the rules of tests/README in the TDD sense: independent truth,
public seam only).

Seams under test
  * fem.run_case(model, case, material) for case types "nonlinear" and "impact": the dict in, metrics out
  * evaluate.evaluate / summarize / render_result / report.fields_for_viewer: what the pipeline does with them
What the tests do not do: compare with CalculiX's own output files, or call ccx.py internals.

Run time is about one minute; the Hertz benchmark (several minutes) runs only with DEVICE_FORGE_SLOW=1.
"""
import importlib.util
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
HAS_SIM = all(importlib.util.find_spec(m) for m in ("numpy", "scipy", "skfem", "cadquery"))


def _has_ccx():
    if not HAS_SIM:
        return False
    from forgelib import ccx
    return bool(ccx.find_ccx())


HAS_CCX = _has_ccx()
SYM_XY = [{"region": {"plane": {"axis": "x", "at": 0.0}}, "dofs": "x"},
          {"region": {"plane": {"axis": "y", "at": 0.0}}, "dofs": "y"}]


def _model(shape, h):
    from forgelib import fem, meshing
    nodes, tets, info = meshing.mesh_shape(shape, h)
    return fem.Model(nodes, tets, info["geom_tol"], info)


def _box(dx, dy, dz, centered=False):
    import cadquery as cq
    return cq.Workplane("XY").box(dx, dy, dz, centered=(centered,) * 3).val()


def elastica(alpha):
    """Tip (shortening, deflection) / L of a cantilever under a dead tip load P with alpha = P L^2 / EI.
    Exact: phi'' = -alpha cos(phi), phi(0) = 0, phi'(1) = 0, found by shooting."""
    from scipy.integrate import solve_ivp
    from scipy.optimize import brentq

    def shoot(k0):
        sol = solve_ivp(lambda s, y: [y[1], -alpha * math.cos(y[0]), math.cos(y[0]), math.sin(y[0])],
                        [0, 1], [0, k0, 0, 0], rtol=1e-11, atol=1e-12)
        return sol.y[1, -1], sol.y[2, -1], sol.y[3, -1]
    k0 = brentq(lambda k: shoot(k)[0], 0.0, 4 * alpha)
    _, x, v = shoot(k0)
    return 1.0 - x, v


@unittest.skipUnless(HAS_CCX, "CalculiX (ccx) and the simulation dependencies are required")
class NonlinearSolver(unittest.TestCase):
    def _run(self, shape, h, case, material="Al6061-T6"):
        from forgelib import fem, materials
        return fem.run_case(_model(shape, h), case, materials.resolve(material))

    def test_tension_bar_with_hardening_gives_the_exact_force(self):
        from forgelib import materials
        mat = materials.resolve("Al6061-T6")
        L0, a, H, delta = 60.0, 10.0, 1000.0, 1.2              # one eighth of a 60 x 10 x 10 bar, linear hardening H
        case = {"type": "nonlinear", "nlgeom": False, "plasticity": {"tangent_MPa": H},
                "fixed": [{"region": {"plane": {"axis": "x", "at": 0.0}}, "dofs": "x"},
                          {"region": {"plane": {"axis": "y", "at": 0.0}}, "dofs": "y"},
                          {"region": {"plane": {"axis": "z", "at": 0.0}}, "dofs": "z"},
                          {"region": {"plane": {"axis": "x", "at": L0}}, "dofs": "x", "value": delta, "name": "pull"}]}
        res = self._run(_box(L0, a / 2, a / 2), 4.0, case)
        eps = delta / L0
        Et = mat["E"] * H / (mat["E"] + H)
        sigma = mat["yield"] + (eps - mat["yield"] / mat["E"]) * Et          # bilinear stress-strain curve
        force = sigma * (a / 2) ** 2
        m = res["metrics"]
        self.assertEqual(m["converged"], 1.0)
        self.assertLess(abs(m["reactions"]["pull"] - force) / force, 0.005)
        self.assertLess(abs(m["max_peeq"] - (eps - sigma / mat["E"])) / (eps - sigma / mat["E"]), 0.03)

    def test_force_controlled_bar_beyond_the_yield_force_collapses(self):
        from forgelib import materials
        mat = materials.resolve("Al6061-T6")
        a, L0 = 10.0, 30.0
        area = a * a / 4                                                       # quarter of a 10 x 10 section
        case = {"type": "nonlinear", "nlgeom": False, "plasticity": {},        # perfectly plastic
                "fixed": [{"region": {"plane": {"axis": "x", "at": 0.0}}, "dofs": "x"},
                          {"region": {"plane": {"axis": "y", "at": 0.0}}, "dofs": "y"},
                          {"region": {"plane": {"axis": "z", "at": 0.0}}, "dofs": "z"}],
                "loads": [{"region": {"plane": {"axis": "z", "at": L0}}, "force": [0, 0, 1.5 * mat["yield"] * area]}]}
        res = self._run(_box(a / 2, a / 2, L0), 5.0, case)
        m = res["metrics"]
        self.assertEqual(m["converged"], 0.0)
        self.assertAlmostEqual(m["collapse_load_factor"], 1.0 / 1.5, delta=0.05)   # collapse at sigma_y * A exactly
        self.assertTrue(any("collapse" in w for w in res["warnings"]))

    def test_unloading_leaves_the_plastic_strain_behind(self):
        from forgelib import materials
        mat = materials.resolve("Al6061-T6")
        H, a, L0 = 1000.0, 10.0, 30.0
        area = a * a / 4
        sigma = 1.05 * mat["yield"]
        case = {"type": "nonlinear", "nlgeom": False, "plasticity": {"tangent_MPa": H}, "unload": True,
                "fixed": [{"region": {"plane": {"axis": "x", "at": 0.0}}, "dofs": "x"},
                          {"region": {"plane": {"axis": "y", "at": 0.0}}, "dofs": "y"},
                          {"region": {"plane": {"axis": "z", "at": 0.0}}, "dofs": "z"}],
                "loads": [{"region": {"plane": {"axis": "z", "at": L0}}, "force": [0, 0, sigma * area]}]}
        res = self._run(_box(a / 2, a / 2, L0), 5.0, case)
        Et = mat["E"] * H / (mat["E"] + H)
        plastic = (sigma - mat["yield"]) * (1.0 / Et - 1.0 / mat["E"])        # strain left after an elastic unloading
        self.assertLess(abs(res["metrics"]["residual_disp_mm"] - plastic * L0) / (plastic * L0), 0.03)

    def test_large_deflection_follows_the_exact_elastica(self):
        from forgelib import materials
        mat = materials.resolve({"E_GPa": 0.2, "nu": 0.3, "density_kgm3": 1000, "name": "soft"})
        L, b, h = 100.0, 10.0, 5.0
        EI = mat["E"] * b * h ** 3 / 12
        alpha = 1.0
        P = alpha * EI / L ** 2
        du, dv = elastica(alpha)
        exact = math.hypot(du, dv) * L
        linear = P * L ** 3 / (3 * EI)
        case = {"type": "nonlinear", "plasticity": False,
                "fixed": [{"region": {"plane": {"axis": "x", "at": 0.0}}}],
                "loads": [{"region": {"plane": {"axis": "x", "at": L}}, "force": [0, 0, -P]}],
                "probes": [{"name": "tip", "region": {"box": [[L - 0.01, -6, -3], [L + 0.01, 6, 3]]}, "quantity": "disp_mean"}],
                "increments": {"initial": 0.25, "max": 0.25}}
        res = self._run(_box(L, b, h, centered=False).translate((0, -b / 2, -h / 2)), 3.0, case, mat)
        tip = res["metrics"]["probes"]["tip"]
        self.assertLess(abs(tip - exact) / exact, 0.03)
        self.assertGreater(abs(linear - exact) / exact, 0.05)         # the test is only meaningful if linear theory is off

    def test_rigid_platen_contact_force_matches_axial_stiffness(self):
        from forgelib import materials
        mat = materials.resolve("Al6061-T6")
        a, L0, d = 10.0, 20.0, 0.02                                   # quarter of a 20 x 20 x 20 prism pressed by d
        case = {"type": "nonlinear", "nlgeom": False, "plasticity": False,
                "fixed": SYM_XY + [{"region": {"plane": {"axis": "z", "at": L0}}, "dofs": "z", "name": "top"}],
                "contact": [{"plane": {"normal": [0, 0, 1], "at": 0.0}, "travel_mm": d,
                             "region": {"plane": {"axis": "z", "at": 0.0}}}],
                "increments": {"initial": 0.5, "max": 0.5}}
        res = self._run(_box(a, a, L0), 4.0, case)
        m = res["metrics"]
        exact = mat["E"] * a * a * d / L0
        self.assertLess(abs(m["contact_force_N"] - exact) / exact, 0.015)
        self.assertLess(abs(m["reactions"]["top"] - m["contact_force_N"]) / exact, 0.005)     # equilibrium
        self.assertLess(m["max_penetration_mm"], 1e-3)

    def test_bar_hitting_a_wall_gives_the_wave_theory_pulse(self):
        from forgelib import materials
        mat = materials.resolve("Al6061-T6")
        c = math.sqrt(mat["E"] / mat["rho"])                         # mm/s
        L, a, v = 30.0, 5.0, 1000.0                                  # 30 mm bar, 5 x 5 mm, 1 m/s (quarter model)
        plateau = mat["rho"] * c * v * a * a                        # force of the plateau, whole bar
        pulse = 2.0 * L / c
        case = {"type": "impact", "plasticity": False, "velocity_mm_s": [0, 0, -v],
                "fixed": SYM_XY, "contact": [{"plane": {"normal": [0, 0, 1], "gap_mm": 0.0}}],
                "duration_s": 1.5 * pulse, "steps": 160, "snapshots": 4}
        res = self._run(_box(a / 2, a / 2, L), 2.5, case)
        m, hist = res["metrics"], res["contact_history"]
        t, F = hist["t_s"], [4.0 * f for f in hist["force_N"]]
        mid = [f for ti, f in zip(t, F) if 0.2 * pulse < ti < 0.8 * pulse]
        self.assertLess(abs(sum(mid) / len(mid) - plateau) / plateau, 0.04)
        self.assertLess(abs(m["contact_duration_s"] - pulse) / pulse, 0.08)
        self.assertTrue(0.85 < m["restitution"] < 1.0)               # elastic: all of the momentum comes back, less a little damping
        self.assertGreater(len(t), 100)                              # the force is recorded at every increment, not at the snapshots
        self.assertLess(abs(4.0 * m["peak_contact_force_N"] - plateau) / plateau, 0.12)    # peak read from the averaged force
        self.assertGreaterEqual(m["peak_contact_force_raw_N"], m["peak_contact_force_N"])
        self.assertFalse(any("still active" in w for w in res["warnings"]))

    def test_missing_floor_and_missing_support_are_explained(self):
        from forgelib import fem, materials
        model = _model(_box(10, 10, 10), 5.0)
        mat = materials.resolve("Al6061-T6")
        with self.assertRaisesRegex(ValueError, "contact"):
            fem.run_case(model, {"type": "impact", "drop_height_mm": 100}, mat)
        with self.assertRaisesRegex(ValueError, "support|contact"):
            fem.run_case(model, {"type": "nonlinear", "loads": []}, mat)
        with self.assertRaisesRegex(ValueError, "torque"):
            fem.run_case(model, {"type": "nonlinear", "fixed": [{"region": {"plane": {"axis": "x", "at": 0.0}}}],
                                 "loads": [{"region": {"plane": {"axis": "x", "at": 10.0}}, "torque": 5}]}, mat)

    def test_plane_that_touches_nothing_is_reported(self):
        from forgelib import fem, materials
        model = _model(_box(10, 10, 10), 5.0)
        case = {"type": "nonlinear", "plasticity": False,
                "contact": [{"plane": {"normal": [0, 0, 1], "gap_mm": 0.0}, "search_mm": -1.0}]}
        with self.assertRaisesRegex(ValueError, "no surface node"):
            fem.run_case(model, case, materials.resolve("Al6061-T6"))


@unittest.skipUnless(HAS_SIM, "simulation dependencies are not installed")
class WithoutCalculix(unittest.TestCase):
    def test_a_missing_ccx_names_the_fix(self):
        from forgelib import ccx, fem, materials
        model = _model(_box(10, 10, 10), 5.0)
        case = {"type": "nonlinear", "fixed": [{"region": {"plane": {"axis": "x", "at": 0.0}}}],
                "loads": [{"region": {"plane": {"axis": "x", "at": 10.0}}, "force": [1, 0, 0]}]}
        with mock.patch.object(ccx, "find_ccx", return_value=None):
            with self.assertRaisesRegex(ccx.CcxError, "apt-get install calculix-ccx"):
                fem.run_case(model, case, materials.resolve("Al6061-T6"))

    def test_unknown_case_type_lists_the_known_ones(self):
        from forgelib import fem, materials
        model = _model(_box(10, 10, 10), 5.0)
        with self.assertRaisesRegex(ValueError, "nonlinear / impact"):
            fem.run_case(model, {"type": "plastic"}, materials.resolve("Al6061-T6"))


DESIGN = '''
import cadquery as cq
PARAMS = {"a": 10.0, "L": 20.0}
MATERIAL = "Al6061-T6"
def build(p):
    return cq.Workplane("XY").box(p["a"], p["a"], p["L"], centered=False)          # one quarter of a 20 x 20 x 20 prism
def cases(p):
    sym = [{"region": {"plane": {"axis": "x", "at": 0.0}}, "dofs": "x"},
           {"region": {"plane": {"axis": "y", "at": 0.0}}, "dofs": "y"}]
    return {"crush": {"type": "nonlinear", "nlgeom": False, "plasticity": False, "mesh": {"h": 4.0},
                      "fixed": sym + [{"region": {"plane": {"axis": "z", "at": p["L"]}}, "dofs": "z", "name": "top"}],
                      "contact": [{"plane": {"normal": [0, 0, 1], "at": 0.0}, "travel_mm": 0.02,
                                   "region": {"plane": {"axis": "z", "at": 0.0}}}],
                      "increments": {"initial": 0.5, "max": 0.5}},
            "drop": {"type": "impact", "plasticity": False, "mesh": {"h": 5.0}, "fixed": sym,
                     "contact": [{"plane": {"normal": [0, 0, 1], "gap_mm": 0.0}}], "drop_height_mm": 50.0,
                     "duration_s": 4e-5, "steps": 40, "snapshots": 4}}
'''


@unittest.skipUnless(HAS_CCX, "CalculiX (ccx) and the simulation dependencies are required")
class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from forgelib import evaluate, render
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        (root / "design.py").write_text(DESIGN)
        cls.out = root / "run"
        cls.res = evaluate.evaluate(str(root / "design.py"), out_dir=str(cls.out), keep_fields=True, export=False)
        if cls.res["ok"]:
            cls.files = render.render_result(cls.res, str(cls.out))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_both_cases_run_and_their_metrics_are_flattened(self):
        self.assertTrue(self.res["ok"], self.res.get("error"))
        m = self.res["metrics"]
        self.assertIn("crush.contact_force_N", m)
        self.assertIn("crush.reaction.top", m)
        self.assertIn("drop.peak_contact_force_N", m)
        self.assertIn("drop.peak_decel_g", m)

    def test_summary_reports_contact_and_impact_numbers(self):
        from forgelib import evaluate
        text = evaluate.summarize(self.res)
        self.assertIn("contact force", text)
        self.assertIn("peak force", text)
        self.assertIn("rebound", text)

    def test_pictures_are_drawn_for_both_case_types(self):
        for key in ("crush_stress", "crush_deformed", "drop_stress", "drop_deformed"):
            self.assertIn(key, self.files)
            self.assertGreater(os.path.getsize(self.files[key]), 5000)

    def test_report_viewer_accepts_every_case_type(self):
        import numpy as np
        from forgelib import report
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            a = np.zeros((2, 10), dtype="<f4")
            a[:, :9] = [[0, 0, 0, 1, 0, 0, 0, 1, 0], [1, 0, 0, 1, 1, 0, 0, 1, 0]]
            a[:, 9] = [3, 7]
            np.savez_compressed(root / "surface_fields.npz", field_0=a)
            for kind in ("nonlinear", "impact", "buckling", "static", "thermal", "modal"):
                result = {"cases": {"c": {"type": kind, "surface_field": "field_0"}}, "files": {"surface_fields": "surface_fields.npz"}}
                fields = report.fields_for_viewer(root, result)
                self.assertEqual(len(fields), 1, kind)


@unittest.skipUnless(HAS_CCX and os.environ.get("DEVICE_FORGE_SLOW"), "set DEVICE_FORGE_SLOW=1 to run the Hertz benchmark")
class Hertz(unittest.TestCase):
    def test_sphere_between_rigid_planes_follows_hertz(self):
        import gmsh
        import numpy as np
        from forgelib import fem, materials
        mat = materials.resolve("Al6061-T6")
        R, delta = 5.0, 0.15                                          # approach / R = 0.03
        a = math.sqrt(R * delta)
        gmsh.initialize()
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("ball")
            gmsh.model.occ.addSphere(0, 0, 0, R, 1, angle1=0.0, angle2=math.pi / 2, angle3=math.pi / 2)   # quarter of the upper half
            gmsh.model.occ.synchronize()
            f = gmsh.model.mesh.field.add("Ball")
            for k, v in (("XCenter", 0), ("YCenter", 0), ("ZCenter", R), ("Radius", 2 * a), ("Thickness", 2.2),
                         ("VIn", a / 6), ("VOut", 1.2)):
                gmsh.model.mesh.field.setNumber(f, k, v)
            gmsh.model.mesh.field.setAsBackgroundMesh(f)
            for k in ("Mesh.MeshSizeFromPoints", "Mesh.MeshSizeFromCurvature", "Mesh.MeshSizeExtendFromBoundary"):
                gmsh.option.setNumber(k, 0)
            gmsh.option.setNumber("Mesh.MeshSizeMax", 1.2)
            gmsh.model.mesh.generate(3)
            tags, xyz, _ = gmsh.model.mesh.getNodes()
            types, _, conn = gmsh.model.mesh.getElements(3)
            tet = np.array(conn[list(types).index(4)], dtype=np.int64).reshape(-1, 4)
        finally:
            gmsh.finalize()
        index = {int(t): i for i, t in enumerate(tags)}
        model = fem.Model(np.asarray(xyz).reshape(-1, 3), np.vectorize(index.get)(tet), 1e-6, {})
        case = {"type": "nonlinear", "plasticity": False,
                "fixed": SYM_XY + [{"region": {"plane": {"axis": "z", "at": 0.0}}, "dofs": "z"}],
                "contact": [{"plane": {"normal": [0, 0, -1], "gap_mm": 0.0}, "travel_mm": delta, "search_mm": 2.2 * delta}],
                "increments": {"initial": 0.25, "max": 0.25}}
        m = fem.run_case(model, case, mat)["metrics"]
        Es = mat["E"] / (1 - mat["nu"] ** 2)
        hertz = 4.0 / 3.0 * Es * math.sqrt(R) * delta ** 1.5
        self.assertLess(abs(4.0 * m["contact_force_N"] - hertz) / hertz, 0.03)


if __name__ == "__main__":
    unittest.main()
