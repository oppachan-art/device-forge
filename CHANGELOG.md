# Changelog

All notable changes are listed here, newest first. The version is in `VERSION`.

## Unreleased

- Add `forge.py site`, which builds one offline HTML page from a `site.json`: the parts (STL from `eval`, or boxes and cylinders) on revolute and prismatic joints that play a motion sequence step by step, with readouts, part inspection, a traced path and a see-through view in a WebGL 2 viewer that needs no library; calculators with sliders, bars against allowables and verdicts; a Campbell diagram; a planar multirotor flight lab; the build kit with embedded downloads; and the report notes with a contents list. `--check` validates the config and names every problem. `tests/test_site.py` checks the STL reader, the config checks and, in headless Chromium, that the page makes no network request, that a joint turns a point exactly like a rotation, that the calculator and Campbell outputs equal their formulas and that the flight model hovers at its target with thrust equal to weight. Worked example: `examples/folding_hinge/`. Format in `references/interactive-site.md`.
- Fix the PCB rule check for a ground pour that tracks cut into separate pieces: it treated the pieces as one and reported pins on different pieces as connected.
- Add `forge.py flow`, which meshes the space a fluid fills with OpenFOAM's snappyHexMesh and solves steady, incompressible flow with simpleFoam (laminar below Re 2300, k-omega SST above): static pressure drop, pressure on chosen cross-sections, each outlet's share, largest speed and a picture of a slice. Inlets and outlets are picked with the same region selectors as FEM loads. Checked against Hagen-Poiseuille (0.03% on the developed part of a laminar pipe), the Colebrook equation (within 8% across four meshes of a turbulent pipe) and a symmetric tee (50/50). OpenFOAM is optional and not installed by setup; `doctor` reports it and `selftest` runs one check.
- Fix first-time setup: `setup_runtime.py` stopped with “Toolchain verification failed” unless KiCad and CalculiX were installed, although both are optional. That also broke the chat installer.
- Refuse a static or buckling case whose supports leave the part free to move. It used to pass with a displacement of billions of millimetres and a healthy-looking safety factor. The message says how many of the six rigid-body motions are free.
- Fix vibration modes of a free part, which could include a false mode near 0 Hz, miss one of a pair and be several percent off. A partly held part now skips the motions its supports leave free. Checked against the torsion and stretching frequencies of a free bar.
- Fix the force-balance error of torques, couples and prescribed displacements, which was shown as hundreds or thousands of percent for a correct solution. It is now relative to the sum of all nodal loads.
- Static, modal and buckling cases run about 3 times faster (the sensor-arm case took 31 s and takes 10 s on the same two-core machine) with results that agree to nine digits. The stiffness matrix is assembled from six scalar matrices, and factorised as symmetric, which also stores 40% fewer entries.
- `forge.py calc` reads `1meg` as 1e6 (it was 0.001), `4k7`, `2R2` and `3V3`, and both micro signs. It refuses letters that are neither a prefix nor a unit, and inputs that have no physical answer: an LDO that steps up, a negative current, a derating of 80.
- The rule check and the placer read a capacitor's value when its rating follows (`10uF 25V X7R`). Such capacitors were ignored, which gave false decoupling warnings. A net that names a missing part is reported as E01 instead of ending the check with a traceback.
- Options with a typo stop instead of being ignored: `pcb --set` with an unknown rule, `--lock` or `--edge` with an unknown part, `--lock` with an angle that is not a multiple of 90, and `eval --only` with an unknown case. `eval --set` warns about a parameter the design does not have.
- `optimize` checks its configuration first. A constraint written `=<` was read as `>=` and reported as met; a misspelt variable or metric used up the budget or ended in a traceback.
- `power` names a net that nothing feeds and regulators that feed each other in a loop.
- `fatigue` refuses NaN and infinite stresses, which it reported as unlimited life. Materials refuse a Poisson ratio of 0.5 or more.
- The sensor-node board example runs after the documented setup: its script called a Python without the tools. A command that misses a package now points to `setup_runtime.py`.
- Missing files and bad arguments end in one line and exit status 2. Set `DEVICE_FORGE_DEBUG=1` to see the traceback.
- `python3 tests/test_report.py` runs its tests; it ended without running any.
- PDF reports print when Chrome runs as root, as in a container.
- Add flow and heat-transfer calculators to `forge.py calc`: `pipe` (pressure drop in a tube: 64/Re or Colebrook-White, plus fitting losses), `convection` (heat-transfer coefficient for vertical and horizontal surfaces, a flat plate or the inside of a tube, in air or water) and `enclosure` (skin temperature of a sealed box from natural convection and radiation). Properties come from tables computed with CoolProp 8.1; checked against CoolProp between the table rows, Hagen-Poiseuille, the Colebrook equation and the Moody chart, and hand calculations of the Churchill-Chu, McAdams, Pohlhausen, Gnielinski and Dittus-Boelter correlations. Natural convection scatters by about 20% and forced by about 10%. `selftest` runs two of the checks.
- Fix `forge.py calc` reading a unit written after a value as "milli": `capacity_mah=2000mAh` was read as 2 mAh and `avg_ma=10mA` as 0.01 mA. An argument that names its unit (`capacity_mah`, `d_mm`, `t_fluid_c` and so on) now takes a plain number, with or without that unit, and refuses any other suffix.
- Fix the rule of thumb in the simulation guide: a 100 x 60 x 30 mm box has about 0.022 m2 of surface, not 0.0192 m2.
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
