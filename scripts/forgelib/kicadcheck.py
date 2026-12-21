"""KiCad's own check of a generated board: its design-rule check, with the copper pour refilled by KiCad first, and a
comparison of every footprint's pads with the copy in KiCad's footprint library.

The built-in DRC, the exporter and the router are this toolchain's own work, so a board that passes them has only been
checked by the code that made it. KiCad is an independent implementation: `forge.py kicad-check board.kicad_pcb` hands
the board to `kicad-cli pcb drc` and reports what KiCad found.

KiCad 8 or newer is needed (9.0.8 was tested). It is found on PATH, or in a private chroot built by
scripts/tools/install_kicad.sh (DEVICE_FORGE_KICAD_ROOT or --root names another folder). KiCad is GPL-3.0 and is run as
a separate program; none of it is part of this repository.
"""
import argparse
import collections
import contextlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

DEFAULT_ROOT = "/opt/kicad-chroot"
HELPER = Path(__file__).resolve().parents[1] / "tools" / "kicad_pcbnew.py"
FOOTPRINT_DIRS = ("/usr/share/kicad/footprints", "/usr/local/share/kicad/footprints",
                  "/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints")
TEMPLATE_DIRS = ("/usr/share/kicad/template", "/usr/local/share/kicad/template",
                 "/Applications/KiCad/KiCad.app/Contents/SharedSupport/template")
INSTALL_HINT = ("Run `sudo bash scripts/tools/install_kicad.sh` (Ubuntu or Debian, about 1.5 GB, builds a private KiCad 9 "
                "in /opt/kicad-chroot), or install KiCad 8 or newer so that `kicad-cli` is on PATH.")
KICAD_EXIT = {1: "bad command line", 2: "unknown error", 3: "the board file could not be read",
              4: "the output file conflicts with the input", 5: "violations found", 7: "unknown file format"}
WARNING_NOTES = {
    "silk_overlap": "silkscreen text overlaps other text: cosmetic",
    "silk_over_copper": "silkscreen is clipped by the solder mask: cosmetic",
    "silk_edge_clearance": "silkscreen is clipped by the board edge: cosmetic",
    "lib_footprint_mismatch": "the board's copy of a footprint differs from KiCad's library copy (the exporter draws no "
                              "silkscreen, fab or courtyard outlines and uses plain rectangles); pad geometry is compared below",
    "lib_footprint_issues": "KiCad could not compare a footprint with its library (library or footprint not found)",
    "via_dangling": "a via touches copper on one layer only",
}


class KiCadMissing(RuntimeError):
    """KiCad 8 or newer cannot be found; the message says what to do."""


class CheckFailed(RuntimeError):
    """KiCad was found but the check could not be completed."""


# ---------------------------------------------------------------- reading KiCad's report

def parse_drc(report):
    """KiCad's json DRC report as counts and lists. A board is ok when KiCad found no error and no missing connection."""
    if not isinstance(report, dict) or "violations" not in report or "unconnected_items" not in report:
        raise ValueError("not a KiCad DRC report: the keys violations and unconnected_items are missing")

    def entry(found):
        items = found.get("items", [])
        pos = items[0].get("pos") if items else None
        return {"type": found.get("type", ""), "message": found.get("description", ""), "severity": found.get("severity"),
                "items": [i.get("description", "") for i in items],
                "at": (pos["x"], pos["y"]) if pos else None}

    errors, unconnected, warnings = [], [], []
    for found in report["violations"]:
        severity = found.get("severity")
        if severity == "error":
            errors.append(entry(found))
        elif severity == "warning":
            warnings.append(entry(found))
    for found in report["unconnected_items"]:
        severity = found.get("severity", "error")
        if severity == "error":
            unconnected.append(entry(found))
        elif severity == "warning":
            warnings.append(entry(found))
    return {"kicad_version": report.get("kicad_version"), "ok": not errors and not unconnected,
            "n_errors": len(errors), "n_unconnected": len(unconnected), "n_warnings": len(warnings),
            "errors": errors, "unconnected": unconnected, "warnings": warnings,
            "warnings_by_type": dict(collections.Counter(w["type"] for w in warnings))}


# ---------------------------------------------------------------- footprint pads against KiCad's library copy

def _shape_class(pad):
    shape = pad["shape"]
    if shape in ("rect", "roundrect", "chamfered"):
        return "rect"
    if shape == "circle" or (shape == "oval" and abs(pad["w"] - pad["h"]) < 1e-6):
        return "round"
    return shape


def compare_pads(board_pads, library_pads, tolerance=0.1):
    """The pads of one footprint on the board against its copy in KiCad's library (both as dicts in the footprint's own
    frame, mm). Positions, sizes and drills must agree within `tolerance`; a rectangle and a rounded rectangle, and an oval
    with equal sides and a circle, are the same copper. With no library copy the status is "not in library"."""
    if library_pads is None:
        return {"status": "not in library", "differences": [], "max_size_diff_mm": None, "max_position_diff_mm": None}
    differences, sizes, moves = [], [], []
    if len(board_pads) != len(library_pads):
        differences.append({"kind": "pad count", "pad": None, "amount_mm": None,
                            "detail": "%d pads on the board, %d in the library" % (len(board_pads), len(library_pads))})
    groups = collections.defaultdict(lambda: ([], []))
    for pad in board_pads:
        groups[pad["number"]][0].append(pad)
    for pad in library_pads:
        groups[pad["number"]][1].append(pad)
    for number in sorted(groups):
        mine, lib = groups[number]
        if not mine or not lib:
            differences.append({"kind": "pad number", "pad": number, "amount_mm": None,
                                "detail": "pad %r is %s" % (number, "not in the library" if not lib else "missing on the board")})
            continue
        for a, b in zip(sorted(mine, key=lambda p: (p["x"], p["y"])), sorted(lib, key=lambda p: (p["x"], p["y"]))):
            move = math.hypot(a["x"] - b["x"], a["y"] - b["y"])
            size = max(abs(a["w"] - b["w"]), abs(a["h"] - b["h"]))
            drill = abs(a["drill"] - b["drill"])
            moves.append(move)
            sizes.append(size)
            found = []
            if move > tolerance:
                found.append(("position", move, "moved %.3f mm" % move))
            if size > tolerance:
                found.append(("size", size, "%.3f x %.3f mm against %.3f x %.3f mm" % (a["w"], a["h"], b["w"], b["h"])))
            if drill > tolerance:
                found.append(("drill", drill, "drill %.3f mm against %.3f mm" % (a["drill"], b["drill"])))
            if _shape_class(a) != _shape_class(b):
                found.append(("shape", None, "%s against %s" % (a["shape"], b["shape"])))
            if set(a["layers"]) != set(b["layers"]):
                found.append(("layers", None, "copper, mask or paste layers differ"))
            for kind, amount, detail in found:
                differences.append({"kind": kind, "pad": number, "amount_mm": amount, "detail": detail})
    return {"status": "check" if differences else "match", "differences": differences,
            "max_size_diff_mm": max(sizes) if sizes else 0.0, "max_position_diff_mm": max(moves) if moves else 0.0}


# ---------------------------------------------------------------- finding and running KiCad

class KiCad:
    """One way of running KiCad's tools: inside a chroot, or directly."""

    def __init__(self, mode, root=None, exe=None):
        self.mode, self.root, self.exe = mode, root, exe

    def prefix(self):
        if self.mode != "chroot":
            return []
        return ([] if hasattr(os, "geteuid") and os.geteuid() == 0 else ["sudo", "-n"]) + ["chroot", str(self.root)]

    def run(self, argv, timeout=300):
        argv = list(argv)
        if self.mode == "native" and argv[0] == "kicad-cli":
            argv[0] = self.exe
        try:
            return subprocess.run(self.prefix() + argv, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise CheckFailed("%s did not finish within %d s" % (argv[0], timeout)) from None
        except OSError as error:
            raise CheckFailed("could not run %s: %s" % (argv[0], error)) from None

    def version(self):
        done = self.run(["kicad-cli", "version"], timeout=60)
        return done.stdout.strip().splitlines()[0] if done.returncode == 0 and done.stdout.strip() else "unknown"

    @contextlib.contextmanager
    def workdir(self):
        """A scratch folder that KiCad can see: (path here, path as KiCad sees it). Removed afterwards."""
        if self.mode == "chroot":
            name = "forge-%s" % uuid.uuid4().hex[:10]
            host = Path(self.root) / "work" / name
            try:
                host.mkdir(parents=True)
            except PermissionError:
                raise CheckFailed("cannot write into %s: a chroot needs root, run with sudo" % self.root) from None
            inner = "/work/" + name
        else:
            host = Path(tempfile.mkdtemp(prefix="forge-kicad-"))
            inner = str(host)
        try:
            yield host, inner
        finally:
            shutil.rmtree(host, ignore_errors=True)

    def share(self, *relative):
        """First existing folder of KiCad's shared files (footprints, template), as (path here, path as KiCad sees it)."""
        candidates = FOOTPRINT_DIRS if relative == ("footprints",) else TEMPLATE_DIRS
        for candidate in candidates:
            host = Path(self.root) / candidate.lstrip("/") if self.mode == "chroot" else Path(candidate)
            if host.is_dir():
                return host, candidate
        return None, None


def _chroot_has_kicad(root):
    return os.access(os.path.join(str(root), "usr", "bin", "kicad-cli"), os.X_OK)


def _drc_works(exe):
    try:
        done = subprocess.run([exe, "pcb", "drc", "--help"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0 and "drc" in (done.stdout + done.stderr).lower()


def find_kicad(root=None, path=None, env=None):
    """A KiCad that can run `pcb drc`: the chroot named by `root` or DEVICE_FORGE_KICAD_ROOT (when one is named, no
    other is tried), else kicad-cli on PATH, else the chroot in DEFAULT_ROOT. Raises KiCadMissing with the way to install."""
    env = os.environ if env is None else env
    named = root or env.get("DEVICE_FORGE_KICAD_ROOT")
    if named:
        if _chroot_has_kicad(named):
            return KiCad("chroot", root=str(named))
        raise KiCadMissing("There is no kicad-cli in %s. %s" % (named, INSTALL_HINT))
    exe = shutil.which("kicad-cli", path=path)
    if exe and _drc_works(exe):
        return KiCad("native", exe=exe)
    if _chroot_has_kicad(DEFAULT_ROOT):
        return KiCad("chroot", root=DEFAULT_ROOT)
    why = " (the kicad-cli on PATH, %s, has no `pcb drc`: KiCad 7 or older)" % exe if exe else ""
    raise KiCadMissing("KiCad 8 or newer is needed for this check and was not found%s. %s" % (why, INSTALL_HINT))


def available():
    try:
        find_kicad()
    except KiCadMissing:
        return False
    return True


# ---------------------------------------------------------------- the check

def _builtin(board_file):
    """The toolchain's own DRC for the same board, when its board.json is next to the .kicad_pcb."""
    source = Path(board_file).with_name("board.json")
    if not source.is_file():
        return None
    try:
        from . import drc, pcb
        found = drc.run(pcb.load(str(source)))
        errors, warnings = drc.summary(found)
        return {"errors": errors, "warnings": warnings, "source": source.name}
    except Exception as error:   # the comparison is a courtesy: never let it hide KiCad's result
        return {"error": "%s: %s" % (type(error).__name__, error), "source": source.name}


def check(board_file, root=None, tolerance=0.1, kicad=None):
    """Run KiCad's DRC and the footprint comparison on one .kicad_pcb. Returns the result as a dict (see format_result)."""
    board_file = Path(board_file)
    kicad = kicad or find_kicad(root=root)
    with kicad.workdir() as (host, inner):
        shutil.copyfile(board_file, host / "board.kicad_pcb")
        shutil.copyfile(HELPER, host / "kicad_pcbnew.py")
        # kicad-cli does not create the footprint library table; without it every footprint looks unlinked
        template, _ = kicad.share("template")
        if template and (template / "fp-lib-table").is_file():
            shutil.copyfile(template / "fp-lib-table", host / "fp-lib-table")
        _, footprint_dir = kicad.share("footprints")
        done = kicad.run(["python3", inner + "/kicad_pcbnew.py", inner + "/board.kicad_pcb", inner + "/filled.kicad_pcb",
                          inner + "/info.json", footprint_dir or "-"])
        info_file = host / "info.json"
        if done.returncode != 0 or not info_file.is_file():
            raise CheckFailed("KiCad's Python module (pcbnew) could not refill the copper pour: %s"
                              % ((done.stderr or done.stdout).strip().splitlines() or ["no output"])[-1])
        info = json.loads(info_file.read_text(encoding="utf-8"))
        if info.get("error"):
            raise CheckFailed("KiCad could not open the board: " + info["error"])
        done = kicad.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all", "--units", "mm",
                          "--all-track-errors", "-o", inner + "/drc.json", inner + "/filled.kicad_pcb"])
        report_file = host / "drc.json"
        if done.returncode != 0 or not report_file.is_file():
            raise CheckFailed("kicad-cli pcb drc failed (exit %d, %s): %s" % (
                done.returncode, KICAD_EXIT.get(done.returncode, "see its message"),
                ((done.stderr or done.stdout).strip().splitlines() or ["no output"])[-1]))
        drc = parse_drc(json.loads(report_file.read_text(encoding="utf-8")))
    grouped = collections.OrderedDict()
    for fp in info["footprints"]:
        found = compare_pads(fp["pads"], fp["lib_pads"], tolerance)
        key = (fp["library"], fp["name"])
        item = grouped.setdefault(key, {"name": fp["name"], "library": fp["library"], "refs": [], "status": found["status"],
                                        "differences": found["differences"], "max_size_diff_mm": found["max_size_diff_mm"]})
        item["refs"].append(fp["ref"])
        if found["status"] == "check" and item["status"] != "check":
            item.update(status="check", differences=found["differences"])
        if found["max_size_diff_mm"] is not None:
            item["max_size_diff_mm"] = max(item["max_size_diff_mm"] or 0.0, found["max_size_diff_mm"])
    footprints = list(grouped.values())
    problems = []
    if drc["n_errors"]:
        problems.append("%d design-rule error%s" % (drc["n_errors"], "" if drc["n_errors"] == 1 else "s"))
    if drc["n_unconnected"]:
        problems.append("%d missing connection%s" % (drc["n_unconnected"], "" if drc["n_unconnected"] == 1 else "s"))
    checks = [f["name"] for f in footprints if f["status"] == "check"]
    if checks:
        problems.append("footprint pads differ from KiCad's library: " + ", ".join(checks))
    return {"board": str(board_file), "kicad_version": kicad.version() if drc["kicad_version"] is None else drc["kicad_version"],
            "tolerance_mm": tolerance, "zones": info["zones"], "drc": drc, "footprints": footprints,
            "builtin": _builtin(board_file), "problems": problems, "ok": not problems}


# ---------------------------------------------------------------- text

def _at(point):
    return "at (%.2f, %.2f) mm" % point if point else ""


def format_result(result):
    drc = result["drc"]
    zones = "; ".join("%s pour on %s refilled by KiCad (%.0f mm2)" % (z["net"], z["layer"], z["area_mm2"] or 0.0)
                      for z in result["zones"]) or "no copper pour"
    lines = ["KiCad %s checked %s (%s)" % (result["kicad_version"], os.path.basename(result["board"]), zones),
             "DRC: errors %d, missing connections %d, warnings %d" % (drc["n_errors"], drc["n_unconnected"], drc["n_warnings"])]
    for found in drc["errors"]:
        lines.append("  ERROR %s %s: %s | %s" % (found["type"], _at(found["at"]), found["message"], "; ".join(found["items"])))
    for found in drc["unconnected"]:
        lines.append("  MISSING CONNECTION %s: %s" % (_at(found["at"]), "; ".join(found["items"])))
    for kind, count in sorted(drc["warnings_by_type"].items(), key=lambda kv: -kv[1]):
        lines.append("  warning %s x%d: %s" % (kind, count, WARNING_NOTES.get(kind, "see KiCad's documentation")))
    built = result["builtin"]
    if built and "error" in built:
        lines.append("built-in DRC: could not be run (%s)" % built["error"])
    elif built:
        word = "clean" if not (built["errors"] or built["warnings"]) else "%d errors, %d warnings" % (built["errors"], built["warnings"])
        lines.append("built-in DRC: %s (%d errors, %d warnings)" % (word, built["errors"], built["warnings"])
                     if word == "clean" else "built-in DRC: %s" % word)
    if result["footprints"]:
        lines.append("Footprints against KiCad's library (pad positions, sizes and drills, within %.2f mm):" % result["tolerance_mm"])
    for fp in result["footprints"]:
        refs = " ".join(fp["refs"])
        if fp["status"] == "match":
            lines.append("  match         %-34s %s (largest size difference %.3f mm)" % (fp["name"], refs, fp["max_size_diff_mm"] or 0.0))
        elif fp["status"] == "not in library":
            lines.append("  not in library %-33s %s: check its pads against the datasheet" % (fp["name"], refs))
        else:
            lines.append("  CHECK         %-34s %s" % (fp["name"], refs))
            for d in fp["differences"][:4]:
                lines.append("      %s%s: %s" % (d["kind"], "" if d["pad"] is None else " (pad %s)" % d["pad"], d["detail"]))
    if result["ok"]:
        lines.append("RESULT: PASS. KiCad found no error and no missing connection. This checks the copper, the rules and the "
                     "footprints' pad geometry against KiCad; it does not check them against the manufacturer's datasheets.")
    else:
        lines.append("RESULT: FAIL. " + "; ".join(result["problems"]) + ".")
        lines.append('Save it: python3 scripts/forge.py learn lessons add "KiCad found %s that the built-in checks did not" '
                     '--device "<kind of device>"' % result["problems"][0])
    return "\n".join(lines)


def _board_file(argument):
    path = Path(argument)
    if path.is_dir():
        found = sorted(path.glob("*.kicad_pcb"))
        if len(found) != 1:
            raise ValueError("expected one .kicad_pcb in %s, found %d" % (path, len(found)))
        return found[0]
    if not path.is_file():
        raise ValueError("%s does not exist" % path)
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(prog="forge.py kicad-check", description=__doc__.split("\n\n")[0],
                                 epilog="Exit status: 0 KiCad found no error, 1 it found one, 2 the check could not be run.")
    ap.add_argument("board", help="a .kicad_pcb file, or the folder `forge.py pcb auto` wrote")
    ap.add_argument("--root", help="folder of the KiCad chroot (default: DEVICE_FORGE_KICAD_ROOT, kicad-cli on PATH, /opt/kicad-chroot)")
    ap.add_argument("--tolerance", type=float, default=0.1, help="largest accepted pad difference in mm (default 0.1)")
    ap.add_argument("--json", action="store_true", help="print the result as json")
    ap.add_argument("--out", help="also write the result as json to this file")
    args = ap.parse_args(argv)
    try:
        result = check(_board_file(args.board), root=args.root, tolerance=args.tolerance)
    except (ValueError, OSError) as error:
        print("error: %s" % error)
        return 2
    except (KiCadMissing, CheckFailed) as error:
        print("error: %s" % error)
        return 2
    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2) if args.json else format_result(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
