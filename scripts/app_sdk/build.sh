#!/usr/bin/env bash
# Usage: build.sh SDK NEW_WORK_DIR [extracted app-sdk-sources or Buildroot dl]
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
cache=$1/buildroot/dl
if [[ $# -eq 3 ]]; then cache=$3; fi
"$here/stage.sh" "$1" "$2" "$cache"
"$here/resume.sh" "$2"
