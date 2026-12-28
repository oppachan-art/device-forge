"""Command line front-end:  python3 scripts/forge.py <command> ..."""
import argparse
import json
from importlib import import_module
import os
import sys


def key_values(items):
    """--set k=v ... as a dict; a value is read as JSON when it can be, else kept as text."""
    p = {}
    for kv in items or []:
        k, separator, v = kv.partition("=")
        if not separator or not k:
            raise ValueError("--set must look like t=4, got %r" % kv)
        try:
            p[k] = json.loads(v)
        except ValueError:
            p[k] = v
    return p


def _params(args):
    p = {}
    if args.params:
        with open(args.params) as f:
            p.update(json.load(f))
    p.update(key_values(args.set))
    return p


def main(argv=None):
    """Run one command. A bad input ends in one line and exit status 2; DEVICE_FORGE_DEBUG=1 shows the traceback instead."""
    try:
        return _run(argv)
    except ModuleNotFoundError as error:
        if os.environ.get("DEVICE_FORGE_DEBUG") or (error.name or "").startswith("forgelib"):
            raise
        print("error: %s is not installed for this Python. Run the command through scripts/setup_runtime.py instead of "
              "scripts/forge.py: it sets up the tools and uses them" % error.name, file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        if os.environ.get("DEVICE_FORGE_DEBUG"):
            raise
        text = "missing key %s" % error if isinstance(error, KeyError) and " " not in str(error) else (
            error.args[0] if isinstance(error, KeyError) else error)
        print("error: %s" % text, file=sys.stderr)
        return 2


def _run(argv=None):
    ap = argparse.ArgumentParser(
        prog="forge", description="Build, simulate and document a hardware design.",
        epilog="For the model, schematic and PDF walkthrough, see examples/sensor_arm and the README.",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("doctor", help="check (and with --install, set up) the toolchain")
    s.add_argument("--install", action="store_true")
    s.add_argument("--json", action="store_true")

    sub.add_parser("selftest", help="validate CAD -> mesh -> FEM against closed-form solutions")

    s = sub.add_parser("eval", help="build a design.py, run its simulation cases, print metrics")
    s.add_argument("design")
    s.add_argument("--params", help="JSON file of parameter overrides")
    s.add_argument("--set", nargs="*", metavar="k=v", help="parameter overrides, e.g. --set t=4 fillet=6")
    s.add_argument("--out", help="output directory (STEP/STL, result.json, pictures)")
    s.add_argument("--render", action="store_true", help="write stress / deformation / temperature / mode PNGs")
    s.add_argument("--h-scale", type=float, default=1.0, help="mesh size multiplier (<1 finer, >1 coarser)")
    s.add_argument("--only", nargs="*", help="run only these case names")
    s.add_argument("--max-tets", type=int, default=12000, help="automatic mesh sizing target (default 12000)")
    s.add_argument("--tet-limit", type=int, help="reject a mesh over this many tetrahedra before FEM assembly")

    s = sub.add_parser("report", help="publish a self-contained 3D HTML review and a print PDF")
    s.add_argument("run", help="final eval --render output directory")
    s.add_argument("--title", required=True)
    s.add_argument("--notes", action="append", required=True, help="Markdown research or report, repeat in reading order")
    s.add_argument("--netlist", help="Device Forge netlist JSON for the electrical schematic")
    s.add_argument("--spice", action="append", default=[], help="saved spice --json measurements, repeat per stage")
    s.add_argument("--image", action="append", default=[], help="extra plots or board previews as PNG")
    s.add_argument("--out", required=True, help="destination for report.html and report.pdf")

    s = sub.add_parser("optimize", help="surrogate-assisted sizing loop (config: see assets/opt_template.json)")
    s.add_argument("design")
    s.add_argument("--config", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--jobs", type=int, help="parallel evaluations (default from config, else 2)")

    sub.add_parser("flow", help="flow through a shape with OpenFOAM: pressure drop, flow split, velocity picture")
    sub.add_parser("calc", help="electronics hand calculations: led divider i2c ldo trace battery rc decoupling")

    s = sub.add_parser("erc", help="electrical rule check of a netlist.json")
    s.add_argument("netlist")
    s.add_argument("--json", help="also write findings to this file")

    s = sub.add_parser("bom", help="write a BOM csv from a netlist.json")
    s.add_argument("netlist")
    s.add_argument("--out", required=True)

    s = sub.add_parser("power", help="power budget and battery life from a power.json")
    s.add_argument("config")
    s.add_argument("--json", help="also write results to this file")

    sub.add_parser("spice", help="run an ngspice batch deck and print its .meas results")

    s = sub.add_parser("kicad-net", help="export a KiCad netlist (.net) with real KiCad footprint ids")
    s.add_argument("netlist")
    s.add_argument("--out", required=True)

    s = sub.add_parser("printcheck", help="FDM print check of an STL / STEP / design.py: bed fit, overhang per orientation, thin walls, bridges")
    s.add_argument("part")
    s.add_argument("--set", nargs="*", metavar="k=v", help="design.py parameter overrides")
    s.add_argument("--bed", help="bed size XxYxZ in mm (default 220x220x250)")
    s.add_argument("--nozzle", type=float, help="nozzle diameter in mm (default 0.4)")
    s.add_argument("--layer", type=float, help="layer height in mm (default 0.2)")
    s.add_argument("--overhang", type=float, help="steepest overhang printed without support, degrees from vertical (default 45)")
    s.add_argument("--bridge", type=float, help="longest flat bridge printed without support, mm (default 10)")
    s.add_argument("--out", help="write the full result as json")

    sub.add_parser("pcb", help="PCB: init place route drc export preview auto (see references/pcb.md)")

    sub.add_parser("learn", help="study new open designs, keep lessons from your own projects (see references/learning.md)")

    sub.add_parser("fatigue", help="fatigue check of a repeating stress: endurance strength, Goodman safety factor, finite life")

    sub.add_parser("kicad-check", help="check a generated board with KiCad itself: its DRC after refilling the pour, and the footprint pads against KiCad's library")
    sub.add_parser("validate", help="compare measurements of a built prototype with the predictions in result.json (--result, --measured)")

    sub.add_parser("site", help="interactive project page from a site.json: animated 3D joints, calculators, Campbell diagram, flight sim, build kit, report (references/interactive-site.md)")

    sub.add_parser("limits", help="which limits of the toolchain a design touches: --result result.json --netlist netlist.json --text brief")

    argv = sys.argv[1:] if argv is None else argv
    # These tools own their parsers, including help and options before positional arguments.
    delegated = {"calc": "calc", "fatigue": "fatigue", "flow": "cfd", "learn": "learn", "kicad-check": "kicadcheck", "limits": "limits", "site": "site", "pcb": "pcbcli", "spice": "spice", "validate": "validate"}
    if argv and argv[0] in delegated:
        tool = import_module("." + delegated[argv[0]], __package__)
        return tool.main(argv[1:])
    args = ap.parse_args(argv)

    if args.cmd == "doctor":
        from . import doctor
        cap = doctor.run(install=args.install, as_json=args.json)
        return 0 if cap["fem"] and cap["cad"] else 1
    if args.cmd == "selftest":
        from . import selftest
        return 0 if selftest.run() else 1
    if args.cmd == "eval":
        from . import evaluate
        res = evaluate.evaluate(args.design, _params(args), out_dir=args.out, h_scale=args.h_scale,
                                keep_fields=args.render, only=args.only, max_tets=args.max_tets, tet_limit=args.tet_limit)
        if args.render and res["ok"] and args.out:
            from . import render
            render.render_result(res, args.out)
        print(evaluate.summarize(res))
        if args.out:
            print("files: " + ", ".join(sorted(os.path.basename(v) for v in res.get("files", {}).values())))
            print("details: %s" % os.path.join(args.out, "result.json"))
        return 0 if res["ok"] else 2
    if args.cmd == "report":
        from . import report
        try:
            report.generate(args)
        except (OSError, ValueError, RuntimeError, KeyError) as error:
            print(f"Report failed: {error}", file=sys.stderr)
            return 2
        return 0
    if args.cmd == "optimize":
        from . import optimize
        with open(args.config) as f:
            cfg = json.load(f)
        if args.jobs:
            cfg.setdefault("budget", {})["jobs"] = args.jobs
        from . import cad
        design = os.path.abspath(args.design)
        optimize.check_config(cfg, cad.default_params(cad.load_design(design)))
        best, rows, sens = optimize.optimize(design, cfg, args.out)
        print("\n=== best design ===")
        print("params:", json.dumps(best["params"]))
        print("search-fidelity metrics:", json.dumps({k: round(v, 4) if isinstance(v, float) else v for k, v in best["metrics_search_fidelity"].items()}))
        if best.get("metrics_full_fidelity"):
            print("full-fidelity metrics: ", json.dumps({k: round(v, 4) if isinstance(v, float) else v for k, v in best["metrics_full_fidelity"].items()}))
        for c in best.get("constraint_check", []):
            print("  %-28s %s (limit %s) %s" % (c["metric"], "%.4g" % c["value"] if c["value"] is not None else "n/a", c["limit"],
                                                "ok" if c["violation"] <= 1e-9 else "VIOLATED"))
        print("meets all constraints at full fidelity:", best["feasible_full_fidelity"])
        for k, v in list(sens.items())[:6]:
            print("sensitivity %-28s " % k + ", ".join("%s^%.2f" % (n, e) for n, e in v.items() if n != "r2") + "  (R2 %.2f)" % v["r2"])
        print("files in %s: best.json history.csv sensitivity.json convergence.png best/" % args.out)
        return 0 if best["feasible_full_fidelity"] else 3
    if args.cmd == "erc":
        from . import erc, netlist
        found = erc.run(netlist.load(args.netlist))
        print(erc.format_findings(found))
        if args.json:
            with open(args.json, "w") as f:
                json.dump(found, f, indent=1)
        return 1 if any(x["severity"] == "ERROR" for x in found) else 0
    if args.cmd == "bom":
        from . import bom, netlist
        rows = bom.build(netlist.load(args.netlist))
        bom.write_csv(rows, args.out)
        print("wrote %s: %s" % (args.out, bom.summary(rows)))
        return 0
    if args.cmd == "power":
        from . import power
        res = power.run(power.load(args.config))
        print(power.format_report(res))
        if args.json:
            with open(args.json, "w") as f:
                json.dump(res, f, indent=1, default=float)
        return 0
    if args.cmd == "printcheck":
        from . import printcheck
        return printcheck.main(args)
    if args.cmd == "kicad-net":
        from . import netlist
        print("wrote", netlist.export_kicad_net(netlist.load(args.netlist), args.out))
        return 0
    return 1
