#!/usr/bin/env python3
"""Focused checks for large-model FEM paths. Run: python3 tests/test_fem_scaling.py"""
import importlib.util
import os
import sys
import unittest
from unittest.mock import patch


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))


@unittest.skipUnless(all(importlib.util.find_spec(name) is not None for name in ("numpy", "scipy", "skfem")),
                     "FEM toolchain not installed")
class FEMScaling(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import numpy as np
        import skfem
        from forgelib import fem, materials

        mesh = skfem.MeshTet.init_tensor(np.linspace(0, 4, 5), np.linspace(0, 2, 3), np.array([0., 1.]))
        cls.model = fem.Model(mesh.p.T, mesh.t.T)
        cls.mat = materials.resolve("Al6061-T6")
        cls.clamp = {"plane": {"axis": "x", "at": 0.0}}
        cls.tip = {"plane": {"axis": "x", "at": 4.0}}

    def test_chunked_volume_assembly_matches_monolithic_solves(self):
        import numpy as np
        from forgelib import fem

        fixed = [{"region": self.clamp}]
        fixed_T = [{"region": self.clamp, "T": 25.0}]
        cases = [
            {"type": "static", "fixed": fixed,
             "loads": [{"region": self.tip, "force": [0., 0., -1.]}, {"accel_g": [0., 0., -1.]}]},
            {"type": "thermal", "fixed_T": fixed_T, "flux": [{"region": self.tip, "power_W": 0.1}]},
            {"type": "thermal", "fixed_T": fixed_T, "sources": [{"region": "all", "power_W": 0.1}]},
            {"type": "modal", "fixed": fixed, "n_modes": 3},
        ]
        for case in cases:
            with self.subTest(case=case):
                with patch.object(fem, "_MAX_ASSEMBLY_TRIPLETS", 1_000_000):
                    expected = fem.run_case(self.model, case, self.mat, keep_fields=True)
                # The scalar forms get 9 elements per chunk, the vector basis (loads, stresses) one.
                with patch.object(fem, "_MAX_ASSEMBLY_TRIPLETS", 900):
                    actual = fem.run_case(self.model, case, self.mat, keep_fields=True)

                self.assertEqual(actual["ndof"], expected["ndof"])
                self.assertEqual(actual["metrics"].keys(), expected["metrics"].keys())
                np.testing.assert_allclose(list(actual["metrics"].values()), list(expected["metrics"].values()),
                                           rtol=1e-8, atol=1e-8)
                self.assertEqual(actual["fields"].keys(), expected["fields"].keys())
                for key, values in actual["fields"].items():
                    reference = expected["fields"][key]
                    # An eigenvector can flip sign without changing the mode.
                    if key == "mode1_U" and np.vdot(values, reference) < 0:
                        values = -values
                    np.testing.assert_allclose(values, reference, rtol=1e-8, atol=1e-8)

    def test_stiffness_and_mass_match_the_vector_forms_of_scikit_fem(self):
        import skfem
        from skfem.helpers import dot
        from skfem.models.elasticity import linear_elasticity
        from forgelib import fem

        element = skfem.ElementVector(skfem.ElementTetP2())
        basis, K, M = fem._elastic_matrices(self.model.mesh, element, 51.0, 26.0, mass=True)
        for ours, form in ((K, linear_elasticity(51.0, 26.0)), (M, skfem.BilinearForm(lambda u, v, w: dot(u, v)))):
            reference = skfem.asm(form, basis)
            self.assertLess(abs(ours - reference).max(), 1e-12 * abs(reference).max())

    def test_dof_guard_runs_before_basis_construction(self):
        import skfem
        from forgelib import fem

        scalar_dofs = self.model.mesh.nvertices + self.model.mesh.nedges
        for kind, ndof in (("static", 3 * scalar_dofs), ("thermal", scalar_dofs), ("modal", 3 * scalar_dofs)):
            with self.subTest(case=kind), patch.object(skfem, "Basis", side_effect=AssertionError("allocated a basis")):
                with self.assertRaisesRegex(ValueError, rf"model has {ndof} degrees of freedom \(limit {ndof - 1}\)"):
                    fem.run_case(self.model, {"type": kind, "max_dofs": ndof - 1}, self.mat)


if __name__ == "__main__":
    unittest.main(verbosity=2)
