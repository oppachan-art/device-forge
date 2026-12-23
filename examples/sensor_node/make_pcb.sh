#!/bin/sh
# Lays out the sensor node board from netlist.json: 40 x 30 mm, four M2.5 mounting holes, J1 (battery lead) pinned at the left edge.
# Takes about 4 s. Writes Gerbers (+ zip), drills, pick-and-place, fab readme, PNG previews and a .kicad_pcb to ./pcb/
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
python3 "$HERE/../../scripts/setup_runtime.py" pcb auto "$HERE/netlist.json" --size 40x30 \
    --hole 3,3,2.7 --hole 37,3,2.7 --hole 3,27,2.7 --hole 37,27,2.7 \
    --lock J1=4,20,0 --out "${1:-$HERE/pcb}"
