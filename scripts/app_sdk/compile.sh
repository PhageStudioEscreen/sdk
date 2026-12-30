#!/usr/bin/env bash
set -euo pipefail
cd /work/sdk/buildroot
out=/work/sdk/buildroot/output/rk3506
if [ ! -f "$out/.config" ]; then
    make O="$out" rockchip_rk3506_pgs_defconfig
fi
readarray -t targets < <(tr -s "[:space:]" "\\n" </work/packages | grep -E "^[a-z0-9-]+$")
set -- "${targets[@]}"
make O="$out" BR2_JLEVEL=7 "$@"
make O="$out" legal-info-clean legal-info-prepare "${@/%/-legal-info}"
cp "$out"/build/host-gcc-final-*/COPYING.RUNTIME "$out/legal-info/host-licenses/"
cp /work/sdk/kernel/COPYING "$out/legal-info/licenses/Linux-COPYING"
cp -r /work/sdk/kernel/LICENSES "$out/legal-info/licenses/Linux-LICENSES"
