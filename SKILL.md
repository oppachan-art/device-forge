---
name: device-forge
description: Design, simulate, and refine physical hardware from a brief. Use for mechanical parts, enclosures, mechanisms, electronics, and PCBs that need parametric CAD, engineering checks, schematics, or a build package with interactive HTML and PDF reports.
---

# Device Forge

Start with the user's brief and share a draft spec using `assets/spec_template.md`. Mark assumptions and targets. Ask early about decisions that would invalidate the design. Resume from `forge_out/<device-slug>/PROGRESS.md` when present. After each stage update it with inputs, results, files, and the next step.

## Design

Run `python3 <skill>/scripts/setup_runtime.py doctor`. Use the same launcher for subsequent commands, including `selftest` on a new or changed runtime. It provisions the shared toolchain automatically.

Follow `references/design-workflow.md` for requirements, concept selection, parametric CAD, iteration, electronics, and PCB layout. Read the relevant sections for the requested device.

- Use `references/simulation-playbook.md` for materials, loads, constraints, convergence, and hand checks. Label numbers as measured, simulated, hand-calculated, datasheet, or assumed. Stop iterating when targets have margin, the last two rounds improved less than 2%, or six rounds are complete. Record remaining shortfalls.
- Use `references/mechanical-design.md` for geometry and print checks. The FEM tools cover linear static structural analysis, steady heat transfer, vibration modes and linear `buckling` (a perfect part, so apply a knock-down) on solid tetrahedra, plus `nonlinear` (large deflection, plasticity, rigid-plane contact) and `impact` (a drop onto a rigid floor) cases when CalculiX is installed, and `forge.py fatigue` for the endurance strength and life of a metal part under a repeating stress (plastics are refused: test the part). For thin walls check through-thickness resolution. `forge.py calc pipe|convection|enclosure` estimates pipe pressure drop, convection coefficients and the skin temperature of a sealed box from textbook correlations (natural convection about 20%). With OpenFOAM installed, `forge.py flow` solves steady flow through a closed shape for pressure drop and flow split (turbulent within about 10%; simulation playbook, section 2). For part-to-part contact, friction, fatigue of plastics or welds, heat carried by a flow, flow around objects, or electromagnetics document the applicable independent calculation, external analysis, or physical test.
- Use `references/electronics.md` and `references/pcb.md` for circuits and layout. Verify pinouts, ratings, and land patterns against manufacturer datasheets, and flag unverified parts before ordering. The router supports two layers and top-side placement. Treat high-speed, RF, and mains spacing as outside its checks; `forge.py calc microstrip|stripline|coplanar|diff-microstrip|diff-stripline` gives the trace width for a target impedance (quasi-static, no loss or vias), and the fab's own solver has the last word. Library footprints use a 2020 KiCad snapshot. Run `python3 <skill>/scripts/forge.py kicad-check <pcb folder>` when KiCad 8 or newer is installed. Document actual KiCad, ERC, DRC, and fab checks performed.
- Use `references/machine-patterns.md` and `references/open-hardware-norms.md` for starting values from fourteen hobby and research projects. Record physical validation and qualified review needed for safety-critical designs, including mains, medical, automotive, aerospace, lifting people, and large lithium packs. A print check estimates wall thickness. CNC fabrication needs toleranced drawings.

## Deliver

For every completed design provide the actual STEP and STL, a self-contained monochrome HTML review, and a matching PDF. For electronics-led projects, model the board and documented component envelopes. Identify assumed dimensions. Include dimensioned mechanical views and the actual pin-level electrical schematic when electronics are present. For mechanical-only designs state that there is no circuit.

Follow `references/report-delivery.md` to build and verify both reports. Include the brief, verdict against each target, assumptions, concept choice, all research with sources, iteration history, solver evidence and hand checks. Include applicable electrical and PCB results, remaining risks and a physical test plan. Use the built-in report layout. Accompany both reports with the design source, CAD, plots, BOM, netlist, PCB output, and iteration history as applicable. The report lists the limits this design touches (`python3 <skill>/scripts/forge.py limits --result <run>/result.json --netlist <netlist> --text <brief>` prints them); answer each in the risks section instead of editing it out. Call a number measured only after `python3 <skill>/scripts/forge.py validate --result <run>/result.json --measured <file>` has compared it with a reading from a built part. Identify the three most consequential uncertainties.

When the design moves (a fold, hinge, lid or slide) or the user wants to explore its numbers, also build an interactive page with `python3 <skill>/scripts/forge.py site` from a `site.json`: animated joints, calculators, a Campbell diagram, a flight lab, the build kit and the report in one offline file. Read `references/interactive-site.md` first.

Use `references/learning.md` to save observations backed by simulations, print checks, or tests. Where local memory is temporary, export the lessons for the user.
