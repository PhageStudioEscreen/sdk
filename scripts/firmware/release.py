"""Offline stable firmware signing. No GitHub, network, device access or publication."""

import argparse
import fcntl
import json
import os
import resource
import shutil
import stat
import sys
import tempfile
import time
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm

if __package__:
    from . import desktop, keys, ota, pack
    from . import release_check as audit
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from scripts.firmware import desktop, keys, ota, pack
    from scripts.firmware import release_check as audit

STATE = ".last-firmware-channel.json"


def checkpoint(home, previous, first, sequence):
    """Caller holds an exclusive directory lock. Even expired receipts reserve their counters."""
    local = home / STATE
    seen = [local] if os.path.lexists(local) else []
    if previous is not None:
        seen.append(previous)
    pack.require(
        first == (not seen), "Use --first only for initial issuance; otherwise supply the last signed channel"
    )
    for path in seen:
        record = audit.channel(keys.read_file(path, 16384), previous=True)
        pack.require(sequence > record["sequence"], "Sequence already issued or older")
        pack.require(record["issued"] <= int(time.time()), "Clock behind previous signature")


def snapshot(source, folder, approved):
    pack.require(
        approved and not source.is_symlink() and {p.name for p in source.iterdir()} == audit.COLD,
        "Expected the five cold-build files and an independently approved SHA-256",
    )
    folder.mkdir()
    for name in audit.COLD:
        src = source / name
        limit = {"SHA256SUMS": 4096, "firmware.json": 65536, "recovery.img": 128 * audit.MIB}.get(
            name, 1800 * audit.MIB
        )
        n = audit.size(src, limit)
        with (
            os.fdopen(os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream,
            (folder / name).open("xb") as dest,
        ):
            pack.require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "Expected a regular file")
            while dest.tell() < n:
                chunk = stream.read(min(1024 * 1024, n - dest.tell()))
                pack.require(chunk, "Truncated input")
                dest.write(chunk)
            pack.require(not stream.read(1), "Input changed")
    return audit.inspect(folder, approved)[0]


def export(folder, output, home):
    # Flush everything first, including the signed counter. A crash may burn a
    # sequence, but must never let two visible releases reuse it.
    for file in folder.iterdir():
        with file.open("rb") as f:
            os.fsync(f.fileno())
    keys.sync_dir(folder)
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        saved = Path(tmp) / "next"
        keys.write_new(saved, keys.read_file(folder / "channel.json", 16384))
        saved.replace(home / STATE)
        keys.sync_dir(home)
    keys.install_new(folder, output)


def renew(source, result, previous, key, sequence, days):
    """Reissue only time-bound authorizations. Keep the exact published firmware bytes."""
    prior = audit.verify(source, previous=True)
    current = audit.channel(keys.read_file(previous, 16384), previous=True)
    pack.require(current["release"] and prior["release"] == current["release"], "Not the active release")
    pack.require(sequence > prior["sequence"], "Reuse of release sequence")
    result.mkdir()
    for name in (*audit.PUBLIC, *audit.GZ.values()):
        shutil.copyfile(source / name, result / name)
    recovery = result.parent / "recovery.img"
    with zipfile.ZipFile(source / audit.USB) as z:
        with z.open("recovery.img") as src, recovery.open("xb") as dest:
            shutil.copyfileobj(src, dest, 524288)
    now = int(time.time())
    body = dict(current, sequence=sequence, issued=now, expires=now + days * 86400)
    envelope = ota.envelope_for(body, key, ota.CHANNEL_DOMAIN)
    (result / "channel.json").write_text(json.dumps(envelope, indent=2) + "\n")
    desktop.authorize(result, result, pack.sha(source / "firmware.json"), key, True, True, recovery)


def issue(
    output,
    key,
    sequence,
    days=14,
    *,
    source=None,
    approved=None,
    notes="",
    offline=False,
    usb=False,
    previous=None,
    first=False,
    renewal=None,
):
    home = keys.private_home(key)
    pack.require(
        not os.path.lexists(output) and not output.resolve().is_relative_to(home),
        "Choose a new output outside key storage",
    )
    pack.require(0 < sequence < 2**53 and 1 <= days <= 31, "Invalid sequence or validity period")
    pack.require(int(time.time()) >= 1704067200, "Check the signing clock")
    if renewal is not None:
        pack.require(
            previous and not first and source is None and not approved, "Renewal requires current channel"
        )
        pack.require(not output.resolve().is_relative_to(renewal.resolve()), "Keep renewal inputs separate")
    elif source is None:
        pack.require(not (first or approved or notes or offline or usb), "Invalid withdrawal request")
    else:
        pack.require(not output.resolve().is_relative_to(source.resolve()), "Keep source and output separate")
    lock = os.open(home, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        checkpoint(home, previous, first, sequence)
        with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
            cold = Path(tmp) / "cold"
            result = Path(tmp) / "signed"
            files = {"channel.json"}
            if source is not None:
                meta = snapshot(source, cold, approved)
                pack.require(
                    not usb or meta["recovery"]["usb_verify"] == 2,
                    "USB reset requires a new cold build with Recovery v2",
                )
            signer = keys.official_key(key)
            if renewal is not None:
                renew(renewal, result, previous, signer, sequence, days)
                files.update(audit.PUBLIC, audit.GZ.values(), (audit.USB, audit.OFFLINE, "boardduet.json"))
            elif source is None:
                ota.publish(result, signer, keys.ANCHOR, sequence, days)
            else:
                desktop.build(
                    result,
                    cold,
                    approved,
                    signer,
                    keys.ANCHOR,
                    sequence,
                    days,
                    notes,
                    usb,
                    cold / "recovery.img",
                    offline=offline,
                )
                for name in audit.PUBLIC:
                    (cold / name).rename(result / name)
                files.update(audit.PUBLIC, audit.GZ.values())
                if offline:
                    files.add(audit.OFFLINE)
                if usb:
                    files.update((audit.USB, "boardduet.json"))
            sums = audit.checksum_list(result, files)
            (result / audit.SUMS).write_bytes(sums)
            (result / audit.SIG).write_bytes(signer.sign(sums))
            body = audit.verify(result)
            pack.require(body["sequence"] == sequence, "Signed sequence changed")
            export(result, output, home)
            return body
    finally:
        os.close(lock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="op", required=True)
    for op in ("inspect", "verify", "sign", "renew", "withdraw"):
        child = sub.add_parser(op)
        if op in ("inspect", "verify"):
            child.add_argument("folder", type=Path)
            continue
        if op == "renew":
            child.add_argument("renewal", type=Path, help="Verified original version release directory")
        if op == "sign":
            child.add_argument("source", type=Path, help="Cold-build directory")
            child.add_argument(
                "--approved", required=True, help="Independently reviewed firmware.json SHA-256"
            )
            child.add_argument("--notes", required=True)
            child.add_argument("--offline", action="store_true", help="Authorize disconnected installation")
            child.add_argument("--usb", action="store_true", help="Authorize first migration through Loader")
            child.add_argument("--first", action="store_true", help="First ever stable issuance only")
        child.add_argument("output", type=Path, help="New output directory")
        child.add_argument("--key", required=True, type=Path)
        child.add_argument("--sequence", required=True, type=int)
        child.add_argument("--days", type=int, default=14)
        child.add_argument(
            "--previous", type=Path, help="Last signed channel.json, e.g. after restoring the key"
        )
    args = vars(parser.parse_args())
    op = args.pop("op")
    if op == "inspect":
        folder = args["folder"]
        pack.require(
            not folder.is_symlink() and {p.name for p in folder.iterdir()} == audit.COLD,
            "Expected only the five cold-build files",
        )
        meta, pin = audit.inspect(folder)
        report = {
            "status": "checked_unsigned_inputs",
            "version": meta["version"],
            "model": meta["model"],
            "manifest_sha256": pin,
            "usb_reset_supported": meta["recovery"]["usb_verify"] == 2,
            "ota_public_sha256": meta["ota_key"],
            "sdk": meta["sdk"],
            "project": meta["project"],
        }
    else:
        body = audit.verify(args["folder"]) if op == "verify" else issue(**args)
        report = {
            "status": "verified" if op == "verify" else "signed_offline",
            "sequence": body["sequence"],
            "version": body["release"]["version"] if body["release"] else None,
            "expires": datetime.fromtimestamp(body["expires"], timezone.utc).isoformat(),
        }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        main()
    except InvalidSignature:
        sys.exit("固件签名无效。")
    except BlockingIOError:
        sys.exit("已有签发任务正在执行。")
    except (
        ValueError,
        OSError,
        EOFError,
        KeyError,
        TypeError,
        zipfile.BadZipFile,
        zlib.error,
        UnsupportedAlgorithm,
        OverflowError,
        RuntimeError,
    ) as exc:
        sys.exit(f"固件操作失败：{exc}")
