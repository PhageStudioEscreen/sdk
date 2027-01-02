#!/usr/bin/env bash
# No private signing key, developer state, existing checkout, or live device in this job.
set -euo pipefail
tag=${1:?expected firmware-vX.Y.Z}
[[ "$tag" =~ ^firmware-v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]
repo=$(git rev-parse --show-toplevel)
cd "$repo"
rev=$(git rev-parse HEAD)
test "$rev" = "${GITHUB_SHA:-$rev}"
test "$tag" = "firmware-v$(cat scripts/firmware/VERSION)"
test -z "$(git status --porcelain --untracked-files=all -- scripts/firmware default.xml sdk.lock.json prepare.py development.json)"
image=$(python3 -IB -c 'import json; print(json.load(open("development.json"))["image"])')
[[ "$image" =~ ^ghcr.io/phagestudioescreen/escreen-ubuntu:[0-9.]+@sha256:[0-9a-f]{64}$ ]]
project=d92af4f3ca5fc9ff065c68f4be7db3615e67523f
base=${RUNNER_TEMP:?set RUNNER_TEMP to a disposable build directory}
mkdir "$base/firmware-build"
work=$(realpath "$base/firmware-build")
cache=${FIRMWARE_DL_DIR:-$HOME/.cache/escreen-firmware/dl}
mkdir -p "$cache"
cache=$(realpath "$cache")
[[ "$cache" != / && "$cache" != "$HOME" && "$cache" != "$repo" ]]
[[ "$work$cache$repo" != *,* ]]
mkdir "$work/sdk"
git archive HEAD prepare.py sdk.lock.json default.xml | tar -xf - -C "$work/sdk"
# Render only the checked-in strings on the host; no font tooling in the SDK image.
"${LABEL_PYTHON:-python3}" -IB scripts/firmware/recovery/labels.py "$work/labels.h"
docker pull --platform linux/amd64 "$image"
cat > "$work/run-build.sh" <<'BUILD'
set -euo pipefail
test "$(id -u)" -ne 0
mkdir -m 700 "$HOME"
export LC_ALL=C.UTF-8 LANGUAGE=C
python3 -IB sdk/prepare.py --sync
python3 -IB sdk/prepare.py --verify
git init -q escreen
git -C escreen fetch --no-tags --depth=1 https://github.com/PhageStudioEscreen/escreen.git "$3"
git -C escreen checkout --detach -q "$3"
test "$(git -C escreen rev-parse HEAD)" = "$3"
git -C escreen submodule update --init --depth=1 --checkout
git -C escreen submodule status | awk 'substr($0,1,1)!=" " {exit 1}'
(cd escreen && python3 -IB tools/ci/release_manifest.py)
cmp /recipe/escreen-app.pub escreen/tools/pgs_pkg/official.pub
cd sdk
test ! -e buildroot/dl && test ! -L buildroot/dl
ln -s /downloads buildroot/dl
overlay=buildroot/board/rockchip/rk3506/pgs-overlay/etc
python3 -IB /recipe/pack.py --stamp "$1" "$2" "$3"
./build.sh chip:rk3506:pgs_escreen_191_buildroot_emmc_defconfig
./build.sh all
grep -qx 'CONFIG_ESCREEN_BOOT_GUARD=y' u-boot/.config
cd ..
python3 -IB /recipe/recovery/build.py sdk probe
python3 -IB /recipe/recovery/keyed.py sdk probe /recipe/escreen-ota.pub rescue --channel stable
# Exercise the actual guarded selector with the final installer, not just the probe.
mkdir check
cp rescue/recovery.img check/diagnostic-only.itb
python3 -IB /recipe/recovery/verify_uboot.py sdk check --boot sdk/rockdev/boot.img --require-fail-closed
cd sdk
install -m 0644 /recipe/escreen-ota.pub "$overlay/escreen-ota.pub"
install -m 0644 ../rescue/escreen-recovery.json "$overlay/escreen-recovery.json"
# The first pass supplies the runtime in the recovery ramdisk. Only the
# second, freshly finalized rootfs contains its matching immutable identity.
./build.sh rootfs
./build.sh firmware
cd ..
python3 -IB /recipe/pack.py sdk escreen release "$1" "$2"
cmp /recipe/escreen-ota.pub sdk/buildroot/output/rockchip_rk3506_pgs/target/etc/escreen-ota.pub
cp rescue/recovery.img release/
cd release
sha256sum recovery.img >> SHA256SUMS
sha256sum -c --strict SHA256SUMS
BUILD
docker run --rm --init --platform linux/amd64 --cap-drop ALL --security-opt no-new-privileges \
    --user "$(id -u):$(id -g)" --read-only --tmpfs /tmp:exec,mode=1777 \
    --mount "type=bind,src=$work,dst=/build" --mount "type=bind,src=$cache,dst=/downloads" \
    --mount "type=bind,src=$repo/scripts/firmware,dst=/recipe,readonly" \
    -e HOME=/build/home -e USER=builder -e GIT_TERMINAL_PROMPT=0 -e GIT_ALLOW_PROTOCOL=https \
    -e ESCREEN_LABELS=/build/labels.h \
    -w /build "$image" bash /build/run-build.sh "$tag" "$rev" "$project"
(cd "$work/release" && sha256sum -c --strict SHA256SUMS)
