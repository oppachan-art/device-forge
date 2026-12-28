"""Footprint review sheet: each package's pad layout drawn to scale with its dimensions, next to blank 'datasheet' boxes.

Software cannot read a datasheet drawing reliably, so this makes the human check quick: every number on the sheet is measured
from the pad data the board will use (never typed), and the person ticks each one against the manufacturer's land pattern.
Output is one self-contained, printable, monochrome HTML page (no scripts, no fonts, no external files) and optionally one
SVG per package. `measure()` is the single source of the numbers: the table, the drawing's dimension lines and the JSON all use it.

Coordinates are the footprint frame of footprints.py: millimetres, Y up, part unrotated.
"""
import html
import math
import re

EPS = 1e-6


def _uniq(vals, tol=1e-3):
    out = []
    for v in sorted(vals):
        if not out or v - out[-1] > tol:
            out.append(v)
    return out


def _where(x, y, cx, cy, tol=0.05):
    h = "left" if x < cx - tol else "right" if x > cx + tol else "centre"
    v = "top" if y > cy + tol else "bottom" if y < cy - tol else "middle"
    return "centre" if (h, v) == ("centre", "middle") else " ".join(t for t in (v if v != "middle" else "", h if h != "centre" else "") if t) or "centre"


def measure(fp):
    """Dimensions of a Footprint computed from its pads (mm, rounded to 4 decimals). Keys:
    pads, pad_groups [{shape, w, h, drill, nums}], pitch (smallest step between pad centres along a row or column, None for
    one pad), pitch_axis ('x' or 'y'), pitch_between (the two pad numbers drawn), centre_x / centre_y (extreme pad centre to
    extreme pad centre), outer_x / outer_y (outer pad edge to outer pad edge), drills, court_x / court_y, pin1."""
    pads = fp.pads
    xs, ys = _uniq(p["x"] for p in pads), _uniq(p["y"] for p in pads)
    steps = [(b - a, "x", a, b) for a, b in zip(xs, xs[1:])] + [(b - a, "y", a, b) for a, b in zip(ys, ys[1:])]
    pitch = min(steps) if steps else None
    between = None
    if pitch:
        key = "x" if pitch[1] == "x" else "y"
        lo = next(p for p in pads if abs(p[key] - pitch[2]) <= 1e-3)
        hi = next(p for p in pads if abs(p[key] - pitch[3]) <= 1e-3)
        between = [lo["num"], hi["num"]]
    x0, y0, x1, y1 = fp.pad_bbox()
    groups = {}
    for p in pads:
        groups.setdefault((p["shape"], round(p["w"], 4), round(p["h"], 4), round(p["drill"], 4)), []).append(p["num"])
    pad_groups = [{"shape": k[0], "w": k[1], "h": k[2], "drill": k[3], "nums": v}
                  for k, v in sorted(groups.items(), key=lambda kv: _numkey(kv[1][0]))]
    p1 = next((p for p in pads if p["num"] == "1"), pads[0])
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    return {
        "pads": len(pads), "pad_groups": pad_groups,
        "pitch": round(pitch[0], 4) if pitch else None, "pitch_axis": pitch[1] if pitch else None, "pitch_between": between,
        "centre_x": round(xs[-1] - xs[0], 4), "centre_y": round(ys[-1] - ys[0], 4),
        "outer_x": round(x1 - x0, 4), "outer_y": round(y1 - y0, 4),
        "drills": sorted({round(p["drill"], 4) for p in pads if p["drill"] > 0}),
        "court_x": round(fp.court[2] - fp.court[0], 4), "court_y": round(fp.court[3] - fp.court[1], 4),
        "pin1": {"num": p1["num"], "x": round(p1["x"], 4) + 0.0, "y": round(p1["y"], 4) + 0.0, "where": _where(p1["x"], p1["y"], cx, cy),
                 "named": p1["num"] == "1"},
    }


def _numkey(s):
    m = re.fullmatch(r"(\D*)(\d+)", s)
    return (m.group(1), int(m.group(2))) if m else (s, 0)


def fmt(v):
    """Millimetres without trailing zeros: 1.27, 0.6, 4.95."""
    s = ("%.3f" % v).rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _rows(m, ref=None):
    """[(label, measured text)] for the table, from measure(); a row that has no meaning for this package is left out."""
    rows = [("Pad count", str(m["pads"]))]
    for g in m["pad_groups"]:
        nums = ",".join(g["nums"]) if len(g["nums"]) <= 6 else "%s ... %s" % (g["nums"][0], g["nums"][-1])
        what = {"circle": "round", "oval": "oval", "rect": "rectangular", "roundrect": "rounded"}.get(g["shape"], g["shape"])
        rows.append(("Pad size X x Y (%s, pins %s)" % (what, nums), "%s x %s" % (fmt(g["w"]), fmt(g["h"]))))
    if m["pitch"]:
        rows.append(("Pitch (smallest step between pad centres, along %s; pins %s)" % (m["pitch_axis"].upper(), " and ".join(m["pitch_between"])),
                     fmt(m["pitch"])))
    if m["centre_x"] > EPS:
        rows.append(("Pad centre to pad centre, X", fmt(m["centre_x"])))
    if m["centre_y"] > EPS:
        rows.append(("Pad centre to pad centre, Y", fmt(m["centre_y"])))
    rows.append(("Outer pad edge to outer pad edge, X", fmt(m["outer_x"])))
    rows.append(("Outer pad edge to outer pad edge, Y", fmt(m["outer_y"])))
    for d in m["drills"]:
        rows.append(("Drill diameter", fmt(d)))
    rows.append(("Courtyard X x Y (as used by the router)", "%s x %s" % (fmt(m["court_x"]), fmt(m["court_y"]))))
    p1 = m["pin1"]
    rows.append(("Pin 1 (pad %s) position in the drawing%s" % (p1["num"], "" if p1["named"] else ", no pad is numbered 1"), p1["where"]))
    return rows


# ---- the drawing ------------------------------------------------------------------------------------------------------

LANE = 24.0
_MARGIN = {"l": 118.0, "t": 104.0, "r": 92.0, "b": 96.0}


def _esc(s):
    return html.escape(str(s), quote=True)


def _nice_bar(s):
    """A scale-bar length (mm) that is 40 to 120 px long at s px/mm."""
    for mm in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20):
        if mm * s >= 40:
            return mm
    return 20


def svg(fp, m=None, width=None, xmlns=False, max_area=(440.0, 250.0)):
    """The land pattern drawn to scale as an <svg> string (monochrome). Every pad is one element with class 'pad';
    pin 1 has class 'pad pin1'. Dimension lines carry class 'dim' and the measured value as text."""
    m = m or measure(fp)
    x0, y0, x1, y1 = fp.pad_bbox()
    ux0, uy0, ux1, uy1 = min(x0, fp.court[0]), min(y0, fp.court[1]), max(x1, fp.court[2]), max(y1, fp.court[3])
    s = min(max_area[0] / max(ux1 - ux0, 0.1), max_area[1] / max(uy1 - uy0, 0.1), 120.0)
    ox, oy = _MARGIN["l"], _MARGIN["t"]
    W = ox + (ux1 - ux0) * s + _MARGIN["r"]
    H = oy + (uy1 - uy0) * s + _MARGIN["b"]

    def X(x):
        return ox + (x - ux0) * s

    def Y(y):
        return oy + (uy1 - y) * s

    o = []
    a = o.append
    a('<svg%s class="fp" viewBox="0 0 %.1f %.1f"%s role="img" aria-label="%s land pattern, drawn to scale">' % (
        ' xmlns="http://www.w3.org/2000/svg"' if xmlns else "", W, H, ' width="%d"' % width if width else "", _esc(fp.name)))
    a("<style>.fp{font-family:Helvetica,Arial,sans-serif;font-size:11px;fill:#141414}.fp .pad{fill:#d2d2d2;stroke:#141414;stroke-width:1.2}"
      ".fp .pin1{fill:#141414}.fp .pn1{fill:#fff}.fp .pn{text-anchor:middle;dominant-baseline:central;font-weight:600}"
      ".fp .hole{fill:#fff;stroke:#141414;stroke-width:1}.fp .court{fill:none;stroke:#555;stroke-width:1;stroke-dasharray:5 3}"
      ".fp .ext{stroke:#777;stroke-width:.7;fill:none}.fp .dl{stroke:#141414;stroke-width:1;fill:none}.fp .ar{fill:#141414}"
      ".fp .t{text-anchor:middle;paint-order:stroke;stroke:#fff;stroke-width:3;stroke-linejoin:round}.fp .small{font-size:10px;fill:#555}"
      "</style>")
    a('<rect class="court" x="%.1f" y="%.1f" width="%.1f" height="%.1f"/>' % (X(fp.court[0]), Y(fp.court[3]), (fp.court[2] - fp.court[0]) * s,
                                                                                (fp.court[3] - fp.court[1]) * s))
    for p in fp.pads:
        cx, cy, w, h = X(p["x"]), Y(p["y"]), p["w"] * s, p["h"] * s
        cls = "pad pin1" if p is next((q for q in fp.pads if q["num"] == m["pin1"]["num"]), None) else "pad"
        shape = p["shape"]
        if shape == "circle" and abs(p["w"] - p["h"]) < 1e-6:
            a('<circle class="%s" cx="%.1f" cy="%.1f" r="%.1f"/>' % (cls, cx, cy, w / 2))
        elif shape in ("circle", "oval"):
            a('<rect class="%s" x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="%.1f"/>' % (cls, cx - w / 2, cy - h / 2, w, h, min(w, h) / 2))
        elif shape == "roundrect":
            a('<rect class="%s" x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="%.1f"/>' % (cls, cx - w / 2, cy - h / 2, w, h, 0.25 * min(w, h)))
        else:
            a('<rect class="%s" x="%.1f" y="%.1f" width="%.1f" height="%.1f"/>' % (cls, cx - w / 2, cy - h / 2, w, h))
        if p["drill"] > 0:
            a('<circle class="hole" cx="%.1f" cy="%.1f" r="%.1f"/>' % (cx, cy, p["drill"] * s / 2))
        fs = max(5.0, min(12.0, min(w, h) * 0.8))
        if p["drill"] > 0:   # the number goes beside the hole, not in it
            a('<text class="pn" x="%.1f" y="%.1f" style="font-size:%.1fpx;%s" fill="#141414">%s</text>' % (
                cx, cy - max(h / 2, p["drill"] * s / 2) - 7, 10, "" if cls == "pad" else "font-weight:800", _esc(p["num"])))
        else:
            a('<text class="pn %s" x="%.1f" y="%.1f" style="font-size:%.1fpx">%s</text>' % ("pn1" if cls != "pad" else "", cx, cy, fs, _esc(p["num"])))

    def hdim(xa, xb, ylane_px, text, from_y_px, cls="dim"):
        """Horizontal dimension between mm x values, on a lane at pixel y; extension lines run from from_y_px."""
        pa, pb = X(xa), X(xb)
        fy = from_y_px if isinstance(from_y_px, tuple) else (from_y_px, from_y_px)
        for px, f in zip((X(xa), X(xb)), fy):
            a('<line class="ext" x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f"/>' % (px, f, px, ylane_px + (3 if ylane_px < f else -3)))
        _arrow_h(pa, pb, ylane_px)
        a('<text class="t %s" x="%.1f" y="%.1f">%s</text>' % (cls, (pa + pb) / 2, ylane_px - 4, _esc(text)))

    def vdim(ya, yb, xlane_px, text, from_x_px, cls="dim"):
        pa, pb = Y(ya), Y(yb)
        fx = from_x_px if isinstance(from_x_px, tuple) else (from_x_px, from_x_px)
        for py, f in zip((Y(ya), Y(yb)), fx):
            a('<line class="ext" x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f"/>' % (f, py, xlane_px + (3 if xlane_px < f else -3), py))
        _arrow_v(pa, pb, xlane_px)
        mid = (pa + pb) / 2
        a('<text class="t %s" transform="translate(%.1f %.1f) rotate(-90)">%s</text>' % (cls, xlane_px - 4, mid, _esc(text)))

    def _arrow_h(pa, pb, y):
        lo, hi = min(pa, pb), max(pa, pb)
        a('<line class="dl" x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f"/>' % (lo, y, hi, y))
        for px, d in ((lo, 1), (hi, -1)):
            a('<path class="ar" d="M%.1f %.1f l%.1f -2.5 l0 5z"/>' % (px, y, 7 * d))

    def _arrow_v(pa, pb, x):
        lo, hi = min(pa, pb), max(pa, pb)
        a('<line class="dl" x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f"/>' % (x, lo, x, hi))
        for py, d in ((lo, 1), (hi, -1)):
            a('<path class="ar" d="M%.1f %.1f l-2.5 %.1f l5 0z"/>' % (x, py, 7 * d))

    top, left, right, bottom = Y(uy1), X(ux0), X(ux1), Y(uy0)
    p1 = next((q for q in fp.pads if q["num"] == m["pin1"]["num"]), fp.pads[0])
    pads = fp.pads
    xs, ys = [q["x"] for q in pads], [q["y"] for q in pads]

    def top_of(sel):      # pixel y of the highest pad edge among the pads picked by sel
        return min(Y(q["y"] + q["h"] / 2) for q in pads if sel(q))

    def left_of(sel):
        return min(X(q["x"] - q["w"] / 2) for q in pads if sel(q))

    def right_of(sel):
        return max(X(q["x"] + q["w"] / 2) for q in pads if sel(q))

    # top lanes: pad width of pin 1 (closest), centre to centre, outer edge to outer edge
    hdim(p1["x"] - p1["w"] / 2, p1["x"] + p1["w"] / 2, top - LANE, "w %s" % fmt(p1["w"]), Y(p1["y"] + p1["h"] / 2))
    lane = 2
    if m["centre_x"] > EPS:
        hdim(min(xs), max(xs), top - lane * LANE, "centre to centre %s" % fmt(m["centre_x"]),
             (top_of(lambda q: q["x"] == min(xs)), top_of(lambda q: q["x"] == max(xs))))
        lane += 1
    hdim(x0, x1, top - lane * LANE, "outer edges %s" % fmt(m["outer_x"]),
         (top_of(lambda q: abs(q["x"] - q["w"] / 2 - x0) < 1e-6), top_of(lambda q: abs(q["x"] + q["w"] / 2 - x1) < 1e-6)))
    # left lanes: pad length of pin 1, centre to centre, outer
    vdim(p1["y"] - p1["h"] / 2, p1["y"] + p1["h"] / 2, left - LANE, "l %s" % fmt(p1["h"]), X(p1["x"] - p1["w"] / 2))
    lane = 2
    if m["centre_y"] > EPS:
        vdim(min(ys), max(ys), left - lane * LANE, "centre to centre %s" % fmt(m["centre_y"]),
             (left_of(lambda q: q["y"] == min(ys)), left_of(lambda q: q["y"] == max(ys))))
        lane += 1
    vdim(y0, y1, left - lane * LANE, "outer edges %s" % fmt(m["outer_y"]),
         (left_of(lambda q: abs(q["y"] - q["h"] / 2 - y0) < 1e-6), left_of(lambda q: abs(q["y"] + q["h"] / 2 - y1) < 1e-6)))
    # pitch: on the right (a step along Y) or the bottom (a step along X), between the two pads named in the table
    if m["pitch"]:
        pa, pb = (next(q for q in pads if q["num"] == n) for n in m["pitch_between"])
        txt = "pitch %s" % fmt(m["pitch"])
        if m["pitch_axis"] == "y":
            vdim(pa["y"], pb["y"], right + LANE, txt, (right_of(lambda q: abs(q["y"] - pa["y"]) < 1e-3), right_of(lambda q: abs(q["y"] - pb["y"]) < 1e-3)))
        else:
            hdim(pa["x"], pb["x"], bottom + LANE, txt, (max(Y(q["y"] - q["h"] / 2) for q in pads if abs(q["x"] - pa["x"]) < 1e-3),
                                                         max(Y(q["y"] - q["h"] / 2) for q in pads if abs(q["x"] - pb["x"]) < 1e-3)))
    drills = m["drills"]
    ly = H - 18
    notes = ["black pad = pin 1", "dashed = courtyard"] + (["white circle = drill %s" % ", ".join(fmt(d) for d in drills)] if drills else [])
    for i, t in enumerate(notes):
        a('<text class="small" x="%.1f" y="%.1f">%s</text>' % (12, H - 44 + 12 * i - 12 * (len(notes) - 2), _esc(t)))
    bar = _nice_bar(s)
    bx = W - 20 - bar * s
    a('<line class="dl" x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f"/><line class="dl" x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f"/>'
      '<line class="dl" x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f"/><text class="small" x="%.1f" y="%.1f" style="text-anchor:end">scale bar %s mm</text>' % (
          bx, ly - 3, bx + bar * s, ly - 3, bx, ly - 8, bx, ly + 2, bx + bar * s, ly - 8, bx + bar * s, ly + 2, W - 20, ly + 14, fmt(bar)))
    a("</svg>")
    return "".join(o)


# ---- the page ---------------------------------------------------------------------------------------------------------

CSS = """
:root{color-scheme:light;--ink:#141414;--muted:#555;--rule:#bbb}
*{box-sizing:border-box}
body{margin:0;padding:24px;font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif;color:var(--ink);background:#fff}
h1{font-size:22px;margin:0 0 4px;letter-spacing:-.02em}h2{font-size:17px;margin:0}
p{margin:.3em 0}.muted{color:var(--muted)}
.card{border:1px solid var(--ink);margin:18px 0;padding:14px 16px;break-inside:avoid;page-break-inside:avoid}
.card.check{border:4px solid var(--ink)}
.head{display:flex;justify-content:space-between;gap:12px;align-items:baseline;flex-wrap:wrap}
.badge{background:var(--ink);color:#fff;padding:1px 8px;font-weight:700;letter-spacing:.04em}
.diff{border:2px solid var(--ink);padding:6px 10px;margin:8px 0;font-weight:600}
.cols{display:flex;gap:18px;align-items:flex-start;flex-wrap:wrap;margin-top:8px}
.cols svg{flex:1 1 440px;max-width:100%;height:auto;min-width:300px}
.cols .tbl{flex:1 1 380px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{border:1px solid var(--ink);padding:3px 6px;text-align:left;vertical-align:middle}
th{font-size:12px;background:#eee}td.n{white-space:nowrap}td.blank{min-width:90px;height:26px}td.tick{width:34px;text-align:center}
.box{display:inline-block;width:16px;height:16px;border:1.5px solid var(--ink);vertical-align:middle}
.sign{margin-top:10px;border-top:1px solid var(--ink);padding-top:8px;display:flex;gap:28px;flex-wrap:wrap}
.sign span{flex:1 1 200px;border-bottom:1px solid var(--ink);min-height:22px;color:var(--muted);font-size:12px}
@media print{body{padding:0;font-size:10pt;print-color-adjust:exact;-webkit-print-color-adjust:exact}.card{margin:10px 0}}
"""


def _used_by(parts):
    """parts: [(ref, part dict)] -> list of text lines (one per distinct MPN or value)."""
    groups = {}
    for ref, p in parts:
        key = (p.get("value", ""), p.get("mfr", ""), p.get("mpn", ""), p.get("datasheet", ""))
        groups.setdefault(key, []).append(ref)
    lines = []
    for (val, mfr, mpn, ds), refs in groups.items():
        bits = [", ".join(refs)]
        if val:
            bits.append(val)
        if mfr or mpn:
            bits.append(" ".join(t for t in (mfr, mpn) if t))
        if ds:
            bits.append("datasheet: %s" % ds)
        lines.append(" | ".join(bits))
    return lines


def _card(pkg, kicad_m=None):
    fp, m = pkg["fp"], pkg["measured"]
    check = fp.differs()
    kc = kicad_m is not None
    rows = _rows(m)
    krows = dict(_rows(kicad_m)) if kc else {}
    out = ['<section class="card%s" id="%s">' % (" check" if check else "", _esc(re.sub(r"[^A-Za-z0-9_.-]", "_", pkg["name"])))]
    out.append('<div class="head"><h2>%s</h2>%s</div>' % (_esc(pkg["name"]), '<span class="badge">CHECK</span>' if check else ""))
    out.append('<p class="muted">KiCad library name: %s</p>' % _esc(fp.kicad))
    out.append("<p><b>Pads from:</b> %s</p>" % _esc(fp.check_text()))
    if fp.origin == "library":
        out.append('<p class="muted">%s</p>' % _esc(fp.source))
    elif fp.xcheck is not None:
        out.append('<p class="muted">Compared with KiCad snapshot %s (%s).</p>' % (_esc(fp.xcheck["snapshot"]), _esc(fp.xcheck["library"])))
    if check:
        d = fp.xcheck["max_pad_diff_mm"]
        out.append('<p class="diff">CHECK: %s from KiCad\'s %s. Two plausible land patterns: the datasheet decides. The KiCad column below is measured from KiCad\'s pads.</p>' % (
            "pad numbers or count differ" if d >= 90 else "the generated pads differ by up to %s mm" % fmt(d), _esc(fp.xcheck["library"])))
    out.append("<p><b>Used by:</b> %s</p>" % "<br>".join(_esc(t) for t in _used_by(pkg["parts"])))
    out.append('<div class="cols">' + svg(fp, m) + '<div class="tbl"><table><tr><th>Measured from the pads (mm)</th><th>Value</th>%s<th>Datasheet</th><th>OK</th></tr>' % (
        "<th>KiCad snapshot</th>" if kc else ""))
    for label, val in rows:
        out.append('<tr><td>%s</td><td class="n"><b>%s</b></td>%s<td class="blank"></td><td class="tick"><span class="box"></span></td></tr>' % (
            _esc(label), _esc(val), ('<td class="n">%s</td>' % _esc(krows.get(label, "-"))) if kc else ""))
    out.append("</table></div></div>")
    out.append('<div class="sign"><span>Datasheet and revision</span><span>Checked by</span><span>Date</span></div>')
    out.append("</section>")
    return "\n".join(out)


def page(title, packages, missing=None):
    """One self-contained HTML page. packages: [{name, fp, measured, parts: [(ref, part)]}]."""
    from . import kicadlib
    body = []
    for pkg in packages:
        km = None
        if pkg["fp"].differs():
            ref = kicadlib.lookup_exact(pkg["fp"].xcheck["library"])
            km = measure(ref) if ref is not None else None
        body.append(_card(pkg, km))
    n_check = sum(1 for p in packages if p["fp"].differs())
    head = ["<h1>Footprint review sheet: %s</h1>" % _esc(title),
            '<p class="muted">%d package(s). Drawings are to scale (see each scale bar), not 1:1. Every number in the Value column is measured from the pad '
            'data this board uses. Compare each with the manufacturer\'s land-pattern drawing, write the datasheet value in the blank box, '
            "tick it when it agrees, then sign each package. Pin numbering, pin 1 and the package outline are on the datasheet too.</p>" % len(packages)]
    if n_check:
        head.append('<p class="diff">%d package(s) marked CHECK: the generated pattern differs from KiCad\'s by more than 0.1 mm.</p>' % n_check)
    for name, refs in sorted((missing or {}).items()):
        head.append('<p class="diff">No land pattern for %s (%s): supply one with --footprints; nothing to draw yet.</p>' % (_esc(name), _esc(", ".join(refs))))
    return ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><title>Footprint review sheet: %s</title>'
            '<meta name="viewport" content="width=device-width, initial-scale=1"><style>%s</style></head><body>\n%s\n%s\n</body></html>\n' % (
                _esc(title), CSS, "\n".join(head), "\n".join(body)))


def as_json(packages):
    """{footprint name: {...}}: the measured dimensions and where the pads come from."""
    out = {}
    for p in packages:
        fp = p["fp"]
        out[p["name"]] = {"refs": [r for r, _ in p["parts"]], "kicad_id": fp.kicad, "pads_from": fp.check_text(), "origin": fp.origin,
                          "max_pad_diff_vs_kicad_mm": None if fp.xcheck is None else fp.xcheck["max_pad_diff_mm"], "check": fp.differs(),
                          "measured_mm": p["measured"]}
    return out


def package_list(rows):
    """rows: {name: {"fp": Footprint, "parts": [(ref, part)]}} -> the list page() takes (measured from each footprint)."""
    return [{"name": n, "fp": r["fp"], "parts": r["parts"], "measured": measure(r["fp"])} for n, r in sorted(rows.items())]
