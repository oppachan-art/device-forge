"""Hand-calculation helpers for electronics. Every function returns a dict with the numbers AND the
formula text, so the report can show its working.  CLI:  forge.py calc <what> key=value ...
Values accept SI suffixes (4.7k, 100n, 10m, 2u, 1M, 1meg), a unit after them (10mA, 100nF) and resistor-code notation (4k7, 2R2).
"""
import math
import re

# Both micro signs (U+00B5 and the Greek letter U+03BC) are in use, and SPICE writes 1e6 as "meg" because its M is milli.
_SUFFIX = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "\u00b5": 1e-6, "\u03bc": 1e-6, "m": 1e-3, "": 1.0, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9,
           "meg": 1e6, "R": 1.0, "V": 1.0}
_PREFIX = "[mM][eE][gG]|[pnu\u00b5\u03bcmkKMG]"
_UNIT = "(?i:v(?:dc|ac)?|a|w|f|h|hz|ohms?|\u03a9|\u2126|r|s|sec|c|degc|%|oz)"
_VALUE = re.compile(r"\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(" + _PREFIX + r")?\s*(?:" + _UNIT + r")?\s*")
_CODE = re.compile(r"\s*(\d+)([pnu\u00b5\u03bcmkKMGRV])(\d+)\s*(?:" + _UNIT + r")?\s*")         # 4k7, 2R2, 4u7, 3V3
_CAP = re.compile(r"\s*(\d+\.?\d*|\.\d+)\s*(?:([pnu\u00b5\u03bcm])f?|f)(?![a-z0-9.])", re.I)
_CAP_CODE = re.compile(r"\s*(\d+)([pnu\u00b5\u03bcm])(\d+)f?(?![a-z0-9.])", re.I)
E24 = [1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0, 3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1]
E96 = [1.00, 1.02, 1.05, 1.07, 1.10, 1.13, 1.15, 1.18, 1.21, 1.24, 1.27, 1.30, 1.33, 1.37, 1.40, 1.43, 1.47, 1.50, 1.54,
       1.58, 1.62, 1.65, 1.69, 1.74, 1.78, 1.82, 1.87, 1.91, 1.96, 2.00, 2.05, 2.10, 2.15, 2.21, 2.26, 2.32, 2.37, 2.43,
       2.49, 2.55, 2.61, 2.67, 2.74, 2.80, 2.87, 2.94, 3.01, 3.09, 3.16, 3.24, 3.32, 3.40, 3.48, 3.57, 3.65, 3.74, 3.83,
       3.92, 4.02, 4.12, 4.22, 4.32, 4.42, 4.53, 4.64, 4.75, 4.87, 4.99, 5.11, 5.23, 5.36, 5.49, 5.62, 5.76, 5.90, 6.04,
       6.19, 6.34, 6.49, 6.65, 6.81, 6.98, 7.15, 7.32, 7.50, 7.68, 7.87, 8.06, 8.25, 8.45, 8.66, 8.87, 9.09, 9.31, 9.53, 9.76]


def parse_value(s):
    """'4.7k' -> 4700.0, '4k7' -> 4700.0, '100nF' -> 1e-7, '2m' -> 0.002, '1meg' -> 1e6. Numbers pass through.
    Letters that are neither a prefix nor a unit are refused: guessing them would be wrong by a factor of 1000 or more."""
    if isinstance(s, (int, float)):
        return float(s)
    m = _CODE.fullmatch(str(s))
    if m:
        return float("%s.%s" % (m.group(1), m.group(3))) * _SUFFIX[m.group(2)]
    m = _VALUE.fullmatch(str(s))
    if not m:
        raise ValueError("cannot read value %r (write it like 4.7k, 100n, 10mA or 1M)" % s)
    prefix = m.group(2) or ""
    return float(m.group(1)) * _SUFFIX[prefix.lower() if len(prefix) == 3 else prefix]


def capacitance(value):
    """Farads from a capacitor's value field, which often carries its rating too: '100nF', '4u7', '10uF 25V X7R', '0.1UF/50V'.
    None when it cannot be read, or has no unit (a bare 104 or 0.1 could mean anything)."""
    m = _CAP_CODE.match(str(value))
    if m:
        return float("%s.%s" % (m.group(1), m.group(3))) * _SUFFIX[m.group(2).lower()]
    m = _CAP.match(str(value))
    return float(m.group(1)) * _SUFFIX[(m.group(2) or "").lower()] if m else None


def _positive(**values):
    """Refuse zero, negative and non-finite inputs: the formulas would return a confident number for them."""
    for name, v in values.items():
        if not (math.isfinite(v) and v > 0):
            raise ValueError("%s must be a positive number, got %g" % (name, v))


def fmt_si(x, unit=""):
    if x == 0:
        return "0" + unit
    for exp, suf in ((9, "G"), (6, "M"), (3, "k"), (0, ""), (-3, "m"), (-6, "u"), (-9, "n"), (-12, "p")):
        if abs(x) >= 10 ** exp * 0.9999:
            return "%.4g%s%s" % (x / 10 ** exp, suf, unit)
    return "%.4g%s" % (x, unit)


def e_series_nearest(x, series=E24, direction="nearest"):
    """Nearest preferred value; direction 'up' never returns less than x, 'down' never more."""
    dec = 10 ** math.floor(math.log10(x))
    cands = [v * d for v in series for d in (dec / 10, dec, dec * 10)]
    if direction == "up":
        return min(c for c in cands if c >= x * (1 - 1e-9))
    if direction == "down":
        return max(c for c in cands if c <= x * (1 + 1e-9))
    return min(cands, key=lambda c: abs(math.log(c / x)))


def led_resistor(vs, vf, i):
    """Series resistor for an LED. Rounded UP to E24 so the current never exceeds the target."""
    vs, vf, i = parse_value(vs), parse_value(vf), parse_value(i)
    _positive(vf=vf, i=i)
    if vs <= vf:
        raise ValueError("supply %.2f V must exceed the LED forward voltage %.2f V" % (vs, vf))
    r = (vs - vf) / i
    rs = e_series_nearest(r, E24, "up")
    ia = (vs - vf) / rs
    return {"formula": "R = (Vs - Vf) / I", "R_ideal_ohm": r, "R_E24_ohm": rs, "I_actual_mA": ia * 1e3,
            "P_resistor_mW": ia * ia * rs * 1e3,
            "note": "Vf depends on LED colour and current (red ~1.9 V, green/blue/white ~3 V): use the datasheet value."}


def divider(vin, vout, total_ohm=100e3, tol_pct=1.0, series="E96"):
    """Resistive divider Vout = Vin * R2 / (R1 + R2) from preferred values, with worst-case tolerance."""
    vin, vout, total = parse_value(vin), parse_value(vout), parse_value(total_ohm)
    if not 0 < vout < vin:
        raise ValueError("need 0 < Vout < Vin")
    _positive(total_ohm=total)
    if not 0 <= tol_pct < 100:
        raise ValueError("tol_pct must be from 0 to 100, got %g" % tol_pct)
    if series not in ("E24", "E96"):
        raise ValueError("series must be E24 or E96, got %r" % (series,))
    ser = E96 if series == "E96" else E24
    best = None
    for decade in (1e2, 1e3, 1e4, 1e5):
        for a in ser:
            r2 = a * decade
            r1 = e_series_nearest(r2 * (vin / vout - 1.0), ser)
            v = vin * r2 / (r1 + r2)
            err = abs(v - vout) / vout
            score = err + 0.001 * abs(math.log((r1 + r2) / total))
            if best is None or score < best[0]:
                best = (score, r1, r2, v, err)
    _, r1, r2, v, err = best
    t = tol_pct / 100.0
    lo = vin * r2 * (1 - t) / (r2 * (1 - t) + r1 * (1 + t))
    hi = vin * r2 * (1 + t) / (r2 * (1 + t) + r1 * (1 - t))
    return {"formula": "Vout = Vin * R2 / (R1 + R2)", "R1_ohm": r1, "R2_ohm": r2, "Vout_nominal": v,
            "nominal_error_pct": err * 100, "Vout_worst_low": lo, "Vout_worst_high": hi,
            "tolerance_pct_each": tol_pct, "current_uA": vin / (r1 + r2) * 1e6}


def i2c_pullup(vcc, cbus="100p", mode="standard"):
    """Allowed pull-up range from the I2C rise-time limit and the sink-current limit."""
    vcc, cb = parse_value(vcc), parse_value(cbus)
    if mode not in ("standard", "fast", "fastplus"):
        raise ValueError("mode must be standard, fast or fastplus, got %r" % (mode,))
    _positive(cbus=cb)
    if not vcc > 0.4:
        raise ValueError("vcc must be above the 0.4 V low level of the bus, got %g V" % vcc)
    tr = {"standard": 1000e-9, "fast": 300e-9, "fastplus": 120e-9}[mode]
    isink = {"standard": 3e-3, "fast": 3e-3, "fastplus": 20e-3}[mode]
    rmax = tr / (0.8473 * cb)
    rmin = (vcc - 0.4) / isink
    ok = rmin <= rmax
    pick = e_series_nearest(math.sqrt(rmin * rmax), E24) if ok else None
    return {"formula": "Rp_max = t_r / (0.8473 * Cb);  Rp_min = (Vcc - 0.4 V) / I_sink", "Rp_min_ohm": rmin,
            "Rp_max_ohm": rmax, "feasible": ok, "suggested_E24_ohm": pick,
            "note": None if ok else "bus capacitance too high for this speed: lower the speed or shorten the bus"}


def ldo(vin, vout, iout, theta_ja=250.0, tamb=25.0, iq="0"):
    """Linear regulator dissipation and junction temperature."""
    vin, vout, iout, iq = parse_value(vin), parse_value(vout), parse_value(iout), parse_value(iq)
    th, ta = float(theta_ja), float(tamb)
    _positive(vout=vout, theta_ja=th)
    if not vin > vout:
        raise ValueError("a linear regulator only steps down: vin (%g V) must exceed vout (%g V). Use a boost converter" % (vin, vout))
    if not (iout >= 0 and iq >= 0):
        raise ValueError("iout and iq cannot be negative")
    p = (vin - vout) * iout + vin * iq
    tj = ta + p * th
    return {"formula": "P = (Vin - Vout) * Iout + Vin * Iq;  Tj = Tamb + P * theta_JA", "P_mW": p * 1e3,
            "Tj_C": tj, "efficiency_pct": vout * iout / (vin * (iout + iq)) * 100 if iout > 0 else 0.0,
            "ok_below_125C": tj < 125.0,
            "note": "theta_JA depends on copper area (datasheet value is for a standard test board, real boards differ)."}


def trace_width(current, rise_c=10.0, oz=1.0, internal=False):
    """IPC-2221 trace width for a given current and temperature rise (valid ~0.5 to 35 A, up to ~100 C)."""
    i, dt = parse_value(current), float(rise_c)
    _positive(current=i, rise_c=dt, oz=oz)
    k = 0.024 if internal else 0.048
    area_mil2 = (i / (k * dt ** 0.44)) ** (1.0 / 0.725)
    t_mil = 1.378 * oz
    w_mil = area_mil2 / t_mil
    w_mm = w_mil * 0.0254
    t_mm = 0.035 * oz
    rho = 1.72e-8
    r_per_cm = rho * 0.01 / (w_mm * 1e-3 * t_mm * 1e-3)
    return {"formula": "I = k * dT^0.44 * A^0.725 (A in mil^2); width = A / thickness", "width_mm": w_mm,
            "width_mil": w_mil, "layer": "internal" if internal else "external", "copper_oz": oz,
            "resistance_mohm_per_cm": r_per_cm * 1e3,
            "note": "Use 1.5x to 2x this width for margin; short traces and planes run cooler."}


def battery_life(capacity_mah, avg_ma, derate=0.8):
    cap, avg = parse_value(capacity_mah), parse_value(avg_ma)
    _positive(capacity_mah=cap, avg_ma=avg)
    if not 0 < float(derate) <= 1:
        raise ValueError("derate is a fraction from 0 to 1 (0.8 = 80%% usable), got %g" % float(derate))
    h = cap * float(derate) / avg
    return {"formula": "life = capacity * derate / I_avg", "hours": h, "days": h / 24.0, "derate": derate,
            "note": "derate covers ageing, temperature and cut-off voltage; sleep current dominates long-life designs."}


def rc_filter(r, c):
    r, c = parse_value(r), parse_value(c)
    _positive(r=r, c=c)
    return {"formula": "fc = 1 / (2 pi R C);  tau = R C", "fc_Hz": 1.0 / (2 * math.pi * r * c), "tau_s": r * c}


def decoupling(i, dt, dv):
    i, dt, dv = parse_value(i), parse_value(dt), parse_value(dv)
    _positive(i=i, dt=dt, dv=dv)
    c = i * dt / dv
    return {"formula": "C >= I * dt / dV", "C_min_uF": c * 1e6,
            "note": "ceramic capacitance falls with DC bias (up to -60% for X5R/X7R near rated voltage): derate."}


TOOLS = {
    "led": (led_resistor, ["vs", "vf", "i"]),
    "divider": (divider, ["vin", "vout"], ["total_ohm", "tol_pct", "series"]),
    "i2c": (i2c_pullup, ["vcc"], ["cbus", "mode"]),
    "ldo": (ldo, ["vin", "vout", "iout"], ["theta_ja", "tamb", "iq"]),
    "trace": (trace_width, ["current"], ["rise_c", "oz", "internal"]),
    "battery": (battery_life, ["capacity_mah", "avg_ma"], ["derate"]),
    "rc": (rc_filter, ["r", "c"]),
    "decoupling": (decoupling, ["i", "dt", "dv"]),
}

# Loaded on demand (trace impedance needs numpy and scipy, the rest of this file nothing): command -> (module, function)
LAZY = {"microstrip": ("tline", "microstrip"), "stripline": ("tline", "stripline"), "coplanar": ("tline", "coplanar"),
        "diff-microstrip": ("tline", "diff_microstrip"), "diff-stripline": ("tline", "diff_stripline"),
        "pipe": ("fluid", "pipe"), "convection": ("fluid", "convection"), "enclosure": ("fluid", "enclosure")}
LENGTH_KEYS = ("w", "h", "t", "b", "s")      # kept as text so that 0.2mm, 200um and 8mil keep their unit
TEXT_KEYS = ("mode", "series", "fluid", "wall", "bottom")
# A key that names its unit takes a plain number in that unit, with or without the unit after it. Read as an SI prefix, the
# m of "2mm" or "2000mAh" would silently divide the value by 1000.
KEY_UNITS = (("_ml_min", "ml/min", "mL/min"), ("_m_s", "m/s", "m/s"), ("_mah", "mah", "mAh"), ("_mm", "mm", "mm"),
             ("_ma", "ma", "mA"), ("_m", "m", "m"), ("_c", "(?:deg|\u00b0)? ?c", "deg C"), ("_w", "w", "W"))


def unit_value(key, text):
    """The number given for a key such as d_mm or t_fluid_c, or None when the key does not name a unit."""
    for suffix, unit, name in KEY_UNITS:
        if key.endswith(suffix):
            m = re.fullmatch(r"\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(?:%s)?\s*" % unit, text, re.IGNORECASE)
            if not m:
                raise ValueError("%s is in %s: give a plain number, not %r" % (key, name, text))
            return float(m.group(1))
    return None


def main(argv):
    import argparse
    from inspect import signature
    ap = argparse.ArgumentParser(prog="forge calc", description="electronics hand calculations (with formulas)")
    ap.add_argument("what", choices=sorted(list(TOOLS) + list(LAZY)))
    ap.add_argument("--json", action="store_true")
    ap.add_argument("kv", nargs="*", help="key=value pairs, e.g. vs=5 vf=2.0 i=10m")
    a = ap.parse_intermixed_args(argv)
    if a.what in LAZY:
        from importlib import import_module
        module, name = LAZY[a.what]
        fn = getattr(import_module("." + module, __package__), name)
    else:
        fn = TOOLS[a.what][0]
    kw = {}
    for item in a.kv:
        k, separator, v = item.lstrip("-").partition("=")
        if not separator or not k or not v:
            ap.error(f"expected key=value, got {item!r}")
        if v.lower() in ("true", "false"):
            kw[k] = v.lower() == "true"
        elif k in TEXT_KEYS or k in LENGTH_KEYS:
            kw[k] = v
        else:
            try:
                number = unit_value(k, v)
            except ValueError as error:
                ap.error(f"{a.what}: {error}")
            if number is not None:
                kw[k] = number
                continue
            try:
                kw[k] = parse_value(v)
            except ValueError:
                kw[k] = v
    try:
        signature(fn).bind(**kw)
    except TypeError as error:
        ap.error(f"{a.what}: {error}. Parameters: {', '.join(signature(fn).parameters)}")
    try:
        res = fn(**kw)
    except (ValueError, ZeroDivisionError, RuntimeError) as error:
        ap.error(f"{a.what}: {error}")
    if a.json:
        import json
        print(json.dumps(res, indent=2))
    else:
        width = max(22, max(len(k) for k in res) + 1)
        for k, v in res.items():
            if v is None:
                continue
            print("%-*s %s" % (width, k, ("%.5g" % v) if isinstance(v, float) else v))
    return 0
