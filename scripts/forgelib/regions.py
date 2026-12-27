"""Region selectors: which boundary triangles of a shape a design.py means (references/simulation-playbook.md, section 3).
The FEM picks loads and supports with them, and the flow cases pick inlets and outlets."""
import numpy as np

_AXIS_VECTORS = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}


def normal_vector(spec):
    """A region 'normal' is a 3-vector such as [0, 0, 1], or an axis shorthand such as "+z" or "-x"."""
    if isinstance(spec, str):
        text = spec.strip().lower()
        sign = -1.0 if text.startswith("-") else 1.0
        axis = text.lstrip("+-")
        if axis not in _AXIS_VECTORS:
            raise ValueError('region normal %r: use a 3-vector such as [0, 0, 1] or an axis such as "+z" or "-x"' % (spec,))
        return sign * np.array(_AXIS_VECTORS[axis])
    vec = np.array(spec, float)
    if vec.shape != (3,) or not np.linalg.norm(vec) > 0:
        raise ValueError("region normal %r: need a non-zero 3-vector such as [0, 0, 1]" % (spec,))
    return vec


def mask(points, region, normals=None, tol=1e-6):
    """Which of the n items the region picks. points: (3 coordinates, k points, n items); an item matches when ALL its points
    do. normals: (3, n) unit normals, needed by the "normal" key."""
    n = points.shape[2]
    if region is None or region == "all":
        return np.ones(n, bool)
    if not isinstance(region, dict):
        raise TypeError("region must be a dict, 'all' or None, got %r" % (region,))
    t = tol + float(region.get("tol", 0.0))
    m = np.ones(n, bool)
    if "box" in region:
        lo, hi = region["box"]
        for ax in range(3):
            m &= np.all((points[ax] >= lo[ax] - t) & (points[ax] <= hi[ax] + t), axis=0)
    if "plane" in region:
        pl = region["plane"]
        ax = "xyz".index(pl["axis"])
        m &= np.all(np.abs(points[ax] - float(pl["at"])) <= t, axis=0)
    if "cyl" in region:
        c = region["cyl"]
        ax = "xyz".index(c.get("axis", "z"))
        o = [i for i in range(3) if i != ax]
        r = np.hypot(points[o[0]] - c["center"][0], points[o[1]] - c["center"][1])
        m &= np.all(r <= c["r"] + t, axis=0)
        if "r_min" in c:
            m &= np.all(r >= c["r_min"] - t, axis=0)
        if "range" in c:
            m &= np.all((points[ax] >= c["range"][0] - t) & (points[ax] <= c["range"][1] + t), axis=0)
    if "normal" in region and normals is not None:
        nv = normal_vector(region["normal"])
        nv = nv / np.linalg.norm(nv)
        m &= (nv @ normals) >= np.cos(np.radians(region.get("angle", 25.0)))
    for sub in region.get("not", []):
        m &= ~mask(points, sub, normals, tol)
    return m
