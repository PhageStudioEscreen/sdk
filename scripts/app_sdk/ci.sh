#!/usr/bin/env bash
# Run with a fresh RUNNER_TEMP. No workstation paths, signing or GitHub writes.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(realpath "$here/../..")
source "$here/revisions.env"
mode=$1
tag=$2
case "$mode" in verify|build) ;; *) exit 2;; esac
[[ "$tag" =~ ^toolchain-v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]
test "$(uname -m)" = x86_64
base=$RUNNER_TEMP/toolchain
mkdir "$base"
bootstrap=toolchain-v0.9.2
assets=$base/assets
export GIT_TERMINAL_PROMPT=0
fetch() {
    local folder=$1 project=$2 revision=$3
    git init -q "$folder"
    git -C "$folder" remote add origin "https://github.com/PhageStudioEscreen/$project.git"
    git -C "$folder" fetch --no-tags --depth=1 origin "$revision"
    test "$(git -C "$folder" rev-parse FETCH_HEAD)" = "$revision"
}
get() {
    local name=$1
    curl -q --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
        --retry 4 --max-time 900 --output "$base/$name" \
        "https://github.com/PhageStudioEscreen/sdk/releases/download/$bootstrap/$name"
    (cd "$base" && grep -F "  $name" "$here/bootstrap.sha256" | sha256sum --strict --check -)
}
docker pull --platform linux/amd64 "$BUILDER"
run() {
    docker run --rm -i --network=none --read-only --cap-drop ALL --security-opt no-new-privileges \
        --user "$(id -u):$(id -g)" -e HOME=/tmp/builder -e USER=builder -e TZ=UTC -e LC_ALL=C \
        --mount "type=bind,src=$base/tmp,dst=/tmp" \
        --mount "type=bind,src=$repo/scripts,dst=/recipe/scripts,readonly" "$@"
}
mkdir -p "$base/tmp/builder"
if [[ "$mode" = build && -f "$here/candidates/$tag.json" ]]; then
    mv "$RUNNER_TEMP/candidate-assets" "$assets"
elif [[ "$mode" = build ]]; then
    get rk3506-sdk-sources.tar.zst
    fetch "$base/git/buildroot" buildroot "$BUILDROOT_REV"
    fetch "$base/git/kernel" kernel "$KERNEL_REV"
    tar --zstd --no-same-owner -xf "$base/rk3506-sdk-sources.tar.zst" -C "$base"
    "$here/stage.sh" "$base/git" "$base/work" "$base/app-sdk-sources"
    # These are our own disposable downloads and temporary git object stores.
    rm -rf -- "$base/git" "$base/app-sdk-sources" "$base/rk3506-sdk-sources.tar.zst"
    df -h "$base"
    run -w /work --mount "type=bind,src=$base/work,dst=/work" "$BUILDER" bash /work/compile.sh
    mkdir "$base/out"
    run -w /work --mount "type=bind,src=$base/work,dst=/work,readonly" \
        --mount "type=bind,src=$base/out,dst=/output" "$BUILDER" \
        python3 -I -B /recipe/scripts/app_sdk/pack.py /work /output/assets "$tag"
    mv "$base/out/assets" "$assets"
else
    test "$tag" = "$bootstrap"
    get rk3506-sdk-sources.tar.zst
    get rk3506-sdk.json
    get rk3506-sdk.tar.zst
    mkdir "$assets"
    mv "$base"/rk3506-sdk* "$assets/"
    curl -q -fsSL --proto '=https' --proto-redir '=https' --retry 4 \
        "https://github.com/PhageStudioEscreen/sdk/releases/download/$bootstrap/SHA256SUMS" -o "$assets/SHA256SUMS"
    cmp "$here/bootstrap.sha256" "$assets/SHA256SUMS"
fi
python3 -IB "$here/verify.py" "$assets" "$tag"
mkdir "$base/sdk" "$base/smoke"
tar --zstd --no-same-owner -xf "$assets/rk3506-sdk.tar.zst" -C "$base/sdk"
fetch "$base/escreen" escreen "$ESCREEN_REV"
git -C "$base/escreen" checkout -q --detach FETCH_HEAD
git -C "$base/escreen" submodule update --init --depth=1 --recursive
run --mount "type=bind,src=$base/sdk,dst=/work/sdk,readonly" \
    --mount "type=bind,src=$base/escreen,dst=/work/escreen,readonly" \
    --mount "type=bind,src=$base/smoke,dst=/output" \
    "$BUILDER" bash /recipe/scripts/app_sdk/smoke.sh
