# Interactive project page (`forge.py site`)

Read this when a design moves (a fold, a hinge, a lid, a slide) or when the user wants to explore its numbers rather than read them. The page is an addition to the HTML and PDF reports, not a replacement.

```bash
python3 <skill>/scripts/setup_runtime.py site --config site.json --check          # validate only
python3 <skill>/scripts/setup_runtime.py site --config site.json --out delivery/site.html
```

One HTML file with everything inside: the meshes, the WebGL 2 viewer, figures, downloads and the report text. It opens offline and makes no network request. Without WebGL 2 the sequence readouts, widgets and report still work. A worked example is `examples/folding_hinge/`. From the repository folder:

```bash
python3 scripts/setup_runtime.py eval examples/folding_hinge/arm.py --render --max-tets 11000 --out forge_out/folding-hinge/arm
python3 scripts/setup_runtime.py eval examples/folding_hinge/clevis.py --render --h-scale 1.5 --out forge_out/folding-hinge/clevis
python3 scripts/setup_runtime.py site --config examples/folding_hinge/site.json --out forge_out/folding-hinge/site.html
```

## What the page has

| Section | From the config | What the reader does |
|---|---|---|
| 3-D model | `parts`, `joints`, `sequence`, `readouts`, `hud`, `traces`, `inspect`, `stats` | Plays the motion, scrubs it, orbits, inspects a part, turns on see-through |
| Calculator | widget `calculator` | Moves sliders and sees outputs, bars against allowables and a verdict |
| Campbell diagram | widget `campbell` | Changes speed, mass or size and sees where the mode meets the excitation orders |
| Flight lab | widget `flight` | Flies a planar multirotor in wind, kicks it, asks for speed or height |
| Free section | widget `html` | Anything else you write |
| Build kit | `kit` | Reads the BOM, downloads embedded files, follows the test steps |
| Report | `report` | Reads the Markdown notes and figures with a contents list, prints |

## Format

Paths are relative to the config file. Units follow the design (mm, degrees). Every `expr`, `value`, `limit`, `when` and `{...}` in a text is a JavaScript expression run in the page with `Math`: a config is code, so only build configs you wrote or reviewed.

```json
{
  "title": "Folding Drone Arm", "brand": "Folding Arm", "rev": "Rev A", "lede": "One sentence.",
  "view": "orbit",
  "parts": [
    {"name": "clevis", "stl": "runs/clevis/part.stl", "color": "dark"},
    {"name": "arm", "stl": "runs/arm/part.stl", "joint": "fold"},
    {"name": "pin", "cyl": {"r": 1.25, "h": 7.6, "from_base": true}, "at": [7.5, 0, 3], "joint": "lock", "color": "steel"},
    {"name": "battery", "box": [75, 35, 30], "at": [0, 0, 35], "color": "battery", "opacity": 0.6},
    {"name": "arm FL", "stl": "runs/arm/part.stl", "transform": {"rotate_deg": [0, 0, 45], "scale": [1, -1, 1], "translate": [67, 42, 10]}, "joint": "FL"}
  ],
  "joints": [
    {"id": "fold", "type": "revolute", "origin": [0, 0, 0], "axis": [0, 0, 1]},
    {"id": "lock", "type": "prismatic", "axis": [0, 0, 1]},
    {"id": "blade", "type": "revolute", "origin": [110, 0, 20], "axis": [0, 0, 1], "parent": "fold"}
  ],
  "sequence_ui": {"title": "Folding sequence", "play": "Fold", "back": "Unfold", "start_label": "Deployed", "start_desc": "..."},
  "sequence": [
    {"label": "Unlocking", "desc": "...", "set": {"lock": 3.6}, "duration": 1.2, "stop": "Unlocked"},
    {"label": "Swinging", "desc": "...", "set": {"fold": -90}, "duration": 3}
  ],
  "readouts": [{"label": "Fold angle", "expr": "-j.fold", "unit": "°", "digits": 1}],
  "hud": [{"label": "Angle", "expr": "-j.fold", "unit": "°"}],
  "traces": [{"joint": "fold", "point": [110, 0, 5.5]}],
  "inspect": [{"label": "Lock pin", "parts": ["pin"], "note": "2.5 mm SS304, safety factor 6.1 (hand-calculated)."}],
  "stats": [{"value": "117 Hz", "label": "first mode", "status": "warn"}]
}
```

**Parts.** Exactly one of `stl` (binary or ASCII, as `eval` writes it), `box` `[sx, sy, sz]` centred on `at`, or `cyl` `{r, r2?, h, axis: x|y|z, from_base?}`. `color` is a palette name (`metal dark steel accent black carbon board battery warn plastic`) or `#rrggbb`; `opacity` and `metal` (0 to 1) are optional. `transform` applies `scale` (a negative entry mirrors), then `rotate_deg` [x, y, z], then `translate`, then `at`. Draw parts in the world frame of the start pose; a part with `joint` moves with it.

**Joints.** `revolute` turns `value` degrees about `axis` through `origin`; `prismatic` slides `value` mm along `axis`. `init` is the start value (default 0). `parent` nests a joint (a prop blade on an arm): give its origin in start-pose world coordinates too. Keep the joint sign the same as the mechanism's: a clockwise fold seen from +z is negative about +z.

**Sequence.** Each step moves the joints in `set` from the previous pose to the new one over `duration` (seconds of playback, eased). `stop` adds a jump button at the end of the step; `done_label` and `done_desc` replace the step text when it has finished. Model the real order, including the steps that are easy to forget (stow the blades, pull the pin), so the reader sees the procedure and not only the motion.

**Readouts and HUD.** `expr` sees `j` (joint values) and `Math`. Use them for the quantities the motion changes: angle, lift, reach, clearance from a closed-form expression. Numbers that need CAD (a minimum clearance over the sweep) belong in `stats` or the report, with where they came from.

## Widgets

All widgets take `id`, `nav` (menu label), `eyebrow`, `title`, `lede`, `footnote`.

**calculator**
```json
{"type": "calculator", "title": "Will it hold?",
 "inputs": [{"id": "T", "label": "Torque", "min": 0, "max": 5000, "step": 10, "value": 750, "unit": "N·mm"},
            {"id": "n", "label": "Pins", "choices": [1, 2], "value": 1}],
 "outputs": [{"id": "F", "label": "Pin force", "expr": "v.T / 7.5 / v.n", "unit": "N", "digits": 0},
             {"id": "tau", "label": "Shear", "expr": "o.F / (Math.PI * 2.5 * 2.5 / 4)", "hidden": true}],
 "bars": [{"label": "Pin shear", "value": "o.tau", "limit": 124.1, "unit": "MPa", "warn_at": 0.5}],
 "verdict": [{"when": "o.tau > 124.1", "cls": "bad", "text": "Yields"},
             {"cls": "ok", "text": "Holds · {124.1 / o.tau} x", "detail": "Hand-calculated."}],
 "svg": "<svg ...>optional sketch</svg>", "caption": "Where the allowables come from."}
```
Outputs are evaluated in order and see `v` (inputs) and `o` (earlier outputs). A bar fills to `value / limit` and turns amber past `warn_at` and red past 1. The first verdict whose `when` is true is shown.

**campbell**: `inputs` and `outputs` as above, plus `mode_hz` (expression), `rpm_input` (input id, default `rpm`), `orders` (`[{"label", "n"}]`, `n` a number or expression), `reference_lines` (`[{"label", "hz"}]`), `rpm_max`, `target_ratio` (shaded band up to that multiple of once-per-rev), `mode_label`, `rpm_label`, `verdict`. Verdicts see `o.mode` and `o.ratio` (mode over once-per-rev). Say in the footnote where the stiffness and mass come from: the plot is only as good as they are, and a tap test decides.

**flight**: `mass_kg`, `arm_m` (motor to centre), `thrust_max_N` (per motor), optional `motors` (4), `inertia_kgm2` (default 0.35 m L^2), `drag_Ns_m` (0.3), `motor_tau_s` (0.04), `presets` (`[{"label", "wind", "gust", "mass_x", "thrust_x"}]`). A planar model in the roll plane: two lumped rotors, cascaded height and attitude control, first-order motor lag, linear drag and random gusts. The steady state is checked by `tests/test_site.py` (it hovers at the target with thrust equal to weight). It shows margins, not handling: write that in the footnote, with which parameters are estimated.

**html**: `html` is inserted as written.

## Kit and report

```json
"kit": {"title": "...", "lede": "...", "bom": [["Part", "Qty", "Spec"], ["Arm", "1", "Al 6061-T6"]],
        "downloads": [{"file": "runs/arm/part.step", "label": "Arm"}], "steps_title": "Bench tests",
        "steps": [["Weigh.", "Expect 26.9 g."], "A plain step"]},
"report": {"title": "...", "subtitle": "...", "callout": "**Status.** Markdown, one paragraph.",
           "notes": ["research.md", "design-report.md"], "figures": [["runs/arm/flight_stress.png", "Caption"]]},
"footer": "HTML allowed."
```
Downloads are embedded (25 MB in all at most). The report takes the same Markdown notes as `forge.py report`, so write them once; each `##` heading becomes a contents entry.

## Check before delivering

1. `--check` passes, then build and open the page. Play the sequence to the end and back.
2. Compare every stat tile, inspect note and widget default with the report. A widget is a formula: set its inputs to the report's case and confirm the output matches the hand calculation there.
3. Label numbers as in the reports: simulated, hand-calculated, datasheet, assumed. Say on the page when a widget is a screening model.
