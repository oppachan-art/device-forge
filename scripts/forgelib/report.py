"""Build a portable design review and print its static counterpart from the same evidence."""
import base64
from io import BytesIO
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from html import escape

from . import netlist

ASSETS = Path(__file__).resolve().parents[2] / "assets" / "report"


def browser():
    candidates = [
        os.getenv("DEVICE_FORGE_CHROME"), shutil.which("google-chrome"), shutil.which("chromium"),
        shutil.which("chromium-browser"), shutil.which("chrome"), shutil.which("msedge"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        os.path.join(os.getenv("PROGRAMFILES", ""), "Google/Chrome/Application/chrome.exe"),
    ]
    return next((p for p in candidates if p and os.path.isfile(p) and os.access(p, os.X_OK)), None)


def print_pdf(source, target):
    chrome = browser()
    if chrome:
        with tempfile.TemporaryDirectory(prefix="forge-print-") as profile:
            command = [chrome, "--headless", "--no-first-run", "--disable-background-networking",
                       "--disable-extensions", "--no-pdf-header-footer", "--user-data-dir=" + profile,
                       "--print-to-pdf=" + str(target), source.as_uri()]
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                command.insert(1, "--no-sandbox")      # Chrome refuses to start as root (containers, CI); the page is our own file
            run = subprocess.run(command, capture_output=True, text=True, timeout=180)
            if run.returncode:
                raise RuntimeError("PDF printing failed: " + run.stderr[-500:])
    else:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            session = playwright.chromium.launch()
            try:
                page = session.new_page()
                page.goto(source.as_uri())
                page.pdf(path=str(target), print_background=True, prefer_css_page_size=True)
            finally:
                session.close()
    with target.open("rb") as pdf:
        valid = pdf.read(5) == b"%PDF-"
    if not valid:
        raise RuntimeError("Browser did not return a PDF")


def encoded(data):
    return base64.b64encode(data).decode("ascii")


def image(path, label, *, plot=False):
    if plot:
        from PIL import Image
        # Preserve the pixels and numeric legends at their native resolution.
        with Image.open(path, formats=["PNG"]) as source:
            rgba = source.convert("RGBA")
            grey = Image.new("L", source.size, 255)
            grey.paste(rgba.convert("L"), mask=rgba.getchannel("A"))
            buffer = BytesIO()
            grey.save(buffer, "PNG")
            content = buffer.getvalue()
    else:
        content = path.read_bytes()
        if not content.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError(f"Expected a PNG image at {path}")
    kind = "plot" if plot else "source"
    return f'<img class="{kind}" alt="{escape(label)}" src="data:image/png;base64,{encoded(content)}">'


def narrative(paths):
    from markdown_it import MarkdownIt
    parser = MarkdownIt("commonmark", {"html": False}).enable("table")

    def local_image(tokens, index, options, env):
        from urllib.parse import unquote, urlsplit
        token = tokens[index]
        uri = urlsplit(token.attrGet("src"))
        if uri.scheme or uri.netloc:
            raise ValueError("Save research images locally before building an offline report")
        path = (env["folder"] / unquote(uri.path)).resolve()
        if not path.is_relative_to(env["folder"]):
            raise ValueError("Referenced research images must be inside the notes folder")
        media = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
        if path.suffix.lower() not in media:
            raise ValueError(f"Unsupported research image {path.name}")
        src = f"data:{media[path.suffix.lower()]};base64,{encoded(path.read_bytes())}"
        return f'<img class="source" alt="{escape(token.content)}" src="{src}">'

    parser.renderer.rules["image"] = local_image
    validate = parser.validateLink
    parser.validateLink = lambda url: validate(url) and not url.lower().startswith(("file:", "data:", "//"))
    return "\n".join(parser.render(Path(path).read_text(encoding="utf-8"), {"folder": Path(path).resolve().parent}) for path in paths)


def schematic(circuit):
    """Generate a pin-accurate net-label schematic, including no-connect and unassigned pins."""
    pins = netlist.pin_net_map(circuit)
    nc = set(circuit.get("nc", []))
    parts = []
    for ref, part in circuit["parts"].items():
        symbol = {"res": '<path d="M0 8H8l4-6 7 12 7-12 7 12 7-12 4 6h8"/>',
                  "cap": '<path d="M0 8H22M22 0V16M30 0V16M30 8H52"/>'}.get(part.get("kind"))
        drawing = f'<svg viewBox="0 0 52 16">{symbol}</svg>' if symbol else ""
        label = f'{escape(ref)} · {escape(part["value"])}'
        lines = []
        for number, pin in part["pins"].items():
            key = f"{ref}.{number}"
            net = pins.get(key)
            if net is None:
                endpoint = '<em>× NC</em>' if key in nc else '<em>Unassigned</em>'
            else:
                endpoint = f'<button type="button" aria-pressed="false" data-net="{escape(net)}">{escape(net)}</button>'
            lines.append(f'<div class="pin"><span>{escape(number)} · {escape(pin["name"])}</span>'
                         f'<i></i>{endpoint}</div>')
        parts.append(f'<div class="symbol"><h3>{label}{drawing}</h3>{"".join(lines)}</div>')
    return ('<section id="circuit" class="chapter"><h2>Electrical schematic</h2>'
            '<p>Matching net labels share a conductor. <span class="screen">Select a net to trace it across the circuit.</span></p>'
            f'<div class="symbols">{"".join(parts)}</div></section>')


def indexed_mesh(vertices, faces):
    import numpy as np
    small = len(vertices) <= 65536
    return {"vertices": encoded(np.asarray(vertices, dtype="<f4").tobytes()),
            "faces": encoded(np.asarray(faces, dtype="<u2" if small else "<u4").tobytes()),
            "indexBytes": 2 if small else 4}


def mesh_payload(mesh):
    import numpy as np
    if not len(mesh.faces) or not np.isfinite(mesh.vertices).all() or not mesh.extents.max() > 0:
        raise ValueError("The 3D model needs finite, non-empty geometry")
    return indexed_mesh(mesh.vertices, mesh.faces)


def fields_for_viewer(run, result):
    from hashlib import sha256
    import numpy as np
    fields, surfaces = {}, {}
    if "surface_fields" not in result["files"]:
        return fields
    labels = {"static": ("Von Mises stress", "MPa"), "thermal": ("Temperature", "°C"),
              "modal": ("Mode 1", "relative amplitude"), "buckling": ("Buckling mode 1", "relative amplitude"),
              "nonlinear": ("Von Mises stress (nonlinear)", "MPa"), "impact": ("Von Mises stress (impact envelope)", "MPa")}
    with np.load(run / "surface_fields.npz", allow_pickle=False) as saved:
        for index, (name, case) in enumerate(result["cases"].items()):
            if "surface_field" not in case:
                continue
            data = saved[case["surface_field"]]
            if data.ndim != 2 or data.shape[1] != 10 or not len(data) or not np.isfinite(data).all():
                raise ValueError(f"Invalid surface field for {name}")
            values = np.asarray(data[:, 9], dtype="<f4")
            low, high = float(values.min()), float(values.max())
            label, unit = labels[case["type"]]
            key = str(index)
            field = {"name": f"{name} · {label}", "min": low, "max": high,
                     "legend": f"{low:.3g} – {high:.3g} {unit}", "values": encoded(values.tobytes())}
            corners = np.ascontiguousarray(data[:, :9], dtype="<f4").reshape(-1, 3)
            digest = sha256(corners).digest()
            if digest not in surfaces:
                vertices, indices = np.unique(corners, axis=0, return_inverse=True)
                field["mesh"] = indexed_mesh(vertices, indices)
                surfaces[digest] = key
            field["surface"] = surfaces[digest]
            fields[key] = field
    return fields


def drawings(mesh):
    """Draft two dimensioned orthographic silhouettes directly from the evaluated STL."""
    import numpy as np
    from shapely import polygons, union_all
    from shapely.geometry import Polygon
    views = []
    for name, axes in (("Plan", [0, 1]), ("Front", [0, 2])):
        xy = mesh.vertices[:, axes]
        span = np.ptp(xy, axis=0)
        scale = min(330 / max(span[0], 1e-9), 145 / max(span[1], 1e-9))
        projected = (xy - xy.min(axis=0) - span / 2) * [scale, -scale] + [196, 110]
        faces = projected[mesh.faces]
        a = faces[:, 1] - faces[:, 0]
        b = faces[:, 2] - faces[:, 0]
        faces = faces[np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) > 1e-10]
        if not len(faces):
            continue
        chunks = [union_all(polygons(faces[i:i+1500])) for i in range(0, len(faces), 1500)]
        shape = union_all(chunks)
        paths = []
        for poly in getattr(shape, "geoms", [shape]):
            if isinstance(poly, Polygon) and poly.area > 1e-8:
                for ring in [poly.exterior, *poly.interiors]:
                    if abs(Polygon(ring).area) < 0.00001:
                        continue
                    paths.append("M" + "L".join(f"{x:.2f},{y:.2f}" for x, y in ring.coords) + "Z")
        width, height = span * scale
        x, y = 196 - width / 2, 110 - height / 2
        views.append(f'''<svg viewBox="0 0 440 235" role="img" aria-label="{name} view in millimetres">
            <text x="17" y="22" font-weight="600">{name}</text>
            <path d="{"".join(paths)}" fill="#dedede" stroke="#222" fill-rule="evenodd" stroke-width="1.5"/>
            <path stroke="#666" fill="none" d="M{x} 195v12m0 -6h{width}m0 -6v12
              M385 {y}h12m-6 0v{height}m-6 0h12"/>
            <text text-anchor="middle" x="196" y="222">{span[0]:.4g} mm</text>
            <text text-anchor="middle" transform="translate(412,110) rotate(-90)">{span[1]:.4g} mm</text></svg>''')
    return '<div class="views">' + "".join(views) + '</div>'


def table(rows):
    return '<table><tbody>' + "".join(
        f'<tr><th>{escape(str(label))}</th><td>{escape(str(value))}</td></tr>' for label, value in rows
    ) + '</tbody></table>'


def fmt(value):
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            raise ValueError("Non-finite measurement in report")
        return f"{value:.6g}"
    return str(value)


def condition_rows(conditions):
    groups = {"fixed": "Displacement constraint", "loads": "Applied load", "sources": "Heat source",
              "flux": "Surface heat input", "fixed_T": "Fixed temperature", "convection": "Convection",
              "contact": "Rigid plane", "drop_height_mm": "Drop height (mm)", "velocity_mm_s": "Impact velocity (mm/s)",
              "plasticity": "Plastic material"}
    labels = {"force": ("Force", "N"), "value": ("Displacement", "mm"), "pressure": ("Pressure", "MPa"),
              "torque": ("Torque", "N·mm"), "T": ("Temperature", "°C"), "T_amb": ("Ambient", "°C"),
              "power_W": ("Power", "W"), "h_Wm2K": ("Film coefficient", "W/(m²·K)")}
    for group, items in conditions.items():
        for item in items if isinstance(items, list) else [items]:
            if not isinstance(item, dict):
                yield groups.get(group, group), json.dumps(item, ensure_ascii=False)
                continue
            parts = []
            for key, value in item.items():
                if key == "region" and isinstance(value, dict) and set(value) == {"plane"}:
                    plane = value["plane"]
                    if isinstance(plane, dict) and set(plane) == {"axis", "at"}:
                        parts.append(f'{plane["axis"]} = {plane["at"]} mm')
                        continue
                label, unit = labels.get(key, (key.replace("_", " ").capitalize(), ""))
                display = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                parts.append(f"{label} {display} {unit}".strip())
            yield groups.get(group, group), " · ".join(parts)


def simulation(run, result):
    sections = []
    names = {"max_disp_mm": "Maximum displacement (mm)", "max_vm_MPa": "Peak von Mises stress (MPa)",
             "vm_p99_MPa": "99th percentile stress (MPa)", "sf_peak": "Yield / peak stress",
             "sf_p99": "Yield / 99th percentile stress", "strain_energy_mJ": "Strain energy (mJ)",
             "equilibrium_err_pct": "Force imbalance (%)", "energy_balance_err_pct": "Heat imbalance (%)",
             "mass_g": "Mesh mass (g)", "max_peeq": "Largest plastic strain", "plastic_volume_pct": "Volume that yielded (%)",
             "load_factor_reached": "Load factor reached", "collapse_load_factor": "Load factor where it stopped",
             "contact_force_N": "Force on the rigid plane (N)", "max_penetration_mm": "Overlap with the rigid plane (mm)",
             "residual_disp_mm": "Residual displacement after unloading (mm)",
             "max_peeq_after_unload": "Plastic strain after unloading", "peak_contact_force_N": "Peak impact force (N)",
             "peak_decel_g": "Peak deceleration (g)", "impulse_Ns": "Impulse (N·s)", "momentum_in_Ns": "Momentum before impact (N·s)",
             "restitution": "Rebound (coefficient of restitution)", "contact_duration_s": "Contact duration (s)",
             "kinetic_energy_in_mJ": "Kinetic energy before impact (mJ)", "converged": "Solver finished (1 = yes)"}
    for name, case in result["cases"].items():
        metrics = []
        material = case.get("material") or {}
        if material:
            metrics.append(("Material model", material["name"]))
            prop_keys = (("E_GPa", "Young’s modulus (GPa)"), ("nu", "Poisson ratio"),
                         ("density_kgm3", "Density (kg/m³)"), ("k_WmK", "Thermal conductivity (W/m·K)"))
            metrics.extend((label, fmt(material[key])) for key, label in prop_keys if material.get(key) is not None)
        for key, label in (("applied_N", "Applied force"), ("reaction_N", "Support reaction")):
            if case.get(key) is not None:
                components = ", ".join(f"{v:.4g}" if abs(v) > 1e-8 else "0" for v in case[key])
                metrics.append((f"{label} (x, y, z · N)", components))
        for key, value in case["metrics"].items():
            if isinstance(value, dict):
                metrics.extend((f"{key} · {label}", fmt(v)) for label, v in value.items())
            elif value is not None:
                metrics.append((names.get(key, key.replace("_", " ")), fmt(value)))
        mesh = case["mesh"]
        detail = f'{mesh["n_tets"]:,} tetrahedra · {mesh["backend"]} · nominal size {mesh["h_mm"]:.3g} mm'
        plots = []
        for suffix in ("stress", "deformed", "force", "temperature", "mode1"):
            stem = f"{name}_{suffix}"
            if stem in result["files"]:
                plots.append(image(run / Path(result["files"][stem]).name, f"{name} {suffix}", plot=True))
        conditions = case.get("conditions", {})
        conditions_html = ""
        if conditions:
            conditions_html = ('<div class="conditions"><h4>Boundary conditions and loads</h4>'
                               + table(condition_rows(conditions)) + '</div>')
        sections.append(f'<article><h3>{escape(name)} · {escape(case["type"])}</h3>'
                        f'<p>{escape(detail)}</p>{table(metrics)}{conditions_html}{"".join(plots)}</article>')
    return "".join(sections)


def limits_section(found):
    """What this design touches that the toolchain does not verify, as findings from limits.scan."""
    if found:
        rows = "".join(f'<tr><th>{escape(f["code"])}<br><small>{escape(f["severity"].lower())}</small></th>'
                       f'<td><strong>{escape(f["limit"])}</strong><br>{escape(f["message"])}</td></tr>' for f in found)
        body = f"<table><tbody>{rows}</tbody></table>"
    else:
        body = "<p>No limits found for the inputs given.</p>"
    return ('<section id="limits" class="chapter"><h2>Limits of this design</h2>'
            "<p>Areas this design touches that the toolchain does not verify. A limit means “not verified”, not “wrong”: "
            f"each one says what to do about it.</p>{body}</section>")


def validation_section(run):
    """Predictions against measurements on a built part, from validation.json (`forge.py validate` writes it).
    Without that file the section says so, because then nothing in the report has been measured."""
    path = Path(run) / "validation.json"
    head = '<section id="measured" class="chapter"><h2>Measured against predicted</h2>'
    if not path.is_file():
        return (head + "<p><strong>No measurements.</strong> Every number in this report is simulated, calculated, taken "
                "from a datasheet or assumed; none has been measured on a built part. Build the prototype, measure the "
                "quantities in the test plan, run <code>forge.py validate</code> with them and rebuild this report.</p></section>")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        summary, rows = data["summary"], data["rows"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(f"Cannot read {path}: {error}") from error
    body = []
    for row in rows:
        if row["agrees"]:
            verdict = "agrees"
        else:
            verdict = "disagrees, model optimistic" if row.get("optimistic") else "disagrees"
        error = "n/a" if row.get("error_pct") is None else f'{row["error_pct"]:+.1f}%'
        spread = f' ± {fmt(row["uncertainty"])}' if row.get("uncertainty") else ""
        body.append(f'<tr class="{"ok" if row["agrees"] else "bad"}"><th>{escape(row["metric"])}</th>'
                    f'<td>{fmt(row["predicted"])}</td><td>{fmt(row["measured"])}{spread}</td><td>{error}</td>'
                    f'<td>{verdict}</td><td>{escape(row.get("note") or "")}</td></tr>')
    return (head + f'<p>{summary["n_agree"]} of {summary["n"]} measurements agree. {escape(summary["verdict"])}</p>'
            "<table><thead><tr><th>Quantity</th><th>Predicted</th><th>Measured</th><th>Error</th><th>Result</th>"
            f'<th>Note</th></tr></thead><tbody>{"".join(body)}</tbody></table></section>')


def compose(args, *, print_source=None):
    run = Path(args.run)
    result = json.loads((run / "result.json").read_text(encoding="utf-8"))
    if not result.get("ok"):
        raise ValueError(f'Cannot publish a failed evaluation: {result.get("error")}')
    model = run / "part.stl"
    if not result["files"].get("stl") or not model.is_file():
        raise ValueError("Re-run eval with --out to export the final STL")
    import trimesh
    mesh = trimesh.load_mesh(model, process=True)
    geometry = mesh_payload(mesh)
    geometry["fields"] = fields_for_viewer(run, result)
    choices = "".join(f'<option value="{key}">{escape(field["name"])}</option>'
                      for key, field in geometry["fields"].items())
    still = image(run / "geometry.png", "Isometric, front and top views", plot=True) if "geometry" in result["files"] else ""
    dimensions = " × ".join(f"{v:.4g}" for v in mesh.extents) + " mm"
    mass = result["metrics"].get("cad.mass_g")
    mass_row = f"<dt>Calculated mass</dt><dd>{mass:.4g} g</dd>" if mass is not None else ""
    links = []
    for ext in ("step", "stl"):
        path = run / f"part.{ext}"
        if ext in result["files"] and path.is_file():
            links.append(f'<a download="{path.name}" href="data:application/octet-stream;base64,{encoded(path.read_bytes())}">'
                         f'Download {ext.upper()}</a>')
    alerts = list(result.get("warnings", []))
    sections = []
    if args.netlist:
        from . import erc
        circuit = netlist.load(args.netlist)
        issues = erc.run(circuit)
        alerts.extend(f'{f["severity"]} · {f["code"]} · {f["message"]}' for f in issues)
        sections.append(schematic(circuit))
    physics = [simulation(run, result)]
    for path in args.spice:
        evidence = json.loads(Path(path).read_text(encoding="utf-8"))
        if evidence["returncode"] or evidence["errors"] or not evidence["measures"]:
            raise ValueError(f"Expected a successful SPICE run with measurements in {path}")
        physics.append(f'<article><h3>ngspice · {escape(Path(path).stem)}</h3>' +
                        table((key, fmt(value)) for key, value in evidence["measures"].items()) + '</article>')
    if any(physics):
        sections.append('<section id="physics" class="chapter"><h2>Simulation results</h2>' + "".join(physics) + '</section>')
    notes = narrative(args.notes)
    if not notes.strip():
        raise ValueError("Provide the design rationale, assumptions, cross-checks and research in --notes")
    from . import limits
    found = limits.scan(result=result,
                        netlist=json.loads(Path(args.netlist).read_text(encoding="utf-8")) if args.netlist else None,
                        text="\n".join(Path(path).read_text(encoding="utf-8") for path in args.notes))
    sections.append(validation_section(run))
    sections.append(limits_section(found))
    sections.append(f'<section id="research" class="chapter"><h2>Design record</h2>{notes}</section>')
    for path in args.image:
        sections.append(image(Path(path), Path(path).stem))
    warnings = "".join(f'<li>{escape(w)}</li>' for w in dict.fromkeys(alerts))
    if warnings:
        warnings = f'<aside><h3>Review before fabrication</h3><ul>{warnings}</ul></aside>'
    toc = [("structure", "Structure")]
    if args.netlist:
        toc.append(("circuit", "Schematic"))
    if any(physics):
        toc.append(("physics", "Simulation"))
    toc.append(("measured", "Measured"))
    toc.append(("limits", "Limits"))
    toc.append(("research", "Design record"))
    nav = "".join(f'<a href="#{key}">{name}</a>' for key, name in toc)
    title = escape(args.title)
    style = (ASSETS / "style.css").read_text(encoding="utf-8")
    viewer = (ASSETS / "viewer.js").read_text(encoding="utf-8")
    geometry_json = json.dumps(geometry, separators=(",", ":")).replace("<", "\\u003c")
    head = f'''<!doctype html><html lang="en"><head><meta charset="utf-8">
      <meta name="viewport" content="width=device-width,initial-scale=1">
      <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; base-uri 'none'">
      <title>{title}</title><style>{style}</style></head><body><header><span class="brand">Device Forge</span>'''
    overview = f'''</header><main><section id="structure" class="hero"><div><h1>{title}</h1>
      <dl class="specs"><dt>Dimensions</dt><dd>{dimensions}</dd>{mass_row}</dl>'''
    chapters = (f'<div class="paper">{still}</div></section><section class="chapter">'
                f'<h2>Mechanical schematic</h2>{drawings(mesh)}</section>{warnings}{"".join(sections)}</main>')
    if print_source is not None:
        # The print browser needs only the static evidence, even on multi-million-face designs.
        print_source.write_text(head + overview + "</div>" + chapters + "</body></html>", encoding="utf-8")
    return f'''{head}<nav aria-label="Report sections">{nav}</nav>
      <button class="screen" id="print">Print report</button>{overview}
      <div class="downloads screen">{"".join(links)}</div></div>
      <div class="stage screen"><div class="stage-head">
      <select id="field" aria-label="Model or simulated field"><option value="">CAD model</option>{choices}</select>
      <span id="scale" aria-live="polite"></span></div>
      <canvas tabindex="0" aria-label="3D model. Drag or use arrow keys to rotate. Use plus and minus to zoom."></canvas>
      <div class="stage-foot"><div class="tools" role="group" aria-label="Camera controls">
      <button id="reset">Isometric</button><button id="front">Front</button>
      <button id="top">Top</button><button id="out" aria-label="Zoom out">−</button>
      <button id="in" aria-label="Zoom in">+</button></div><small id="tip">Drag to rotate</small></div></div>
      {chapters}
      <script id="model" type="application/json">{geometry_json}</script><script>{viewer}</script></body></html>'''


def generate(args):
    output = Path(args.out).resolve()
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as stage:
        source, pdf = Path(stage) / "report.html", Path(stage) / "report.pdf"
        print_source = Path(stage) / "print.html"
        source.write_text(compose(args, print_source=print_source), encoding="utf-8")
        print_pdf(print_source, pdf)
        for item in (source, pdf):
            os.replace(item, output / item.name)
    print(f"Saved {output / 'report.html'} and {output / 'report.pdf'}")
