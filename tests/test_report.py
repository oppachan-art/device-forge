"""Check geometry, solver field identity, circuit connectivity and the offline report."""
import argparse
import base64
from importlib.util import find_spec
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from forgelib import report


class Reports(unittest.TestCase):
    def test_net_labels_escape_markup_and_distinguish_open_pins(self):
        circuit = {"parts": {"J1": {"value": "Input <A>", "pins": {
            "1": {"name": "A"}, "2": {"name": "B"}, "3": {"name": "C"}}}},
            "nets": {"Power & sense": ["J1.1"]}, "nc": ["J1.2"]}
        html = report.schematic(circuit)
        for string in ('data-net="Power &amp; sense"', "× NC", "Unassigned", "Input &lt;A&gt;"):
            self.assertIn(string, html)

    @unittest.skipUnless(find_spec("numpy"), "NumPy is required for solver fields")
    def test_fields_match_case_order_and_measured_range(self):
        import numpy as np
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            a = np.zeros((2, 10), dtype="<f4")
            a[:, :9] = [[0,0,0,1,0,0,0,1,0], [1,0,0,1,1,0,0,1,0]]
            a[:, 9] = [13, 25]
            np.savez_compressed(root / "surface_fields.npz", **{"field_0": a})
            result = {"cases": {"Heat": {"type": "thermal", "surface_field": "field_0"}}, "files": {"surface_fields": "surface_fields.npz"}}
            result["cases"]["Second heat"] = dict(result["cases"]["Heat"])
            fields = report.fields_for_viewer(root, result)
            field = fields["0"]
            self.assertEqual(fields["1"]["surface"], "0")
            self.assertNotIn("mesh", fields["1"])
            self.assertEqual(field["legend"], "13 – 25 °C")
            self.assertEqual(base64.b64decode(field["values"]), a[:, 9].tobytes())
            vertices = np.frombuffer(base64.b64decode(field["mesh"]["vertices"]), "<f4").reshape(-1, 3)
            faces = np.frombuffer(base64.b64decode(field["mesh"]["faces"]), "<u2")
            np.testing.assert_array_equal(vertices[faces].reshape(-1, 9), a[:, :9])

    @unittest.skipUnless(all(find_spec(name) for name in ("trimesh", "numpy", "shapely", "markdown_it")),
                         "report dependencies are required")
    def test_report_keeps_every_note_and_solids_without_electrical_parts(self):
        import trimesh
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            trimesh.creation.box().export(root / "part.stl")
            (root / "result.json").write_text(json.dumps({"ok": True, "files": {"stl": "part.stl"},
                                                         "metrics": {}, "cases": {}}))
            notes = [root / "research.md", root / "report.md"]
            notes[0].write_text("Research alpha\n\n" + "Evidence " * 1200)
            notes[1].write_text("Conclusions omega <script>alert(1)</script>")
            args = argparse.Namespace(run=root, notes=notes, title="Test model", netlist=None, spice=[], image=[])
            static = root / "print.html"
            html = report.compose(args, print_source=static)
            printable = static.read_text()
            self.assertNotIn("application/octet-stream", printable)
            self.assertNotIn("<canvas", printable)
            self.assertNotIn('<script', printable)
            self.assertIn("Mechanical schematic", printable)
            self.assertEqual(printable.count("Evidence"), 1200)
            self.assertEqual(html.count("Evidence"), 1200)
            self.assertIn("Conclusions omega &lt;script&gt;", html)
            self.assertIn("Download STL", html)
            self.assertIn("Mechanical schematic", html)
            self.assertNotIn("Electrical schematic", html)
            args.out = root / "out"
            args.out.mkdir()
            (args.out / "report.html").write_text("prior review")
            with patch.object(report, "print_pdf", side_effect=RuntimeError("unavailable")):
                with self.assertRaises(RuntimeError):
                    report.generate(args)
            self.assertEqual((args.out / "report.html").read_text(), "prior review")

    def test_failed_run_does_not_publish_stale_geometry(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "result.json").write_text('{"ok":false,"error":"invalid solid"}')
            with self.assertRaisesRegex(ValueError, "invalid solid"):
                report.compose(argparse.Namespace(run=temp))


if __name__ == "__main__":
    unittest.main(verbosity=2)
