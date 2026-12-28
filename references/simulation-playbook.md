# Simulation playbook

Read this before writing `cases(p)` in `design.py`. It documents exactly what the solver accepts, how to pick loads and supports that mean something, and how to tell a good result from a plausible-looking wrong one.

## Contents
1. Which analysis answers which question
2. Case format (static, thermal, modal, buckling, nonlinear, impact), the fatigue check and flow cases
3. Region selectors
4. Metrics you can constrain
5. Choosing loads and safety factors
6. Supports, and what makes a result wrong
7. Reading results: singularities, probes, convergence
8. Hand-calculation cross-checks
9. Thin-walled housings and symmetry (`build_sim`)
10. Size and speed
11. Pitfall checklist

## 1. Which analysis answers which question

| Question | Use | Notes |
|---|---|---|
| Will it break / bend too much when loaded? | `static` | Linear elastic. Compare peak stress with yield / safety factor. |
| Will it overheat? Where is the hot spot? | `thermal` (steady) | You must supply power and a heat path (convection or a fixed-temperature surface). |
| Will it rattle / resonate with the motor, fan, vehicle? | `modal` | Keep the first frequency at least 2x above the strongest excitation. |
| Will a slender part buckle before it yields? | `buckling` | Linear eigenvalue buckling of a perfect part: the load factor and critical load. Apply a knock-down for real parts. |
| Does it yield? How far does it bend when the deflection is large? What does a rigid stop or platen do to the load path? | `nonlinear` (needs CalculiX) | Large displacements, J2 plasticity for metals, frictionless contact with rigid planes. |
| How hard does it hit when dropped on a rigid floor? | `impact` (needs CalculiX) | Force against time, peak deceleration, rebound, stress envelope. |
| Will it survive a load that repeats N times? | `forge.py fatigue` (a command, not a case) | Endurance strength, Goodman safety factor and finite life from the stress of one cycle. Metals only, a smooth part: a screening check. |
| What pressure does a channel or manifold cost, and does the flow split evenly? | `forge.py flow` (needs OpenFOAM; a command of its own) | Steady, incompressible flow through a closed shape. No heat carried by the flow, no flow around objects. |
| Part-to-part contact, friction, snap-fit, creep, fracture, flow around objects, heat carried by a flow | not available | Use a hand calculation or a physical test and say so in the report. A static equivalent (mass x deceleration) is a screening check only. |

## 2. Case format

`cases(p)` returns `{"name": case, ...}`. Metric names become `name.metric` (for example `pull.max_disp_mm`). Units: mm, N, MPa, N*mm, MPa for pressure, W, deg C, W/m2K.

### Static
```python
"pull": {
  "type": "static",
  "material": "PETG",                       # optional, defaults to design MATERIAL
  "fixed": [ {"region": R, "dofs": "xyz"} ],# dofs: any of x y z. "value": mm prescribes a displacement
  "loads": [
     {"region": R, "force": [Fx, Fy, Fz]},                 # total force N, spread evenly over the region
     {"region": R, "pressure": 0.05},                      # MPa, positive pushes INTO the surface
     {"region": R, "torque": 500, "axis": "z", "center": [x, y, z]},  # N*mm about an axis through center
     {"gravity": [0, 0, -9810]},                           # mm/s2 body acceleration, or
     {"accel_g": [0, 0, -3]},                              # in g
  ],
  "probes": [ {"name": "corner", "region": R, "quantity": "vm_max"} ],   # vm_max | vm_mean | disp_max | disp_mean
  "mesh": {"h": 2.0},                       # optional element size mm; otherwise automatic
}
```
At least one `fixed` entry is required (otherwise the part floats). Symmetry planes are `fixed` with a single DOF, for example `"dofs": "x"` on the cut face normal to x.

### Thermal (steady state)
```python
"hot": {
  "type": "thermal", "T_amb": 25,
  "material": {"base": "ABS", "k_WmK": 0.2},
  "sources": [ {"region": {"box": [[10,10,2],[40,30,6]]}, "power_W": 1.5} ],  # heat generated inside (element centroids in region)
  "flux":    [ {"region": R, "power_W": 0.5} ],                               # heat entering through a surface
  "convection": [ {"region": {"all": True, "not": [R_mount]}, "h_Wm2K": 10, "T_amb": 25} ],
  "fixed_T": [ {"region": R_heatsink_face, "T": 40} ],
  "probes": [ {"name": "chip", "region": R, "quantity": "T_max"} ],
}
```
Needs a way for heat to leave (`convection` or `fixed_T`). The solver reports an energy balance; it should be under 1%. Typical film coefficients: still air on a plastic or painted surface 8 to 12 W/m2K (about 5 from convection plus about 5 from radiation), a bare shiny metal surface 5 to 7, a small fan 25 to 60, strong forced air 50 to 150. Use the lower number when unsure, or work the convection part out from size and temperature with `forge.py calc convection` (section 8).

### Modal
```python
"shake": {"type": "modal", "n_modes": 4, "fixed": [ {"region": R_mount} ]}
```
Leave out `fixed` for a free-free body (rigid-body modes are skipped). Attached masses (PCB, battery, motor) are not modeled automatically: model them as solids with the right total mass in `build_sim`, or add the mass by adjusting the density of a block. Frequencies for the bare part are an upper bound.

### Buckling
```python
"column": {"type": "buckling", "n_modes": 2,
           "fixed": [ {"region": R_base} ],
           "loads": [ {"region": R_top, "force": [-1000, 0, 0]} ]}     # a compressive load; any convenient size
```
Linear (eigenvalue) buckling: the supports and loads are those of a static case, and the solver finds the multiples of that load at which the part would buckle. `buckling_factor_1` is the lowest multiple and `critical_load_N` is the load it corresponds to (the applied load times the factor, so it does not depend on how big a load you applied). A factor below 1 means the part buckles under the load you gave, and the result warns. `n_modes` (default 3) factors are returned; a square section has two equal bending axes, so the first two come as a pair. The first mode is drawn as `<case>_mode1.png`. A case with nothing in compression stops with "no buckling mode found".

Checked against Euler's cantilever formula pi^2 E I / (2 L)^2: a 100 x 10 x 10 mm aluminium column comes out 0.15% below it, a 100 x 10 x 5 mm one 0.4% above. Three limits to respect. This is the buckling of a perfect part under a perfectly centred load, and real members fail lower (crookedness, load offset, residual stress): use a knock-down of 0.3 to 0.7 for slender members and test the prototype. It is elastic buckling: if the critical load divided by the section area is above about half the yield strength the member is stocky and yields or crushes first, so judge it by the static stress. And a thin-walled part needs enough elements through the wall, as for any solid mesh (section 9), or its buckling load comes out too high.

### Nonlinear (needs CalculiX)
```python
"crush": {"type": "nonlinear",
          "plasticity": {"tangent_MPa": 1000},          # false (default) = elastic, true = perfectly plastic at the yield strength
          "nlgeom": True,                               # large displacements (default; contact always uses them)
          "load_factor": 1.5,                           # multiplies every load and prescribed displacement
          "fixed": [{"region": R_base, "dofs": "xyz"},
                    {"region": R_top, "dofs": "z", "value": -0.5, "name": "press"}],   # value = imposed displacement (mm)
          "loads": [{"region": R_tip, "force": [0, -80, 0]}],      # force / pressure / gravity / accel_g, as in a static case
          "contact": [{"plane": {"normal": [0, 0, 1], "at": 0.0}, "region": R_foot, "travel_mm": 0.02}],
          "unload": True,                               # a second step that removes the load: residual displacement and plastic strain
          "increments": {"initial": 0.1, "max": 0.2}}
```
Solved by CalculiX on a quadratic version of the same tetrahedral mesh, so `build_sim`, regions and probes work as in a static case. Plasticity is J2 with isotropic hardening: `tangent_MPa` is the slope of a line after yield (up to `max_strain`, default 0.2), or give a full `"curve": [[stress_MPa, plastic_strain], ...]` starting at strain 0, or `"yield_MPa"` to override the material. It is meant for metals; for a printed plastic it is a rough stand-in and the result says so.

A contact `plane` is rigid and frictionless. `normal` points from the plane toward the part; place the plane with `at` (distance from the origin along the normal), `point`, or `gap_mm` (distance below the part's lowest point, 0 = touching). `region` limits which surface may touch, `search_mm` drops nodes farther than that from the plane, `travel_mm` moves the plane toward the part during the step (a platen) and a plane without it stays fixed. The contact spring defaults to 30 x E x (local element size); give `stiffness_N_per_mm` to change it and check `max_penetration_mm` stays a small fraction of an element.

Metrics: `max_disp_mm`, `max_vm_MPa`, `vm_p99_MPa`, `sf_peak`, `sf_p99`, `contact_force_N`, `max_penetration_mm`, `reaction_N` and `reactions` (one force per support you gave a `name`), `max_peeq` and `plastic_volume_pct` for plastic cases, `residual_disp_mm` and `max_peeq_after_unload` with `unload`, `converged` (1 or 0) and `load_factor_reached`. If the load cannot be held, `converged` is 0 and `collapse_load_factor` says where the solver stopped.

What was checked against exact answers: large deflection of a cantilever (within 0.4% of the elastica, where linear theory is 9 to 28% off), the force of a bar pulled past yield with hardening (exact), a rigid platen (0.4%), and Hertz contact of a sphere (force within 0.4%). Two limits to respect: a limit load found by non-convergence on a tetrahedral mesh runs 10 to 15% above beam theory (the unsafe side), so check the part at `load_factor` 1.5 instead of reading a collapse load as a margin; and the peak stress of a sharp contact is read at integration points and comes out about 12% low unless the mesh is refined there.

### Impact (needs CalculiX)
```python
"drop": {"type": "impact",
         "drop_height_mm": 300,                         # or "velocity_mm_s": [0, 0, -2425]
         "contact": [{"plane": {"normal": [0, 0, 1], "gap_mm": 0.0}}],     # the floor: required
         "duration_s": 0.002, "steps": 400, "snapshots": 30}               # all optional
```
The part falls freely, touches a rigid frictionless floor and rebounds. It reports the force on the floor at every time increment (`contact_history`, plotted as `<case>_force.png`), `peak_contact_force_N`, `peak_decel_g`, `impulse_Ns`, `restitution`, `contact_duration_s` and a stress envelope over `snapshots` saved instants. Implicit time stepping rings at first contact (the raw force spikes to about twice the true value for a stiff flat impact), so the reported peak is the force averaged over a few increments; the raw maximum is kept as `peak_contact_force_raw_N` and a warning says when they differ by more than 30%. Check against a hand calculation: a stiff part stopping from speed v has a mean force of about m v / (contact time).

Checked against the wave solution of a bar hitting a wall: plateau force within 0.1% and contact time within 0.5% of the theory, rebound 7% low (numerical damping). The default duration is long enough for the stress wave to cross the part about three times; the element size sets the time step, so keep at least 15 to 20 increments inside the contact (raise `steps` otherwise). Real drops depend on orientation, floor and padding: a rigid floor is the worst case for force, and the result is a screening number until a real drop has been tested.

### Fatigue check (a command, not a case)
```
python3 scripts/forge.py fatigue --smax 80 --smin -80 --material Al6061-T6 [--kt 2.5 --ka 0.9 --kb 0.85 --kc 0.85 --ke 0.897 --json]
```
Give the largest and smallest stress of one load cycle in MPa (tension positive): take them from a `probe` away from supports and load points, or from `vm_p99_MPa`. A von Mises stress from the solver is never negative, so you decide the sign: a load that goes from nothing to full gives `--smax` = the stress at full load and `--smin` 0; a fully reversed load gives `+stress` and `-stress`. The command prints the endurance strength, the safety factor on the modified Goodman line, the life from the S-N line when the cycle is above the endurance strength, and the safety factor against yield on the peak. Exit status 0 passes the Goodman line, 1 does not, 2 gives no verdict.

Method (Shigley, ch. 6): Se = ka kb kc ke Se' / kf. Se' is 0.5 of the tensile strength for steel (at most 700 MPa, at 1e6 cycles) and 0.4 of it at 5e8 cycles for every other metal, which have no true endurance limit. `ka` defaults to a machined surface (override it for ground, as-rolled or as-forged), `kb` size, `kc` load type (0.85 for axial), `ke` reliability (0.897 for 90%) all default to 1, and `kf = 1 + q (kt - 1)` is the notch factor with notch sensitivity q = 0.8. Mean stress is taken at the Goodman line and a compressive mean is not credited. Finite life is read from the straight line (log-log) between 0.9 of the tensile strength at 1e3 cycles and Se, using the equivalent fully reversed amplitude Sa / (1 - Sm / Sut).

What it does not do: plastics are refused (the life of a printed or moulded part depends on the process, layer direction, frequency and environment, so the answer is to fatigue-test the part), welds, corrosion, temperature and residual stress are not included, and a peak above yield gets a warning because the S-N line no longer applies. It is a screening check of a smooth, well made metal part: when the safety factor is under about 2, or the part is safety critical, test it. Tested against hand calculations of the textbook formulas.

**Variable amplitude (Miner's rule).** When the stress is not one repeating cycle, give the history or a block spectrum instead of `--smax` and `--smin`:
```
python3 scripts/forge.py fatigue --history stress.csv --material Steel-S235 [--repeats 1e4 --haibach --json]
python3 scripts/forge.py fatigue --blocks "300,-100,5000;250,0,20000" --material Steel-S235
```
`--history` is a file of stresses in MPa in time order (a json list, or numbers separated by commas, spaces or new lines), for example a probe sampled over a load case. `--blocks` is `smax,smin,count` groups separated by `;`, with the count in cycles. The history is reduced to its turning points and counted by rainflow, ASTM E1049-85 section 5.4.4: cycles closed inside the history count once, and the ranges left over at the end count as half cycles. Each cycle is turned into the fully reversed amplitude `Sa / (1 - Sm / Sut)` (a compressive mean is not credited, as above), its life N is read from the same S-N line, and the Palmgren-Miner damage is D = sum of n/N (Shigley, ch. 6). The life is 1/D repeats of the history, and `--repeats N` states the damage after N repeats. The table lists every distinct cycle with its range, mean, count, N, and share of the damage. Exit status 0 means D is at most 1 for the repeats asked for, 1 means more, 2 gives no verdict (bad input, plastics).

What it leaves out: a cycle below the endurance strength Se is infinite life and adds no damage (plain Miner). Real small cycles do add damage once large cycles have started a crack, so `--haibach` continues the line below Se with exponent 2k-1, where k is the slope exponent between the points the line already uses (Haibach, *Betriebsfestigkeit*, Springer, and the FKM guideline); compare both and trust the larger damage. Miner's rule ignores the order of the cycles (a large cycle early or late changes the real life), and its predictions scatter: a life within a factor of about 2 to 10 of a test is typical, so a damage sum near 1 is a warning, not a limit. The history is not rearranged to start at its largest peak, so a repeating load gets half cycles where a rearranged one would get whole ones (start the file at its highest peak, or repeat the history twice, to see the difference). Everything else under "What it does not do" still applies. Checked against the ASTM E1049 worked example (the published cycle list), a Miner sum calculated by hand, and a constant-amplitude history that must give the single-cycle life.

### Flow (needs OpenFOAM)

Flow through a closed shape, such as a water block, a duct or a manifold, is a command of its own, not part of `eval`:

```bash
python3 <skill>/scripts/forge.py flow design.py --out run/flow        # every case; --case NAME, --cells N, --set k=v
```

```python
def build_fluid(p):                 # the space the fluid fills; leave it out when build(p) already is that space
    return cq.Workplane("YZ").circle(p["d"] / 2).extrude(p["length"])

def flow_cases(p):
    return {"main": {"inlet": {"plane": {"axis": "x", "at": 0}},
                     "outlet": {"plane": {"axis": "x", "at": p["length"]}},
                     "flow_ml_min": 500,                        # or "velocity_m_s": mean speed at the inlet
                     "fluid": "water", "temp_c": 20,            # or "air"
                     "taps": [{"axis": "x", "at": 40}]}}        # optional: mean pressure on these cross-sections
```

- `design.py` still needs `build(p)`: the part itself (a block with channels, say) or, for a pipe or duct, the space inside it.
- `inlet` and `outlet` are region selectors (section 3) that pick whole faces. Several outlets: `"outlet": {"left": {...}, "right": {...}}`, and the result gives each one's share of the flow. The outlets are held at zero pressure.
- Optional keys: `cells_across` (cells across the inlet, default 12) or `cell_mm`, `turbulence` (`auto`: laminar below Re 2300 at the inlet, k-omega SST above; or `laminar`, `kOmegaSST`), `refine_walls` (levels of finer cells at the walls, 0 to 4), `slice` (the cross-section in the picture, e.g. `{"axis": "z", "at": 0}`), `max_iterations` (default 2000).
- Results, in `flow.json` and `flow_<case>.png`: static pressure drop, pressure on the taps, flow split, largest speed, Reynolds number, cell count. Exit status 1 when a case does not converge, loses mass, or its mesh does not fill the shape; 2 when it cannot run. Each case keeps its OpenFOAM folder and logs.
- Accuracy, checked against handbook formulas: a developed laminar pipe within 0.2% (Hagen-Poiseuille); a developed turbulent smooth pipe within 8% across four meshes (Colebrook), so expect about 10% and compare two meshes (`--cells 10` and `--cells 16`). Do not rank two designs on a difference smaller than that without a finer mesh.
- The drop is static pressure: where the inlet and outlet differ in size it includes the change of dynamic pressure, rho (v_out^2 - v_in^2) / 2. The inlet speed is uniform, so a short pipe also includes the entrance loss: use taps for the developed gradient. A tap averages everything its plane cuts, so do not place one across two passages at different pressures (a U-turn).
- Re is taken at the inlet. When a later passage is much narrower (an orifice, a nozzle), set `turbulence` yourself.
- Not solved: heat carried by the flow, flow around an object, free surfaces, two phases, compressibility (air above about 70 m/s), unsteady flow such as vortex shedding (it will not converge), rough walls.

## 3. Region selectors

A region picks boundary faces whose vertices ALL lie inside it, so a region that is slightly too small picks nothing (and raises an error rather than being ignored).

| Selector | Meaning |
|---|---|
| `{"plane": {"axis": "x", "at": 0}}` | faces lying on that plane |
| `{"box": [[x0,y0,z0],[x1,y1,z1]]}` | faces entirely inside the box (use a thin box to pick one face patch) |
| `{"cyl": {"axis": "z", "center": [a, b], "r": 2.3, "range": [0, 4]}}` | hole wall: `center` is the two coordinates perpendicular to the axis, in x,y,z order (axis z: [x,y]; axis x: [y,z]; axis y: [x,z]); `r` = outer radius to accept, optional `r_min`, `range` |
| `{"all": True}` | every boundary face |
| `{"normal": [0,0,1], "angle": 20}` | keep only faces whose outward normal is within the angle (an axis shorthand such as `"+z"` or `"-x"` also works) |
| `{"not": [R1, R2]}` | subtract regions |

Keys inside one region combine with AND. `"tol": 0.1` loosens the match. For `probes`, `vm_*` select elements whose centroid is in the region (use box or cyl), `disp_*` and `T_*` select mesh vertices. Pass `"all"` or omit the region to cover the whole part.

## 4. Metrics you can constrain

CAD (always): `cad.mass_g`, `cad.volume_mm3`, `cad.area_mm2`, `cad.bbox_x`, `cad.bbox_y`, `cad.bbox_z`.
Static: `max_disp_mm`, `max_vm_MPa` (raw peak), `vm_p99_MPa`, `sf_peak`, `sf_p99` (yield / stress), `strain_energy_mJ`, `equilibrium_err_pct`, `probe.<name>`.
Thermal: `T_max_C`, `T_min_C`, `T_mean_C`, `heat_in_W`, `heat_out_convection_W`, `heat_out_fixedT_W`, `energy_balance_err_pct`, `probe.<name>`.
Modal: `f1_Hz`, `f2_Hz`, ...
Buckling: `buckling_factor_1`, `buckling_factor_2`, ..., `critical_load_N`, `applied_load_N`.

In `opt.json` constrain a probe or a safety factor rather than the raw peak stress: the raw peak is dominated by singularities (section 7) and will make the optimiser fatten parts for no reason.

## 5. Choosing loads and safety factors

State where each number came from. Defaults when the user gave nothing:

| Situation | Screening load |
|---|---|
| Hand pressing a button / panel | 20 to 50 N on a 10 to 20 mm patch |
| Person pushing or leaning on a housing | 100 to 250 N spread over a hand-sized patch |
| Cable pull on a connector or mount | 20 to 50 N |
| Hanging weight | mass x 9.81, with a 2x dynamic factor for carried items |
| Small handheld device drop (1 m, hard floor) | not a static problem. As a screening check use m x a with a = 100 to 300 g applied at the heaviest internal item, then confirm by dropping a prototype |
| Vehicle / vibration environment | modal: keep f1 above 2x the highest strong excitation (motor rpm/60, blade-pass frequency) |

Safety factor on yield (peak stress read with a probe, not at a singularity):

| Part | SF |
|---|---|
| Machined or sheet metal, static, well-known load | 1.5 to 2 |
| Same, uncertain load or consumer use | 2 to 3 |
| 3D-printed or moulded plastic, static | 3 to 4 (creep, layer adhesion, moisture) |
| Any part with repeated loading (fatigue) | 5 or more, and recommend a test |
| Anything that carries people or protects them | out of scope: needs qualified review |

3D-printed FDM parts are weaker across layers: use about 50% of the quoted yield where the layers are in tension (load pulling layers apart), and always keep sustained stress under about 25% of yield for plastics that creep (PLA, PETG, PP).

## 6. Supports, and what makes a result wrong

- A support that is stiffer than reality (a fully fixed face where the real part sits on a bolt head) concentrates stress and reduces deflection. Prefer fixing the hole wall of a bolt, or the contact patch under the bolt head, over the whole mounting face.
- Not enough supports: the solver stops with an error, because the supports together must stop all six rigid-body motions (a face held only along its normal can still slide and turn). Too many: results look great and are wrong. Constrain the minimum that represents the real mounting.
- Symmetry: cut the model at a symmetry plane and fix only the DOF normal to that plane (`"dofs": "x"`). Loads and geometry must both be symmetric. A quarter model needs two symmetry planes. Do not use symmetry for modal analysis unless you accept missing modes of other symmetry types.
- Check `reaction_N` equals minus `applied_N`, and that the applied total is what you intended. The solver warns when a force region assembles to the wrong total.

## 7. Reading results

- **Singularities.** Stress under a point/patch load, at a sharp inside corner, or at an edge where a support starts keeps growing as the mesh is refined. Do not size to it. Either put a fillet in the CAD (the peak becomes finite and meaningful), or read a `probe` placed away from the feature, or use `vm_p99_MPa`.
- **Probes.** A probe region is a box around where you care. Stress is evaluated at quadrature points inside elements, so probe values sit a few percent below the true surface stress: that is conservative to ignore, so add a few percent.
- **Mesh convergence.** Re-run with `--h-scale 0.7`. Displacement should change under 5%, probe stress under 10%. If not, refine locally by shrinking the part (sub-model) or accept the uncertainty and raise the safety factor. The solver uses quadratic (P2) tetrahedra, which are accurate at about two elements through a wall; linear tetrahedra under-predict bending by 10 to 40% and are not used.
- **Which mesher ran.** TetGen is used first because it keeps the CAD surface exactly. Fillets on a thin part can make it over-refine and produce sliver elements; the tool then switches to fTetWild and records it as a warning ("TetGen gave ... fTetWild used instead"). fTetWild approximates the surface a little (loads and supports are picked with a looser tolerance), and its element count changes by a few percent from run to run, so two identical runs can differ by a couple of percent in stress. Judge a result by the mesh-convergence check, not by the third digit.
- **Always compare with a hand calculation** (section 8). If FEM and hand number disagree by more than 15% find out why before continuing: usually a wrong load region, wrong units, or a support that is too stiff.
- Colours in the pictures are element averages, so they look lower than the reported peak (a point value).

## 8. Hand-calculation cross-checks

Beam (length L, load P, modulus E, second moment I = b h^3 / 12, section modulus Z = b h^2 / 6):
- Cantilever, tip load: deflection P L^3 / (3 E I), max stress P L / Z at the support.
- Simply supported, centre load: deflection P L^3 / (48 E I), max stress P L / (4 Z).
- Uniform load w per length: cantilever w L^4 / (8 E I); simply supported 5 w L^4 / (384 E I).
- Cantilever first bending frequency: f1 = (1.875^2 / (2 pi)) sqrt(E I / (rho A L^4)).
- Euler buckling of a column: P_cr = pi^2 E I / (K L)^2 (K = 2 cantilever, 1 pinned-pinned, 0.7 pinned-fixed, 0.5 fixed-fixed). The `buckling` case solves it for any shape; compare its critical load with this for a prismatic member.
- Axial stress F / A. Torsion of a round shaft: tau = T r / J, J = pi d^4 / 32. Pressure vessel hoop stress p r / t.
- Bolt: tensile stress area M3 5.03 mm2, M4 8.78, M5 14.2, M6 20.1. Shear in the thread of plastic is usually the limit: thread-in-plastic pull-out is typically only a few hundred N for M3.

Heat:
- Conduction R = L / (k A) (K/W). Convection R = 1 / (h A). Temperature rise = power x total resistance.
- Fin: heat rate q = sqrt(h P k A) (T0 - Tamb) tanh(m L), m = sqrt(h P / (k A)).
- Enclosure with no vents, power P, outer area A, h about 10 W/m2K: surface rise about P / (h A). A 2 W device in a 100 x 60 x 30 mm box (A about 0.022 m2 all round) rises about 9 K above ambient; `calc enclosure` gives 8.5 K for it raised on feet and 11 K standing on a surface that takes no heat.

### Flow and convection (`forge.py calc`)

```bash
python3 <skill>/scripts/forge.py calc pipe d_mm=4 length_m=1.5 flow_ml_min=1000 k_minor=1.5     # pressure drop in tubing
python3 <skill>/scripts/forge.py calc convection mode=vertical length_mm=80 t_surface_c=60 t_fluid_c=25   # h of a surface
python3 <skill>/scripts/forge.py calc enclosure width_mm=100 depth_mm=60 height_mm=30 power_w=2   # skin temperature of a box
```

- `pipe`: Darcy-Weisbach, with 64/Re in laminar and Colebrook-White (the Moody chart) in turbulent flow, plus the loss coefficients of bends and fittings (`k_minor`); straight round tube, water or air at 1 atm. It flags transitional, still-developing and compressible flow.
- `convection`: `vertical`, `horizontal_up` and `horizontal_down` (natural), `plate` and `pipe` (forced). Its `h_w_m2k` is the convection part of `h_Wm2K` in a thermal case: add radiation, about 5 W/m2K for painted or plastic surfaces in still air.
- `enclosure`: natural convection and radiation from every face of a sealed box, solved for the temperature of its skin. The air and parts inside run hotter.

Property values come from tables computed with CoolProp. Natural convection correlations scatter by about 20% and forced ones by about 10%, and they assume clean, simple shapes: for flow through a manifold or channel run `forge.py flow` (section 2); flow around a heat sink or driven by a fan inside a box needs another CFD run or a test.

## 9. Thin-walled housings and symmetry

Solid tetrahedral meshing needs at least about one quadratic element across a wall, so a large shell-like housing with 2 mm walls needs tens of thousands of elements. The solver refuses oversized models with a message instead of running out of memory. Use `build_sim(p)` to give it a smaller model:

```python
def build_sim(p):
    # Half model of a symmetric housing about y = 0, with the cut face given a symmetry support in cases():
    #   "fixed": [{"region": {"plane": {"axis": "y", "at": 0}}, "dofs": "y"}, ...]
    return build(p).intersect(cq.Workplane("XY").box(p["length"], p["width"]/2, p["height"], centered=False).translate((0, 0, 0)))
```
Other options: simulate only the load-carrying feature (one wall with its rib and boss, clamped at the edges) and use plate formulas (Roark) for the rest; strip cosmetic features; thicken the walls in the simulation model if the real design has locally thick ribs. Say in the report which simplification was used.

## 10. Size and speed (measured)

| Elements | Degrees of freedom | Solve time |
|---|---|---|
| 5,600 | 29,000 | about 1 s |
| 10,000 | 49,000 | about 3 s |
| 11,600 | 59,000 | about 10 s |
| 19,800 | 93,000 | about 21 s |

Evaluations in the optimiser run at 1.5x coarser mesh and the winner is re-run at full fidelity. The default automatic mesh target is 12,000 elements at full fidelity, and the default solver guard is 110,000 degrees of freedom. A direct solver at this scale can use gigabytes.

- `eval --max-tets N` sets the automatic sizing target before `--h-scale`. A case with `mesh.h` uses its explicit size. The result records the actual mesh size and warns if automatic meshing exceeds its target after retries.
- `eval --tet-limit N` checks the actual number of tetrahedra before FEM assembly, including cases with `mesh.h`. Choose the mesh size with `--max-tets`, `--h-scale`, or `mesh.h`. The solve limit runs after meshing, so the mesher itself can still allocate a larger candidate.
- For `optimize`, `budget.max_tets` and `budget.tet_limit` apply to both the search and final verification. `budget.max_evals` caps search evaluations. The final verification is one additional run.

## 11. Pitfall checklist

- Region matched nothing or too much: check `n_facets` and `area_mm2` echoed in `result.json` against what you expect.
- Units: mm, N, MPa. A pressure in Pa is a million times too big.
- Material has the wrong yield for the process (printed vs moulded vs machined).
- Reading the raw peak stress at a support or load patch.
- Two bodies that should be bonded but are separate solids: `build()` must return one fused solid.
- Thermal case with no heat path, or h chosen too optimistically. Use the low end.
- A loop that "improves" the design by moving a constraint (check the final metrics against the original spec, not only the optimiser's own limits).
