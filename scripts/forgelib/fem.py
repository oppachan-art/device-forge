"""Linear FEM on tetrahedral P2 elements (scikit-fem): static, steady thermal, modal, buckling.

Units: mm, N, MPa, tonne, s (so force/mass/time are consistent), W and K for heat.
P2 (quadratic) tets are required: P1 tets lock in bending and under-predict deflection by 10-40%.
"""
import time

import numpy as np

from . import materials as _materials

G_MM_S2 = 9806.65        # 1 g in mm/s^2
_MAX_ASSEMBLY_TRIPLETS = 3_600_000


def _sk():
    import skfem
    return skfem


# --------------------------------------------------------------------------------------
# Model = mesh + geometry helpers for picking boundary regions
# --------------------------------------------------------------------------------------
_AXIS_VECTORS = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}


def _normal_vector(spec):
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


class Model:
    def __init__(self, nodes, tets, geom_tol=1e-6, info=None):
        sk = _sk()
        self.info = info or {}
        self.mesh = sk.MeshTet(np.ascontiguousarray(np.asarray(nodes, float).T),
                               np.ascontiguousarray(np.asarray(tets, np.int64).T))
        m = self.mesh
        P, T = m.p, m.t
        self.tol = float(geom_tol)
        a, b, c = P[:, T[1]] - P[:, T[0]], P[:, T[2]] - P[:, T[0]], P[:, T[3]] - P[:, T[0]]
        self.el_vol = np.abs(np.einsum("ij,ij->j", np.cross(a.T, b.T).T, c)) / 6.0
        self.el_cen = P[:, T].mean(axis=1)                       # (3, nel)
        self.bfacets = m.boundary_facets()
        fv = m.facets[:, self.bfacets]                           # (3 verts, nb)
        self.bF = P[:, fv]                                       # (3 coords, 3 verts, nb)
        v0, v1, v2 = self.bF[:, 0, :], self.bF[:, 1, :], self.bF[:, 2, :]
        n = np.cross((v1 - v0).T, (v2 - v0).T).T
        a2 = np.linalg.norm(n, axis=0)
        self.farea = 0.5 * a2
        n = n / np.maximum(a2, 1e-300)
        owner = m.f2t[0, self.bfacets]
        sgn = np.sign(np.einsum("ij,ij->j", n, self.bF.mean(axis=1) - self.el_cen[:, owner]))
        sgn[sgn == 0] = 1.0
        self.fnormal = n * sgn                                   # outward unit normals
        self.bbox = (P.min(axis=1), P.max(axis=1))

    # ---- region selection -------------------------------------------------------------
    def _mask(self, pts, region, normals=None):
        """pts: (3 coords, k points, n items); an item matches when ALL its points match."""
        n = pts.shape[2]
        if region is None or region == "all":
            return np.ones(n, bool)
        if not isinstance(region, dict):
            raise TypeError("region must be a dict, 'all' or None, got %r" % (region,))
        tol = self.tol + float(region.get("tol", 0.0))
        m = np.ones(n, bool)
        if "box" in region:
            lo, hi = region["box"]
            for ax in range(3):
                m &= np.all((pts[ax] >= lo[ax] - tol) & (pts[ax] <= hi[ax] + tol), axis=0)
        if "plane" in region:
            pl = region["plane"]
            ax = "xyz".index(pl["axis"])
            m &= np.all(np.abs(pts[ax] - float(pl["at"])) <= tol, axis=0)
        if "cyl" in region:
            c = region["cyl"]
            ax = "xyz".index(c.get("axis", "z"))
            o = [i for i in range(3) if i != ax]
            r = np.hypot(pts[o[0]] - c["center"][0], pts[o[1]] - c["center"][1])
            m &= np.all(r <= c["r"] + tol, axis=0)
            if "r_min" in c:
                m &= np.all(r >= c["r_min"] - tol, axis=0)
            if "range" in c:
                m &= np.all((pts[ax] >= c["range"][0] - tol) & (pts[ax] <= c["range"][1] + tol), axis=0)
        if "normal" in region and normals is not None:
            nv = _normal_vector(region["normal"])
            nv = nv / np.linalg.norm(nv)
            m &= (nv @ normals) >= np.cos(np.radians(region.get("angle", 25.0)))
        for sub in region.get("not", []):
            m &= ~self._mask(pts, sub, normals)
        return m

    def facet_ids(self, region, what="region"):
        mask = self._mask(self.bF, region, self.fnormal)
        if not mask.any():
            lo, hi = self.bbox
            raise ValueError("%s %s matched no boundary facets (mesh bbox %s .. %s). Check the coordinates; "
                             "regions select facets whose vertices ALL lie inside them."
                             % (what, region, np.round(lo, 3).tolist(), np.round(hi, 3).tolist()))
        return self.bfacets[mask], mask

    def element_ids(self, region):
        pts = self.el_cen[:, None, :]
        return np.where(self._mask(pts, region))[0]

    def node_ids(self, region):
        pts = self.mesh.p[:, None, :]
        return np.where(self._mask(pts, region))[0]


# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------
def _comp_dofs(basis):
    return [np.concatenate([basis.nodal_dofs[c].ravel(), basis.edge_dofs[c].ravel()]) for c in range(3)]


def _dofs_from_facets(basis, facet_ids, comps="xyz"):
    d = basis.get_dofs(facets=facet_ids)
    names = {"x": "u^1", "y": "u^2", "z": "u^3"}
    out = []
    for ch in comps:
        nm = names[ch]
        for table in (d.nodal, d.edge, d.facet, d.interior):
            if nm in table:
                out.append(np.asarray(table[nm]).ravel())
    return np.unique(np.concatenate(out)) if out else np.array([], dtype=np.int64)


def _scalar_dofs_from_facets(basis, facet_ids):
    d = basis.get_dofs(facets=facet_ids)
    out = []
    for table in (d.nodal, d.edge, d.facet, d.interior):
        for v in table.values():
            out.append(np.asarray(v).ravel())
    return np.unique(np.concatenate(out))


def _hotspots(model, vals, n=5, sep=None):
    sep = sep or 3.0 * model.info.get("h_mm", 1.0)
    order = np.argsort(vals)[::-1]
    picked = []
    for i in order:
        c = model.el_cen[:, i]
        if all(np.linalg.norm(c - q["xyz"]) > sep for q in picked):
            picked.append({"value": float(vals[i]), "xyz": c.copy()})
        if len(picked) >= n:
            break
    return [{"value": p["value"], "x": float(p["xyz"][0]), "y": float(p["xyz"][1]), "z": float(p["xyz"][2])}
            for p in picked]



def _guard_size(mesh, element, case):
    # P2 tetrahedra have DOFs only on vertices and edges. Count them before tabulating the basis.
    ndof = element.nodal_dofs * mesh.nvertices + element.edge_dofs * mesh.nedges
    limit = int(case.get("max_dofs", 110000))
    if ndof > limit:
        raise ValueError("model has %d degrees of freedom (limit %d): too big for a direct solve in this sandbox and it would "
                         "run out of memory. Use a coarser mesh.h, a symmetric slice (build_sim), or a smaller sub-model; "
                         "raise case['max_dofs'] only if you know the memory is there." % (ndof, limit))


def _cell_chunk_size(dofs):
    local_dofs = dofs.element_dofs.shape[0]
    # scikit-fem stores a value and two indices for every local matrix entry before converting to CSR.
    # 3.6M entries bounds those temporary arrays to about 58 MB for each form in a chunk.
    return max(1, _MAX_ASSEMBLY_TRIPLETS // local_dofs ** 2)


def _volume_bases(basis):
    """Yield element ranges and quadrature bases with the same global DOF numbering."""
    if basis.nelems == basis.mesh.nelements:
        yield slice(None), basis
        return

    sk = _sk()
    chunk_size = _cell_chunk_size(basis.dofs)
    for start in range(0, basis.mesh.nelements, chunk_size):
        stop = min(start + chunk_size, basis.mesh.nelements)
        yield slice(start, stop), sk.Basis(basis.mesh, basis.elem, dofs=basis.dofs, mapping=basis.mapping,
                                           quadrature=basis.quadrature, elements=np.arange(start, stop),
                                           disable_doflocs=True)


def _volume_basis(mesh, element):
    sk = _sk()
    dofs = sk.Dofs(mesh, element)
    # A one-cell basis retains the global DOFs and quadrature without tabulating every element.
    cells = None if mesh.nelements <= _cell_chunk_size(dofs) else np.array([0])
    return sk.Basis(mesh, element, dofs=dofs, elements=cells)


def _assemble_volume(mesh, element, forms):
    sk = _sk()
    basis = _volume_basis(mesh, element)
    matrices = [None] * len(forms)
    for _, chunk in _volume_bases(basis):
        for i, form in enumerate(forms):
            matrix = sk.asm(form, chunk)
            matrices[i] = matrix if matrices[i] is None else matrices[i] + matrix
        del chunk
    return basis, matrices


def _elastic_matrices(mesh, element, lam, mu, mass=False):
    """Vector basis, stiffness matrix K and, when asked for, the mass matrix at unit density (else None).

    With G_ij = integral of du/dx_i dv/dx_j over the scalar P2 functions, the block of K for test direction a and trial
    direction b is  lam G_ba + mu G_ab + (a == b) mu (G_11 + G_22 + G_33).  Six scalar matrices (G_ji is the transpose of
    G_ij) take a small fraction of the time of the same integral over the 30 x 30 vector functions of every element."""
    from scipy.sparse import block_array
    from skfem import BilinearForm, ElementTetP2
    pairs = [(i, j) for i in range(3) for j in range(i, 3)]
    forms = [BilinearForm(lambda u, v, w, i=i, j=j: u.grad[i] * v.grad[j]) for i, j in pairs]
    if mass:
        forms.append(BilinearForm(lambda u, v, w: u * v))
    scalar, mats = _assemble_volume(mesh, ElementTetP2(), forms)
    G = {}
    for (i, j), m in zip(pairs, mats):
        G[j, i], G[i, j] = m.T, m
    trace = G[0, 0] + G[1, 1] + G[2, 2]
    blocks = [[lam * G[b, a] + mu * G[a, b] for b in range(3)] for a in range(3)]
    for a in range(3):
        blocks[a][a] = blocks[a][a] + mu * trace

    basis = _volume_basis(mesh, element)
    order = np.concatenate([scalar.nodal_dofs[0], scalar.edge_dofs[0]])
    place = np.empty((3, scalar.N), np.int64)                  # vector DOF of (direction, scalar DOF)
    for c, dofs in enumerate(_comp_dofs(basis)):
        place[c, order] = dofs
    back = np.argsort(place.ravel())
    K = block_array(blocks, format="csr")[back][:, back]
    M = block_array([[mats[-1] if a == b else None for b in range(3)] for a in range(3)], format="csr")[back][:, back] if mass else None
    return basis, K, M


def _factor(A):
    """Sparse LU of a symmetric positive definite matrix. Ordering for a symmetric pattern and keeping the pivots on the
    diagonal stores fewer entries and is faster than SuperLU's defaults, which are meant for unsymmetric matrices (on the
    sensor-arm example 40% fewer and 2.5 times faster)."""
    from scipy.sparse.linalg import splu
    return splu(A.tocsc(), permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0, options={"SymmetricMode": True})


def _spd_solve(A, b, **_):
    x = _factor(A).solve(b)
    if not np.linalg.norm(A @ x - b) <= 1e-6 * np.linalg.norm(b):       # also true for a NaN
        raise ValueError("the linear system could not be solved accurately: check the supports and the mesh quality")
    return x


def _solve(A, b, x0, D):
    sk = _sk()
    return sk.solve(*sk.condense(A, b, x=x0, D=D), solver=_spd_solve)


def _free_motions(basis, D):
    """How many of the six rigid-body motions (three shifts, three turns) the fixed degrees of freedom D leave possible."""
    if len(D) == 0:
        return 6
    m = basis.mesh
    centre = m.p.mean(axis=1, keepdims=True)
    size = np.ptp(m.p, axis=1).max()
    R = np.zeros((basis.N, 6))
    for table, pts in ((basis.nodal_dofs, m.p), (basis.edge_dofs, m.p[:, m.edges].mean(axis=1))):
        x = (pts - centre) / size
        for c in range(3):
            R[table[c], c] = 1.0
            for turn in range(3):
                R[table[c], 3 + turn] = np.cross(np.eye(3)[turn], x.T)[:, c]
    s = np.linalg.svd(R[D], compute_uv=False)
    return 6 - int((s > 1e-6 * np.sqrt(len(D))).sum())


# --------------------------------------------------------------------------------------
# static
# --------------------------------------------------------------------------------------
def solve_static(model, case, mat, keep_fields=False, _internals=None):
    """Linear static case. `_internals` (a dict) receives the basis, stiffness matrix, solution and fixed dofs
    for solvers built on this one (buckling)."""
    from skfem import (ElementTetP2, ElementVector, FacetBasis, Functional, LinearForm, asm)
    from skfem.models.elasticity import lame_parameters
    t0 = time.time()
    m = model.mesh
    el = ElementVector(ElementTetP2())
    _guard_size(m, el, case)
    lam, mu = lame_parameters(mat["E"], mat["nu"])
    basis, K, _ = _elastic_matrices(m, el, lam, mu)
    comp = _comp_dofs(basis)
    f = np.zeros(basis.N)
    echo = []
    warnings = []

    for ld in case.get("loads", []):
        if "gravity" in ld or "accel_g" in ld:
            a = np.array(ld.get("gravity", [0, 0, 0]), float) + G_MM_S2 * np.array(ld.get("accel_g", [0, 0, 0]), float)
            rho = mat["rho"]

            @LinearForm
            def body(v, w, a=a, rho=rho):
                return rho * (a[0] * v.value[0] + a[1] * v.value[1] + a[2] * v.value[2])
            for _, chunk in _volume_bases(basis):
                f += asm(body, chunk)
                del chunk
            echo.append({"type": "body_accel_mm_s2", "value": a.tolist()})
            continue
        ids, mask = model.facet_ids(ld["region"], "load region")
        area = float(model.farea[mask].sum())
        fb = FacetBasis(m, el, facets=ids)
        if "force" in ld:
            F = np.array(ld["force"], float)
            t = F / area

            @LinearForm
            def trac(v, w, t=t):
                return t[0] * v.value[0] + t[1] * v.value[1] + t[2] * v.value[2]
            fl = asm(trac, fb)
            got = [float(fl[comp[c]].sum()) for c in range(3)]
            if np.linalg.norm(np.array(got) - F) > 0.02 * max(np.linalg.norm(F), 1e-9):
                warnings.append("force on region assembled to %s N instead of %s N" % (np.round(got, 3).tolist(), F.tolist()))
            echo.append({"type": "force_N", "value": F.tolist(), "area_mm2": area, "n_facets": int(len(ids))})
        elif "pressure" in ld:
            p = float(ld["pressure"])

            @LinearForm
            def pres(v, w, p=p):
                n = w.n
                return -p * (n[0] * v.value[0] + n[1] * v.value[1] + n[2] * v.value[2])
            fl = asm(pres, fb)
            got = [float(fl[comp[c]].sum()) for c in range(3)]
            echo.append({"type": "pressure_MPa", "value": p, "area_mm2": area, "n_facets": int(len(ids)),
                         "net_force_N": got})
        elif "torque" in ld:
            T = float(ld["torque"])                       # N*mm about the axis
            ax = "xyz".index(ld.get("axis", "z"))
            a = np.zeros(3)
            a[ax] = 1.0
            c0 = np.array(ld.get("center", [0, 0, 0]), float)

            @Functional
            def polar(w, a=a, c0=c0):
                d = w.x - c0[:, None, None]
                r = d - (d * a[:, None, None]).sum(0) * a[:, None, None]
                return (r * r).sum(0)
            J = float(asm(polar, fb))

            @LinearForm
            def tq(v, w, a=a, c0=c0, J=J, T=T):
                d = w.x - c0[:, None, None]
                r = d - (d * a[:, None, None]).sum(0) * a[:, None, None]
                tx = a[1] * r[2] - a[2] * r[1]
                ty = a[2] * r[0] - a[0] * r[2]
                tz = a[0] * r[1] - a[1] * r[0]
                s = T / J
                return s * (tx * v.value[0] + ty * v.value[1] + tz * v.value[2])
            fl = asm(tq, fb)
            echo.append({"type": "torque_Nmm", "value": T, "axis": "xyz"[ax], "area_mm2": area, "n_facets": int(len(ids))})
        else:
            raise ValueError("load needs one of force / pressure / torque / gravity / accel_g: %r" % (ld,))
        f += fl

    D_all, x0 = [], np.zeros(basis.N)
    fixed_echo = []
    for bc in case.get("fixed", []):
        ids, mask = model.facet_ids(bc["region"], "fixed region")
        dofs = _dofs_from_facets(basis, ids, bc.get("dofs", "xyz"))
        if "value" in bc:
            x0[dofs] = float(bc["value"])
        D_all.append(dofs)
        fixed_echo.append({"dofs": bc.get("dofs", "xyz"), "area_mm2": float(model.farea[mask].sum()), "n_facets": int(len(ids))})
    if not D_all:
        raise ValueError("static case has no 'fixed' supports: the part would float away (rigid-body motion)")
    D = np.unique(np.concatenate(D_all))
    loose = _free_motions(basis, D)
    if loose:
        raise ValueError("the 'fixed' supports leave the part free to move as a rigid body in %d of 6 ways, so it would float away: "
                         "fix more directions (\"dofs\": \"xyz\") or add a support that stops the sliding or turning" % loose)

    t1 = time.time()
    x = _solve(K, f, x0, D)
    solve_s = time.time() - t1

    r = K @ x - f
    reac = [float(r[np.intersect1d(D, comp[c])].sum()) for c in range(3)]
    appl = [float(f[comp[c]].sum()) for c in range(3)]
    # Compared with the sum of all nodal loads, not with the net force: a torque, a couple or a prescribed displacement has no net force.
    gross = float(np.abs(f).sum()) or float(np.abs(r[D]).sum())
    eq_err = float(np.linalg.norm(np.array(reac) + np.array(appl)) / gross * 100.0) if gross > 0 else 0.0
    if not f.any() and not x0.any():
        warnings.append("no load was applied")

    U = x[basis.nodal_dofs]                                    # (3, nnodes) vertex displacements
    umag = np.linalg.norm(U, axis=0)
    vm_el_max = np.empty(m.nelements)
    vm_el_mean = np.empty(m.nelements)
    for cells, chunk in _volume_bases(basis):
        G = chunk.interpolate(x).grad                          # (3,3,nel,nqp)
        eps = 0.5 * (G + G.transpose(1, 0, 2, 3))
        tr = eps[0, 0] + eps[1, 1] + eps[2, 2]
        s = 2 * mu * eps
        for i in range(3):
            s[i, i] += lam * tr
        vm = np.sqrt(0.5 * ((s[0, 0] - s[1, 1]) ** 2 + (s[1, 1] - s[2, 2]) ** 2 + (s[2, 2] - s[0, 0]) ** 2)
                     + 3 * (s[0, 1] ** 2 + s[1, 2] ** 2 + s[0, 2] ** 2))
        vm_el_max[cells], vm_el_mean[cells] = vm.max(axis=1), vm.mean(axis=1)
        del chunk
    peak = float(vm_el_max.max())
    p99 = float(np.percentile(vm_el_max, 99))
    y = mat.get("yield")

    metrics = {
        "max_disp_mm": float(umag.max()),
        "max_vm_MPa": peak,
        "vm_p99_MPa": p99,
        "sf_peak": float(y / peak) if y and peak > 0 else None,
        "sf_p99": float(y / p99) if y and p99 > 0 else None,
        "strain_energy_mJ": float(0.5 * x @ (K @ x)),
        "equilibrium_err_pct": eq_err,
        "mass_g": float(model.el_vol.sum() * mat["rho"] * 1e6),    # tonne -> g
    }
    # probes: stress / displacement over a chosen region (use these away from supports and load points)
    probes = {}
    for pr in case.get("probes", []):
        q = pr.get("quantity", "vm_max")
        if q.startswith("vm"):
            els = model.element_ids(pr.get("region", "all"))
            if len(els) == 0:
                raise ValueError("probe %r matched no elements" % pr.get("name"))
            probes[pr["name"]] = float(vm_el_max[els].max() if q == "vm_max" else vm_el_mean[els].mean())
        else:
            nds = model.node_ids(pr.get("region", "all"))
            if len(nds) == 0:
                raise ValueError("probe %r matched no nodes" % pr.get("name"))
            probes[pr["name"]] = float(umag[nds].max() if q == "disp_max" else umag[nds].mean())
    if probes:
        metrics["probes"] = probes
    res = {"type": "static", "metrics": metrics, "loads": echo, "fixed": fixed_echo,
           "reaction_N": reac, "applied_N": appl, "hotspots": _hotspots(model, vm_el_max),
           "warnings": warnings, "ndof": int(basis.N), "solve_s": solve_s, "total_s": time.time() - t0}
    if keep_fields:
        res["fields"] = {"U": U, "vm_el_max": vm_el_max, "vm_el_mean": vm_el_mean, "umag": umag}
    if _internals is not None:
        _internals.update(basis=basis, K=K, x=x, D=D, lame=(lam, mu))
    return res


# --------------------------------------------------------------------------------------
# linear buckling
# --------------------------------------------------------------------------------------
def solve_buckling(model, case, mat, keep_fields=False):
    """Load factors at which the applied load would buckle the (perfect) part: (K + lambda Kg) phi = 0.

    K is the stiffness, Kg the geometric (initial stress) stiffness of the stress that the applied load causes,
    sigma_ij du_k/dx_i dv_k/dx_j integrated over the part. Compression makes Kg negative, which is what lets a
    positive load factor exist. The case has the same loads and supports as a static case, plus n_modes.
    """
    from scipy.sparse.linalg import LinearOperator, eigsh
    from skfem import BilinearForm, asm
    t0 = time.time()
    core = {}
    st = solve_static(model, case, mat, _internals=core)
    basis, K, x, D = core["basis"], core["K"], core["x"], core["D"]
    lam, mu = core["lame"]

    @BilinearForm
    def stress_stiffness(u, v, w):
        sig = [[w["sxx"], w["sxy"], w["sxz"]], [w["sxy"], w["syy"], w["syz"]], [w["sxz"], w["syz"], w["szz"]]]
        total = 0.0
        for i in range(3):
            for j in range(3):
                for k in range(3):
                    total = total + sig[i][j] * u.grad[k][i] * v.grad[k][j]
        return total

    Kg = None
    for _, chunk in _volume_bases(basis):
        G = chunk.interpolate(x).grad
        eps = 0.5 * (G + G.transpose(1, 0, 2, 3))
        tr = eps[0, 0] + eps[1, 1] + eps[2, 2]
        sig = 2 * mu * eps
        for i in range(3):
            sig[i, i] += lam * tr
        part = asm(stress_stiffness, chunk, sxx=sig[0, 0], syy=sig[1, 1], szz=sig[2, 2],
                   sxy=sig[0, 1], syz=sig[1, 2], sxz=sig[0, 2])
        Kg = part if Kg is None else Kg + part
        del chunk
    I = np.setdiff1d(np.arange(basis.N), D)
    Kc, Kgc = K[I][:, I].tocsc(), Kg[I][:, I].tocsc()
    nm = int(case.get("n_modes", 3))
    lu = _factor(Kc)
    Minv = LinearOperator(Kc.shape, matvec=lu.solve, dtype=float)
    t1 = time.time()
    # Kg phi = mu K phi with mu = -1/lambda: compression gives negative mu, and the smallest load factor is the
    # most negative mu. 'LM' converges quickly because those are the largest values; a few extra are requested
    # because tensile regions give positive values that are discarded below.
    mus, vecs = eigsh(Kgc, k=min(nm + 6, Kgc.shape[0] - 2), M=Kc, Minv=Minv, which="LM", tol=1e-6)
    solve_s = time.time() - t1
    order = np.argsort(mus)
    mus, vecs = mus[order], vecs[:, order]
    lams = [float(-1.0 / v) for v in mus if v < -1e-12][:nm]
    if not lams:
        raise ValueError("no buckling mode found: the applied load puts nothing in compression. "
                         "Apply a compressive load (or a case with compressive stress) and fix the support.")
    appl = float(np.linalg.norm(st["applied_N"]))
    metrics = {"buckling_factor_%d" % (i + 1): v for i, v in enumerate(lams)}
    metrics["applied_load_N"] = appl
    metrics["critical_load_N"] = lams[0] * appl
    warnings = list(st["warnings"])
    if lams[0] < 1.0:
        warnings.append("buckling factor %.2f < 1: the part buckles under the applied load" % lams[0])
    warnings.append("linear buckling of a perfect part: real parts fail lower (imperfections, load offset). "
                    "Use a knock-down of 0.3 to 0.7 for slender members and test the prototype.")
    res = {"type": "buckling", "metrics": metrics, "factors": lams, "warnings": warnings,
           "ndof": int(basis.N), "solve_s": solve_s, "total_s": time.time() - t0}
    if keep_fields:
        full = np.zeros(basis.N)
        full[I] = vecs[:, 0]
        res["fields"] = {"mode1_U": full[basis.nodal_dofs]}
    return res


# --------------------------------------------------------------------------------------
# steady thermal
# --------------------------------------------------------------------------------------
def solve_thermal(model, case, mat, keep_fields=False):
    sk = _sk()
    from skfem import (BilinearForm, ElementTetP2, FacetBasis, Functional, LinearForm, asm)
    t0 = time.time()
    m = model.mesh
    el = ElementTetP2()
    _guard_size(m, el, case)
    k = mat["k"]
    if not k > 0:
        raise ValueError("material %r has no thermal conductivity k_WmK" % mat.get("name"))

    @BilinearForm
    def lap(u, v, w):
        return k * (u.grad[0] * v.grad[0] + u.grad[1] * v.grad[1] + u.grad[2] * v.grad[2])
    basis, (K,) = _assemble_volume(m, el, (lap,))
    f = np.zeros(basis.N)
    nqp = basis.X.shape[1]
    q_in = 0.0
    warnings = []

    for src in case.get("sources", []):
        els = model.element_ids(src.get("region", "all"))
        if len(els) == 0:
            raise ValueError("heat source region matched no elements: %r" % (src,))
        Vs = float(model.el_vol[els].sum())
        qel = np.zeros(m.t.shape[1])
        qel[els] = float(src["power_W"]) / Vs

        @LinearForm
        def sf(v, w):
            return w["q"] * v
        for cells, chunk in _volume_bases(basis):
            qf = np.repeat(qel[cells, None], nqp, axis=1)
            f += asm(sf, chunk, q=qf)
            del chunk
        q_in += float(src["power_W"])

    for fl in case.get("flux", []):
        ids, mask = model.facet_ids(fl["region"], "flux region")
        area = float(model.farea[mask].sum())
        qflux = float(fl["power_W"]) / area
        fb = FacetBasis(m, el, facets=ids)

        @LinearForm
        def ff(v, w, qflux=qflux):
            return qflux * v
        f += asm(ff, fb)
        q_in += float(fl["power_W"])

    H = None
    conv = []
    for cv in case.get("convection", []):
        ids, mask = model.facet_ids(cv["region"], "convection region")
        h = float(cv["h_Wm2K"]) * 1e-6
        Ta = float(cv.get("T_amb", case.get("T_amb", 25.0)))
        fb = FacetBasis(m, el, facets=ids)

        @BilinearForm
        def hm(u, v, w, h=h):
            return h * u * v

        @LinearForm
        def hl(v, w, h=h, Ta=Ta):
            return h * Ta * v
        Hc = asm(hm, fb)
        H = Hc if H is None else H + Hc
        f += asm(hl, fb)
        conv.append({"fb": fb, "h": h, "Ta": Ta, "area_mm2": float(model.farea[mask].sum())})
    A = K if H is None else K + H

    D_all, x0 = [], np.zeros(basis.N)
    for bc in case.get("fixed_T", []):
        ids, mask = model.facet_ids(bc["region"], "fixed_T region")
        dofs = _scalar_dofs_from_facets(basis, ids)
        x0[dofs] = float(bc["T"])
        D_all.append(dofs)
    D = np.unique(np.concatenate(D_all)) if D_all else np.array([], dtype=np.int64)
    if not D_all and H is None:
        raise ValueError("thermal case needs a way for heat to leave: add 'convection' or 'fixed_T'")

    t1 = time.time()
    T = _solve(A, f, x0, D) if len(D) else sk.solve(A, f, solver=_spd_solve)
    solve_s = time.time() - t1

    q_conv = 0.0
    for c in conv:
        @Functional
        def qc(w, h=c["h"], Ta=c["Ta"]):
            return h * (w["T"] - Ta)
        q_conv += float(asm(qc, c["fb"], T=c["fb"].interpolate(T)))
    q_fixed_out = float(-(A @ T - f)[D].sum()) if len(D) else 0.0
    denom = max(abs(q_in), abs(q_conv), abs(q_fixed_out), 1e-12)
    balance_err = abs(q_in - q_conv - q_fixed_out) / denom * 100.0

    Tv = T[basis.nodal_dofs[0]]
    imax = int(np.argmax(Tv))
    metrics = {"T_max_C": float(Tv.max()), "T_min_C": float(Tv.min()), "T_mean_C": float(Tv.mean()),
               "heat_in_W": q_in, "heat_out_convection_W": q_conv, "heat_out_fixedT_W": q_fixed_out,
               "energy_balance_err_pct": float(balance_err), "mass_g": float(model.el_vol.sum() * mat["rho"] * 1e6)}
    probes = {}
    for pr in case.get("probes", []):
        nds = model.node_ids(pr.get("region", "all"))
        if len(nds) == 0:
            raise ValueError("probe %r matched no nodes" % pr.get("name"))
        qn = pr.get("quantity", "T_max")
        probes[pr["name"]] = float({"T_max": Tv[nds].max(), "T_min": Tv[nds].min(), "T_mean": Tv[nds].mean()}[qn])
    if probes:
        metrics["probes"] = probes
    P = m.p[:, imax]
    res = {"type": "thermal", "metrics": metrics, "hotspot": {"x": float(P[0]), "y": float(P[1]), "z": float(P[2])},
           "warnings": warnings, "ndof": int(basis.N), "solve_s": solve_s, "total_s": time.time() - t0}
    if keep_fields:
        res["fields"] = {"T": Tv}
    return res


# --------------------------------------------------------------------------------------
# modal
# --------------------------------------------------------------------------------------
def solve_modal(model, case, mat, keep_fields=False):
    from scipy.sparse.linalg import LinearOperator, eigsh
    from skfem import ElementTetP2, ElementVector
    from skfem.models.elasticity import lame_parameters
    t0 = time.time()
    m = model.mesh
    el = ElementVector(ElementTetP2())
    _guard_size(m, el, case)
    lam, mu = lame_parameters(mat["E"], mat["nu"])
    basis, K, M = _elastic_matrices(m, el, lam, mu, mass=True)
    M *= mat["rho"]
    D_all = []
    for bc in case.get("fixed", []):
        ids, mask = model.facet_ids(bc["region"], "fixed region")
        D_all.append(_dofs_from_facets(basis, ids, bc.get("dofs", "xyz")))
    D = np.unique(np.concatenate(D_all)) if D_all else np.array([], dtype=np.int64)
    I = basis.complement_dofs(D) if len(D) else np.arange(basis.N)
    Kc, Mc = K[I][:, I], M[I][:, I]
    nm = int(case.get("n_modes", 6))
    # Every motion the supports leave free is a mode at 0 Hz, to be skipped. K is singular then, so it is shifted by a small
    # fraction of the part's own scale of omega^2 (E / rho L^2): with a shift of a fixed -1 the zero modes could appear twice.
    skip = _free_motions(basis, D)
    sigma = -1e-3 * mat["E"] / (mat["rho"] * float(np.sum((model.bbox[1] - model.bbox[0]) ** 2))) if skip else 0.0
    t1 = time.time()
    solve = LinearOperator(Kc.shape, matvec=_factor(Kc - sigma * Mc).solve, dtype=float)
    vals, vecs = eigsh(Kc, k=nm + skip, M=Mc, sigma=sigma, which="LM", OPinv=solve)
    solve_s = time.time() - t1
    order = np.argsort(vals)
    vals, vecs = vals[order][skip:], vecs[:, order][:, skip:]
    freqs = np.sqrt(np.maximum(vals, 0.0)) / (2 * np.pi)
    metrics = {"f%d_Hz" % (i + 1): float(fv) for i, fv in enumerate(freqs)}
    metrics["mass_g"] = float(model.el_vol.sum() * mat["rho"] * 1e6)
    res = {"type": "modal", "metrics": metrics, "freq_Hz": [float(v) for v in freqs], "warnings": [],
           "ndof": int(basis.N), "solve_s": solve_s, "total_s": time.time() - t0}
    if keep_fields:
        full = np.zeros((basis.N, vecs.shape[1]))
        full[I] = vecs
        res["fields"] = {"mode1_U": full[:, 0][basis.nodal_dofs]}
    return res


def run_case(model, case, mat, keep_fields=False):
    kind = case.get("type", "static")
    if kind in ("nonlinear", "impact"):
        from . import ccx                      # CalculiX is an optional external program, imported only when asked for
        return (ccx.solve_nonlinear if kind == "nonlinear" else ccx.solve_impact)(model, case, mat, keep_fields=keep_fields)
    fn = {"static": solve_static, "thermal": solve_thermal, "modal": solve_modal,
          "buckling": solve_buckling}.get(kind)
    if fn is None:
        raise ValueError("unknown case type %r (use static / thermal / modal / buckling / nonlinear / impact)" % kind)
    return fn(model, case, mat, keep_fields=keep_fields)
