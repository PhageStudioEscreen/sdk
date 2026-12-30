#!/usr/bin/env bash
set -euo pipefail
work=$(realpath -e "${1:?usage: resume.sh WORK_DIR}")
here=$(cd "$(dirname "$0")" && pwd)
cmp "$here/packages.txt" "$work/packages"
cmp "$here/compile.sh" "$work/compile.sh"
test -f "$work/sdk/kernel/Makefile"
test ! -e "$work/sdk/buildroot/.git"
# Give the compiler a stable prefix, no network, and no real user home.
exec bwrap --unshare-net --unshare-pid --ro-bind /usr /usr --symlink usr/bin /bin \
    --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --ro-bind /etc /etc --dev /dev --proc /proc --tmpfs /tmp --dir /tmp/builder \
    --bind "$work" /work --chdir /work/sdk/buildroot --clearenv \
    --setenv HOME /tmp/builder --setenv USER builder --setenv LC_ALL C --setenv PATH /usr/bin:/bin \
    --setenv TMPDIR /tmp --setenv TZ UTC --setenv SHELL /bin/bash --setenv FORCE_UNSAFE_CONFIGURE 1 \
    /bin/bash /work/compile.sh
