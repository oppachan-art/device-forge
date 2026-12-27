"""forge.py flow (forgelib/cfd.py). Expected values come from handbook formulas and from shapes worked out by hand, never from the
code under test. The tests that solve a flow need OpenFOAM and are skipped without it (about a minute with it)."""
import contextlib
import io
import json
import math
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from forgelib import cad, cfd  # noqa: E402

try:
    OPENFOAM = cfd.find_openfoam()[0]
except cfd.OpenFOAMMissing:
    OPENFOAM = None

RHO, MU = 998.2, 1.002e-3                    # water at 20 C, handbook values
END_0 = {"plane": {"axis": "x", "at": 0}}


def design(folder, cases, solid='cq.Workplane("YZ").circle(5).extrude(80)', extra=""):
    path = Path(folder) / "design.py"
    path.write_text("import cadquery as cq\n%s\n\ndef build(p):\n    return %s\n\n\ndef flow_cases(p):\n    return %r\n"
                    % (textwrap.dedent(extra), solid, cases))
    return str(path)


def tube(diameter, length):
    import cadquery as cq
    return cad.to_solid(cq.Workplane("YZ").circle(diameter / 2).extrude(length))[0].Solids()[0]


class Surfaces(unittest.TestCase):
    def test_hydraulic_diameter_of_a_rectangle(self):
        corners = np.array([[0, 0, 0], [4, 0, 0], [4, 2, 0], [0, 2, 0]], float)
        diameter, area = cfd.hydraulic_diameter(corners[[[0, 1, 2], [0, 2, 3]]])
        self.assertAlmostEqual(area, 8.0)
        self.assertAlmostEqual(diameter, 2 * 4 * 2 / (4 + 2))

    def test_hydraulic_diameter_of_an_annulus_is_the_difference_of_the_diameters(self):
        import cadquery as cq
        ring = cq.Workplane("YZ").circle(5).circle(3).extrude(20).val()
        patches = cfd.surface_patches(ring, END_0, {"outlet": {"plane": {"axis": "x", "at": 20}}}, 0.002)
        self.assertAlmostEqual(cfd.hydraulic_diameter(patches["inlet"])[0], 10 - 6, delta=0.02)

    def test_selectors_split_the_faces_into_patches_with_outward_normals(self):
        patches = cfd.surface_patches(tube(10, 80), {"normal": "-x"}, {"outlet": {"normal": "+x"}}, 0.008)
        self.assertEqual(set(patches), {"inlet", "outlet", "walls"})
        for name, x, nx in (("inlet", 0.0, -1.0), ("outlet", 80.0, 1.0)):
            np.testing.assert_allclose(patches[name][:, :, 0], x, atol=1e-6)
            t = patches[name]
            normals = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
            self.assertTrue((np.sign(normals[:, 0]) == nx).all(), name)
        side = cfd._areas(patches["walls"]).sum()
        self.assertAlmostEqual(side, math.pi * 10 * 80, delta=0.01 * math.pi * 10 * 80)

    def test_a_face_cannot_be_both_inlet_and_outlet(self):
        with self.assertRaisesRegex(ValueError, "both inlet and outlet"):
            cfd.surface_patches(tube(10, 80), END_0, {"outlet": END_0}, 0.008)

    def test_a_selector_that_matches_nothing_says_where_the_part_is(self):
        with self.assertRaisesRegex(ValueError, "matched no whole face.*spans x 0..80, y -5..5"):
            cfd.surface_patches(tube(10, 80), {"plane": {"axis": "x", "at": 40}}, {"outlet": END_0}, 0.008)

    def test_one_outlet_selector_or_several_named_ones(self):
        self.assertEqual(cfd.outlet_selectors(END_0), {"outlet": END_0})
        self.assertEqual(cfd.outlet_selectors({"left": END_0, "right": END_0}), {"left": END_0, "right": END_0})
        for reserved in ("inlet", "walls", "domain", "defaultFaces", "out 1"):
            with self.assertRaisesRegex(ValueError, "outlet names"):
                cfd.outlet_selectors({reserved: END_0})


def foam_file(path, cls, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("FoamFile\n{\n    version 2.0;\n    format ascii;\n    class %s;\n    object %s;\n}\n// ** //\n\n%s\n"
                    % (cls, path.name, body))


def two_cubes(case):
    """Two unit cubes side by side along x, written the way OpenFOAM writes a polyMesh. The one inner face comes first."""
    points = [(x, y, z) for x in (0, 1, 2) for y in (0, 1) for z in (0, 1)]
    at = {p: i for i, p in enumerate(points)}

    def face(normal_axis, position, x0, direction):
        a, b = [k for k in range(3) if k != normal_axis]
        corners = []
        for da, db in ((0, 0), (1, 0), (1, 1), (0, 1)):
            p = [x0, 0, 0]
            p[normal_axis], p[a], p[b] = position, (x0 if a == 0 else 0) + da, (x0 if b == 0 else 0) + db
            corners.append(at[tuple(p)])
        n = np.cross(np.subtract(points[corners[1]], points[corners[0]]), np.subtract(points[corners[2]], points[corners[0]]))
        return corners if n[normal_axis] * direction > 0 else corners[::-1]

    faces, owner = [face(0, 1, 0, +1)], [0]                               # inner face: out of cell 0 into cell 1
    faces.append(face(0, 0, 0, -1)); owner.append(0)                      # inlet, x = 0
    faces.append(face(0, 2, 1, +1)); owner.append(1)                      # outlet, x = 2
    for cell in (0, 1):
        for axis in (1, 2):
            for position, direction in ((0, -1), (1, +1)):
                faces.append(face(axis, position, cell, direction))
                owner.append(cell)
    mesh = Path(case) / "constant" / "polyMesh"
    foam_file(mesh / "points", "vectorField", "%d\n(\n%s\n)" % (len(points), "\n".join("(%g %g %g)" % p for p in points)))
    foam_file(mesh / "faces", "faceList", "%d\n(\n%s\n)" % (len(faces), "\n".join("4(%d %d %d %d)" % tuple(f) for f in faces)))
    foam_file(mesh / "owner", "labelList", "%d\n(\n%s\n)" % (len(owner), "\n".join(map(str, owner))))
    foam_file(mesh / "neighbour", "labelList", "1\n(\n1\n)")
    patches = (("inlet", 1, 1), ("outlet", 1, 2), ("walls", 8, 3), ("defaultFaces", 0, 11))
    foam_file(mesh / "boundary", "polyBoundaryMesh", "%d\n(\n%s\n)" % (len(patches), "\n".join(
        "    %s\n    {\n        type patch;\n        nFaces %d;\n        startFace %d;\n    }" % p for p in patches)))


class Reading(unittest.TestCase):
    def test_volumes_and_centres_of_two_cubes(self):
        with tempfile.TemporaryDirectory() as case:
            two_cubes(case)
            mesh = cfd.read_mesh(case)
            area, centre = cfd.face_geometry(mesh["points"], mesh["faces"])
            volume, middle = cfd.cell_geometry(area, centre, mesh["owner"], mesh["neighbour"])
        np.testing.assert_allclose(volume, [1.0, 1.0])
        np.testing.assert_allclose(middle, [[0.5, 0.5, 0.5], [1.5, 0.5, 0.5]])
        np.testing.assert_allclose(area[1], [-1.0, 0.0, 0.0], atol=1e-12)     # out of the domain
        self.assertEqual(mesh["patches"]["walls"], (3, 8))

    def test_field_values_on_cells_and_patches(self):
        with tempfile.TemporaryDirectory() as case:
            two_cubes(case)
            mesh = cfd.read_mesh(case)
            path = Path(case) / "1" / "U"
            foam_file(path, "volVectorField", "dimensions [0 1 -1 0 0 0 0];\n"
                      "internalField nonuniform List<vector> 2((1 0 0) (2 0 0));\nboundaryField\n{\n"
                      "    inlet\n    {\n        type flowRateInletVelocity;\n        volumetricFlowRate constant 1;\n"
                      "        value uniform (3 0 0);\n    }\n"
                      "    outlet\n    {\n        type pressureInletOutletVelocity;\n        value nonuniform List<vector> 1((4 5 6));\n    }\n"
                      "    walls\n    {\n        type noSlip;\n    }\n"
                      "    defaultFaces\n    {\n        type calculated;\n        value nonuniform List<vector> 0();\n    }\n}")
            cells, patches = cfd.read_field(str(path), mesh, 3)
        np.testing.assert_allclose(cells, [[1, 0, 0], [2, 0, 0]])
        np.testing.assert_allclose(patches["inlet"], [[3, 0, 0]])
        np.testing.assert_allclose(patches["outlet"], [[4, 5, 6]])
        np.testing.assert_allclose(patches["walls"][:, 0], [1, 1, 1, 1, 2, 2, 2, 2])    # no value written: the cells'
        self.assertEqual(len(patches["defaultFaces"]), 0)

    def test_tap_value_of_a_linear_field_is_exact(self):
        x, y = np.meshgrid(np.arange(0.5, 10), np.arange(0.5, 4))
        centres = np.column_stack([x.ravel(), y.ravel(), np.zeros(x.size)])
        values = 3.0 + 2.0 * centres[:, 0]
        got = cfd.plane_average(values, centres, np.ones(len(values)), 0, 4.2, 1.0)
        self.assertAlmostEqual(got, 3.0 + 2.0 * 4.2)


class Folders(unittest.TestCase):
    def test_only_a_folder_made_by_this_command_is_replaced(self):
        with tempfile.TemporaryDirectory() as out:
            mine = Path(out) / "by_hand"
            (mine / "system").mkdir(parents=True)
            (mine / "system" / "snappyHexMeshDict").write_text("my own settings")
            with self.assertRaisesRegex(ValueError, "not made by forge flow"):
                cfd._fresh_folder(str(mine))
            self.assertEqual((mine / "system" / "snappyHexMeshDict").read_text(), "my own settings")
            case = Path(cfd._fresh_folder(str(Path(out) / "case")))
            (case / "old result").write_text("x")
            cfd._fresh_folder(str(case))
            self.assertFalse((case / "old result").exists())


class BadInput(unittest.TestCase):
    """Everything here stops before OpenFOAM would run, so no OpenFOAM is needed."""

    def refused(self, pattern, cases, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, pattern):
                cfd.run(design(tmp, cases, **kwargs), {}, str(Path(tmp) / "out"), env={})

    def test_case_mistakes_are_named(self):
        ok = {"inlet": END_0, "outlet": {"plane": {"axis": "x", "at": 80}}, "velocity_m_s": 0.01}
        self.refused("needs inlet and outlet", {"a": {"inlet": END_0, "velocity_m_s": 0.01}})
        self.refused("exactly one of flow_ml_min and velocity_m_s", {"a": dict(ok, flow_ml_min=10)})
        self.refused("unknown: velocty_m_s", {"a": dict(ok, velocty_m_s=1)})
        self.refused("cells_across must be a whole number from 4", {"a": dict(ok, cells_across=2)})
        self.refused("max_iterations must be a whole number from 10", {"a": dict(ok, max_iterations=0)})
        self.refused("turbulence must be", {"a": dict(ok, turbulence="les")})
        self.refused("the flow must be positive", {"a": dict(ok, velocity_m_s=-1)})
        self.refused("becomes a folder name", {"a/b": ok})
        self.refused("matched no whole face", {"a": dict(ok, inlet={"plane": {"axis": "x", "at": 3}})})
        self.refused("returned no cases", {})
        self.refused("separate solids", {"a": ok},
                     solid='cq.Workplane("YZ").circle(5).extrude(80).union(cq.Workplane("YZ").center(20, 0).circle(5).extrude(80))')

    def test_a_misspelt_parameter_is_pointed_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = design(tmp, {"a": {"inlet": END_0}}, extra='PARAMS = {"d": 10.0}')
            with mock.patch.object(cfd, "run_case", return_value={}) as solve:
                got = cfd.run(path, {"diameter": 6}, str(Path(tmp) / "out"), env={})
        solve.assert_called_once()
        self.assertRegex(got["warnings"][0], "diameter are not in PARAMS.*it has: d")

    def test_without_openfoam_the_command_says_how_to_install_it(self):
        with mock.patch.object(cfd.shutil, "which", return_value=None):
            with self.assertRaisesRegex(cfd.OpenFOAMMissing, "apt-get install openfoam"):
                cfd.find_openfoam()
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(cfd.main(["no-such-design.py", "--out", "nowhere"]), 2)
        self.assertIn("apt-get install openfoam", out.getvalue())


def colebrook(re_number):
    """Darcy friction factor of a smooth pipe."""
    f = 0.03
    for _ in range(50):
        f = (-2.0 * math.log10(2.51 / (re_number * math.sqrt(f)))) ** -2
    return f


@unittest.skipUnless(OPENFOAM, "OpenFOAM is not installed")
class Solved(unittest.TestCase):
    """Three flows with known answers, each solved once."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        ends = lambda length: {"inlet": END_0, "outlet": {"plane": {"axis": "x", "at": length}}}           # noqa: E731
        cls.laminar = cls.solve("laminar", dict(ends(80), velocity_m_s=0.005, taps=[{"axis": "x", "at": 40}, {"axis": "x", "at": 70}]))
        cls.turbulent = cls.solve("turbulent", dict(ends(300), velocity_m_s=1.0, cells_across=10,
                                                    taps=[{"axis": "x", "at": 150}, {"axis": "x", "at": 280}]),
                                  solid='cq.Workplane("YZ").circle(5).extrude(300)')
        # a tee in a block: the part is the block, the fluid is the channel
        channel = """
        def build_fluid(p):
            stem = cq.Workplane("XZ").circle(3).extrude(-30)
            return stem.union(cq.Workplane("YZ", origin=(-30, 30, 0)).circle(3).extrude(60))
        """
        cls.tee = cls.solve("tee", {"inlet": {"plane": {"axis": "y", "at": 0}},
                                    "outlet": {"left": {"plane": {"axis": "x", "at": -30}}, "right": {"plane": {"axis": "x", "at": 30}}},
                                    "velocity_m_s": 0.02},
                            solid='cq.Workplane("XY").box(60, 40, 10, centered=(True, False, True)).cut(build_fluid(p))', extra=channel)

    @classmethod
    def solve(cls, name, case, **kwargs):
        folder = Path(cls.tmp.name) / name
        folder.mkdir()
        results = cfd.run(design(folder, {name: case}, **kwargs), {}, str(folder / "out"), env=OPENFOAM)
        cls.out = folder / "out"
        return results["cases"][name]

    def test_laminar_pipe_follows_hagen_poiseuille(self):
        r = self.laminar
        d, v = 0.010, 0.005
        self.assertTrue(r["converged"], r["warnings"])
        self.assertEqual(r["regime"], "laminar")
        self.assertAlmostEqual(r["reynolds"], v * d / (MU / RHO), delta=1.0)
        self.assertAlmostEqual(r["flow_ml_min"], v * math.pi * d ** 2 / 4 * 6e7, delta=0.15)
        developed = 32 * MU * v * 0.030 / d ** 2                           # from x = 40 to 70 mm, past the entrance
        self.assertAlmostEqual(r["taps_pa"][0] - r["taps_pa"][1], developed, delta=0.02 * developed)
        self.assertAlmostEqual(r["max_velocity_m_s"], 2 * v, delta=0.03 * 2 * v)
        self.assertLess(r["mass_imbalance_pct"], 0.1)
        self.assertAlmostEqual(r["mesh_volume_pct"], 100.0, delta=2.0)
        self.assertGreater(r["pressure_drop_pa"], 32 * MU * v * 0.080 / d ** 2)      # the entrance adds to it

    def test_turbulent_pipe_is_within_ten_percent_of_colebrook(self):
        r = self.turbulent
        d, v = 0.010, 1.0
        self.assertTrue(r["converged"], r["warnings"])
        self.assertIn("k-omega SST", r["regime"])
        developed = colebrook(v * d / (MU / RHO)) * (0.130 / d) * RHO * v ** 2 / 2
        self.assertAlmostEqual(r["taps_pa"][0] - r["taps_pa"][1], developed, delta=0.10 * developed)

    def test_tee_splits_its_flow_evenly(self):
        r = self.tee
        self.assertTrue(r["converged"], r["warnings"])
        self.assertEqual(set(r["outlet_split_pct"]), {"left", "right"})
        for share in r["outlet_split_pct"].values():
            self.assertAlmostEqual(share, 50.0, delta=1.0)
        self.assertAlmostEqual(r["hydraulic_diameter_mm"], 6.0, delta=0.02)                # the channel, not the block
        self.assertAlmostEqual(r["mesh_volume_pct"], 100.0, delta=3.0)

    def test_results_and_pictures_are_written(self):
        self.assertTrue((self.out / "flow_tee.png").read_bytes().startswith(b"\x89PNG"))
        saved = json.loads((self.out / "flow.json").read_text())
        self.assertAlmostEqual(saved["cases"]["tee"]["pressure_drop_pa"], self.tee["pressure_drop_pa"])


if __name__ == "__main__":
    unittest.main()
