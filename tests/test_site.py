#!/usr/bin/env python3
"""Interactive project page (forge.py site): config checks, STL reading, the built page, and (when a
headless Chromium is available) the page's own numbers against closed-form answers."""
import base64
import importlib.util
import json
import math
import os
import struct
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from forgelib import site  # noqa: E402


def box_stl_ascii(path, sx, sy, sz):
    """A closed box from 12 triangles, corner at the origin."""
    v = [(x, y, z) for z in (0, sz) for y in (0, sy) for x in (0, sx)]
    quads = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (1, 3, 7, 5), (0, 4, 6, 2)]
    with open(path, "w") as f:
        f.write("solid box\n")
        for a, b, c, d in quads:
            for tri in ((a, b, c), (a, c, d)):
                f.write("facet normal 0 0 0\nouter loop\n")
                for i in tri:
                    f.write("vertex %g %g %g\n" % v[i])
                f.write("endloop\nendfacet\n")
        f.write("endsolid box\n")


def config(stl):
    return {
        "title": "Test hinge",
        "parts": [{"name": "base", "box": [20, 20, 4], "at": [0, 0, -2]},
                  {"name": "arm", "stl": stl, "joint": "fold"},
                  {"name": "pin", "cyl": {"r": 1, "h": 6, "from_base": True}, "at": [5, 0, 0], "joint": "lock"}],
        "joints": [{"id": "fold", "type": "revolute", "origin": [0, 0, 0], "axis": [0, 0, 1]},
                   {"id": "lock", "type": "prismatic", "axis": [0, 0, 1]}],
        "sequence": [{"label": "Unlock", "set": {"lock": 3}, "duration": 1},
                     {"label": "Fold", "set": {"fold": -90}, "duration": 2},
                     {"label": "Lock", "set": {"lock": 0}, "duration": 1}],
        "readouts": [{"label": "Tip x", "expr": "100 * Math.cos(j.fold * Math.PI / 180)", "unit": "mm", "digits": 2}],
        "inspect": [{"label": "Pin", "parts": ["pin"], "note": "lock"}],
        "widgets": [
            {"type": "calculator", "title": "Lock", "inputs": [{"id": "T", "label": "Torque", "min": 0, "max": 2000, "value": 750}],
             "outputs": [{"id": "F", "label": "Pin force", "expr": "v.T / 7.5", "unit": "N", "digits": 1}],
             "bars": [{"label": "Shear", "value": "o.F / (Math.PI * 2.5 * 2.5 / 4)", "limit": 124.1, "unit": "MPa"}],
             "verdict": [{"when": "o.F > 200", "cls": "bad", "text": "Too much"}, {"cls": "ok", "text": "Holds at {o.F} N"}]},
            {"type": "campbell", "title": "Shake", "mode_hz": "Math.sqrt(v.k * 1000 / (v.m / 1000)) / (2 * Math.PI)",
             "inputs": [{"id": "rpm", "label": "Speed", "min": 1000, "max": 20000, "value": 9000},
                        {"id": "k", "label": "k", "min": 1, "max": 100, "value": 22.5},
                        {"id": "m", "label": "m", "min": 1, "max": 100, "value": 41.5}],
             "outputs": [{"id": "f", "label": "Mode", "expr": "Math.sqrt(v.k * 1000 / (v.m / 1000)) / (2 * Math.PI)", "unit": "Hz", "digits": 2}]},
            {"type": "flight", "title": "Fly", "mass_kg": 0.8, "arm_m": 0.13, "thrust_max_N": 12.0},
        ],
    }


class Config(unittest.TestCase):
    def test_good_config_has_no_problems(self):
        with tempfile.TemporaryDirectory() as d:
            box_stl_ascii(os.path.join(d, "arm.stl"), 100, 10, 5)
            self.assertEqual(site.validate(config("arm.stl"), d), [])

    def test_bad_config_names_every_problem(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = config("missing.stl")
            cfg["parts"].append({"name": "loose", "box": [1, 1, 1], "joint": "nope"})
            cfg["sequence"].append({"label": "x", "set": {"ghost": 1}})
            cfg["joints"].append({"id": "flat", "axis": [0, 0, 0]})
            cfg["widgets"].append({"type": "gauge", "title": "g"})
            cfg["inspect"].append({"label": "y", "parts": ["nobody"]})
            text = "\n".join(site.validate(cfg, d))
            for must in ("STL not found: missing.stl", "joint nope is not defined", "joint ghost is not defined",
                         "joint flat: axis must be", "type must be one of", "part nobody is not defined"):
                self.assertIn(must, text)

    def test_build_refuses_a_bad_config(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(site.SiteError):
                site.build({"title": "x", "parts": [{"name": "a", "stl": "none.stl"}]}, d, os.path.join(d, "o.html"))


class Stl(unittest.TestCase):
    def test_binary_and_ascii_give_the_same_triangles(self):
        with tempfile.TemporaryDirectory() as d:
            a = os.path.join(d, "a.stl")
            box_stl_ascii(a, 3, 2, 1)
            tri = site.read_stl(a)
            self.assertEqual(len(tri), 12 * 9)
            b = os.path.join(d, "b.stl")
            with open(b, "wb") as f:
                f.write(b"\0" * 80 + struct.pack("<I", 12))
                for i in range(12):
                    f.write(struct.pack("<3f", 0, 0, 0) + struct.pack("<9f", *tri[9 * i:9 * i + 9]) + b"\0\0")
            self.assertEqual(site.read_stl(b), tri)
            xs = tri[0::3]
            self.assertEqual((min(xs), max(xs)), (0.0, 3.0))

    def test_not_an_stl_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.stl")
            with open(p, "w") as f:
                f.write("hello")
            with self.assertRaises(site.SiteError):
                site.read_stl(p)


class Page(unittest.TestCase):
    def test_page_is_self_contained_and_carries_the_mesh(self):
        with tempfile.TemporaryDirectory() as d:
            box_stl_ascii(os.path.join(d, "arm.stl"), 100, 10, 5)
            out = os.path.join(d, "site.html")
            r = site.build(config("arm.stl"), d, out)
            with open(out) as f:
                page = f.read()
            self.assertEqual(r["triangles"], 12)
            self.assertNotIn("{{", page)
            self.assertNotIn("<script src", page)
            self.assertNotIn("importmap", page)
            data = json.loads(page.split("const DATA = ", 1)[1].split(";\n", 1)[0])
            mesh = struct.unpack("<%df" % (12 * 9), base64.b64decode(data["parts"][1]["mesh"]))
            self.assertEqual(max(mesh[0::3]), 100.0)


def _chromium():
    if not importlib.util.find_spec("playwright"):
        return None
    try:
        from playwright.sync_api import sync_playwright
        p = sync_playwright().start()
        b = p.chromium.launch(args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        return p, b
    except Exception:
        return None


class InBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = _chromium()
        if not cls.env:
            raise unittest.SkipTest("headless Chromium not available: run scripts/forge.py doctor --install")
        cls.tmp = tempfile.TemporaryDirectory()
        box_stl_ascii(os.path.join(cls.tmp.name, "arm.stl"), 100, 10, 5)
        cls.out = os.path.join(cls.tmp.name, "site.html")
        site.build(config("arm.stl"), cls.tmp.name, cls.out)
        cls.page = cls.env[1].new_page(viewport={"width": 1280, "height": 900})
        cls.requests = []
        cls.page.on("request", lambda r: cls.requests.append(r.url) if r.url.startswith("http") else None)
        cls.errors = []
        cls.page.on("pageerror", lambda e: cls.errors.append(str(e)))
        cls.page.goto("file://" + cls.out)
        cls.page.wait_for_timeout(800)

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "env", None):
            cls.env[1].close()
            cls.env[0].stop()
            cls.tmp.cleanup()

    def test_no_errors_and_no_network(self):
        self.assertEqual(self.errors, [])
        self.assertEqual(self.requests, [])

    def test_sequence_ends_at_the_last_pose(self):
        j = self.page.evaluate("poseAt(1).j")
        self.assertAlmostEqual(j["fold"], -90.0)
        self.assertAlmostEqual(j["lock"], 0.0)
        mid = self.page.evaluate("poseAt(0.25).j")       # end of the unlock step, before the swing
        self.assertAlmostEqual(mid["lock"], 3.0)
        self.assertAlmostEqual(mid["fold"], 0.0)

    def test_joint_matrix_turns_a_point_like_a_rotation(self):
        if self.page.evaluate("!window.__viewer"):
            self.skipTest("no WebGL 2 in this browser")
        for deg in (-90, -37.5, 45):
            p = self.page.evaluate(f"__viewer.apply(__viewer.jointMats({{fold: {deg}, lock: 2}}).fold, [100, 0, 3])")
            a = math.radians(deg)
            for got, want in zip(p, (100 * math.cos(a), 100 * math.sin(a), 3)):
                self.assertAlmostEqual(got, want, places=4)
        q = self.page.evaluate("__viewer.apply(__viewer.jointMats({fold: 0, lock: 2.5}).lock, [5, 0, 0])")
        self.assertEqual([round(v, 6) for v in q], [5, 0, 2.5])

    def test_readout_follows_the_sequence(self):
        self.page.evaluate("seq = 1; updateUI()")
        self.assertEqual(self.page.inner_text("#ro0"), "0.00 mm")
        self.page.evaluate("seq = 0; updateUI()")
        self.assertEqual(self.page.inner_text("#ro0"), "100.00 mm")

    def test_calculator_and_campbell_match_hand_numbers(self):
        self.assertEqual(self.page.inner_text("#w0o0"), "100.0 N")
        self.assertIn("Holds at 100 N", self.page.inner_text("#w0verd"))
        f = math.sqrt(22.5e3 / 0.0415) / (2 * math.pi)
        self.assertEqual(self.page.inner_text("#w1o0"), "%.2f Hz" % f)

    def test_flight_model_hovers_at_the_target_with_weight_over_thrust(self):
        st = self.page.evaluate("""() => { const f = __flights[0];
            for (let i = 0; i < 6000; i++) f.step(0.002);
            const s = f.state; return {z: s.z, T: s.T1 + s.T2, th: s.th, vx: s.vx}; }""")
        self.assertAlmostEqual(st["z"], 2.0, delta=0.02)               # target height, integral action
        self.assertAlmostEqual(st["T"], 0.8 * 9.81, delta=0.02)        # thrust carries the weight
        self.assertAlmostEqual(st["th"], 0.0, delta=1e-3)
        self.assertAlmostEqual(st["vx"], 0.0, delta=1e-3)


if __name__ == "__main__":
    unittest.main()
