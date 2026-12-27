"""Capability check and installer. Run first in every new sandbox: `python3 scripts/forge.py doctor --install`."""
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request

# import name -> pip requirement
PIP = {
    "numpy": "numpy", "scipy": "scipy", "matplotlib": "matplotlib", "trimesh": "trimesh",
    "cadquery": "cadquery", "skfem": "scikit-fem", "tetgen": "tetgen", "pytetwild": "pytetwild==0.2.3",
    "shapely": "shapely", "kiutils": "kiutils", "gerbonara": "gerbonara", "meshio": "meshio", "rtree": "rtree",
    "markdown_it": "markdown-it-py", "PIL": "Pillow",
}
NEEDED_FOR = {
    "numpy": "everything", "scipy": "everything", "matplotlib": "plots", "trimesh": "meshing",
    "cadquery": "CAD", "skfem": "FEM solver", "tetgen": "meshing (primary)", "pytetwild": "meshing (fallback)",
    "shapely": "PCB router/DRC", "kiutils": "KiCad file export", "gerbonara": "Gerber check/preview",
    "meshio": "VTU export (optional)", "rtree": "wall measurements in learn study",
    "markdown_it": "engineering reports", "PIL": "report figures",
}
# Capabilities of external programs that setup does not install (CalculiX, KiCad, OpenFOAM): reported, never required.
OPTIONAL = ("nonlinear_impact", "kicad_check", "flow")
FORGE_HOME = os.path.expanduser("~/.forge")


def _importable(mod):
    """Import in a subprocess: a broken native library must not take the doctor down with it."""
    if importlib.util.find_spec(mod) is None:
        return False, "not installed"
    code = "import %s" % mod
    timeout = 300 if mod == "cadquery" else 120
    try:
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"import timed out after {timeout} seconds"
    if r.returncode == 0:
        return True, ""
    return False, (r.stderr.strip().splitlines() or ["import failed"])[-1][:160]


def find_ngspice():
    for cand in (os.environ.get("NGSPICE"), shutil.which("ngspice"),
                 os.path.join(FORGE_HOME, "env", "bin", "ngspice"),
                 os.path.join(os.getenv("DEVICE_FORGE_RUNTIME", os.path.join(FORGE_HOME, "device-forge-runtime")),
                              "spice", "Library", "bin", "ngspice.exe")):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def _pip(args):
    base = [sys.executable, "-m", "pip", "install", "-q"]
    for extra in (["--break-system-packages"], []):
        r = subprocess.run(base + extra + args, capture_output=True, text=True)
        if r.returncode == 0:
            return True, ""
        err = r.stderr
    return False, err.strip().splitlines()[-1][:200] if err.strip() else "pip failed"


def install_ngspice():
    """ngspice from conda-forge via a throw-away micromamba (pip has no ngspice binary)."""
    machine = platform.machine().lower()
    plat = {"x86_64": "linux-64", "amd64": "linux-64", "aarch64": "linux-aarch64", "arm64": "linux-aarch64"}.get(machine)
    if not plat or platform.system() != "Linux":
        return False, "automatic ngspice install only supports Linux (install ngspice with your package manager)"
    os.makedirs(FORGE_HOME, exist_ok=True)
    mm = os.path.join(FORGE_HOME, "bin", "micromamba")
    try:
        if not os.path.isfile(mm):
            url = "https://conda.anaconda.org/conda-forge/%s/micromamba-2.10.0-0.tar.bz2" % plat
            tmp = os.path.join(FORGE_HOME, "mm.tar.bz2")
            urllib.request.urlretrieve(url, tmp)
            with tarfile.open(tmp, "r:bz2") as tf:
                member = tf.getmember("bin/micromamba")
                tf.extract(member, FORGE_HOME)
            os.remove(tmp)
        env = dict(os.environ, MAMBA_ROOT_PREFIX=os.path.join(FORGE_HOME, "mamba_root"))
        ca = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
        if ca and os.path.isfile(ca):
            env["MAMBA_SSL_VERIFY"] = ca
        r = subprocess.run([mm, "create", "-y", "-q", "-p", os.path.join(FORGE_HOME, "env"), "-c", "conda-forge",
                            "--override-channels", "ngspice"], capture_output=True, text=True, env=env, timeout=900)
        if r.returncode != 0:
            return False, (r.stderr or r.stdout).strip()[-200:]
    except Exception as exc:  # noqa: BLE001
        return False, "%s: %s" % (type(exc).__name__, exc)
    return (find_ngspice() is not None), ""


def _version():
    """Skill version from the VERSION file next to SKILL.md ('unknown' if it is missing)."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "VERSION")) as f:
            return f.read().strip() or "unknown"
    except OSError:
        return "unknown"


def find_ccx():
    """CalculiX executable (optional: nonlinear and impact cases), or None. Mirrors ccx.find_ccx without importing numpy."""
    env = os.environ.get("DEVICE_FORGE_CCX")
    if env and os.path.exists(env):
        return env
    for name in ("ccx", "ccx_2.21", "ccx_2.20", "ccx_2.19", "ccx_static"):
        found = shutil.which(name)
        if found:
            return found
    return None


def run(install=False, as_json=False):
    report = {"device_forge": _version(), "python": sys.version.split()[0], "platform": platform.platform(), "cpus": os.cpu_count(),
              "modules": {}, "ngspice": None}
    missing = []
    for mod in PIP:
        ok, why = _importable(mod)
        report["modules"][mod] = {"ok": ok, "why": why, "needed_for": NEEDED_FOR[mod]}
        if not ok:
            missing.append(mod)
    if install and missing:
        print("installing: " + ", ".join(PIP[m] for m in missing))
        for mod in missing:
            ok, why = _pip([PIP[mod]])
            ok2, why2 = _importable(mod) if ok else (False, why)
            report["modules"][mod] = {"ok": ok2, "why": why2, "needed_for": NEEDED_FOR[mod]}
    ng = find_ngspice()
    if not ng and install:
        ok, why = install_ngspice()
        ng = find_ngspice()
        if not ok:
            report["ngspice_install_error"] = why
    report["ngspice"] = ng
    mesh_ok = report["modules"]["tetgen"]["ok"] or report["modules"]["pytetwild"]["ok"]
    cap = {
        "cad": report["modules"]["cadquery"]["ok"],
        "mesh": mesh_ok,
        "fem": all(report["modules"][m]["ok"] for m in ("skfem", "scipy", "numpy")) and mesh_ok,
        "plots": report["modules"]["matplotlib"]["ok"],
        "spice": ng is not None,
        "pcb_route_drc": all(report["modules"][m]["ok"] for m in ("shapely", "numpy", "scipy")),
        "pcb_preview": report["modules"]["matplotlib"]["ok"],
        "kicad_export": report["modules"]["kiutils"]["ok"],
        "gerber_check": report["modules"]["gerbonara"]["ok"],
    }
    ccx = find_ccx()
    report["calculix"] = ccx
    cap["nonlinear_impact"] = bool(ccx) and cap["fem"]
    from . import kicadcheck
    try:
        kicad = kicadcheck.find_kicad()
        kicad_where = str(kicad.root or kicad.exe)
    except kicadcheck.KiCadMissing:
        kicad_where = None
    report["kicad"] = kicad_where
    cap["kicad_check"] = kicad_where is not None
    openfoam = None
    try:
        from . import cfd                              # needs numpy, which is reported above when it is missing
        openfoam = cfd.find_openfoam()[1]
    except (ImportError, OSError, RuntimeError, subprocess.TimeoutExpired):
        pass
    report["openfoam"] = openfoam
    cap["flow"] = bool(openfoam) and cap["cad"]
    report["capabilities"] = cap
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        print("device-forge %s" % report["device_forge"])
        print("python %s on %s, %s CPUs" % (report["python"], platform.system(), report["cpus"]))
        for mod, r in report["modules"].items():
            print("  %-10s %-4s %s" % (mod, "ok" if r["ok"] else "MISSING", "" if r["ok"] else "(%s) -> needed for %s" % (r["why"], r["needed_for"])))
        print("  %-10s %-4s %s" % ("ngspice", "ok" if ng else "MISSING", ng or report.get("ngspice_install_error", "run with --install, or use analytic calcs in forge calc")))
        print("  %-10s %-4s %s" % ("calculix", "ok" if ccx else "MISSING", ccx or "optional, for nonlinear and impact cases: apt-get install calculix-ccx"))
        print("  %-10s %-4s %s" % ("kicad", "ok" if kicad_where else "MISSING", kicad_where or "optional, lets kicad-check have KiCad check a board: sudo bash scripts/tools/install_kicad.sh"))
        print("  %-10s %-4s %s" % ("openfoam", "ok" if openfoam else "MISSING", openfoam or "optional, for the flow command: apt-get install openfoam"))
        print("capabilities: " + ", ".join("%s=%s" % (k, "yes" if v else "NO") for k, v in cap.items()))
    return cap
