"""Power budget: average and peak current per rail, regulator margin, battery life.

Input JSON (see examples/sensor_node/power.json):
{
 "ambient_C": 25,
 "battery": {"net": "VBAT", "capacity_mAh": 1000, "v_min": 3.0, "v_nom": 3.7, "v_max": 4.2, "derate": 0.8},
 "regulators": [{"name": "U2", "kind": "ldo"|"buck"|"boost", "vin_net": "VBAT", "net": "3V3", "vout": 3.3,
                 "iq_uA": 1.6, "imax_mA": 250, "dropout_mV": 250, "theta_ja": 250, "efficiency": 0.9}],
 "loads": [{"name": "MCU", "net": "3V3", "states": {"active": {"mA": 3, "duty": 0.02}, "sleep": {"uA": 1, "duty": 0.98}}}]
}
Duty of a load's states may sum to less than 1 (the remainder draws nothing). Peak = every load at its highest state at once.
"""
import json


def _i_ma(st):
    return float(st.get("mA", 0.0)) + float(st.get("uA", 0.0)) / 1000.0


def run(cfg):
    loads, regs, bat = cfg.get("loads", []), cfg.get("regulators", []), cfg["battery"]
    tamb = float(cfg.get("ambient_C", 25))
    out = {"warnings": [], "loads": [], "regulators": [], "nets": {}}
    for ld in loads:
        duty = sum(float(s.get("duty", 0)) for s in ld["states"].values())
        if duty > 1.0001:
            raise ValueError("load %s: state duties sum to %.3f (> 1)" % (ld["name"], duty))
        ld["_avg"] = sum(_i_ma(s) * float(s.get("duty", 0)) for s in ld["states"].values())
        ld["_peak"] = max(_i_ma(s) for s in ld["states"].values())
    by_vout = {r["net"]: r for r in regs}
    for what, name, net in [("load", l["name"], l["net"]) for l in loads] + [("regulator", r["name"], r["vin_net"]) for r in regs]:
        path = [net]
        while path[-1] != bat["net"]:
            if path[-1] not in by_vout:
                raise ValueError("%s %s: net %s is fed by neither the battery (%s) nor a regulator" % (what, name, path[-1], bat["net"]))
            path.append(by_vout[path[-1]]["vin_net"])
            if path[-1] in path[:-1]:
                raise ValueError("%s %s: the regulators feed each other in a loop (%s)" % (what, name, " <- ".join(path)))

    def vin_of(net, which):
        if net == bat["net"]:
            return {"min": bat["v_min"], "nom": bat["v_nom"], "max": bat["v_max"]}[which]
        return by_vout[net]["vout"]

    def net_current(net, mode, which="nom"):
        """Current (mA) the net must supply: its loads plus the input current of regulators it feeds."""
        total = sum(l["_avg" if mode == "avg" else "_peak"] for l in loads if l["net"] == net)
        for r in regs:
            if r["vin_net"] == net:
                iout = net_current(r["net"], mode, which)
                iq = float(r.get("iq_uA", 0)) / 1000.0
                if r["kind"] == "ldo":
                    total += iout + iq
                else:
                    eff = float(r.get("efficiency", 0.85))
                    total += (r["vout"] * iout / eff) / vin_of(net, which) + iq
        return total

    for r in regs:
        iavg, ipk = net_current(r["net"], "avg"), net_current(r["net"], "peak")
        info = {"name": r["name"], "net": r["net"], "kind": r["kind"], "I_out_avg_mA": iavg, "I_out_peak_mA": ipk}
        imax = float(r.get("imax_mA", 0))
        if imax:
            info["peak_vs_rating_pct"] = ipk / imax * 100
            if ipk > imax / 1.3:
                out["warnings"].append("%s: peak load %.1f mA is above 77%% of its %.0f mA rating (keep 30%% headroom)" % (r["name"], ipk, imax))
        if r["kind"] == "ldo":
            vmax, vmin = vin_of(r["vin_net"], "max"), vin_of(r["vin_net"], "min")
            p = ((vmax - r["vout"]) * ipk + vmax * float(r.get("iq_uA", 0)) / 1000.0)
            info["P_peak_mW_at_vin_max"] = p
            th = float(r.get("theta_ja", 0))
            if th:
                info["Tj_peak_C"] = tamb + p / 1000.0 * th
                if info["Tj_peak_C"] > 110:
                    out["warnings"].append("%s: junction temperature %.0f C at peak (limit ~125 C); use a buck regulator or more copper" % (r["name"], info["Tj_peak_C"]))
            if r.get("dropout_mV") is not None and vmin - r["vout"] < float(r["dropout_mV"]) / 1000.0:
                out["warnings"].append(
                    "%s: below an input of %.2f V it can no longer hold %.2f V (dropout %.0f mV at peak current); the battery goes down to %.2f V, "
                    "so the %s rail sags to about %.2f V. Check every load still works there, or pick a lower output voltage / a boost-buck." % (
                        r["name"], r["vout"] + float(r["dropout_mV"]) / 1000.0, r["vout"], float(r["dropout_mV"]), vmin, r["net"],
                        max(0.0, vmin - float(r["dropout_mV"]) / 1000.0)))
        out["regulators"].append(info)
    i_avg, i_pk = net_current(bat["net"], "avg"), net_current(bat["net"], "peak", "min")
    der = float(bat.get("derate", 0.8))
    sd = float(bat.get("self_discharge_pct_per_month", 2.5))
    i_sd = bat["capacity_mAh"] * sd / 100.0 / (30 * 24)          # self-discharge as an equivalent current
    life_ideal = bat["capacity_mAh"] * der / i_avg if i_avg > 0 else float("inf")
    life = bat["capacity_mAh"] * der / (i_avg + i_sd) if (i_avg + i_sd) > 0 else float("inf")
    out["battery"] = {"I_avg_mA": i_avg, "I_peak_mA": i_pk, "capacity_mAh": bat["capacity_mAh"], "derate": der,
                      "self_discharge_pct_per_month": sd, "I_self_discharge_mA": i_sd,
                      "life_hours_ignoring_self_discharge": life_ideal, "life_hours": life, "life_days": life / 24.0}
    contrib = []
    for ld in loads:
        scale = 1.0
        net = ld["net"]
        # propagate this load's average current back to the battery
        cur = ld["_avg"]
        while net != bat["net"]:
            r = by_vout[net]
            iq = 0.0
            cur = cur if r["kind"] == "ldo" else (r["vout"] * cur / float(r.get("efficiency", 0.85))) / vin_of(r["vin_net"], "nom")
            net = r["vin_net"]
        contrib.append({"load": ld["name"], "net": ld["net"], "I_avg_mA": ld["_avg"], "battery_share_pct": cur / i_avg * 100 if i_avg else 0.0})
    out["loads"] = sorted(contrib, key=lambda c: -c["battery_share_pct"])
    lost = sum(c["battery_share_pct"] for c in out["loads"])
    out["regulator_overhead_pct"] = max(0.0, 100.0 - lost)
    return out


def format_report(res):
    L = []
    b = res["battery"]
    L.append("battery: device average %.4f mA, peak %.1f mA (self-discharge adds %.4f mA equivalent at %.1f%%/month)" % (
        b["I_avg_mA"], b["I_peak_mA"], b["I_self_discharge_mA"], b["self_discharge_pct_per_month"]))
    L.append("battery life: %.0f days (%.1f years) from %.0f mAh at %.0f%% usable; %.1f years if self-discharge is ignored" % (
        b["life_days"], b["life_days"] / 365.0, b["capacity_mAh"], b["derate"] * 100, b["life_hours_ignoring_self_discharge"] / 8760.0))
    for r in res["regulators"]:
        s = "regulator %s (%s -> %s): out avg %.4f mA, peak %.1f mA" % (r["name"], r["kind"], r["net"], r["I_out_avg_mA"], r["I_out_peak_mA"])
        if "P_peak_mW_at_vin_max" in r:
            s += ", dissipation at peak %.0f mW" % r["P_peak_mW_at_vin_max"]
        if "Tj_peak_C" in r:
            s += ", Tj %.0f C" % r["Tj_peak_C"]
        L.append(s)
    L.append("who uses the battery (average):")
    for c in res["loads"]:
        L.append("   %-18s %-6s %9.4f mA  %5.1f%%" % (c["load"], c["net"], c["I_avg_mA"], c["battery_share_pct"]))
    L.append("   regulator quiescent/losses: %.1f%%" % res["regulator_overhead_pct"])
    for w in res["warnings"]:
        L.append("WARNING: " + w)
    return "\n".join(L)


def load(path):
    with open(path) as f:
        return json.load(f)
