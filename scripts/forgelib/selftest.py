"""Self-test: checks the whole CAD -> mesh -> FEM chain against closed-form answers.

Run `python3 scripts/forge.py selftest`. If every line says PASS the toolchain in this sandbox is trustworthy;
if one fails, do not rely on simulation numbers until it is fixed.
"""
import os
import math
import sys
import tempfile
import time


def _row(rows, name, ok, detail):
    rows.append((name, bool(ok), detail))
    print("%-34s %s  %s" % (name, "PASS" if ok else "FAIL", detail))
    sys.stdout.flush()


def _limits(rows):
    from . import limits
    thin = {"metrics": {"cad.volume_mm3": 1000.0, "cad.area_mm2": 1000.0, "cad.bbox_x": 100, "cad.bbox_y": 50,
                        "cad.bbox_z": 10}, "cases": {"load": {"type": "static", "material": {"name": "PETG"},
                                                              "conditions": {"loads": [{"accel_g": [0, 0, -50]}]}}}}
    mains = {"rails": {"HV": {"vmax": 325.0}}, "nets": {"AC_L": [], "AC_N": [], "USB_DP": []},
             "parts": {"U1": {"value": "ESP32-C3", "footprint": "QFN-32"}}}
    want = {"L10", "L12", "L13", "L14", "L20", "L21", "L01", "L02", "L03", "L04", "L06"}
    got = {f["code"] for f in limits.scan(result=thin, netlist=mains, text="A medical pump opened 10,000 times.")}
    clean = limits.scan(result={"metrics": {"cad.volume_mm3": 50000.0, "cad.area_mm2": 5000.0, "cad.bbox_x": 40,
                                            "cad.bbox_y": 40, "cad.bbox_z": 40}, "cases": {}})
    _row(rows, "limits: seeded design is flagged, clean one is not", want <= got and not clean,
         "found %s; missed %s; clean design findings: %d" % (sorted(got & want), sorted(want - got) or "none", len(clean)))


def _validate(rows):
    from . import validate
    # Worked by hand: (13.5 - 13.6) / 13.6 = -0.74 %, inside 15 %; (1.0 - 2.0) / 2.0 = -50 %, and a model that predicts
    # less displacement than was measured is on the unsafe side.
    out = validate.compare({"cad.mass_g": 13.5, "static.max_disp_mm": 1.0},
                           [{"metric": "cad.mass_g", "value": 13.6, "uncertainty": 0.1},
                            {"metric": "static.max_disp_mm", "value": 2.0}])
    mass, disp = out["rows"]
    ok = (mass["agrees"] and abs(mass["error_pct"] + 0.74) < 0.01 and not disp["agrees"]
          and abs(disp["error_pct"] + 50.0) < 1e-9 and out["summary"]["optimistic"] == ["static.max_disp_mm"])
    _row(rows, "validate: optimistic model is caught", ok,
         "mass %+.2f%% agrees, displacement %+.0f%% flagged optimistic" % (mass["error_pct"], disp["error_pct"]))


def _impedance(rows):
    """The trace-impedance solver against an exact result, and the microstrip formula against the solver."""
    import math
    from . import tline, tline2d
    b, er = 1.0, 4.0
    w = 2.0 * math.log(1.0 + math.sqrt(2.0)) / math.pi * b       # K(k) = K(k') here, so Z0 is exactly 30 pi / sqrt(er) for a thin strip
    z = tline2d.line([(b, er)], (-w / 2, w / 2, b / 2, b / 2), ymax=b)["z0"]
    exact = 30.0 * math.pi / math.sqrt(er)
    _row(rows, "impedance: stripline exact point", abs(z / exact - 1.0) < 0.004,
         "field solver %.3f ohm vs Cohn's exact 30 pi / sqrt(er) = %.3f ohm (%+.2f%%)" % (z, exact, (z / exact - 1.0) * 100))
    r = tline.microstrip(h=1.6, er=4.4, z0=50)
    _row(rows, "impedance: microstrip vs solver", 2.8 < r["w_mm"] < 3.2 and abs(r["agreement_pct"]) < 1.0,
         "50 ohm on 1.6 mm FR-4 needs %.3f mm; formula and field solver differ by %+.2f%%" % (r["w_mm"], r["agreement_pct"]))


def _fluid(rows):
    """Pipe pressure drop against Hagen-Poiseuille, and the heat balance of a sealed box."""
    import math
    from . import fluid
    r = fluid.pipe(d_mm=2, length_m=1, flow_ml_min=60)                                       # water at 20 C, 1 mL/s
    exact = 128.0 * 1.0016e-3 * 1.0 * 1e-6 / (math.pi * 2e-3 ** 4)
    _row(rows, "fluid: laminar pipe (Hagen-Poiseuille)", abs(r["dp_pa"] / exact - 1.0) < 0.001,
         "%.0f Pa vs 128 mu L Q / (pi d^4) = %.0f Pa" % (r["dp_pa"], exact))
    b = fluid.enclosure(100, 100, 50, 2.0)
    skin, air = b["t_surface_c"] + 273.15, 298.15
    radiated = 0.9 * 5.670374419e-8 * b["area_m2"] * (skin ** 4 - air ** 4)
    _row(rows, "fluid: sealed box heat balance", abs(b["convection_w"] + b["radiation_w"] - 2.0) < 1e-6
         and abs(b["radiation_w"] / radiated - 1.0) < 1e-6 and 4.0 < b["rise_k"] < 6.0,
         "2 W leaves a 100 x 100 x 50 mm box %.1f K above ambient (%.2f W convected, %.2f W radiated)"
         % (b["rise_k"], b["convection_w"], b["radiation_w"]))


def _kicad(rows):
    """KiCad opens a board this toolchain made, refills the pour and finds nothing wrong; skipped without KiCad."""
    import subprocess
    from . import kicadcheck
    try:
        kicad = kicadcheck.find_kicad()
    except kicadcheck.KiCadMissing:
        _row(rows, "kicad: board checked by KiCad itself", True, "SKIPPED: KiCad 8 or newer not installed (optional; scripts/tools/install_kicad.sh)")
        return
    here = os.path.dirname(os.path.abspath(__file__))
    sample = os.path.join(here, "..", "..", "examples", "sensor_node")
    with tempfile.TemporaryDirectory() as temp:
        made = subprocess.run([sys.executable, os.path.join(here, "..", "forge.py"), "pcb", "auto", os.path.join(sample, "netlist.json"),
                               "--size", "40x30", "--hole", "3,3,2.7", "--hole", "37,3,2.7", "--hole", "3,27,2.7", "--hole", "37,27,2.7",
                               "--lock", "J1=4,20,0", "--out", temp], capture_output=True, text=True, timeout=300)
        boards = [f for f in os.listdir(temp) if f.endswith(".kicad_pcb")]
        if made.returncode or not boards:
            _row(rows, "kicad: board checked by KiCad itself", False, "could not make the sample board: " + (made.stdout + made.stderr)[-200:])
            return
        try:
            result = kicadcheck.check(os.path.join(temp, boards[0]), kicad=kicad)
        except kicadcheck.CheckFailed as error:
            _row(rows, "kicad: board checked by KiCad itself", False, str(error))
            return
    matched = sum(1 for f in result["footprints"] if f["status"] == "match")
    _row(rows, "kicad: board checked by KiCad itself", result["ok"] and matched == len(result["footprints"]) > 0,
         "KiCad %s: %d errors, %d missing connections, %d of %d footprints match the library"
         % (result["kicad_version"], result["drc"]["n_errors"], result["drc"]["n_unconnected"], matched, len(result["footprints"])))


def _flow(rows):
    """OpenFOAM meshes and solves a short laminar tube; past the entrance its pressure gradient is Hagen-Poiseuille's."""
    import math
    import os
    import tempfile
    from . import cfd
    name = "flow: laminar tube in OpenFOAM"
    try:
        env = cfd.find_openfoam()[0]
    except cfd.OpenFOAMMissing:
        _row(rows, name, True, "SKIPPED: OpenFOAM not installed (optional; apt-get install openfoam)")
        return
    case = {"inlet": {"normal": "-x"}, "outlet": {"normal": "+x"}, "velocity_m_s": 0.005, "cells_across": 8,
            "taps": [{"axis": "x", "at": 35}, {"axis": "x", "at": 55}]}
    with tempfile.TemporaryDirectory() as temp:
        design = os.path.join(temp, "design.py")
        with open(design, "w") as f:
            f.write("import cadquery as cq\n\ndef build(p):\n    return cq.Workplane('YZ').circle(5).extrude(60)\n\n"
                    "def flow_cases(p):\n    return {'tube': %r}\n" % case)
        try:
            r = cfd.run(design, {}, os.path.join(temp, "out"), env=env)["cases"]["tube"]
        except (cfd.FlowError, ValueError, OSError) as error:
            _row(rows, name, False, str(error)[:200])
            return
    got = r["taps_pa"][0] - r["taps_pa"][1]
    exact = 32.0 * 1.002e-3 * 0.005 * 0.020 / 0.010 ** 2                      # water at 20 C, d = 10 mm, over 20 mm
    _row(rows, name, r["converged"] and abs(got / exact - 1.0) < 0.02,
         "%.5f Pa between x = 35 and 55 mm vs Hagen-Poiseuille %.5f Pa, %d cells" % (got, exact, r["cells"]))


def run():
    import cadquery as cq
    from . import fem, materials, meshing
    rows = []
    t_start = time.time()
    mat = materials.resolve("Al6061-T6")
    E, rho = mat["E"], mat["rho"]

    # ---- cantilever beam: static + modal ------------------------------------------
    L, b, h, P = 100.0, 10.0, 5.0, 20.0
    shape = cq.Workplane("XY").box(L, b, h, centered=(False, True, True)).val()
    nodes, tets, info = meshing.mesh_shape(shape, 2.0)
    model = fem.Model(nodes, tets, info["geom_tol"], info)
    _row(rows, "mesh: volume vs CAD", abs(info["volume_mm3"] - L * b * h) / (L * b * h) < 5e-3,
         "%d tets, backend %s, vol %.1f vs %.1f mm3, min quality %.3f" % (
             info["n_tets"], info["backend"], info["volume_mm3"], L * b * h, info["min_quality"]))

    case = {"type": "static",
            "fixed": [{"region": {"plane": {"axis": "x", "at": 0.0}}}],
            "loads": [{"region": {"plane": {"axis": "x", "at": L}}, "force": [0, 0, -P]}],
            "probes": [{"name": "mid_vm", "region": {"box": [[48, -5, -2.5], [52, 5, 2.5]]}, "quantity": "vm_max"}]}
    res = fem.run_case(model, case, mat)
    mt = res["metrics"]
    I = b * h ** 3 / 12.0
    d_an = P * L ** 3 / (3 * E * I)
    err = (mt["max_disp_mm"] - d_an) / d_an * 100
    _row(rows, "static: tip deflection", abs(err) < 3.0,
         "FEM %.4f mm vs beam theory %.4f mm (%+.2f%%)" % (mt["max_disp_mm"], d_an, err))
    s_an = 6 * P * (L - 50.0) / (b * h * h)
    s_fe = mt["probes"]["mid_vm"]
    _row(rows, "static: mid-span bending stress", abs(s_fe - s_an) / s_an < 0.10,
         "FEM %.2f MPa vs 6M/(bh^2) %.2f MPa (%+.1f%%)" % (s_fe, s_an, (s_fe - s_an) / s_an * 100))
    _row(rows, "static: reaction = applied load", abs(res["reaction_N"][2] - P) < 0.02 * P and mt["equilibrium_err_pct"] < 1.0,
         "reaction Fz %.3f N, applied %.3f N, equilibrium error %.4f%%" % (res["reaction_N"][2], P, mt["equilibrium_err_pct"]))
    m_cad = L * b * h * rho * 1e6
    _row(rows, "static: mass", abs(mt["mass_g"] - m_cad) / m_cad < 5e-3, "FEM %.3f g vs CAD %.3f g" % (mt["mass_g"], m_cad))

    # a flat stake with a filleted neck: TetGen over-refines it (15k elements, slivers); the mesher must fall back to fTetWild
    neck = _neck_part()
    vol = neck.Volume()
    bb = neck.BoundingBox()
    h_auto = meshing.auto_h(vol, neck.Area(), (bb.xlen ** 2 + bb.ylen ** 2 + bb.zlen ** 2) ** 0.5, 12000)[0]
    cwd0 = os.getcwd()
    try:
        with tempfile.TemporaryDirectory() as td:
            os.chdir(td)                  # fTetWild drops a __tracked_surface.stl in the working folder unless the mesher contains it
            try:
                _, _, ni = meshing.mesh_shape(neck, h_auto, max_tets=12000)
            finally:
                os.chdir(cwd0)
            litter = os.listdir(td)
        ok = (ni["n_tets"] <= 12000 and ni["min_quality"] > 0.05 and abs(ni["volume_mm3"] - vol) / vol < 0.01
              and not litter)
        detail = "%d tets, backend %s, min quality %.3f, volume %+.2f%% vs CAD, stray files left behind: %s" % (
            ni["n_tets"], ni["backend"], ni["min_quality"], (ni["volume_mm3"] - vol) / vol * 100, litter or "none")
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, "meshing failed: %s (is fTetWild installed? pip install pytetwild)" % str(exc)[:120]
    _row(rows, "mesh: filleted neck stays within budget, good elements, no stray files", ok, detail)

    mres = fem.run_case(model, {"type": "modal", "n_modes": 3,
                                "fixed": [{"region": {"plane": {"axis": "x", "at": 0.0}}}]}, mat)
    A = b * h
    f_an = (1.8751 ** 2 / (2 * math.pi)) * math.sqrt(E * I / (rho * A * L ** 4))
    f1 = mres["freq_Hz"][0]
    _row(rows, "modal: 1st bending frequency", abs(f1 - f_an) / f_an < 0.03,
         "FEM %.1f Hz vs Euler-Bernoulli %.1f Hz (%+.2f%%)" % (f1, f_an, (f1 - f_an) / f_an * 100))

    # ---- column: linear buckling against Euler, and the fatigue check against a hand calculation ---------
    colm = cq.Workplane("XY").box(100.0, 10.0, 10.0, centered=(False, False, False)).val()
    cn, ct, ci = meshing.mesh_shape(colm, 4.0)
    cmodel = fem.Model(cn, ct, ci["geom_tol"], ci)
    bres = fem.run_case(cmodel, {"type": "buckling", "n_modes": 1, "fixed": [{"region": {"plane": {"axis": "x", "at": 0.0}}}],
                                 "loads": [{"region": {"plane": {"axis": "x", "at": 100.0}}, "force": [-1000.0, 0, 0]}]}, mat)
    p_euler = math.pi ** 2 * E * (10.0 ** 4 / 12.0) / (2.0 * 100.0) ** 2
    p_fe = bres["metrics"]["critical_load_N"]
    _row(rows, "buckling: cantilever column load", abs(p_fe - p_euler) / p_euler < 0.03,
         "FEM %.0f N vs Euler %.0f N (%+.2f%%)" % (p_fe, p_euler, (p_fe - p_euler) / p_euler * 100))
    from . import fatigue
    fr = fatigue.check(100, -100, "Steel-S235", ka=1, kb=1)
    _row(rows, "fatigue: Goodman safety factor", abs(fr["sf_goodman"] - 1.8) < 1e-9 and fr["life_cycles"] is None,
         "check %.3f vs hand calculation Se/Sa = 180/100 = 1.800, unlimited life" % fr["sf_goodman"])
    rf = fatigue.rainflow([-2, 1, -3, 5, -1, 3, -4, 4, -2])
    counted = {}
    for rng, _, cnt in rf:
        counted[rng] = counted.get(rng, 0.0) + cnt
    mr = fatigue.miner([(500.0, 0.0, 1.0)], "Steel-S235", ka=1, kb=1)
    n_hand = 10.0 ** (3.0 + (math.log10(250.0) - math.log10(324.0)) / (math.log10(180.0 / 324.0) / 3.0))
    _row(rows, "fatigue: rainflow and Miner damage",
         counted == {3: 0.5, 4: 1.5, 6: 0.5, 8: 1.0, 9: 0.5} and abs(mr["life_repeats"] / n_hand - 1.0) < 1e-9,
         "ASTM E1049 example cycles match the published list; one 250 MPa reversed cycle: %.4g repeats vs "
         "S-N line by hand %.4g" % (mr["life_repeats"], n_hand))

    # ---- heat-sink style fin: steady thermal ----------------------------------------
    a, Lf, kf, hc, T0, Ta = 5.0, 50.0, 167.0, 25.0, 100.0, 20.0
    fin = cq.Workplane("XY").box(Lf, a, a, centered=(False, True, True)).val()
    nodes2, tets2, info2 = meshing.mesh_shape(fin, 2.5)
    model2 = fem.Model(nodes2, tets2, info2["geom_tol"], info2)
    tmat = materials.resolve({"base": "Al6061-T6", "k_WmK": kf})
    tcase = {"type": "thermal",
             "fixed_T": [{"region": {"plane": {"axis": "x", "at": 0.0}}, "T": T0}],
             "convection": [{"region": {"all": True, "not": [{"plane": {"axis": "x", "at": 0.0}},
                                                             {"plane": {"axis": "x", "at": Lf}}]},
                             "h_Wm2K": hc, "T_amb": Ta}]}
    tr = fem.run_case(model2, tcase, tmat)
    tm = tr["metrics"]
    mL = math.sqrt(hc * 1e-6 * 4 * a / (kf * 1e-3 * a * a)) * Lf
    tip_an = Ta + (T0 - Ta) / math.cosh(mL)
    q_an = math.sqrt(hc * 1e-6 * 4 * a * kf * 1e-3 * a * a) * (T0 - Ta) * math.tanh(mL)
    _row(rows, "thermal: fin tip temperature", abs(tm["T_min_C"] - tip_an) < 0.5,
         "FEM %.2f C vs fin theory %.2f C" % (tm["T_min_C"], tip_an))
    _row(rows, "thermal: fin heat rate", abs(tm["heat_out_convection_W"] - q_an) / q_an < 0.03,
         "FEM %.4f W vs fin theory %.4f W" % (tm["heat_out_convection_W"], q_an))
    _row(rows, "thermal: energy balance", tm["energy_balance_err_pct"] < 1.0,
         "imbalance %.4f%%" % tm["energy_balance_err_pct"])

    _nonlinear(rows)
    _limits(rows)
    _validate(rows)
    _electronics(rows)
    _pcb(rows)
    _pcb_library(rows)
    _impedance(rows)
    _fluid(rows)
    _kicad(rows)
    _flow(rows)
    _printcheck(rows)
    _learn(rows)

    bad = [r for r in rows if not r[1]]
    print("\n%d/%d checks passed in %.1fs" % (len(rows) - len(bad), len(rows), time.time() - t_start))
    return not bad


def _nonlinear(rows):
    """Nonlinear cases need CalculiX; both checks use closed-form answers (a bar with linear hardening, a rigid platen)."""
    from . import ccx, fem, materials, meshing
    import cadquery as cq
    if not ccx.find_ccx():
        _row(rows, "nonlinear: CalculiX checks", True, "SKIPPED: CalculiX not installed (optional; apt-get install calculix-ccx)")
        return
    mat = materials.resolve("Al6061-T6")
    E, sy, H = mat["E"], mat["yield"], 1000.0
    sym = [{"region": {"plane": {"axis": "x", "at": 0.0}}, "dofs": "x"}, {"region": {"plane": {"axis": "y", "at": 0.0}}, "dofs": "y"}]

    def model_of(shape, h):
        nodes, tets, info = meshing.mesh_shape(shape, h)
        return fem.Model(nodes, tets, info["geom_tol"], info)

    # tension bar past yield with linear hardening: force = A (sy + H (strain - sy/E) / (1 + H/E)) is exact for uniform stress
    L0, a, d = 40.0, 10.0, 0.8
    bar = model_of(cq.Workplane("XY").box(a / 2, a / 2, L0, centered=False).val(), 5.0)
    case = {"type": "nonlinear", "nlgeom": False, "plasticity": {"tangent_MPa": H},
            "fixed": sym + [{"region": {"plane": {"axis": "z", "at": 0.0}}, "dofs": "z"},
                            {"region": {"plane": {"axis": "z", "at": L0}}, "dofs": "z", "value": d, "name": "pull"}]}
    r = fem.run_case(bar, case, mat)
    eps = d / L0
    force = 4 * a * a / 4 * (sy + H * (eps - sy / E) / (1 + H / E))
    got = 4 * r["metrics"]["reactions"]["pull"]
    _row(rows, "nonlinear: plastic bar force", abs(got - force) / force < 0.01,
         "FEM %.1f N vs closed form %.1f N (%+.2f%%), strain %.4f past yield strain %.4f" % (got, force, (got - force) / force * 100, eps, sy / E))

    # a block pressed by a rigid plane: contact force = E A d / L
    Lz, w, dz = 20.0, 10.0, 0.02
    blk = model_of(cq.Workplane("XY").box(w, w, Lz, centered=False).val(), 4.0)
    case = {"type": "nonlinear", "plasticity": False,
            "fixed": sym + [{"region": {"plane": {"axis": "z", "at": Lz}}, "dofs": "z"}],
            "contact": [{"plane": {"normal": [0, 0, 1], "at": 0.0}, "travel_mm": dz, "region": {"plane": {"axis": "z", "at": 0.0}}}],
            "increments": {"initial": 0.5, "max": 0.5}}
    r = fem.run_case(blk, case, mat)
    exact = E * w * w * dz / Lz
    got = r["metrics"]["contact_force_N"]
    _row(rows, "nonlinear: rigid platen contact force", abs(got - exact) / exact < 0.02,
         "FEM %.1f N vs E A d / L = %.1f N (%+.2f%%)" % (got, exact, (got - exact) / exact * 100))


def _neck_part():
    """20 x 4.2 mm stake carrying a 32 x 20 x 30 mm block, with a 3 mm fillet where they meet (the plant-waterer's shape)."""
    import cadquery as cq
    w, t, L, bh, r = 20.0, 4.2, 40.0, 30.0, 3.0
    stake = cq.Workplane("XZ").polyline([(-w / 2, 0.0), (-w / 2, L + 1.0), (w / 2, L + 1.0), (w / 2, 0.0)]).close().extrude(t / 2.0, both=True)
    block = cq.Workplane("XY").box(32.0, 20.0, bh, centered=(True, True, False)).translate((0, 0, L))
    sel = cq.selectors.BoxSelector((-w / 2 - 0.1, -t / 2 - 0.1, L - 0.01), (w / 2 + 0.1, t / 2 + 0.1, L + 0.01))
    return stake.union(block).edges(sel).fillet(r).val()


def _good_circuit():
    from .netlist import Circuit
    c = Circuit("selftest_good")
    c.ground("GND")
    c.rail("VIN", (3.0, 4.2))
    c.rail("3V3", 3.3)
    c.part("J1", "BAT", "PinHeader_1x02_P2.54mm", [("1", "BAT+", "pwr_out"), ("2", "BAT-", "gnd")], kind="conn", verified=True)
    c.part("U1", "LDO", "SOT-23", [("1", "GND", "gnd"), ("2", "VOUT", "pwr_out"), ("3", "VIN", "pwr_in")], supply=(2.3, 6.0), verified=True)
    c.part("U2", "MCU", "SOIC-8", [("1", "VCC", "pwr_in"), ("2", "SDA", "io"), ("3", "SCL", "io"), ("4", "LED", "io"),
                                   ("5", "RST", "in"), ("6", "NC", "nc"), ("7", "NC2", "nc"), ("8", "GND", "gnd")],
           supply=(1.8, 5.5), verified=True)
    for ref, val in (("R1", "4.7k"), ("R2", "4.7k"), ("R3", "1k"), ("R4", "10k")):
        c.R(ref, val)
    for ref, val in (("C1", "1uF"), ("C2", "2.2uF"), ("C3", "100nF")):
        c.C(ref, val)
    c.LED("D1")
    c.connect("VIN", "J1.BAT+", "U1.VIN", "C1.1")
    c.connect("3V3", "U1.VOUT", "C2.1", "U2.VCC", "C3.1", "R1.1", "R2.1", "R4.1")
    c.connect("GND", "J1.BAT-", "U1.GND", "C1.2", "C2.2", "C3.2", "U2.GND", "D1.K")
    c.connect("SDA", "U2.SDA", "R1.2")
    c.connect("SCL", "U2.SCL", "R2.2")
    c.connect("LED_DRV", "U2.LED", "R3.1")
    c.connect("LED_A", "R3.2", "D1.A")
    c.connect("RST", "U2.RST", "R4.2")
    return c


def _bad_circuit():
    """Every classic mistake at once: the checker must catch each of them."""
    from .netlist import Circuit
    c = Circuit("selftest_bad")
    c.ground("GND")
    c.rail("5V", 5.0)
    c.part("J1", "USB", "PinHeader_1x02_P2.54mm", [("1", "VBUS", "pwr_out"), ("2", "GND", "gnd")], kind="conn", verified=True)
    c.part("U2", "MCU3V3", "SOIC-8", [("1", "VCC", "pwr_in"), ("2", "SDA", "io"), ("3", "SCL", "io"), ("4", "OUT", "out"),
                                      ("5", "RST", "in"), ("8", "GND", "gnd")], supply=(1.8, 3.6), verified=True)
    c.part("U3", "DRV", "SOIC-8", [("1", "OUT", "out"), ("2", "GND", "gnd"), ("3", "VCC", "pwr_in")], supply=(1.8, 5.5), verified=True)
    c.part("U4", "SENSOR", "SOIC-8", [("1", "VCC", "pwr_in"), ("2", "GND", "gnd"), ("3", "IN", "in")], supply=(1.8, 5.5), verified=True)
    c.LED("D1")
    c.connect("5V", "J1.VBUS", "U2.VCC", "U3.VCC", "U4.VCC")
    c.connect("GND", "J1.GND", "U2.GND", "U3.GND", "U4.GND", "D1.K")
    c.connect("SDA", "U2.SDA")
    c.connect("SCL", "U2.SCL")
    c.connect("CLASH", "U2.OUT", "U3.OUT")
    c.connect("ORPHAN", "U4.IN")
    c.connect("LED_A", "D1.A", "U2.SCL") if False else c.connect("LED_NET", "D1.A")
    return c


def _electronics(rows):
    from . import calc, erc, power, spice
    from .doctor import find_ngspice
    from .netlist import Circuit

    w = calc.trace_width(1, 10, 1)["width_mm"]
    _row(rows, "calc: IPC-2221 trace width", abs(w - 0.30) < 0.01, "1 A, 10 C rise, 1 oz outer = %.3f mm (expect ~0.30)" % w)
    d = calc.ldo(4.2, 3.3, "100m", 250)
    _row(rows, "calc: LDO dissipation", abs(d["P_mW"] - 90) < 0.1 and abs(d["Tj_C"] - 47.5) < 0.1,
         "%.1f mW, Tj %.1f C (expect 90 mW, 47.5 C)" % (d["P_mW"], d["Tj_C"]))
    i2 = calc.i2c_pullup(3.3, "100p", "standard")
    _row(rows, "calc: I2C pull-up window", abs(i2["Rp_min_ohm"] - 966.7) < 1 and abs(i2["Rp_max_ohm"] - 11802) < 5,
         "%.0f .. %.0f ohm (expect 967 .. 11802)" % (i2["Rp_min_ohm"], i2["Rp_max_ohm"]))

    good = erc.run(_good_circuit().to_dict())
    bad_good = [f for f in good if f["severity"] in ("ERROR", "WARN")]
    _row(rows, "erc: clean circuit has no errors", not bad_good, "findings: %s" % ([f["code"] + " " + f["message"][:50] for f in bad_good] or "none"))
    found = {f["code"] for f in erc.run(_bad_circuit().to_dict())}
    want = {"E03", "E05", "E06", "E08", "E10", "E11", "E12"}
    _row(rows, "erc: catches seeded faults", want <= found, "caught %s, missed %s" % (sorted(want & found), sorted(want - found) or "none"))
    cd = Circuit("t15")
    cd.ground("GND")
    cd.diode("D1", "SS14")          # added without verified=True: its polarity is what a review must check
    cd.connect("GND", "D1.K")
    cd.connect("X", "D1.A")
    e15 = [f for f in erc.run(cd.to_dict()) if f["code"] == "E15"]
    _row(rows, "erc: unverified diode polarity is reported (E15)", bool(e15) and "D1" in e15[0]["message"],
         "E15 findings: %s" % ([f["message"][:60] for f in e15] or "none"))
    try:
        c = Circuit("t")
        c.part("R1", "1k", "R_0603", [("1", "1", "passive"), ("2", "2", "passive")])
        c.part("R2", "1k", "R_0603", [("1", "1", "passive"), ("2", "2", "passive")])
        c.connect("A", "R1.1", "R2.1")
        c.connect("B", "R1.1")
        caught = False
    except ValueError:
        caught = True
    _row(rows, "netlist: pin on two nets is refused", caught, "builder raises at connect() time")

    cfg = {"battery": {"net": "VIN", "capacity_mAh": 1000, "v_min": 3.0, "v_nom": 3.7, "v_max": 4.2, "derate": 0.8,
                       "self_discharge_pct_per_month": 0},
           "regulators": [{"name": "U1", "kind": "ldo", "vin_net": "VIN", "net": "3V3", "vout": 3.3, "iq_uA": 100, "imax_mA": 250}],
           "loads": [{"name": "L", "net": "3V3", "states": {"on": {"mA": 10, "duty": 1.0}}}]}
    pw = power.run(cfg)
    _row(rows, "power: LDO input = load + Iq", abs(pw["battery"]["I_avg_mA"] - 10.1) < 1e-6 and abs(pw["battery"]["life_hours"] - 1000 * 0.8 / 10.1) < 0.01,
         "battery %.3f mA, %.1f h (expect 10.100 mA, %.1f h)" % (pw["battery"]["I_avg_mA"], pw["battery"]["life_hours"], 800 / 10.1))

    # the runner must keep MAX / MIN results, which ngspice prints with a trailing "at=" (it once dropped them silently)
    samples = {"vd_on               =  6.807005e-03": ("vd_on", 6.807005e-03, None),
               "ipump_peak          =  1.966764e-01 at=  1.518652e-03": ("ipump_peak", 1.966764e-01, 1.518652e-03),
               "vbat_min            =  4.295320e+00 at=  5.999952e-03": ("vbat_min", 4.29532, 5.999952e-03)}
    got = {}
    for line, want in samples.items():
        mm = spice._MEAS.match(line)
        got[want[0]] = mm is not None and mm.group(1) == want[0] and abs(float(mm.group(2)) - want[1]) < 1e-12 and (
            (mm.group(3) is None and want[2] is None) or (mm.group(3) is not None and want[2] is not None and abs(float(mm.group(3)) - want[2]) < 1e-12))
    _row(rows, "spice: .meas lines with 'at=' are parsed", all(got.values()), "plain, MAX and MIN result lines: %s" % ", ".join("%s %s" % (k, "ok" if v else "WRONG") for k, v in got.items()))
    if find_ngspice():
        here = __import__("os").path.dirname(__import__("os").path.abspath(__file__))
        deck = __import__("os").path.join(here, "..", "..", "assets", "spice", "rc_lowpass.cir")
        res = spice.run_deck(deck)
        m = res["measures"]
        ok = abs(m.get("f3db", 0) - 159.155) < 0.8 and abs(m.get("v_at_tau", 0) - 0.6321) < 0.005
        _row(rows, "spice: RC low-pass vs hand calc", ok, "f3dB %.2f Hz (159.15), v(tau) %.4f (0.6321)" % (m.get("f3db", float("nan")), m.get("v_at_tau", float("nan"))))
    else:
        _row(rows, "spice: RC low-pass vs hand calc", True, "SKIPPED: ngspice not installed (run doctor --install)")


def _pcb(rows):
    import copy
    import hashlib
    import json
    import shutil
    import tempfile

    from . import drc, export, footprints, kicadpcb, place, route, verify
    from . import pcb as P
    from .pcb import pad_poly

    nl = _good_circuit().to_dict()
    # land patterns agree with the pin numbers of every part
    bad = []
    probe = P.new_board(nl, 28, 22)
    for ref in probe.refs():
        pins, pads = set(nl["parts"][ref]["pins"]), {p["num"] for p in probe.fp(ref).pads}
        if pins != pads:
            bad.append("%s %s" % (ref, sorted(pins ^ pads)))
    so = footprints.get("SOIC-8")
    p1 = next(p for p in so.pads if p["num"] == "1")
    geo_ok = abs(p1["x"] + 2.475) < 1e-9 and p1["y"] > 0 and abs(so.pads[1]["y"] - so.pads[0]["y"] + 1.27) < 1e-9
    _row(rows, "pcb: land patterns match pin numbers", not bad and geo_ok, "mismatches: %s; SOIC-8 pin 1 at (%.3f, %.3f)" % (bad or "none", p1["x"], p1["y"]))

    def fresh():
        return P.new_board(nl, 28, 22, holes=[(3, 3, 2.7), (25, 19, 2.7)], name="selftest")

    b = fresh()
    rep = place.place(b, iters_per_part=1200, restarts=2, seed=1)
    rects = {r: b.court(r) for r in b.refs()}
    from shapely.geometry import box
    ov = [(a, c) for i, a in enumerate(sorted(rects)) for c in sorted(rects)[i + 1:] if box(*rects[a]).buffer(0.0).intersects(box(*rects[c]))]
    inside = all(b.outline_poly().contains(box(*rc)) for rc in rects.values())
    _row(rows, "pcb: placement is legal", rep["legal"] and not ov and inside,
         "%d parts, wire cost %.0f mm, overlaps %s, all inside the board: %s, %.1f s" % (len(rects), rep["cost"]["hpwl"], ov or "none", inside, rep["seconds"]))
    b2 = fresh()
    place.place(b2, iters_per_part=1200, restarts=2, seed=1)
    h1 = hashlib.md5(json.dumps(b.d["place"], sort_keys=True).encode()).hexdigest()
    h2 = hashlib.md5(json.dumps(b2.d["place"], sort_keys=True).encode()).hexdigest()
    _row(rows, "pcb: same seed gives the same placement", h1 == h2, "placement hashes %s / %s" % (h1[:8], h2[:8]))

    # ...also in a fresh process: Python randomises string hashing per process, and a set of tuples that held strings once made
    # the annealer's float sums, and so the whole layout, differ from run to run (this circuit has enough decoupling terms to show it)
    import subprocess
    import sys as _sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ex = os.path.join(os.path.dirname(root), "examples", "sensor_node", "netlist.json")
    if not os.path.exists(ex):
        ex = os.path.join(root, "..", "examples", "sensor_node", "netlist.json")
    tmp = tempfile.mkdtemp()
    try:
        from . import netlist as _nlmod
        bp = os.path.join(tmp, "b.json")
        P.new_board(_nlmod.load(ex), 40, 30, holes=[(3, 3, 2.7), (37, 3, 2.7), (3, 27, 2.7), (37, 27, 2.7)]).save(bp)
        script = os.path.join(root, "forge.py")
        hs = []
        for hseed in ("1", "3", "4"):
            out = os.path.join(tmp, "p%s.json" % hseed)
            subprocess.run([_sys.executable, script, "pcb", "place", bp, "--out", out], env=dict(os.environ, PYTHONHASHSEED=hseed),
                           capture_output=True, text=True, timeout=300, check=True)
            with open(out) as f:
                hs.append(hashlib.md5(json.dumps(json.load(f)["place"], sort_keys=True).encode()).hexdigest())
        _row(rows, "pcb: same layout in separate processes", len(set(hs)) == 1, "placement hashes %s under three different hash seeds" % " / ".join(h[:8] for h in hs))
    except Exception as e:
        _row(rows, "pcb: same layout in separate processes", False, "could not run: %s" % e)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    rr = route.route(b, attempts=4, seed=1)
    found = drc.run(b)
    errs = [f for f in found if f["severity"] == "ERROR"]
    _row(rows, "pcb: all nets routed and DRC clean", not rr["failed"] and not rr["pour_via_failed"] and not errs,
         "%d/%d nets, %d vias, %.0f mm, DRC errors: %s, warnings: %d" % (rr["routed"], rr["total"], rr["vias"], rr["length"],
                                                                      [f["code"] for f in errs] or "none", len(found) - len(errs)))

    # ---- the DRC must catch deliberately broken boards ---------------------------------------------------------
    base = copy.deepcopy(b.d)

    def pad_of(d, ref, num):
        return next(p for p in P.Board(d).pads() if p["ref"] == ref and p["num"] == num)

    def m_short(d):
        p = pad_of(d, "U2", "3")                       # SCL pad
        d["tracks"].append({"net": "SDA", "layer": "top", "w": 0.25, "pts": [[p["x"] - 1.5, p["y"]], [p["x"], p["y"]]]})

    def m_clear(d):
        p = pad_of(d, "R3", "1")
        x0, y0, x1, y1 = pad_poly(p).bounds
        y = y1 + 0.1 + 0.125
        d["tracks"].append({"net": "SDA", "layer": "top", "w": 0.25, "pts": [[x0 - 1.0, y], [x1 + 0.3, y]]})

    def m_narrow(d):
        d["tracks"][0]["w"] = 0.08

    def m_open(d):
        nets = [t["net"] for t in d["tracks"] if t["net"] not in ("GND", "3V3", "VIN")]
        n = nets[0]
        d["tracks"] = [t for t in d["tracks"] if t["net"] != n]
        d["vias"] = [v for v in d["vias"] if v["net"] != n]

    def m_edge(d):
        d["tracks"].append({"net": "SDA", "layer": "top", "w": 0.25, "pts": [[3.0, 21.9], [9.0, 21.9]]})

    def m_drill(d):
        d["vias"][0]["drill"] = 0.15

    def m_ring(d):
        d["vias"][0]["pad"] = 0.45

    def m_overlap(d):
        d["place"]["C3"]["x"], d["place"]["C3"]["y"] = d["place"]["U2"]["x"], d["place"]["U2"]["y"]

    def m_hole(d):
        v = d["vias"][0]
        d["vias"].append({"net": v["net"], "x": v["x"] + 0.55, "y": v["y"], "drill": 0.3, "pad": 0.6})

    def m_stub(d):
        p = pad_of(d, "R3", "2")
        d["tracks"].append({"net": "LED_A", "layer": "top", "w": 0.25, "pts": [[p["x"], p["y"]], [p["x"] + 0.2, p["y"] + 0.2], [p["x"] + 0.2, p["y"] + 0.8]]})

    def m_unplaced(d):
        del d["place"]["R2"]

    def m_pin(d):
        d["netlist"]["parts"]["R1"]["pins"]["3"] = {"name": "3", "type": "passive"}

    def m_keepout(d):
        h = d["holes"][0]
        d["place"]["C1"]["x"], d["place"]["C1"]["y"] = h["x"], h["y"]

    def m_viapad(d):
        p = next(q for q in P.Board(d).pads() if q["net"] == "GND" and not q["thru"])
        d["vias"].append({"net": "GND", "x": p["x"], "y": p["y"], "drill": 0.3, "pad": 0.6})

    def m_nogndvia(d):
        d["vias"] = [v for v in d["vias"] if v["net"] != "GND"]

    cases = [("short", m_short, "D01"), ("clearance 0.1 mm", m_clear, "D02"), ("track too narrow", m_narrow, "D04"),
             ("net left open", m_open, "D03"), ("copper at board edge", m_edge, "D08"), ("drill too small", m_drill, "D05"),
             ("annular ring too thin", m_ring, "D06"), ("parts overlap", m_overlap, "D09"), ("holes too close", m_hole, "D07"),
             ("dangling stub", m_stub, "D13"), ("part not placed", m_unplaced, "D11"), ("pin without pad", m_pin, "D17"),
             ("part on mounting-hole keep-out", m_keepout, "D10"), ("via inside SMD pad", m_viapad, "D12"),
             ("ground pads cut from the pour", m_nogndvia, "D03")]
    missed = []
    for name, fn, code in cases:
        d = copy.deepcopy(base)
        fn(d)
        codes = {f["code"] for f in drc.run(P.Board(d))}
        if code not in codes:
            missed.append("%s (wanted %s, got %s)" % (name, code, sorted(codes)))
    _row(rows, "pcb: DRC catches %d seeded board faults" % len(cases), not missed, "missed: %s" % (missed or "none"))

    # ---- fabrication files, read back by an independent parser ------------------------------------------------------
    tmp = tempfile.mkdtemp(prefix="forge_pcb_")
    try:
        files, warns = export.export_all(b, tmp, name="selftest")
        res = verify.verify(b, files)
        failed = [r["check"] for r in res if not r["ok"]]
        _row(rows, "pcb: Gerber/drill files match the model (independent reader)", not failed and len(res) >= 10,
             "%d checks, failed: %s; copper: %s" % (len(res), failed or "none", next((r["detail"] for r in res if r["check"].startswith("top copper")), "")))
        with open(files["copper_top"]) as f:
            txt = f.read()
        with open(files["copper_top"], "w") as f:
            f.write(txt.replace("%FSLAX46Y46*%", "%FSLAX45Y45*%"))
        res2 = verify.verify(b, files)
        _row(rows, "pcb: verifier catches a corrupted Gerber", any(not r["ok"] for r in res2), "scale error in the top copper file is reported as: %s" % ([r["check"] for r in res2 if not r["ok"]] or "NOT DETECTED"))
        kp = kicadpcb.export(b, __import__("os").path.join(tmp, "selftest.kicad_pcb"))
        kr = kicadpcb.verify(b, kp)
        _row(rows, "pcb: KiCad board read back equals the model", all(r["ok"] for r in kr), "; ".join(r["detail"] for r in kr))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # ---- a package the generator does not know: refused with a list, then accepted with a supplied land pattern ----------
    import contextlib
    import io
    import zipfile

    from . import pcbcli
    tmp = tempfile.mkdtemp()
    try:
        nl2 = copy.deepcopy(nl)
        ic = next(r for r in sorted(nl2["parts"]) if nl2["parts"][r]["footprint"] == "SOIC-8")
        nl2["parts"][ic]["footprint"] = "MYPKG-8"
        nlp = os.path.join(tmp, "nl.json")
        with open(nlp, "w") as f:
            json.dump(nl2, f)
        fpp = os.path.join(tmp, "fp.json")
        with open(fpp, "w") as f:
            json.dump({"MYPKG-8": {"pads": [{k: p[k] for k in ("num", "x", "y", "w", "h")} for p in footprints.get("SOIC-8").pads],
                                   "court": [-3.8, -2.6, 3.8, 2.6], "height": 1.5, "kicad": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"}}, f)
        with contextlib.redirect_stdout(io.StringIO()) as buf0:
            rc0 = pcbcli.main(["auto", nlp, "--size", "28x22", "--out", os.path.join(tmp, "o0")])
        refused = rc0 == 2 and "MYPKG-8" in buf0.getvalue() and "--footprints" in buf0.getvalue() and not os.path.exists(os.path.join(tmp, "o0", "selftest-F_Cu.gtl"))
        with contextlib.redirect_stdout(io.StringIO()) as buf1:
            rc1 = pcbcli.main(["auto", nlp, "--size", "28x22", "--footprints", fpp, "--out", os.path.join(tmp, "o1")])
        outs = os.listdir(os.path.join(tmp, "o1")) if os.path.isdir(os.path.join(tmp, "o1")) else []
        zips = [f for f in outs if f.endswith("-gerbers.zip")]
        nz = len(zipfile.ZipFile(os.path.join(tmp, "o1", zips[0])).namelist()) if zips else 0
        want = len([f for f in outs if f.endswith((".gtl", ".gbl", ".gts", ".gbs", ".gto", ".gm1", ".drl"))])      # no mounting holes here, so no NPTH file
        fails = [ln for ln in buf1.getvalue().splitlines() if ln.startswith("FAIL")]
        _row(rows, "pcb: unknown package refused, custom pattern accepted", refused and rc1 == 0 and nz == want >= 7 and not fails,
             "without the pattern: exit %d with the package named; with it: exit %d, %d files in the Gerber zip, failed checks: %s" % (rc0, rc1, nz, fails or "none"))
    except Exception as e:
        _row(rows, "pcb: unknown package refused, custom pattern accepted", False, "could not run: %r" % e)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


_OLD_MODULE = """(module Test_Old (layer F.Cu) (tedit 5A02FE81)
  (attr smd)
  (fp_text reference REF** (at 0 -3) (layer F.SilkS) (effects (font (size 1 1) (thickness 0.15))))
  (fp_line (start -2.5 -2) (end 2.5 -2) (layer F.CrtYd) (width 0.05))
  (fp_line (start 2.5 -2) (end 2.5 2) (layer F.CrtYd) (width 0.05))
  (fp_line (start 2.5 2) (end -2.5 2) (layer F.CrtYd) (width 0.05))
  (fp_line (start -2.5 2) (end -2.5 -2) (layer F.CrtYd) (width 0.05))
  (pad 1 smd roundrect (at -1.5 -1) (size 1.0 0.5) (layers F.Cu F.Paste F.Mask) (roundrect_rratio 0.25))
  (pad 2 smd rect (at -1.5 1) (size 1.0 0.5) (layers F.Cu F.Paste F.Mask))
  (pad 3 smd rect (at 1.5 0 90) (size 1.0 0.4) (layers F.Cu F.Paste F.Mask))
  (pad "" smd rect (at 0 0) (size 1 1) (layers F.Paste))
)"""

_NEW_FOOTPRINT = """(footprint "Test_New" (version 20211014) (generator pcbnew) (layer "F.Cu")
  (attr through_hole)
  (fp_rect (start -1.5 -2) (end 4 2) (layer "F.CrtYd") (width 0.05) (fill none))
  (pad "1" thru_hole rect (at 0 0) (size 1.7 1.7) (drill 1) (layers *.Cu *.Mask))
  (pad "2" thru_hole oval (at 2.5 0) (size 1.7 1.7) (drill 1) (layers *.Cu *.Mask))
)"""

_UNSUPPORTED = {
    "non-plated hole": "(module T (pad 1 np_thru_hole circle (at 0 0) (size 1 1) (drill 1) (layers *.Cu *.Mask)))",
    "slotted drill": "(module T (pad 1 thru_hole oval (at 0 0) (size 2 1) (drill oval 1.5 0.8) (layers *.Cu *.Mask)))",
    "custom-shaped pad": "(module T (pad 1 smd custom (at 0 0) (size 1 1) (layers F.Cu F.Paste F.Mask)))",
    "back-side pad": "(module T (pad 1 smd rect (at 0 0) (size 1 1) (layers B.Cu B.Paste B.Mask)))",
}


def _pcb_library(rows):
    """The KiCad footprint library path: file reader, bundled data, generated-vs-library cross-check, a board made only of library footprints."""
    import contextlib
    import copy
    import io
    import json
    import shutil
    import tempfile

    from . import footprints, kicadlib, pcbcli

    # ---- the reader, on text in both file generations ------------------------------------------------------------------
    old = kicadlib.parse_kicad_mod(_OLD_MODULE)
    byn = {p["num"]: p for p in old["pads"]}
    ok_old = (sorted(byn) == ["1", "2", "3"]                                   # the paste-only aperture is not a pad
              and byn["1"]["y"] == 1.0 and byn["2"]["y"] == -1.0               # Y flipped: KiCad files point down, this skill up
              and byn["1"]["shape"] == "rect" and (byn["3"]["w"], byn["3"]["h"]) == (0.4, 1.0)     # roundrect -> rect, 90 degrees swaps the size
              and old["court"] == [-2.5, -2.0, 2.5, 2.0] and any("corners" in n for n in old["notes"]))
    new = kicadlib.parse_kicad_mod(_NEW_FOOTPRINT)
    ok_new = (new["attr"] == "through_hole" and [p["drill"] for p in new["pads"]] == [1.0, 1.0]
              and [p["shape"] for p in new["pads"]] == ["rect", "oval"] and new["court"] == [-1.5, -2.0, 4.0, 2.0])
    refused = {}
    for why, text in _UNSUPPORTED.items():
        try:
            kicadlib.parse_kicad_mod(text)
            refused[why] = "ACCEPTED"
        except kicadlib.Unsupported as e:
            refused[why] = "ok" if why.split()[0] in str(e) else "wrong reason: %s" % e
    _row(rows, "kicad library: reads both file formats, refuses the rest", ok_old and ok_new and set(refused.values()) == {"ok"},
         "old format %s, new format %s, refused with a reason: %s" % ("ok" if ok_old else "WRONG", "ok" if ok_new else "WRONG", sorted(refused.items()) if set(refused.values()) != {"ok"} else "4 of 4"))

    # ---- the bundled data and how short names relate to it --------------------------------------------------------------
    names = kicadlib.names()
    meta = kicadlib.load_bundle()["meta"]
    shorts = ["R_0402", "R_0603", "R_0805", "R_1206", "C_0402", "C_0603", "C_0805", "C_1206", "LED_0603", "LED_0805", "D_SOD-123", "SOT-23",
              "SOT-23-5", "SOT-23-6", "SOIC-8", "SOIC-14", "SOIC-16", "PinHeader_1x04_P2.54mm", "PinHeader_2x05_P2.54mm", "DIP-8", "DIP-16",
              "TO-220-3_Vertical", "CP_Radial_D6.3mm_P2.50mm"]
    dev = {}
    for sname in shorts:
        fp = footprints.get(sname)
        dev[sname] = fp.xcheck["max_pad_diff_mm"] if fp.xcheck else None
    worst = max((v for v in dev.values() if v is not None), default=0.0)
    lib8 = footprints.get("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
    lp = {p["num"]: p for p in lib8.pads}
    pin1_ok = lp["1"]["x"] < 0 < lp["1"]["y"] and lp["8"]["x"] > 0 and lp["8"]["y"] > 0 and lp["4"]["y"] < 0 < lp["5"]["x"]    # pin 1 top left, counter-clockwise
    try:
        footprints.get("SOIC-8_5.23x5.23mm_P1.27mm")
        wide = "narrow pads were used for a 5.23 mm body"
    except KeyError:
        wide = ""
    _row(rows, "kicad library: bundled data and cross-check",
         len(names) >= 100 and meta.get("commit") and all(v is not None for v in dev.values()) and worst < 1.0
         and footprints.get("SOT-23").origin == "generated" and lib8.origin == "library" and lib8.kicad == "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
         and pin1_ok and not wide,
         "%d KiCad footprints bundled; %d generated short names compared, largest pad difference %.3f mm; library SOIC-8 pin 1 top left: %s; "
         "a wide SOIC-8 name %s" % (len(names), len(dev), worst, pin1_ok, wide or "is refused, not guessed"))

    # ---- a board made only of KiCad-library footprints goes all the way through, every check passing ----------------------
    nl = _good_circuit().to_dict()
    alias = kicadlib.load_bundle()["alias"]
    nl3 = copy.deepcopy(nl)
    swapped = {}
    for ref, part in nl3["parts"].items():
        full = alias.get(part["footprint"])
        if full:
            swapped[part["footprint"]] = full
            part["footprint"] = full
    tmp = tempfile.mkdtemp()
    try:
        nlp = os.path.join(tmp, "nl.json")
        with open(nlp, "w") as f:
            json.dump(nl3, f)
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            rc = pcbcli.main(["auto", nlp, "--size", "28x22", "--out", os.path.join(tmp, "o")])
        text = buf.getvalue()
        fails = [ln for ln in text.splitlines() if ln.startswith("FAIL")]
        line = next((ln for ln in text.splitlines() if ln.startswith("Land patterns, per package")), "")
        all_lib = all(footprints.get(p["footprint"]).origin == "library" for p in nl3["parts"].values())
        pins_ok = all({p["num"] for p in footprints.get(nl3["parts"][r]["footprint"]).pads} == set(nl3["parts"][r]["pins"]) for r in nl3["parts"])
        _row(rows, "kicad library: board made of library footprints", rc == 0 and not fails and all_lib and pins_ok and "from the KiCad library" in line,
             "%d packages swapped to KiCad names; exit %d; failed checks: %s; report line: %s" % (len(swapped), rc, fails or "none", line or "MISSING"))
    except Exception as e:
        _row(rows, "kicad library: board made of library footprints", False, "could not run: %r" % e)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _learn(rows):
    """Lessons are kept and read back; a studied design is measured and saved; export and import round-trip. All in a temp memory folder."""
    import shutil
    import tempfile

    import cadquery as cq

    from . import learn

    tmp = tempfile.mkdtemp(prefix="forge_learn_")
    old = os.environ.get("DEVICE_FORGE_MEMORY")
    os.environ["DEVICE_FORGE_MEMORY"] = os.path.join(tmp, "mem")
    try:
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            learn.lessons("add", "3.0 mm pin hole bound, 3.4 mm turned freely", device="robot leg", tags=["print"])
            learn.lessons("show", device="robot")
        ok1 = "3.4 mm turned freely" in buf.getvalue()
        design = os.path.join(tmp, "design1")
        os.makedirs(design)
        cq.Workplane("XY").box(30, 20, 10).faces(">Z").shell(-2).val().exportStl(os.path.join(design, "box.stl"), 0.01, 0.1)
        with contextlib.redirect_stdout(buf):
            learn.study(design, "design1", "test", "", jobs=1)
            learn.norms()
        saved = os.path.join(tmp, "mem", "studied", "design1.json")
        import json as _json
        j = _json.load(open(saved)) if os.path.exists(saved) else {}
        ok2 = j.get("printed_parts", {}).get("parts_measured") == 1 and "design1" in buf.getvalue()
        exp = os.path.join(tmp, "x.json")
        with contextlib.redirect_stdout(buf):
            learn.export_all(exp)
        os.environ["DEVICE_FORGE_MEMORY"] = os.path.join(tmp, "mem2")
        with contextlib.redirect_stdout(buf):
            learn.import_all(exp)
            learn.lessons("show")
        ok3 = os.path.exists(os.path.join(tmp, "mem2", "studied", "design1.json")) and buf.getvalue().count("3.4 mm turned freely") >= 2
        _row(rows, "learn: lessons, study, export/import", ok1 and ok2 and ok3,
             "lesson read back: %s; studied design saved with 1 part: %s; export then import into a new folder: %s" % (ok1, ok2, ok3))
    except Exception as e:  # noqa: BLE001
        _row(rows, "learn: lessons, study, export/import", False, "could not run: %r" % e)
    finally:
        if old is None:
            os.environ.pop("DEVICE_FORGE_MEMORY", None)
        else:
            os.environ["DEVICE_FORGE_MEMORY"] = old
        shutil.rmtree(tmp, ignore_errors=True)


def _printcheck(rows):
    """The FDM print check against shapes whose answers are known by hand."""
    import shutil
    import tempfile

    import cadquery as cq

    from . import printcheck

    tmp = tempfile.mkdtemp(prefix="forge_pc_")
    try:
        def stl(name, wp):
            path = os.path.join(tmp, name + ".stl")
            wp.val().exportStl(path, 0.01, 0.1)
            return path

        def codes(res, sev=None):
            return sorted(f["code"] for f in res["findings"] if sev is None or f["severity"] == sev)

        # a T: 10 x 10 x 20 stem under a 40 x 40 x 4 flange. Flange up: its underside (1600 - 100 = 1500 mm2) overhangs. Flange down: nothing does.
        tbar = (cq.Workplane("XY").box(10, 10, 20, centered=(True, True, False))
                .union(cq.Workplane("XY").box(40, 40, 4, centered=(True, True, False)).translate((0, 0, 20))))
        r = printcheck.check(stl("tbar", tbar))
        up = next(o for o in r["orientations"] if o["name"] == "+Z up")
        dn = next(o for o in r["orientations"] if o["name"] == "-Z up")
        ok_t = (abs(up["overhang_area_mm2"] - 1500.0) < 15.0 and dn["overhang_area_mm2"] == 0.0 and abs(dn["bed_contact_mm2"] - 1600.0) < 16.0
                and r["best_orientation"] == "-Z up" and up["long_bridges"] == 1)
        _row(rows, "printcheck: overhang and best orientation", ok_t,
             "T-bar: flange up overhangs %.0f mm2 (hand: 1500), flange down %.0f; best %s; flat roof of %.0f mm found when upright" % (
                 up["overhang_area_mm2"], dn["overhang_area_mm2"], r["best_orientation"], up["bridges"][0]["span_mm"] if up["bridges"] else 0))

        # hollow boxes: a 0.15 mm skin is dropped by slicers, 0.3 is under one nozzle width, 0.6 prints as one perimeter, 1.0 and 2.0 are fine.
        # Thin material is a WARN, never an ERROR (working designs have thin clips and flexures on purpose), and the message says which kind.
        res = {}
        for wall in (0.15, 0.3, 0.6, 1.0, 2.0):
            res[wall] = printcheck.check(stl("hollow%g" % wall, cq.Workplane("XY").box(40, 30, 20).faces(">Z").shell(-wall)))

        def p02(w):
            return next((f for f in res[w]["findings"] if f["code"] == "P02"), None)
        want = {0.15: "half a nozzle", 0.3: "one nozzle", 0.6: "two nozzle"}
        ok_w = (all(p02(w) and p02(w)["severity"] == "WARN" and want[w] in p02(w)["msg"] for w in want)
                and p02(1.0) is None and p02(2.0) is None and not any(codes(res[w], "ERROR") for w in res))
        _row(rows, "printcheck: thin walls", ok_w,
             "walls of 0.15 / 0.3 / 0.6 / 1.0 / 2.0 mm give %s" % " / ".join(("%s: %s" % (p02(w)["severity"], next((n for n in ("half a nozzle", "one nozzle", "two nozzle") if n in p02(w)["msg"]), "?")) if p02(w) else "nothing") for w in res))

        # bed: 300 x 50 x 10 does not fit 220 x 220 in any orientation; it does on a 320 mm bed
        long_ = stl("long", cq.Workplane("XY").box(300, 50, 10))
        r1 = printcheck.check(long_)
        r2 = printcheck.check(long_, bed=(320.0, 320.0, 320.0))
        _row(rows, "printcheck: bed fit", codes(r1, "ERROR") == ["P01"] and r1["best_orientation"] is None and "P01" not in codes(r2) and r2["best_orientation"] is not None,
             "300 x 50 x 10 mm on a 220 mm bed: %s; on a 320 mm bed: best %s" % (codes(r1, "ERROR"), r2["best_orientation"]))

        # a 40 x 30 flat roof over a cavity: a bridge of 30 mm when printed upright, nothing when turned over
        cav = cq.Workplane("XY").box(60, 50, 20, centered=(True, True, False)).cut(cq.Workplane("XY").box(40, 30, 12, centered=(True, True, False)))
        r = printcheck.check(stl("cavity", cav))
        up = next(o for o in r["orientations"] if o["name"] == "+Z up")
        _row(rows, "printcheck: flat roof over a cavity", up["bridges"] and abs(up["bridges"][0]["span_mm"] - 30.0) < 0.6 and up["long_bridges"] >= 1 and r["best_orientation"] == "-Z up",
             "upright: roof span %s mm (hand: 30); best orientation %s" % (up["bridges"][0]["span_mm"] if up["bridges"] else "none", r["best_orientation"]))

        # holes must stay holes in a cut (a bug once filled them): a cup cut across its walls is a ring; a 1.5 mm hole is found, a 3 mm hole is not small
        import trimesh
        cup = trimesh.load(stl("cup", cq.Workplane("XY").box(40, 30, 20).faces(">Z").shell(-2)), force="mesh")
        reg = printcheck._section_polygon(cup, 2, 0.3)
        rings = sum(len(g.interiors) for g in printcheck._components(reg))
        h15 = printcheck.check(stl("hole15", cq.Workplane("XY").box(20, 20, 10).faces(">Z").workplane().hole(1.5)))
        h30 = printcheck.check(stl("hole30", cq.Workplane("XY").box(20, 20, 10).faces(">Z").workplane().hole(3.0)))
        _row(rows, "printcheck: holes stay holes in a cut", abs(reg.area - 264.0) < 2.0 and rings == 1 and "P05" in codes(h15) and not h30["small_holes"]
             and abs(h15["small_holes"][0]["d"] - 1.5) < 0.1,
             "cup cut area %.1f mm2 (hand: 40x30 - 36x26 = 264), %d inner ring; 1.5 mm hole found: %s; 3 mm hole reported as small: %s" % (
                 reg.area, rings, "P05" in codes(h15), bool(h30["small_holes"])))

        # a single cut that grazes a ridge, an edge or a curve shows a sliver; that is not a thin wall
        # (and neither is the sharp tip of a wedge: every pointed tip is thin near its end; the first settings flagged 1 real part in 3 for this)
        wedge = cq.Workplane("XY").polyline([(0, 0), (30, 0), (30, 17.32), (0.0, 0.0)]).close().extrude(20)          # 30 degree tip, 30 long
        chamfered = cq.Workplane("XY").box(40, 30, 20).edges().chamfer(2.5)
        smooth = {"diamond prism": cq.Workplane("XY").polygon(4, 40).extrude(15), "cylinder": cq.Workplane("XY").circle(10).extrude(30),
                  "rounded block": cq.Workplane("XY").box(40, 30, 20).edges().fillet(6), "chamfered block": chamfered}
        bad = [n for n, wp in smooth.items() if "P02" in codes(printcheck.check(stl(n.replace(" ", "_"), wp)))]
        wr = printcheck.check(stl("wedge", wedge))
        wedge_ok = not any(f["code"] == "P02" for f in wr["findings"])
        _row(rows, "printcheck: edges, curves and wedge tips are not thin walls", not bad and wedge_ok,
             "diamond prism, cylinder, filleted and chamfered block: %s; 30 degree wedge with a sharp tip: %s" % (
                 "wrongly flagged: %s" % bad if bad else "no wall findings", "tip not counted as a wall" if wedge_ok else "tip wrongly flagged"))

        # a design.py goes through the same path, with a parameter override
        py = os.path.join(tmp, "design.py")
        with open(py, "w") as f:
            f.write("import cadquery as cq\nPARAMS = {'a': 20.0}\ndef build(p):\n    return cq.Workplane('XY').box(p['a'], 20, 10)\n")
        r = printcheck.check(py, {"a": 30.0})
        _row(rows, "printcheck: design.py with a parameter", abs(r["size_mm"][0] - 30.0) < 1e-3 and r["loaded_as"].startswith("design.py") and not r["findings"],
             "size %s from a design.py, override a=30 applied; findings: %s" % (r["size_mm"], codes(r) or "none"))
    except Exception as e:
        _row(rows, "printcheck: ran", False, "could not run: %r" % e)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
