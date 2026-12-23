"""Material database lookup. Solver units: mm, N, MPa, tonne, s, W, K."""
import json
import os

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "materials.json")


def database():
    with open(_PATH) as f:
        raw = json.load(f)
    return {k: v for k, v in raw.items() if not k.startswith("_")}


def resolve(spec):
    """Turn a material name ("Al6061-T6") or a dict into solver-unit properties.

    A dict may carry {"base": "PLA", "yield_MPa": 30} to override single values, or give
    all of E_GPa, nu, density_kgm3 (and optionally yield_MPa, k_WmK, cp_JkgK) itself.
    """
    db = database()
    if isinstance(spec, str):
        if spec not in db:
            raise KeyError("unknown material %r; known: %s" % (spec, ", ".join(sorted(db))))
        m = dict(db[spec])
        m["name"] = spec
    elif isinstance(spec, dict):
        m = {}
        if "base" in spec:
            m.update(db[spec["base"]])
        m.update({k: v for k, v in spec.items() if k != "base"})
        m.setdefault("name", spec.get("base", "custom"))
    else:
        raise TypeError("material must be a name or a dict")
    for need in ("E_GPa", "nu", "density_kgm3"):
        if need not in m:
            raise KeyError("material %r lacks %s" % (m.get("name"), need))
    if not (float(m["E_GPa"]) > 0 and float(m["density_kgm3"]) > 0 and -1.0 < float(m["nu"]) < 0.5):
        raise ValueError("material %r: E_GPa and density_kgm3 must be positive and nu below 0.5 (rubber-like materials: 0.49 at most)"
                         % m.get("name"))
    out = dict(m)
    out["E"] = float(m["E_GPa"]) * 1e3               # MPa
    out["nu"] = float(m["nu"])
    out["rho"] = float(m["density_kgm3"]) * 1e-12     # tonne/mm^3
    out["yield"] = float(m["yield_MPa"]) if m.get("yield_MPa") else None
    out["k"] = float(m.get("k_WmK", 0.0)) * 1e-3     # W/(mm K)
    out["cp"] = float(m.get("cp_JkgK", 0.0))          # J/(kg K)
    return out
