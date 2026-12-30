#!/usr/bin/env bash
# Run in the EScreen checkout with the extracted SDK in ../sdk. No USB or network.
set -eo pipefail
source ./env.sh >/dev/null
export PGS_APPS="template pomodoro setting quota" PGS_BUILD_SETTINGSD=OFF PGS_PREINSTALL=OFF
export BUILD_DIR=/output/build PGS_JOBS=4
python3 -I -B tools/escreen doctor --device --json
echo '#include <iostream>
int main(){ std::cout << 42; }' | arm-buildroot-linux-gnueabihf-g++ -x c++ - -o /output/cpp
readelf -h /output/cpp | grep -q 'Machine:.*ARM'
pgs install/strip DESTDIR=/output/stage
python3 -I -B tools/escreen dev-package template --root /output/stage --dev-version --out /output/signed --json
python3 -I -B - <<'PY'
from pathlib import Path
import hashlib, json, zipfile
for app in ("template","pomodoro","setting","quota"):
    elf = Path("/output/stage/usr/lib/pgs/apps", app, "pgs_"+app).read_bytes()
    if elf[:5] != b"\x7fELF\x01" or int.from_bytes(elf[18:20], "little") != 40:
        raise ValueError("Wrong ELF: "+app)
folder = Path("/output/signed")
entry, = json.loads((folder/"index.json").read_bytes())["apps"]
package = folder/entry["asset"]["file"]
if not entry["manifest"]["version"].endswith("-dev") or hashlib.sha256(package.read_bytes()).hexdigest() != entry["asset"]["sha256"]:
    raise ValueError("Wrong package")
with zipfile.ZipFile(package) as archive:
    if archive.testzip() is not None:
        raise ValueError("Invalid ZIP")
print("PASS: SDK doctor, C++, ARM32 template/pomodoro/setting/quota and test-signed template")
PY
