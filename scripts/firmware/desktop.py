"""Make optional, signed BoardDuet maintenance media offline. No keys in either ZIP."""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

if __package__:
    from . import ota, pack
else:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import ota, pack


def sign(data, key, public, work):
    message = work / "message"
    sig = work / "signature"
    message.write_bytes(data)
    cmd = ["openssl", "pkeyutl", "-rawin", "-in", message]
    subprocess.run(cmd + ["-sign", "-inkey", key, "-out", sig], check=True)
    subprocess.run(cmd + ["-verify", "-pubin", "-inkey", public, "-sigfile", sig], check=True)
    return sig.read_bytes()


def build(output, release, approved, key, public, sequence, days, notes, usb=None, recovery=None):
    pack.require(not os.path.lexists(output), "Use a new directory")
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        root = Path(tmp)
        folder = root / "files"
        ota.publish(folder, key, public, sequence, days, release, approved, notes, "stable")
        raw = (folder / "channel.json").read_bytes()
        body = json.loads(raw)["signed"]
        authorization = sign(
            b"EScreen offline installation v1\n" + hashlib.sha256(raw).digest(), key, public, root
        )
        # This signature is explicit consent to install without a second live query.
        with zipfile.ZipFile(folder / (pack.MODEL + "-offline.zip"), "x", zipfile.ZIP_STORED) as z:
            z.write(folder / "channel.json", "channel.json")
            z.writestr("offline.sig", authorization)
            for part in pack.SYSTEM:
                name = pack.MODEL + "-" + part + ".img.gz"
                z.write(folder / name, name)
        if usb:
            pack.require(pack.sha(release / "firmware.json") == approved, "Changed input")
            meta = json.loads((release / "firmware.json").read_bytes())
            pack.require(
                recovery
                and meta.get("recovery", {}).get("usb_verify") == 1
                and meta["recovery"].get("sha256") == pack.sha(recovery)
                and meta["recovery"]["bytes"] == recovery.stat().st_size,
                "Recovery not pinned by approved build",
            )
            factory = release / (pack.MODEL + "-factory.zip")
            pack.require(pack.sha(factory) == meta["bundles"]["factory"]["sha256"], "Changed factory input")
            images = {}
            with (
                zipfile.ZipFile(factory) as source,
                zipfile.ZipFile(
                    folder / (pack.MODEL + "-usb.zip"), "x", zipfile.ZIP_DEFLATED, compresslevel=1
                ) as dest,
            ):
                for part, maximum in [("uboot", 4), ("boot", 32), ("rootfs", 1376), ("recovery", 128)]:
                    name = part + ".img"
                    n = recovery.stat().st_size if part == "recovery" else source.getinfo(name).file_size
                    pack.require(n % 512 == 0 and 0 < n <= maximum << 20, "Invalid image size")
                    with (
                        recovery.open("rb") if part == "recovery" else source.open(name) as src,
                        dest.open(name, "w") as out,
                    ):
                        h = hashlib.sha256()
                        for chunk in iter(lambda: src.read(524288), b""):
                            h.update(chunk)
                            out.write(chunk)
                    pin = meta["recovery"]["sha256"] if part == "recovery" else meta["files"][part]
                    pack.require(h.hexdigest() == pin, "Image is not the reviewed version")
                    images[part] = dict(bytes=n, sha256=pin)
                obj = {k: body[k] for k in ("model", "layout", "channel", "sequence", "issued", "expires")}
                obj.update(format="boardduet.usb.v1", usb_verify=1, version=meta["version"], images=images)
                message = (
                    b"BoardDuet USB migration v1\n"
                    + json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
                )
                signature = base64.b64encode(sign(message, key, public, root)).decode()
                envelope = json.dumps(dict(signed=obj, signature=signature)).encode()
                dest.writestr("boardduet.json", envelope)
                (folder / "boardduet.json").write_bytes(envelope)
        folder.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ("output", "release", "key", "public"):
        parser.add_argument(k, type=Path)
    parser.add_argument("--approved", required=True)
    parser.add_argument("--sequence", type=int, required=True)
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument("--notes", required=True)
    parser.add_argument("--usb", action="store_true", help="Also prepare the first-upgrade package")
    parser.add_argument("--recovery", type=Path)
    build(**vars(parser.parse_args()))
