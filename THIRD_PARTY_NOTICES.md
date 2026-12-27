# Third-party notices

## KiCad footprint data (included)

`assets/footprints/kicad_subset.json` contains pad data taken from the official KiCad footprint library, licensed under CC-BY-SA 4.0 with the KiCad libraries exception. Source, changes made and what the licence means for you are in [assets/footprints/NOTICE.md](assets/footprints/NOTICE.md); the licence statement is in [assets/footprints/KICAD-LIBRARIES-LICENSE.md](assets/footprints/KICAD-LIBRARIES-LICENSE.md). If you redistribute this repository or the packaged skill, keep that folder together and keep the data under CC-BY-SA 4.0. Boards you design with the data, and the files generated from them, are covered by the exception.

## Measurements of open-hardware projects (numbers only)

`assets/norms/open_hardware_norms.json` and `references/open-hardware-norms.md` hold numbers measured on files published by fourteen open-hardware projects, with each project's name, licence and commit. No files or code from those projects are included. The list is in `references/open-hardware-norms.md`.

## Water and air properties (numbers only)

The property tables in `scripts/forgelib/fluid.py` were computed with CoolProp 8.1.0 (MIT License, https://github.com/CoolProp/CoolProp), which uses the IAPWS-95 formulation for water and Lemmon and co-workers' equations for air. No CoolProp code is included, and it is not needed to run Device Forge.

## CalculiX (external program, not included)

`nonlinear` and `impact` simulation cases are solved by CalculiX (GPL-2.0-or-later, https://www.calculix.de), which is found on the PATH (or in `DEVICE_FORGE_CCX`) and run as a separate program. Nothing of CalculiX is part of this repository or linked into it; Device Forge only writes its input files and reads its output. Install it from your system's package manager (`apt-get install calculix-ccx`) and keep its licence terms if you redistribute it.

## KiCad (external program, not included)

`forge.py kicad-check` runs `kicad-cli` and KiCad's Python module (GPL-3.0-or-later, https://www.kicad.org) as separate programs, from the PATH or from a private chroot that `scripts/tools/install_kicad.sh` builds from the Ubuntu archive. Nothing of KiCad is part of this repository or linked into it; Device Forge copies a board file in, reads KiCad's json report out, and reads pad data of KiCad's footprint library to compare it with the board. The footprint library is CC-BY-SA 4.0 with the KiCad libraries exception and is installed with KiCad, not shipped here. Keep KiCad's licence terms if you redistribute it.

## OpenFOAM (external program, not included)

`forge.py flow` runs OpenFOAM's `blockMesh`, `surfaceFeatureExtract`, `snappyHexMesh`, `checkMesh` and `simpleFoam` (GPL-3.0-or-later, https://www.openfoam.com) as separate programs. Nothing of OpenFOAM is part of this repository or linked into it; Device Forge writes a case folder and reads the mesh and field files back. Install it from your system's package manager (`apt-get install openfoam`) and keep its licence terms if you redistribute it. Device Forge is not approved or endorsed by OpenCFD Limited, producer and distributor of the OpenFOAM software via www.openfoam.com, and owner of the OPENFOAM and OpenCFD trade marks.

## Software installed on demand (not included)

`forge.py doctor --install` installs Python packages (for example CadQuery, scikit-fem, a TetGen wrapper, shapely, trimesh) and may fetch the ngspice simulator. They are not part of this repository and keep their own licences. Some of them, such as the TetGen mesher, carry copyleft or restrictive terms: check each licence before redistributing a bundled environment or using the toolchain commercially.
