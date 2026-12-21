"""Runs inside KiCad's own Python (its `pcbnew` module). `forge.py kicad-check` calls it; you do not need to.

    python3 kicad_pcbnew.py board.kicad_pcb filled.kicad_pcb info.json FOOTPRINT_DIR|-

Refills every copper zone with KiCad's own filler and saves the filled copy, then writes json with the zones and, for each
footprint, its pads and the pads of the footprint of the same name in KiCad's library. `kicad-cli pcb drc` of KiCad 9 does
not refill zones, and a pour that is not filled leaves every ground pad looking unconnected.
"""
import json
import os
import sys

import pcbnew

MM = 1e-6   # nanometres to millimetres

SHAPE_NAMES = {}
for _constant, _name in (("PAD_SHAPE_CIRCLE", "circle"), ("PAD_SHAPE_RECT", "rect"), ("PAD_SHAPE_OVAL", "oval"),
                         ("PAD_SHAPE_TRAPEZOID", "trapezoid"), ("PAD_SHAPE_ROUNDRECT", "roundrect"),
                         ("PAD_SHAPE_CHAMFERED_RECT", "chamfered"), ("PAD_SHAPE_CUSTOM", "custom")):
    if hasattr(pcbnew, _constant):
        SHAPE_NAMES[getattr(pcbnew, _constant)] = _name


def pad_record(pad, footprint):
    position = pad.GetFPRelativePosition()
    width, height = pad.GetSizeX() * MM, pad.GetSizeY() * MM
    turned = round((pad.GetOrientationDegrees() - footprint.GetOrientationDegrees()) / 90.0) % 2   # quarter turns
    if turned:
        width, height = height, width
    return {"number": pad.GetNumber(), "x": round(position.x * MM, 4), "y": round(position.y * MM, 4),
            "w": round(width, 4), "h": round(height, 4), "shape": SHAPE_NAMES.get(pad.GetShape(), str(pad.GetShape())),
            "drill": round(max(pad.GetDrillSizeX(), pad.GetDrillSizeY()) * MM, 4), "type": str(pad.GetAttribute()),
            "layers": sorted(int(layer) for layer in pad.GetLayerSet().Seq())}


def main(source, filled, info_file, footprint_dir):
    board = pcbnew.LoadBoard(source)
    zones = list(board.Zones())
    if zones:
        pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(filled, board)
    info = {"zones": [], "footprints": []}
    for zone in zones:
        try:
            area = zone.GetFilledArea() * 1e-12
        except Exception:
            area = None
        info["zones"].append({"net": zone.GetNetname(), "layer": board.GetLayerName(zone.GetLayer()),
                              "filled": bool(zone.IsFilled()), "area_mm2": area})
    for footprint in board.GetFootprints():
        fpid = footprint.GetFPID()
        library, name = str(fpid.GetLibNickname()), str(fpid.GetLibItemName())
        copy = None
        if footprint_dir != "-" and library:
            copy = pcbnew.FootprintLoad(os.path.join(footprint_dir, library + ".pretty"), name)
        info["footprints"].append({"ref": footprint.GetReference(), "library": library, "name": name,
                                   "pads": [pad_record(p, footprint) for p in footprint.Pads()],
                                   "lib_pads": None if copy is None else [pad_record(p, copy) for p in copy.Pads()]})
    with open(info_file, "w", encoding="utf-8") as handle:
        json.dump(info, handle)


if __name__ == "__main__":
    try:
        main(*sys.argv[1:5])
    except Exception as error:   # the caller reads the message from the file
        with open(sys.argv[3], "w", encoding="utf-8") as handle:
            json.dump({"error": "%s: %s" % (type(error).__name__, error)}, handle)
        sys.exit(1)
