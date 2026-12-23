"""Pipe pressure drop, convection coefficients and the surface temperature of a box, from textbook correlations.

Units: lengths in mm (metres where the name says so), flow in mL/min, velocity in m/s, temperature in deg C, power in W.
Fluids: dry air and liquid water, both at 1 atm. Their properties come from tables made with CoolProp 8.1 (IAPWS-95 for
water, Lemmon et al. for air) and interpolated between the rows; CoolProp is not needed to run this.

Correlations, each with the range it was fitted in (natural convection is good to about 20%, the others to about 10%):
  pipe friction        64/Re in laminar flow (Hagen-Poiseuille), Colebrook-White in turbulent flow (the Moody chart)
  natural, vertical    Churchill and Chu (1975), their equation for every Rayleigh number
  natural, horizontal  McAdams, as given in Incropera: hot face up or cold face down 0.54 Ra^(1/4), 0.15 Ra^(1/3); the other way 0.27 Ra^(1/4)
  forced, flat plate   Pohlhausen's laminar solution, and 0.037 Re^(4/5) - 871 once the boundary layer turns turbulent
  forced, in a tube    Nu = 3.66 (wall at constant temperature) or 4.36 (constant heat flux) when laminar; Gnielinski when turbulent

No correlation here jumps: the enclosure solve searches for the temperature that balances the power, and across a jump there
may be none.
"""
import bisect
import math

G = 9.80665                 # m/s^2
SIGMA = 5.670374419e-8      # Stefan-Boltzmann constant, W/(m^2 K^4)
R_AIR = 287.05              # specific gas constant of dry air, J/(kg K)
P_ATM = 101325.0            # Pa

# deg C, density kg/m3, viscosity Pa s, conductivity W/(m K), heat capacity J/(kg K), expansion coefficient 1/K: water at 1 atm
_WATER = [
    (1, 999.90, 1.7310e-03, 0.5582, 4216.1, -4.986e-05),
    (5, 999.97, 1.5182e-03, 0.5678, 4205.0, 1.604e-05),
    (10, 999.70, 1.3059e-03, 0.5788, 4195.2, 8.793e-05),
    (15, 999.10, 1.1376e-03, 0.5888, 4188.5, 1.508e-04),
    (20, 998.21, 1.0016e-03, 0.5980, 4184.1, 2.068e-04),
    (25, 997.05, 8.9002e-04, 0.6065, 4181.3, 2.573e-04),
    (30, 995.65, 7.9722e-04, 0.6144, 4179.8, 3.034e-04),
    (35, 994.03, 7.1913e-04, 0.6217, 4179.3, 3.459e-04),
    (40, 992.22, 6.5273e-04, 0.6285, 4179.4, 3.855e-04),
    (45, 990.21, 5.9577e-04, 0.6348, 4180.1, 4.226e-04),
    (50, 988.04, 5.4652e-04, 0.6406, 4181.3, 4.578e-04),
    (55, 985.69, 5.0362e-04, 0.6460, 4183.0, 4.912e-04),
    (60, 983.20, 4.6604e-04, 0.6510, 4185.0, 5.233e-04),
    (65, 980.55, 4.3290e-04, 0.6556, 4187.3, 5.541e-04),
    (70, 977.76, 4.0355e-04, 0.6598, 4190.1, 5.840e-04),
    (75, 974.84, 3.7742e-04, 0.6636, 4193.2, 6.130e-04),
    (80, 971.79, 3.5405e-04, 0.6670, 4196.8, 6.414e-04),
    (85, 968.61, 3.3308e-04, 0.6701, 4200.7, 6.692e-04),
    (90, 965.31, 3.1418e-04, 0.6728, 4205.2, 6.966e-04),
    (95, 961.89, 2.9709e-04, 0.6752, 4210.2, 7.237e-04),
    (99, 959.07, 2.8457e-04, 0.6768, 4214.5, 7.453e-04),
]
# deg C, density kg/m3, viscosity Pa s, conductivity W/(m K), heat capacity J/(kg K): dry air at 1 atm
_AIR = [
    (-20, 1.3956, 1.6201e-05, 0.02281, 1005.5),
    (-10, 1.3424, 1.6714e-05, 0.02359, 1005.6),
    (0, 1.2931, 1.7218e-05, 0.02436, 1005.7),
    (10, 1.2472, 1.7716e-05, 0.02512, 1005.9),
    (20, 1.2046, 1.8206e-05, 0.02587, 1006.1),
    (30, 1.1647, 1.8689e-05, 0.02662, 1006.5),
    (40, 1.1274, 1.9165e-05, 0.02735, 1006.9),
    (50, 1.0925, 1.9635e-05, 0.02808, 1007.4),
    (60, 1.0596, 2.0099e-05, 0.02880, 1008.0),
    (80, 0.9995, 2.1009e-05, 0.03023, 1009.5),
    (100, 0.9459, 2.1896e-05, 0.03162, 1011.2),
    (120, 0.8977, 2.2763e-05, 0.03299, 1013.3),
    (150, 0.8340, 2.4027e-05, 0.03500, 1017.1),
    (200, 0.7458, 2.6046e-05, 0.03825, 1025.0),
]


def _row(table, t_c, name):
    """The two table rows around t_c and the fraction of the way between them."""
    low, high = table[0][0], table[-1][0]
    if not low <= t_c <= high:
        raise ValueError("%s properties are tabulated from %g to %g C, got %g C" % (name, low, high, t_c))
    temps = [r[0] for r in table]
    i = min(max(bisect.bisect_right(temps, t_c) - 1, 0), len(table) - 2)
    return table[i], table[i + 1], (t_c - table[i][0]) / (table[i + 1][0] - table[i][0])


def _properties(rho, mu, k, cp, beta):
    return {"rho": rho, "mu": mu, "k": k, "cp": cp, "beta": beta, "pr": mu * cp / k, "nu": mu / rho, "alpha": k / (rho * cp)}


def water(t_c):
    """Liquid water at 1 atm, 1 to 99 C: rho, mu, k, cp, beta, Prandtl number, nu and alpha (SI units)."""
    a, b, f = _row(_WATER, float(t_c), "water")
    mix = [a[j] + f * (b[j] - a[j]) for j in range(6)]
    mu = math.exp(math.log(a[2]) + f * (math.log(b[2]) - math.log(a[2])))        # viscosity is close to linear in ln mu
    return _properties(mix[1], mu, mix[3], mix[4], mix[5])


def air(t_c, p_pa=P_ATM):
    """Dry air, -20 to 200 C: density from the ideal gas law at pressure p_pa, the rest from the 1 atm table; beta = 1/T."""
    t_c = float(t_c)
    a, b, f = _row(_AIR, t_c, "air")
    mix = [a[j] + f * (b[j] - a[j]) for j in range(5)]
    kelvin = t_c + 273.15
    return _properties(p_pa / (R_AIR * kelvin), mix[2], mix[3], mix[4], 1.0 / kelvin)


def properties(fluid, t_c):
    name = str(fluid).strip().lower()
    if name == "air":
        return air(t_c)
    if name == "water":
        return water(t_c)
    raise ValueError("fluid must be air or water, got %r" % (fluid,))


def _positive(value, name, allow_zero=False):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError("%s: cannot read %r as a number" % (name, value))
    if not math.isfinite(number) or number < 0 or (number == 0 and not allow_zero):
        raise ValueError("%s must be %s, got %r" % (name, "zero or more" if allow_zero else "positive", value))
    return number


def _number(value, name):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError("%s: cannot read %r as a number" % (name, value))
    if not math.isfinite(number):
        raise ValueError("%s must be a finite number, got %r" % (name, value))
    return number


# ---------------------------------------------------------------- pipe flow

def colebrook(reynolds, relative_roughness):
    """Darcy friction factor from the Colebrook-White equation 1/sqrt(f) = -2 log10(e/(3.7 D) + 2.51 / (Re sqrt(f))),
    solved by Newton's method on x = 1/sqrt(f) from the Haaland estimate."""
    rel = relative_roughness / 3.7
    x = -1.8 * math.log10(rel ** 1.11 + 6.9 / reynolds)
    for _ in range(60):
        inside = rel + 2.51 * x / reynolds
        residual = x + 2.0 * math.log10(inside)
        slope = 1.0 + 2.0 / math.log(10.0) * (2.51 / reynolds) / inside
        x -= residual / slope
        if abs(residual / slope) < 1e-13:
            break
    return 1.0 / (x * x)


def pipe(d_mm, length_m, flow_ml_min=None, velocity_m_s=None, fluid="water", temp_c=20.0, rough_mm=0.0015, k_minor=0.0):
    """Pressure drop of a straight round pipe or tube: give the flow (mL/min) or the mean velocity (m/s).
    rough_mm is the wall roughness (drawn tubing and smooth plastic 0.0015, commercial steel 0.045); k_minor is the sum of
    the loss coefficients of bends, valves and entrances (a 90 degree elbow 0.3 to 1, a sharp entrance 0.5, an exit into a tank 1)."""
    d = _positive(d_mm, "d_mm") * 1e-3
    length = _positive(length_m, "length_m")
    rough = _positive(rough_mm, "rough_mm", allow_zero=True) * 1e-3
    k_minor = _positive(k_minor, "k_minor", allow_zero=True)
    if (flow_ml_min is None) == (velocity_m_s is None):
        raise ValueError("give exactly one of flow_ml_min (the flow) and velocity_m_s (the mean velocity)")
    area = math.pi * d * d / 4.0
    if velocity_m_s is None:
        q = _positive(flow_ml_min, "flow_ml_min") * 1e-6 / 60.0
        v = q / area
    else:
        v = _positive(velocity_m_s, "velocity_m_s")
        q = v * area
    p = properties(fluid, _number(temp_c, "temp_c"))
    re = p["rho"] * v * d / p["mu"]
    warnings = []
    if re < 2300.0:
        regime, f, method = "laminar", 64.0 / re, "64/Re (Hagen-Poiseuille)"
    else:
        f, method = colebrook(re, rough / d), "Colebrook-White"
        if re <= 4000.0:
            regime = "transitional"
            warnings.append("Re %.0f is between 2300 and 4000, where the flow may be laminar or turbulent: the turbulent friction "
                            "factor is used, which is the larger; the laminar one would be %.4g" % (re, 64.0 / re))
        else:
            regime = "turbulent"
    dynamic = p["rho"] * v * v / 2.0
    dp_friction, dp_minor = f * length / d * dynamic, k_minor * dynamic
    dp = dp_friction + dp_minor
    developing = 0.05 * re * d if regime == "laminar" else 4.4 * re ** (1.0 / 6.0) * d
    if length < developing:
        warnings.append("the flow is still developing over the first %.0f mm, and this tube is %.0f mm: the pressure drop is a "
                        "little higher than a fully developed flow gives" % (developing * 1e3, length * 1e3))
    if str(fluid).strip().lower() == "air" and dp > 0.1 * P_ATM:
        warnings.append("the pressure drop is over 10%% of atmospheric: air expands along the tube and this treats it as incompressible")
    if rough / d > 0.05:
        warnings.append("relative roughness %.3g is above 0.05, the top of the Moody chart" % (rough / d))
    return {"formula": "dp = (f L / D + K) rho v^2 / 2;  " + method,
            "velocity_m_s": v, "flow_ml_min": q * 6e7, "reynolds": re, "regime": regime, "friction_factor": f,
            "dp_pa": dp, "dp_kpa": dp / 1e3, "dp_friction_pa": dp_friction, "dp_minor_pa": dp_minor,
            "head_m": dp / (p["rho"] * G), "hydraulic_power_mw": dp * q * 1e3, "entrance_length_mm": developing * 1e3,
            "density_kg_m3": p["rho"], "viscosity_pa_s": p["mu"], "warnings": "; ".join(warnings) or None,
            "note": "Straight tube, incompressible, no elevation change (add rho g h for a vertical rise). Add the loss coefficients "
                    "of bends, valves and entrances as k_minor. Fluid at 1 atm."}


# ---------------------------------------------------------------- convection

def nusselt_vertical(ra, pr):
    """Churchill and Chu (1975), an isothermal vertical plate, their equation for the whole range of Ra. Their second equation,
    for laminar flow only (0.68 + 0.670 Ra^(1/4) / [...]^(4/9)), is a little more accurate there but would meet this one in a
    jump of a third at Ra = 1e9; between Ra = 1e4 and 1e7 the two differ by under 8%."""
    shape = 1.0 + (0.492 / pr) ** (9.0 / 16.0)
    return (0.825 + 0.387 * ra ** (1.0 / 6.0) / shape ** (8.0 / 27.0)) ** 2


def nusselt_horizontal(ra, strong):
    """McAdams, an isothermal horizontal plate: strong = hot face up or cold face down, otherwise the weak side. The strong
    side's two laws are joined where they cross (Ra 4.7e6), not at 1e7, where they are 6% apart."""
    if not strong:
        return 0.27 * ra ** 0.25
    return max(0.54 * ra ** 0.25, 0.15 * ra ** (1.0 / 3.0))


def nusselt_plate(re, pr):
    """Average Nusselt number over a flat plate of length L in a parallel stream: Pohlhausen laminar, mixed beyond Re = 5e5."""
    if re <= 5e5:
        return 0.664 * re ** 0.5 * pr ** (1.0 / 3.0)
    return (0.037 * re ** 0.8 - 871.0) * pr ** (1.0 / 3.0)


def nusselt_gnielinski(re, pr):
    f = (0.790 * math.log(re) - 1.64) ** -2
    return f / 8.0 * (re - 1000.0) * pr / (1.0 + 12.7 * math.sqrt(f / 8.0) * (pr ** (2.0 / 3.0) - 1.0))


def convection(mode, length_mm, t_fluid_c, t_surface_c=None, velocity_m_s=None, fluid="air", wall="temperature"):
    """Heat-transfer coefficient h of a surface in air or water.
    mode: vertical | horizontal_up | horizontal_down (natural convection; t_surface_c is needed; horizontal_up means the
          surface faces up) | plate (forced flow along a flat plate) | pipe (forced flow inside a tube); the last two need velocity_m_s
    length_mm: the height of a vertical wall, A/P of a horizontal plate (plan area over perimeter), the length of the plate
          along the flow, or the inside diameter of the tube
    wall: for laminar flow in a tube, temperature (Nu 3.66) or flux (Nu 4.36)."""
    mode = str(mode).strip().lower()
    if mode not in ("vertical", "horizontal_up", "horizontal_down", "plate", "pipe"):
        raise ValueError("mode must be vertical, horizontal_up, horizontal_down, plate or pipe, got %r" % (mode,))
    length = _positive(length_mm, "length_mm") * 1e-3
    t_inf = _number(t_fluid_c, "t_fluid_c")
    natural = mode in ("vertical", "horizontal_up", "horizontal_down")
    if natural and t_surface_c is None:
        raise ValueError("%s needs t_surface_c, the surface temperature" % mode)
    if not natural and velocity_m_s is None:
        raise ValueError("%s needs velocity_m_s, the speed of the stream" % mode)
    if natural and velocity_m_s is not None:
        raise ValueError("%s is natural convection, in still fluid: velocity_m_s is for the forced modes (plate, pipe)" % mode)
    t_surf = t_inf if t_surface_c is None else _number(t_surface_c, "t_surface_c")
    if str(fluid).strip().lower() == "water":
        if t_surf >= 100.0:
            raise ValueError("water at 1 atm boils on a %g C surface: boiling heat transfer is not covered" % t_surf)
        if natural and min(t_surf, t_inf) < 5.0:        # the expansion coefficient changes sign just above 4 C
            raise ValueError("water is densest near 4 C, so near there its buoyancy is not what these correlations assume: "
                             "keep both temperatures at 5 C or more")
    # outside a tube the properties are those halfway between surface and stream (the film); inside, those of the stream
    at = t_inf if mode == "pipe" else (t_surf + t_inf) / 2.0
    p = properties(fluid, at)
    warnings = []
    out = {}
    if natural:
        dt = abs(t_surf - t_inf)
        if dt == 0:
            raise ValueError("the surface and the fluid are at the same temperature: there is no natural convection")
        ra = G * p["beta"] * dt * length ** 3 / (p["nu"] * p["alpha"])
        out["rayleigh"] = ra
        if mode == "vertical":
            nu, name = nusselt_vertical(ra, p["pr"]), "Churchill and Chu (vertical plate)"
            if ra < 1.0:
                warnings.append("Ra %.2g is below 1: the correlation is not meant for a boundary layer this thin" % ra)
        else:
            strong = (mode == "horizontal_up") == (t_surf > t_inf)             # hot face up, or cold face down
            nu = nusselt_horizontal(ra, strong)
            name = "McAdams (horizontal plate, %s side)" % ("strong" if strong else "weak")
            low, high = (1e4, 1e11) if strong else (1e5, 1e10)
            if not low <= ra <= high:
                warnings.append("Ra %.3g is outside %.0e to %.0e, the range this correlation was fitted in: h is an estimate"
                                % (ra, low, high))
    elif mode == "plate":
        v = _positive(velocity_m_s, "velocity_m_s")
        re = v * length / p["nu"]
        out["reynolds"] = re
        nu = nusselt_plate(re, p["pr"])
        name = "Pohlhausen (laminar plate)" if re <= 5e5 else "mixed laminar and turbulent plate"
        if p["pr"] < 0.6:
            warnings.append("Pr %.2f is below 0.6, the range of the plate correlations" % p["pr"])
        if re > 1e8:
            warnings.append("Re %.3g is above 1e8, the range of the plate correlation" % re)
    else:
        v = _positive(velocity_m_s, "velocity_m_s")
        re = v * length / p["nu"]
        out["reynolds"] = re
        wall = str(wall).strip().lower()
        if wall not in ("temperature", "flux"):
            raise ValueError("wall must be temperature or flux, got %r" % (wall,))
        laminar = 3.66 if wall == "temperature" else 4.36
        if re < 2300.0:
            nu, name = laminar, "fully developed laminar tube flow, wall at constant %s" % wall
            warnings.append("fully developed flow only: in the first %.0f mm of the tube h is higher"
                            % (0.05 * re * p["pr"] * length * 1e3))
        else:
            nu, name = nusselt_gnielinski(re, p["pr"]), "Gnielinski (turbulent tube flow)"
            if re > 5e6:
                warnings.append("Re %.3g is above 5e+06, the range of Gnielinski's correlation" % re)
            exponent = 0.4 if t_surf >= t_inf else 0.3
            out["nusselt_dittus_boelter"] = 0.023 * re ** 0.8 * p["pr"] ** exponent
            if re < 4000.0:
                nu = min(nu, laminar)
                name = "transitional: the lower of laminar and Gnielinski"
                warnings.append("Re %.0f is between 2300 and 4000: h is uncertain, the lower value is shown" % re)
    result = {"formula": "h = Nu k / L;  " + name, "h_w_m2k": nu * p["k"] / length, "nusselt": nu}
    result.update(out)
    result.update(prandtl=p["pr"], property_temp_c=at, correlation=name, warnings="; ".join(warnings) or None,
                  note="Isothermal surface, clean and unobstructed. Natural convection correlations scatter by about 20%, forced "
                       "ones by about 10%. In still air add radiation: h_rad is about 4 eps sigma T^3, 5 to 7 W/(m2 K) at eps 0.9.")
    return result


def radiation_h(t_surface_c, t_ambient_c, emissivity):
    """Linearised radiation coefficient eps sigma (Ts^2 + Ta^2)(Ts + Ta), W/(m2 K), to surroundings at the ambient temperature."""
    ts, ta = t_surface_c + 273.15, t_ambient_c + 273.15
    return emissivity * SIGMA * (ts * ts + ta * ta) * (ts + ta)


def _face_h(kind, length, t_surface, t_ambient):
    """Natural convection h of one face of a box in air; kind is vertical, up or down (the way the face looks)."""
    p = air((t_surface + t_ambient) / 2.0)
    dt = t_surface - t_ambient
    if dt <= 0:
        return 0.0
    ra = G * p["beta"] * dt * length ** 3 / (p["nu"] * p["alpha"])
    if kind == "vertical":
        nu = nusselt_vertical(ra, p["pr"])
    else:
        nu = nusselt_horizontal(ra, strong=(kind == "up"))                    # a warm box: the top is the strong side
    return nu * p["k"] / length


def enclosure(width_mm, depth_mm, height_mm, power_w, t_ambient_c=25.0, emissivity=0.9, bottom="exposed"):
    """Outside surface temperature of a sealed box in still air that must lose power_w through its walls, by natural
    convection and radiation. bottom: exposed (the box is raised on feet) or insulated (it stands on a surface that passes no heat)."""
    w, d, h = (_positive(v, n) * 1e-3 for v, n in ((width_mm, "width_mm"), (depth_mm, "depth_mm"), (height_mm, "height_mm")))
    power = _positive(power_w, "power_w")
    ta = _number(t_ambient_c, "t_ambient_c")
    eps = _positive(emissivity, "emissivity", allow_zero=True)
    if eps > 1.0:
        raise ValueError("emissivity must be between 0 and 1, got %r" % (emissivity,))
    bottom = str(bottom).strip().lower()
    if bottom not in ("exposed", "insulated"):
        raise ValueError("bottom must be exposed or insulated, got %r" % (bottom,))
    plan = w * d / (2.0 * (w + d))
    faces = [("top", "up", plan, w * d), ("sides", "vertical", h, 2.0 * (w + d) * h)]
    if bottom == "exposed":
        faces.append(("bottom", "down", plan, w * d))

    def split(ts):
        """Heat lost by convection and by radiation (W), and the convection coefficient of each face, at surface temperature ts."""
        h_rad = radiation_h(ts, ta, eps)
        conv, rad, detail = 0.0, 0.0, {}
        for name, kind, length, area in faces:
            hc = _face_h(kind, length, ts, ta)
            conv += area * hc * (ts - ta)
            rad += area * h_rad * (ts - ta)
            detail[name] = hc
        return conv, rad, detail, h_rad

    low, high = ta + 1e-6, 250.0
    if sum(split(high)[:2]) < power:
        raise ValueError("%g W would take this box above 250 C: it needs more surface or a heat path, and the correlations stop there" % power)
    for _ in range(100):
        mid = (low + high) / 2.0
        if sum(split(mid)[:2]) < power:
            low = mid
        else:
            high = mid
    ts = (low + high) / 2.0
    conv, rad, detail, h_rad = split(ts)
    area_total = sum(f[3] for f in faces)
    return {"formula": "P = sum of A (h_conv + h_rad) (Ts - Ta) over the faces; Churchill-Chu on the sides, McAdams top and bottom",
            "t_surface_c": ts, "rise_k": ts - ta, "convection_w": conv, "radiation_w": rad,
            "h_conv_top_w_m2k": detail["top"], "h_conv_sides_w_m2k": detail["sides"],
            "h_conv_bottom_w_m2k": detail.get("bottom"), "h_radiation_w_m2k": h_rad,
            "area_m2": area_total, "mean_h_total_w_m2k": power / (area_total * (ts - ta)),
            "note": "The outside skin, taken as one uniform temperature, in still air with surroundings at the ambient temperature. "
                    "The air and parts inside run hotter: add their thermal resistance. Real boxes vary by 20% or more; a "
                    "bare shiny metal skin (emissivity 0.05 to 0.1) radiates very little; anodised, painted and plastic ones (0.8 to 0.95) "
                    "radiate well."}
