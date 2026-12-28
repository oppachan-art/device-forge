"""Per-design limit warnings: say when THIS design touches something the toolchain does not check.

The README lists what Device Forge cannot do in general. This module turns that list into findings for one design,
so a report never reads as if an unchecked area had been checked. Every finding names the limit and what to do
about it. A finding means "not verified here", not "wrong".

Inputs are all optional: an evaluation result (result.json), a netlist, and free text (the brief or notes).
"""
import re
import textwrap

HIGH_VOLTAGE = 50.0        # V: above this, creepage and clearance rules are outside the PCB checks
HIGH_SPEED_NET = re.compile(r"(^|_)(USB|D\+|D-|DP|DM|HDMI|ETH|MDI|LVDS|PCIE|SATA|MIPI|SDIO|RGMII|CLK|XTAL|ANT|RF)", re.I)
RADIO_PART = re.compile(r"(ESP32|ESP8266|NRF\d|CC\d{4}|SX12\d\d|RFM\d+|LORA|WIFI|BLUETOOTH|BLE|ANTENNA|GPS|NEO-?M\d)", re.I)
MAINS_NET = re.compile(r"(MAINS|\bAC_?(L|N|IN)\b|\bLINE\b|110V|120V|230V|240V)", re.I)
SAFETY_WORDS = {
    "mains power": r"\bmains\b|\b(110|120|230|240) ?v(ac)?\b|wall power|ac adapter",
    "a medical use": r"\bmedical\b|\bimplant|\bpatient|\bsurgical|\bclinical",
    "a vehicle": r"\bautomotive\b|\bvehicle|\bcar\b|\bbrake|\be-?bike|\bscooter",
    "an aircraft or drone": r"\baircraft\b|\baerospace\b|\bdrone|\buav\b|\bflight|\bairframe",
    "lifting or carrying people": r"\bhoist\b|\bclimbing\b|\bharness\b|\bload-?bearing for people\b|\bcarry (a )?person|\bseat\b",
    "a large lithium pack": r"\b\d+s\d*p?\b.*\b(lipo|li-?ion)\b|\bbattery pack\b|\b\d{2,}\s?ah\b",
}
REPEATING_LOAD = re.compile(r"\bfatigue\b|\bcycl(e|es|ed|ic|ing)\b|\brepeated(ly)?\b|\bvibrat\w*|\boscillat\w*|\bflex(es|ed|ing)?\b"
                            r"|\bhinge|\b\d[\d,.]*\s?(times|openings|operations)\b", re.I)
PLASTICS = ("PLA", "PETG", "ABS", "ASA", "PA", "PC", "POM", "PP", "Resin")


def _f(sev, code, limit, msg):
    return {"severity": sev, "code": code, "limit": limit, "message": msg}


def electrical(nl):
    out = []
    rails = nl.get("rails", {})
    top = max((r.get("vmax") or 0.0 for r in rails.values()), default=0.0)
    for name, r in rails.items():
        v = r.get("vmax") or 0.0
        if v > HIGH_VOLTAGE:
            out.append(_f("LIMIT", "L01", "board layout",
                          "rail %s reaches %.4g V (above %g V): creepage and clearance are not checked by the PCB tools. "
                          "Use the fabricator's high-voltage rules and a qualified review." % (name, v, HIGH_VOLTAGE)))
    nets = list(nl.get("nets", {}))
    mains = [n for n in nets if MAINS_NET.search(n)]
    if mains or top > 100:
        out.append(_f("LIMIT", "L02", "safety-critical work",
                      "the netlist looks mains-connected (%s): mains designs need safety standards, creepage review and "
                      "certified testing. This toolchain does not provide them." % ", ".join(mains[:4] or ["rail above 100 V"])))
    fast = [n for n in nets if HIGH_SPEED_NET.search(n)]
    if fast:
        out.append(_f("LIMIT", "L03", "board layout",
                      "high-speed or radio-style nets present (%s): differential pairs, length matching and controlled impedance "
                      "are not routed or checked. `forge.py calc microstrip` (also stripline, coplanar, diff-microstrip and "
                      "diff-stripline) gives the trace width for the fab's stack-up; then use a reference design, or lay out by hand."
                      % ", ".join(fast[:5])))
    radio = [r for r, p in nl.get("parts", {}).items()
             if RADIO_PART.search("%s %s %s" % (p.get("value", ""), p.get("mpn", ""), p.get("name", "")))]
    if radio:
        out.append(_f("LIMIT", "L04", "board layout",
                      "radio part(s) %s: RF layout and antenna keep-out are not checked. Use a pre-certified module and its "
                      "reference layout." % ", ".join(radio[:4])))
    if any(("bat" in n.lower()) for n in rails) and top >= 8.4:
        out.append(_f("LIMIT", "L05", "safety-critical work",
                      "a battery rail reaches %.4g V (a multi-cell lithium pack): protection, balancing and fire safety need "
                      "qualified review." % top))
    pk = sorted({p.get("footprint") for p in nl.get("parts", {}).values() if p.get("footprint")})
    if pk:
        out.append(_f("NOTE", "L06", "footprints",
                      "%d package(s) used: %s. Footprints come from standard dimensions or a 2020 KiCad snapshot: tick each "
                      "against its datasheet land pattern, then open the board in KiCad and run the fabricator's check."
                      % (len(pk), ", ".join(pk))))
    out.append(_f("NOTE", "L07", "board layout", "two copper layers only, top-side parts only."))
    return out


def mechanical(res):
    out = []
    m = res.get("metrics", {})
    cases = res.get("cases", {})
    kinds = {c.get("type") for c in cases.values()}
    vol, area = m.get("cad.volume_mm3"), m.get("cad.area_mm2")
    ext = sorted(m.get("cad.bbox_" + a, 0.0) for a in "xyz")
    diag = sum(e * e for e in ext) ** 0.5
    if vol and area:
        t = 2.0 * vol / area                         # mean wall thickness of a plate-like part
        if t < 3.0 and diag > 60:
            out.append(_f("LIMIT", "L10", "thin walls",
                          "estimated mean wall thickness %.1f mm on a %.0f mm part: the tetrahedral mesh may not resolve the "
                          "wall. Re-run with --h-scale 0.7 and compare, or use a symmetric slice (build_sim)." % (t, diag)))
    if "static" in kinds and "buckling" not in kinds and ext and ext[0] > 0 and ext[2] / ext[0] > 8:
        out.append(_f("LIMIT", "L11", "buckling",
                      "slender shape (longest side %.0f mm, shortest %.1f mm) with no buckling case: if any part of it is in "
                      "compression, add a `buckling` case and compare with Euler's formula." % (ext[2], ext[0])))
    for name, c in cases.items():
        mat = (c.get("material") or {}).get("name") or ""
        loads = (c.get("conditions") or {}).get("loads", []) if c.get("type") == "static" else []
        for ld in loads:
            g = ld.get("accel_g") if isinstance(ld, dict) else None
            if g and max(abs(x) for x in g) >= 5:
                out.append(_f("LIMIT", "L12", "impact",
                              "case %s applies %.3g g as a static load: an impact is not a static load. It is a screening check "
                              "at best. For the force, deceleration and stress of a real fall add a case with "
                              "{\"type\": \"impact\", \"drop_height_mm\": ...} and a rigid \"contact\" plane, then test the "
                              "prototype with a real drop." % (name, max(abs(x) for x in g))))
        if c.get("type") == "static" and mat.startswith(PLASTICS):
            out.append(_f("LIMIT", "L13", "creep and fatigue",
                          "case %s loads a plastic (%s): sustained load creeps and repeated load fatigues, neither is simulated "
                          "and no reliable fatigue data exists for printed parts (`forge.py fatigue` refuses plastics). "
                          "Test the part." % (name, mat)))
    if "static" in kinds:
        out.append(_f("NOTE", "L14", "contact and plasticity",
                      "static cases are linear: no contact, no plastic deformation. Peak stress above yield means the real part "
                      "deforms and the numbers are no longer valid there; use a {\"type\": \"nonlinear\"} case for yielding, "
                      "large deflection or a rigid contact plane."))
    if kinds & {"thermal"}:
        out.append(_f("NOTE", "L15", "fluid flow",
                      "thermal cases use the convection coefficient you gave, not a flow simulation: `forge.py calc convection` "
                      "estimates it, and `forge.py flow` (pressure drop and flow split through a channel) does not carry heat."))
    for name, c in cases.items():
        if c.get("type") == "static":
            sf = (c.get("metrics") or {}).get("sf_p99")
            if sf is not None and sf < 1.0:
                out.append(_f("LIMIT", "L16", "yielding",
                              "case %s: more than 1%% of the part is stressed past yield (yield / 99th percentile stress = %.2f). "
                              "The linear result is not valid there. Re-run it as a nonlinear case with plasticity to see the "
                              "plastic strain and whether the part still carries the load." % (name, sf)))
    nl = {n: c for n, c in cases.items() if c.get("type") == "nonlinear"}
    im = {n: c for n, c in cases.items() if c.get("type") == "impact"}
    if nl:
        msg = ("nonlinear case(s) %s are solved by CalculiX on a tetrahedral mesh: contact is frictionless and only against rigid "
               "planes (no part-to-part contact, no friction, no bolt preload), metals follow J2 plasticity with the hardening you "
               "give, and nothing fractures or creeps." % ", ".join(nl))
        if any(c.get("plastic") for c in nl.values()):
            msg += (" A limit load found by non-convergence on a tetrahedral mesh runs 10 to 15% above beam theory (the "
                    "unsafe side): check the part at 1.5 times the design load instead of treating the limit load as a margin.")
        out.append(_f("NOTE", "L17", "nonlinear analysis", msg))
    if im:
        out.append(_f("NOTE", "L18", "impact",
                      "impact case(s) %s drop the part onto a rigid, frictionless plane: no strain rate effect on the material, no "
                      "fracture, no soft floor or padding unless you model it. The peak force is averaged over a few time steps "
                      "(the raw value rings at first contact) and the stress envelope is sampled at the saved instants, so "
                      "read both to about 10%%. Real drops scatter with orientation and floor: test the prototype."
                      % ", ".join(im)))
    return out


def from_text(text):
    out = []
    low = (text or "").lower()
    for what, pat in SAFETY_WORDS.items():
        if re.search(pat, low):
            out.append(_f("LIMIT", "L20", "safety-critical work",
                          "the brief or notes mention %s: that needs qualified review, the applicable standards and physical validation. "
                          "Device Forge output is a starting design, not a sign-off." % what))
    if REPEATING_LOAD.search(low):
        out.append(_f("NOTE", "L21", "fatigue",
                      "the brief mentions a repeating load. A static simulation does not show fatigue: take the largest and "
                      "smallest stress of one cycle from a probe and run `forge.py fatigue` (metals only; plastics need a test "
                      "of the part), and count the cycles the device will really see. For a load that varies, give a "
                      "stress history or block spectrum (`--history`, `--blocks`): rainflow counting and Miner's rule, "
                      "which scatter by a factor of 2 to 10."))
    return out


def scan(result=None, netlist=None, text=""):
    """Findings for one design, limits before notes, each (code, message) once."""
    found = []
    if netlist:
        found += electrical(netlist)
    if result:
        found += mechanical(result)
    found += from_text(text)
    rank = {"LIMIT": 0, "NOTE": 1}
    seen, out = set(), []
    for f in sorted(found, key=lambda f: (rank.get(f["severity"], 2), f["code"])):
        key = (f["code"], f["message"])
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def format_findings(found):
    if not found:
        return "No limits found for the inputs given."
    lines = []
    for f in found:
        lines.append("%-5s %s  %s" % (f["severity"], f["code"], f["limit"]))
        lines += textwrap.wrap(f["message"], width=104, initial_indent="      ", subsequent_indent="      ")
    n_limit = sum(1 for f in found if f["severity"] == "LIMIT")
    n_note = len(found) - n_limit
    lines.append("")
    lines.append("%d limit%s, %d note%s. A limit means \"not verified by this toolchain\", not \"wrong\"."
                 % (n_limit, "" if n_limit == 1 else "s", n_note, "" if n_note == 1 else "s"))
    return "\n".join(lines)


def main(argv=None):
    import argparse
    import json
    ap = argparse.ArgumentParser(prog="forge.py limits", description=__doc__.split("\n\n")[0],
                                 epilog="Exit status: 0 no limits, 1 at least one limit, 2 an input could not be read.")
    ap.add_argument("--result", help="result.json written by `forge.py eval --out`")
    ap.add_argument("--netlist", help="netlist.json of the electronics")
    ap.add_argument("--text", help="the brief or notes, as text")
    ap.add_argument("--text-file", help="a text or markdown file holding the brief")
    ap.add_argument("--json", action="store_true", help="print the findings as json")
    args = ap.parse_args(argv)
    if not (args.result or args.netlist or args.text or args.text_file):
        print("give at least one of --result, --netlist, --text or --text-file (see --help)")
        return 2
    try:
        result = netlist = None
        text = args.text or ""
        if args.result:
            with open(args.result, encoding="utf-8") as fh:
                result = json.load(fh)
        if args.netlist:
            with open(args.netlist, encoding="utf-8") as fh:
                netlist = json.load(fh)
        if args.text_file:
            with open(args.text_file, encoding="utf-8") as fh:
                text += "\n" + fh.read()
    except (OSError, ValueError) as error:
        print("error: %s" % error)
        return 2
    found = scan(result=result, netlist=netlist, text=text)
    print(json.dumps(found, indent=2) if args.json else format_findings(found))
    return 1 if any(f["severity"] == "LIMIT" for f in found) else 0
