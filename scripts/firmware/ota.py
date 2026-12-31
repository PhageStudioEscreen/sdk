"""Offline promotion of an independently approved system bundle; never uploads or flashes."""

import argparse
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import zipfile

if __package__:
    from . import pack
else:
    import pack


def assets(folder, release, approved, public, notes, channel):
    meta_file = release / "firmware.json"
    pack.require(pack.sha(meta_file) == approved, "Not the approved firmware manifest")
    meta = json.loads(meta_file.read_bytes())
    pack.require(meta.get("channel", "stable") == channel, "Channel mismatch")
    expected = pack.identity("firmware-v" + meta["version"], meta["sdk"], meta["project"])
    pack.require(all(meta[k] == v for k, v in expected.items()), "Wrong firmware metadata")
    pack.require(
        meta.get("ota_key" if channel == "stable" else "engineering_key") == pack.sha(public),
        "Firmware must carry this dedicated OTA public key",
    )
    pack.require(0 < len(notes) <= 160 and notes.isprintable(), "Invalid notes")
    system = meta["bundles"]["system"]
    archive = release / (pack.MODEL + "-system.zip")
    pack.require(
        system["write"] == ["boot", "rootfs"]
        and system["overwrites_userdata"] is False
        and system["file"] == archive.name
        and archive.stat().st_size == system["bytes"]
        and pack.sha(archive) == system["sha256"],
        "Unexpected system bundle",
    )
    images = {}
    with zipfile.ZipFile(archive) as z:
        pack.require(
            sorted(z.namelist()) == ["boot.img", "parameter.txt", "rootfs.img"],
            "Unexpected members",
        )
        for part, capacity in (("boot", 32), ("rootfs", 1376)):
            item = z.getinfo(part + ".img")
            pack.require(
                0 < item.file_size <= capacity << 20 and item.file_size % 512 == 0,
                "Bad image size",
            )
            path = folder / (pack.MODEL + "-" + part + ".img.gz")
            h = hashlib.sha256()
            with z.open(item) as stream, path.open("xb") as output:
                with gzip.GzipFile(filename="", mode="wb", compresslevel=6, fileobj=output, mtime=0) as gz:
                    for chunk in iter(lambda: stream.read(1 << 20), b""):
                        gz.write(chunk)
                        h.update(chunk)
            pack.require(h.hexdigest() == meta["files"][part], "Changed image")
            images[part] = dict(
                bytes=path.stat().st_size,
                sha256=pack.sha(path),
                raw_bytes=item.file_size,
                raw_sha256=h.hexdigest(),
            )
    return dict(
        version=meta["version"],
        notes=notes,
        boot_guard=1,
        recovery=1,
        backup=1,
        images=images,
    )


def publish(output, key, public, sequence, days, release=None, approved=None, notes="", channel="stable"):
    pack.require(channel in ("stable", "engineering"), "Invalid channel")
    pack.require(0 < sequence < 2**53 and 1 <= days <= 31, "Invalid sequence or validity period")
    pack.require(not os.path.lexists(output), "Use a new directory")
    pack.require(
        re.fullmatch(
            rb"-----BEGIN PUBLIC KEY-----\nMCowBQYDK2VwAyEA[A-Za-z0-9+/]{43}=\n"
            rb"-----END PUBLIC KEY-----\n?",
            public.read_bytes(),
        ),
        "Expected Ed25519 public key",
    )
    pack.require(
        key.is_file() and not key.is_symlink() and not key.stat().st_mode & 0o077,
        "Use a private, owner-only signing key",
    )
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        root = Path(temp)
        folder = root / "out"
        folder.mkdir()
        candidate = assets(folder, release, approved, public, notes, channel) if release else None
        now = int(time.time())
        body = dict(
            format="escreen.ota.v1",
            model=pack.MODEL,
            layout="emmc-191-r1-1376",
            channel=channel,
            sequence=sequence,
            issued=now,
            expires=now + days * 86400,
            release=candidate,
        )
        message = root / "message"
        message.write_bytes(
            b"EScreen firmware channel v1\n"
            + json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        )
        sig = root / "signature"
        cmd = ["openssl", "pkeyutl", "-rawin", "-in", message]
        subprocess.run(cmd + ["-sign", "-inkey", key, "-out", sig], check=True)
        subprocess.run(cmd + ["-verify", "-pubin", "-inkey", public, "-sigfile", sig], check=True)
        envelope = dict(signed=body, signature=base64.b64encode(sig.read_bytes()).decode("ascii"))
        (folder / "channel.json").write_text(json.dumps(envelope, indent=2) + "\n")
        folder.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--key", required=True, type=Path)
    parser.add_argument("--public", required=True, type=Path)
    parser.add_argument("--sequence", required=True, type=int)
    parser.add_argument("--days", default=14, type=int)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--release", type=Path)
    source.add_argument("--withdraw", action="store_true")
    parser.add_argument("--approved", help="SHA-256 of the independently reviewed firmware.json")
    parser.add_argument("--notes", default="")
    parser.add_argument("--channel", choices=["engineering", "stable"], default="stable")
    a = parser.parse_args()
    if a.release and not (a.approved and a.notes):
        parser.error("provide --approved and --notes")
    publish(a.output, a.key, a.public, a.sequence, a.days, a.release, a.approved, a.notes, a.channel)
