#!/usr/bin/env bash
# Immutable source snapshots and an allowlisted download directory.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
source "$here/revisions.env"
src=$(realpath -e "$1")
work=$(realpath -m "$2")
cache=$(realpath -e "$3")
mkdir "$work"
mkdir -p "$work/sdk/buildroot" "$work/sdk/kernel"
git -C "$src/buildroot" archive "$BUILDROOT_REV" | tar -xf - -C "$work/sdk/buildroot"
git -C "$src/kernel" archive "$KERNEL_REV" | tar -xf - -C "$work/sdk/kernel"
cp "$here/packages.txt" "$work/packages"
cp "$here/compile.sh" "$work/compile.sh"
python3 -I -B "$here/inputs.py" "$cache" "$work/sdk/buildroot/dl"
