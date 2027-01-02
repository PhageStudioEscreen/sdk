"""Check only the public, signed application catalog; never import code from a build."""
import base64
import hashlib
import json
from pathlib import Path
import re
import tempfile

from cryptography.hazmat.primitives.serialization import load_pem_public_key

from .pack import require
from .release_check import decode


def check(raw, installed, public):
    require(0 < len(raw) <= 2 << 20, "Invalid application index size")
    obj = decode(raw)
    signature = base64.b64decode(obj.pop("signature"), validate=True)
    body = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    load_pem_public_key(public).verify(signature, body.encode())
    require(obj["format"] == "pgs.index.v1" and obj["target"] == "rk3506-linux-armhf"
            and obj["source"] == "official", "Wrong official catalog")
    latest = {}
    for entry in obj["apps"]:
        meta = entry["manifest"]
        require(meta["id"] not in latest, "Duplicate application")
        latest[meta["id"]] = meta["version"]

    def version(value):
        require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value), "Expected stable application version")
        return tuple(map(int, value.split(".")))

    for app, required in installed.items():
        if app == "menu":
            continue  # The launcher is part of the system, not a downloadable app.
        require(app in latest and version(latest[app]) >= version(required),
                f"Publish {app} {required} before this firmware (catalog: {latest.get(app, 'missing')})")
    return hashlib.sha256(raw).hexdigest()


def review(gh, installed):
    with tempfile.TemporaryDirectory() as work:
        gh("release", "download", "-R", "PhageStudioEscreen/escreen",
           "--pattern", "index.json", "--dir", work)
        path = Path(work) / "index.json"
        require(not path.is_symlink() and path.is_file() and path.stat().st_size <= 2 << 20,
                "Missing or invalid official catalog")
        return check(path.read_bytes(), installed, Path(__file__).with_name("escreen-app.pub").read_bytes())
