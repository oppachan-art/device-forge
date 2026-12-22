# Changelog

All notable changes are listed here, newest first. The version is in `VERSION`.

## Unreleased

- Add trace-impedance calculators to `forge.py calc`: `microstrip`, `stripline`, `coplanar` (over a ground plane), `diff-microstrip` and `diff-stripline`. Give a width to get the impedance, effective permittivity and delay, or an impedance to get the width; lengths accept `mm`, `um`, `mil` and `in`. Microstrip uses the Hammerstad and Jensen formulas with a field-solver check beside it; the others use a new 2-D finite-element solver (`scripts/forgelib/tline2d.py`) that includes the copper thickness, which lowers a 50 ohm stripline by 17%. Checked against Cohn's exact stripline result (0.2%), Pozar's and the IPC-2141 formulas, the parallel-plate limit, and mesh and box convergence (under 0.02%). Quasi-static and lossless: no loss, dispersion, vias or connectors. `selftest` runs two of the checks, and the high-speed limit (L03) now names the calculators.
- Add `forge.py kicad-check`, which has KiCad itself check a generated board: it refills the copper pour with KiCad's own filler (KiCad 9's command line does not), runs `kicad-cli pcb drc`, shows the built-in DRC beside it, and compares every footprint's pads with the copy in KiCad's library (a plain “does not match” from KiCad becomes a list of what differs). KiCad 8 or newer is found on the PATH or in a private chroot built by `scripts/tools/install_kicad.sh`; without KiCad the command says how to install it. Exit status is 0 when KiCad finds no error, 1 when it finds one, 2 when the check cannot run. `doctor` reports whether KiCad is available.
- Add `forge.py validate`, which compares numbers measured on a built prototype (a json or csv file) with the predictions in `result.json`. Each row shows predicted, measured, the error against the measurement and whether the model was on the unsafe side; a measurement agrees when it is within the tolerance (15% by default) plus its own uncertainty. It writes `validation.json`, every report gets a “Measured against predicted” section (or says that nothing was measured), and it prints the `learn lessons add` line for a disagreement. Exit status is 0 when everything agrees, 1 when something disagrees, 2 when an input cannot be used.
- Add `forge.py limits`, which lists the limits of the toolchain that one design touches (high voltage or mains, radio and high-speed nets, thin walls, slender parts without a buckling case, impact modelled as a static load, yielding, plastics under load, safety-critical words in the brief, repeating loads). `eval` names the limits it finds, and every report gets a “Limits of this design” section. Exit status is 0 without limits, 1 with at least one, 2 when an input cannot be read.
- Add a `buckling` simulation case (linear eigenvalue buckling: load factors, critical load and the first mode shape) and a `forge.py fatigue` command (endurance strength with Marin factors, modified-Goodman safety factor, finite life from the S-N line, yield check; plastics are refused). Buckling matches Euler's cantilever formula within 0.5% on two columns, and the fatigue check is tested against hand calculations of the textbook formulas. `selftest` runs both.
- Add `nonlinear` and `impact` simulation cases, solved by CalculiX when it is installed: large deflection, J2 plasticity, frictionless contact with rigid planes, and drops onto a rigid floor with the force-time curve, peak deceleration and rebound. Checked against closed-form answers (elastica, a bar pulled past yield with hardening, a rigid platen, the wave solution of a bar hitting a wall, Hertz contact). `doctor` reports CalculiX and `selftest` runs two exact checks.
- Ship offline HTML and printable PDF design reports with interactive geometry, net-label schematics, simulation evidence, and research. Reports use a monochrome layout, indexed simulation surfaces, and a lightweight static print view. The compact installer provisions a reusable runtime.
- Add a runnable sensor-arm and filter example with the CAD source, netlist, hand checks and commands to reproduce both reports.
- Show static model views when the interactive renderer is unavailable. Expose full subcommand help before toolchain installation and explain missing calculator parameters at the command line.

- Large finite-element meshes assemble volume matrices in bounded chunks, and the solver checks its degree-of-freedom ceiling before allocating the full basis.
- `eval --tet-limit` and `optimize`'s `budget.tet_limit` reject oversized meshes before FEM assembly. Evaluation results report automatic mesh targets that exceed their budgets, and the optimiser respects its search evaluation budget.
- PCB design-rule checks use spatial indexes and per-layer lookups on larger boards.
- `learn study` supports worker spawning on macOS and records the measured checkout's commit. `learn norms --json` provides an untruncated report with corpus coverage and provenance.
- `doctor` allows more time for CadQuery's first import and reports import timeouts without interrupting its other checks.

## 0.6.1 - 2026-12-07

First public release of the repository. Versions before this were developed privately.

### What the release contains

- A skill (`SKILL.md`) and a command-line toolchain (`scripts/forge.py`) with these commands: `doctor`, `selftest`, `eval`, `optimize`, `printcheck`, `calc`, `erc`, `bom`, `power`, `spice`, `kicad-net`, `pcb` and `learn`.
- A built-in self-test of 41 checks that compares the CAD, meshing and solver chain with closed-form answers, and exercises the SPICE, PCB, KiCad export and print-check tools.
- 150 KiCad footprints as pad data (CC-BY-SA-4.0 with the KiCad libraries exception, notice included).
- Norms and machine patterns measured from fourteen open-hardware projects (numbers only).
- Three worked examples: a bracket, a cantilever sizing run, and a sensor node with a routed PCB.

### Fixed

- `eval` failed on `examples/bracket/design.py` with `could not convert string to float: '+z'`. A region `normal` now accepts an axis shorthand (`"+z"`, `"-x"`) as well as a vector, and anything else is rejected with a message that says what is accepted.
- `doctor` no longer assumes a certificate bundle at a fixed path; it uses `SSL_CERT_FILE` or `REQUESTS_CA_BUNDLE` when one is set.

### Changed

- The bracket example's docstring explains why `eval` warns that its thin walls may be under-resolved.
- Wording in the reference notes was made neutral.
