"""Design-rule check of a board.json, using exact geometry (shapely). It does not use the router's raster, so it is an
independent check of the router and of the pour.

  D01 ERROR  copper of two different nets touches (short)
  D02 ERROR  copper-to-copper clearance below rules.clearance
  D03 ERROR  a net is not fully connected (unrouted / broken)
  D04 ERROR  track narrower than rules.min_track
  D05 ERROR  drill smaller than rules.min_drill
  D06 ERROR  annular ring smaller than rules.min_ring
  D07 ERROR  hole edge to hole edge closer than rules.hole_to_hole
  D08 ERROR  copper or hole too close to the board edge, or outside the board
  D09 ERROR  part courtyards overlap  /  WARN parts closer than 0.3 mm
  D10 ERROR  part outside the board or on a mounting-hole keep-out
  D11 ERROR  part has no placement
  D12 WARN   via touches an SMD pad (solder can wick down the hole)
  D13 WARN   track end connects to nothing (dangling stub)
  D14 WARN   track corner sharper than 90 degrees
  D17 ERROR  netlist pin has no pad in the footprint (wrong footprint or pin number)
  D19 ERROR  track or via on a net that is not in the netlist
  D20 ERROR  footprint pad with a number that the part has no pin for
"""
import math

from shapely import STRtree
from shapely.geometry import Point, box

from .pcb import compute_pour, pad_poly, via_poly

EPS = 1e-6


def _f(code, sev, msg, where=None):
    return {"code": code, "severity": sev, "msg": msg, "where": [round(where[0], 3), round(where[1], 3)] if where else None}


def _where(poly):
    c = poly.representative_point()
    return (c.x, c.y)


def _nearby_pairs(polys, distance):
    """Yield close pairs in input order, keeping each query small even for dense boards."""
    tree = STRtree(polys)
    for i, poly in enumerate(polys):
        for j in sorted(tree.query(poly, predicate="dwithin", distance=distance)):
            if i < j:
                yield i, j


def _hole_bounds(hole):
    x, y = hole["x"], hole["y"]
    radius = hole["d"] / 2.0
    return box(x - radius, y - radius, x + radius, y + radius) if radius > 0 else Point(x, y)


class _UF:
    def __init__(self):
        self.p = {}

    def find(self, a):
        self.p.setdefault(a, a)
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb


def run(b):
    r = b.rules
    out = []
    clr = r["clearance"]
    refs = b.refs()
    outline = b.outline_poly()
    nl = b.nl

    # ---- netlist vs footprints -------------------------------------------------------------
    for ref in refs:
        pl = b.placement(ref)
        if pl is None:
            out.append(_f("D11", "ERROR", "%s has no placement" % ref))
            continue
        fp = b.fp(ref)
        pads = {p["num"] for p in fp.pads}
        pins = set(nl["parts"][ref]["pins"])
        for num in sorted(pins - pads):
            out.append(_f("D17", "ERROR", "%s pin %s (%s) has no pad in footprint %s" % (ref, num, nl["parts"][ref]["pins"][num]["name"], nl["parts"][ref]["footprint"]), pl[:2]))
        for num in sorted(pads - pins):
            out.append(_f("D20", "ERROR", "%s footprint %s has pad %s but the part has no such pin" % (ref, nl["parts"][ref]["footprint"], num), pl[:2]))
    known = set(nl["nets"])
    for t in b.d["tracks"]:
        if t["net"] not in known:
            out.append(_f("D19", "ERROR", "track on unknown net %r" % t["net"], t["pts"][0]))
    for v in b.d["vias"]:
        if v["net"] not in known:
            out.append(_f("D19", "ERROR", "via on unknown net %r" % v["net"], (v["x"], v["y"])))

    # ---- widths, drills, rings ----------------------------------------------------------------
    for t in b.d["tracks"]:
        if t["w"] < r["min_track"] - EPS:
            out.append(_f("D04", "ERROR", "track on %s is %.3f mm wide (minimum %.3f)" % (t["net"], t["w"], r["min_track"]), t["pts"][0]))
    for v in b.d["vias"]:
        if v["drill"] < r["min_drill"] - EPS:
            out.append(_f("D05", "ERROR", "via drill %.3f mm below minimum %.3f" % (v["drill"], r["min_drill"]), (v["x"], v["y"])))
        ring = (v["pad"] - v["drill"]) / 2.0
        if ring < r["min_ring"] - EPS:
            out.append(_f("D06", "ERROR", "via annular ring %.3f mm below minimum %.3f" % (ring, r["min_ring"]), (v["x"], v["y"])))
    pads = b.pads()
    for p in pads:
        if p["drill"] > 0:
            if p["drill"] < r["min_drill"] - EPS:
                out.append(_f("D05", "ERROR", "%s.%s drill %.3f mm below minimum %.3f" % (p["ref"], p["num"], p["drill"], r["min_drill"]), (p["x"], p["y"])))
            ring = (min(p["w"], p["h"]) - p["drill"]) / 2.0
            if ring < r["min_ring"] - EPS:
                out.append(_f("D06", "ERROR", "%s.%s annular ring %.3f mm below minimum %.3f" % (p["ref"], p["num"], ring, r["min_ring"]), (p["x"], p["y"])))
    holes = b.hole_list()
    hole_bounds = [_hole_bounds(h) for h in holes]
    for i, j in _nearby_pairs(hole_bounds, max(0.0, r["hole_to_hole"])):
        h1, h2 = holes[i], holes[j]
        gap = math.hypot(h1["x"] - h2["x"], h1["y"] - h2["y"]) - (h1["d"] + h2["d"]) / 2.0
        if gap < r["hole_to_hole"] - EPS:
            out.append(_f("D07", "ERROR", "holes %s and %s are %.3f mm apart edge to edge (minimum %.3f)" % (h1["what"], h2["what"], gap, r["hole_to_hole"]), (h1["x"], h1["y"])))
    inner = outline.buffer(-r["edge_clearance"] + EPS)
    edge_line = outline.exterior
    for h in holes:
        center = Point(h["x"], h["y"])
        dist = edge_line.distance(center) - h["d"] / 2.0
        inside = outline.contains(center)
        if (not inside) or dist < r["edge_clearance"] - EPS:
            out.append(_f("D08", "ERROR", "hole %s is %.3f mm from the board edge (minimum %.3f)" % (h["what"], dist if inside else -dist, r["edge_clearance"]), (h["x"], h["y"])))

    # ---- copper: short / clearance / edge --------------------------------------------------------
    pour = compute_pour(b)
    pour_net = b.pour_net()
    per_layer, copper_trees = {}, {}
    for layer in ("top", "bottom"):
        items = b.copper(layer)
        if pour is not None and layer == b.d["pour"].get("layer", "bottom"):
            # one item per piece: pieces that do not touch each other must not count as connected
            items = items + [{"poly": piece, "net": pour_net, "kind": "pour"} for piece in getattr(pour, "geoms", [pour])]
        per_layer[layer] = items
        keys = []
        for it in items:
            keys.append(it["net"] if it["net"] is not None else ("nc", it.get("ref"), it.get("num"), it.get("idx")))
        polys = [it["poly"] for it in items]
        tree = copper_trees[layer] = STRtree(polys)
        if polys:
            qi, ti = tree.query(polys, predicate="dwithin", distance=clr)
            seen = set()
            for i, j in zip(qi.tolist(), ti.tolist()):
                if i >= j or keys[i] == keys[j] or (i, j) in seen:
                    continue
                seen.add((i, j))
                d = polys[i].distance(polys[j])
                if d < EPS:
                    out.append(_f("D01", "ERROR", "short on %s: %s and %s touch" % (layer, _name(items[i]), _name(items[j])), _where(polys[i].intersection(polys[j]) if not polys[i].intersection(polys[j]).is_empty else polys[i])))
                elif d < clr - EPS:
                    out.append(_f("D02", "ERROR", "clearance %.3f mm < %.3f on %s between %s and %s" % (d, clr, layer, _name(items[i]), _name(items[j])), _where(polys[i])))
        for it in items:
            if not inner.contains(it["poly"]):
                bad = it["poly"].difference(inner)
                if bad.area > 1e-5 or bad.length > 0.02 and bad.area > 1e-7:
                    out.append(_f("D08", "ERROR", "%s on %s is within %.2f mm of the board edge or outside it" % (_name(it), layer, r["edge_clearance"]), _where(bad)))

    # ---- connectivity --------------------------------------------------------------------------------
    uf = _UF()
    pad_nodes, via_nodes = {}, {}
    for layer in ("top", "bottom"):
        items = per_layer[layer]
        pads_on_layer = pad_nodes[layer] = {}
        vias_on_layer = via_nodes[layer] = {}
        for k, it in enumerate(items):
            node = (layer, k)
            uf.find(node)
            if it["kind"] == "pad":
                pads_on_layer.setdefault((it["ref"], it["num"]), node)
            elif it["kind"] == "via":
                vias_on_layer[it["idx"]] = node
        tree = copper_trees[layer]
        qi, ti = tree.query(tree.geometries, predicate="intersects")
        for i, j in zip(qi.tolist(), ti.tolist()):
            if i < j and items[i]["net"] is not None and items[i]["net"] == items[j]["net"]:
                uf.union((layer, i), (layer, j))
    # vias and through-hole pads join their two layer copies
    for i, top_node in via_nodes["top"].items():
        uf.union(top_node, via_nodes["bottom"][i])
    for p in pads:
        if p["thru"]:
            key = (p["ref"], p["num"])
            uf.union(pad_nodes["top"][key], pad_nodes["bottom"][key])
    for net, pins in nl["nets"].items():
        roots = {}
        for pin in pins:
            ref, _, num = pin.partition(".")
            key = (ref, num)
            node = pad_nodes["top"].get(key) or pad_nodes["bottom"].get(key)
            if node is None:
                continue
            roots.setdefault(uf.find(node), []).append(pin)
        if len(roots) > 1:
            groups = sorted(roots.values(), key=len, reverse=True)
            out.append(_f("D03", "ERROR", "net %s is split into %d unconnected groups: %s" % (net, len(groups), " | ".join(",".join(g) for g in groups))))

    # ---- parts: courtyards, outside the board, keep-outs -----------------------------------------------------
    rects = {}
    keepouts = list(zip(b.hole_keepout_polys(), b.d["holes"]))
    for ref in refs:
        c = b.court(ref)
        if c is None:
            continue
        rects[ref] = box(*c)
        if not outline.contains(rects[ref]):
            out.append(_f("D10", "ERROR", "%s courtyard is outside the board outline" % ref, _where(rects[ref])))
        for hk, h in keepouts:
            if rects[ref].intersects(hk):
                out.append(_f("D10", "ERROR", "%s overlaps the keep-out of the mounting hole at (%.1f, %.1f)" % (ref, h["x"], h["y"]), _where(rects[ref])))
    ordered_refs = sorted(rects)
    courts = [rects[ref] for ref in ordered_refs]
    for i, j in _nearby_pairs(courts, 0.3):
        a, c = ordered_refs[i], ordered_refs[j]
        first, second = courts[i], courts[j]
        d = first.distance(second)
        overlap = first.intersection(second) if d == 0 else None
        if overlap is not None and overlap.area > 1e-6:
            out.append(_f("D09", "ERROR", "courtyards of %s and %s overlap" % (a, c), _where(overlap)))
        elif d < 0.3 - EPS:
            out.append(_f("D09", "WARN", "%s and %s are only %.2f mm apart (rework / pick-and-place need about 0.3 mm)" % (a, c, d), _where(first)))

    # ---- via in pad, dangling ends, sharp corners ---------------------------------------------------------------
    if b.d["vias"]:
        smd = [p for p in pads if not p["thru"]]
        smd_tree = STRtree([pad_poly(p) for p in smd])
        for v in b.d["vias"]:
            for i in sorted(smd_tree.query(via_poly(v), predicate="intersects")):
                p = smd[i]
                out.append(_f("D12", "WARN", "via at (%.2f, %.2f) touches SMD pad %s.%s" % (v["x"], v["y"], p["ref"], p["num"]), (v["x"], v["y"])))
    for i, t in enumerate(b.d["tracks"]):
        ends = [t["pts"][0], t["pts"][-1]]
        items = per_layer[t["layer"]]
        tree = copper_trees[t["layer"]]
        for e in ends:
            pt = Point(e).buffer(max(1e-4, EPS))
            hit = any(
                it["net"] == t["net"] and (it["kind"] != "track" or it.get("idx") != i)
                for it in (items[j] for j in tree.query(pt, predicate="intersects"))
            )
            if not hit:
                out.append(_f("D13", "WARN", "track end on net %s (%s) connects to nothing" % (t["net"], t["layer"]), e))
        pts = t["pts"]
        for q in range(1, len(pts) - 1):
            a, c, d = pts[q - 1], pts[q], pts[q + 1]
            v1, v2 = (a[0] - c[0], a[1] - c[1]), (d[0] - c[0], d[1] - c[1])
            n1, n2 = math.hypot(*v1), math.hypot(*v2)
            if n1 < 1e-9 or n2 < 1e-9:
                continue
            cosang = (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)
            if cosang > 0.0001:
                out.append(_f("D14", "WARN", "acute corner on net %s (%.0f degrees)" % (t["net"], math.degrees(math.acos(max(-1, min(1, cosang))))), c))
    return out


def _name(it):
    if it["kind"] == "pad":
        return "pad %s.%s" % (it["ref"], it["num"])
    if it["kind"] == "pour":
        return "pour(%s)" % it["net"]
    return "%s on %s" % (it["kind"], it["net"])


def summary(found):
    e = sum(1 for f in found if f["severity"] == "ERROR")
    w = sum(1 for f in found if f["severity"] == "WARN")
    return e, w


def format_findings(found):
    if not found:
        return "DRC: clean (0 errors, 0 warnings)"
    L = []
    for f in sorted(found, key=lambda f: (f["severity"] != "ERROR", f["code"])):
        loc = (" @(%.1f, %.1f)" % tuple(f["where"])) if f.get("where") else ""
        L.append("%-5s %s %s%s" % (f["severity"], f["code"], f["msg"], loc))
    e, w = summary(found)
    L.append("DRC summary: %d error(s), %d warning(s)" % (e, w))
    return "\n".join(L)
