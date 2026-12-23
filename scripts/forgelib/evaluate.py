"""One evaluation = build CAD -> mesh -> run every simulation case -> flat metrics dict.

design.py contract (see assets/design_template.py):
    PARAMS    = {...}        baseline parameter values (mm)
    MATERIAL  = "Al6061-T6"  used for mass; each case may name its own material
    build(p)     -> cadquery Workplane / Assembly / Shape: ONE connected solid (the real part)
    build_sim(p) -> optional simplified or symmetric solid that is meshed instead of build(p)
    cases(p)     -> {"name": {"type": "static" | "thermal" | "modal" | "buckling" | "nonlinear" | "impact", ...}}   (optional)

Metric names are flat strings: cad.mass_g, cad.bbox_x, <case>.max_disp_mm, <case>.probe.<name>, ...
Keys of the returned dict that start with "_" hold live objects for rendering and are never serialised.
"""
import json
import math
import os
import re
import time
import traceback

from . import cad, fem, materials, meshing

CAD_KEYS = ("volume_mm3", "area_mm2", "bbox_x", "bbox_y", "bbox_z", "mass_g")


def _flatten(prefix, metrics, out):
    for k, v in metrics.items():
        if k in ("probes", "reactions"):
            label = "probe" if k == "probes" else "reaction"      # reactions: force on each named support, N
            for pk, pv in v.items():
                out["%s.%s.%s" % (prefix, label, pk)] = pv
        elif v is not None:
            out["%s.%s" % (prefix, k)] = v


def evaluate(design, params=None, out_dir=None, h_scale=1.0, keep_fields=False, export=True,
             max_tets=12000, only=None, tet_limit=None):
    """Return a dict: ok, params, metrics, cases, warnings, files, error, seconds (+ _render when keep_fields)."""
    t0 = time.time()
    res = {"ok": False, "params": {}, "metrics": {}, "cases": {}, "warnings": [], "files": {}, "error": None}
    try:
        meshing.validate_tet_count("max_tets", max_tets)
        if tet_limit is not None:
            meshing.validate_tet_count("tet_limit", tet_limit)
        h_scale = float(h_scale)
        if not math.isfinite(h_scale) or h_scale <= 0:
            raise ValueError("h_scale must be finite and positive")
        auto_budget = max(1, min(int(max_tets / max(h_scale, 0.3) ** 3), max(60000, max_tets)))
        mod = cad.load_design(design)
        defaults = cad.default_params(mod)
        p = {**defaults, **(params or {})}
        res["params"] = p
        unknown = sorted(set(params or {}) - set(defaults)) if defaults else []
        if unknown:
            res["warnings"].append("parameter(s) %s are not in PARAMS of this design, so they may change nothing; it has: %s"
                                   % (", ".join(unknown), ", ".join(defaults)))
        shape, nsol = cad.to_solid(mod.build(p))
        cases = mod.cases(p) if hasattr(mod, "cases") else {}
        if only:
            absent = sorted(set(only) - set(cases))
            if absent:
                raise ValueError("no case named %s; this design has: %s" % (", ".join(absent), ", ".join(cases) or "none"))
            cases = {k: v for k, v in cases.items() if k in only}
        mat_name = getattr(mod, "MATERIAL", None)
        if not mat_name and cases:
            mat_name = next(iter(cases.values())).get("material")
        base_mat = materials.resolve(mat_name) if mat_name else None
        info = cad.shape_info(shape, base_mat["density_kgm3"] if base_mat else None)
        if not info["valid"]:
            raise ValueError("CAD solid is invalid (self-intersecting or open). Simplify or reorder the last operation.")
        if nsol > 1:
            raise ValueError("CAD has %d disconnected solids; make them overlap/touch, or analyse them separately" % nsol)
        for k in CAD_KEYS:
            if k in info:
                res["metrics"]["cad." + k] = info[k]
        sim_shape, sim_info = shape, info
        if hasattr(mod, "build_sim"):
            sim_shape, n2 = cad.to_solid(mod.build_sim(p))
            if n2 > 1:
                raise ValueError("build_sim() produced %d disconnected solids" % n2)
            sim_info = cad.shape_info(sim_shape)
            res["warnings"].append("simulation uses build_sim() geometry; metrics named <case>.mass_g refer to that model, cad.mass_g to the full part")
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
            if export:
                res["files"].update(cad.export(shape, out_dir, "part"))
        diag = (sim_info["bbox_x"] ** 2 + sim_info["bbox_y"] ** 2 + sim_info["bbox_z"] ** 2) ** 0.5
        models, render = {}, {}
        for name, case in cases.items():
            cmat = materials.resolve(case.get("material", mat_name))
            mesh_cfg = case.get("mesh") or {}
            explicit = bool(mesh_cfg.get("h"))
            if explicit:
                h, status = float(mesh_cfg["h"]), "ok"
            else:
                h, status, _ = meshing.auto_h(sim_info["volume_mm3"], sim_info["area_mm2"], diag, max_tets)
            if status == "budget_limited":
                res["warnings"].append("%s: element size raised to %.2f mm to stay within ~%d elements; thin walls may be under-resolved" % (name, h, max_tets))
            elif status == "thin_wall_too_big":
                res["warnings"].append("%s: walls are too thin for the element budget even at one element across; results are unreliable. Use build_sim (symmetry/sub-model) or a thicker wall" % name)
            h *= h_scale
            budget = None if explicit else auto_budget
            backend = mesh_cfg.get("backend", "auto")
            key = (h, backend, budget)
            if key not in models:
                nodes, tets, minfo = meshing.mesh_shape(sim_shape, h, backend, max_tets=budget)
                if tet_limit is not None and minfo["n_tets"] > tet_limit:
                    raise meshing.MeshError(
                        f"{name}: mesh has {minfo['n_tets']} tetrahedra at h={minfo['h_mm']:.3g} mm, "
                        f"above the solve limit of {tet_limit}. Increase the mesh size or simplify build_sim()."
                    )
                models[key] = (fem.Model(nodes, tets, minfo["geom_tol"], minfo), minfo)
            model, minfo = models[key]
            if minfo.get("retries"):
                res["warnings"].append("%s: mesh coarsened %dx to fit the element budget (h=%.2f mm)" % (name, minfo["retries"], minfo["h_mm"]))
            if minfo.get("switched_from_tetgen"):
                res["warnings"].append("%s: %s" % (name, minfo["switched_from_tetgen"]))
            if budget is not None and minfo["n_tets"] > budget:
                res["warnings"].append(f"{name}: mesh has {minfo['n_tets']} tetrahedra after retries, above the target of {budget}")
            if minfo.get("min_quality", 1.0) < 0.01:
                res["warnings"].append("%s: very poor tetrahedra (min quality %.4f); results next to them are unreliable" % (name, minfo["min_quality"]))
            r = fem.run_case(model, case, cmat, keep_fields=keep_fields)
            _flatten(name, r["metrics"], res["metrics"])
            for w in r.get("warnings", []):
                res["warnings"].append("%s: %s" % (name, w))
            summary = {k: v for k, v in r.items() if k not in ("fields", "metrics")}
            summary["material"] = {k: cmat.get(k) for k in ("name", "E_GPa", "nu", "density_kgm3", "k_WmK")}
            summary["conditions"] = {k: case[k] for k in ("fixed", "loads", "contact", "drop_height_mm", "velocity_mm_s", "plasticity",
                                                          "convection", "fixed_T", "sources", "flux") if k in case}
            summary["mesh"] = {k: minfo[k] for k in ("backend", "h_mm", "n_tets", "min_quality", "p01_quality") if k in minfo}
            if budget is not None:
                summary["mesh"]["target_tets"] = budget
            if tet_limit is not None:
                summary["mesh"]["tet_limit"] = int(tet_limit)
            res["cases"][name] = {**summary, "metrics": r["metrics"]}
            if keep_fields:
                render[name] = {"model": model, "res": r}
        if keep_fields:
            res["_render"] = render
            res["_shape"] = shape
        res["ok"] = True
    except Exception as exc:  # noqa: BLE001 - reported to the caller, never swallowed silently
        res["error"] = "%s: %s" % (type(exc).__name__, exc)
        res["traceback"] = traceback.format_exc(limit=6)
    res["seconds"] = time.time() - t0
    if out_dir:
        write_result(res, out_dir)
    return res


def write_result(res, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    slim = {k: v for k, v in res.items() if not k.startswith("_")}
    with open(os.path.join(out_dir, "result.json"), "w") as f:
        json.dump(slim, f, indent=2, default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o))


def _nonlinear_line(tag, cm):
    parts = []
    if not cm.get("converged"):
        parts.append("STOPPED at load factor %.3g (no equilibrium beyond: collapse or unstable contact)" % cm.get("load_factor_reached", 0.0))
    parts.append("disp max %.3f mm | vM peak %.1f MPa, p99 %.1f MPa" % (cm["max_disp_mm"], cm["max_vm_MPa"], cm["vm_p99_MPa"]))
    if "max_peeq" in cm:
        parts.append("plastic strain max %.4f in %.1f%% of the volume" % (cm["max_peeq"], cm.get("plastic_volume_pct", 0.0)))
    elif cm.get("sf_p99"):
        parts.append("SF(p99) %.2f" % cm["sf_p99"])
    if cm.get("contact_force_N") is not None:
        parts.append("contact force %.1f N (overlap %.2g mm)" % (cm["contact_force_N"], cm.get("max_penetration_mm") or 0.0))
    for rk, rv in (cm.get("reactions") or {}).items():
        if not re.fullmatch(r"fixed\d+", rk):               # supports the user did not name are in the metrics only
            parts.append("reaction %s %.1f N" % (rk, rv))
    if "residual_disp_mm" in cm:
        parts.append("residual displacement after unloading %.4f mm" % cm["residual_disp_mm"])
    if "equilibrium_err_pct" in cm:
        parts.append("equilibrium err %.3f%%" % cm["equilibrium_err_pct"])
    return "%s  nonlinear: %s" % (tag, " | ".join(parts))


def _impact_line(tag, cm):
    parts = ["peak force %.0f N = %.0f g | contact %.3g ms | impulse %.3g N s | rebound (restitution) %.2f" % (
        cm["peak_contact_force_N"], cm.get("peak_decel_g") or 0.0, cm["contact_duration_s"] * 1e3, cm["impulse_Ns"],
        cm["restitution"] if cm.get("restitution") is not None else float("nan"))]
    parts.append("vM peak %.1f MPa, p99 %.1f MPa" % (cm["max_vm_MPa"], cm["vm_p99_MPa"]))
    if "max_peeq" in cm:
        parts.append("plastic strain max %.4f" % cm["max_peeq"])
    elif cm.get("sf_p99"):
        parts.append("SF(p99) %.2f" % cm["sf_p99"])
    return "%s  impact: %s" % (tag, " | ".join(parts))


def summarize(res):
    if not res["ok"]:
        return "EVALUATION FAILED: %s" % res["error"]
    lines = ["params: " + ", ".join("%s=%g" % (k, v) if isinstance(v, (int, float)) else "%s=%s" % (k, v)
                                     for k, v in res["params"].items())]
    m = res["metrics"]
    lines.append("geometry: mass %.2f g, volume %.0f mm3, bbox %.1f x %.1f x %.1f mm" % (
        m.get("cad.mass_g", float("nan")), m["cad.volume_mm3"], m["cad.bbox_x"], m["cad.bbox_y"], m["cad.bbox_z"]))
    for name, c in res["cases"].items():
        cm, mesh = c["metrics"], c.get("mesh", {})
        tag = "[%s] %d tets, h=%.2f mm, %.1fs" % (name, mesh.get("n_tets", 0), mesh.get("h_mm", 0), c.get("total_s", 0))
        if c["type"] == "static":
            sf = cm.get("sf_p99")
            lines.append("%s  disp max %.3f mm | vM peak %.1f MPa, p99 %.1f MPa | SF(p99) %s | equilibrium err %.3f%%" % (
                tag, cm["max_disp_mm"], cm["max_vm_MPa"], cm["vm_p99_MPa"], "%.2f" % sf if sf else "n/a", cm["equilibrium_err_pct"]))
            for pk, pv in cm.get("probes", {}).items():
                lines.append("    probe %-22s %.3f" % (pk, pv))
            for hs in c["hotspots"][:3]:
                lines.append("    hotspot %.1f MPa at (%.1f, %.1f, %.1f)" % (hs["value"], hs["x"], hs["y"], hs["z"]))
        elif c["type"] == "thermal":
            lines.append("%s  T max %.1f C at (%.1f, %.1f, %.1f) | min %.1f C | energy balance err %.3f%%" % (
                tag, cm["T_max_C"], c["hotspot"]["x"], c["hotspot"]["y"], c["hotspot"]["z"], cm["T_min_C"], cm["energy_balance_err_pct"]))
            for pk, pv in cm.get("probes", {}).items():
                lines.append("    probe %-22s %.2f" % (pk, pv))
        elif c["type"] == "modal":
            lines.append("%s  frequencies Hz: %s" % (tag, ", ".join("%.1f" % f for f in c["freq_Hz"])))
        elif c["type"] == "buckling":
            lines.append("%s  buckling factors: %s | critical load %.1f N (linear, perfect part)" % (
                tag, ", ".join("%.2f" % f for f in c["factors"]), cm["critical_load_N"]))
        elif c["type"] == "nonlinear":
            lines.append(_nonlinear_line(tag, cm))
            for pk, pv in cm.get("probes", {}).items():
                lines.append("    probe %-22s %.4g" % (pk, pv))
        elif c["type"] == "impact":
            lines.append(_impact_line(tag, cm))
            for pk, pv in cm.get("probes", {}).items():
                lines.append("    probe %-22s %.4g" % (pk, pv))
    from . import limits
    touched = [f for f in limits.scan(result=res) if f["severity"] == "LIMIT"]
    if touched:
        lines.append("LIMITS this design touches (not verified by the toolchain): %s. What to do about each: "
                     "python3 scripts/forge.py limits --result <out>/result.json"
                     % ", ".join("%s %s" % (f["code"], f["limit"]) for f in touched))
    lines += ["WARNING: " + w for w in res["warnings"]]
    lines.append("elapsed %.1fs" % res["seconds"])
    return "\n".join(lines)
