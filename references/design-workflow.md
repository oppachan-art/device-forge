# Device design workflow

## Step 1. Harden the prompt into a spec

Use `assets/spec_template.md` to turn the initial brief into a testable specification.

- Infer purpose, user, environment, size, how it is made (default: FDM 3D printing in PETG for enclosures, CNC aluminium for load-bearing parts), power (default: Li-ion cell or USB-C 5 V; avoid mains), and quantity (default: one prototype).
- Turn every vague wish into a number with a source: "sturdy" becomes "survives 1 m drop / 50 N push, safety factor 2 on yield" (assumed); "small" becomes an envelope; "long battery life" becomes days and an average current.
- Choose the loads yourself and write down why that number. See `references/simulation-playbook.md` for sensible defaults.
- If the request names a kind of machine (robot arm, legged robot, rover, drone, printer, flipping display, motor controller), read `references/machine-patterns.md` first: the usual subsystems, the actuator choices and the numbers that fourteen real open designs landed on. Use them to fill gaps and mark them *assumed (typical of real designs)*; the simulation and the review decide, not the pattern.
- List 2 to 3 concepts, score them on 4 to 5 criteria in one small table, pick one. Do not skip this: it is what stops you polishing the wrong design.

- If the user links a public design of the same kind (GitHub), or you need more examples than the built-in ones, study it with `forge.py learn fetch` and `learn study` (references/learning.md) and compare its numbers with the norms table before using them.

Read `references/mechanical-design.md` for manufacturing-process rules before choosing dimensions. `references/open-hardware-norms.md` shows what real printed parts and real boards look like when measured (hole sizes, wall thickness mix, track, via and drill sizes): use it to check that a dimension is ordinary before defending an unusual one.

## Step 2. Mechanical design loop

### 2a. Write `mech/design.py`
Start from `assets/design_template.py` (a bracket with rib, fillet and bolt holes). Contract: `PARAMS` (every dimension, mm), `MATERIAL`, `build(p)` returning one connected solid, `cases(p)` returning simulation cases, optional `build_sim(p)` for a simplified or symmetric model. Make every dimension a parameter so the loop can change it. Put fillets on load-carrying inside corners. Model what carries load; leave out logos and cosmetic detail.

Case schema, region selectors, loads, boundary conditions, thermal and modal cases are in `references/simulation-playbook.md`. Read it before writing `cases()`.

### 2b. Evaluate the baseline
```bash
python3 <skill>/scripts/setup_runtime.py eval mech/design.py --out mech/runs/iter00 --render
```
Writes STEP, STL, `result.json` and stress/temperature pictures. Then sanity-check before believing anything:

- `equilibrium_err_pct` ≈ 0 and reactions equal the applied load (otherwise a support or load region is wrong).
- Mass matches your expectation. Max displacement matches a hand calculation within about 10%. Do the hand calculation (beam, plate, or Roark-style formula) and put it in the report.
- Open the PNG (Read tool). Is the stress where you would expect it? Stress at supports and under point loads is a numerical singularity, so judge the part with `probes` placed away from them (the template shows how) and with `vm_p99_MPa`.
- Check `warnings` (mesh coarsened, sliver elements, "fTetWild used instead"). Walls thinner than about 3 mm with a big part need `build_sim`.

### 2c. Improve it, in two kinds of move
1. **Sizing** (automatic). Write an `opt.json` (see `assets/opt_template.json`): variables with bounds, an objective (usually minimum mass), constraints on any simulation metric.
   ```bash
   python3 <skill>/scripts/setup_runtime.py optimize mech/design.py --config mech/opt.json --out mech/runs/opt1
   ```
   It evaluates a space-filling sample, fits a surrogate, searches it, and checks candidates with the real solver. Every result it reports is a real FEM result, and the winner is re-run at full mesh fidelity. Read `sensitivity.json`: the exponents say which variable matters (deflection ∝ thickness^-3 etc.), which tells you where to spend effort. If the full-fidelity check fails, tighten the limit about 5% and re-run.
2. **Shape** (you, with judgment). Read the stress picture and `hotspots`. Add a fillet where stress spikes at a corner, a rib or gusset where a wall bends, a taper where a rib ends abruptly, a different material or process where sizing alone cannot meet the target. Edit `design.py`, re-evaluate, and decide by the numbers.

Keep an **iteration log** (a table: change, why, mass, deflection, stress, verdict). It goes in the report: it is the evidence that the design was improved rather than just drawn.

### 2d. Verify the winner
- Re-run with `--h-scale 0.7`. Deflection should move under 5% and probe stress under 10%; if not, the mesh is too coarse for this part.
- Run every load case and a worst-case combination.
- Check the material limits that FEM does not: service temperature (`tmax_C`), creep for plastics under sustained load, anisotropy of printed parts (knock-downs in `references/mechanical-design.md`), fastener and thread strength. Add a `buckling` case for slender compression members (and compare it with Euler by hand), and run `forge.py fatigue` for any metal part that sees a repeating load.
- Check manufacturability with the rules for the chosen process (wall thickness, overhang, tolerances, tool access). For 3D printing run
  `python3 <skill>/scripts/setup_runtime.py printcheck mech/runs/final/part.stl`: bed fit, overhang per orientation, thin walls, flat roofs, small holes, and the best print orientation (`references/mechanical-design.md` section 9). Put the orientation it picks in the report.

## Step 3. Electronics (when the device has any)

Read `references/electronics.md`. Workflow: block diagram → power budget (average and peak current, battery life) → choose parts with datasheet-verified ratings → write the schematic as a netlist → check it → simulate the risky analog blocks → BOM.

### 3a. Write the netlist as code (it is checked while you build it)
`examples/sensor_node/build_netlist.py` is a complete worked example (MCU + sensor + LDO + LED + programming header). The pattern:

```python
import sys; sys.path.insert(0, "<skill>/scripts")
from forgelib.netlist import Circuit
c = Circuit("my_device"); c.ground("GND"); c.rail("VBAT", (3.0, 4.2)); c.rail("3V3", 3.3)
c.part("U1", "ATtiny1614", "SOIC-14", pins=[("1","VCC","pwr_in"), ("14","GND","gnd"), ...],  # pin table FROM THE DATASHEET
       supply=(1.8, 5.5), mpn="ATTINY1614-SSNR", mfr="Microchip", verified=True)           # verified=True only after you checked
c.R("R1", "4.7k"); c.C("C1", "100nF"); c.LED("D1"); c.header("J1", ["UPDI", "3V3", "GND"])
c.connect("3V3", "U1.VCC", "C1.1", "R1.1")   # "REF.pinname" or "REF.pinnumber"; a name shared by several pins connects all of them
c.no_connect("U1.PA4"); c.save("elec/netlist.json")
```
Pin types: `in out io pwr_in pwr_out gnd passive oc tri nc` (`pwr_out` marks a source: battery +, regulator output, USB VBUS). Footprint names are the built-in short names (`forge.py pcb footprints` lists them) or KiCad library names (150 are bundled: `forge.py pcb footprints --library --grep QFN`); a package that is in neither place needs its land pattern supplied from the datasheet (Step 4).

### 3b. Check, calculate, simulate
```bash
python3 <skill>/scripts/setup_runtime.py erc elec/netlist.json                 # exit 1 on ERROR
python3 <skill>/scripts/setup_runtime.py power elec/power.json                 # per-rail current, regulator margin and Tj, battery life incl. self-discharge
python3 <skill>/scripts/setup_runtime.py calc led vs=3.3 vf=2.0 i=2m           # also: divider i2c ldo trace battery rc decoupling (prints the formula)
python3 <skill>/scripts/setup_runtime.py spice elec/sim/stage.cir              # ngspice batch, prints .meas results; deck templates in assets/spice/
python3 <skill>/scripts/setup_runtime.py bom elec/netlist.json --out elec/bom.csv
python3 <skill>/scripts/setup_runtime.py kicad-net elec/netlist.json --out elec/netlist.net   # KiCad netlist with real library footprint ids
```
How to use the results honestly:

- Fix every ERC **ERROR**. Fix every **WARN** or justify it in the report. `E15` lists parts whose pinout or polarity (diodes included) was not marked verified: that is a to-do list, not noise.
- ERC checks the circuit's *structure* and the voltages you declared. It cannot know that a pinout is correct: only the datasheet can, so never mark `verified=True` from memory.
- `power` warns when a regulator drops out at minimum battery voltage or runs hot: act on it (lower the rail, change the regulator, or check every load still works at the sagged voltage).
- Use ngspice for filters, dividers, LED/MOSFET stages and anything with a real model (a datasheet or vendor SPICE model; the templates use generic models and say so). Where no model exists, rely on the hand calculation and label the block "calculated, not simulated". Always compare the simulated number with the hand number.
- State formulas and inputs in the report; `calc` prints them.

Do a written design review against the checklist in `references/electronics.md` (floating inputs, decoupling on every supply pin, reset/boot straps, level compatibility, reverse polarity, ESD on external connectors, battery protection, programming access) before moving on.

## Step 4. PCB

Read `references/pcb.md`. Take the board outline and mounting holes from the mechanical design (they must agree: use shared parameters), choose a 2-layer stack unless there is a reason not to, and design for the fab's real capability (typical low-cost fabs: 0.127 mm track/space minimum, 0.3 mm drill; design at 0.2 mm or better and confirm with the fab you will use). Check the footprint of every part against its datasheet land pattern: footprints are the most common cause of dead first boards.

The PCB tools take the checked `netlist.json` and give back a placed, routed, rule-checked board with fabrication files:

```
python3 <skill>/scripts/setup_runtime.py pcb footprints elec/netlist.json --out pcb/footprints.csv   # land pattern per package, where its pads come from, the datasheet-check list
python3 <skill>/scripts/setup_runtime.py pcb auto elec/netlist.json --size 60x45 --hole 3.5,3.5,3.2 --hole 56.5,3.5,3.2 --out pcb/
```

`auto` places the parts (decoupling capacitors beside the supply pins they serve, connectors pulled to an edge, nothing overlapping), routes both copper layers with a ground pour on the bottom, runs the design-rule check, and only if that is clean writes the Gerbers (also as one zip), drill files, pick-and-place CSV, a fab readme, top and bottom PNGs and a `.kicad_pcb`. It then reads every file back with an independent parser and compares it with the board model (PASS/FAIL lines). Seconds for a small board, under a minute for 40 parts, and the same inputs always give the same board. Then:

1. **Look at the PNGs** before reporting. Check connector positions against the enclosure. Pin a part to a mechanical position with `--lock REF=x,y,rot`, pull one to an edge with `--edge REF=left|right|top|bottom`, then re-run.
2. **Read the DRC and PASS/FAIL lines.** Clean means zero errors in this tool's own checks. WARNINGs (silkscreen text left out, courtyards under 0.3 mm apart, dangling stubs) go into the report.
3. **If it fails, it says why.** "No legal placement" prints a board size to try. Unrouted nets mean a bigger board, `--rules tight` (0.15 mm clearance, 0.2 mm tracks: confirm the fab can build it) or `--placements 6`. It retries at a finer grid on its own for fine-pitch parts.
4. **A package that is in neither the short-name list nor the bundled KiCad subset** (USB connectors, special modules) stops the run with the list. Write its land pattern from the datasheet into a JSON file and pass `--footprints file.json` (format in `references/pcb.md`). Never guess pad dimensions. The run prints where each package's pads came from and marks any generated pattern that differs from KiCad's by more than 0.1 mm with CHECK: look those up first.

> **What the PCB tools are, and are not.** Two copper layers, every part on the top side, no differential pairs, length matching, impedance control or RF, and mains-voltage creepage is not checked. The footprints are generated from standard dimensions or read from a 2020 snapshot of KiCad's library (150 packages), not taken from manufacturer drawings. The `.kicad_pcb` was written and read back by a library; `forge.py kicad-check` has KiCad open it and run its own DRC when KiCad 8 or newer is installed, and says so when it is not. The Gerbers were checked by an independent parser, not by a fab's CAM. So the output is a complete, rule-checked starting layout, not a certified board. Before ordering: tick off every package in the footprint list against its datasheet, open the Gerbers in a viewer, and run the fab's own DFM check (run `kicad-check`, or open the `.kicad_pcb` in KiCad, press B to refill the zone, run its DRC). Dense, high-speed, RF or high-current boards need hand layout in KiCad.
