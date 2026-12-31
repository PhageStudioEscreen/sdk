"""Check the promoted inputs without executing downloaded code or pulling an image."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
from development import BOOTSTRAP, IMAGE, ROOT, SEMVER, describe_full


def check(get):
    data = json.loads((ROOT/"development.json").read_bytes())
    if data["version"] != 1 or not re.fullmatch(re.escape(IMAGE)+SEMVER+r"@sha256:[0-9a-f]{64}", data["image"]):
        raise ValueError("Invalid version or image")
    for key, name in (("dockerfile", "Dockerfile"), ("firmware", "firmware/compose.yaml")):
        pin = data[key]
        if not re.fullmatch("[0-9a-f]{40}", pin["revision"]):
            raise ValueError("Missing immutable revision")
        url = "https://raw.githubusercontent.com/PhageStudioEscreen/docker/"+pin["revision"]+"/"+name
        content = get(url)
        if len(content) > 65536 or hashlib.sha256(content).hexdigest() != pin["sha256"]:
            raise ValueError("Unexpected "+name)
    full = data["full"]
    if full["repository"] != "https://github.com/PhageStudioEscreen/sdk.git" or not re.fullmatch("[0-9a-f]{40}", full["revision"]):
        raise ValueError("Unpinned full SDK")
    base = "https://raw.githubusercontent.com/PhageStudioEscreen/sdk/"+full["revision"]+"/"
    if describe_full(full["revision"], [get(base+path) for path in BOOTSTRAP]) != full:
        raise ValueError("Full SDK files do not match the channel")
    sdk = data["sdk"]
    match = re.fullmatch(r"https://github\.com/PhageStudioEscreen/sdk/releases/download/(toolchain-v"
                         +SEMVER+r")/rk3506-sdk\.tar\.zst", sdk["url"])
    if not match:
        raise ValueError("Unexpected SDK URL")
    release = json.loads(get("https://api.github.com/repos/PhageStudioEscreen/sdk/releases/tags/"+match[1]))
    binary, = [a for a in release["assets"] if a["name"] == "rk3506-sdk.tar.zst"]
    if (release["draft"] or (release["prerelease"] and not match[1].startswith("toolchain-v0.")) or binary["size"] != sdk["size"]
            or binary["digest"] != "sha256:"+sdk["sha256"] or binary["browser_download_url"] != sdk["url"]):
        raise ValueError("The published binary does not match the channel")
    print("Verified Dockerfile, firmware Compose and both SDK inputs")


def download(url):
    request = Request(url, headers={"User-Agent": "EScreen-SDK-check"})
    token = os.getenv("SDK_RELEASE_READ_TOKEN")
    endpoint = "https://api.github.com/repos/PhageStudioEscreen/sdk/releases/tags/toolchain-v"
    if token and re.fullmatch(re.escape(endpoint)+SEMVER, url):
        # No credentials on raw files, redirected requests or asset downloads.
        request.add_unredirected_header("Authorization", "Bearer "+token)
    with urlopen(request, timeout=20) as stream:
        return stream.read(256*1024+1)


if __name__ == "__main__":
    check(download)
