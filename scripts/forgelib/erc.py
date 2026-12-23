"""Electrical rule check on a netlist (forgelib.netlist JSON). Implements the automatic part of the design-review
checklist in references/electronics.md. Findings are ERROR (fix before layout), WARN (justify or fix), INFO.

It checks the *structure* of the circuit and the numbers it was told (rail voltages, part supply ranges). It cannot know
a part's true pinout: pin tables must come from datasheets, and unverified parts are reported (E15).
"""
import re

from .calc import capacitance
from .netlist import pin_net_map

BIAS_PIN = re.compile(r"^(N?RESET|N?RST|EN|CHIP_PU|BOOT\d*|GPIO0|IO0|MCLR)$", re.I)
I2C_NET = re.compile(r"(^|_)(SDA|SCL)\d*$", re.I)


def run(nl):
    F = []

    def add(sev, code, msg, where=""):
        F.append({"severity": sev, "code": code, "where": where, "message": msg})

    parts, nets, rails, nc = nl["parts"], nl["nets"], nl.get("rails", {}), set(nl.get("nc", []))
    ground = {n for n, r in rails.items() if r.get("ground")}

    # E01/E02 structural integrity
    seen = {}
    for net, pins in nets.items():
        for pin in pins:
            ref, _, num = pin.partition(".")
            if ref not in parts or num not in parts[ref]["pins"]:
                add("ERROR", "E01", "net %s references %s which does not exist" % (net, pin), net)
                continue
            if pin in seen and seen[pin] != net:
                add("ERROR", "E02", "%s is on two nets: %s and %s (a short)" % (pin, seen[pin], net), pin)
            seen[pin] = net
    pn = pin_net_map(nl)

    def ptype(pin):
        ref, _, num = pin.partition(".")
        return parts[ref]["pins"][num]["type"] if ref in parts and num in parts[ref]["pins"] else "passive"

    def pkind(pin):
        return parts.get(pin.partition(".")[0], {}).get("kind", "")

    # E03 unconnected pins
    for ref, p in parts.items():
        for num, d in p["pins"].items():
            pin = "%s.%s" % (ref, num)
            if d["type"] == "nc" or pin in nc or pin in pn:
                continue
            add("ERROR" if d["type"] in ("in", "pwr_in", "gnd") else "WARN", "E03",
                "%s (%s, %s) is not connected and not marked no-connect" % (pin, d["name"], d["type"]), ref)

    # E04 dangling nets
    for net, pins in nets.items():
        if len(pins) == 1 and not net.upper().startswith(("TP", "NC")):
            add("WARN", "E04", "net %s has a single pin (%s): dangling" % (net, pins[0]), net)

    # E05-E07 drivers and supplies
    for net, pins in nets.items():
        types = [ptype(p) for p in pins]
        n_out, n_src = types.count("out"), types.count("pwr_out")
        if n_out > 1:
            add("ERROR", "E05", "net %s has %d push-pull outputs driving it (%s)" % (net, n_out, ", ".join(p for p in pins if ptype(p) == "out")), net)
        if n_src > 1:
            add("ERROR", "E05", "net %s has %d supply sources (%s): two supplies fighting" % (net, n_src, ", ".join(p for p in pins if ptype(p) == "pwr_out")), net)
        if n_out and n_src:
            add("ERROR", "E05", "net %s is driven by both an output and a supply pin" % net, net)
        ins = [p for p in pins if ptype(p) == "in"]
        if ins and not any(t in ("out", "io", "tri", "oc", "pwr_out", "passive") for t in types):
            add("ERROR", "E06", "input pin(s) %s on net %s have nothing driving them" % (", ".join(ins), net), net)
        if net not in ground:
            if "pwr_in" in types and not n_src:
                add("ERROR", "E07", "supply net %s powers %s but has no source: mark the battery/regulator/connector pin as pwr_out" % (
                    net, ", ".join(p for p in pins if ptype(p) == "pwr_in")), net)
            if ("pwr_in" in types or n_src) and net not in rails:
                add("WARN", "E07", "net %s is a supply but its voltage is not declared (circuit.rail), so ranges cannot be checked" % net, net)

    # E08 supply range of each part against the declared rail
    done = set()
    for net, pins in nets.items():
        r = rails.get(net)
        if not r or r.get("ground"):
            continue
        for pin in pins:
            ref = pin.partition(".")[0]
            sup = parts.get(ref, {}).get("supply")                  # a pin of a missing part is E01's finding
            if ptype(pin) == "pwr_in" and sup and (ref, net) not in done:
                done.add((ref, net))
                if r["vmax"] > sup[1] + 1e-9:
                    add("ERROR", "E08", "%s accepts %.2f-%.2f V but rail %s reaches %.2f V" % (ref, sup[0], sup[1], net, r["vmax"]), ref)
                if r["vmin"] < sup[0] - 1e-9:
                    add("ERROR", "E08", "%s needs at least %.2f V but rail %s drops to %.2f V" % (ref, sup[0], net, r["vmin"]), ref)

    # E09 ground pins
    for ref, p in parts.items():
        types = [d["type"] for d in p["pins"].values()]
        if "pwr_in" in types and "gnd" not in types and p.get("kind") != "conn":
            add("ERROR", "E09", "%s has supply pins but no ground pin" % ref, ref)
        for num, d in p["pins"].items():
            net = pn.get("%s.%s" % (ref, num))
            if d["type"] == "gnd" and net and ground and net not in ground:
                add("WARN", "E09", "%s.%s is a ground pin but sits on net %s, which is not declared ground" % (ref, num, net), ref)

    # E10 decoupling and bulk capacitance
    caps = []
    for ref, p in parts.items():
        if p.get("kind") == "cap":
            v = capacitance(p.get("value"))
            n1, n2 = pn.get(ref + ".1"), pn.get(ref + ".2")
            if v and n1 and n2:
                caps.append((ref, v, n1, n2))

    def caps_on(net, vmin=0.0, vmax=1e9):
        return [c for c in caps if vmin <= c[1] <= vmax and ((c[2] == net and c[3] in ground) or (c[3] == net and c[2] in ground))]
    for ref, p in parts.items():
        if p.get("kind") in ("cap", "res", "led", "diode", "conn"):
            continue
        per_net = {}
        for num, d in p["pins"].items():
            net = pn.get("%s.%s" % (ref, num))
            if d["type"] == "pwr_in" and net and net not in ground:
                per_net[net] = per_net.get(net, 0) + 1
        for net, k in per_net.items():
            have = len(caps_on(net, 0.0, 1.1e-6))
            if have < min(k, 3):
                add("WARN", "E10", "%s has %d supply pin(s) on %s but only %d decoupling capacitor(s) (<=1 uF) from that net to ground" % (ref, k, net, have), ref)
    for net, pins in nets.items():
        srcs = [p for p in pins if ptype(p) == "pwr_out"]
        if srcs and net not in ground and not caps_on(net, 2.2e-6):
            sev = "INFO" if all(pkind(p) == "conn" for p in srcs) else "WARN"
            add(sev, "E10", "rail %s has no bulk capacitor (>=2.2 uF) to ground" % net, net)

    # E11 LED series resistor
    for ref, p in parts.items():
        if p.get("kind") == "led":
            ok = False
            for num in p["pins"]:
                net = pn.get("%s.%s" % (ref, num))
                if net and any(pkind(q) == "res" for q in nets.get(net, [])):
                    ok = True
            if not ok:
                add("WARN", "E11", "LED %s has no series resistor on either side" % ref, ref)

    # E12 I2C pull-ups
    for net, pins in nets.items():
        if I2C_NET.search(net):
            pulls = 0
            for pin in pins:
                if pkind(pin) == "res":
                    ref = pin.partition(".")[0]
                    other = pn.get(ref + (".2" if pin.endswith(".1") else ".1"))
                    if other and other not in ground and rails.get(other, {}).get("vmax", 0) > 0:
                        pulls += 1
            if pulls == 0:
                add("WARN", "E12", "I2C line %s has no pull-up resistor to a positive rail" % net, net)
            elif pulls > 1:
                add("INFO", "E12", "I2C line %s has %d pull-ups: the effective value is their parallel combination (check it against calc i2c)" % (net, pulls), net)

    # E13 reset / boot pins
    for ref, p in parts.items():
        for num, d in p["pins"].items():
            if BIAS_PIN.match(d["name"]) and d["type"] in ("in", "io"):
                net = pn.get("%s.%s" % (ref, num))
                if net:
                    others = [q for q in nets[net] if q != "%s.%s" % (ref, num)]
                    if not any(pkind(q) == "res" or ptype(q) in ("pwr_out", "out", "gnd") for q in others):
                        add("WARN", "E13", "%s.%s (%s) may float at power-up: add a pull-up/pull-down per its datasheet" % (ref, num, d["name"]), ref)

    # E14 / E15 completeness and honesty about unverified data
    for ref, p in parts.items():
        if not p.get("footprint"):
            add("ERROR", "E14", "%s has no footprint" % ref, ref)
        if not p.get("value"):
            add("WARN", "E14", "%s has no value" % ref, ref)
    # Diodes are included on purpose: a flyback diode fitted backwards shorts the supply through the switch it protects.
    unver = [r for r, p in parts.items() if not p.get("verified") and p.get("kind") not in ("res", "cap", "led", "conn")]
    if unver:
        add("WARN", "E15", "pinout/polarity/footprint not verified against a datasheet for: %s. Check each before ordering boards." % ", ".join(sorted(unver)), "")

    # E16 external connectors and test points
    prot = [r for r, p in parts.items() if p.get("kind") in ("esd", "tvs", "fuse")]
    for ref, p in parts.items():
        if p.get("external"):
            mynets = {pn.get("%s.%s" % (ref, n)) for n in p["pins"]} - {None}
            if not any(any(q.partition(".")[0] in prot for q in nets[n]) for n in mynets):
                add("INFO", "E16", "external connector %s has no ESD/TVS/fuse part on its nets (is that deliberate?)" % ref, ref)
    if not any(p.get("kind") == "tp" for p in parts.values()) and not any(n.upper().startswith("TP") for n in nets):
        add("INFO", "E17", "no test points: add pads/headers for the main rails and a serial port", "")

    order = {"ERROR": 0, "WARN": 1, "INFO": 2}
    F.sort(key=lambda f: (order[f["severity"]], f["code"]))
    return F


def format_findings(F):
    if not F:
        return "ERC: no findings"
    out = ["%-5s %s %s" % (f["severity"], f["code"], f["message"]) for f in F]
    n = {s: sum(1 for f in F if f["severity"] == s) for s in ("ERROR", "WARN", "INFO")}
    out.append("ERC summary: %d error(s), %d warning(s), %d info" % (n["ERROR"], n["WARN"], n["INFO"]))
    return "\n".join(out)
