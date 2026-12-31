#!/bin/bash
# bin/check-build-host.sh
# vim: set tabstop=4 shiftwidth=4 expandtab:

# Check that this machine can build images, and report every problem at once.
# Read-only. A bad venv can stop Ansible from starting at all, so the build
# wrappers run this before ansible-playbook; build-qcow2.yml runs it as well.

set -euo pipefail

check_tools=1
case "${1:-}" in
    "") ;;
    --venv) check_tools=0 ;;
    -h|--help)
        echo 'Usage: check-build-host.sh [--venv]'
        echo '  --venv  check only the virtual environment, not system packages'
        echo 'Accepts DIB7_VENV_BIN (default: ~/.dib7/bin).'
        exit 0
        ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
esac

repo_dir="$(CDPATH='' builtin cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." > /dev/null && builtin pwd -P)"
venv_bin="${DIB7_VENV_BIN:-$HOME/.dib7/bin}"
while [[ $venv_bin == */ ]] ; do
    venv_bin="${venv_bin%/}"
done
venv_root="${venv_bin%/bin}"
problems=0

problem()
{
    echo "$*" >&2
    problems=$((problems + 1))
}

if ! "$venv_bin/python3" -c '' 2>/dev/null; then
    problem "$venv_root has no working Python; create it as described in doc/python3-virtualenv.md"
elif ! "$venv_bin/python3" - "$venv_root" "$repo_dir/requirements.txt" << 'PYTHON'
import re
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

root, requirements = sys.argv[1:]
config = Path(root, "pyvenv.cfg")
created = config.is_file() and re.search(
    r"^version(?:_info)? = (\d+\.\d+)", config.read_text(encoding="utf-8"), flags=re.MULTILINE)
running = "%d.%d" % sys.version_info[:2]
# Packages live in a directory named for the Python version, so after an OS
# upgrade, or in a venv copied from another machine, none of them are found.
if created and created.group(1) != running:
    sys.exit(f"{root} was created for Python {created.group(1)}, but this machine runs {running}; "
             "recreate it here as described in doc/python3-virtualenv.md (do not copy it)")

pins = dict(re.findall(r"^([\w.-]+)==(\S+)", Path(requirements).read_text(encoding="utf-8"),
                       flags=re.MULTILINE))
wrong = []
for name in ("ansible-core", "diskimage-builder"):
    try:
        found = version(name)
    except PackageNotFoundError:
        found = "none"
    if found != pins[name]:
        wrong.append(f"{name} {pins[name]} (found {found})")
if wrong:
    sys.exit(f"{root} does not match requirements.txt, which needs {', '.join(wrong)}; "
             "see Upgrading in doc/python3-virtualenv.md")
PYTHON
then
    problems=$((problems + 1))
fi

if ((check_tools)); then
    # command:package. Most run through sudo, whose path includes the sbin
    # directories even when the caller's does not.
    missing=()
    for entry in qemu-img:qemu-utils kpartx:kpartx debootstrap:debootstrap \
            parted:parted mkfs.vfat:dosfstools sgdisk:gdisk \
            mksquashfs:squashfs-tools guestfish:libguestfs-tools lvcreate:lvm2; do
        PATH="$PATH:/usr/sbin:/sbin" command -v "${entry%%:*}" > /dev/null || missing+=("${entry##*:}")
    done
    if ((${#missing[@]})); then
        problem "missing system packages; run: sudo apt install -y ${missing[*]}"
    fi
fi

((problems == 0))
