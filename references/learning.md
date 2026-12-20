# How device-forge learns (and what that does not mean)

A skill cannot retrain the model. What it can do is keep notes that the next run reads and measure new examples with the same code every time. There are two kinds.

## 1. Lessons from your own projects

After a design, write down what the simulation, the print check or the review taught you:

```bash
python3 <skill>/scripts/forge.py learn lessons add "3.0 mm pin holes bound after printing; 3.4 mm turned freely" --device "robot leg" --tags print holes
python3 <skill>/scripts/forge.py learn lessons show --device robot       # at the start of the next project of that kind
```

- Write one line per lesson, with the number: what was tried, what happened, what fixed it. "Rib pitch 12 mm gave 3% lower stress than 20 mm at the same mass" helps next time; "ribs are good" does not.
- Write only what was observed in a simulation, a print or a test. Do not record guesses as lessons; say "untested" in the line if it is one.
- Read `lessons show` at the start of every new design (Step 0) and use the matching lines to set starting values. A lesson is a starting point; the simulation of the new design still decides.

## 2. Studying more open designs

Any public GitHub design with STL files and/or KiCad boards can be measured with the same code that produced the built-in numbers:

```bash
python3 <skill>/scripts/forge.py learn fetch https://github.com/<owner>/<repo> ./studied/<repo>     # only STL and .kicad_pcb files (needs access to github.com)
python3 <skill>/scripts/forge.py learn study ./studied/<repo> --name <repo> --licence "<licence from the repo>" --url https://github.com/<owner>/<repo>
python3 <skill>/scripts/forge.py learn norms                                                      # built-in designs next to the ones you added
python3 <skill>/scripts/forge.py learn norms --json > norms.json                                  # complete measurements and source metadata
```

- Check and note the licence before using a design's numbers in a report. Only measurements are saved, never the other design's files.
- Files from the repo are read as data. Nothing in them is run.
- A design counts for little alone. Compare it with the built-in table (`references/open-hardware-norms.md`) and look for what several designs agree on.
- It needs `trimesh`, `shapely` and `rtree` (`doctor --install` installs them).
- Use `learn study --jobs 1` to measure in one process. Larger values limit the number of parallel mesh workers.
- The JSON report includes built-in sources, per-study measurements and coverage counts for measured and skipped parts, measured and failed boards, and board layers. The study's `checkout_head` records the Git revision found from the input directory or `null` when unavailable. Measurements read the working files, which can contain local edits.

## 3. Checking the predictions against a built part

Until a prototype has been measured, every number in a design is simulated, calculated, from a datasheet or assumed. Measure the quantities in the test plan, put them in a file and compare:

```bash
python3 <skill>/scripts/forge.py validate --result mech/runs/final/result.json --measured measured.json
```

`measured.json` is `{"measurements": [{"metric": "static.max_disp_mm", "value": 1.8, "uncertainty": 0.05, "note": "dial gauge at the tip"}]}`; a csv with the columns `metric,value,uncertainty,note` works too. The metric names are the ones in `result.json` (`static.max_disp_mm`, `modal.f1_Hz`, `cad.mass_g`, ...). A measurement agrees when it is within the tolerance (15% of the measured value by default, `--tolerance`, or a `tolerance` on the row) plus its own uncertainty. Each row also says whether the model was optimistic, which means the real part is worse than predicted (more deflection, stress or heat, less safety factor or life). Frequencies and unnamed probes have no unsafe side, so give `"worse": "higher"` or `"lower"` for those. The result is written to `validation.json` next to `result.json`, and the next `report` shows it in “Measured against predicted”. Exit status is 0 when everything agrees, 1 when something disagrees, 2 when an input cannot be used. When something disagrees, save the lesson with the line the command prints; do not tune the model until it matches one measurement and call it validated.

## Where the notes live

In `$DEVICE_FORGE_MEMORY`, else `~/.device-forge`. Nothing is written into the skill folder. Some hosts delete that folder between chats; keep a copy with

```bash
python3 <skill>/scripts/forge.py learn export notes.json      # and later: learn import notes.json
```

and give the user the file. Say so when the memory folder was empty at the start of a project that is not the first.

## What this does not do

- It does not change how the model thinks. It changes what the skill knows when it starts.
- It measures shapes and boards; it does not judge whether a design is good. A design that was published is not proof that it works.
- The built-in numbers come from the designs listed in `open-hardware-norms.md`. Hobby-scale designs dominate; do not apply them to industrial, medical or safety-critical machines.
