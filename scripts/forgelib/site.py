"""Interactive project site: one self-contained HTML page built from a site.json.

    python3 scripts/forge.py site --config site.json --out delivery/site.html [--check]

The page has a live 3-D model whose joints play a motion sequence (fold, deploy, open a lid), part
inspection, stat tiles, interactive calculators (slider inputs, bars against allowables, verdicts),
a Campbell diagram for vibration, an optional planar flight simulator for multirotors, a build kit
(BOM, embedded downloads, test steps) and the full written report with a contents list.

Everything is embedded (meshes, figures, downloads, report text, the WebGL 2 viewer), so the page
opens offline. Without WebGL 2 the readouts, widgets and report still work. The format is in
references/interactive-site.md. Every expression in the config is JavaScript evaluated in the page,
so a config is code: build only configs you wrote or reviewed.
"""
import argparse
import base64
import html
import json
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "..", "..", "assets", "site")
TEMPLATE = os.path.join(ASSETS, "template.html")
VIEWER = os.path.join(ASSETS, "viewer3d.js")
WIDGETS = {"calculator", "campbell", "flight", "html"}
JOINTS = {"revolute", "prismatic"}
MAX_EMBED = 25 * 1024 * 1024


class SiteError(ValueError):
    pass


def _text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _b64(path):
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


def read_stl(path):
    """Triangles of a binary or ASCII STL as a flat list of floats (x, y, z per vertex, 9 per triangle)."""
    with open(path, "rb") as f:
        data = f.read()
    if len(data) >= 84:
        n = struct.unpack_from("<I", data, 80)[0]
        if 84 + 50 * n == len(data):
            out = []
            for i in range(n):
                out.extend(struct.unpack_from("<9f", data, 84 + 50 * i + 12))
            return out
    text = data.decode("latin-1")
    if "facet" not in text:
        raise SiteError(f"{path}: not an STL file")
    out = [float(v) for t in re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", text) for v in t]
    if not out or len(out) % 9:
        raise SiteError(f"{path}: no complete triangles")
    return out


def _mesh_b64(path):
    tri = read_stl(path)
    return base64.b64encode(struct.pack("<%df" % len(tri), *tri)).decode(), len(tri) // 9


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "s"


def _md():
    from markdown_it import MarkdownIt
    return MarkdownIt("commonmark").enable("table")


def _resolve(base, p):
    return p if os.path.isabs(p) else os.path.normpath(os.path.join(base, p))


def validate(cfg, base):
    """Return a list of problems; an empty list means the config can be built."""
    errs = []
    if not cfg.get("title"):
        errs.append("title is required")
    joints = {}
    for j in cfg.get("joints", []):
        jid = j.get("id")
        if not jid:
            errs.append("joint without id")
            continue
        if j.get("type", "revolute") not in JOINTS:
            errs.append(f"joint {jid}: type must be revolute or prismatic")
        ax = j.get("axis", [0, 0, 1])
        if len(ax) != 3 or not any(abs(float(a)) > 1e-9 for a in ax):
            errs.append(f"joint {jid}: axis must be a non-zero [x, y, z]")
        if j.get("parent") and j["parent"] not in [k.get("id") for k in cfg.get("joints", [])]:
            errs.append(f"joint {jid}: parent {j['parent']} is not a joint")
        joints[jid] = j
    names = set()
    for p in cfg.get("parts", []):
        n = p.get("name")
        if not n:
            errs.append("part without name")
            continue
        if n in names:
            errs.append(f"part {n}: duplicate name")
        names.add(n)
        kinds = [k for k in ("stl", "box", "cyl") if k in p]
        if len(kinds) != 1:
            errs.append(f"part {n}: give exactly one of stl, box, cyl")
        elif kinds[0] == "stl" and not os.path.isfile(_resolve(base, p["stl"])):
            errs.append(f"part {n}: STL not found: {p['stl']}")
        if p.get("joint") and p["joint"] not in joints:
            errs.append(f"part {n}: joint {p['joint']} is not defined")
    for i, s in enumerate(cfg.get("sequence", [])):
        for jid in (s.get("set") or {}):
            if jid not in joints:
                errs.append(f"sequence step {i + 1}: joint {jid} is not defined")
        if float(s.get("duration", 1)) < 0:
            errs.append(f"sequence step {i + 1}: negative duration")
    for it in cfg.get("inspect", []):
        for n in it.get("parts", []):
            if n not in names:
                errs.append(f"inspect {it.get('label')}: part {n} is not defined")
    for w in cfg.get("widgets", []):
        t = w.get("type")
        if t not in WIDGETS:
            errs.append(f"widget {w.get('title')}: type must be one of {sorted(WIDGETS)}")
        if t in ("calculator", "campbell"):
            ids = [i.get("id") for i in w.get("inputs", [])]
            if len(ids) != len(set(ids)) or not all(ids):
                errs.append(f"widget {w.get('title')}: every input needs a unique id")
        if t == "campbell" and not w.get("mode_hz"):
            errs.append(f"widget {w.get('title')}: campbell needs mode_hz")
        if t == "flight":
            for k in ("mass_kg", "arm_m", "thrust_max_N"):
                if not isinstance(w.get(k), (int, float)) or w[k] <= 0:
                    errs.append(f"flight widget: {k} must be a positive number")
    rep = cfg.get("report", {})
    for n in rep.get("notes", []):
        if not os.path.isfile(_resolve(base, n)):
            errs.append(f"report note not found: {n}")
    for f in rep.get("figures", []):
        if not os.path.isfile(_resolve(base, f[0] if isinstance(f, list) else f.get("png", ""))):
            errs.append(f"figure not found: {f}")
    for d in cfg.get("kit", {}).get("downloads", []):
        path = d if isinstance(d, str) else d.get("file", "")
        if not os.path.isfile(_resolve(base, path)):
            errs.append(f"download not found: {path}")
    return errs


def _report_html(cfg, base):
    rep = cfg.get("report") or {}
    if not rep:
        return "", ""
    md = _md()
    toc, parts = [], []
    for i, note in enumerate(rep.get("notes", [])):
        text = _text(_resolve(base, note))
        text = re.sub(r"^# .*\n", "", text, count=1)
        body = md.render(text)

        def rep_h2(m, i=i):
            title = re.sub("<[^>]+>", "", m.group(1))
            sid = f"n{i}-{_slug(title)}"
            toc.append((sid, html.unescape(re.sub(r"^\d+\.\s*", "", title))))
            return f'<h2 id="{sid}">{m.group(1)}</h2>'

        parts.append(re.sub(r"<h2>(.*?)</h2>", rep_h2, body))
    figs = rep.get("figures", [])
    if figs:
        toc.append(("figures", "Figures"))
        parts.append('<h2 id="figures">Figures</h2>')
        for f in figs:
            png, cap = (f[0], f[1]) if isinstance(f, list) else (f["png"], f.get("caption", ""))
            parts.append(f'<figure><img alt="{html.escape(cap)}" src="data:image/png;base64,{_b64(_resolve(base, png))}">'
                         f'<figcaption>{html.escape(cap)}</figcaption></figure>')
    toc_html = "".join(f'<a href="#{i}">{html.escape(t)}</a>' for i, t in toc)
    return toc_html, "".join(parts)


def _downloads(cfg, base):
    out, total = [], 0
    for d in cfg.get("kit", {}).get("downloads", []):
        d = {"file": d} if isinstance(d, str) else d
        path = _resolve(base, d["file"])
        size = os.path.getsize(path)
        total += size
        if total > MAX_EMBED:
            raise SiteError(f"downloads exceed {MAX_EMBED // 2**20} MB embedded; drop some or link them instead")
        name = os.path.basename(path)
        ext = name.rsplit(".", 1)[-1].upper()
        mime = {"STEP": "model/step", "STP": "model/step", "STL": "model/stl", "PDF": "application/pdf",
                "ZIP": "application/zip", "CSV": "text/csv", "JSON": "application/json"}.get(ext, "application/octet-stream")
        out.append({"name": name, "label": d.get("label", name), "kind": ext, "kb": max(1, size // 1024),
                    "href": f"data:{mime};base64,{_b64(path)}"})
    return out


def build(cfg, base, out):
    errs = validate(cfg, base)
    if errs:
        raise SiteError("site config has problems:\n  " + "\n  ".join(errs))
    data = json.loads(json.dumps(cfg))
    triangles = 0
    for p in data.get("parts", []):
        if "stl" in p:
            p["mesh"], n = _mesh_b64(_resolve(base, p.pop("stl")))
            triangles += n
    data.pop("report", None)
    data["downloads"] = _downloads(cfg, base)
    data.setdefault("kit", {}).pop("downloads", None)
    toc, report = _report_html(cfg, base)
    data["has_report"] = bool(report)
    tpl = _text(TEMPLATE)
    rep = cfg.get("report") or {}
    page = (tpl.replace("{{TITLE}}", html.escape(cfg["title"]))
               .replace("{{REPORT_TITLE}}", html.escape(rep.get("title", cfg["title"])))
               .replace("{{REPORT_SUB}}", html.escape(rep.get("subtitle", "")))
               .replace("{{CALLOUT}}", (f'<div class="callout">{_md().renderInline(rep["callout"])}</div>' if rep.get("callout") else ""))
               .replace("{{TOC}}", toc)
               .replace("{{REPORT}}", report)
               .replace("{{VIEWER}}", _text(VIEWER))
               .replace("{{DATA}}", json.dumps(data).replace("</", "<\\/")))
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(page)
    return {"out": out, "kb": os.path.getsize(out) // 1024, "parts": len(cfg.get("parts", [])),
            "joints": len(cfg.get("joints", [])), "triangles": triangles, "steps": len(cfg.get("sequence", [])),
            "widgets": [w["type"] for w in cfg.get("widgets", [])], "report_sections": toc.count("<a ")}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="forge site", description="Build an interactive project page from a site.json.")
    ap.add_argument("--config", required=True, help="site.json (format: references/interactive-site.md)")
    ap.add_argument("--out", help="destination HTML file")
    ap.add_argument("--check", action="store_true", help="validate the config only")
    a = ap.parse_args(argv)
    with open(a.config, encoding="utf-8") as f:
        cfg = json.load(f)
    base = os.path.dirname(os.path.abspath(a.config))
    if a.check:
        errs = validate(cfg, base)
        print("site config OK" if not errs else "site config has problems:\n  " + "\n  ".join(errs))
        return 1 if errs else 0
    if not a.out:
        ap.error("--out is required unless --check")
    try:
        r = build(cfg, base, a.out)
    except (SiteError, OSError) as e:
        print(f"Site failed: {e}", file=sys.stderr)
        return 2
    print(f"Saved {r['out']} ({r['kb']} KB): {r['parts']} parts ({r['triangles']} triangles), {r['joints']} joints, {r['steps']} sequence steps, "
          f"widgets {r['widgets'] or 'none'}, {r['report_sections']} report sections")
    print("Open it in a browser and play the sequence, then check every widget against the report numbers.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
