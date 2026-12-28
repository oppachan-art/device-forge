"""Fatigue check for a stress that repeats: Marin-factor endurance limit and modified-Goodman safety factor.

Method: Shigley, "Mechanical Engineering Design", chapter 6. Stresses in MPa, from a simulation probe or a hand
calculation. This is a screening check of a smooth, well made metal part, not a fatigue analysis: plastics are
refused, and welds, corrosion and temperature are not included (see `warnings`).

Variable-amplitude loading (`--history`, `--blocks`): rainflow counting of the stress history (ASTM E1049-85, section
5.4.4), each cycle turned into a fully reversed amplitude with the same modified Goodman correction, its life read
from the same S-N line, and the Palmgren-Miner damage sum D = sum(n/N) (Shigley ch. 6). Miner's rule ignores the order
of the cycles, and its life predictions scatter by a factor of about 2 to 10.
"""
import math

from . import materials

FERROUS_PREFIXES = ("steel", "ss")
POLYMER_E_GPA = 10.0       # every plastic in the database (even carbon-filled nylon, 6 GPa) is below this;
                           # the PCB laminate (22 GPa) is caught by its process instead
# Strength fraction f of the S-N line at 1e3 cycles against the tensile strength (Shigley fig. 6-18), MPa -> f.
F_TABLE = ((483.0, 0.90), (690.0, 0.86), (1034.0, 0.82), (1380.0, 0.77))


def _ferrous(name):
    return str(name).lower().startswith(FERROUS_PREFIXES)


def _f_factor(sut):
    if sut <= F_TABLE[0][0]:
        return F_TABLE[0][1]
    for (x0, y0), (x1, y1) in zip(F_TABLE, F_TABLE[1:]):
        if sut <= x1:
            return y0 + (y1 - y0) * (sut - x0) / (x1 - x0)
    return F_TABLE[-1][1]


def _refusal(mat, sa, sm):
    return {"material": mat["name"], "amplitude_MPa": sa, "mean_MPa": sm, "factors": None,
            "Se_MPa": None, "sf_goodman": None, "life_cycles": None, "life_basis_cycles": None,
            "equivalent_amplitude_MPa": None, "sf_yield": None,
            "warnings": ["%s is a plastic or composite laminate: its fatigue life depends on the process, the layer "
                         "direction, the frequency (self-heating) and the environment, so there is no endurance "
                         "limit to check against. Fatigue-test the part, or keep the stress very low and the "
                         "cycles few"
                         % mat["name"]]}


def _setup(material, ka, kb, kc, kt, q, ke):
    """Check the factors, resolve the material and build the S-N line: the strength numbers both checks share."""
    if kt < 1.0:
        raise ValueError("kt = %g: a notch cannot lower the stress, kt is at least 1" % kt)
    if not 0.0 <= q <= 1.0:
        raise ValueError("q = %g: notch sensitivity runs from 0 to 1" % q)
    for name, value in (("ka", ka), ("kb", kb), ("kc", kc), ("ke", ke)):
        if value is not None and value <= 0:
            raise ValueError("%s = %g: a Marin factor must be positive" % (name, value))
    mat = materials.resolve(material)
    if float(mat["E_GPa"]) < POLYMER_E_GPA or "PCB" in str(mat.get("process", "")):
        return {"mat": mat, "refused": True}
    sut = float(mat["uts_MPa"])
    if _ferrous(mat["name"]):
        se_prime, basis = min(0.5 * sut, 700.0), 1e6
    else:
        se_prime, basis = 0.4 * sut, 5e8
    if ka is None:
        ka = 4.51 * sut ** -0.265
    kf = 1.0 + q * (kt - 1.0)
    se = ka * kb * kc * ke * se_prime / kf
    return {"mat": mat, "refused": False, "sut": sut, "se": se, "kf": kf, "ka": ka, "basis": basis,
            "s1": _f_factor(sut) * sut, "factors": {"ka": ka, "kb": kb, "kc": kc, "ke": ke, "kf": kf}}


def check(smax, smin, material, ka=None, kb=1.0, kc=1.0, kt=1.0, q=0.8, ke=1.0):
    for name, value in (("smax", smax), ("smin", smin), ("kt", kt), ("q", q), ("ka", ka), ("kb", kb), ("kc", kc), ("ke", ke)):
        if value is not None and not math.isfinite(value):
            raise ValueError("%s must be a finite number, got %r" % (name, value))
    if smax < smin:
        raise ValueError("smax (%g MPa) is below smin (%g MPa): give the largest stress of the cycle as smax"
                         % (smax, smin))
    if smax == 0 and smin == 0:
        raise ValueError("the stress cycle is zero: there is nothing to check")
    setup = _setup(material, ka, kb, kc, kt, q, ke)
    mat = setup["mat"]
    sa = (smax - smin) / 2.0
    sm = (smax + smin) / 2.0
    if setup["refused"]:
        return _refusal(mat, sa, sm)
    sut, se, kf, ka, basis = setup["sut"], setup["se"], setup["kf"], setup["ka"], setup["basis"]
    sm_tensile = max(sm, 0.0)
    n = 1.0 / (sa / se + sm_tensile / sut)
    warnings = []
    peak = max(abs(smax), abs(smin))
    sf_yield = float(mat["yield"]) / peak if mat.get("yield") and peak > 0 else None
    if sf_yield is not None and sf_yield < 1.0:
        warnings.append("the peak stress (%.0f MPa) is above yield (%.0f MPa): the part yields on the first cycle "
                        "and the S-N line does not describe it" % (peak, mat["yield"]))
    life = None
    s1 = setup["s1"]
    if sm_tensile >= sut:
        sar = None
        life = 1000.0
        warnings.append("the mean stress is at or above the tensile strength: static failure on the first cycle, "
                        "life under 1000 cycles (reported as 1000, an upper bound)")
    else:
        sar = sa / (1.0 - sm_tensile / sut)
        if sar >= s1:
            life = 1000.0
            warnings.append("the load is above the strength at 1000 cycles: the life is under 1000 cycles and the "
                            "S-N line does not apply (reported as 1000, an upper bound)")
        elif sar > se:
            slope = math.log10(se / s1) / (math.log10(basis) - 3.0)
            life = 10.0 ** (3.0 + (math.log10(sar) - math.log10(s1)) / slope)
    return {"material": mat["name"], "amplitude_MPa": sa, "mean_MPa": sm,
            "factors": setup["factors"],
            "Se_MPa": se, "sf_goodman": n, "life_cycles": life, "life_basis_cycles": basis,
            "equivalent_amplitude_MPa": sar, "sf_yield": sf_yield, "warnings": warnings}


def rainflow(history):
    """Rainflow count of a stress history: a list of (range, mean, count) with count 1.0 or 0.5.

    ASTM E1049-85 (2017) section 5.4.4. Turning points are kept on a stack. When the newest range X reaches the range
    Y before it, Y is counted and removed: as a half cycle if Y contains the starting point, otherwise as a full cycle.
    The ranges left on the stack at the end (the residue) are counted as half cycles. The history is not rearranged, so
    a repeating load that does not start at its largest peak gets half cycles where a rearranged one would get whole ones.
    """
    values = list(history)
    if len(values) < 2:
        raise ValueError("the stress history needs at least two points, got %d" % len(values))
    for v in values:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError("the stress history holds %r: every point must be a finite number in MPa" % (v,))
    points = []                                  # drop repeated values, then points that are not turning points
    for v in values:
        if not points or v != points[-1]:
            points.append(v)
    if len(points) < 2:
        raise ValueError("the stress history is constant (%g MPa): there is no cycle to count" % points[0])
    turning = [points[0]]
    for i in range(1, len(points) - 1):
        if (points[i] - points[i - 1]) * (points[i + 1] - points[i]) < 0:
            turning.append(points[i])
    turning.append(points[-1])
    cycles, stack = [], []

    def emit(a, b, count):
        cycles.append((abs(a - b), (a + b) / 2.0, count))

    for point in turning:
        stack.append(point)
        while len(stack) >= 3:
            x = abs(stack[-1] - stack[-2])
            y = abs(stack[-2] - stack[-3])
            if x < y:
                break
            if len(stack) == 3:                  # Y contains the starting point: half cycle, drop the start
                emit(stack[0], stack[1], 0.5)
                del stack[0]
            else:                                # full cycle: drop the two points of Y
                emit(stack[-3], stack[-2], 1.0)
                del stack[-3:-1]
    for a, b in zip(stack, stack[1:]):
        emit(a, b, 0.5)
    return cycles


def blocks_to_cycles(text):
    """Parse a block spectrum "smax,smin,count;smax,smin,count" into (range, mean, count) tuples."""
    out = []
    for block in str(text).split(";"):
        if not block.strip():
            continue
        try:
            smax, smin, count = (float(x) for x in block.split(","))
        except ValueError:
            raise ValueError("block %r: write it as smax,smin,count (three numbers, MPa and cycles)" % block.strip())
        if not all(math.isfinite(x) for x in (smax, smin, count)):
            raise ValueError("block %r: every number must be finite" % block.strip())
        if smax <= smin:
            raise ValueError("block %r: smax must be above smin (a cycle with no range does no damage)" % block.strip())
        if count <= 0:
            raise ValueError("block %r: the count must be positive" % block.strip())
        out.append((smax - smin, (smax + smin) / 2.0, count))
    if not out:
        raise ValueError("the block spectrum is empty: give at least one smax,smin,count")
    return out


def load_history(path):
    """Read a stress history (MPa) from a json list, a json object with a "history" list, or numbers in a text/csv file."""
    import json
    import re
    from pathlib import Path
    text = Path(path).read_text()
    if str(path).lower().endswith(".json"):
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("history")
        if not isinstance(data, list):
            raise ValueError("%s: expected a json list of stresses or an object with a \"history\" list" % path)
        return data
    values = []
    for token in re.split(r"[,;\s]+", text.strip()):
        if token:
            try:
                values.append(float(token))
            except ValueError:
                raise ValueError("%s: %r is not a number (stresses in MPa, separated by commas, spaces or new lines)"
                                 % (path, token))
    return values


def _cycle_life(sar, sm_tensile, setup, haibach):
    """Life in cycles of a fully reversed amplitude sar (already mean-corrected); None is infinite life."""
    se, s1, sut, basis = setup["se"], setup["s1"], setup["sut"], setup["basis"]
    if sm_tensile >= sut or sar >= s1:
        return 1000.0
    slope = math.log10(se / s1) / (math.log10(basis) - 3.0)
    if sar > se:
        return 10.0 ** (3.0 + (math.log10(sar) - math.log10(s1)) / slope)
    if haibach:
        k = -1.0 / slope                         # Haibach: the line continues below Se with exponent 2k - 1
        return basis * (sar / se) ** (-(2.0 * k - 1.0))
    return None


def miner(cycles, material, ka=None, kb=1.0, kc=1.0, kt=1.0, q=0.8, ke=1.0, haibach=False, repeats=1.0):
    """Palmgren-Miner damage of a list of (range, mean, count) cycles on the S-N line `check` uses."""
    for name, value in (("kt", kt), ("q", q), ("ka", ka), ("kb", kb), ("kc", kc), ("ke", ke), ("repeats", repeats)):
        if value is not None and not math.isfinite(value):
            raise ValueError("%s must be a finite number, got %r" % (name, value))
    if repeats <= 0:
        raise ValueError("repeats = %g: give a positive number of repeats" % repeats)
    if not cycles:
        raise ValueError("no cycles to count")
    setup = _setup(material, ka, kb, kc, kt, q, ke)
    mat = setup["mat"]
    base = {"material": mat["name"], "method": "rainflow (ASTM E1049-85) + modified Goodman + Palmgren-Miner",
            "haibach": bool(haibach), "repeats": repeats, "cycles": None, "damage_per_repeat": None,
            "damage": None, "life_repeats": None, "life_cycles_total": None, "Se_MPa": None, "factors": None,
            "verdict": None}
    if setup["refused"]:
        base["warnings"] = _refusal(mat, 0.0, 0.0)["warnings"]
        return base
    sut, se = setup["sut"], setup["se"]
    merged = {}
    for rng, mean, count in cycles:
        key = (round(rng, 9), round(mean, 9))
        merged[key] = merged.get(key, 0.0) + count
    rows, warnings, d_total = [], [], 0.0
    over_s1 = static = False
    peak = 0.0
    for (rng, mean), count in sorted(merged.items(), key=lambda kv: (-kv[0][0], kv[0][1])):
        sa, sm = rng / 2.0, mean
        sm_t = max(sm, 0.0)
        peak = max(peak, abs(mean) + sa)
        sar = None if sm_t >= sut else sa / (1.0 - sm_t / sut)
        life = _cycle_life(sar if sar is not None else 0.0, sm_t, setup, haibach)
        static |= sm_t >= sut
        over_s1 |= sar is not None and sar >= setup["s1"]
        damage = 0.0 if life is None else count / life
        d_total += damage
        rows.append({"range_MPa": rng, "mean_MPa": mean, "amplitude_MPa": sa, "equivalent_amplitude_MPa": sar,
                     "count": count, "life_cycles": life, "damage": damage})
    for row in rows:
        row["share"] = row["damage"] / d_total if d_total > 0 else 0.0
    if mat.get("yield") and peak > float(mat["yield"]):
        warnings.append("the peak stress (%.0f MPa) is above yield (%.0f MPa): the part yields and the S-N line does "
                        "not describe it" % (peak, mat["yield"]))
    if static:
        warnings.append("a cycle has a mean stress at or above the tensile strength: static failure, counted as 1000 "
                        "cycles to failure (damage is a lower bound)")
    if over_s1:
        warnings.append("a cycle is above the strength at 1000 cycles: counted as 1000 cycles to failure (damage is a "
                        "lower bound)")
    if not haibach and any(r["life_cycles"] is None for r in rows):
        warnings.append("cycles below the endurance strength Se count as zero damage (plain Miner); --haibach "
                        "continues the S-N line below Se with exponent 2k-1 (Haibach), which gives more damage when "
                        "large cycles are present")
    warnings.append("Miner's rule ignores the order of the cycles and life predictions scatter by a factor of about 2 "
                    "to 10: treat a damage sum near 1 as a warning, not a limit")
    total = d_total * repeats
    base.update({"cycles": rows, "damage_per_repeat": d_total, "damage": total,
                 "life_repeats": (1.0 / d_total) if d_total > 0 else None,
                 "Se_MPa": se, "factors": setup["factors"], "life_basis_cycles": setup["basis"],
                 "verdict": "pass" if total <= 1.0 else "fail", "warnings": warnings})
    return base


def _format_miner(r):
    out = ["variable-amplitude fatigue: %s (rainflow, modified Goodman, Palmgren-Miner)" % r["material"]]
    if r["cycles"] is None:
        out.append("  no verdict")
        return "\n".join(out + ["  warning: " + w for w in r["warnings"]])
    f = r["factors"]
    out.append("  endurance strength  Se = %.1f MPa at %.0e cycles  (ka %.3f, kb %.3f, kc %.3f, ke %.3f, kf %.3f)"
               % (r["Se_MPa"], r["life_basis_cycles"], f["ka"], f["kb"], f["kc"], f["ke"], f["kf"]))
    out.append("  S-N below Se        %s" % ("Haibach continuation (exponent 2k-1)" if r["haibach"]
                                             else "infinite life, zero damage (plain Miner)"))
    out.append("  %9s %9s %8s %12s %11s %7s" % ("range MPa", "mean MPa", "count", "N_i", "damage", "share"))
    for c in r["cycles"]:
        life = "infinite" if c["life_cycles"] is None else "%.4g" % c["life_cycles"]
        out.append("  %9.2f %9.2f %8.4g %12s %11.4g %6.1f%%"
                   % (c["range_MPa"], c["mean_MPa"], c["count"], life, c["damage"], c["share"] * 100))
    out.append("  damage per repeat   D = %.4g" % r["damage_per_repeat"])
    if r["life_repeats"] is None:
        out.append("  life                unlimited: no cycle reaches the damage threshold")
    else:
        out.append("  life                about %.3g repeats of the history (1/D)" % r["life_repeats"])
    if r["repeats"] != 1.0:
        out.append("  %g repeats           D = %.4g" % (r["repeats"], r["damage"]))
    out.append("  verdict             %s (D %s 1)" % (r["verdict"], "<=" if r["verdict"] == "pass" else ">"))
    out += ["  warning: " + w for w in r["warnings"]]
    return "\n".join(out)


def _format(r, smax, smin):
    out = ["fatigue check: %s (modified Goodman, Shigley ch. 6)" % r["material"],
           "  stress cycle        max %.1f MPa, min %.1f MPa  ->  amplitude %.1f, mean %.1f"
           % (smax, smin, r["amplitude_MPa"], r["mean_MPa"])]
    if r["sf_goodman"] is None:
        out.append("  no verdict")
    else:
        f = r["factors"]
        out.append("  endurance strength  Se = %.1f MPa at %.0e cycles  (ka %.3f, kb %.3f, kc %.3f, ke %.3f, kf %.3f)"
                   % (r["Se_MPa"], r["life_basis_cycles"], f["ka"], f["kb"], f["kc"], f["ke"], f["kf"]))
        out.append("  safety factor       %.2f  (1.0 is the limit of the Goodman line)" % r["sf_goodman"])
        if r["life_cycles"] is None:
            out.append("  life                unlimited: the equivalent amplitude is below the endurance strength")
        else:
            out.append("  life                about %.2g cycles from the S-N line" % r["life_cycles"])
        if r["sf_yield"] is not None:
            out.append("  yield               safety factor %.2f on the peak stress" % r["sf_yield"])
    out += ["  warning: " + w for w in r["warnings"]]
    return "\n".join(out)


def main(argv=None):
    import argparse
    import json
    ap = argparse.ArgumentParser(prog="forge.py fatigue", description=__doc__.split("\n\n")[0],
                                 epilog="Exit status: 0 passes (Goodman line, or damage D <= 1 for --history/--blocks), 1 does not, 2 no verdict.")
    ap.add_argument("--smax", type=float, help="largest stress of the cycle, MPa (tension positive)")
    ap.add_argument("--smin", type=float, help="smallest stress of the cycle, MPa")
    ap.add_argument("--history", help="variable amplitude: file of stresses in MPa in time order (json list, or "
                    "numbers separated by commas, spaces or new lines), counted by rainflow, summed by Miner's rule")
    ap.add_argument("--blocks", help='variable amplitude: a block spectrum "smax,smin,count;smax,smin,count" '
                    '(count in cycles)')
    ap.add_argument("--repeats", type=float, default=1.0,
                    help="with --history or --blocks: state the damage after this many repeats (default 1)")
    ap.add_argument("--haibach", action="store_true", help="with --history or --blocks: continue the S-N line below "
                    "Se with exponent 2k-1 (Haibach) instead of counting those cycles as harmless")
    ap.add_argument("--material", required=True, help="name from the material database, e.g. Al6061-T6")
    ap.add_argument("--ka", type=float, help="surface factor (default: machined, from the tensile strength)")
    ap.add_argument("--kb", type=float, default=1.0, help="size factor (default 1)")
    ap.add_argument("--kc", type=float, default=1.0, help="load factor (default 1; axial load 0.85)")
    ap.add_argument("--kt", type=float, default=1.0, help="stress concentration factor of the notch (default 1)")
    ap.add_argument("--q", type=float, default=0.8, help="notch sensitivity (default 0.8)")
    ap.add_argument("--ke", type=float, default=1.0, help="reliability factor (default 1; 0.897 for 90 %%)")
    ap.add_argument("--json", action="store_true", help="print the result as json")
    args = ap.parse_args(argv)
    variable = args.history is not None or args.blocks is not None
    if variable:
        try:
            if args.smax is not None or args.smin is not None:
                raise ValueError("give either --smax and --smin, or --history, or --blocks, not a mix")
            if args.history is not None and args.blocks is not None:
                raise ValueError("give --history or --blocks, not both")
            cycles = rainflow(load_history(args.history)) if args.history is not None else blocks_to_cycles(args.blocks)
            r = miner(cycles, args.material, ka=args.ka, kb=args.kb, kc=args.kc, kt=args.kt, q=args.q, ke=args.ke,
                      haibach=args.haibach, repeats=args.repeats)
        except (KeyError, ValueError, OSError) as error:
            print("error: %s" % error)
            return 2
        print(json.dumps(r, indent=2) if args.json else _format_miner(r))
        return 2 if r["verdict"] is None else (0 if r["verdict"] == "pass" else 1)
    if args.smax is None or args.smin is None:
        print("error: give --smax and --smin for one cycle, or --history / --blocks for a variable load")
        return 2
    try:
        r = check(args.smax, args.smin, args.material, ka=args.ka, kb=args.kb, kc=args.kc, kt=args.kt, q=args.q,
                  ke=args.ke)
    except (KeyError, ValueError) as error:
        print("error: %s" % error)
        return 2
    print(json.dumps(r, indent=2) if args.json else _format(r, args.smax, args.smin))
    if r["sf_goodman"] is None:
        return 2
    return 0 if r["sf_goodman"] >= 1.0 else 1
