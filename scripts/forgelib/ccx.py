"""CalculiX back end for what the linear solver cannot do: large deflection, plasticity, contact with rigid planes
and impact (a part dropped onto a floor).

The model is the same tetrahedral mesh the linear solvers use, made quadratic (C3D10) and written as a CalculiX
input deck in mm, N, MPa, tonne, s. CalculiX runs as an external program; this file is only the translator and the
reader of its output. Nothing of CalculiX (GPL) is bundled: it is found on the PATH (or in the environment variable
DEVICE_FORGE_CCX) and, if it is missing, a clear error says how to install it (apt-get install calculix-ccx).

What is modelled (and what is not) is written in references/simulation-playbook.md and reported per design by
`forge.py limits`: frictionless contact against rigid planes only, J2 plasticity for metals, no fracture, no creep,
no part-to-part contact. Everything here was checked against closed-form answers (see tests/test_nonlinear.py).
"""
import os
import re
import shutil
import subprocess
import tempfile
import time

import numpy as np

ENV_VAR = "DEVICE_FORGE_CCX"
G_MM_S2 = 9806.65                  # standard gravity in mm/s^2 (the unit system is mm, tonne, s)


class CcxError(RuntimeError):
    """CalculiX is missing, failed, or did not produce what was asked for."""


def find_ccx():
    """Path of the CalculiX executable, or None."""
    env = os.environ.get(ENV_VAR)
    if env and os.path.exists(env):
        return env
    for name in ("ccx", "ccx_2.21", "ccx_2.20", "ccx_2.19", "ccx_static"):
        p = shutil.which(name)
        if p:
            return p
    return None


def version():
    """Version string of the installed CalculiX (for example '2.21'), or None."""
    exe = find_ccx()
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "-v"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"Version\s+([0-9][0-9.]*)", out)
    return m.group(1) if m else None


def _fmt_list(ids, per_line=12):
    """Data lines of a *NSET/*ELSET card: ids separated by commas, a dozen to a line."""
    ids = [int(i) for i in ids]
    return "\n".join(", ".join(str(i) for i in ids[k:k + per_line]) for k in range(0, len(ids), per_line))


class Mesh10:
    """The quadratic (10-node) version of a Model's linear tetrahedral mesh, numbered the way CalculiX wants.

    Nodes 1..N are the mesh vertices, nodes N+1.. are one mid-edge node per unique edge. Element rows are
    (v1, v2, v3, v4, m12, m23, m31, m14, m24, m34) with the vertex order flipped where needed so that every
    element has positive volume (CalculiX refuses negative Jacobians).
    """
    EDGES = ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))      # C3D10 nodes 5..10 sit on these vertex pairs
    FACES = ((0, 1, 2), (0, 3, 1), (1, 3, 2), (2, 3, 0))           # CalculiX tetrahedron faces S1..S4 (0-based corners)

    def __init__(self, model):
        self.model = model
        m = model.mesh
        P = np.asarray(m.p, float).T                                  # (N, 3)
        T = np.asarray(m.t, np.int64).T.copy()                        # (nel, 4), 0-based
        a, b, c = P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]], P[T[:, 3]] - P[T[:, 0]]
        flip = np.einsum("ij,ij->i", np.cross(a, b), c) < 0
        T[flip] = T[flip][:, [0, 2, 1, 3]]
        self.vertices, self.vert = P, T
        self.N = nv = P.shape[0]
        pairs = np.stack([T[:, list(e)] for e in self.EDGES], axis=1)       # (nel, 6, 2)
        lo, hi = pairs.min(axis=2), pairs.max(axis=2)
        keys = lo.astype(np.int64) * nv + hi
        self._ekeys, inv = np.unique(keys.ravel(), return_inverse=True)
        mid = (self.N + 1 + inv).reshape(T.shape[0], 6)
        self.conn = np.hstack([T + 1, mid]).astype(np.int64)                # (nel, 10), 1-based
        ek = self._ekeys
        mid_xyz = 0.5 * (P[ek // nv] + P[ek % nv])
        self.coords = np.vstack([P, mid_xyz])                               # node i has coordinates coords[i - 1]
        self.n_nodes = self.coords.shape[0]
        self._bpos = np.full(m.facets.shape[1], -1, np.int64)
        self._bpos[model.bfacets] = np.arange(len(model.bfacets))

    def _edge_node(self, a, b):
        """1-based mid-edge node ids of the edges (a, b) given as 0-based vertex id arrays."""
        key = np.minimum(a, b).astype(np.int64) * self.N + np.maximum(a, b)
        return self.N + 1 + np.searchsorted(self._ekeys, key)

    def facet_nodes(self, ids):
        """Sorted unique node ids (corners and mid-edge nodes) on the given boundary facets."""
        fv = self.model.mesh.facets[:, np.asarray(ids)].T                    # (k, 3), 0-based
        parts = [fv.ravel() + 1] + [self._edge_node(fv[:, i], fv[:, j]) for i, j in ((0, 1), (1, 2), (0, 2))]
        return np.unique(np.concatenate(parts))

    def facet_faces(self, ids):
        """(element ids, CalculiX face numbers 1..4), both 1-based, of the given boundary facets."""
        ids = np.asarray(ids)
        el = self.model.mesh.f2t[0, ids]
        fv = np.sort(self.model.mesh.facets[:, ids].T, axis=1)
        T = self.vert[el]
        faces = np.zeros(len(ids), np.int64)
        for s, (i, j, k) in enumerate(self.FACES, 1):
            faces[np.all(np.sort(T[:, [i, j, k]], axis=1) == fv, axis=1)] = s
        if (faces == 0).any():
            raise RuntimeError("internal error: boundary facet not found on its element")
        return el + 1, faces

    def facet_midnode_forces(self, ids, traction):
        """{node id: force vector} that a uniform traction (N/mm^2, 3-vector) puts on the given boundary facets.

        For a quadratic triangle the consistent load of a uniform traction is 0 at the corners and area/3 at each
        mid-edge node, so a force applied as traction is reproduced exactly and equals the linear solver's load.
        """
        ids = np.asarray(ids)
        fv = self.model.mesh.facets[:, ids].T
        area = self.model.farea[self._bpos[ids]]
        t = np.asarray(traction, float)
        out = {}
        for i, j in ((0, 1), (1, 2), (0, 2)):
            for nd, a in zip(self._edge_node(fv[:, i], fv[:, j]), area):
                out[int(nd)] = out.get(int(nd), 0.0) + t * (a / 3.0)
        return out


def _plastic_table(mat, spec, notes):
    """The *PLASTIC table of a case, [(stress MPa, plastic strain), ...], or None for an elastic run.

    case["plasticity"]: absent or False is elastic, True is perfectly plastic at the material's yield strength, a dict
    may give "yield_MPa", "tangent_MPa" (slope of linear hardening), "max_strain" (end of that line, default 0.2) or a
    complete "curve" [[stress MPa, plastic strain], ...] that starts at plastic strain 0 (J2 plasticity, isotropic
    hardening).
    """
    if spec is None or spec is False:
        return None
    if spec is True:
        spec = {}
    if not isinstance(spec, dict):
        raise ValueError("'plasticity' must be true, false or a dict such as {\"tangent_MPa\": 1000}, got %r" % (spec,))
    sy = spec.get("yield_MPa", mat.get("yield"))
    if not sy:
        raise ValueError("plasticity needs a yield strength: %s has none, give plasticity {\"yield_MPa\": ...}"
                         % mat.get("name", "the material"))
    process = str(mat.get("process", ""))
    metal = any(w in process for w in ("CNC", "sheet", "extrusion", "weld", "PCB")) or mat.get("name", "").startswith(
        ("Al", "Steel", "SS", "Brass", "Cu", "Ti"))
    if not metal:
        notes.append("%s is not a metal: J2 plasticity is only a rough stand-in for a plastic's yield and drawing; "
                     "treat the post-yield numbers as indicative and test the part" % mat.get("name", "material"))
    if spec.get("curve"):
        pts = [(float(s), float(e)) for s, e in spec["curve"]]
        if abs(pts[0][1]) > 1e-12:
            raise ValueError("plasticity curve must start at plastic strain 0 (the yield point)")
        if any(b[1] <= a[1] for a, b in zip(pts, pts[1:])) or any(s <= 0 for s, _ in pts):
            raise ValueError("plasticity curve needs positive stresses and strictly increasing plastic strain")
        return pts
    H = float(spec.get("tangent_MPa", 0.0))
    if H <= 0:
        notes.append("perfectly plastic material (no hardening): plastic strain after yield is overestimated, which is the safe "
                     "side, but a limit load found on a tetrahedral mesh runs 10 to 15% above beam theory. Check the part at "
                     "1.5 x the design load (load_factor 1.5) instead of reading the limit load as a margin. Give "
                     "plasticity {\"tangent_MPa\": H} or a curve to include hardening")
        return [(float(sy), 0.0), (float(sy), 1.0)]
    top = float(spec.get("max_strain", 0.2))
    return [(float(sy), 0.0), (float(sy) + H * top, top)]


def _contact_planes(case, coords):
    """Rigid planes of a case: unit normal (pointing from the plane toward the part) and a point on the plane."""
    planes = []
    for k, spec in enumerate(case.get("contact") or []):
        pl = spec.get("plane", spec)
        if "normal" not in pl:
            raise ValueError("contact plane %d needs a 'normal' (pointing from the plane toward the part)" % (k + 1))
        n = np.array(pl["normal"], float)
        if n.shape != (3,) or not np.linalg.norm(n) > 0:
            raise ValueError("contact plane %d: 'normal' must be a non-zero 3-vector" % (k + 1))
        n = n / np.linalg.norm(n)
        if "point" in pl:
            q = np.array(pl["point"], float)
        elif "at" in pl:
            q = n * float(pl["at"])
        elif "gap_mm" in pl:
            q = n * (float((coords @ n).min()) - float(pl["gap_mm"]))
        else:
            raise ValueError("contact plane %d needs 'at' (distance of the plane from the origin along the normal), "
                             "'point', or 'gap_mm' (distance below the part's lowest point; 0 = touching)" % (k + 1))
        planes.append({"normal": n, "point": q, "spec": spec})
    return planes


def build_deck(model, case, mat, kind="nonlinear", mesh10=None):
    """Return (deck text, info dict). Raises ValueError for cases this module cannot express."""
    mesh10 = mesh10 or Mesh10(model)
    notes, warnings = [], []
    info = {"mesh10": mesh10, "notes": notes, "warnings": warnings}
    out = ["** device-forge: CalculiX deck (mm, N, MPa, tonne, s)", "*NODE, NSET=NALL"]
    for i, (x, y, z) in enumerate(mesh10.coords, 1):
        out.append("%d, %.10g, %.10g, %.10g" % (i, x, y, z))
    out.append("*ELEMENT, TYPE=C3D10, ELSET=EALL")
    for i, row in enumerate(mesh10.conn, 1):
        out.append("%d, " % i + ", ".join(str(int(v)) for v in row))

    # ---- material
    plast = _plastic_table(mat, case.get("plasticity"), notes)
    out += ["*MATERIAL, NAME=MAT1", "*ELASTIC", "%.8g, %.6g" % (mat["E"], mat["nu"]),
            "*DENSITY", "%.8g" % mat["rho"]]
    if plast:
        out.append("*PLASTIC")
        out += ["%.8g, %.8g" % (s, e) for s, e in plast]
    out.append("*SOLID SECTION, ELSET=EALL, MATERIAL=MAT1")
    if kind == "impact":
        out += ["*NSET, NSET=NONE1", "1", "*ELSET, ELSET=EONE", "1"]      # cheap print targets, see _impact_step
    info["plastic"] = bool(plast)
    info["yield_MPa"] = mat.get("yield")

    factor = float(case.get("load_factor", 1.0))
    nl = bool(case.get("nlgeom", True))

    # ---- supports (and prescribed displacements)
    fixed_sets, prescribed, fix_names = [], [], []
    nfix_all = set()
    for k, bc in enumerate(case.get("fixed", []) or []):
        ids, _mask = model.facet_ids(bc["region"], "fixed region")
        nodes = mesh10.facet_nodes(ids)
        name = "FIX%d" % (k + 1)
        out += ["*NSET, NSET=%s" % name, _fmt_list(nodes)]
        nfix_all.update(int(n) for n in nodes)
        dofs = bc.get("dofs", "xyz")
        if "value" in bc:
            prescribed.append((name, dofs, float(bc["value"]) * factor))
        fixed_sets.append((name, dofs, "value" in bc))
        fix_names.append((name, str(bc.get("name") or "fixed%d" % (k + 1))))
    if nfix_all:
        out += ["*NSET, NSET=NFIX", _fmt_list(sorted(nfix_all))]
    info["has_fixed"] = bool(nfix_all)
    info["fix_names"] = fix_names
    info["fix_dofs"] = {name: dofs for name, dofs, _v in fixed_sets}

    # ---- rigid planes by gap elements (node to plane; CalculiX GAPUNI: part node first, a fixed dummy node second)
    planes = _contact_planes(case, mesh10.coords)
    info["planes"] = []
    if kind == "impact" and not planes:
        raise ValueError("impact case needs a 'contact' plane (the floor), e.g. "
                         "{\"plane\": {\"normal\": [0, 0, 1], \"gap_mm\": 0}}")
    el_id = mesh10.conn.shape[0]
    node_id = mesh10.n_nodes
    plane_sets, dummy_lines, gap_rows = [], [], []
    for pi, pl in enumerate(planes):
        n, q, spec = pl["normal"], pl["point"], pl["spec"]
        ids, _ = model.facet_ids(spec.get("region", "all"), "contact region")
        nodes = mesh10.facet_nodes(ids)
        clear = (mesh10.coords[nodes - 1] - q) @ n
        if "search_mm" in spec:
            nodes, clear = nodes[clear <= float(spec["search_mm"])], clear[clear <= float(spec["search_mm"])]
        if (clear < -1e-6).any():
            warnings.append("contact plane %d: %d surface nodes start below the plane (interference); they are treated as touching"
                            % (pi + 1, int((clear < -1e-6).sum())))
        if len(nodes) == 0:
            raise ValueError("contact plane %d: no surface node selected. Check 'at'/'point', the normal (it must point from "
                             "the plane toward the part) and 'search_mm'" % (pi + 1))
        # penalty stiffness scales with the size of the elements that touch the contact nodes (a graded mesh has small
        # elements at the contact and big ones elsewhere: the global mean would make the spring far too stiff)
        local = np.isin(mesh10.conn, nodes).any(axis=1)
        h_el = float(np.cbrt(model.el_vol[local].mean() if local.any() else model.el_vol.mean()) * 1.3)
        k_n = float(spec.get("stiffness_N_per_mm", mat["E"] * h_el * float(spec.get("stiffness_factor", 30.0))))
        node_id += 1
        dummy_lines.append("%d, %.10g, %.10g, %.10g" % (node_id, q[0], q[1], q[2]))
        first = el_id + 1
        for nd, c in zip(nodes, np.maximum(clear, 0.0)):
            el_id += 1
            gap_rows.append((el_id, int(nd), node_id, float(c), pi))
        info.setdefault("h_contact_mm", h_el)
        plane_sets.append({"dummy": node_id, "normal": n, "stiffness": k_n,
                           "tension": float(spec.get("tension_N", max(k_n * 1e-9, 1e-6))), "travel": float(spec.get("travel_mm", 0.0)),
                           "n_gaps": int(len(nodes)), "first_el": first, "last_el": el_id, "nodes": nodes,
                           "point": q})
        info["planes"].append({"normal": n.tolist(), "point": q.tolist(), "n_gaps": int(len(nodes)),
                               "stiffness_N_per_mm": k_n, "dummy_node": node_id})
    if planes:
        out.append("*NODE, NSET=NDUM")
        out += dummy_lines
        # one element set and *GAP card per distinct clearance and plane (flat contact patches share one clearance)
        groups = {}
        for e, a, b, c, pi in gap_rows:
            groups.setdefault((pi, round(c, 7)), []).append((e, a, b))
        for gi, ((pi, c), rows) in enumerate(sorted(groups.items()), 1):
            ps, n = plane_sets[pi], plane_sets[pi]["normal"]
            out.append("*ELEMENT, TYPE=GAPUNI, ELSET=GG%d" % gi)
            out += ["%d, %d, %d" % r for r in rows]
            out += ["*GAP, ELSET=GG%d" % gi,
                    # the tensile force at zero clearance must be positive: with 0 the spring matrix is singular
                    "%.7g, %.10g, %.10g, %.10g, 0., %.8g, %.6g" % (c, -n[0] + 0.0, -n[1] + 0.0, -n[2] + 0.0,
                                                                    ps["stiffness"], ps["tension"])]
    info["plane_sets"] = plane_sets
    if plane_sets and not nl:
        nl = True            # CalculiX only iterates its gap springs in a nonlinear (NLGEOM) step; without it they are evaluated once
        notes.append("contact uses the large-displacement formulation (CalculiX needs it to iterate the contact springs)")

    # ---- loads
    cloads, dloads, accel = {}, [], np.zeros(3)
    applied = np.zeros(3)
    follower = False
    for ld in case.get("loads", []) or []:
        if "gravity" in ld or "accel_g" in ld:
            accel += np.array(ld.get("gravity", [0, 0, 0]), float) + G_MM_S2 * np.array(ld.get("accel_g", [0, 0, 0]), float)
            continue
        ids, mask = model.facet_ids(ld["region"], "load region")
        area = float(model.farea[mask].sum())
        if "force" in ld:
            F = np.array(ld["force"], float) * factor
            applied += F
            fn = mesh10.facet_midnode_forces(ids, F / area)
            for nd, f in fn.items():
                cloads[nd] = cloads.get(nd, np.zeros(3)) + f
        elif "pressure" in ld:
            elems, faces = mesh10.facet_faces(ids)
            p = float(ld["pressure"]) * factor
            dloads += ["%d, P%d, %.10g" % (e, f, p) for e, f in zip(elems, faces)]
            follower = True
        elif "torque" in ld:
            raise ValueError("nonlinear cases do not take a 'torque' load yet: apply it as a pair of opposite forces on two "
                             "regions, or check the linear case first")
        else:
            raise ValueError("load needs one of force / pressure / gravity / accel_g: %r" % (ld,))
    if np.linalg.norm(accel) > 0:
        accel = accel * factor
        dloads.append("EALL, GRAV, %.10g, %.10g, %.10g, %.10g" % (np.linalg.norm(accel), *(accel / np.linalg.norm(accel))))
        follower = True
    info["applied_N"] = applied.tolist()
    info["force_only"] = not follower

    if kind == "nonlinear":
        if not nfix_all and not planes:
            raise ValueError("nonlinear case needs 'fixed' supports or a 'contact' plane: the part would float away")
        _static_steps(out, case, info, fixed_sets, prescribed, cloads, dloads, plane_sets, factor, nl)
    else:
        _impact_step(out, case, info, mat, mesh10, fixed_sets, cloads, dloads, plane_sets, nl)
    return "\n".join(out) + "\n", info


def _increments(case, plastic=False):
    inc = case.get("increments") or {}
    first = 0.02 if plastic else 0.1
    return (float(inc.get("initial", first)), float(inc.get("min", 1e-6)), float(inc.get("max", 0.05 if plastic else 0.2)))


def _print_cards(out, info, every_el, plastic, full=True):
    """Output requests. `full=False` prints a single node and a single element for the fields (one-node set NONE1,
    one-element set EONE) so that a step can print the reaction forces at every increment without the field data."""
    nset, eset = ("NALL", "EALL") if full else ("NONE1", "EONE")
    out.append("*NODE PRINT, NSET=%s, FREQUENCY=%d" % (nset, max(1, every_el)))
    out.append("U")
    if info.get("has_fixed"):
        out.append("*NODE PRINT, NSET=NFIX, TOTALS=ONLY, FREQUENCY=1")
        out.append("RF")
        for setname, _label in info.get("fix_names", []):
            out.append("*NODE PRINT, NSET=%s, TOTALS=ONLY, FREQUENCY=1" % setname)
            out.append("RF")
    if info["plane_sets"]:
        out.append("*NODE PRINT, NSET=NDUM, FREQUENCY=1")
        out.append("RF")
    out.append("*EL PRINT, ELSET=%s, FREQUENCY=%d" % (eset, max(1, every_el)))
    out.append("S")
    if plastic:
        out.append("PEEQ")


def _bc_lines(fixed_sets, prescribed, plane_sets, factor, release=False):
    lines = ["*BOUNDARY"]
    done = set()
    for name, dofs, has_val in fixed_sets:
        if has_val:
            continue
        for ax in dofs:
            d = "xyz".index(ax) + 1
            lines.append("%s, %d, %d, 0." % (name, d, d))
    for name, dofs, val in prescribed:
        for ax in dofs:
            d = "xyz".index(ax) + 1
            lines.append("%s, %d, %d, %.10g" % (name, d, d, 0.0 if release else val))
    for ps in plane_sets:
        n = ps["normal"]
        for d in range(3):
            v = 0.0 if release else ps["travel"] * factor * n[d]
            lines.append("%d, %d, %d, %.10g" % (ps["dummy"], d + 1, d + 1, v))
    return lines if len(lines) > 1 else []


def _static_steps(out, case, info, fixed_sets, prescribed, cloads, dloads, plane_sets, factor, nl):
    inc0, incmin, incmax = _increments(case, info["plastic"])
    n_est = int(round(1.0 / inc0)) + 1
    every = max(1, n_est // 6)
    plastic = info["plastic"]
    out.append("*STEP, INC=%d%s" % (int(case.get("max_increments", 3000)), ", NLGEOM" if nl else ""))
    out.append("*STATIC")
    out.append("%.6g, 1., %.6g, %.6g" % (inc0, incmin, incmax))
    # zero-valued supports are written in the step so that OP=NEW in the unloading step keeps them
    out += _bc_lines(fixed_sets, prescribed, plane_sets, factor)
    if cloads:
        out.append("*CLOAD")
        for nd, f in sorted(cloads.items()):
            for d in range(3):
                if abs(f[d]) > 0:
                    out.append("%d, %d, %.10g" % (nd, d + 1, f[d]))
    if dloads:
        out.append("*DLOAD")
        out += dloads
    _print_cards(out, info, every, plastic)
    out.append("*END STEP")
    info["unload"] = bool(case.get("unload"))
    if case.get("unload"):
        out.append("*STEP, INC=%d%s" % (int(case.get("max_increments", 3000)), ", NLGEOM" if nl else ""))
        out.append("*STATIC")
        out.append("%.6g, 1., %.6g, %.6g" % (inc0, incmin, incmax))
        out += _bc_lines(fixed_sets, prescribed, plane_sets, factor, release=True)
        out.append("*CLOAD, OP=NEW")
        out.append("*DLOAD, OP=NEW")
        _print_cards(out, info, 1000, plastic)
        out.append("*END STEP")


def _impact_step(out, case, info, mat, mesh10, fixed_sets, cloads, dloads, plane_sets, nl):
    plane = plane_sets[0]
    n = plane["normal"]
    if "velocity_mm_s" in case:
        v = np.array(case["velocity_mm_s"], float)
    elif "drop_height_mm" in case:
        speed = float(np.sqrt(2.0 * G_MM_S2 * float(case["drop_height_mm"])))
        v = -n * speed
    else:
        raise ValueError("impact case needs 'drop_height_mm' or 'velocity_mm_s'")
    info["velocity_mm_s"] = v.tolist()
    mass_t = float(mesh10.model.el_vol.sum() * mat["rho"])
    info["mass_t"] = mass_t
    # time scales: stress-wave transit of the part, and an estimate of the contact duration
    diag = float(np.linalg.norm(mesh10.vertices.max(0) - mesh10.vertices.min(0)))
    c = float(np.sqrt(mat["E"] / mat["rho"]))
    default_T = max(6.0 * diag / c, 2e-5)
    T = float(case.get("duration_s", default_T))
    dt = float(case.get("dt_s", T / float(case.get("steps", 400))))
    alpha = float(case.get("alpha", -0.1))
    plastic = info["plastic"]
    out.append("*INITIAL CONDITIONS, TYPE=VELOCITY")
    for d in range(3):
        if abs(v[d]) > 0:
            out.append("NALL, %d, %.10g" % (d + 1, v[d]))
    # CalculiX has ONE output frequency for every print request (the last FREQUENCY on any card applies to all of them),
    # so a dense contact-force history and sparse field snapshots cannot share a step. The run is therefore cut into
    # windows: a long step that prints the contact force at every increment and nothing but one node and one element
    # for the fields, then a one-increment step that prints the whole displacement and stress field.
    n_total = max(2, int(round(T / dt)))
    n_snap = max(1, min(int(case.get("snapshots", 30)), n_total // 2))
    per_win = max(2, n_total // n_snap)
    n_win = max(1, n_total // per_win)
    info["n_windows"], info["incs_per_window"] = n_win, per_win
    T = per_win * n_win * dt
    for w in range(n_win):
        for snap in (False, True):
            period = dt if snap else (per_win - 1) * dt
            out.append("*STEP, INC=%d%s" % (int(case.get("max_increments", 200000)), ", NLGEOM" if nl else ""))
            out.append("*DYNAMIC, ALPHA=%.4g" % alpha)
            out.append("%.6g, %.6g, %.6g, %.6g" % (dt, period, dt / 1000.0, dt))
            if w == 0 and not snap:
                out += _bc_lines(fixed_sets, [], plane_sets, 1.0)
                if dloads:
                    out.append("*DLOAD")
                    out += dloads
            _print_cards(out, info, 1, plastic, full=snap)
            out.append("*END STEP")
    info["duration_s"], info["dt_s"] = T, dt
    info["wave_speed_m_s"] = c * 1e-3


# --------------------------------------------------------------------------------------
# running and reading results
# --------------------------------------------------------------------------------------
def run(deck, workdir, job="job", timeout=900, threads=None):
    exe = find_ccx()
    if not exe:
        raise CcxError("CalculiX (ccx) is not installed. On Debian/Ubuntu: apt-get install calculix-ccx, "
                       "or set %s to the executable." % ENV_VAR)
    os.makedirs(workdir, exist_ok=True)
    with open(os.path.join(workdir, job + ".inp"), "w") as f:
        f.write(deck)
    env = dict(os.environ)
    env["OMP_NUM_THREADS"] = str(threads or min(4, os.cpu_count() or 1))
    env["CCX_NPROC_EQUATION_SOLVER"] = env["OMP_NUM_THREADS"]
    try:
        p = subprocess.run([exe, "-i", job], cwd=workdir, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired as exc:
        raise CcxError("CalculiX did not finish within %d s (try a coarser mesh, larger increments, or a longer timeout)" % timeout) from exc
    return p.returncode, (p.stdout or "") + (p.stderr or "")


_NUM = re.compile(r"[-+]?\d+\.?\d*(?:[eE][-+]?\d+)?")


def read_sta(path):
    """Rows (step, increment, attempt, iterations, total time, step time, increment time) of the .sta file."""
    rows = []
    if not os.path.exists(path):
        return rows
    num = re.compile(r"[-+]?\d+\.?\d*(?:[eE][-+]?\d+)?")
    with open(path) as f:
        for line in f:
            vals = []
            for tok in line.split():
                t = tok.rstrip("U")
                if num.fullmatch(t):
                    vals.append(float(t))
            if len(vals) >= 7 and "STEP" not in line:
                rows.append(tuple(vals[:7]))
    return rows


def iter_blocks(path):
    """Yield (kind, set name, time, array) for each block of a CalculiX .dat file."""
    head = re.compile(r"^\s*(?P<kind>[a-zA-Z][a-zA-Z ]*?)\s*(?:\([^)]*\))?\s*for set\s+(?P<set>\S+)\s+and time\s+(?P<t>\S+)")
    kind = name = None
    t = 0.0
    buf = []

    def flush():
        if kind is not None and buf:
            arr = np.array(" ".join(buf).split(), float)
            yield kind, name, t, arr
    with open(path) as f:
        for line in f:
            m = head.match(line)
            if m:
                yield from flush()
                kind, name, t, buf = m.group("kind").strip().lower(), m.group("set"), float(m.group("t")), []
                continue
            if kind is not None and line[:1] in (" ", "\t") and line.lstrip()[:1] in "0123456789-+.":
                buf.append(line)
        yield from flush()


def von_mises(s6):
    sxx, syy, szz, sxy, sxz, syz = (s6[:, i] for i in range(6))
    return np.sqrt(0.5 * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2) + 3.0 * (sxy ** 2 + sxz ** 2 + syz ** 2))


# --------------------------------------------------------------------------------------
# reading a finished run
# --------------------------------------------------------------------------------------
def _read_dat(work, mesh10, kind):
    """Stream the .dat file once. Keeps the last saved state of each phase and the peaks over all saved increments."""
    nel, nn = mesh10.conn.shape[0], mesh10.n_nodes
    phases = {1: {}, 2: {}}
    peak_vm, peak_pe, peak_u = np.zeros(nel), np.zeros(nel), np.zeros(nn)
    peak_global, u_cur = -1.0, None
    nfix, planes, n_snap, rf_sets = [], {}, 0, {}
    path = os.path.join(work, "job.dat")
    if not os.path.exists(path):
        return {"phases": phases, "nfix": nfix, "planes": planes, "peak_vm": peak_vm, "peak_pe": peak_pe,
                "peak_u": peak_u, "U_peak": None, "snapshots": 0, "rf_sets": rf_sets}
    U_peak = None
    for kd, name, t, arr in iter_blocks(path):
        if name in ("NONE1", "EONE"):          # the one-node / one-element prints between the snapshots of an impact run
            continue
        phase = 2 if (kind == "nonlinear" and t > 1.0 + 1e-9) else 1
        ph = phases[phase]
        if kd.startswith("displacements"):
            a = arr.reshape(-1, 4)
            U = np.zeros((nn, 3))
            U[a[:, 0].astype(int) - 1] = a[:, 1:]
            ph["U"], ph["t_U"] = U, t
            u_cur = U
            peak_u = np.maximum(peak_u, np.linalg.norm(U, axis=1))
            n_snap += 1
        elif kd.startswith("stresses"):
            a = arr.reshape(-1, 8)
            if len(a) % nel:
                raise CcxError("unexpected stress output: %d values for %d elements" % (len(a), nel))
            vm = von_mises(a[:, 2:8]).reshape(nel, -1)
            ph["vm_max"], ph["vm_mean"], ph["t_S"] = vm.max(axis=1), vm.mean(axis=1), t
            peak_vm = np.maximum(peak_vm, ph["vm_max"])
            if ph["vm_max"].max() > peak_global:
                peak_global, U_peak = float(ph["vm_max"].max()), u_cur
        elif kd.startswith("equivalent plastic"):
            a = arr.reshape(-1, 3)
            pe = a[:, 2].reshape(nel, -1).max(axis=1)
            ph["peeq"], ph["t_P"] = pe, t
            peak_pe = np.maximum(peak_pe, pe)
        elif kd == "total force":
            if name == "NFIX":
                nfix.append((t, arr[:3].copy()))
            else:
                rf_sets.setdefault(name, []).append((t, arr[:3].copy()))
        elif kd == "forces":
            for row in arr.reshape(-1, 4):
                planes.setdefault(int(row[0]), []).append((t, row[1:4].copy()))
    return {"phases": phases, "nfix": nfix, "planes": planes, "peak_vm": peak_vm, "peak_pe": peak_pe,
            "peak_u": peak_u, "U_peak": U_peak, "snapshots": n_snap, "rf_sets": rf_sets}


def _first_error(log):
    for line in log.splitlines():
        if "*ERROR" in line:
            return line.strip()
    return None


def _probes(model, case, vm_max, vm_mean, peeq, umag):
    probes = {}
    for pr in case.get("probes", []) or []:
        q = pr.get("quantity", "vm_max")
        if q.startswith("vm") or q.startswith("peeq"):
            els = model.element_ids(pr.get("region", "all"))
            if len(els) == 0:
                raise ValueError("probe %r matched no elements" % pr.get("name"))
            if q.startswith("peeq"):
                if peeq is None:
                    raise ValueError("probe %r asks for peeq but the material stays elastic" % pr.get("name"))
                probes[pr["name"]] = float(peeq[els].max())
            else:
                probes[pr["name"]] = float(vm_max[els].max() if q == "vm_max" else vm_mean[els].mean())
        else:
            nds = model.node_ids(pr.get("region", "all"))
            if len(nds) == 0:
                raise ValueError("probe %r matched no nodes" % pr.get("name"))
            probes[pr["name"]] = float(umag[nds].max() if q == "disp_max" else umag[nds].mean())
    return probes


def _penetration(info, mesh10, U, t_frac, factor):
    """Deepest overlap of any part node with any rigid plane (mm), from the displacements of one saved state."""
    worst = 0.0
    for ps in info["plane_sets"]:
        n, q = ps["normal"], ps["point"]
        nodes = ps["nodes"]
        shift = ps["travel"] * factor * t_frac            # plane displacement along its normal
        d = (mesh10.coords[nodes - 1] + U[nodes - 1] - q) @ n - shift
        worst = max(worst, float(max(0.0, -d.min())))
    return worst


def _solve(model, case, mat, keep_fields, kind):
    from . import fem
    t0 = time.time()
    if not find_ccx():
        raise CcxError("%s cases need CalculiX (ccx). Install it (Debian/Ubuntu: apt-get install calculix-ccx) or set %s; "
                       "see references/simulation-playbook.md" % (kind, ENV_VAR))
    mesh10 = Mesh10(model)
    deck, info = build_deck(model, case, mat, kind, mesh10)
    warnings = list(info["warnings"]) + list(info["notes"])
    keep = case.get("keep_files")
    work = keep or tempfile.mkdtemp(prefix="forge_ccx_")
    try:
        t1 = time.time()
        rc, log = run(deck, work, "job", timeout=int(case.get("timeout_s", 1800)))
        solve_s = time.time() - t1
        dat = _read_dat(work, mesh10, kind)
        sta = read_sta(os.path.join(work, "job.sta"))
    finally:
        if not keep:
            shutil.rmtree(work, ignore_errors=True)
    err = _first_error(log)
    ph1 = dat["phases"][1]
    if "U" not in ph1:
        raise CcxError("CalculiX produced no result%s. Last lines of its log:\n%s"
                       % (" (%s)" % err if err else "", "\n".join(log.strip().splitlines()[-8:])))
    nel, N = mesh10.conn.shape[0], mesh10.N
    factor = float(case.get("load_factor", 1.0))
    finished = ("Job finished" in log) and rc == 0 and err is None
    last_t = sta[-1][4] if sta else ph1.get("t_U", 0.0)
    if kind == "nonlinear":
        n_steps = 2 if info.get("unload") else 1
        frac = min(last_t, 1.0)
        converged = finished and last_t >= n_steps * (1.0 - 1e-6)
        if not converged:
            warnings.append("the solution stopped at %.1f%% of the loading (%s): beyond that load the part has no equilibrium "
                            "(collapse), or the contact became unstable. The numbers below describe the last converged state "
                            "(load factor %.3g x the specified loads)" % (frac * 100.0, err or "no convergence", frac * factor))
        load_t = ph1.get("t_U", frac)
        t_frac = min(load_t, 1.0)
    else:
        converged = finished
        if not converged:
            warnings.append("the dynamic run stopped early (%s); results cover the saved increments up to t = %.3g s"
                            % (err or "no convergence", last_t))
        t_frac = 0.0
    if kind == "nonlinear" and frac < 0.02:
        raise CcxError("the nonlinear solution did not get past %.1f%% of the loading (%s). Check supports and contact, "
                       "reduce the load, or give smaller 'increments'" % (frac * 100, err or "no convergence"))

    # ---- state to report
    if kind == "impact":
        vm_max = dat["peak_vm"]
        vm_mean = ph1.get("vm_mean", vm_max)
        peeq = dat["peak_pe"] if info["plastic"] else None
        U_state = dat["U_peak"] if dat["U_peak"] is not None else ph1["U"]
        U_vert = U_state[:N] - U_state[:N].mean(axis=0)               # deformation, rigid-body motion removed
        umag_probe = np.linalg.norm(U_vert, axis=1)
    else:
        vm_max = ph1["vm_max"]
        vm_mean = ph1["vm_mean"]
        peeq = ph1.get("peeq") if info["plastic"] else None
        U_state = ph1["U"]
        U_vert = U_state[:N]
        umag_probe = np.linalg.norm(U_vert, axis=1)
    peak, p99 = float(vm_max.max()), float(np.percentile(vm_max, 99))
    metrics = {
        "converged": 1.0 if converged else 0.0,
        "max_disp_mm": float(umag_probe.max()),
        "max_vm_MPa": peak, "vm_p99_MPa": p99,
        "mass_g": float(model.el_vol.sum() * mat["rho"] * 1e6),
        "max_penetration_mm": _penetration(info, mesh10, U_state, t_frac, factor) if info["plane_sets"] else None,
    }
    if peeq is not None:
        metrics["max_peeq"] = float(peeq.max())
        metrics["plastic_volume_pct"] = float(100.0 * model.el_vol[peeq > 1e-5].sum() / model.el_vol.sum())
    elif info["yield_MPa"] and not info["plastic"]:
        metrics["sf_peak"] = float(info["yield_MPa"] / peak) if peak > 0 else None
        metrics["sf_p99"] = float(info["yield_MPa"] / p99) if p99 > 0 else None
    res = {"type": kind, "warnings": warnings, "ndof": int(3 * mesh10.n_nodes), "solve_s": solve_s,
           "converged": converged, "log_error": err, "planes": info["planes"],
           "plastic": info["plastic"], "snapshots": dat["snapshots"]}

    if kind == "nonlinear":
        metrics["load_factor_reached"] = float(frac * factor)
        metrics["collapse_load_factor"] = None if converged else float(frac * factor)
        res["collapse_method"] = None if converged else "solver stopped (limit load)"
        nf = [x for x in dat["nfix"] if x[0] <= load_t + 1e-9]
        reac = nf[-1][1].tolist() if nf else None
        if reac is not None:
            metrics["reaction_N"] = float(np.linalg.norm(reac))
        res["applied_N"] = info["applied_N"]
        if reac is not None:
            res["reaction_N"] = reac
        named, vecs = {}, {}
        for setname, label in info.get("fix_names", []):
            hist_rf = [x for x in dat["rf_sets"].get(setname, []) if x[0] <= load_t + 1e-9]
            if hist_rf:
                # only the components the support actually holds: a node shared with another support (a corner on a
                # symmetry plane and on the loaded face) carries the other support's force too
                dofs = info["fix_dofs"].get(setname, "xyz")
                vec = np.array([hist_rf[-1][1][i] if "xyz"[i] in dofs else 0.0 for i in range(3)])
                vecs[label] = vec.tolist()
                named[label] = float(np.linalg.norm(vec))
        if named:
            metrics["reactions"] = named
            res["reactions_N"] = vecs
        if reac is not None and info["force_only"] and not info["plane_sets"] and converged:
            ap = np.array(info["applied_N"])
            if np.linalg.norm(ap) > 1e-9:
                metrics["equilibrium_err_pct"] = float(np.linalg.norm(np.array(reac) + ap) / np.linalg.norm(ap) * 100.0)
        cf, cf_series = 0.0, []
        for ps in info["plane_sets"]:
            hist = [(t, float(v @ ps["normal"])) for t, v in dat["planes"].get(ps["dummy"], []) if t <= load_t + 1e-9]
            cf_series.append(hist)
        if cf_series and cf_series[0]:
            metrics["contact_force_N"] = float(sum(h[-1][1] for h in cf_series if h))
        if info.get("unload") and 2 in dat["phases"] and "U" in dat["phases"][2]:
            Ur = dat["phases"][2]["U"][:N]
            metrics["residual_disp_mm"] = float(np.linalg.norm(Ur, axis=1).max())
            if info["plastic"] and "peeq" in dat["phases"][2]:
                metrics["max_peeq_after_unload"] = float(dat["phases"][2]["peeq"].max())
            res["unloaded"] = True
        elif info.get("unload"):
            warnings.append("the unloading step did not complete; residual displacement is not available")
    else:
        ps = info["plane_sets"][0]
        series = [(t, float(v @ ps["normal"])) for t, v in dat["planes"].get(ps["dummy"], [])]
        if not series:
            raise CcxError("no contact force was written; the floor was never reached or the run failed")
        ts = np.array([s[0] for s in series])
        F = np.array([s[1] for s in series])
        m_t = info["mass_t"]
        v_in = float(abs(np.array(info["velocity_mm_s"]) @ ps["normal"]))
        order = np.argsort(ts)
        ts, F = ts[order], F[order]
        impulse = float(np.sum(0.5 * (F[1:] + F[:-1]) * np.diff(ts))) if len(ts) > 1 else 0.0
        # Implicit time stepping of an impact rings at the Nyquist frequency (a stiff flat impact shows a spike of about
        # twice the true force at first contact, then a zig-zag that decays over a few steps). The peak is taken from
        # a moving average over the longest of 4 increments, 4 element-transit times of the contact elements, and 5% of
        # the contact time; the raw maximum is kept.
        Fraw = float(F.max())
        raw_active = F > 0.05 * Fraw if Fraw > 0 else np.zeros_like(F, bool)
        raw_dur = float(ts[raw_active][-1] - ts[raw_active][0]) if raw_active.any() else 0.0
        dt_med = float(np.median(np.diff(ts))) if len(ts) > 1 else info["dt_s"]
        c_mm_s = info["wave_speed_m_s"] * 1e3
        w_time = max(4.0 * dt_med, 4.0 * info.get("h_contact_mm", 0.0) / c_mm_s, 0.05 * raw_dur)
        n_w = max(4, int(round(w_time / dt_med))) if dt_med > 0 else 4
        Fs = np.convolve(F, np.ones(n_w) / n_w, mode="same")
        Fpk = float(Fs.max())
        active = Fs > 0.05 * Fpk if Fpk > 0 else np.zeros_like(Fs, bool)
        dur = float(ts[active][-1] - ts[active][0]) if active.any() else 0.0
        metrics.update({
            "peak_contact_force_N": Fpk,
            "peak_contact_force_raw_N": Fraw,
            "force_smoothing_window_s": float(n_w * dt_med),
            "peak_decel_g": float(Fpk / (m_t * G_MM_S2)) if m_t > 0 else None,
            "impulse_Ns": impulse,
            "momentum_in_Ns": float(m_t * v_in),
            "restitution": float(impulse / (m_t * v_in) - 1.0) if m_t * v_in > 0 else None,
            "contact_duration_s": dur,
            "kinetic_energy_in_mJ": float(0.5 * m_t * v_in ** 2),
        })
        if Fpk <= 0:
            warnings.append("the part never touched the floor within duration_s; lengthen it")
        elif Fs[-1] > 0.05 * Fpk:
            warnings.append("contact was still active at the end of the run (force %.0f%% of the peak): impulse, restitution and "
                            "duration are incomplete. Lengthen 'duration_s'" % (100.0 * Fs[-1] / Fpk))
        if Fpk > 0 and Fraw > 1.3 * Fpk:
            warnings.append("the raw contact force peaks at %.0f N, %.1f times the reported peak: that is numerical ringing of the "
                            "time integration at first contact (a stiff flat impact). The reported peak is the force averaged "
                            "over %.3g s (%d increments). Read it as accurate to about 10%%, and treat the raw value as an upper "
                            "bound" % (Fraw, Fraw / Fpk, n_w * dt_med, n_w))
        if metrics["restitution"] is not None and metrics["restitution"] > 1.05:
            warnings.append("restitution above 1 (%.2f): the contact added energy. Use a smaller 'dt_s' or a lower "
                            "'stiffness_factor'" % metrics["restitution"])
        res["contact_history"] = {"t_s": ts.tolist(), "force_N": F.tolist(), "force_smoothed_N": Fs.tolist()}
        res["velocity_mm_s"] = info["velocity_mm_s"]
        res["duration_s"], res["dt_s"] = info["duration_s"], info["dt_s"]
    pen = metrics.get("max_penetration_mm")
    if pen is not None and pen > 0.05 * float(np.cbrt(model.el_vol.mean())):
        warnings.append("rigid-plane overlap reached %.3g mm (more than 5%% of an element): the contact is too soft; "
                        "raise 'stiffness_factor' on the contact plane" % pen)
    pr = _probes(model, case, vm_max, vm_mean, peeq, umag_probe)
    if pr:
        metrics["probes"] = pr
    res["metrics"] = metrics
    res["hotspots"] = fem._hotspots(model, vm_max)
    res["total_s"] = time.time() - t0
    if keep_fields:
        res["fields"] = {"U": U_vert.T.copy(), "vm_el_max": vm_max, "vm_el_mean": vm_mean,
                         "umag": np.linalg.norm(U_vert, axis=1)}
    return res


def solve_nonlinear(model, case, mat, keep_fields=False):
    return _solve(model, case, mat, keep_fields, "nonlinear")


def solve_impact(model, case, mat, keep_fields=False):
    return _solve(model, case, mat, keep_fields, "impact")

