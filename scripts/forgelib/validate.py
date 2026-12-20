"""Measured against predicted: compare numbers measured on a built prototype with what the toolchain predicted.

Until this has been run, no number in a design is "measured": every one is simulated, calculated, from a datasheet or
assumed. Give it the result.json of the evaluation and a file of measurements (json or csv) and it says, per
quantity, whether the model agreed, by how much it was off, and whether it was off on the unsafe side.
"""
import csv
import difflib
import json
import math
import os

DEFAULT_TOLERANCE = 0.15
# Fragments of the last part of a metric name that say which direction is the unsafe one.
HIGHER_IS_WORSE = ("disp", "vm", "stress", "peeq", "t_max", "t_mean", "decel", "force", "penetration", "mass", "power",
                   "current", "heat")
LOWER_IS_WORSE = ("sf_", "factor", "critical_load", "life", "margin", "runtime")


def _worse(metric):
    last = metric.rsplit(".", 1)[-1].lower()
    if any(k in last for k in LOWER_IS_WORSE):
        return "lower"
    if any(k in last for k in HIGHER_IS_WORSE):
        return "higher"
    return None


def _number(value, what):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise ValueError("%s must be a number, got %r" % (what, value)) from None
    if not math.isfinite(value):
        raise ValueError("%s must be a finite number, got %r" % (what, value))
    return float(value)


def compare(predicted, measurements, tolerance=DEFAULT_TOLERANCE):
    """Rows and a verdict. `predicted` maps flat metric names to numbers; each measurement is a dict with
    metric and value, and optionally uncertainty (same units), tolerance (a fraction), worse ("higher" or
    "lower": which direction is unsafe) and note."""
    if not measurements:
        raise ValueError("no measurements to compare")
    tolerance = _number(tolerance, "tolerance")
    rows = []
    for m in measurements:
        name = m.get("metric")
        if name not in predicted:
            close = difflib.get_close_matches(str(name), [str(k) for k in predicted], n=3, cutoff=0.5)
            raise ValueError("metric %r is not in the result%s" % (name, "; closest: " + ", ".join(close) if close else ""))
        pred = predicted[name]
        if isinstance(pred, bool) or not isinstance(pred, (int, float)):
            raise ValueError("metric %r is not a number in the result" % name)
        value = _number(m.get("value"), "the measured value of %s" % name)
        unc = abs(_number(m.get("uncertainty") or 0.0, "the uncertainty of %s" % name))
        tol = _number(m["tolerance"] if m.get("tolerance") not in (None, "") else tolerance, "the tolerance of %s" % name)
        diff = float(pred) - value
        agrees = abs(diff) <= tol * abs(value) + unc
        worse = m.get("worse") or _worse(name)
        optimistic = None if worse is None else bool(pred < value if worse == "higher" else pred > value)
        rows.append({"metric": name, "predicted": float(pred), "measured": value, "uncertainty": unc,
                     "tolerance": tol, "error_pct": diff / value * 100.0 if value != 0 else None,
                     "agrees": agrees, "worse": worse, "optimistic": optimistic, "note": m.get("note") or ""})
    disagree = [r for r in rows if not r["agrees"]]
    worst = max(rows, key=lambda r: abs(r["error_pct"]) if r["error_pct"] is not None else float("inf"))
    optimistic = [r["metric"] for r in disagree if r["optimistic"]]
    if not disagree:
        verdict = ("the model agreed with the measurements on all %d (within %g%% plus the measurement uncertainty). "
                   "That supports it for these quantities in this design, no further." % (len(rows), tolerance * 100))
    else:
        verdict = "the model disagreed with %d of %d measurements: %s." % (
            len(disagree), len(rows), ", ".join(r["metric"] for r in disagree))
        if optimistic:
            verdict += (" On %s it was optimistic: the real part is worse than predicted. Do not rely on the model for "
                        "those until its inputs or mesh are fixed." % ", ".join(optimistic))
    return {"rows": rows, "tolerance": tolerance,
            "summary": {"n": len(rows), "n_agree": len(rows) - len(disagree), "worst_metric": worst["metric"],
                        "worst_error_pct": worst["error_pct"], "optimistic": optimistic, "verdict": verdict}}


def load_measurements(path):
    """A json file ({"measurements": [...]} or a list) or a csv with the columns metric, value and optionally
    uncertainty, tolerance, worse, note."""
    with open(path, encoding="utf-8", newline="") as fh:
        if str(path).lower().endswith(".csv"):
            rows = []
            for rec in csv.DictReader(fh):
                row = {k.strip(): v.strip() for k, v in rec.items() if k and v is not None and v.strip() != ""}
                for key in ("value", "uncertainty", "tolerance"):
                    if key in row:
                        row[key] = _number(row[key], "%s in %s" % (key, os.path.basename(path)))
                rows.append(row)
            return rows
        data = json.load(fh)
    return data["measurements"] if isinstance(data, dict) else data


def _table(out):
    width = max(len(r["metric"]) for r in out["rows"])
    lines = ["%-*s  %12s  %12s  %8s  %s" % (width, "metric", "predicted", "measured", "error", "result")]
    for r in out["rows"]:
        err = "n/a" if r["error_pct"] is None else "%+.1f%%" % r["error_pct"]
        result = "agrees" if r["agrees"] else "DISAGREES" + (" (model optimistic)" if r["optimistic"] else "")
        lines.append("%-*s  %12.4g  %12.4g  %8s  %s" % (width, r["metric"], r["predicted"], r["measured"], err, result))
    return "\n".join(lines)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="forge.py validate", description=__doc__.split("\n\n")[0],
                                 epilog="Exit status: 0 all agree, 1 at least one disagrees, 2 an input is unusable.")
    ap.add_argument("--result", required=True, help="result.json written by `forge.py eval --out`")
    ap.add_argument("--measured", required=True, help="json or csv file of measurements (metric, value, uncertainty, note)")
    ap.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE,
                    help="agreement band as a fraction of the measured value, plus its uncertainty (default 0.15)")
    ap.add_argument("--out", help="where to write validation.json (default: next to result.json, where `report` finds it)")
    ap.add_argument("--json", action="store_true", help="print the comparison as json")
    args = ap.parse_args(argv)
    try:
        with open(args.result, encoding="utf-8") as fh:
            predicted = json.load(fh).get("metrics", {})
        out = compare(predicted, load_measurements(args.measured), args.tolerance)
        target = args.out or os.path.join(os.path.dirname(os.path.abspath(args.result)), "validation.json")
        with open(target, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=2)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print("error: %s" % error)
        return 2
    s = out["summary"]
    if args.json:
        print(json.dumps(out, indent=2))
    else:
        print(_table(out))
        print("\n%d of %d agree: %s" % (s["n_agree"], s["n"], s["verdict"]))
        if s["n_agree"] < s["n"]:
            worst = next(r for r in out["rows"] if r["metric"] == s["worst_metric"])
            print('Save what you learned: python3 scripts/forge.py learn lessons add "%s: predicted %.4g, measured %.4g" '
                  '--device "<kind of device>"' % (worst["metric"], worst["predicted"], worst["measured"]))
        print("written to %s" % target)
    return 0 if s["n_agree"] == s["n"] else 1
