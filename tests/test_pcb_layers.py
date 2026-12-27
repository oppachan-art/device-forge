#!/usr/bin/env python3
"""Copper pours, inner planes and layer handling of the PCB tools. Expected values come from the geometry of each case."""
import importlib.util
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from forgelib.netlist import Circuit


def _need(*modules):
    return all(importlib.util.find_spec(m) for m in modules)


def _codes(found, code):
    return [f for f in found if f["code"] == code]


@unittest.skipUnless(_need("shapely"), "Shapely is required for the PCB tools")
class SplitPour(unittest.TestCase):
    def test_a_pour_cut_in_two_does_not_connect_its_halves(self):
        """Two ground pins, left and right of a bottom track that crosses the whole board: the pour is two separate pieces,
        so nothing joins the pins."""
        from forgelib import drc, pcb

        c = Circuit("split")
        c.ground("GND")
        for ref, name in (("J1", "GND"), ("J2", "GND"), ("J3", "S"), ("J4", "S")):
            c.header(ref, [name])
        c.connect("GND", "J1.1", "J2.1")
        c.connect("S", "J3.1", "J4.1")
        b = pcb.new_board(c.to_dict(), 20, 20)
        for ref, x, y in (("J1", 4, 10), ("J2", 16, 10), ("J3", 10, 2), ("J4", 10, 18)):
            b.set_place(ref, x, y, 0)
        for pts in ([[10, 2], [10, 18]], [[10, 2], [10, 0.45]], [[10, 18], [10, 19.55]]):
            b.d["tracks"].append({"net": "S", "layer": "bottom", "w": 0.25, "pts": pts})

        split = [f["msg"] for f in _codes(drc.run(b), "D03")]
        self.assertEqual(split, ["net GND is split into 2 unconnected groups: J1.1 | J2.1"])

    def test_a_whole_pour_still_connects_its_pins(self):
        from forgelib import drc, pcb

        c = Circuit("whole")
        c.ground("GND")
        c.header("J1", ["GND"])
        c.header("J2", ["GND"])
        c.connect("GND", "J1.1", "J2.1")
        b = pcb.new_board(c.to_dict(), 20, 20)
        b.set_place("J1", 4, 10, 0)
        b.set_place("J2", 16, 10, 0)

        self.assertEqual(drc.run(b), [])


if __name__ == "__main__":
    unittest.main()
