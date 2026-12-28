# PCB design

Sections 1 to 9 are the design knowledge; section 10 is how to drive the layout tools. Rules below are typical for low-cost 2-layer fabrication. Capabilities and prices change, so confirm with your fab's current capability page before routing, and run the fab's or KiCad's design-rule check on the final files.

## Contents
1. Decisions up front
2. Design rules to start from
3. Footprints
4. Placement
5. Routing
6. Power and ground
7. Mechanical fit
8. Outputs and ordering
9. Pre-order checklist
10. Using the PCB tools (`forge.py pcb`): commands, `board.json`, custom footprints, checks, output files, checking with KiCad, trace impedance (`forge.py calc`)

## 1. Decisions up front

- **Layers**: 2 layers unless there is a reason (dense BGA, USB-high-speed with strict impedance, RF, lots of EMC trouble). A solid ground pour on the bottom layer and signals mostly on top covers most small devices.
- **Size and outline**: take it from the enclosure. Mounting holes and connector positions are shared parameters: define them once and use them in both the CAD and the board.
- **Assembly**: hand-solder (0603 passives, SOIC, 0.5 mm pitch QFN is hard by hand) or fab assembly (the assembler's part library and orientation rules decide footprints and need a placement file and BOM).
- **Thickness and copper**: 1.6 mm, 1 oz copper is the default and is cheapest.

## 2. Design rules to start from

| Rule | Comfortable default | Typical fab minimum |
|---|---|---|
| Track width, signal | 0.25 mm | 0.127 mm |
| Track width, power | see section 6 | |
| Clearance (copper to copper) | 0.2 mm | 0.127 mm |
| Via | 0.3 mm drill, 0.6 mm pad | 0.2 mm drill, 0.45 mm pad |
| Annular ring | 0.15 mm | 0.13 mm |
| Hole to hole | 0.4 mm | 0.25 mm |
| Copper to board edge | 0.3 mm | 0.2 mm |
| Mounting hole (M3) | 3.2 mm hole, copper keep-out 6 mm | |
| Silkscreen text | 1 mm high, 0.15 mm stroke | 0.8 mm / 0.15 mm |
| Solder-mask sliver | 0.1 mm | |

Use the comfortable defaults and go tighter only where a fine-pitch part forces it. Smaller than the fab's minimum is a rejected or failed board.

Real boards agree with these defaults (21 boards of open designs, measured; table in `open-hardware-norms.md`): two-layer hobby boards route signals at 0.25 mm (0.15 to 0.2 mm only where dense), use 0.8 / 0.4 mm vias (0.5 / 0.3 mm when dense), drill component holes at 1.0 mm and mount at 3.2 mm (M3) or 2.2 mm (M2). Four- and six-layer boards such as moteus go to 0.15 mm tracks and 0.56 / 0.25 mm vias, which needs a fabricator that has confirmed it.

## 3. Footprints

Most dead first boards trace back here. For every part:
- Use the land pattern from the manufacturer's datasheet (or a reputable library such as KiCad's, checked against the datasheet) and confirm pin 1 position and numbering.
- Check the package variant: SOIC-8 narrow vs wide, SOT-23-5 vs SOT-23-6, QFN with or without exposed pad, 0.5 vs 0.65 mm pitch.
- Through-hole: drill = lead diameter + 0.2 to 0.3 mm; pad diameter at least 1.7x the drill.
- Exposed pads (QFN, regulators): add thermal vias (0.3 mm, 4 to 9 of them) connected to ground and a mask opening as the datasheet shows.
- Connectors: confirm shell/mounting pegs and keep-outs against the datasheet and the enclosure cut-out.
- Print the board at 1:1 on paper and lay the real parts on it before ordering when you can.

## 4. Placement

Place in this order: (1) connectors, mounting holes and anything touching the enclosure, locked to the mechanical positions; (2) the MCU or main IC near the middle; (3) decoupling capacitors touching the supply pins they serve (shortest loop from supply pin to cap to ground); (4) crystals within 5 to 10 mm of the MCU, with a ground guard and no tracks underneath; (5) regulators near the input with their capacitors tight; (6) sensitive analog parts away from switching converters, inductors, motor drivers and radios; (7) the antenna area free of copper and ground as the module datasheet requires, at a board edge.

Orient parts consistently (pin 1 same direction where possible) and leave 0.5 mm or more between parts for assembly and rework. Put polarised parts (diodes, LEDs, electrolytics) with the polarity marked in silkscreen. Put test points and the programming header on the accessible edge.

## 5. Routing

- Route short, direct, and mostly orthogonal or 45 degrees. No acute angles.
- Keep the return current path in mind: a signal needs an uninterrupted ground below it. Avoid long runs over ground splits and slots.
- Route power first with wide tracks or pours, then clocks and sensitive signals, then the rest.
- Via count minimal on fast or sensitive nets; never put a via in an SMD pad unless the process is capped/filled.
- Keep high-dV/dt nets (switching node, clock) short and away from analog inputs. Do not run tracks under crystals or antennas.
- Ground: a pour on the bottom layer with stitching vias every 10 to 15 mm and next to each ground pad on the top layer; remove isolated copper islands; check that thermal reliefs exist on hand-soldered through-hole ground pins.
- USB 2.0 full speed: route D+/D- as a pair, short, of equal length, with ground below; keep the 90 ohm differential impedance goal where the stack-up allows and keep stubs out. `forge.py calc diff-microstrip` gives the trace width for it (section 10, “Trace impedance”).
- High-speed (above about 50 MHz edges, DDR, USB3, HDMI, PCIe), RF and mains-voltage creepage: the router does not handle them. `forge.py calc` sizes a trace for a target impedance; lay such nets out by hand with that width.

## 6. Power and ground

Track width for current from IPC-2221, external layer, 1 oz copper: width (mm) about 0.3 per amp for a 10 C rise at 1 A, rising roughly as current to the power 1.38 (so 2 A needs about 0.8 mm and 3 A about 1.4 mm, before margin). Check with the formula in `electronics.md` section 9 and add margin. Power tracks to connectors carrying more than 1 A: widen, shorten, and use two vias in parallel for each layer change. Make the ground return as wide as the supply.

## 7. Mechanical fit

- Overall outline plus board thickness 1.6 mm and the tallest component height per area must clear the enclosure inner cavity with at least 1 mm.
- Under-board clearance: through-hole lead ends and bottom-side parts need 2 to 3 mm to the next surface.
- Connector faces must align with enclosure cut-outs within 0.3 mm: dimension from the board datum (a mounting hole) to the connector, not from the board edge.
- Keep heavy parts (batteries, big inductors) near mounting points and avoid them on large unsupported spans.

## 8. Outputs and ordering

Deliver for the fab: Gerber files (copper top/bottom, soldermask, silkscreen, board outline), Excellon drill files, a fabrication readme. For assembly: BOM, a component placement (pick-and-place) file, and a 3D or picture for orientation. For the user: the KiCad project, schematic PDF, a PDF of the layers, and the STEP model of the assembled board for the enclosure design.

Always open the final Gerbers in a viewer before ordering and check: board outline closed, drills inside pads, silkscreen not on pads, no missing layers.

## 9. Pre-order checklist

- [ ] Design-rule check passes in the fab's rules (zero errors), and all nets are fully connected.
- [ ] Every footprint verified against its datasheet land pattern and pin 1: print `forge.py pcb footprints netlist.json --sheet pcb/footprints.html`, write each datasheet value in its box, tick it, sign each package.
- [ ] Supply and ground decoupling placed at the pins.
- [ ] Mounting holes, board outline and connectors match the enclosure CAD.
- [ ] Silkscreen readable; polarity and pin-1 marks; board name, version, date.
- [ ] Test points and programming header accessible.
- [ ] Gerbers viewed; BOM and placement file match the final board.
- [ ] First-article plan: order 5 boards, power them from a current-limited supply first, probe rails before connecting the MCU.


## 10. Using the PCB tools (`forge.py pcb`)

Input is the checked `netlist.json` from the electronics step (the file `erc`, `bom` and `kicad-net` use). Units are mm, the origin is the lower-left corner of the board, Y points up, every part goes on the top side, copper layers are `top` and `bottom`. Everything lives in one human-readable file, `board.json`.

### One command

```
forge.py pcb footprints netlist.json --out pcb/footprints.csv      # where each package's pads come from + the datasheet check list
forge.py pcb footprints netlist.json --sheet pcb/footprints.html   # printable review sheet: pads drawn to scale, measured sizes, blank datasheet boxes
forge.py pcb footprints --library --grep QFN                       # the KiCad library footprints that are bundled (names to use in the netlist)
forge.py pcb auto netlist.json --size 60x45 --hole 3.5,3.5,3.2 --hole 56.5,3.5,3.2 --out pcb/
```

`auto` = place, route, DRC, then (only if DRC has no errors) export and verify. Options:

| Option | Meaning |
|---|---|
| `--size WxH` | board size in mm (take it from the enclosure). If parts do not fit, the message names a size to try (courtyards at about a third of the board). |
| `--hole x,y,d[,keepout]` | non-plated mounting hole, repeat per hole. Keep-out defaults to drill + 2 mm and no part or track enters it. |
| `--rules default` or `tight` | default: clearance 0.2, track 0.25, power 0.4, part gap 0.6. tight: clearance 0.15, track 0.2, power 0.3, part gap 0.4 (check the fab can do it). |
| `--set clearance=0.18 track=0.22 ...` | override any rule (the keys are listed in `board.json` under `rules`). |
| `--lock REF=x,y,rot` | fix a part. rot is 0, 90, 180 or 270 degrees counter-clockwise. Origin: body centre for chips, **pin 1** for headers, DIP and terminal blocks (pins then run towards -Y at rot 0). |
| `--edge REF=side` | pull a part to the `left`, `right`, `top`, `bottom` or `any` edge. Connectors and parts marked `external` in the netlist already prefer an edge. |
| `--footprints file.json` | land patterns for packages that are not built in (below). |
| `--no-pour` | no ground pour (ground is then routed like any other net). |
| `--placements N`, `--seed S`, `--restarts R`, `--iters I`, `--attempts A`, `--grid G` | search effort. Defaults: 3 placements, seed 1, 3 restarts, 3000 steps per part, 6 routing attempts, 0.1 mm grid. A failed route retries on a 0.05 mm grid by itself. The same inputs and seed always give the same board. |
| `--force` | export even with DRC errors (only to look at them; never order such a board). |
| `--no-kicad` | skip the `.kicad_pcb`. |

### Step by step

`init` (makes `board.json`) then `place`, `route`, `drc`, `export`, `preview`. Use it when you want to edit between stages: for example `place`, move a connector by changing `place.J1` in `board.json`, then `route` and `drc`. `route` clears old tracks and routes again; a part with `"locked": true` never moves in `place`.

### What the placer and router do

- **Placer** (simulated annealing, 90 degree rotations): minimises wire length (ground nets count least, supply rails less than signals), pulls each IC supply pin and a small capacitor (220 nF or less) together, pulls connectors to the board edge, and refuses overlaps, parts off the board or inside mounting-hole keep-outs. It warns when parts cover over 45% of the board (hard to route) and over 80% (will not fit).
- **Router**: grid-based A* on both layers with vias, power nets first, the bottom layer mostly left for the ground pour. Each ground pad gets a short stub and a via to the pour. No vias in SMD pads. Nets that fail are retried first with shuffled orders; there is no true rip-up-and-reroute.
- **Pour**: bottom layer, board outline inset by the edge clearance, clearance around other nets, thermal reliefs on through-hole ground pins, copper islands that touch nothing removed.
- **Net classes**: `board.json` `net_classes` sets a track width per net, e.g. `{"VBAT": {"width": 0.5}}`. Rails default to the power width; size anything carrying real current with `forge.py calc trace current=2` (IPC-2221) and set it here.

### `board.json` fields

`name`, `rules`, `outline {w,h,r}`, `holes [{x,y,d,keepout}]`, `netlist`, `net_classes`, `pour {enabled,layer,net,relief_gap,relief_spoke}`, `place {REF: {x,y,rot,locked}}`, `hints {REF: {edge}}`, `custom_footprints`, `tracks [{net,layer,w,pts}]`, `vias [{net,x,y,drill,pad}]`, `log`. Hand edits are fine: run `drc` afterwards.

### Where the land patterns come from

In this order: (1) your own `--footprints` file; (2) **KiCad's official library**; (3) **generated** patterns for the short names this skill uses.

- **KiCad library.** 150 common packages are bundled as pad data in `assets/footprints/kicad_subset.json`: SOIC (also wide), TSSOP, MSOP, SSOP, QFN and DFN, QFP, LGA, SOT and TO, DIP, 2.54 mm headers and sockets, JST, terminal blocks, crystals, ESP modules, inductors, fuses, switches, test points. `forge.py pcb footprints --library [--grep TEXT]` lists them. Use the library name as the footprint in the netlist, with or without the library prefix: `Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm` or `TSSOP-20_4.4x6.5mm_P0.65mm`. The data is a **2020 snapshot** (the GitHub mirror stopped updating, KiCad 5.1 era), and newer KiCad releases changed some pads. Rounded pad corners are read as square ones. Not included: USB connectors and anything with slotted drills, non-plated pegs or custom pad shapes (9 of 159 candidates were left out; the reasons are in `_meta.skipped`). Licence and credit: `assets/footprints/NOTICE.md`.
- **Generated short names.** Built in: 0402 to 1206 resistors, capacitors and LEDs, SOD-123, SOT-23 (3, 5, 6 pins), SOIC-8/14/16, 2.54 mm pin headers (1xN, 2xN), DIP-N, test points, axial resistors, radial electrolytics, TO-220, DO-41 and 5.08 mm terminal blocks. Each one is compared with its KiCad library copy when the library has one; `forge.py pcb footprints netlist.json` prints the largest pad difference and marks anything over 0.1 mm with CHECK (at the time of writing: SOT-23 differs by about 0.6 mm, the 10 mm radial capacitor by 0.4, R_1206 by 0.13, C_1206 by 0.10; all the others by 0.05 or less). A difference means "two plausible land patterns", not "one is wrong": the datasheet decides, and typing the exact KiCad name (`Package_TO_SOT_SMD:SOT-23`) selects KiCad's pads.
- A name that looks like a KiCad name but is not in the bundle is refused, never guessed: a wide `SOIC-8_5.23x5.23mm_P1.27mm` does not get the narrow SOIC-8 pads.

KiCad's pads are KiCad's, not the manufacturer's. They fix the package family, the pitch and the pin 1 corner; your part's datasheet still decides the variant (exposed pad, narrow or wide body, pin order).

### Packages that are in neither place

Anything else (USB connectors, special modules, odd inductors) needs a land pattern from the part's datasheet. Put it in a JSON file keyed by the footprint name used in the netlist and pass `--footprints file.json`:

```json
{
  "DFN-8_3x3mm": {
    "pads": [
      {"num": "1", "x": -1.45, "y":  0.75, "w": 0.8, "h": 0.3},
      {"num": "2", "x": -1.45, "y":  0.25, "w": 0.8, "h": 0.3},
      "... one entry per pad. Optional per pad: shape (rect, circle or oval), drill in mm for a through-hole pad ..."
    ],
    "court": [-2.0, -2.0, 2.0, 2.0],
    "height": 0.8,
    "polar": true,
    "kicad": "Package_DFN_QFN:DFN-8-1EP_3x3mm_P0.5mm_EP1.65x2.38mm"
  }
}
```

(Replace the "..." line with real pad entries; it is only there to keep the example short.) Pad coordinates are mm from the part origin, Y up (KiCad's own library files point the other way: the reader here flips them); `w` is the size in X and `h` the size in Y at rotation 0. `court` is the courtyard `[x0, y0, x1, y1]`; `height` is the body height for the mechanical fit check; `polar` adds a pin-1 mark to the silkscreen; `kicad` is the real library id written into the KiCad exports. Every pad number must match a pin number in the netlist (DRC `D17` and `D20` flag a mismatch). The numbers above only illustrate the format and are not a verified pattern: copy yours from the datasheet. A pitch of 0.5 mm or less needs `--rules tight` (and the automatic 0.05 mm grid).

### What the design-rule check covers

It does not use the router's grid: it re-measures the finished copper with exact geometry. `D01` short, `D02` clearance, `D03` net not fully connected (across layers, vias and through-hole pins), `D04` narrow track, `D05` small drill, `D06` annular ring, `D07` hole to hole, `D08` copper or hole too close to the edge, `D09` courtyard overlap (error) or under 0.3 mm apart (warning), `D10` part outside the board or inside a mounting-hole keep-out, `D11` unplaced part, `D12` via touching an SMD pad (warning), `D13` dangling track end (warning), `D14` acute corner (warning), `D17` netlist pin with no pad, `D19` track or via on an unknown net, `D20` pad with no netlist pin. Not covered: solder-mask slivers, creepage and clearance for mains voltages, net-specific high-voltage spacing, high-speed rules. A part with two pads of the same number (a regulator tab, say) is only partly handled by `D03`: check those nets by eye.

### Output files (in the `--out` folder)

| File | What it is |
|---|---|
| `NAME-F_Cu.gtl`, `NAME-B_Cu.gbl` | top and bottom copper (RS-274X, 4.6 metric, KiCad file names) |
| `NAME-F_Mask.gts`, `NAME-B_Mask.gbs` | solder mask openings |
| `NAME-F_Silkscreen.gto` | part outlines, pin-1 marks, reference designators, board name |
| `NAME-Edge_Cuts.gm1` | board outline |
| `NAME-PTH.drl`, `NAME-NPTH.drl` | Excellon drill files, plated and non-plated |
| `NAME-gerbers.zip` | the files above in one zip, the form fabs ask for |
| `NAME-pos.csv` | pick-and-place: reference, value, package, x, y, rotation, side |
| `NAME-fab-readme.txt` | board data, rules used, drill sizes, footprints still to verify, the pre-order list |
| `NAME-top.png`, `NAME-bottom.png` | pictures of the board: look at them |
| `NAME.kicad_pcb` | KiCad board file with placement, tracks, vias, outline, holes and the ground zone |
| `board.json` | the board model: re-run any stage from it |

### How far to trust it

`export` re-reads every file it wrote with an independent parser (gerbonara for Gerber and drill files, kiutils for the KiCad file) and compares: copper area per layer, one mask opening per pad, outline size and closed ring, hole lists, silkscreen clear of pads and inside the board, pad positions and nets in the KiCad file, track and via counts, and the zip against the files. Every line must say PASS. That proves the files say what the model says. It does not prove the model is right: the footprints are generated or come from a 2020 KiCad snapshot, no board has been built from these tools, and no fab's CAM has opened these files. KiCad has: `forge.py kicad-check` (below) has KiCad 9.0.8 load the board, refill the pour and run its own DRC. So:

1. Check each package against its datasheet (pad size, pitch, pin 1, pin order). `forge.py pcb footprints netlist.json --sheet pcb/footprints.html` writes one printable, monochrome, offline page with a card per package: the pads drawn to scale with pin 1 in black, the courtyard dashed and dimension lines, a table of values **measured from the pad data** (pad count, pad size, pitch, centre-to-centre and outer-edge spans, drill, courtyard), the refs, MPN and pad source, and any CHECK difference with KiCad's pads shown beside it. Write the datasheet's value in each blank box, tick it, sign the card. `--svg-dir DIR` writes the drawings alone and `--json FILE` the measured values. The sheet does not read datasheets: it makes the comparison quick. It does not show pin names or the package outline, so check those on the datasheet too. `footprints.csv` (`--out`) is the same list as a spreadsheet.
2. Open the Gerbers in a viewer (KiCad's Gerber viewer or the fab's online preview) and compare with the PNGs.
3. In KiCad: open the `.kicad_pcb` (written in the KiCad 6 file format; KiCad 9.0.8 reads it, which `kicad-check` has tried), run *Tools > Update Footprints from Library* to swap the generated pads for the library's, press **B** to refill the ground zone, then run KiCad's own DRC. Keep the routing only if that DRC is clean.
4. Ask the fab for its DFM check on the zip before paying.
5. First board: current-limited supply, check every rail before fitting the MCU.

### Checking with KiCad itself

```bash
sudo bash <skill>/scripts/tools/install_kicad.sh      # once: a private KiCad 9 in /opt/kicad-chroot (Ubuntu or Debian, about 1.5 GB); or install KiCad 8+ so that kicad-cli is on PATH
python3 <skill>/scripts/forge.py kicad-check pcb/      # the folder `pcb auto` wrote, or one .kicad_pcb file
```

The built-in DRC, the exporter and the router are one toolchain, so a clean result from them is a program agreeing with itself. `kicad-check` copies the board into KiCad's own tools and reports what KiCad found:

- **Copper pour.** KiCad 9's `kicad-cli pcb drc` does not refill zones, and the exported board stores the pour unfilled, so every ground pad would look unconnected. The command first refills the pour with KiCad's own filler (`pcbnew`), so a clean result also shows that KiCad's fill connects every ground pad and via.
- **Design rules.** Errors and missing connections fail the check (exit 1); warnings are listed with a note (silkscreen placement is cosmetic). Exit 2 means the check could not run: KiCad missing, board unreadable.
- **Footprints.** KiCad's DRC only says that a footprint “does not match the copy in the library”. The command compares each footprint's pads with that library copy (position, size, drill, layers; 0.1 mm tolerance) and says what differs. Rectangles against rounded rectangles, and an oval with equal sides against a circle, count as the same copper. On the sensor-node board every pad position and drill agrees; the SOIC pads are 0.025 mm longer than KiCad's.

This is KiCad checking the layout against KiCad's rules and KiCad's library. It is not a check against the part datasheets: tick the footprint list off by hand. Facts about the command line, the report and the exit codes, with sources, are in `references/kicad-cli.md`.

Where this tool stops and a person in KiCad should take over: a board that will not route in the size available, USB high-speed, Ethernet, RF, switching converters with tight layout rules, mains voltage, or more than about 2 A on a track.

### Trace impedance (`forge.py calc`)

The router lays copper at the track width you give it. It does not aim for an impedance, keep a pair together or match lengths. To find the width a controlled-impedance trace needs on your stack-up, use the calculators:

```bash
python3 <skill>/scripts/forge.py calc microstrip h=1.6mm er=4.4 z0=50                  # 3.017 mm on 1.6 mm FR-4
python3 <skill>/scripts/forge.py calc microstrip h=0.2mm er=4.2 w=0.3mm                # give the width instead: Z0, eps_eff, delay
python3 <skill>/scripts/forge.py calc stripline b=0.4mm er=4.2 z0=50                   # between two planes 0.4 mm apart: 0.131 mm
python3 <skill>/scripts/forge.py calc coplanar h=0.2mm er=4.2 s=0.15mm z0=50           # ground plane below, grounds beside: 0.296 mm
python3 <skill>/scripts/forge.py calc diff-microstrip h=0.2mm er=4.2 s=0.15mm zdiff=90   # edge-coupled pair: 0.284 mm each
python3 <skill>/scripts/forge.py calc diff-stripline b=0.4mm er=4.2 s=0.15mm zdiff=100   # 0.0749 mm each
```

Give exactly one of `w` (the trace width, to get the impedance) and `z0` or `zdiff` (the impedance, to get the width). Lengths are millimetres unless written with a unit (`0.2mm`, `200um`, `8mil`, `0.008in`). `t` is the copper thickness (0.035 mm, 1 oz, by default). `h` is the dielectric height under a microstrip, `b` the spacing of the two planes around a stripline (the strip sits midway), `s` the gap beside a coplanar strip or between the two traces of a pair. `er` is the permittivity at your signal's frequency: FR-4 runs 4.2 to 4.6 and falls with frequency, so use the fab's stack-up report. Each result also gives eps_eff and the delay (1 mm takes √eps_eff × 3.34 ps), and a pair gives both modes (Z_diff = 2 Z_odd, Z_common = Z_even / 2, the coupling, and the odd and even delays, which differ on microstrip). The solver commands take 1.5 to 8 seconds.

**What it computes.** Microstrip uses the Hammerstad and Jensen formulas with their copper-thickness correction, and a 2-D field solver (`scripts/forgelib/tline2d.py`) runs beside it as a check. Stripline, coplanar waveguide over a ground plane and the differential pairs use that solver alone, because copper thickness matters and no closed form for it is accurate enough: 35 µm of copper lowers a 50 ohm stripline on 0.4 mm of dielectric by 17.5% (a thin strip of the same width would be 60.6 ohm) and a coplanar line with 0.15 mm gaps by 9 to 10%. The solver is finite elements on quadratic triangles, with perfect conductors of finite thickness and lossless dielectric layers. The exact formula for a strip of no thickness (Cohn) and the conformal-mapping formula for thin coplanar conductors are printed beside it.

**How far to trust it.** `tests/test_tline.py` checks it against sources other than its own code:

| Check | Result |
|---|---|
| Solver against Cohn's exact stripline result (a thin strip at w/b = 0.561 has Z0 = 30π/√er exactly; other widths from the exact formula) | within 0.2% |
| Solver, mesh twice as fine, or a box twice as large | changes Z0 by 0.003% and 0.014% |
| Microstrip formula against Pozar's formulas (no thickness) | within 0.5% |
| Microstrip formula against the solver, copper 35 and 70 µm | 0.01 to 0.13% |
| Thick stripline against the IPC-2141 formula, in that formula's range | 1 to 2% |
| Wide thick strip against the parallel-plate value | below it by the fringing, 2.8% at w/b = 20 and 1.4% at 40 |
| Coplanar, thin conductors, against conformal mapping | 0.2% where the substrate is thicker than three gaps; 0.65% at 1.3 gaps; 1.7% at 0.7 gaps (the formula assumes a magnetic wall at the surface; the solver is converged) |
| Differential microstrip against the IPC-2141 differential formula | within 3% |

The thick-copper coplanar and pair results rest on the solver's treatment of thickness, which the microstrip and stripline checks above confirm; no independent published value for thick coplanar copper was available to check them against, so allow 2 to 3%.

**What it does not do.**

- Quasi-static and lossless: no dispersion, skin effect, dielectric loss or copper roughness. That is right for impedance up to the low GHz and says nothing about insertion loss or eye diagrams.
- One uniform dielectric: a stripline's prepreg and core are one average permittivity (weight by thickness), and solder mask over a microstrip, which lowers Z0 by about 1 to 3 ohm, is not modelled.
- A trace of rectangular section. Etching leaves it trapezoidal and wider at the bottom. Give the fab the target impedance, the layers and the reference planes, and let it adjust the width with its own solver; ±10% is a common tolerance on controlled impedance, and the fab's figure is the one to use.
- Nothing about vias, connectors, stubs, pads, a return path crossing a plane split, crosstalk to other traces or glass-weave skew. Broadside-coupled pairs, off-centre striplines and coplanar waveguide without a ground plane are not offered.
- Radio-frequency design: above a couple of GHz, or for S-parameters of a real layout, a 3-D full-wave solver is needed. [openEMS](https://github.com/thliebig/openEMS) with Antmicro's [gerber2ems](https://github.com/antmicro/gerber2ems) (Apache-2.0; Gerber files, a stack-up and port positions in, S-parameters and impedance out) is an open-source route. Device Forge does not install or run either, and has not tested them. For a radio, use a pre-certified module and its reference layout.

Sources of the formulas: E. Hammerstad and O. Jensen, “Accurate models for microstrip computer-aided design” (IEEE MTT-S Digest, 1980); S. B. Cohn, “Characteristic impedance of the shielded-strip transmission line” (IRE Trans. MTT-2, 1954); C. P. Wen, “Coplanar waveguide: a surface strip transmission line suitable for nonreciprocal gyromagnetic device applications” (IEEE Trans. MTT-17, 1969). The cross-check formulas are Pozar's *Microwave Engineering* and IPC-2141.
