"""FDM print check: does the part fit the bed, how much of it overhangs in each orientation, are walls too thin, are there long bridges.

It reads the geometry (an STL, a STEP file, or a design.py) and applies the rules of thumb in references/mechanical-design.md.
It does NOT slice or simulate the print: a slicer still has the last word. What it is for is catching, before anything is printed,
the problems that are visible in the shape: a part that is 300 mm long on a 220 mm bed, a 0.5 mm wall, a 40 mm flat roof over a cavity,
and choosing the orientation that needs the least support.

How each check works (so you know what it can miss):
  bed fit      bounding box in the 6 axis-aligned orientations against the bed (the part may be turned 90 degrees on the bed; no diagonal).
  overhang     faces whose underside is flatter than `overhang` degrees from horizontal, minus the faces lying on the bed. Area only: not support volume.
  bridges      flat (horizontal) undersides that are not on the bed, merged into regions; the short side of each region is the span.
  thin walls   the part is cut by 40 planes along each of X, Y and Z; in each cut, material narrower than a given width is found by a
               morphological opening (shrink by half the width, grow back). It counts only if it persists over at least 1 mm of the next
               cuts (a single cut that grazes a ridge or a fillet shows a sliver, not a wall) and only if the thin piece is at least
               THIN_MIN_AREA_K x width^2 in the cut (the sharp tip of a wedge, the edge of a chamfer and the corner of a fillet are thin
               too, but they are not walls). A wall that runs at an angle to every cut looks thicker than it is, and a needle thinner than
               the plane spacing can slip between planes: the result is "thinnest wall found, to within the bin".
               These settings come from measuring printed parts of working designs (references/open-hardware-norms.md). With the
               first settings (any piece over 0.25 x width^2, no extent rule) 53 of 166 parts "had material thinner than a nozzle width";
               with these, 1 of 514 does, and 18 (3%) have material thinner than two nozzle widths. Thin material is a WARN, never an
               ERROR, because working designs contain it on purpose (clips, flexures, covers).
  small holes  closed loops inside the same cuts with an equivalent diameter under the limit.
"""
import json
import math
import os

import numpy as np

DEFAULTS = {"nozzle": 0.4, "layer": 0.2, "bed": (220.0, 220.0, 250.0), "overhang_deg": 45.0, "bridge_mm": 10.0, "min_hole": 2.0, "slices": 40}

THIN_MIN_AREA_K = 4.0      # a thin piece counts as a wall only if its area in a cut is at least this many width^2 (see the module docstring)

LIMITS = [
    "It reads the shape only. It does not slice the part, predict warping, stringing or layer adhesion, or know your printer.",
    "Wall thickness comes from planar cuts along X, Y and Z: angled thin walls are over-estimated and needles can be missed. "
    "Thin material is a warning, not a verdict: clips, flexures and sacrificial layers are thin on purpose.",
    "Overhang is reported as area, not support volume. Use it to compare orientations, not to estimate filament.",
    "Only the six axis-aligned orientations are tried; a tilted orientation can be better.",
]

_ORIENTS = [("+Z up", 2, 1), ("-Z up", 2, -1), ("+X up", 0, 1), ("-X up", 0, -1), ("+Y up", 1, 1), ("-Y up", 1, -1)]
_AXN = "XYZ"


class PrintCheckError(RuntimeError):
    pass


# ---- loading --------------------------------------------------------------------------------------------------------------

def _tessellate(shape):
    from . import meshing
    return meshing.tessellate(shape, 0.7, ang=0.2)       # ~0.02 mm chord error, ~11 degrees per facet on curves


def load_mesh(path, params=None):
    """-> (trimesh.Trimesh, note). STL / OBJ / PLY / 3MF directly; STEP and design.py through CadQuery."""
    import trimesh
    ext = os.path.splitext(path)[1].lower()
    if not os.path.isfile(path):
        raise PrintCheckError("no such file: %s" % path)
    if ext in (".stl", ".obj", ".ply", ".3mf", ".off"):
        m = trimesh.load(path, force="mesh")
        return m, "mesh file"
    from . import cad
    if ext in (".step", ".stp"):
        import cadquery as cq
        shape, n = cad.to_solid(cq.importers.importStep(path))
        return _tessellate(shape), "STEP file (%d solid%s fused)" % (n, "" if n == 1 else "s")
    if ext == ".py":
        mod = cad.load_design(path)
        p = {**cad.default_params(mod), **(params or {})}
        shape, n = cad.to_solid(mod.build(p))
        return _tessellate(shape), "design.py build()"
    raise PrintCheckError("unsupported file type %r (use .stl, .step or a design.py)" % ext)


# ---- slicing along an axis ------------------------------------------------------------------------------------------------

def _section_polygon(mesh, axis, height):
    """Shapely polygon(s) of the material in the plane axis=height (2D coordinates are the other two axes in X,Y,Z order), or None."""
    import trimesh
    from shapely.geometry import LineString
    from shapely.ops import polygonize, unary_union
    normal = np.zeros(3)
    normal[axis] = 1.0
    origin = np.zeros(3)
    origin[axis] = height
    seg = trimesh.intersections.mesh_plane(mesh, normal, origin)
    if seg is None or len(seg) == 0:
        return None
    keep = [i for i in range(3) if i != axis]
    seg2 = np.round(seg[:, :, keep], 5)
    lines = [LineString(s) for s in seg2 if not np.allclose(s[0], s[1])]
    if not lines:
        return None
    from shapely.geometry import Polygon
    # polygonize returns a shell WITH its holes and, separately, each hole's inside as a polygon of its own. Take every ring once,
    # then fill by the even-odd rule: a ring inside a ring is a hole, a ring inside that is an island again.
    rings, seen = [], set()
    for poly in polygonize(unary_union(lines)):
        for ring in [poly.exterior, *poly.interiors]:
            g = Polygon(ring)
            key = (round(g.area, 4), round(g.centroid.x, 3), round(g.centroid.y, 3))
            if key not in seen:
                seen.add(key)
                rings.append(g)
    if not rings:
        return None
    rings.sort(key=lambda g: -g.area)
    region = rings[0]
    for r in rings[1:]:
        region = region.symmetric_difference(r)
    return region if not region.is_empty else None


def _where(axis, height, xy):
    p = [0.0, 0.0, 0.0]
    keep = [i for i in range(3) if i != axis]
    p[axis] = height
    p[keep[0]], p[keep[1]] = xy
    return [round(float(v), 2) for v in p]


def _components(geom):
    if geom is None or geom.is_empty:
        return []
    return list(geom.geoms) if hasattr(geom, "geoms") else [geom]


def _thin_scan(mesh, n_slices, widths, min_hole, persist_mm=1.0, min_area_k=None):
    """Cut along X, Y, Z. For every width, the largest area of material thinner than it, and where. Also the small closed holes.

    Material counts as thin only if it shows up in neighbouring cuts too, over at least `persist_mm` along the cut direction, and only
    if the thin piece in a cut is at least `min_area_k` x width^2 (default THIN_MIN_AREA_K): the tip of a wedge or the edge of a chamfer
    is thinner than any width near its end, and that is not a wall.
    A single cut that happens to graze a ridge, an edge or a fillet shows a thin sliver that is not a wall: the next cut shows solid."""
    if min_area_k is None:
        min_area_k = THIN_MIN_AREA_K
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    lo, hi = mesh.bounds
    thin = {w: {"area_mm2": 0.0, "slices": 0, "where": None, "axis": None} for w in widths}
    holes = {}
    n_cut = 0
    for axis in range(3):
        span = float(hi[axis] - lo[axis])
        if span < 1e-6:
            continue
        heights = [float(lo[axis] + (i + 0.5 + 0.0137) * span / n_slices) for i in range(n_slices)]       # not on a round number, so not on a flat face
        regions = [_section_polygon(mesh, axis, h) for h in heights]
        n_cut += sum(1 for r in regions if r is not None)
        for h, region in zip(heights, regions):
            if region is None:
                continue
            for poly in _components(region):
                for ring in poly.interiors:
                    g = Polygon(ring)
                    d_eq = 2.0 * math.sqrt(g.area / math.pi)
                    if 0.2 <= d_eq < min_hole:
                        c = g.centroid
                        key = (axis, round(c.x), round(c.y))
                        if key not in holes or d_eq < holes[key]["d"]:
                            holes[key] = {"d": round(d_eq, 2), "where": _where(axis, h, (c.x, c.y))}
        need = min(n_slices, max(2, int(math.ceil(persist_mm / (span / n_slices))) + 1))
        for w in widths:
            r = 0.49 * w                                          # 2% tolerance: a wall of exactly w is not "thinner than w"
            found = []
            for h, region in zip(heights, regions):
                if region is None:
                    found.append(None)
                    continue
                try:
                    opened = region.buffer(-r, resolution=6).buffer(r, resolution=6)
                    parts = [c for c in _components(region.difference(opened)) if c.area > min_area_k * w * w]       # tips, corners and chamfer edges: not walls
                except Exception:  # noqa: BLE001 - a degenerate cut is skipped, not fatal
                    parts = []
                if not parts:
                    found.append(None)
                    continue
                big = max(parts, key=lambda c: c.area)
                found.append((unary_union(parts), sum(c.area for c in parts), (big.centroid.x, big.centroid.y), h))
            i = 0
            while i < n_slices:
                if found[i] is None:
                    i += 1
                    continue
                j = i
                while j + 1 < n_slices and found[j + 1] is not None and found[j][0].intersects(found[j + 1][0]):
                    j += 1
                if j - i + 1 >= need:
                    best = max(found[i:j + 1], key=lambda f: f[1])
                    t = thin[w]
                    t["slices"] += j - i + 1
                    if best[1] > t["area_mm2"]:
                        t.update(area_mm2=round(best[1], 2), where=_where(axis, best[3], best[2]), axis=_AXN[axis])
                i = j + 1
    return thin, holes, n_cut


# ---- one orientation ------------------------------------------------------------------------------------------------------

def _orientation(mesh, name, axis, sign, cfg):
    from shapely import polygons as _polys, union_all
    u = np.zeros(3)
    u[axis] = sign
    verts = mesh.vertices @ u
    fh = verts[mesh.faces]                                  # (F, 3) heights of the corners
    zmin = float(fh.min())
    height = float(fh.max() - zmin)
    down = -(mesh.face_normals @ u)                         # 1 = faces straight down
    area = mesh.area_faces
    flat_on_bed = (down > 0.99) & ((fh.max(axis=1) - zmin) < 0.05)
    first_layer = (fh.max(axis=1) - zmin) <= cfg["layer"] + 1e-9
    over = (down > math.sin(math.radians(cfg["overhang_deg"]))) & ~flat_on_bed & ~first_layer
    over_area = float(area[over].sum())
    contact = float(area[flat_on_bed].sum())
    ext = [float(mesh.bounds[1][i] - mesh.bounds[0][i]) for i in range(3)]
    foot = sorted(ext[i] for i in range(3) if i != axis)
    bed = sorted(cfg["bed"][:2])
    fits = foot[0] <= bed[0] + 1e-6 and foot[1] <= bed[1] + 1e-6 and height <= cfg["bed"][2] + 1e-6
    # flat roofs: horizontal undersides above the bed, merged into regions; the short side of a region is the bridge span
    bridges = []
    roof = (down > 0.995) & ~flat_on_bed & (area > 1e-9)
    if roof.any():
        keep = [i for i in range(3) if i != axis]
        tri = mesh.vertices[mesh.faces[roof]][:, :, keep]
        level = np.round(fh[roof].mean(axis=1) - zmin, 1)
        for lv in np.unique(level):
            sel = level == lv
            t = tri[sel]
            e1, e2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
            ok = np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]) > 1e-9          # drop zero-area triangles
            if not ok.any():
                continue
            t = t[ok]
            ring = np.concatenate([t, t[:, :1]], axis=1)
            merged = union_all(_polys(ring))
            for g in _components(merged):
                if g.area < 4.0:
                    continue
                rect = g.minimum_rotated_rectangle
                xs, ys = rect.exterior.coords.xy
                sides = sorted([math.hypot(xs[1] - xs[0], ys[1] - ys[0]), math.hypot(xs[2] - xs[1], ys[2] - ys[1])])
                bridges.append({"span_mm": round(sides[0], 1), "length_mm": round(sides[1], 1), "at_height_mm": float(lv), "area_mm2": round(g.area, 1)})
    bridges.sort(key=lambda b: -b["span_mm"])
    total = float(area.sum())
    return {"name": name, "fits_bed": bool(fits), "height_mm": round(height, 2), "footprint_mm": [round(foot[0], 1), round(foot[1], 1)],
            "layers": int(math.ceil(height / cfg["layer"])), "overhang_area_mm2": round(over_area, 1),
            "overhang_pct_of_surface": round(100.0 * over_area / total, 1) if total else 0.0, "bed_contact_mm2": round(contact, 1),
            "bridges": bridges[:5], "long_bridges": sum(1 for b in bridges if b["span_mm"] > cfg["bridge_mm"])}


# ---- the check ------------------------------------------------------------------------------------------------------------

def check(path, params=None, **opts):
    cfg = dict(DEFAULTS)
    cfg.update({k: v for k, v in opts.items() if v is not None})
    mesh, how = load_mesh(path, params)
    return check_mesh(mesh, os.path.basename(path), how, cfg)


def check_mesh(mesh, name, how, cfg):
    """The check on a mesh that is already loaded. `cfg` holds every key of DEFAULTS."""
    findings = []

    def add(sev, code, msg):
        findings.append({"severity": sev, "code": code, "msg": msg})

    ext = [float(v) for v in (mesh.bounds[1] - mesh.bounds[0])]
    if max(ext) < 1.0:
        add("WARN", "P08", "the part is %.2f mm across: if the file is in metres or inches, scale it (this check assumes millimetres)" % max(ext))
    if max(ext) > 2000:
        add("WARN", "P08", "the part is %.0f mm across: if the file is in micrometres, scale it (this check assumes millimetres)" % max(ext))
    if not mesh.is_watertight:
        add("WARN", "P07", "the mesh is not watertight (holes or loose edges): wall and overhang numbers may be wrong, and a slicer may repair it differently")

    orients = [_orientation(mesh, n, a, s, cfg) for n, a, s in _ORIENTS]
    fitting = [o for o in orients if o["fits_bed"]]
    best = None
    if fitting:
        best = min(fitting, key=lambda o: (round(o["overhang_area_mm2"], 0), o["long_bridges"], -o["bed_contact_mm2"], o["height_mm"]))
    if not fitting:
        add("ERROR", "P01", "does not fit the %g x %g x %g mm bed in any of the six orientations (part %.1f x %.1f x %.1f mm): split it, or use a bigger printer" % (
            cfg["bed"][0], cfg["bed"][1], cfg["bed"][2], ext[0], ext[1], ext[2]))
    else:
        if best["bed_contact_mm2"] < 20.0:
            add("WARN", "P06", "best orientation (%s) touches the bed over only %.0f mm2: it may not stick or may tip; add a brim or a flat base" % (best["name"], best["bed_contact_mm2"]))
        if best["footprint_mm"][0] > 0 and best["height_mm"] / best["footprint_mm"][0] > 8:
            add("WARN", "P09", "tall and thin in %s (%.0f mm high on a %.1f mm wide base): expect wobble and layer lines that crack; print it lying down or add a base" % (
                best["name"], best["height_mm"], best["footprint_mm"][0]))
        if best["overhang_pct_of_surface"] > 10.0:
            add("WARN", "P03", "even in the best orientation (%s) %.0f mm2 (%.0f%% of the surface) overhangs more than %g degrees: expect supports and a rough underside; "
                "a chamfer in place of a flat ceiling usually removes them" % (best["name"], best["overhang_area_mm2"], best["overhang_pct_of_surface"], cfg["overhang_deg"]))
        elif best["overhang_area_mm2"] > 0:
            add("INFO", "P03", "best orientation %s: %.0f mm2 (%.1f%% of the surface) overhangs more than %g degrees" % (
                best["name"], best["overhang_area_mm2"], best["overhang_pct_of_surface"], cfg["overhang_deg"]))
        for b in best["bridges"]:
            if b["span_mm"] > cfg["bridge_mm"]:
                add("WARN", "P04", "flat roof %.0f x %.0f mm at %.1f mm height in %s: a bridge over %g mm sags; chamfer it to 45 degrees, add a rib under it, or accept supports" % (
                    b["span_mm"], b["length_mm"], b["at_height_mm"], best["name"], cfg["bridge_mm"]))

    noz = round(cfg["nozzle"], 3)
    half, two, three = round(noz / 2, 3), round(2 * noz, 3), round(3 * noz, 3)
    widths = sorted({half, noz, two, three, 2.0})
    n_slices = int(cfg["slices"]) if len(mesh.faces) < 150000 else max(10, int(cfg["slices"]) // 2)      # keep big meshes in the tens of seconds
    thin, holes, n_cut = _thin_scan(mesh, n_slices, widths, cfg["min_hole"])
    thinnest = None                                         # [lower, upper) bin the thinnest material falls in
    for i, w in enumerate(widths):
        if thin[w]["area_mm2"] > 0:
            thinnest = [widths[i - 1] if i else 0.0, w]
            break
    # Thin material is at most a warning: working designs contain it on purpose (clips, flexures, logos; shares in references/
    # open-hardware-norms.md). The text says how it will print, so the designer can tell a mistake from intent.
    if thin[half]["area_mm2"] > 0:
        t = thin[half]
        add("WARN", "P02", "material thinner than %.2f mm (half a nozzle width), for example near x,y,z = %s (seen in a cut along %s): slicers drop walls this thin, so it will be missing from the print; "
            "make it at least %.1f mm, or remove it" % (half, t["where"], t["axis"], noz))
    elif thin[noz]["area_mm2"] > 0:
        t = thin[noz]
        add("WARN", "P02", "material thinner than %.1f mm (one nozzle width), for example near x,y,z = %s (seen in a cut along %s): it prints as one thin line at best and may be dropped; "
            "fine if it is a flexure, a clip or a sacrificial layer on purpose, otherwise thicken it to %.1f mm or more" % (noz, t["where"], t["axis"], two))
    elif thin[two]["area_mm2"] > 0:
        t = thin[two]
        add("WARN", "P02", "material thinner than %.1f mm (two nozzle widths), for example near x,y,z = %s (seen in a cut along %s): it prints as a single perimeter, which is weak; "
            "fine for a cover or a clip, not for a load path (housing walls are usually 2 to 3 mm, load paths 3 to 5 mm)" % (two, t["where"], t["axis"]))
    if holes:
        smallest = min(holes.values(), key=lambda h: h["d"])
        add("INFO", "P05", "%d closed hole(s) smaller than %g mm across (smallest about %.1f mm near %s): small holes print undersize or closed; drill or ream them, or model them 0.2 mm larger" % (
            len(holes), cfg["min_hole"], smallest["d"], smallest["where"]))

    sev_order = {"ERROR": 0, "WARN": 1, "INFO": 2}
    findings.sort(key=lambda f: (sev_order[f["severity"]], f["code"]))
    return {"input": name, "loaded_as": how, "settings": {k: (list(v) if isinstance(v, tuple) else v) for k, v in cfg.items()},
            "size_mm": [round(v, 2) for v in ext], "volume_mm3": round(float(mesh.volume), 1) if mesh.is_watertight else None,
            "surface_mm2": round(float(mesh.area), 1), "watertight": bool(mesh.is_watertight), "faces": int(len(mesh.faces)),
            "orientations": orients, "best_orientation": best["name"] if best else None,
            "thin_walls": {"widths_checked_mm": widths, "thinnest_wall_between_mm": thinnest, "cuts": n_cut,
                           "by_width": {str(w): thin[w] for w in widths}},
            "small_holes": sorted(holes.values(), key=lambda h: h["d"])[:10],
            "findings": findings, "limits": LIMITS}


def format_report(res):
    s = res["settings"]
    out = ["print check of %s (%s): %.1f x %.1f x %.1f mm, %d faces%s" % (
        res["input"], res["loaded_as"], res["size_mm"][0], res["size_mm"][1], res["size_mm"][2], res["faces"], "" if res["watertight"] else ", NOT watertight"),
        "assumes FDM, %.2f mm nozzle, %.2f mm layers, bed %g x %g x %g mm, overhang limit %g degrees, bridge limit %g mm" % (
            s["nozzle"], s["layer"], s["bed"][0], s["bed"][1], s["bed"][2], s["overhang_deg"], s["bridge_mm"]), ""]
    out.append("%-9s %-5s %8s %10s %8s %10s %8s" % ("up", "fits", "height", "overhang", "% surf", "bed touch", "bridges"))
    for o in res["orientations"]:
        mark = "  <-- best" if o["name"] == res["best_orientation"] else ""
        out.append("%-9s %-5s %7.1fmm %8.0fmm2 %7.1f%% %8.0fmm2 %8d%s" % (
            o["name"], "yes" if o["fits_bed"] else "NO", o["height_mm"], o["overhang_area_mm2"], o["overhang_pct_of_surface"], o["bed_contact_mm2"], o["long_bridges"], mark))
    out.append("")
    tw = res["thin_walls"]
    if tw["thinnest_wall_between_mm"] is None:
        out.append("walls: nothing thinner than %g mm found in %d cuts" % (tw["widths_checked_mm"][-1], tw["cuts"]))
    else:
        lo, hi = tw["thinnest_wall_between_mm"]
        out.append("walls: the thinnest material is between %g and %g mm thick (checked widths %s; %d cuts)" % (lo, hi, tw["widths_checked_mm"], tw["cuts"]))
    out.append("")
    if not res["findings"]:
        out.append("no findings")
    for f in res["findings"]:
        out.append("%-5s %s  %s" % (f["severity"], f["code"], f["msg"]))
    out.append("")
    out.append("Limits: " + " ".join(res["limits"][:2]))
    return "\n".join(out)


def main(args):
    """forge.py printcheck PART [--set k=v ...] [--bed XxYxZ] [--nozzle 0.4] [--layer 0.2] [--overhang 45] [--bridge 10] [--out report.json]"""
    bed = None
    if args.bed:
        try:
            bed = tuple(float(v) for v in args.bed.lower().split("x"))
            assert len(bed) == 3 and min(bed) > 0
        except (ValueError, AssertionError):
            print("--bed must look like 220x220x250 (mm)")
            return 2
    for name in ("nozzle", "layer"):
        value = getattr(args, name)
        if value is not None and not value > 0:
            print("--%s must be a positive number of mm" % name)
            return 2
    from .cli import key_values
    params = key_values(args.set)
    try:
        res = check(args.part, params, bed=bed, nozzle=args.nozzle, layer=args.layer, overhang_deg=args.overhang, bridge_mm=args.bridge)
    except PrintCheckError as e:
        print(str(e))
        return 2
    print(format_report(res))
    if args.out:
        with open(args.out, "w") as f:
            json.dump(res, f, indent=1)
        print("\nwrote " + args.out)
    return 1 if any(f["severity"] == "ERROR" for f in res["findings"]) else 0
