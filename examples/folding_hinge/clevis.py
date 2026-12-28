"""Body-side hinge clevis for the folding drone arm. Dimensions in mm, N, MPa.

Same frame as arm.py: hinge axis = Z through the origin; the arm turns between the two lugs.
The clevis is screwed to the fuselage side wall by two M3 screws through the web (screws along +X).
"""
import math
import cadquery as cq

MATERIAL = "Al6061-T6"
PARAMS = {
    "t_arm": 5.5,        # arm thickness that runs between the lugs
    "gap_clear": 0.3,    # total axial clearance (0.15 each side)
    "lug_t": 3.5,        # thickness of each lug
    "lug_r": 18.0,       # lug outline radius around the pivot
    "web_t": 4.0,        # web thickness (x)
    "web_off": 20.0,     # web outer face distance behind the pivot (x = -web_off)
    "pivot_d": 4.0,
    "lock_d": 2.5,       # 2.5 mm nominal, reamed H7 for a h6 pin
    "lock_r": 7.5,
    "dowel_d": 3.0,      # stop dowel, pressed into both lugs
    "dowel_x": 11.0,
    "dowel_y": 6.9,      # = bar half-width at x = dowel_x (5.375) + dowel radius 1.5 + 0.025 gap
    "screw_d": 3.4,      # M3 clearance
    "screw_y": 10.0,
    "fillet": 2.0,
    # loads handed over by the arm (N, N*mm), see notes.md
    "thrust_N": 18.0,
    "crash_N": 40.0,
    "yaw_Nmm": 150.0,
    "contact_x": 6.0,    # lever of the contact patches about the pivot
    "L": 110.0,
}


def _z0(p):          # underside of the bottom lug / top of the stack
    g = p["t_arm"] + p["gap_clear"]
    zb = -(p["lug_t"] + p["gap_clear"] / 2)
    return zb, zb + p["lug_t"], zb + p["lug_t"] + g, zb + 2 * p["lug_t"] + g   # bottom lug [0,1], top lug [2,3]


def build(p):
    r, wo, wt = p["lug_r"], p["web_off"], p["web_t"]
    z0, z1, z2, z3 = _z0(p)

    def lug(za, zb_):
        disc = cq.Workplane("XY").circle(r).extrude(zb_ - za).translate((0, 0, za))
        rect = cq.Workplane("XY").box(wo, 2 * r, zb_ - za, centered=False).translate((-wo, -r, za))
        return disc.union(rect)

    web = cq.Workplane("XY").box(wt, 2 * r, z3 - z0, centered=False).translate((-wo, -r, z0))
    body = lug(z0, z1).union(lug(z2, z3)).union(web)
    f = p["fillet"]
    if f > 0.1:
        # inside corners where the lugs meet the web (edges along Y at x = -wo + wt)
        sel = cq.selectors.BoxSelector((-wo + wt - 0.1, -r - 0.1, z0 - 0.1), (-wo + wt + 0.1, r + 0.1, z3 + 0.1))
        body = body.edges("|Y").edges(sel).fillet(f)
    zc = (z0 + z3) / 2

    def hole(wp, x, y, d, za, zb_):
        return wp.cut(cq.Workplane("XY").center(x, y).circle(d / 2).extrude(zb_ - za + 2).translate((0, 0, za - 1)))

    body = hole(body, 0, 0, p["pivot_d"], z0, z3)
    body = hole(body, p["lock_r"], 0, p["lock_d"], z2, z3)           # lock pin guide in the top lug only
    body = hole(body, p["dowel_x"], p["dowel_y"], p["dowel_d"], z0, z3)
    for s in (-1, 1):                                                  # M3 screws through the web
        body = body.cut(cq.Workplane("YZ").center(s * p["screw_y"], zc).circle(p["screw_d"] / 2)
                        .extrude(wt + 2).translate((-wo - 1, 0, 0)))
    return body


def cases(p):
    z0, z1, z2, z3 = _z0(p)
    zc = (z0 + z3) / 2
    r, wo, wt = p["lug_r"], p["web_off"], p["web_t"]
    cx, lev = p["contact_x"], p["L"]
    fix = [{"region": {"cyl": {"axis": "x", "center": [s * p["screw_y"], zc], "r": p["screw_d"] / 2 + 0.05,
                               "range": [-wo - 0.1, -wo + wt + 0.1]}}, "dofs": "xyz"} for s in (-1, 1)]

    def patch(x0, x1, z, up):   # patch where the arm bears on a lug face (inner faces of the stack)
        return {"box": [[x0, -p["t_arm"] * 1.2, z - 0.01], [x1, p["t_arm"] * 1.2, z + 0.01]]}

    def pair(F, up):
        # moment balance of the arm: R_out*cx + R_in*cx = F*L ; R_out - R_in = F (up) -> bearing reactions on the lugs
        Rn = F * (lev / cx + 1) / 2
        Rf = F * (lev / cx - 1) / 2
        if up:   # arm lifted at the tip: outer part presses the top lug up, inner part presses the bottom lug down
            return [{"region": patch(2, 10, z2, True), "force": [0, 0, Rn]},
                    {"region": patch(-10, -2, z1, False), "force": [0, 0, -Rf]}]
        return [{"region": patch(2, 10, z1, False), "force": [0, 0, -Rn]},
                {"region": patch(-10, -2, z2, True), "force": [0, 0, Rf]}]

    probe_lug = {"name": "top_lug_root", "region": {"box": [[-wo + wt, -r, z2], [-wo + wt + 6, r, z3]]}, "quantity": "vm_max"}
    probe_lug_b = {"name": "bottom_lug_root", "region": {"box": [[-wo + wt, -r, z0], [-wo + wt + 6, r, z1]]}, "quantity": "vm_max"}
    # yaw: torque T about the pivot is carried by the lock pin (at radius lock_r) and the pivot pin: a force couple
    Fy = 5 * p["yaw_Nmm"] / p["lock_r"]
    lockwall = {"cyl": {"axis": "z", "center": [p["lock_r"], 0], "r": p["lock_d"] / 2 + 0.05, "range": [z2, z3]}}
    pivwall = {"cyl": {"axis": "z", "center": [0, 0], "r": p["pivot_d"] / 2 + 0.05, "range": [z0, z3]}}
    return {
        "flight": {"type": "static", "fixed": fix, "loads": pair(p["thrust_N"], True), "probes": [probe_lug, probe_lug_b]},
        "crash": {"type": "static", "fixed": fix, "loads": pair(p["crash_N"], False), "probes": [probe_lug, probe_lug_b]},
        "yaw_fold": {"type": "static", "fixed": fix,
                     "loads": [{"region": lockwall, "force": [0, -Fy, 0]}, {"region": pivwall, "force": [0, Fy, 0]}],
                     "probes": [probe_lug]},
        "modal": {"type": "modal", "n_modes": 3, "fixed": fix},
    }
