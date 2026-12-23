"""Install the shared Device Forge toolchain and run the CLI with its interpreter."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import venv

from forgelib.doctor import OPTIONAL, PIP
from forgelib.report import browser

HERE = Path(__file__).resolve().parent
BASE = Path(os.environ.get("DEVICE_FORGE_RUNTIME", Path.home() / ".forge" / "device-forge-runtime"))
ENV = BASE / f"py{sys.version_info.major}.{sys.version_info.minor}"
PYTHON = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python3")


@contextmanager
def install_lock():
    BASE.mkdir(parents=True, exist_ok=True)
    with (BASE / "install.lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def packages(requirements):
    uv = shutil.which("uv")
    cmd = [uv, "pip", "install", "--python", str(PYTHON)] if uv else [str(PYTHON), "-m", "pip", "install"]
    subprocess.run(cmd + requirements, check=True)


def blockers(status):
    """What a doctor report says is missing and must not be: {} when the runtime can be used."""
    out = {name: item["why"] for name, item in status["modules"].items() if not item["ok"]}
    out.update({name: "not available" for name, ok in status["capabilities"].items() if not ok and name not in OPTIONAL})
    return out


def provision():
    from forgelib.doctor import find_ngspice, install_ngspice

    if not PYTHON.exists():
        venv.EnvBuilder(with_pip=True).create(ENV)
    packages(list(PIP.values()))
    if not find_ngspice():
        if platform.system() == "Darwin" and shutil.which("brew"):
            subprocess.run(["brew", "install", "ngspice"], check=True)
        elif platform.system() == "Windows" and shutil.which("conda"):
            subprocess.run(["conda", "create", "-y", "-p", str(BASE / "spice"), "--override-channels",
                            "-c", "conda-forge", "ngspice"], check=True)
        else:
            ok, why = install_ngspice()
            if not ok:
                raise RuntimeError(f"ngspice setup failed: {why}")
    if not browser():
        packages(["playwright"])
        subprocess.run([str(PYTHON), "-m", "playwright", "install", "--only-shell", "chromium"], check=True)
    # A fresh interpreter checks native imports and ngspice using the installed packages.
    check = subprocess.run([str(PYTHON), str(HERE / "forge.py"), "doctor", "--json"],
                           capture_output=True, text=True, check=False)
    import json
    if check.returncode and not check.stdout.strip():
        raise RuntimeError("Device Forge doctor failed: " + check.stderr[-1200:])
    status = json.loads(check.stdout)
    failures = blockers(status)
    if failures:
        raise RuntimeError(f"Toolchain verification failed: {failures}")
    # Changing the requirements automatically invalidates the readiness file.
    marker().touch()


def marker():
    import hashlib
    key = hashlib.sha256(("report-v1\n" + "\n".join(sorted(PIP.values()))).encode()).hexdigest()[:12]
    return ENV / (".device-forge-" + key)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true", help="install and verify all dependencies")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.install or not (PYTHON.exists() and marker().is_file()):
        with install_lock():
            if args.install or not (PYTHON.exists() and marker().is_file()):
                provision()
    if args.command:
        os.execv(str(PYTHON), [str(PYTHON), str(HERE / "forge.py"), *args.command])
    print(f"Device Forge runtime ready at {ENV}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
