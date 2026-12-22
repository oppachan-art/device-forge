"""Characteristic impedance of PCB traces: closed formulas where they are accurate, a 2-D field solver (tline2d.py) elsewhere.

Lengths are in mm (a plain number is mm; "0.2mm", "200um", "8mil" and "0.008in" are read too). Copper thickness t
defaults to 0.035 mm (1 oz). `er` is the relative permittivity of the dielectric at the frequency of interest: datasheet
values for FR-4 are 4.2 to 4.6 at 1 GHz and fall slowly with frequency; the fab's stackup report is the number to use.

Everything is quasi-static and lossless, so there is no dispersion, skin effect or dielectric loss.
  microstrip    Hammerstad and Jensen (1980) with their strip-thickness correction; the field solver runs beside it as a check
  stripline     the field solver, which includes the copper thickness (no closed form for a thick strip is accurate enough);
                Cohn's (1954) exact formula for a strip of no thickness is shown beside it
  coplanar      the field solver; the conformal-mapping formula for thin conductors (Wen 1969) is shown beside it
  pairs         the field solver: even and odd mode of two equal edge-coupled traces
"""
import math
import re

from .tline2d import C0, ETA0

THICKNESS_MM = 0.035
_UNITS = {"": 1.0, "mm": 1.0, "um": 1e-3, "µm": 1e-3, "mil": 0.0254, "mils": 0.0254, "in": 25.4, "cm": 10.0}
_NUMBER = re.compile(r"\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*([A-Za-zµ]*)\s*")


def length_mm(value, name="length"):
    """A length in mm from a number (mm) or a string with a unit: 0.2mm, 200um, 8mil, 0.008in."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
    else:
        found = _NUMBER.fullmatch(str(value))
        if not found or found.group(2).lower() not in _UNITS:
            raise ValueError("%s: cannot read %r (use mm, or a unit such as 200um, 8mil, 0.008in)" % (name, value))
        number = float(found.group(1)) * _UNITS[found.group(2).lower()]
    if not math.isfinite(number):
        raise ValueError("%s must be a finite number" % name)
    return number


def _positive(value, name, allow_zero=False):
    v = length_mm(value, name)
    if v < 0 or (v == 0 and not allow_zero):
        raise ValueError("%s must be %s, got %g" % (name, "zero or more" if allow_zero else "positive", v))
    return v


def _er(value):
    try:
        er = float(value)
    except (TypeError, ValueError):
        raise ValueError("er: cannot read %r as a number" % (value,))
    if not math.isfinite(er) or er < 1.0:
        raise ValueError("er must be 1 or more, got %r" % (value,))
    return er


# ---------------------------------------------------------------- microstrip

def _z_air(u):
    f = 6.0 + (2 * math.pi - 6.0) * math.exp(-((30.666 / u) ** 0.7528))
    return ETA0 / (2 * math.pi) * math.log(f / u + math.sqrt(1.0 + (2.0 / u) ** 2))


def _eps_eff_static(u, er):
    a = 1.0 + math.log((u ** 4 + (u / 52.0) ** 2) / (u ** 4 + 0.432)) / 49.0 + math.log(1.0 + (u / 18.1) ** 3) / 18.7
    b = 0.564 * ((er - 0.9) / (er + 3.0)) ** 0.053
    return (er + 1.0) / 2.0 + (er - 1.0) / 2.0 * (1.0 + 10.0 / u) ** (-a * b)


def microstrip_z0(w, h, er, t=THICKNESS_MM):
    """Z0 (ohm) and eps_eff of a microstrip of width w on a substrate of height h (mm), Hammerstad and Jensen."""
    u, tt = w / h, t / h
    if tt > 0:
        du1 = tt / math.pi * math.log(1.0 + 4.0 * math.e / (tt / math.tanh(math.sqrt(6.517 * u)) ** 2))
        dur = 0.5 * (1.0 + 1.0 / math.cosh(math.sqrt(er - 1.0))) * du1
    else:
        du1 = dur = 0.0
    u1, ur = u + du1, u + dur
    eps_r = _eps_eff_static(ur, er)
    return _z_air(ur) / math.sqrt(eps_r), eps_r * (_z_air(u1) / _z_air(ur)) ** 2


# ---------------------------------------------------------------- stripline

def _k_ratio(k, kp):
    """K(k) / K(k') for the modulus k and the complementary modulus k' = sqrt(1 - k^2), complete elliptic integrals of the
    first kind. Both moduli are passed in, each computed without cancellation, because 1 - k^2 rounds to exactly 1 or 0 for
    a modulus below 1e-8 or within 1e-16 of 1, and a very wide strip or a thin substrate gets there."""
    from scipy.special import ellipk, ellipkm1
    k, kp = max(k, 1e-150), max(kp, 1e-150)
    if k < kp:
        return float(ellipk(k * k) / ellipkm1(k * k))          # K(k') has parameter 1 - k^2, which ellipkm1 keeps exact
    return float(ellipkm1(kp * kp) / ellipk(kp * kp))


def stripline_z0(w, b, er):
    """Z0 (ohm) of a strip of width w and no thickness centred between two planes b apart (mm), homogeneous dielectric:
    Cohn's exact result, 30 pi / sqrt(er) * K(k) / K(k') with k = sech(pi w / 2b). A copper strip has Z0 lower than this."""
    x = math.pi * w / (2.0 * b)
    e = math.exp(-x) if x < 700.0 else 0.0
    return 30.0 * math.pi / math.sqrt(er) * _k_ratio(2.0 * e / (1.0 + e * e), math.tanh(x))     # sech x and tanh x


# ---------------------------------------------------------------- coplanar waveguide

def coplanar_z0(w, s, h, er):
    """Z0 (ohm) and eps_eff of a coplanar waveguide with a ground plane under the substrate: strip width w, gap s to
    each side ground, substrate height h (mm), conductors of no thickness. Conformal mapping with a magnetic wall at the
    substrate surface: within about 0.3% of the field solver where the substrate is thicker than three gaps, 1 to 2%
    where it is thinner than one."""
    a, b = w / 2.0, w / 2.0 + s
    xa, xb = math.pi * a / (2.0 * h), math.pi * b / (2.0 * h)
    ea, eb = math.exp(-2.0 * xa), math.exp(-2.0 * xb)           # tanh x = (1 - e) / (1 + e), and e is tiny for a wide strip
    k, kp = a / b, math.sqrt(s * (a + b)) / b                    # a / b and sqrt(1 - (a / b)^2)
    k1 = math.tanh(xa) / math.tanh(xb)
    # sqrt(1 - k1^2) written so that nothing cancels: 2 sqrt((ea - eb)(1 - ea eb)) / ((1 + ea)(1 - eb))
    k1p = 2.0 * math.sqrt(max(-ea * math.expm1(-2.0 * (xb - xa)) * -math.expm1(-2.0 * (xa + xb)), 0.0)) / ((1.0 + ea) * -math.expm1(-2.0 * xb))
    outer, inner = _k_ratio(k, kp), _k_ratio(k1, k1p)            # K(k) / K(k') and K(k1) / K(k1')
    q = inner / outer
    eps_eff = (1.0 + er * q) / (1.0 + q)
    return 60.0 * math.pi / math.sqrt(eps_eff) / (outer + inner), eps_eff


# ---------------------------------------------------------------- the calculators (forge.py calc ...)

LENGTH_KEYS = ("w", "h", "t", "b", "s")      # keys whose text keeps its unit when read from the command line


def _delay_ps_per_mm(eps_eff):
    return math.sqrt(eps_eff) / C0 * 1e9      # 1 mm takes sqrt(eps_eff) * 3.3356 ps


def _solver():
    """The field solver module, or a clear message when scikit-fem or scipy is missing."""
    try:
        import scipy  # noqa: F401
        import skfem  # noqa: F401
    except ImportError as error:
        raise RuntimeError("the field solver needs scikit-fem and scipy (%s): run  python3 forge.py doctor --install" % error)
    from . import tline2d
    return tline2d


def _memo(function):
    """function with its answers remembered, so a width the search already solved is not solved again."""
    seen = {}

    def inner(x):
        if x not in seen:
            seen[x] = function(x)
        return seen[x]
    return inner


def _search(function, target, low, high, name):
    """The x in [low, high] where function(x) = target; function must fall as x rises. Bisection in log x."""
    top, bottom = function(low), function(high)
    if not bottom <= target <= top:
        raise ValueError("no %s gives %.4g ohm here: between %.4g and %.4g ohm are possible" % (name, target, bottom, top))
    for _ in range(80):
        mid = math.sqrt(low * high)
        if function(mid) > target:
            low = mid
        else:
            high = mid
        if high / low < 1 + 1e-10:
            break
    return math.sqrt(low * high)


def _secant(function, target, x0, lower, upper, tolerance=0.02, name="width"):
    """The x where function(x) = target, by the secant method on ln x (impedance is close to linear in ln width),
    started at x0 and kept inside (lower, upper). Stops when within `tolerance` ohm."""
    low, high = math.log(lower), math.log(upper)

    def miss(u):
        return function(math.exp(u)) - target

    u0 = min(max(math.log(x0), low), high)
    u1 = u0 - 0.1
    f0, f1 = miss(u0), miss(u1)
    for _ in range(12):
        if abs(f1) < tolerance:
            return math.exp(u1)
        if f1 == f0:
            break
        u2 = min(max(u1 - f1 * (u1 - u0) / (f1 - f0), low), high)
        u0, f0, u1, f1 = u1, f1, u2, miss(u2)
    if abs(f1) < tolerance:
        return math.exp(u1)
    raise ValueError("no %s between %.3g and %.3g mm gives %.4g ohm here" % (name, lower, upper, target))


def _one_of(w, z0, what, target_name="z0"):
    if (w is None) == (z0 is None):
        raise ValueError("give exactly one of w (the %s width) and %s (the impedance to design for)" % (what, target_name))


def _number(value, name):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError("%s: cannot read %r as a number" % (name, value))
    if not math.isfinite(number) or number <= 0:
        raise ValueError("%s must be positive, got %r" % (name, value))
    return number


def microstrip(h, er, w=None, z0=None, t=THICKNESS_MM, check=True):
    """Microstrip on top of a substrate of height h (mm): give the width w to get Z0, or z0 to get the width."""
    h, t, er = _positive(h, "h"), _positive(t, "t", allow_zero=True), _er(er)
    _one_of(w, z0, "trace")
    if w is None:
        w = _search(lambda x: microstrip_z0(x, h, er, t)[0], _number(z0, "z0"), 1e-3 * h, 1e3 * h, "width")
    else:
        w = _positive(w, "w")
    z, e = microstrip_z0(w, h, er, t)
    out = dict(formula="Hammerstad and Jensen (1980) with strip thickness; checked against a 2-D field solver",
               w_mm=w, z0_ohm=z, eps_eff=e, delay_ps_per_mm=_delay_ps_per_mm(e))
    warnings = []
    if t / h > 0.2:
        warnings.append("copper is %.0f%% of the substrate height: outside the range of the thickness correction, use the field solver value" % (100 * t / h))
    if not 0.05 <= w / h <= 20:
        warnings.append("w/h = %.3g is outside 0.05 to 20, the range this was checked in" % (w / h))
    if check:
        try:
            found = _solver().line([(h, er)], (-w / 2, w / 2, h, h + t))
        except RuntimeError as error:
            warnings.append(str(error))
        else:
            out.update(z0_field_solver_ohm=found["z0"], eps_eff_field_solver=found["eps_eff"],
                       agreement_pct=(z / found["z0"] - 1) * 100)
            if abs(out["agreement_pct"]) > 2.0:
                warnings.append("formula and field solver differ by %.1f%%: trust the field solver" % out["agreement_pct"])
    out["warnings"] = "; ".join(warnings) or None
    out["note"] = ("Bare trace, lossless, quasi-static. Solder mask over the trace lowers Z0 by roughly 1 to 3 ohm; etching leaves "
                   "the trace wider at the bottom. Give the fab the impedance and the stackup and let them adjust the width.")
    return out


def stripline(b, er, w=None, z0=None, t=THICKNESS_MM):
    """Stripline centred between two planes b apart (mm), one dielectric of permittivity er: give w to get Z0, or z0 to get w.
    The copper thickness is included by the field solver; the exact thin-strip formula (Cohn) is shown beside it."""
    b, t, er = _positive(b, "b"), _positive(t, "t", allow_zero=True), _er(er)
    if t >= b:
        raise ValueError("t must be smaller than the plane spacing b")
    _one_of(w, z0, "trace")
    tline2d = _solver()

    @_memo
    def solved(width):
        return tline2d.line([(b, er)], (-width / 2, width / 2, (b - t) / 2, (b + t) / 2), ymax=b)["z0"]

    if w is None:
        target = _number(z0, "z0")
        lowered = 1.0 - min(2.0 * t / b, 0.5)          # copper lowers Z0 by roughly 2 t/b: start the search where that puts it
        start = _search(lambda x: stripline_z0(x, b, er), target / lowered, 1e-3 * b, 1e2 * b, "width")
        w = _secant(solved, target, start, 0.01 * b, 20 * b)
    else:
        w = _positive(w, "w")
    z, thin = solved(w), stripline_z0(w, b, er)
    return {"formula": "2-D field solver including copper thickness (Cohn's exact thin-strip formula alongside)",
            "w_mm": w, "z0_ohm": z, "z0_thin_strip_formula_ohm": thin, "eps_eff": er,
            "delay_ps_per_mm": _delay_ps_per_mm(er), "thickness_effect_pct": (z / thin - 1) * 100,
            "note": "One dielectric of permittivity er between the planes (prepreg and core differ slightly: use their average, "
                    "weighted by thickness). Lossless, quasi-static. Etching makes the trace trapezoidal; ask the fab."}


def coplanar(h, er, s, w=None, z0=None, t=THICKNESS_MM):
    """Coplanar waveguide with a ground plane under a substrate of height h (mm); gap s to the coplanar grounds on each
    side. Give the width w to get Z0, or z0 to get the width."""
    h, s, t, er = _positive(h, "h"), _positive(s, "s"), _positive(t, "t", allow_zero=True), _er(er)
    _one_of(w, z0, "centre strip")
    tline2d = _solver()

    @_memo
    def solved(width):
        span = max(width + 2 * s, h)
        reach = 15.0 * span
        grounds = [(-reach, -width / 2 - s, h, h + t), (width / 2 + s, reach, h, h + t)]
        return tline2d.line([(h, er)], (-width / 2, width / 2, h, h + t), grounds=grounds, xmax=reach, ymax=h + reach)

    if w is None:
        target = _number(z0, "z0")
        start = _search(lambda x: coplanar_z0(x, s, h, er)[0], target, 1e-3 * s, 1e3 * s, "width")
        w = _secant(lambda x: solved(x)["z0"], target, start, 0.01 * s, 100 * s)
    else:
        w = _positive(w, "w")
    found = solved(w)
    thin, eps_thin = coplanar_z0(w, s, h, er)
    return {"formula": "2-D field solver including copper thickness (conformal-mapping formula for thin conductors alongside)",
            "w_mm": w, "z0_ohm": found["z0"], "eps_eff": found["eps_eff"], "delay_ps_per_mm": _delay_ps_per_mm(found["eps_eff"]),
            "z0_thin_conductor_formula_ohm": thin, "eps_eff_thin_conductor_formula": eps_thin,
            "note": "Ground plane under the substrate (CPWG); stitch the coplanar grounds to it with vias about every lambda/20 or closer, "
                    "or the plane-to-pour modes ruin the line. Lossless, quasi-static."}


def _pair_start(kind, h, er, s, t, zdiff):
    """A first guess of the trace width from the IPC-2141 approximations, Zdiff = 2 Z0 (1 - a exp(-c s/h)). It only
    starts the search, which the field solver then finishes."""
    try:
        if kind == "stripline":
            single = zdiff / 2.0 / (1.0 - 0.347 * math.exp(-2.9 * s / h)) / (1.0 - min(2.0 * t / h, 0.5))
            return _search(lambda x: stripline_z0(x, h, er), single, 1e-3 * h, 1e2 * h, "width")
        single = zdiff / 2.0 / (1.0 - 0.48 * math.exp(-0.96 * s / h))
        return _search(lambda x: microstrip_z0(x, h, er, t)[0], single, 1e-3 * h, 1e3 * h, "width")
    except ValueError:
        return 0.5 * h


def _pair(kind, h, er, s, w, zdiff, t):
    h, s, t, er = _positive(h, "b" if kind == "stripline" else "h"), _positive(s, "s"), _positive(t, "t", allow_zero=True), _er(er)
    if kind == "stripline" and t >= h:
        raise ValueError("t must be smaller than the plane spacing b")
    _one_of(w, zdiff, "trace", "zdiff")
    tline2d = _solver()

    @_memo
    def solved(width):
        if kind == "stripline":
            left = (-s / 2 - width, -s / 2, (h - t) / 2, (h + t) / 2)
            right = (s / 2, s / 2 + width, (h - t) / 2, (h + t) / 2)
            return tline2d.pair([(h, er)], left, right, ymax=h)
        left, right = (-s / 2 - width, -s / 2, h, h + t), (s / 2, s / 2 + width, h, h + t)
        return tline2d.pair([(h, er)], left, right)

    if w is None:
        target = _number(zdiff, "zdiff")
        w = _secant(lambda x: 2 * solved(x)["z_odd"], target, _pair_start(kind, h, er, s, t, target),
                    0.02 * h, 20.0 * h, tolerance=0.05)
    else:
        w = _positive(w, "w")
    r = solved(w)
    z_even, z_odd = r["z_even"], r["z_odd"]
    return {"formula": "2-D field solver, even and odd mode of two equal coupled traces",
            "w_mm": w, "spacing_mm": s, "z_diff_ohm": 2 * z_odd, "z_common_ohm": z_even / 2,
            "z_odd_ohm": z_odd, "z_even_ohm": z_even, "coupling": (z_even - z_odd) / (z_even + z_odd),
            "delay_odd_ps_per_mm": _delay_ps_per_mm(r["eps_odd"]), "delay_even_ps_per_mm": _delay_ps_per_mm(r["eps_even"]),
            "note": "Edge-coupled pair. Z_diff = 2 Z_odd. Lossless, quasi-static; mixed-dielectric microstrip has different odd and even "
                    "delays, so skew between pair members is not the only source of mode conversion."}


def diff_microstrip(h, er, s, w=None, zdiff=None, t=THICKNESS_MM):
    """Edge-coupled differential pair on top of a substrate of height h (mm), spacing s between the traces:
    give the width w to get the impedances, or zdiff to get the width."""
    return _pair("microstrip", h, er, s, w, zdiff, t)


def diff_stripline(b, er, s, w=None, zdiff=None, t=THICKNESS_MM):
    """Edge-coupled differential pair centred between two planes b apart (mm), spacing s between the traces."""
    return _pair("stripline", b, er, s, w, zdiff, t)
