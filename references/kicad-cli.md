# What `kicad-check` relies on in KiCad's command line

`forge.py kicad-check` drives `kicad-cli pcb drc` and KiCad's Python module. This page records what was checked, where each fact comes from, and what was only observed. Re-check it when you move to a newer KiCad.

Sources

| Tag | Source |
| --- | --- |
| S1 | `kicad-cli pcb drc --help` of KiCad 9.0.8, the build the command was tested with (Ubuntu package `kicad 9.0.8+dfsg-1`) |
| S2 | KiCad 9.0 command-line manual, https://docs.kicad.org/9.0/en/cli/cli.html (states that it is based on KiCad 9.0.9) |
| S3 | `exit_codes.h`, https://docs.kicad.org/doxygen/exit__codes_8h_source.html |
| S4 | `command_pcb_drc.cpp`, https://docs.kicad.org/doxygen/command__pcb__drc_8cpp_source.html. This tree offers `--refill-zones` and `--save-board`, which the 9.0.8 binary does not, so it describes a newer version than 9.0.8 |
| S5 | Runs of the 9.0.8 tools on the sensor-node board (`examples/sensor_node/make_pcb.sh`). Repeat them with `python3 scripts/forge.py kicad-check <folder>` |

## The command

```
kicad-cli pcb drc [-o FILE] [--format json|report] [--units mm|in|mils] [--all-track-errors] [--schematic-parity]
                  [--severity-all | --severity-error --severity-warning --severity-exclusions]
                  [-D KEY=VALUE] [--exit-code-violations] INPUT.kicad_pcb
```
(S1, S2.) `kicad-check` runs it with `--format json --severity-all --units mm --all-track-errors`.

## Exit codes

- `CLI::EXIT_CODES`: 0 success, 1 bad arguments, 2 unknown error, 3 invalid input file, 4 output conflict, 5 rule-check violations, 6 jobs run failed, 7 unknown file format, 8 cancelled (S3).
- The manual says the exit code is 0 without violations and 5 with violations, only when `--exit-code-violations` is given (S2).
- Observed (S5): without the flag the exit code is 0 even with 35 findings. With the flag it is 5 even when every finding is a warning. The flag therefore cannot tell an error from a warning, and `kicad-check` does not use it: it reads the json report and counts severities itself. A non-zero exit without the flag means the run itself failed.

## Copper zones are not refilled

- The 9.0.8 help has no `--refill-zones` (S1); the development source has one (S4). The DRC uses whatever fill is stored in the file.
- Observed (S5): the exported board stores its ground zone as `(fill yes ...)` with no `filled_polygon`. KiCad then reported 12 missing connections, all on GND, and 11 `via_dangling` warnings. After `pcbnew.ZONE_FILLER(board).Fill(board.Zones())` and `pcbnew.SaveBoard(...)` in KiCad's own Python, both were 0.
- `scripts/tools/kicad_pcbnew.py` does that refill. A board that passes after it shows that KiCad's fill connects every ground pad and via.

## The json report

Not documented in S1 or S2. The report names a schema, `https://schemas.kicad.org/drc.v1.json`, but that site refuses automated fetching, so the structure below is what 9.0.8 wrote (S5).

- Top level: `$schema`, `coordinate_units`, `date`, `included_severities`, `kicad_version`, `source`, `violations`, `unconnected_items`, `schematic_parity`.
- Each entry of `violations` and `unconnected_items`: `type`, `severity` (`error` or `warning`; excluded items have another value), `description`, and `items`, each with `description`, `pos` (`x`, `y`) and `uuid`.
- Missing connections are listed apart from `violations`, with `type` `unconnected_items` and severity `error`.
- Types seen: `silk_overlap`, `silk_over_copper`, `silk_edge_clearance`, `via_dangling`, `lib_footprint_issues`, `lib_footprint_mismatch`, `unconnected_items`.

## Running it headless

- No display is needed. Both `kicad-cli` and `import pcbnew` ran as root inside a chroot with no X server (S5).
- The Ubuntu 24.04 archive offers only KiCad 7.0.11 (apt); the 26.04 archive offers 9.0.8. `scripts/tools/install_kicad.sh` therefore builds a chroot of the newer release (`kicad` and `kicad-footprints`, no recommended packages: the 3D models and symbols are several GB and not needed).

## Footprint libraries

- `kicad-cli` does not create the footprint library table. Without one, every footprint produced `lib_footprint_issues`: “The current configuration does not include the footprint library …” (S5).
- A copy of `/usr/share/kicad/template/fp-lib-table` placed next to the board fixes it; the libraries come from the `kicad-footprints` package (7 MB download, 157 MB installed) (S5).
- With the table in place KiCad reports `lib_footprint_mismatch`: “Footprint 'R_0603_1608Metric' does not match copy in library 'Resistor_SMD'”, for all 17 footprints of the sensor-node board, without saying what differs (S5).
- Comparing the pads with `pcbnew.FootprintLoad(library, name)` showed (S5): pad numbers, positions and drills identical to three decimals; the board uses `rect` where the library uses `roundrect`, and `oval` with equal sides where the library uses `circle`; the SOIC-8 and SOIC-14 pads are 1.975 mm long where KiCad's are 1.95 mm; the board's footprints carry no silkscreen, fab or courtyard drawings, which the library copies do. `compare_pads` in `scripts/forgelib/kicadcheck.py` treats the first two as the same copper and reports the rest.

## What this does not establish

KiCad's library is not the manufacturer's drawing. A match with it says the footprint agrees with the community's current pads for that package; the part's datasheet still decides the variant.
