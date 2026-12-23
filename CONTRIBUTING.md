# Contributing to device-forge

Everyone is welcome to contribute, and you do not need to ask first. Open an issue or send a pull request.

## Good first contributions

- **A bug report with a minimal failing case.** The command you ran, what you expected, what happened, and the output of `python3 scripts/forge.py doctor`.
- **A datasheet-verified example.** A small circuit whose pin tables you checked against the manufacturer's datasheet, with the datasheet cited.
- **A footprint.** Extend the bundled KiCad subset with `scripts/tools/build_kicad_subset.py`, or add a land pattern from a datasheet (format in `references/pcb.md`).
- **A machine pattern or norms data.** Numbers measured from a public open design: `forge.py learn fetch` and `learn study` (see `references/learning.md`).
- **A platform test.** Linux and Apple silicon have been exercised. Windows setup and browser printing are particularly useful areas to test.
- **Documentation.** Anything that confused you.

## Set up

```bash
git clone https://github.com/oppachan-art/device-forge
cd device-forge
python3 scripts/forge.py doctor --install
python3 tests/test_smoke.py          # fast checks
python3 scripts/forge.py selftest    # 52 checks, about a minute
```

Run `selftest` before you open a pull request that touches `scripts/forgelib/`. Run `python3 tests/test_smoke.py` for any change.

## Rules that matter here

1. **Be honest about numbers.** A result is *simulated*, *hand-calculated*, *datasheet* or *assumed*. Say which, and say what the model leaves out. A simulation is a model of the part, not the part.
2. **Never invent facts about real parts.** Pinouts, supply ranges, footprints and part numbers come from a datasheet, with a citation, or they are marked unverified.
3. **Do not copy other people's files.** Data from another open design goes in as measurements only, with the project name, licence and commit. Do not add their CAD, board files or code.
4. **Add a check with a new feature.** A new calculation or tool needs a test: a closed-form answer for a solver feature, a known-good and a known-bad case for a rule check. Put it in `tests/` or in `scripts/forgelib/selftest.py`.
5. **Keep `SKILL.md` lean.** It is read in full by the agent every time. Detail belongs in `references/`, linked from `SKILL.md` with a line saying when to read it.
6. **Update `CHANGELOG.md`** for any change a user can see. Bump `VERSION` for a release; the smoke test checks that the two agree.
7. **Keep generated files out.** No `__pycache__`, `dist/`, or output folders. `.gitignore` covers the usual ones.

## Licensing of contributions

By sending a contribution you agree that it is licensed under the licence of the folder it lands in:

- MIT for code, documentation and examples (see `LICENSE`).
- CC-BY-SA-4.0 with the KiCad libraries exception for `assets/footprints/`. Data in that folder must come from the KiCad libraries or be your own work released under the same terms, and `NOTICE.md` must stay up to date.

Do not submit anything you do not have the right to license this way.

## Pull requests

- Keep them small and about one thing.
- Say what you ran to check it, and paste the result.
- Write commit messages in the imperative mood ("Fix region normal parsing"), with a short first line.
- Commit under your own name and email.
- Whatever tools you use to write a change, you are responsible for what you submit: run it, check the numbers, cite the datasheet.

By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).
