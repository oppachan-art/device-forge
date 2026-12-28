# Device Forge

Describe a part in Codex or Claude Code and get a 3D model, a simulation of how it behaves, and a report you can share. If your design includes electronics, the report can also show the wiring and circuit simulation results.

**Try this prompt after installing the skill**

> Use Device Forge to design an aluminium arm that clamps to a workbench and holds a sensor. The sensor pushes down with 10 N of force, 72 mm from the clamp. I want the tip to move less than 0.10 mm. Give me the 3D model and show me how to test it.

[Set up the chat skill](#install) · [Run the example from a terminal](#build-your-first-report) · [Get setup help](#setup-help) · [Engineering limits](#what-it-cannot-do)

![Sensor-arm report with a rotatable two-hole arm, its dimensions and mass, and links to download the CAD files](docs/sensor-arm-review.png)

**What the result tells you.** In the worked example, the simulation predicts that the tip moves **0.081 mm** under the assumed 10 N load, within the **0.10 mm** target. The report explains how the clamp was modelled and how to check that prediction on a real arm. [Read the example’s assumptions and checks](examples/sensor_arm/notes.md).

## Install

You need **Python 3.11 or newer** and an internet connection for the first setup. Run `python3 --version` in a terminal to check. If your system calls Python 3.11+ `python`, use that name in the commands below.

On GitHub, choose **Code → Download ZIP**, extract it and open a terminal in the folder containing `SKILL.md`. If you already use Git, the following commands get you to the same place.

```sh
git clone https://github.com/oppachan-art/device-forge.git
cd device-forge
```

### Use it in chat

If you want to use the command line only, [start the example](#build-your-first-report). For chat, build the installer once from the project folder.

```sh
python3 scripts/tools/build_installer.py --out dist/device-forge-install.pyz
```

**For Codex**, install the skill with this command.

```sh
python3 dist/device-forge-install.pyz
```

**For Claude Code**, choose its skills folder as the destination.

```sh
python3 dist/device-forge-install.pyz --dest ~/.claude/skills
```

When the installer prints `Installed Device Forge in …`, open a new chat and paste the prompt above. In Codex you can also invoke the skill by typing `$device-forge`. Review the proposed dimensions and loads, then ask it to complete the design. Open the HTML report it returns to rotate the model, or use the PDF to review the drawings and results on paper.

For a host that imports `.skill` files, run `python3 scripts/tools/package_skill.py` and import `dist/device-forge.skill`.

## Build your first report

The [sensor-arm example](examples/sensor_arm/) includes the arm and a small filter for its electrical signal. To reproduce the report without a chat app, get the project files from [Install](#install), then run the three steps in order from that folder. Use a Bash-compatible terminal, such as Terminal on macOS or Git Bash on Windows. The first step sets up the engineering tools automatically.

**1. Build the arm and simulate the load.** This writes the CAD files, solver results and plots.

```sh
python3 scripts/setup_runtime.py eval examples/sensor_arm/design.py \
    --render --out forge_out/sensor-arm
```

**2. Check the circuit and simulate the filter.** The first command checks which pins are connected, using a file called a *netlist*. The second uses ngspice to simulate the filter. Look for `f3db` near **159.15 Hz**, the frequency where the filter’s output falls to about 71% of its low-frequency amplitude.

```sh
python3 scripts/setup_runtime.py erc examples/sensor_arm/netlist.json
python3 scripts/setup_runtime.py spice assets/spice/rc_lowpass.cir \
    --json forge_out/sensor-arm/filter.json
```

**3. Combine the results and notes.**

```sh
python3 scripts/setup_runtime.py report forge_out/sensor-arm \
    --title "Sensor arm & input filter" \
    --notes examples/sensor_arm/notes.md \
    --netlist examples/sensor_arm/netlist.json \
    --spice forge_out/sensor-arm/filter.json \
    --out forge_out/sensor-arm/review
```

**Open `forge_out/sensor-arm/review/report.html` in your browser.** It works offline. Rotate the arm, switch to the stress view, or select a circuit connection to highlight all the pins that share it.

| File inside `forge_out/sensor-arm/` | What to do with it |
| --- | --- |
| `review/report.pdf` | Share or print the drawings, schematic, simulation results and research notes. |
| `part.step` | Open the solid model in a CAD editor. |
| `part.stl` | Open the surface mesh in a slicer or 3D viewer. |
| `result.json` | Inspect the numerical results, mesh details and warnings. |

## Use your own design

Start with the [design brief template](assets/spec_template.md) and the [parametric model template](assets/design_template.py). Point `eval` at your model and give each design its own output folder. Pass your research and hand checks to `report` with one `--notes` option per Markdown file. For a mechanical-only project, skip the circuit step and omit `--netlist` and `--spice`. [Report guide](references/report-delivery.md).

| If you want to… | Use | Example or guide |
| --- | --- | --- |
| Simulate a part, compare dimensions or check 3D-print fit | `eval`, `optimize`, `printcheck` | [Cantilever sizing example](examples/cantilever_sizing/) |
| Check that a metal part survives a load that repeats | `fatigue` | [Simulation guide](references/simulation-playbook.md) |
| Compare what you measured on a prototype with what was predicted | `validate` (also in every report) | [Learning guide](references/learning.md) |
| See which of the limits below your design touches | `limits` (also in every report) | [What it cannot do](#what-it-cannot-do) |
| Check wiring, calculate power or create a parts list | `erc`, `calc`, `spice`, `power`, `bom` | [Electronics guide](references/electronics.md) |
| Lay out a printed circuit board (PCB) and export fabrication files | `pcb`, `kicad-net` | [Sensor-node board](examples/sensor_node/) and [PCB guide](references/pcb.md) |
| Show a moving design in 3D and let people explore its numbers (fold sequence, calculators, vibration, flight) in one offline page | `site` | [Folding hinge example](examples/folding_hinge/) and [Interactive page guide](references/interactive-site.md) |
| Have KiCad itself check a generated board | `kicad-check` | [Board review guide](references/pcb.md) |
| Work out the trace width for a target impedance (microstrip, stripline, coplanar, differential pair) | `calc microstrip`, `calc stripline`, `calc coplanar`, `calc diff-microstrip`, `calc diff-stripline` | [Trace impedance](references/pcb.md) |
| Estimate the pressure drop in a pipe, a heat-transfer coefficient, or how warm a sealed box gets | `calc pipe`, `calc convection`, `calc enclosure` | [Simulation guide](references/simulation-playbook.md) |
| Get the pressure drop and flow split of a pipe, duct or manifold (needs OpenFOAM) | `flow` | [Simulation guide](references/simulation-playbook.md) |
| Study other designs or save lessons from a prototype | `learn` | [Learning guide](references/learning.md) |

For a quick check with Python alone, run `python3 scripts/forge.py calc rc r=1k c=1u`. It prints the formula for the example filter and its calculated cutoff of about 159.15 Hz. To see the available options for a command, append `--help`, as in `python3 scripts/forge.py report --help`.

## Setup help

- **Python can’t open a script.** Run the commands from the extracted or cloned `device-forge` folder. You should see `SKILL.md`, `scripts` and `examples` together there.
- **First run.** Setup needs an internet connection to download dependencies. It shares one runtime per Python minor version under `~/.forge/device-forge-runtime`. PDF export uses an installed Chrome, Chromium or Edge browser, or downloads a headless Chromium browser if needed.
- **A dependency is missing.** From the project folder, run `python3 scripts/setup_runtime.py --install doctor` to repair and check the runtime. The final `capabilities` line shows which tools are ready. Run `python3 scripts/setup_runtime.py selftest` for the engineering checks.
- **ngspice setup.** Automatic installation supports Linux on x86-64 and ARM64, macOS with Homebrew, and Windows with conda. You can also put ngspice on your executable search path. The CLI has been tested on Linux and the report workflow on Apple silicon. Windows setup still needs verification.
- **Optional programs.** CalculiX, KiCad and OpenFOAM are separate programs that setup does not install. `doctor` shows which were found. `flow` has been tested with the `openfoam` package of Ubuntu 24.04 on Linux.
- **Saved data.** Project outputs go to the folder you pass to `--out`. Saved lessons and design studies go in `~/.device-forge`. Set `DEVICE_FORGE_MEMORY` to choose a different location.

## What it cannot do

Run `python3 scripts/forge.py limits --result run/result.json --netlist elec/netlist.json --text brief.md` to see which of the points below your own design touches. Every report carries the same list in its “Limits of this design” section.

- **Mechanical simulation** covers linear static loading, steady heat transfer, vibration modes and linear buckling, and, with CalculiX installed, large deflection, plastic deformation, frictionless contact with rigid planes and drops onto a rigid floor. A separate fatigue check gives the endurance strength, Goodman safety factor and life of a metal part from the stress of one load cycle. Part-to-part contact, friction, rate-dependent materials, fracture, creep, fatigue of plastics and welds, heat carried by a flow, flow around objects and electromagnetics need another analysis or a physical test. With OpenFOAM installed, `flow` solves steady flow through a closed shape (pipe, duct, manifold) for its static pressure drop and how it splits: laminar results match theory closely, turbulent ones are within about 10%. For flow and heat, `calc pipe`, `convection` and `enclosure` give textbook-correlation estimates of pipe pressure drop, heat-transfer coefficients and the skin temperature of a sealed box; natural convection scatters by about 20%. Buckling is that of a perfect part, so apply a knock-down; limit loads on tetrahedral meshes run 10 to 15% above beam theory, and the peak force of an impact is an average over a few time steps: check these against a hand calculation. Thin walls can be under-resolved by the tetrahedral mesh. Check mesh warnings and compare results at a finer resolution. [Simulation guide](references/simulation-playbook.md).
- **Board layout** supports two copper layers and top-side components. High-speed signals, radio-frequency circuits and mains creepage need separate checks, and the router neither routes to an impedance nor matches lengths. `calc microstrip`, `stripline`, `coplanar`, `diff-microstrip` and `diff-stripline` give the trace width for a target impedance from formulas and a 2-D field solver (lossless and quasi-static: no loss, dispersion, vias or connectors), so lay controlled lines out by hand with that width and let the fab confirm it. Footprints come from standard dimensions or a 2020 KiCad snapshot. Verify them against the part datasheets and run the fabricator’s checks. Device Forge reads the exported board and Gerbers back with software libraries, and `kicad-check` has KiCad itself open the board, refill the ground pour, run its design-rule check and compare the footprint pads with its own library when KiCad 8 or newer is installed. [Board review guide](references/pcb.md).
- **Design evidence** distinguishes assumptions, calculations and simulations from measurements. A number counts as measured only after `forge.py validate` has compared it with a reading from a built part; until then every figure is simulated, calculated, from a datasheet or assumed. The built-in reference values come from fourteen hobby and research projects. Safety-critical work, including mains power, medical devices, vehicles, aircraft, equipment that lifts people and large lithium battery packs, needs qualified review and physical validation. [Source designs and measurements](references/open-hardware-norms.md).

## Contributing and licensing

Bug reports, verified examples and platform test results are welcome. [Contribution guide](CONTRIBUTING.md) · [Code of conduct](CODE_OF_CONDUCT.md) · [Changelog](CHANGELOG.md).

Version 0.6.1. Code, documentation and examples use the [MIT licence](LICENSE). Bundled KiCad footprint data uses CC BY-SA 4.0 with the KiCad libraries exception. [Footprint notice](assets/footprints/NOTICE.md) · [Third-party licences](THIRD_PARTY_NOTICES.md).
