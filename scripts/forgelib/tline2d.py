"""Two-dimensional quasi-static field solver for transmission-line cross-sections.

Solves Laplace's equation, div(eps grad phi) = 0, on the cross-section of a PCB trace with finite elements, for the
capacitance matrix per unit length with and without the dielectric. From those: the characteristic impedance
Z0 = eta0 / sqrt(C C_air) and the effective permittivity eps_eff = C / C_air of a quasi-TEM line, and the even and odd
modes of a coupled pair. Copper is a perfect conductor of any thickness; dielectrics are lossless layers.

It answers "what impedance does THIS stackup give" for geometries the closed formulas do not cover (thick traces,
coupled pairs, asymmetric stripline) and is the independent reference the closed formulas in tline.py are tested against.
Quasi-static means no dispersion, no loss and no vias or connectors: above a few GHz, or for anything that is not a
uniform line, a 3-D solver is needed (references/pcb.md).
"""
import numpy as np

ETA0 = 376.730313668          # impedance of free space, ohm (CODATA 2018)
C0 = 299792458.0              # speed of light, m/s


def _axis(low, high, fixed, edges, s0, near, grow=1.4, far=1.3):
    """Mesh lines along one axis: the fixed coordinates, fine spacing s0 at each edge growing away from it, a uniform
    spacing `near` between features and geometrically growing spacing out to the wall."""
    inner = [v for v in list(fixed) + list(edges) if low <= v <= high]
    pts = {round(low, 9), round(high, 9)} | {round(v, 9) for v in inner}
    for e in edges:
        for sign in (-1, 1):
            distance, step = 0.0, s0
            while step < near:
                distance += step
                if low < e + sign * distance < high:
                    pts.add(round(e + sign * distance, 9))
                step *= grow
    lo, hi = min(inner), max(inner)
    for start, direction, wall in ((lo, -1, low), (hi, 1, high)):
        position, step = start, near
        while (wall - position) * direction > 1e-9:
            position += direction * step
            pts.add(round(wall if (position - wall) * direction >= 0 else position, 9))
            step *= far
    pts = sorted(pts)
    out = [pts[0]]
    for a, b in zip(pts, pts[1:]):
        if lo - 1e-9 <= a and b <= hi + 1e-9 and b - a > near * 1.5:
            out.extend(_fill(a, b, near, far, 3.0 * near))
        out.append(b)
    return np.array(out)


def _fill(a, b, first, grow, cap):
    """Points strictly between a and b: spacing `first` at both ends, growing by `grow` toward the middle up to `cap`."""
    left, right, l, r, sl, sr = [], [], a, b, first, first
    while r - l > sl + sr:
        l += sl
        left.append(l)
        sl = min(sl * grow, cap)
        if r - l > sl + sr:
            r -= sr
            right.append(r)
            sr = min(sr * grow, cap)
    return left + right[::-1]


def solve(layers, conductors, grounds=(), xmax=None, ymax=None, fine=2.0, dielectric=True):
    """Capacitance matrix per unit length, in units of eps0 (multiply by 8.854e-12 F/m), of N conductors.

    layers:      (thickness_mm, er) from the bottom plane at y = 0 upwards; air (er = 1) fills the rest up to ymax
    conductors:  (x0, x1, y0, y1) rectangles in mm, numbered in the order given; each is raised to 1 V in turn
    grounds:     further grounded rectangles in the same form (coplanar ground)
    xmax, ymax:  half width and height of the grounded box; default far away. Set ymax to the plane spacing for a stripline
    fine:        mesh refinement factor; 2 (default, 0.3 s) is within about 0.2% of exact results, 4 within 0.1%
    dielectric:  False replaces every er by 1, giving the air-filled capacitance
    """
    from scipy.sparse.linalg import splu
    from skfem import Basis, BilinearForm, ElementTriP2, MeshTri, asm
    from skfem.helpers import dot, grad

    conductors = [tuple(float(v) for v in c) for c in conductors]
    grounds = [tuple(float(v) for v in g) for g in grounds]
    parts = conductors + grounds
    if not conductors:
        raise ValueError("at least one conductor is needed")
    bounds = np.cumsum([0.0] + [float(t) for t, _ in layers])
    x_fixed = sorted({v for p in parts for v in p[:2]})
    y_fixed = sorted({v for p in parts for v in p[2:]} | set(bounds))
    top = max(bounds[-1], max(p[3] for p in parts))
    span = max(top, max(p[1] for p in parts) - min(p[0] for p in parts))
    xmax = float(xmax) if xmax is not None else 40.0 * span
    ymax = float(ymax) if ymax is not None else top + 40.0 * span
    smallest = min(np.diff(x_fixed).min() if len(x_fixed) > 1 else span, np.diff(y_fixed).min() if len(y_fixed) > 1 else span)
    s0 = max(smallest, span / 400.0) / (40.0 * fine)
    near = span / (12.0 * fine)
    xs = _axis(-xmax, xmax, x_fixed, x_fixed, s0, near)
    ys = _axis(0.0, ymax, y_fixed, y_fixed, s0, near)
    mesh = MeshTri.init_tensor(xs, ys)
    basis = Basis(mesh, ElementTriP2())
    centre_y = mesh.p[1, mesh.t].mean(axis=0)
    eps = np.ones(mesh.t.shape[1])
    if dielectric:
        for (_, er), lo, hi in zip(layers, bounds[:-1], bounds[1:]):
            eps[(centre_y > lo) & (centre_y < hi)] = float(er)
    eps = np.repeat(eps[:, None], basis.X.shape[1], axis=1)

    @BilinearForm
    def stiffness(u, v, w):
        return w["eps"] * dot(grad(u), grad(v))

    K = asm(stiffness, basis, eps=eps).tocsr()
    x, y = basis.doflocs
    tol = 1e-7

    def inside(c):
        return (x >= c[0] - tol) & (x <= c[1] + tol) & (y >= c[2] - tol) & (y <= c[3] + tol)

    held = (np.abs(x) > xmax - tol) | (y < tol) | (y > ymax - tol)
    for g in grounds:
        held |= inside(g)
    masks = [inside(c) & ~held for c in conductors]
    fixed = held.copy()
    for m in masks:
        fixed |= m
    free, anchored = np.flatnonzero(~fixed), np.flatnonzero(fixed)
    factor = splu(K[free][:, free].tocsc())
    coupling = K[free][:, anchored]
    fields = []
    for mask in masks:
        phi = np.zeros(basis.N)
        phi[mask] = 1.0
        phi[free] = factor.solve(-(coupling @ phi[anchored]))
        fields.append(phi)
    return np.array([[pi @ (K @ pj) for pj in fields] for pi in fields])


def line(layers, conductor, **kwargs):
    """Z0 (ohm) and eps_eff of one conductor, from the two solutions with and without the dielectric."""
    c = solve(layers, [conductor], **kwargs)[0, 0]
    c_air = solve(layers, [conductor], dielectric=False, **kwargs)[0, 0]
    return {"z0": float(ETA0 / np.sqrt(c * c_air)), "eps_eff": float(c / c_air)}


def pair(layers, left, right, **kwargs):
    """Even and odd mode impedance (ohm) and eps_eff of two equal conductors; the differential impedance is 2 Z_odd."""
    c = solve(layers, [left, right], **kwargs)
    a = solve(layers, [left, right], dielectric=False, **kwargs)
    ce, co = c[0, 0] + c[0, 1], c[0, 0] - c[0, 1]
    ae, ao = a[0, 0] + a[0, 1], a[0, 0] - a[0, 1]
    return {"z_even": float(ETA0 / np.sqrt(ce * ae)), "z_odd": float(ETA0 / np.sqrt(co * ao)),
            "eps_even": float(ce / ae), "eps_odd": float(co / ao)}
