"""Folding drone arm: the moving part (knuckle + bar + motor boss). Dimensions in mm, N, MPa.

Frame: hinge (pivot) axis = Z through the origin. Deployed arm points along +X.
The arm sits between the two lugs of the body clevis (clevis.py in this folder), z from 0 to t.
Folds clockwise (seen from +Z) by 90 deg to point along -Y.
"""
import math
import cadquery as cq

MATERIAL = "Al6061-T6"
PARAMS = {
    "L": 110.0,          # pivot axis to motor axis
    "w": 11.0,           # bar width (y) at the knuckle
    "w_tip": 8.5,        # bar width at the motor boss (taper in plan view)
    "t": 5.5,            # bar thickness (z)
    "knuckle_r": 11.0,   # round end that turns inside the clevis
    "boss_r": 15.0,      # motor boss radius
    "pivot_d": 4.0,      # hinge pin hole (4 mm ground steel pin)
    "lock_d": 2.5,       # spring lock-pin hole: 2.5 mm nominal, reamed H7 for a h6 pin
    "lock_r": 7.5,       # lock hole radius from the pivot
    "motor_pat": 16.0,   # motor bolt square (16 x 16, M3)
    "motor_hole_d": 3.2,
    "motor_center_d": 8.0,
    "fillet": 3.0,
    "thrust_N": 18.0,    # design thrust of one motor incl. 1.5x manoeuvre factor (12 N peak static)
    "yaw_Nmm": 150.0,    # prop reaction torque at peak thrust
    "crash_N": 40.0,     # screening hard-landing load on the motor boss
}


def build(p):
    L, w, t = p["L"], p["w"], p["t"]
    wt = p["w_tip"]
    bar = cq.Workplane("XY").polyline([(0, -w / 2), (L, -wt / 2), (L, wt / 2), (0, w / 2)]).close().extrude(t)
    knuckle = cq.Workplane("XY").circle(p["knuckle_r"]).extrude(t)
    boss = cq.Workplane("XY").center(L, 0).circle(p["boss_r"]).extrude(t)
    body = bar.union(knuckle).union(boss)
    f = p["fillet"]
    if f > 0.1:
        hw = w / 2
        for _ in range(4):   # half width of the tapered bar where it meets the knuckle circle
            xk = math.sqrt(p["knuckle_r"] ** 2 - hw ** 2)
            hw = (w + (wt - w) * xk / L) / 2
        xb = L - math.sqrt(p["boss_r"] ** 2 - (wt / 2) ** 2)
        for x in (xk, xb):
            sel = cq.selectors.BoxSelector((x - 0.3, -w / 2 - 0.3, -0.1), (x + 0.3, w / 2 + 0.3, t + 0.1))
            body = body.edges("|Z").edges(sel).fillet(f)
    cut = lambda wp, x, y, d: wp.cut(cq.Workplane("XY").center(x, y).circle(d / 2).extrude(t + 2).translate((0, 0, -1)))
    body = cut(body, 0, 0, p["pivot_d"])
    body = cut(body, p["lock_r"], 0, p["lock_d"])      # deployed lock position
    body = cut(body, 0, p["lock_r"], p["lock_d"])      # folded lock position (arm turned 90 deg clockwise)
    body = cut(body, L, 0, p["motor_center_d"])
    h = p["motor_pat"] / 2
    for sx in (-1, 1):
        for sy in (-1, 1):
            body = cut(body, L + sx * h, sy * h, p["motor_hole_d"])
    return body


def _cases_for(p, up):
    t, L, w = p["t"], p["L"], p["w"]
    # unilateral contact with the lugs: the outer part of the knuckle presses the lug on the side the arm
    # moves toward, the inner part presses the other lug (see notes.md)
    outer, inner = [[2, -p["knuckle_r"], 0], [10, p["knuckle_r"], 0]], [[-10, -p["knuckle_r"], 0], [-2, p["knuckle_r"], 0]]
    z_out = t if up else 0.0
    z_in = 0.0 if up else t
    sup = [
        {"region": {"box": [[outer[0][0], outer[0][1], z_out - 0.01], [outer[1][0], outer[1][1], z_out + 0.01]]}, "dofs": "z"},
        {"region": {"box": [[inner[0][0], inner[0][1], z_in - 0.01], [inner[1][0], inner[1][1], z_in + 0.01]]}, "dofs": "z"},
        {"region": {"cyl": {"axis": "z", "center": [0, 0], "r": p["pivot_d"] / 2 + 0.05, "range": [0, t]}}, "dofs": "xy"},
        {"region": {"cyl": {"axis": "z", "center": [p["lock_r"], 0], "r": p["lock_d"] / 2 + 0.05, "range": [0, t]}}, "dofs": "xy"},
    ]
    return sup


def cases(p):
    t, L, w = p["t"], p["L"], p["w"]
    under = {"box": [[L - 12, -12, -0.01], [L + 12, 12, 0.01]]}       # underside of the motor boss (bolt heads)
    topf = {"box": [[L - 12, -12, t - 0.01], [L + 12, 12, t + 0.01]]}
    probe_root = {"name": "bar_root", "region": {"box": [[11, -w / 2, 0], [30, w / 2, t]]}, "quantity": "vm_max"}
    probe_knuckle = {"name": "knuckle_neck", "region": {"box": [[3, -p["knuckle_r"], 0], [11, p["knuckle_r"], t]]}, "quantity": "vm_max"}
    return {
        "flight": {   # max thrust x 1.5 pulls the boss up (bolt heads under the boss) + prop reaction torque
            "type": "static",
            "fixed": _cases_for(p, True),
            "loads": [{"region": under, "force": [0, 0, p["thrust_N"]]},
                      {"region": under, "torque": -p["yaw_Nmm"], "axis": "z", "center": [L, 0, 0]}],
            "probes": [probe_root, probe_knuckle],
        },
        "crash": {    # hard landing / tip strike pushes the boss down
            "type": "static",
            "fixed": _cases_for(p, False),
            "loads": [{"region": topf, "force": [0, 0, -p["crash_N"]]}],
            "probes": [probe_root, probe_knuckle],
        },
        "yaw_fold": {  # prop strike 5x yaw torque tries to fold the arm: reacted by the lock pin
            "type": "static",
            "fixed": [
                {"region": {"cyl": {"axis": "z", "center": [0, 0], "r": p["pivot_d"] / 2 + 0.05, "range": [0, t]}}, "dofs": "xyz"},
                {"region": {"cyl": {"axis": "z", "center": [p["lock_r"], 0], "r": p["lock_d"] / 2 + 0.05, "range": [0, t]}}, "dofs": "xy"},
            ],
            "loads": [{"region": under, "torque": -5 * p["yaw_Nmm"], "axis": "z", "center": [L, 0, 0]}],
            "probes": [probe_knuckle],
        },
        "modal": {"type": "modal", "n_modes": 4,
                  "fixed": [{"region": {"cyl": {"axis": "z", "center": [0, 0], "r": p["pivot_d"] / 2 + 0.05, "range": [0, t]}}, "dofs": "xyz"},
                            {"region": {"box": [[2, -p["knuckle_r"], t - 0.01], [10, p["knuckle_r"], t + 0.01]]}, "dofs": "xyz"},
                            {"region": {"box": [[-10, -p["knuckle_r"], -0.01], [-2, p["knuckle_r"], 0.01]]}, "dofs": "xyz"}]},
    }
