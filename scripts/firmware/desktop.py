"""Make optional, signed BoardDuet maintenance media offline. No keys in either ZIP."""

import hashlib
import json
import os
import tempfile
import zipfile
from pathlib import Path

if __name__ == "__main__":
    raise SystemExit("Use release.py sign SOURCE OUTPUT --offline [--usb]; see SIGNING.md")

from . import ota, pack

OFFLINE_DOMAIN = b"EScreen offline installation v1\n"
USB_DOMAIN = b"BoardDuet USB migration v2\n"


def build(
    output, release, approved, key, public, sequence, days, notes, usb=None, recovery=None, *, offline=True
):
    pack.require(not os.path.lexists(output), "Use a new directory")
    key = ota.signer(key, public)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        root = Path(tmp)
        folder = root / "files"
        ota.publish(folder, key, public, sequence, days, release, approved, notes, "stable")
        raw = (folder / "channel.json").read_bytes()
        body = json.loads(raw)["signed"]
        if offline:
            authorization = ota.sign(key, OFFLINE_DOMAIN + hashlib.sha256(raw).digest())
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
                and meta.get("recovery", {}).get("usb_verify") == 2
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
                for part, maximum in [
                    ("uboot", 4),
                    ("boot", 32),
                    ("rootfs", 1376),
                    ("recovery", 128),
                    ("userdata", 128),
                ]:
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
                    images[part] = {"bytes": n, "sha256": pin}
                obj = {k: body[k] for k in ("model", "layout", "channel", "sequence", "issued", "expires")}
                obj.update(
                    format="boardduet.usb.v2",
                    usb_verify=2,
                    wipe_userdata=True,
                    version=meta["version"],
                    images=images,
                )
                envelope = json.dumps(ota.envelope_for(obj, key, USB_DOMAIN)).encode()
                dest.writestr("boardduet.json", envelope)
                (folder / "boardduet.json").write_bytes(envelope)
        folder.rename(output)
