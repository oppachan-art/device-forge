# Third-party notices

## KiCad footprint data (included)

`assets/footprints/kicad_subset.json` contains pad data taken from the official KiCad footprint library, licensed under CC-BY-SA 4.0 with the KiCad libraries exception. Source, changes made and what the licence means for you are in [assets/footprints/NOTICE.md](assets/footprints/NOTICE.md); the licence statement is in [assets/footprints/KICAD-LIBRARIES-LICENSE.md](assets/footprints/KICAD-LIBRARIES-LICENSE.md). If you redistribute this repository or the packaged skill, keep that folder together and keep the data under CC-BY-SA 4.0. Boards you design with the data, and the files generated from them, are covered by the exception.

## Measurements of open-hardware projects (numbers only)

`assets/norms/open_hardware_norms.json` and `references/open-hardware-norms.md` hold numbers measured on files published by fourteen open-hardware projects, with each project's name, licence and commit. No files or code from those projects are included. The list is in `references/open-hardware-norms.md`.

## CalculiX (external program, not included)

`nonlinear` and `impact` simulation cases are solved by CalculiX (GPL-2.0-or-later, https://www.calculix.de), which is found on the PATH (or in `DEVICE_FORGE_CCX`) and run as a separate program. Nothing of CalculiX is part of this repository or linked into it; Device Forge only writes its input files and reads its output. Install it from your system's package manager (`apt-get install calculix-ccx`) and keep its licence terms if you redistribute it.

## Software installed on demand (not included)

`forge.py doctor --install` installs Python packages (for example CadQuery, scikit-fem, a TetGen wrapper, shapely, trimesh) and may fetch the ngspice simulator. They are not part of this repository and keep their own licences. Some of them, such as the TetGen mesher, carry copyleft or restrictive terms: check each licence before redistributing a bundled environment or using the toolchain commercially.
