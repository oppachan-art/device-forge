"""forge.py pcb <init|place|route|drc|export|preview|auto|footprints> ...   (see references/pcb.md)"""
import argparse
import json
import os
import sys
import time

from . import netlist as nlmod
from . import pcb as pcbmod


def _size(s):
    try:
        w, h = s.lower().split("x")
        return float(w), float(h)
    except Exception:
        raise SystemExit("--size must look like 40x30 (millimetres)")


def _hole(s):
    try:
        v = [float(x) for x in s.split(",")]
        assert len(v) in (3, 4)
        return tuple(v)
    except Exception:
        raise SystemExit("--hole must look like x,y,drill or x,y,drill,keepout_diameter (millimetres), got %r" % s)


def _overrides(items):
    known = pcbmod.RULES["default"]
    out = {}
    for kv in items or []:
        k, _, v = kv.partition("=")
        if k not in known:
            raise SystemExit("--set: no rule named %r. Rules: %s" % (k, ", ".join(sorted(known))))
        try:
            out[k] = float(v)
        except ValueError:
            raise SystemExit("--set must look like clearance=0.15 (millimetres), got %r" % kv)
    return out


def _hints(b, a):
    """Apply --lock REF=x,y,rot and --edge REF=side to a board; a typo stops here instead of being ignored."""
    def part(option, item):
        ref, _, value = item.partition("=")
        if ref not in b.nl["parts"]:
            raise SystemExit("%s: there is no part %r. Parts: %s" % (option, ref, ", ".join(b.refs())))
        return ref, value

    for item in a.lock or []:
        ref, value = part("--lock", item)
        try:
            x, y, rot = (float(t) for t in value.split(","))
        except ValueError:
            raise SystemExit("--lock must look like J1=4,20,0 (x and y in mm, rotation in degrees), got %r" % item)
        if rot % 90:
            raise SystemExit("--lock: parts are placed at 0, 90, 180 or 270 degrees, got %g for %s" % (rot, ref))
        b.set_place(ref, x, y, int(rot), locked=True)
    for item in a.edge or []:
        ref, side = part("--edge", item)
        if side not in ("left", "right", "top", "bottom", "any"):
            raise SystemExit("--edge must be left, right, top, bottom or any, got %r" % item)
        b.d["hints"].setdefault(ref, {})["edge"] = side


def _say(msg):
    print(msg, flush=True)


_CUSTOM_EXAMPLE = {"QFN-32_5x5mm": {
    "pads": [{"num": "1", "x": -2.4, "y": 1.75, "w": 0.8, "h": 0.3}, "... one entry per pad; 'shape': 'circle'/'oval'/'rect', 'drill': mm for through-hole ..."],
    "court": [-3.2, -3.2, 3.2, 3.2], "height": 0.9, "kicad": "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.1x3.1mm"}}


def _customs(path):
    """Read --footprints FILE: {footprint name used in the netlist: {pads, court, height, kicad}}, with the checks a typo needs."""
    if not path:
        return {}
    try:
        with open(path) as f:
            d = json.load(f)
    except (OSError, ValueError) as e:
        raise SystemExit("--footprints: cannot read %s: %s" % (path, e))
    if not isinstance(d, dict):
        raise SystemExit("--footprints: %s must hold a JSON object {footprint name: {pads: [...], court: [...], height: mm, kicad: 'Lib:Name'}}" % path)
    for name, fp in d.items():
        if not isinstance(fp, dict) or not isinstance(fp.get("pads"), list) or not fp["pads"]:
            raise SystemExit("--footprints: %r needs a non-empty 'pads' list" % name)
        for pad in fp["pads"]:
            miss = [k for k in ("num", "x", "y", "w", "h") if not isinstance(pad, dict) or k not in pad]
            if miss:
                raise SystemExit("--footprints: a pad of %r is missing %s (each pad needs num, x, y, w, h; Y points up, origin at the part centre)" % (name, ", ".join(miss)))
    return d


def _missing(b):
    """{footprint name: [refs]} of parts whose land pattern is unknown."""
    miss = {}
    for ref in b.refs():
        try:
            b.fp(ref)
        except KeyError:
            miss.setdefault(b.nl["parts"][ref]["footprint"], []).append(ref)
    return miss


def _report_missing(miss):
    from . import footprints
    _say("These packages have no built-in land pattern: " + "; ".join("%s (%s)" % (n, ", ".join(r)) for n, r in sorted(miss.items())))
    _say("Built in: " + ", ".join(footprints.available()))
    _say("Supply the others with --footprints FILE.json, using the land pattern from the part's datasheet (mm, Y up, origin at the part centre), e.g.")
    _say(json.dumps(_CUSTOM_EXAMPLE, indent=1))


def _packages(b):
    """{footprint name: Footprint} for the packages a board uses (parts whose land pattern is unknown are skipped)."""
    pk = {}
    for ref in b.refs():
        name = b.nl["parts"][ref]["footprint"]
        if name in pk:
            continue
        try:
            pk[name] = b.fp(ref)
        except KeyError:
            pass
    return pk


def _origin_lines(b):
    """Where each package's pads come from: KiCad's library, generated (and compared with the library), or the designer's own."""
    pk = _packages(b)
    if not pk:
        return []
    n = {"library": 0, "generated": 0, "custom": 0}
    for fp in pk.values():
        n[fp.origin] += 1
    parts = ["%d from the KiCad library" % n["library"] if n["library"] else "", "%d generated" % n["generated"] if n["generated"] else "",
             "%d supplied by you" % n["custom"] if n["custom"] else ""]
    out = ["Land patterns, per package (%d): %s." % (len(pk), ", ".join(x for x in parts if x))]
    cmp_ = [(name, fp) for name, fp in sorted(pk.items()) if fp.origin == "generated" and fp.xcheck is not None]
    if cmp_:
        snap = cmp_[0][1].xcheck["snapshot"]
        worst = max(cmp_, key=lambda t: t[1].xcheck["max_pad_diff_mm"])
        out.append("  %d generated package(s) were compared with the KiCad library snapshot of %s: largest pad difference %s." % (
            len(cmp_), snap, "pad numbers differ (%s)" % worst[0] if worst[1].xcheck["max_pad_diff_mm"] >= 90
            else "%.2f mm (%s)" % (worst[1].xcheck["max_pad_diff_mm"], worst[0])))
    for name, fp in sorted(pk.items()):
        if fp.differs():
            d = fp.xcheck["max_pad_diff_mm"]
            out.append("  CHECK %s: %s from KiCad's %s. Open the part's datasheet land pattern; to use KiCad's pads, name the footprint %r." % (
                name, "pad numbers or count differ" if d >= 90 else "pads differ by up to %.2f mm" % d, fp.xcheck["library"].split(":")[-1], fp.xcheck["library"]))
    none_ = [name for name, fp in sorted(pk.items()) if fp.origin == "generated" and fp.xcheck is None]
    if none_:
        out.append("  Not compared with any KiCad footprint (no copy bundled): %s." % ", ".join(none_))
    return out


def cmd_init(a):
    nl = nlmod.load(a.netlist)
    w, h = _size(a.size)
    b = pcbmod.new_board(nl, w, h, corner_r=a.corner_r, holes=[_hole(x) for x in (a.hole or [])], rules=a.rules,
                         rule_overrides=_overrides(a.set), pour=not a.no_pour, name=a.name)
    b.d["custom_footprints"].update(_customs(a.footprints))
    miss = _missing(b)
    if miss:
        _report_missing(miss)
    for line in _origin_lines(b):
        _say(line)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    b.save(a.out)
    _say("wrote %s: %d parts, %d nets, board %.1f x %.1f mm, rules '%s', pour: %s" % (
        a.out, len(b.refs()), len(b.nl["nets"]), w, h, a.rules, b.d["pour"].get("net") if b.d["pour"].get("enabled") else "none"))
    return 1 if miss else 0


def _list_library(grep):
    """`pcb footprints --library`: every footprint in the bundled KiCad subset (optionally filtered by text)."""
    from . import kicadlib
    bundle = kicadlib.load_bundle()
    allnames = kicadlib.names()
    names = [n for n in allnames if not grep or grep.lower() in n.lower()]
    if not allnames:
        _say("The KiCad footprint subset is missing from this copy of the skill (assets/footprints/kicad_subset.json).")
        return 1
    if not names:
        _say("No KiCad library footprint matches %r (%d are bundled; leave --grep out to list them all)." % (grep, len(allnames)))
        return 1
    _say("KiCad official library, snapshot %s (%s): %d of %d bundled footprints%s" % (
        bundle["meta"].get("snapshot_date", "?"), bundle["meta"].get("kicad_generation", "older KiCad"), len(names), len(allnames),
        " matching %r" % grep if grep else ""))
    cur = None
    for full in names:
        lib, _, bare = full.partition(":")
        if lib != cur:
            _say("")
            _say(lib)
            cur = lib
        e = bundle["fps"][full]
        short = [x for x in e.get("aliases", []) if x != bare] if e.get("default") else []
        _say("  %-52s %3d pads%s" % (bare, len(e["pads"]), ("   short name: " + ", ".join(short)) if short else ""))
    _say("")
    _say("Use the full name ('Library:Name') or the bare name as the part's \"footprint\" in the netlist. These are KiCad's pads; the part's datasheet still decides.")
    return 0


def cmd_footprints(a):
    """No netlist: list the built-in land patterns (--library: the bundled KiCad ones).
    With a netlist: the footprint verification list (one row per package, with where its pads come from)."""
    from . import footprints
    if a.library:
        return _list_library(a.grep)
    if not a.netlist:
        if a.sheet or a.svg_dir or a.json:
            raise SystemExit("--sheet, --svg-dir and --json need a netlist.json: forge.py pcb footprints netlist.json --sheet footprints.html")
        _say("Built in: " + ", ".join(footprints.available()))
        _say("The short names are GENERATED from standard dimensions and compared with KiCad's library; the KiCad names are KiCad's own pads. "
             "Neither is a manufacturer drawing: check each package against the part's datasheet.")
        _say("Any other package: --footprints FILE.json, e.g.")
        _say(json.dumps(_CUSTOM_EXAMPLE, indent=1))
        return 0
    nl = nlmod.load(a.netlist)
    b = pcbmod.new_board(nl, 10.0, 10.0)
    b.d["custom_footprints"].update(_customs(a.footprints))
    miss = _missing(b)
    rows = {}
    for ref in b.refs():
        name = nl["parts"][ref]["footprint"]
        if name in miss:
            continue
        fp = b.fp(ref)
        r = rows.setdefault(name, {"fp": fp, "parts": [], "footprint": name, "refs": [], "pads": len(fp.pads), "kicad_id": fp.kicad, "source": fp.check_text(),
                                   "diff": "" if fp.xcheck is None else fp.xcheck["max_pad_diff_mm"], "check": fp.differs()})
        r["refs"].append(ref)
        r["parts"].append((ref, nl["parts"][ref]))
    _say("%d package(s) with a land pattern:" % len(rows))
    for r in rows.values():
        _say("  %-34s %-18s %2d pads  KiCad: %s" % (r["footprint"], ",".join(r["refs"]), r["pads"], r["kicad_id"]))
        _say("      %s%s" % (r["source"], "   <-- CHECK against the datasheet" if r["check"] else ""))
    for line in _origin_lines(b)[1:]:
        _say(line)
    if miss:
        _report_missing(miss)
    if a.sheet or a.svg_dir or a.json:
        _footprint_sheets(a, nl, rows, miss)
    if a.out:
        import csv
        with open(a.out, "w", newline="") as f:
            wr = csv.writer(f)
            wr.writerow(["footprint", "refs", "pads", "kicad_id", "pads_from", "max_pad_diff_vs_kicad_mm", "verified_against_datasheet"])
            for r in rows.values():
                wr.writerow([r["footprint"], " ".join(r["refs"]), r["pads"], r["kicad_id"], r["source"], r["diff"], ""])
            for n, refs in sorted(miss.items()):
                wr.writerow([n, " ".join(refs), "", "", "MISSING: supply with --footprints", "", ""])
        _say("wrote " + a.out + " (fill the last column as you check each package against its datasheet)")
    return 1 if miss else 0


def _footprint_sheets(a, nl, rows, miss):
    """--sheet / --svg-dir / --json of `pcb footprints`: the review sheet and the measured dimensions (see forgelib/fpsheet.py)."""
    from . import fpsheet
    pk = fpsheet.package_list(rows)
    if a.sheet:
        _write(a.sheet, fpsheet.page(nl.get("name", "board"), pk, miss))
        _say("wrote %s: %d package(s), one card each. Print it, compare each value with the datasheet land pattern, tick and sign." % (a.sheet, len(pk)))
    if a.svg_dir:
        import re
        os.makedirs(a.svg_dir, exist_ok=True)
        for p in pk:
            _write(os.path.join(a.svg_dir, re.sub(r"[^A-Za-z0-9_.-]", "_", p["name"]) + ".svg"), fpsheet.svg(p["fp"], p["measured"], xmlns=True) + "\n")
        _say("wrote %d SVG drawing(s) in %s" % (len(pk), a.svg_dir))
    if a.json:
        _write(a.json, json.dumps(fpsheet.as_json(pk), indent=1) + "\n")
        _say("wrote %s (measured dimensions per package, mm)" % a.json)


def _write(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def cmd_place(a):
    from . import place
    b = pcbmod.load(a.board)
    _hints(b, a)
    rep = place.place(b, restarts=a.restarts, seed=a.seed, iters_per_part=a.iters, log=_say)
    b.save(a.out or a.board)
    c = rep["cost"]
    _say("placement: legal=%s, wire cost %.1f, courtyards cover %.0f%% of the board, %.1f s" % (rep["legal"], c["hpwl"], rep["utilisation_pct"], rep["seconds"]))
    for w in rep["warnings"]:
        _say("WARNING: " + w)
    return 0 if rep["legal"] else 2


def cmd_route(a):
    from . import route
    b = pcbmod.load(a.board)
    rep = route.route(b, grid=a.grid, attempts=a.attempts, seed=a.seed, log=_say)
    b.save(a.out or a.board)
    _say("routing: %d/%d nets routed, %d vias, %.1f mm of track, %.1f s" % (rep["routed"], rep["total"], rep["vias"], rep["length"], rep["seconds"]))
    if rep["failed"]:
        _say("NOT ROUTED: " + ", ".join(rep["failed"]))
    if rep["pour_via_failed"]:
        _say("ground pads without a via: " + ", ".join(rep["pour_via_failed"]))
    return 0 if not rep["failed"] and not rep["pour_via_failed"] else 2


def cmd_drc(a):
    from . import drc
    b = pcbmod.load(a.board)
    found = drc.run(b)
    _say(drc.format_findings(found))
    if a.json:
        with open(a.json, "w") as f:
            json.dump(found, f, indent=1)
    return 1 if drc.summary(found)[0] else 0


def _zip_gerbers(files, out_dir, name):
    """One zip of the Gerber and drill files, the form fabs ask for; re-opened and compared byte for byte."""
    import zipfile
    zp = os.path.join(out_dir, "%s-gerbers.zip" % name)
    kinds = [k for k in ("copper_top", "copper_bottom", "mask_top", "mask_bottom", "silk_top", "outline", "drill_pth", "drill_npth") if k in files]
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for k in kinds:
            z.write(files[k], os.path.basename(files[k]))
    files["gerber_zip"] = zp
    bad = []
    with zipfile.ZipFile(zp) as z:
        names = set(z.namelist())
        for k in kinds:
            n = os.path.basename(files[k])
            with open(files[k], "rb") as f:
                if n not in names or z.read(n) != f.read():
                    bad.append(n)
    return {"check": "gerber zip matches the files", "ok": not bad and len(names) == len(kinds),
            "detail": ("%d files, identical to the ones on disk" % len(kinds)) if not bad else "differs: " + ", ".join(bad)}


def _export(b, out_dir, name, kicad=True):
    from . import export, kicadpcb, preview, verify
    files, warns = export.export_all(b, out_dir, name=name)
    res = verify.verify(b, files)
    res.append(_zip_gerbers(files, out_dir, name))
    pv = []
    for side in ("top", "bottom"):
        p = os.path.join(out_dir, "%s-%s.png" % (name, side))
        preview.render(b, p, side, dpi=150)
        pv.append(p)
    if kicad:
        kp = os.path.join(out_dir, "%s.kicad_pcb" % name)
        kicadpcb.export(b, kp)
        res += kicadpcb.verify(b, kp)
        files["kicad_pcb"] = kp
    b.save(os.path.join(out_dir, "board.json"))
    files["board_json"] = os.path.join(out_dir, "board.json")
    return files, warns, res, pv


def cmd_export(a):
    from . import drc, verify
    b = pcbmod.load(a.board)
    found = drc.run(b)
    e, w = drc.summary(found)
    if e and not a.force:
        _say(drc.format_findings(found))
        _say("not exporting: the board has %d DRC error(s). Fix them, or use --force to export anyway." % e)
        return 1
    name = a.name or b.d.get("name", "board")
    files, warns, res, pv = _export(b, a.out, name, kicad=not a.no_kicad)
    _say(verify.format_results(res))
    for wmsg in warns:
        _say("WARNING: " + wmsg)
    _say("files in %s: %s" % (a.out, ", ".join(sorted(os.path.basename(p) for p in list(files.values()) + pv))))
    return 0 if all(r["ok"] for r in res) else 1


def cmd_preview(a):
    from . import preview
    b = pcbmod.load(a.board)
    preview.render(b, a.out, a.side, dpi=a.dpi)
    _say("wrote " + a.out)
    return 0


def _place_and_route(a, nl, w, h, name, customs, grid):
    """Try up to --placements different placements at this routing grid; returns (best, last placement report)."""
    from . import drc, place, route
    best, prep = None, None
    for attempt, seed in enumerate(range(a.seed, a.seed + a.placements)):
        b = pcbmod.new_board(nl, w, h, corner_r=a.corner_r, holes=[_hole(x) for x in (a.hole or [])], rules=a.rules,
                             rule_overrides=_overrides(a.set), pour=not a.no_pour, name=name)
        b.d["custom_footprints"].update(customs)
        _hints(b, a)
        _say("placement attempt %d (seed %d, routing grid %g mm)" % (attempt + 1, seed, grid))
        prep = place.place(b, restarts=a.restarts, seed=seed, iters_per_part=a.iters, log=lambda s: None)
        if attempt == 0 and grid == a.grid:
            for wmsg in prep["warnings"]:
                _say("  WARNING: " + wmsg)
        if not prep["legal"]:
            _say("  no legal placement with this seed")
            continue
        rrep = route.route(b, grid=grid, attempts=a.attempts, seed=seed, log=lambda s: None)
        found = drc.run(b)
        e, wn = drc.summary(found)
        _say("  routed %d/%d nets, %d vias, %.1f mm, DRC %d error(s) %d warning(s)" % (rrep["routed"], rrep["total"], rrep["vias"], rrep["length"], e, wn))
        score = (len(rrep["failed"]) + len(rrep["pour_via_failed"]) + e, rrep["length"])
        if best is None or score < best[0]:
            best = (score, b, prep, rrep, found)
        if score[0] == 0:
            break
    return best, prep


def cmd_auto(a):
    from . import drc, verify
    t0 = time.time()
    nl = nlmod.load(a.netlist)
    w, h = _size(a.size)
    os.makedirs(a.out, exist_ok=True)
    name = a.name or nl.get("name", "board")
    customs = _customs(a.footprints)
    probe = pcbmod.new_board(nl, w, h, name=name)
    probe.d["custom_footprints"].update(customs)
    miss = _missing(probe)
    if miss:
        _report_missing(miss)
        return 2
    for line in _origin_lines(probe):
        _say(line)
    best, prep = _place_and_route(a, nl, w, h, name, customs, a.grid)
    if best is not None and best[0][0] > 0 and a.grid > 0.05:
        fine = max(0.05, a.grid / 2.0)
        _say("not fully routed at %g mm: retrying with a finer routing grid of %g mm (fine-pitch parts need it; slower)" % (a.grid, fine))
        best2, prep2 = _place_and_route(a, nl, w, h, name, customs, fine)
        if best2 is not None and (best is None or best2[0] < best[0]):
            best, prep = best2, prep2
    if best is None:
        import math
        util = prep["utilisation_pct"]
        f = math.sqrt(max(util, 1.0) / 33.0)
        locked = [m for m in prep["warnings"] if m.startswith("locked")]
        if locked:
            _say("FAILED: " + "; ".join(locked) + ". Change the --lock position (or the --hole positions) and run again.")
            return 2
        _say("FAILED: no legal placement found: the parts' courtyards cover %.0f%% of a %.0f x %.0f mm board. Try about %.0f x %.0f mm (courtyards at ~33%%), "
             "or --rules tight, or fewer / smaller parts." % (util, w, h, math.ceil(w * f), math.ceil(h * f)))
        return 2
    _, b, prep, rrep, found = best
    _say("")
    _say(drc.format_findings(found))
    e, _ = drc.summary(found)
    if e and not a.force:
        b.save(os.path.join(a.out, "board.json"))
        _say("")
        _say("The board still has %d DRC error(s), so no fabrication files were written. board.json was saved; enlarge the board, loosen rules, "
             "or edit and re-run `forge.py pcb route/drc`. Use --force to export anyway." % e)
        return 1
    files, warns, res, pv = _export(b, a.out, name, kicad=not a.no_kicad)
    _say("")
    _say(verify.format_results(res))
    for wmsg in warns:
        _say("WARNING: " + wmsg)
    _say("")
    _say("DONE in %.0f s: %.0f x %.0f mm, %d parts, %d vias, %.0f mm of track. Files in %s:" % (
        time.time() - t0, w, h, len(b.refs()), rrep["vias"], rrep["length"], a.out))
    for p in sorted(list(files.values()) + pv):
        _say("  " + os.path.basename(p))
    return 0 if all(r["ok"] for r in res) and not e else 1


def main(argv):
    ap = argparse.ArgumentParser(prog="forge pcb", description="PCB: place, route, check, export")
    sub = ap.add_subparsers(dest="sub", required=True)

    def common_board(s):
        s.add_argument("--corner-r", type=float, default=1.0, help="board corner radius (mm)")
        s.add_argument("--hole", action="append", help="mounting hole x,y,drill[,keepout_diameter] (mm); repeat for each hole")
        s.add_argument("--rules", default="default", choices=sorted(pcbmod.RULES), help="design-rule preset")
        s.add_argument("--set", nargs="*", metavar="rule=value", help="override rules, e.g. clearance=0.15 track=0.2")
        s.add_argument("--no-pour", action="store_true", help="no ground pour")
        s.add_argument("--name")
        s.add_argument("--footprints", metavar="FILE.json", help="land patterns for packages that are not built in (see references/pcb.md)")

    s = sub.add_parser("init", help="make board.json from a netlist.json")
    s.add_argument("netlist")
    s.add_argument("--size", required=True, help="WxH in mm, e.g. 40x30")
    s.add_argument("--out", required=True)
    common_board(s)
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("place", help="automatic placement (simulated annealing)")
    s.add_argument("board")
    s.add_argument("--out")
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--restarts", type=int, default=3)
    s.add_argument("--iters", type=int, default=3000, help="annealing steps per movable part per restart")
    s.add_argument("--lock", action="append", metavar="REF=x,y,rot", help="fix a part at a position (rot in degrees)")
    s.add_argument("--edge", action="append", metavar="REF=side", help="pull a part to left|right|top|bottom|any edge")
    s.set_defaults(fn=cmd_place)

    s = sub.add_parser("route", help="automatic routing (2 layers, vias, ground pour)")
    s.add_argument("board")
    s.add_argument("--out")
    s.add_argument("--grid", type=float, default=0.1)
    s.add_argument("--attempts", type=int, default=6)
    s.add_argument("--seed", type=int, default=1)
    s.set_defaults(fn=cmd_route)

    s = sub.add_parser("drc", help="design-rule check")
    s.add_argument("board")
    s.add_argument("--json")
    s.set_defaults(fn=cmd_drc)

    s = sub.add_parser("export", help="Gerbers, drills, pick-and-place, KiCad board, pictures (verified by re-reading)")
    s.add_argument("board")
    s.add_argument("--out", required=True)
    s.add_argument("--name")
    s.add_argument("--force", action="store_true")
    s.add_argument("--no-kicad", action="store_true")
    s.set_defaults(fn=cmd_export)

    s = sub.add_parser("preview", help="picture of the board")
    s.add_argument("board")
    s.add_argument("--out", required=True)
    s.add_argument("--side", default="top", choices=["top", "bottom"])
    s.add_argument("--dpi", type=int, default=150)
    s.set_defaults(fn=cmd_preview)

    s = sub.add_parser("footprints", help="list built-in land patterns (--library: the KiCad ones), or the footprint verification list for a netlist")
    s.add_argument("netlist", nargs="?")
    s.add_argument("--footprints", metavar="FILE.json")
    s.add_argument("--library", action="store_true", help="list the bundled KiCad library footprints")
    s.add_argument("--grep", metavar="TEXT", help="with --library: only names containing TEXT (e.g. QFN, JST, 0603)")
    s.add_argument("--out", help="write the verification list as csv")
    s.add_argument("--sheet", metavar="FILE.html", help="printable review sheet: each package's pads drawn to scale with measured dimensions and blank datasheet boxes to tick")
    s.add_argument("--svg-dir", metavar="DIR", help="one SVG drawing per package (the sheet's drawings)")
    s.add_argument("--json", metavar="FILE.json", help="the measured dimensions of each package")
    s.set_defaults(fn=cmd_footprints)

    s = sub.add_parser("auto", help="netlist -> placed, routed, checked, exported board in one go")
    s.add_argument("netlist")
    s.add_argument("--size", required=True)
    s.add_argument("--out", required=True, help="output directory")
    common_board(s)
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--placements", type=int, default=3, help="how many different placements to try if routing fails")
    s.add_argument("--restarts", type=int, default=3)
    s.add_argument("--iters", type=int, default=3000)
    s.add_argument("--grid", type=float, default=0.1)
    s.add_argument("--attempts", type=int, default=6)
    s.add_argument("--lock", action="append", metavar="REF=x,y,rot")
    s.add_argument("--edge", action="append", metavar="REF=side")
    s.add_argument("--force", action="store_true", help="export even if DRC reports errors")
    s.add_argument("--no-kicad", action="store_true")
    s.set_defaults(fn=cmd_auto)

    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except KeyError as e:
        print("error: %s" % (e.args[0] if e.args else e), file=sys.stderr)
        return 2
