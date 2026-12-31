#!/usr/bin/env bash
# Only called in the separate tag job. Never change the firmware Latest release.
set -euo pipefail
test "$GITHUB_REPOSITORY" = PhageStudioEscreen/sdk
test "$GITHUB_EVENT_NAME" = push
test "$GITHUB_REF_TYPE" = tag
tag=$GITHUB_REF_NAME
[[ "$tag" =~ ^toolchain-v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]
test "$(git rev-parse HEAD)" = "$GITHUB_SHA"
assets=$RUNNER_TEMP/assets
python3 -IB scripts/app_sdk/verify.py "$assets" "$tag"
flags=()
if [[ "$tag" == toolchain-v0.* ]]; then flags+=(--prerelease); fi
gh release create "$tag" "${flags[@]}" --draft --verify-tag --title "RK3506 application SDK $tag" \
    --notes "Linux x86-64 → RK3506 ARM hard-float. BoardDuet: rk3506-sdk.tar.zst. Companion sources, notices and checksums are attached. This is not a firmware image." "$assets"/*
id=$(gh api "repos/$GITHUB_REPOSITORY/releases?per_page=100" \
    --jq ".[] | select(.draft and .tag_name == \"$tag\") | .id")
[[ "$id" =~ ^[0-9]+$ ]]
check=$(mktemp -d)
gh release download "$tag" --dir "$check"
cmp "$assets/SHA256SUMS" "$check/SHA256SUMS"
python3 -IB scripts/app_sdk/verify.py "$check" "$tag"
echo '{"draft":false,"make_latest":"false"}' | gh api --method PATCH \
    "repos/$GITHUB_REPOSITORY/releases/$id" --input - --jq .html_url
