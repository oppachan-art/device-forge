"""Flow through a shape: `forge.py flow design.py --out DIR`.

design.py gives build(p) and, when the part is not itself the fluid, build_fluid(p) (the solid the fluid fills), plus
flow_cases(p), which names the inlet and outlet faces with the region selectors the FEM uses. Each case is meshed with OpenFOAM's snappyHexMesh and solved as steady,
incompressible flow with simpleFoam: laminar below Re 2300, k-omega SST above. It reports the static pressure drop, the flow
through each outlet, the largest velocity, the pressure on any cross-sections asked for (taps) and a picture of a slice.

OpenFOAM is an external program (the Ubuntu or Debian `openfoam` package, or OpenCFD's builds from openfoam.com); without it
the command says how to install it.
"""
import glob
import json
import math
import os
import re
import shutil
import subprocess

import numpy as np

from . import cad, fluid, regions

HINT = ("OpenFOAM with simpleFoam was not found. Install it with `apt-get install openfoam` (Ubuntu, Debian) or from "
        "https://www.openfoam.com, or set DEVICE_FORGE_OPENFOAM to its etc/bashrc. Releases without a simpleFoam solver are "
        "not supported.")
TOOLS = ("blockMesh", "surfaceFeatureExtract", "snappyHexMesh", "checkMesh", "simpleFoam")
CASE_KEYS = ("inlet", "outlet", "flow_ml_min", "velocity_m_s", "fluid", "temp_c", "cell_mm", "cells_across", "taps",
             "turbulence", "slice", "max_iterations", "refine_walls")
MAX_CELLS = 2_000_000
MARKER = ".forge-flow-case"                        # written into every case folder; only a folder that has it is ever deleted
RESERVED = ("inlet", "walls", "domain", "defaultFaces")              # names the case itself uses for patches and surfaces


class OpenFOAMMissing(RuntimeError):
    pass


class FlowError(RuntimeError):
    pass


# ---------------------------------------------------------------- finding OpenFOAM

def _environment(bashrc):
    # set -- : OpenFOAM's bashrc reads the positional parameters as settings, and a path there sends it into a loop
    script = 'rc=$1; set --; source "$rc" >/dev/null 2>&1; env -0'
    out = subprocess.run(["bash", "-c", script, "bash", bashrc], capture_output=True, timeout=60).stdout
    return dict(item.decode(errors="replace").split("=", 1) for item in out.split(b"\0") if b"=" in item)


def find_openfoam():
    """(environment, bashrc) of an installed OpenFOAM that has every tool a case needs, or OpenFOAMMissing."""
    found = [os.environ.get("DEVICE_FORGE_OPENFOAM")]
    if os.environ.get("WM_PROJECT_DIR"):
        found.append(os.path.join(os.environ["WM_PROJECT_DIR"], "etc", "bashrc"))
    found.append("/usr/share/openfoam/etc/bashrc")
    for pattern in ("/usr/lib/openfoam/openfoam*/etc/bashrc", "/opt/openfoam*/etc/bashrc", "/opt/OpenFOAM/OpenFOAM-*/etc/bashrc"):
        found += sorted(glob.glob(pattern), reverse=True)
    for bashrc in found:
        if bashrc and os.path.isfile(bashrc):
            env = _environment(bashrc)
            if all(shutil.which(tool, path=env.get("PATH", "")) for tool in TOOLS):
                return env, bashrc
    raise OpenFOAMMissing(HINT)


# ---------------------------------------------------------------- surfaces of the fluid

def _unit_normals(triangles):
    n = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    return n / np.maximum(np.linalg.norm(n, axis=1), 1e-300)[:, None]


def _areas(triangles):
    return 0.5 * np.linalg.norm(np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]), axis=1)


def outlet_selectors(outlet):
    """{patch name: selector} for the outlet of a case: one selector, or a dict of named selectors."""
    if isinstance(outlet, dict) and outlet and all(isinstance(v, dict) for v in outlet.values()) and not (
            set(outlet) & {"plane", "box", "cyl", "normal", "not", "tol"}):
        bad = [k for k in outlet if not (k.isidentifier() and k not in RESERVED)]
        if bad:
            raise ValueError("outlet names must be words other than %s, got %r" % (", ".join(RESERVED), bad))
        return dict(outlet)
    return {"outlet": outlet}


def surface_patches(solid, inlet, outlets, deflection, tol=1e-4):
    """{patch: (n, 3, 3) triangles in mm, normals outward} from the CAD faces of the solid: inlet, each outlet and walls.
    A face belongs to a patch when the selector picks every one of its triangles."""
    solid.mesh(deflection, 0.15)
    selectors = dict({"inlet": inlet}, **outlets)
    patches = {name: [] for name in list(selectors) + ["walls"]}
    for face in solid.Faces():
        vertices, triangles = face.tessellate(deflection, 0.15)
        if not triangles:
            continue
        points = np.array([[v.x, v.y, v.z] for v in vertices])
        t = points[np.array(triangles)]
        hits = [name for name, sel in selectors.items()
                if regions.mask(t.transpose(2, 1, 0), sel, _unit_normals(t).T, tol).all()]
        if len(hits) > 1:
            raise ValueError("one face matches both %s: make the selectors disjoint" % " and ".join(hits))
        patches[hits[0] if hits else "walls"].extend(t)
    for name, sel in selectors.items():
        if not patches[name]:
            points = np.concatenate([t for t in patches.values() if t]).reshape(-1, 3)    # exact on flat faces
            low, high = np.round(points.min(axis=0), 3) + 0.0, np.round(points.max(axis=0), 3) + 0.0
            raise ValueError("%s %r matched no whole face of the fluid solid, which spans x %.6g..%.6g, y %.6g..%.6g, "
                             "z %.6g..%.6g mm" % ((name, sel) + tuple(v for ax in range(3) for v in (low[ax], high[ax]))))
    return {name: np.array(t) for name, t in patches.items() if len(t)}


def hydraulic_diameter(triangles):
    """(4 A / P in mm, A in mm2) of a flat patch, P being the length of its rim (the edges only one triangle has)."""
    _, index = np.unique(np.round(triangles.reshape(-1, 3), 5), axis=0, return_inverse=True)
    index = np.asarray(index).reshape(-1, 3)
    points = triangles.reshape(-1, 3)
    edges, where = {}, {}
    for t, (a, b, c) in enumerate(index):
        for i, j, k in ((a, b, 0), (b, c, 1), (c, a, 2)):
            key = (min(i, j), max(i, j))
            edges[key] = edges.get(key, 0) + 1
            where[key] = (3 * t + k, 3 * t + (k + 1) % 3)
    rim = sum(np.linalg.norm(points[where[e][0]] - points[where[e][1]]) for e, n in edges.items() if n == 1)
    area = _areas(triangles).sum()
    if not rim > 0:
        raise ValueError("the inlet patch has no rim: it must be an open face, such as the end of a channel")
    return 4.0 * area / rim, area


def interior_point(solid, inlet, cell):
    """A point inside the fluid, a little way in from the inlet, off the faces of the background mesh."""
    import cadquery as cq
    normals = _unit_normals(inlet)
    for i in np.argsort(-_areas(inlet))[:40]:
        for depth in (0.6, 1.1, 0.3, 2.3):
            q = inlet[i].mean(axis=0) - normals[i] * depth * cell + cell * np.array([0.0131, 0.0173, 0.0197])
            if solid.isInside(cq.Vector(*q)):
                return q
    raise ValueError("found no point inside the fluid next to the inlet: is the fluid volume a closed solid?")


def write_stl(path, groups, scale=1e-3):
    """An ASCII STL with one `solid` per patch, scaled from mm to m."""
    with open(path, "w") as f:
        for name, triangles in groups.items():
            f.write("solid %s\n" % name)
            for t, n in zip(triangles * scale, _unit_normals(triangles)):
                f.write(" facet normal %.6g %.6g %.6g\n  outer loop\n" % tuple(n))
                f.write("".join("   vertex %.9g %.9g %.9g\n" % tuple(v) for v in t))
                f.write("  endloop\n endfacet\n")
            f.write("endsolid %s\n" % name)


# ---------------------------------------------------------------- the case on disk

def _foam(case, path, body, cls="dictionary"):
    full = os.path.join(case, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w") as f:
        f.write("FoamFile\n{\n    version 2.0;\n    format ascii;\n    class %s;\n    object %s;\n}\n\n%s\n"
                % (cls, os.path.basename(path), body))


def _vec(v):
    return "(%.9g %.9g %.9g)" % tuple(v)


def _field(case, name, cls, dimensions, internal, patches):
    body = "dimensions %s;\ninternalField uniform %s;\nboundaryField\n{\n" % (dimensions, internal)
    body += "".join("    %s\n    {\n        %s\n    }\n" % (patch, entry) for patch, entry in patches)
    _foam(case, "0/" + name, body + "}", cls)


def write_control(case, end, interval):
    """controlDict: go on from the latest result to iteration `end`. No function objects: in Ubuntu 24.04's OpenFOAM 1912 each
    one stops the solver with a FATAL IO ERROR ("sha1"), so results are read from the fields and the mesh instead."""
    _foam(case, "system/controlDict", "application simpleFoam;\nstartFrom latestTime;\nstartTime 0;\nstopAt endTime;\n"
          "endTime %d;\ndeltaT 1;\nwriteControl timeStep;\nwriteInterval %d;\npurgeWrite 2;\nwriteFormat ascii;\n"
          "writePrecision 8;\nrunTimeModifiable false;" % (end, interval))


def write_case(case, patches, cell, inside, nu, flow_m3_s, turbulence, iterations, refine_walls, velocity, length):
    """Write the OpenFOAM case: background box, snappyHexMesh, fields, turbulence model and solver settings."""
    names = list(patches)
    outlets = [n for n in names if n not in ("inlet", "walls")]
    surfaces = os.path.join(case, "constant", "triSurface")
    os.makedirs(surfaces, exist_ok=True)
    for name, t in patches.items():
        write_stl(os.path.join(surfaces, name + ".stl"), {name: t})
    write_stl(os.path.join(surfaces, "domain.stl"), patches)

    everything = np.concatenate(list(patches.values())).reshape(-1, 3)
    low, high = everything.min(axis=0) - 2.37 * cell, everything.max(axis=0) + 2.37 * cell
    count = np.ceil((high - low) / cell).astype(int)
    if np.prod(count.astype(float)) > 4 * MAX_CELLS:
        raise ValueError("the background mesh would have %.1f million cells of %.3g mm: give a larger cell_mm"
                         % (np.prod(count.astype(float)) / 1e6, cell))
    high = low + count * cell
    corners = [(x, y, z) for z in (low[2], high[2]) for y, xs in ((low[1], (low[0], high[0])), (high[1], (high[0], low[0]))) for x in xs]
    _foam(case, "system/blockMeshDict",
          "scale 0.001;\nvertices\n(\n%s\n);\nblocks ( hex (0 1 2 3 4 5 6 7) (%d %d %d) simpleGrading (1 1 1) );\n"
          "edges ();\nboundary ();\nmergePatchPairs ();" % ("\n".join("    " + _vec(c) for c in corners), *count))

    _foam(case, "system/surfaceFeatureExtractDict", "".join(
        "%s.stl\n{\n    extractionMethod extractFromSurface;\n    extractFromSurfaceCoeffs { includedAngle 150; }\n"
        "    writeObj no;\n}\n" % n for n in names + ["domain"]))

    walls = "(%d %d)" % (refine_walls, refine_walls)
    _foam(case, "system/snappyHexMeshDict", """castellatedMesh true;
snap true;
addLayers false;
geometry
{
%s
}
castellatedMeshControls
{
    maxLocalCells %d;
    maxGlobalCells %d;
    minRefinementCells 0;
    nCellsBetweenLevels 3;
    features ( { file "domain.eMesh"; level 0; } );
    refinementSurfaces
    {
%s
    }
    resolveFeatureAngle 30;
    refinementRegions {}
    locationInMesh %s;
    allowFreeStandingZoneFaces true;
}
snapControls
{
    nSmoothPatch 3;
    tolerance 2.0;
    nSolveIter 100;
    nRelaxIter 5;
    nFeatureSnapIter 10;
    implicitFeatureSnap false;
    explicitFeatureSnap true;
    multiRegionFeatureSnap false;
}
addLayersControls
{
    relativeSizes true;
    layers {}
    expansionRatio 1.2;
    finalLayerThickness 0.5;
    minThickness 0.1;
    nGrow 0;
    featureAngle 130;
    nRelaxIter 5;
    nSmoothSurfaceNormals 1;
    nSmoothNormals 3;
    nSmoothThickness 10;
    maxFaceThicknessRatio 0.5;
    maxThicknessToMedialRatio 0.3;
    minMedianAxisAngle 90;
    nBufferCellsNoExtrude 0;
    nLayerIter 50;
}
meshQualityControls
{
    #includeEtc "caseDicts/meshQualityDict"
    nSmoothScale 4;
    errorReduction 0.75;
}
mergeTolerance 1e-6;""" % (
        "\n".join("    %s.stl { type triSurfaceMesh; name %s; }" % (n, n) for n in names), MAX_CELLS, 2 * MAX_CELLS,
        "\n".join("        %s { level %s; patchInfo { type %s; } }" % (n, walls if n == "walls" else "(0 0)",
                                                                  "wall" if n == "walls" else "patch") for n in names),
        _vec(inside * 1e-3)))
    _foam(case, "system/meshQualityDict", '#includeEtc "caseDicts/meshQualityDict"')

    write_control(case, iterations, iterations)

    turbulent = turbulence != "laminar"
    _foam(case, "system/fvSchemes", """ddtSchemes { default steadyState; }
gradSchemes { default Gauss linear; limited cellLimited Gauss linear 1; grad(U) $limited; }
divSchemes
{
    default none;
    div(phi,U) bounded Gauss linearUpwind limited;
    div(phi,k) bounded Gauss limitedLinear 1;
    div(phi,omega) bounded Gauss limitedLinear 1;
    div((nuEff*dev2(T(grad(U))))) Gauss linear;
}
laplacianSchemes { default Gauss linear limited corrected 0.5; }
interpolationSchemes { default linear; }
snGradSchemes { default limited corrected 0.5; }
wallDist { method meshWave; }""")
    _foam(case, "system/fvSolution", """solvers
{
    p { solver GAMG; smoother GaussSeidel; tolerance 1e-12; relTol 0.05; }
    "(U|k|omega)" { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-12; relTol 0.1; }
}
SIMPLE
{
    consistent yes;
    nNonOrthogonalCorrectors 1;
    residualControl { p 1e-5; U 1e-6; "(k|omega)" 1e-5; }
}
relaxationFactors { equations { U 0.9; "(k|omega)" 0.7; } }""")
    _foam(case, "constant/transportProperties", "transportModel Newtonian;\nnu nu [0 2 -1 0 0 0 0] %.9g;" % nu)
    _foam(case, "constant/turbulenceProperties", "simulationType laminar;" if not turbulent else
          "simulationType RAS;\nRAS { RASModel kOmegaSST; turbulence on; printCoeffs off; }")

    # fields: a patch not listed (an empty leftover of the background box) takes the ".*" entry
    u = [('".*"', "type noSlip;"), ("inlet", "type flowRateInletVelocity; volumetricFlowRate constant %.9g; value uniform (0 0 0);" % flow_m3_s)]
    u += [(n, "type pressureInletOutletVelocity; value uniform (0 0 0);") for n in outlets]
    p = [('".*"', "type zeroGradient;")] + [(n, "type fixedValue; value uniform 0;") for n in outlets]
    _field(case, "U", "volVectorField", "[0 1 -1 0 0 0 0]", "(0 0 0)", u)
    _field(case, "p", "volScalarField", "[0 2 -2 0 0 0 0]", "0", p)
    if turbulent:
        k = 1.5 * (0.05 * velocity) ** 2                       # 5% intensity, mixing length 7% of the hydraulic diameter
        omega = math.sqrt(k) / (0.09 ** 0.25 * 0.07 * length)
        outflow = "type inletOutlet; inletValue uniform %.9g; value uniform %.9g;"
        _field(case, "k", "volScalarField", "[0 2 -2 0 0 0 0]", "%.9g" % k,
               [('".*"', "type kqRWallFunction; value uniform %.9g;" % k), ("inlet", "type fixedValue; value uniform %.9g;" % k)]
               + [(n, outflow % (k, k)) for n in outlets])
        _field(case, "omega", "volScalarField", "[0 0 -1 0 0 0 0]", "%.9g" % omega,
               [('".*"', "type omegaWallFunction; value uniform %.9g;" % omega), ("inlet", "type fixedValue; value uniform %.9g;" % omega)]
               + [(n, outflow % (omega, omega)) for n in outlets])
        _field(case, "nut", "volScalarField", "[0 2 -1 0 0 0 0]", "0",
               [('".*"', "type nutUSpaldingWallFunction; value uniform 0;")] + [(n, "type calculated; value uniform 0;") for n in ["inlet"] + outlets])


# ---------------------------------------------------------------- running

def _run(env, case, *command, timeout=3600):
    """Run one OpenFOAM tool in the case folder, adding to its log (simpleFoam runs several times: one log for all)."""
    log = os.path.join(case, "log." + command[0])
    with open(log, "a") as f:
        code = subprocess.run(list(command), cwd=case, env=env, stdout=f, stderr=subprocess.STDOUT, timeout=timeout).returncode
    with open(log, errors="replace") as f:
        text = f.read()
    if code != 0 or "FOAM FATAL" in text:
        start = text.find("FOAM FATAL")
        raise FlowError("%s failed (%s). %s" % (command[0], log, text[start:start + 800] if start >= 0 else text[-800:]))
    return text


# ---------------------------------------------------------------- reading OpenFOAM's ascii files

def _foam_body(path):
    """A file's text after its FoamFile header, without comments."""
    with open(path, errors="replace") as f:
        text = re.sub(r"/\*.*?\*/|//[^\n]*", " ", f.read(), flags=re.S)
    return text[text.index("}", text.index("FoamFile")) + 1:]


def _numbers(text):
    return np.array(text.replace("(", " ").replace(")", " ").split(), float)


def _list(path):
    """What is inside the outer brackets of a file that holds one list."""
    body = _foam_body(path)
    return body[body.index("(") + 1:body.rindex(")")]


def read_mesh(case):
    """{points, faces, owner, neighbour, patches: {name: (start, count)}} of the finished mesh."""
    folder = os.path.join(case, "constant", "polyMesh")
    boundary = _foam_body(os.path.join(folder, "boundary"))
    return {"points": _numbers(_list(os.path.join(folder, "points"))).reshape(-1, 3),
            "faces": [np.array(m.split(), int) for m in re.findall(r"\d+\(([^()]*)\)", _list(os.path.join(folder, "faces")))],
            "owner": _numbers(_list(os.path.join(folder, "owner"))).astype(int),
            "neighbour": _numbers(_list(os.path.join(folder, "neighbour"))).astype(int),
            "patches": {name: (int(start), int(count)) for name, count, start in
                        re.findall(r"(\w+)\s*\{[^{}]*?nFaces\s+(\d+);\s*startFace\s+(\d+);", boundary)}}


def face_geometry(points, faces):
    """Area vectors (out of the owner cell) and centres of the faces."""
    area, centre = np.zeros((len(faces), 3)), np.zeros((len(faces), 3))
    sizes = np.array([len(f) for f in faces])
    for k in np.unique(sizes):
        ids = np.flatnonzero(sizes == k)
        v = points[np.array([faces[i] for i in ids])]                  # (faces, k corners, 3)
        middle, w = v.mean(axis=1, keepdims=True), np.roll(v, -1, axis=1)
        parts = 0.5 * np.cross(w - v, middle - v)                       # one triangle per edge
        size = np.linalg.norm(parts, axis=2)
        area[ids] = parts.sum(axis=1)
        centre[ids] = (size[..., None] * (v + w + middle) / 3.0).sum(axis=1) / np.maximum(size.sum(axis=1), 1e-300)[:, None]
    return area, centre


def cell_geometry(area, centre, owner, neighbour):
    """Volumes and centres of the cells, from a pyramid on every face."""
    cells, inner = owner.max() + 1, len(neighbour)
    apex, faces_of = np.zeros((cells, 3)), np.zeros(cells)
    for ids, f in ((owner, slice(None)), (neighbour, slice(inner))):
        np.add.at(apex, ids, centre[f])
        np.add.at(faces_of, ids, 1)
    apex /= faces_of[:, None]
    volume, middle = np.zeros(cells), np.zeros((cells, 3))
    for ids, f, sign in ((owner, slice(None), 1.0), (neighbour, slice(inner), -1.0)):
        v = sign * np.einsum("ij,ij->i", area[f], centre[f] - apex[ids]) / 3.0
        np.add.at(volume, ids, v)
        np.add.at(middle, ids, v[:, None] * (0.75 * centre[f] + 0.25 * apex[ids]))
    return volume, middle / volume[:, None]


def _value_after(text, start, count, width):
    """The values written from text[start:] as `uniform x;` or `nonuniform List<...> n ( ... );`."""
    rest = text[start:]
    m = re.match(r"\s*uniform\s+(\([^)]*\)|[^;\s]+)\s*;", rest)
    if m:
        one = _numbers(m.group(1))
        return np.tile(one, (count, 1)) if width > 1 else np.full(count, one[0])
    m = re.match(r"\s*nonuniform\s+List<\w+>\s*(\d+)\s*\(", rest)
    if not m:
        raise FlowError("cannot read the field values %r" % rest[:60])
    end = re.compile(r"\)\s*;").search(rest, m.end())
    values = _numbers(rest[m.end():end.start()])
    return values.reshape(-1, width) if width > 1 else values


def read_field(path, mesh, width):
    """(cell values, {patch: face values}) of a field file; a patch without values (zero gradient, no slip) takes the cells'."""
    body = _foam_body(path)
    internal = body.index("internalField") + len("internalField")
    cells = _value_after(body, internal, mesh["owner"].max() + 1, width)
    boundary = body[body.index("boundaryField"):]
    patches = {}
    for name, (start, count) in mesh["patches"].items():
        if not count:                                                  # an empty leftover of the background box
            patches[name] = cells[:0]
            continue
        found = re.search(r"\b%s\s*\{" % re.escape(name), boundary)
        block = boundary[found.end():boundary.index("}", found.end())] if found else ""
        value = re.search(r"\bvalue\s+", block)
        if value:
            patches[name] = _value_after(block, value.end(), count, width)
        else:
            patches[name] = cells[mesh["owner"][start:start + count]]
    return cells, patches


def time_folders(case):
    """The written time folders of a case after 0, oldest first."""
    times = []
    for name in os.listdir(case):
        try:
            if float(name) > 0:
                times.append((float(name), name))
        except ValueError:
            pass
    return [os.path.join(case, name) for _, name in sorted(times)]


def plane_average(values, centres, volumes, axis, at, width):
    """The mean of a cell quantity on the cross-section axis = at, from a straight line fitted through the cells within width."""
    near = np.abs(centres[:, axis] - at) <= width
    if not near.any():
        raise FlowError("no fluid at %s = %g mm" % ("xyz"[axis], at * 1e3))
    x, w, y = centres[near, axis] - at, volumes[near], values[near]
    if np.ptp(x) < 0.3 * width:
        return float(np.sum(w * y) / np.sum(w))
    matrix = np.vstack([np.ones_like(x), x]).T * np.sqrt(w)[:, None]
    return float(np.linalg.lstsq(matrix, y * np.sqrt(w), rcond=None)[0][0])


def _picture(png, centres, speed, axis, at, cell, title):
    """Speed on the cross-section axis = at, drawn from the cells the plane passes through."""
    layer = np.abs(centres[:, axis] - at) <= 0.5 * cell * 1.01
    if layer.sum() < 3:
        return None
    from matplotlib.tri import Triangulation
    from .render import _plt
    plt = _plt()[0]
    axes = [i for i in range(3) if i != axis]
    key = np.round(centres[layer][:, axes] / (0.4 * cell)).astype(int)      # one point per column of cells
    _, first, index = np.unique(key, axis=0, return_index=True, return_inverse=True)
    index = np.asarray(index).ravel()
    xy = centres[layer][first][:, axes] * 1e3
    value = np.bincount(index, weights=speed[layer]) / np.bincount(index)
    try:
        tri = Triangulation(xy[:, 0], xy[:, 1])
    except (ValueError, RuntimeError):                                        # all the points on one line
        return None
    corners = xy[tri.triangles]
    longest = np.max([np.linalg.norm(corners[:, i] - corners[:, (i + 1) % 3], axis=1) for i in range(3)], axis=0)
    tri.set_mask(longest > 2.5 * cell * 1e3)                                  # no bridging across walls
    span = np.ptp(xy, axis=0)
    stretched = max(span) > 8 * min(span)                    # a long channel is unreadable to scale
    height = 3.6 if stretched else min(max(10.0 * span[1] / max(span[0], 1e-9), 2.8), 9.0)
    fig, ax = plt.subplots(figsize=(11, height), dpi=130)
    image = ax.tricontourf(tri, value, levels=np.linspace(0.0, max(value.max(), 1e-12), 24), cmap="viridis")
    ax.set_aspect("auto" if stretched else "equal")
    ax.set_xlabel("%s (mm)" % "xyz"[axes[0]])
    ax.set_ylabel("%s (mm)" % "xyz"[axes[1]])
    ax.set_title(title + (" (not to scale)" if stretched else ""))
    fig.colorbar(image, ax=ax, label="speed (m/s)", shrink=0.8, format="%.3g")
    fig.tight_layout()
    fig.savefig(png)
    plt.close(fig)
    return png


class Results:
    """Reads what simpleFoam wrote for one meshed case: pressures (Pa, relative to the outlets), flows (m3/s), speed, taps."""

    def __init__(self, case, rho):
        self.case, self.rho = case, rho
        self.mesh = read_mesh(case)
        self.area, face_centre = face_geometry(self.mesh["points"], self.mesh["faces"])
        self.volume, self.centre = cell_geometry(self.area, face_centre, self.mesh["owner"], self.mesh["neighbour"])

    def latest(self, name, width):
        folders = time_folders(self.case)
        if not folders:
            raise FlowError("simpleFoam wrote no results: see %s" % os.path.join(self.case, "log.simpleFoam"))
        return read_field(os.path.join(folders[-1], name), self.mesh, width)

    def pressure_drop(self):
        """Area-average static pressure on the inlet; the outlets are held at zero."""
        _, patches = self.latest("p", 1)
        start, count = self.mesh["patches"]["inlet"]
        weight = np.linalg.norm(self.area[start:start + count], axis=1)
        return self.rho * float(np.sum(weight * patches["inlet"]) / weight.sum())

    def report(self, outlets, taps, cell):
        p, _ = self.latest("p", 1)
        u, _ = self.latest("U", 3)
        _, phi = self.latest("phi", 1)
        speed = np.linalg.norm(u, axis=1)
        return {"pressure_drop_pa": self.pressure_drop(), "max_velocity_m_s": float(speed.max()), "speed": speed,
                "flows": {name: float(np.sum(phi[name])) for name in ["inlet"] + outlets},
                "taps_pa": [self.rho * plane_average(p, self.centre, self.volume, int(np.argmax(n)), float(point @ n) * 1e-3,
                                                     cell * 1e-3) for point, n in taps]}


def _plane(spec, what):
    """{"axis": "x", "at": 40} -> (point, unit normal)."""
    if not (isinstance(spec, dict) and spec.get("axis") in ("x", "y", "z") and "at" in spec):
        raise ValueError('%s must be {"axis": "x", "y" or "z", "at": position in mm}, got %r' % (what, spec))
    axis = "xyz".index(spec["axis"])
    point, normal = np.zeros(3), np.zeros(3)
    point[axis], normal[axis] = float(spec["at"]), 1.0
    return point, normal


def _fresh_folder(folder):
    """An empty folder for a case. A folder this command made before is replaced; anything else is left alone, an
    OpenFOAM case set up by hand included."""
    if os.path.isfile(os.path.join(folder, MARKER)):
        shutil.rmtree(folder)
    if os.path.exists(folder) and (not os.path.isdir(folder) or os.listdir(folder)):
        raise ValueError("%s is already there and was not made by forge flow: choose another --out" % folder)
    os.makedirs(folder, exist_ok=True)
    open(os.path.join(folder, MARKER), "w").close()
    return folder


def _whole(case, name, key, default, low, high):
    value = case.get(key, default)
    if not (isinstance(value, (int, float)) and low <= value <= high and value == int(value)):
        raise ValueError("flow case %s: %s must be a whole number from %d to %d, got %r" % (name, key, low, high, value))
    return int(value)


def run_case(solid, name, case, out, env, cells=None):
    """Mesh and solve one flow case in out/<name>/ and return its result."""
    unknown = set(case) - set(CASE_KEYS)
    if unknown or "inlet" not in case or "outlet" not in case:
        raise ValueError("flow case %s needs inlet and outlet, and takes only %s%s" %
                         (name, ", ".join(CASE_KEYS), "; unknown: %s" % ", ".join(sorted(unknown)) if unknown else ""))
    if (case.get("flow_ml_min") is None) == (case.get("velocity_m_s") is None):
        raise ValueError("flow case %s: give exactly one of flow_ml_min and velocity_m_s (mean inlet velocity)" % name)
    if os.path.basename(name) != name or name in ("", ".", ".."):
        raise ValueError("flow case name %r: it becomes a folder name, so it cannot hold a path" % name)
    iterations = _whole(case, name, "max_iterations", 2000, 10, 100000)
    refine = _whole(case, name, "refine_walls", 0, 0, 4)
    medium = str(case.get("fluid", "water")).lower()
    properties = fluid.properties(medium, float(case.get("temp_c", 20.0)))
    outlets = outlet_selectors(case["outlet"])

    bb = solid.BoundingBox()
    size = np.array([bb.xlen, bb.ylen, bb.zlen])
    patches = surface_patches(solid, case["inlet"], outlets, max(1e-4 * size.max(), 1e-3))
    diameter, area = hydraulic_diameter(patches["inlet"])
    across = _whole({"cells_across": cells} if cells else case, name, "cells_across", 12, 4, 200)
    cell = float(case["cell_mm"]) if case.get("cell_mm") is not None and not cells else diameter / across
    if not cell > 0:
        raise ValueError("flow case %s: cell_mm must be positive" % name)
    estimate = solid.Volume() / cell ** 3
    if estimate > MAX_CELLS:
        raise ValueError("flow case %s: about %.1f million cells of %.3g mm; give cell_mm of at least %.3g"
                         % (name, estimate / 1e6, cell, (solid.Volume() / MAX_CELLS) ** (1.0 / 3.0)))

    velocity = case.get("velocity_m_s")
    flow_m3_s = float(case["flow_ml_min"]) * 1e-6 / 60.0 if velocity is None else float(velocity) * area * 1e-6
    if not flow_m3_s > 0:
        raise ValueError("flow case %s: the flow must be positive" % name)
    velocity = flow_m3_s / (area * 1e-6)
    reynolds = velocity * diameter * 1e-3 / properties["nu"]
    turbulence = case.get("turbulence", "auto")
    if turbulence not in ("auto", "laminar", "kOmegaSST"):
        raise ValueError("turbulence must be auto, laminar or kOmegaSST, got %r" % (turbulence,))
    if turbulence == "auto":
        turbulence = "laminar" if reynolds < 2300.0 else "kOmegaSST"
    warnings = []
    if 2000.0 < reynolds < 4000.0:
        warnings.append("Re %.0f is near the change from laminar to turbulent flow: neither model is reliable there" % reynolds)
    if medium == "air" and velocity > 70.0:
        warnings.append("above about 70 m/s air compresses noticeably; this solves it as incompressible")

    taps = [_plane(t, "a tap") for t in case.get("taps", [])]
    if case.get("slice") is None:                    # a cross-section through the middle, seen along the thinnest side
        thin = int(np.argmin(size))
        slice_plane = (np.array([bb.center.x, bb.center.y, bb.center.z]), np.eye(3)[thin])
    else:
        slice_plane = _plane(case["slice"], "slice")

    folder = _fresh_folder(os.path.join(out, name))
    inside = interior_point(solid, patches["inlet"], cell)
    write_case(folder, patches, cell, inside, properties["nu"], flow_m3_s, turbulence, iterations,
               refine, velocity, diameter * 1e-3)
    _run(env, folder, "blockMesh")
    _run(env, folder, "surfaceFeatureExtract")
    _run(env, folder, "snappyHexMesh", "-overwrite")
    check = _run(env, folder, "checkMesh")
    n_cells = next((int(line.split()[1]) for line in check.splitlines() if line.strip().startswith("cells:")), 0)
    if "Failed" in check and "mesh checks" in check:
        warnings.append("checkMesh found problems with the mesh (%s): treat the result with care" % os.path.join(folder, "log.checkMesh"))
    outlet_names = [n for n in patches if n not in ("inlet", "walls")]
    read = Results(folder, properties["rho"])
    chunk = max(iterations // 10, 1)
    done, ran, converged, drops = 0, 0, False, []
    while done < iterations and not converged:
        done += chunk
        write_control(folder, done, chunk)
        log = _run(env, folder, "simpleFoam")
        stopped = re.search(r"SIMPLE solution converged in (\d+) iterations", log)
        ran = int(stopped.group(1)) if stopped else done
        drops.append(read.pressure_drop())
        steady = len(drops) > 1 and abs(drops[-1] - drops[-2]) <= 0.001 * max(abs(drops[-1]), 1e-12)
        converged = bool(stopped) or steady        # the residuals are small, or the answer has stopped moving
    r = read.report(outlet_names, taps, cell)
    filled = 100.0 * float(read.volume.sum()) / (solid.Volume() * 1e-9)
    if abs(filled - 100.0) > 3.0:
        warnings.append("the mesh holds %.1f%% of the volume drawn: passages or features smaller than a cell of %.3g mm are lost; "
                        "give a smaller cell_mm" % (filled, cell))
    axis = int(np.argmax(slice_plane[1]))
    picture = _picture(os.path.join(out, "flow_%s.png" % name), read.centre, r["speed"], axis, float(slice_plane[0][axis]) * 1e-3,
                       cell * 1e-3, "%s: speed on a cross-section" % name)
    flows = r["flows"]
    out_total = sum(flows[n] for n in outlet_names)
    imbalance = abs(flows["inlet"] + out_total) / flow_m3_s * 100.0
    drop = r["pressure_drop_pa"]
    if not converged:
        warnings.append("not converged after %d iterations: the pressure drop still moves (%.4g to %.4g Pa over the last %d)"
                        % (ran, drops[-2] if len(drops) > 1 else drops[-1], drops[-1], chunk))
    if imbalance > 1.0:
        warnings.append("the outlets carry %.1f%% more or less than the inlet supplies" % imbalance)
    if any(flows[n] < 0 for n in outlet_names):
        warnings.append("flow enters through %s: move the outlet further from the last bend or step"
                        % ", ".join(n for n in outlet_names if flows[n] < 0))
    return {"reynolds": reynolds, "regime": "laminar" if turbulence == "laminar" else "turbulent (k-omega SST)",
            "flow_ml_min": flow_m3_s * 6e7, "inlet_velocity_m_s": velocity, "hydraulic_diameter_mm": diameter,
            "cells": n_cells, "cell_mm": cell, "iterations": ran, "converged": converged,
            "pressure_drop_pa": drop, "taps_pa": r["taps_pa"],
            "outlet_split_pct": {n: 100.0 * flows[n] / out_total for n in outlet_names} if out_total else {},
            "mass_imbalance_pct": imbalance, "mesh_volume_pct": filled, "max_velocity_m_s": r["max_velocity_m_s"],
            "warnings": warnings, "picture": picture, "case_dir": folder}


def run(design, params, out, only=None, cells=None, env=None):
    """Every flow case of design.py (or those named in only). Returns {"cases": {name: result}}."""
    env = find_openfoam()[0] if env is None else env
    module = cad.load_design(design)
    if not hasattr(module, "flow_cases"):
        raise ValueError("%s has no flow_cases(p): see references/simulation-playbook.md, section 2" % design)
    p = cad.default_params(module)
    unknown = sorted(set(params or {}) - set(p)) if p else []
    warnings = ["parameter(s) %s are not in PARAMS of this design, so they may change nothing; it has: %s"
                % (", ".join(unknown), ", ".join(p))] if unknown else []
    p.update(params or {})
    solid, n = cad.to_solid(getattr(module, "build_fluid", module.build)(p))
    if n != 1:
        raise ValueError("the fluid volume is %d separate solids: flow needs one connected volume" % n)
    solid = solid.Solids()[0]
    cases = module.flow_cases(p)
    if not cases:
        raise ValueError("flow_cases(p) of %s returned no cases" % design)
    if only:
        missing = set(only) - set(cases)
        if missing:
            raise ValueError("no flow case named %s; there are %s" % (", ".join(sorted(missing)), ", ".join(cases)))
        cases = {k: cases[k] for k in only}
    os.makedirs(out, exist_ok=True)
    results = {"design": os.path.abspath(design), "params": p, "warnings": warnings,
               "cases": {name: run_case(solid, name, case, out, env, cells) for name, case in cases.items()}}
    with open(os.path.join(out, "flow.json"), "w") as f:
        json.dump(results, f, indent=2, default=float)
    return results


def main(argv):
    import argparse
    from .cli import _params
    ap = argparse.ArgumentParser(prog="forge flow", description="flow through a shape, solved by OpenFOAM: pressure drop, flow split, "
                                 "velocity picture (design.py gives build(p), build_fluid(p) if the part is not the fluid, and flow_cases(p))")
    ap.add_argument("design")
    ap.add_argument("--out", required=True, help="folder for the OpenFOAM cases, the pictures and flow.json")
    ap.add_argument("--case", action="append", help="run only this case (repeatable)")
    ap.add_argument("--cells", type=int, help="cells across the inlet, overriding the cases (to check the mesh)")
    ap.add_argument("--params", help="JSON file of parameter overrides")
    ap.add_argument("--set", nargs="*", metavar="k=v", help="parameter overrides, e.g. --set d=6")
    a = ap.parse_args(argv)
    try:
        results = run(a.design, _params(a), a.out, a.case, a.cells)
    except OpenFOAMMissing as error:
        print("forge flow: %s" % error)
        return 2
    except (ValueError, TypeError, KeyError, AttributeError, OSError, FlowError, subprocess.TimeoutExpired) as error:
        print("forge flow: %s: %s" % (type(error).__name__, error))
        return 2
    for w in results["warnings"]:
        print("WARNING: " + w)
    bad = False
    for name, r in results["cases"].items():
        print("%s: %s, Re %.0f, %s cells of %.3g mm, %d iterations%s" % (
            name, r["regime"], r["reynolds"], format(r["cells"], ","), r["cell_mm"], r["iterations"],
            "" if r["converged"] else " (NOT CONVERGED)"))
        print("  pressure drop %.4g Pa at %.4g mL/min; largest speed %.3g m/s" % (r["pressure_drop_pa"], r["flow_ml_min"], r["max_velocity_m_s"]))
        if len(r["outlet_split_pct"]) > 1:
            print("  outlets: " + ", ".join("%s %.1f%%" % kv for kv in r["outlet_split_pct"].items()))
        if r["taps_pa"]:
            print("  taps: " + ", ".join("%.4g Pa" % v for v in r["taps_pa"]))
        for w in r["warnings"]:
            print("  WARNING: " + w)
        if r["picture"]:
            print("  picture: " + r["picture"])
        bad = bad or not r["converged"] or r["mass_imbalance_pct"] > 1.0 or abs(r["mesh_volume_pct"] - 100.0) > 10.0
    print("wrote " + os.path.join(a.out, "flow.json"))
    return 1 if bad else 0
