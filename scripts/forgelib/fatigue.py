"""Fatigue check for a stress that repeats: Marin-factor endurance limit and modified-Goodman safety factor.

Method: Shigley, "Mechanical Engineering Design", chapter 6. Stresses in MPa, from a simulation probe or a hand
calculation. This is a screening check of a smooth, well made metal part, not a fatigue analysis: plastics are
refused, and welds, corrosion, temperature and variable-amplitude loading are not included (see `warnings`).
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


def check(smax, smin, material, ka=None, kb=1.0, kc=1.0, kt=1.0, q=0.8, ke=1.0):
    for name, value in (("smax", smax), ("smin", smin), ("kt", kt), ("q", q), ("ka", ka), ("kb", kb), ("kc", kc), ("ke", ke)):
        if value is not None and not math.isfinite(value):
            raise ValueError("%s must be a finite number, got %r" % (name, value))
    if smax < smin:
        raise ValueError("smax (%g MPa) is below smin (%g MPa): give the largest stress of the cycle as smax"
                         % (smax, smin))
    if smax == 0 and smin == 0:
        raise ValueError("the stress cycle is zero: there is nothing to check")
    if kt < 1.0:
        raise ValueError("kt = %g: a notch cannot lower the stress, kt is at least 1" % kt)
    if not 0.0 <= q <= 1.0:
        raise ValueError("q = %g: notch sensitivity runs from 0 to 1" % q)
    for name, value in (("ka", ka), ("kb", kb), ("kc", kc), ("ke", ke)):
        if value is not None and value <= 0:
            raise ValueError("%s = %g: a Marin factor must be positive" % (name, value))
    mat = materials.resolve(material)
    sa = (smax - smin) / 2.0
    sm = (smax + smin) / 2.0
    if float(mat["E_GPa"]) < POLYMER_E_GPA or "PCB" in str(mat.get("process", "")):
        return _refusal(mat, sa, sm)
    sut = float(mat["uts_MPa"])
    if _ferrous(mat["name"]):
        se_prime, basis = min(0.5 * sut, 700.0), 1e6
    else:
        se_prime, basis = 0.4 * sut, 5e8
    if ka is None:
        ka = 4.51 * sut ** -0.265
    kf = 1.0 + q * (kt - 1.0)
    se = ka * kb * kc * ke * se_prime / kf
    sm_tensile = max(sm, 0.0)
    n = 1.0 / (sa / se + sm_tensile / sut)
    warnings = []
    peak = max(abs(smax), abs(smin))
    sf_yield = float(mat["yield"]) / peak if mat.get("yield") and peak > 0 else None
    if sf_yield is not None and sf_yield < 1.0:
        warnings.append("the peak stress (%.0f MPa) is above yield (%.0f MPa): the part yields on the first cycle "
                        "and the S-N line does not describe it" % (peak, mat["yield"]))
    life = None
    s1 = _f_factor(sut) * sut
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
            "factors": {"ka": ka, "kb": kb, "kc": kc, "ke": ke, "kf": kf},
            "Se_MPa": se, "sf_goodman": n, "life_cycles": life, "life_basis_cycles": basis,
            "equivalent_amplitude_MPa": sar, "sf_yield": sf_yield, "warnings": warnings}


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
                                 epilog="Exit status: 0 passes the Goodman line, 1 does not, 2 no verdict.")
    ap.add_argument("--smax", type=float, required=True, help="largest stress of the cycle, MPa (tension positive)")
    ap.add_argument("--smin", type=float, required=True, help="smallest stress of the cycle, MPa")
    ap.add_argument("--material", required=True, help="name from the material database, e.g. Al6061-T6")
    ap.add_argument("--ka", type=float, help="surface factor (default: machined, from the tensile strength)")
    ap.add_argument("--kb", type=float, default=1.0, help="size factor (default 1)")
    ap.add_argument("--kc", type=float, default=1.0, help="load factor (default 1; axial load 0.85)")
    ap.add_argument("--kt", type=float, default=1.0, help="stress concentration factor of the notch (default 1)")
    ap.add_argument("--q", type=float, default=0.8, help="notch sensitivity (default 0.8)")
    ap.add_argument("--ke", type=float, default=1.0, help="reliability factor (default 1; 0.897 for 90 %%)")
    ap.add_argument("--json", action="store_true", help="print the result as json")
    args = ap.parse_args(argv)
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
