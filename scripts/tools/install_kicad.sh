#!/usr/bin/env bash
# Install KiCad 9 (for `kicad-cli`) into a private Ubuntu chroot, for machines whose own release ships an older KiCad.
#
#   sudo bash scripts/tools/install_kicad.sh [chroot-dir]          default /opt/kicad-chroot
#
# `forge.py kicad-check` finds the chroot by itself (or set DEVICE_FORGE_KICAD_ROOT). Nothing outside the chroot
# directory is changed except the debootstrap package. KiCad itself is GPL-3.0 and is not part of this repository:
# it is downloaded from the Ubuntu archive. Takes about 10 minutes and 1.5 GB.
set -euo pipefail

ROOT="${1:-${DEVICE_FORGE_KICAD_ROOT:-/opt/kicad-chroot}}"
SUITE="${DEVICE_FORGE_KICAD_SUITE:-resolute}"                       # Ubuntu 26.04: KiCad 9.0.x
MIRROR="${DEVICE_FORGE_KICAD_MIRROR:-http://archive.ubuntu.com/ubuntu}"

if [ "$(id -u)" -ne 0 ]; then echo "run as root (sudo): a chroot needs it" >&2; exit 2; fi
if [ -x "$ROOT/usr/bin/kicad-cli" ] && [ -d "$ROOT/usr/share/kicad/footprints" ]; then
    echo "KiCad already installed in $ROOT: $(chroot "$ROOT" kicad-cli version 2>/dev/null)"; exit 0
fi

command -v debootstrap >/dev/null || { apt-get update -qq && apt-get install -y -qq debootstrap; }
mkdir -p "$ROOT"
if [ ! -x "$ROOT/usr/bin/apt-get" ]; then
    # debootstrap on an older release has no script for the newest suite: reuse the generic one
    script=/usr/share/debootstrap/scripts/$SUITE; [ -e "$script" ] || script=/usr/share/debootstrap/scripts/gutsy
    debootstrap --variant=minbase --include=ca-certificates "$SUITE" "$ROOT" "$MIRROR" "$script"
fi
grep -q universe "$ROOT/etc/apt/sources.list" 2>/dev/null || \
    echo "deb $MIRROR $SUITE main universe" > "$ROOT/etc/apt/sources.list"
mount -t proc proc "$ROOT/proc" 2>/dev/null || true
trap 'umount "$ROOT/proc" 2>/dev/null || true' EXIT
chroot "$ROOT" apt-get update -qq
# No recommends: the 3D models and symbol libraries are several GB and kicad-cli does not need them. The footprint
# libraries (7 MB download) are installed because DRC compares every footprint on the board with its library copy.
DEBIAN_FRONTEND=noninteractive chroot "$ROOT" apt-get install -y -qq --no-install-recommends kicad kicad-footprints
chroot "$ROOT" kicad-cli version
