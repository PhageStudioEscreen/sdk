"""Offline O2 worker. Only runs in the separately provisioned Recovery ramdisk."""

from contextlib import contextmanager
import base64
import ctypes
import gzip
import hashlib
import fcntl
import os
from pathlib import Path
import shutil
import stat
import sys
import time

sys.path.insert(0, "/ota")
import handoff
import manifest
import preserve
import transaction as tx
import transfer
import updater
from storage import Problem, Store, atomic, digest, directory, encode, locked, read, require, sync

ROOT = Path("/system")
DATA = Path("/userdata")
WATCH = None
LAST = 0


def pulse():
    global LAST
    now = time.monotonic()
    if WATCH is not None and now - LAST >= 3:
        os.write(WATCH, b".")
        LAST = now


def report(text):
    print(text, flush=True)
    pulse()


@contextmanager
def mounted(part, where, readonly=False):
    libc = ctypes.CDLL(None, use_errno=True)
    flags = 2 | 4 | 8 | int(readonly)  # nosuid,nodev,noexec
    require(libc.mount(os.fsencode(tx.dev(part)), os.fsencode(where), b"ext4", flags, None) == 0, "MOUNT")
    try:
        require(where.stat().st_dev == os.makedev(179, tx.PART[part]), "MOUNT")
        yield
    finally:
        os.sync()
        require(libc.umount(os.fsencode(where)) == 0, "UMOUNT")


def backup_partition(part, folder):
    target = folder / (part + ".old")
    tmp = folder / (part + ".partial")
    tmp.unlink(missing_ok=True)
    n = tx.SIZES[part]
    with tx.partition(part) as fd, tmp.open("xb") as out:
        h = hashlib.sha256()
        for pos in range(0, n, tx.BLOCK):
            data = tx.chunk(fd, min(tx.BLOCK, n - pos), pos)
            h.update(data)
            out.write(data)
            pulse()
        out.flush()
        os.fsync(out.fileno())
        os.posix_fadvise(out.fileno(), 0, n, os.POSIX_FADV_DONTNEED)
    with tmp.open("rb") as f:
        require(tx.hash_stream(f.fileno(), n, pulse) == h.hexdigest(), "BAD_BACKUP")
    tmp.replace(target)
    sync(folder)
    return h.hexdigest()


def write_and_check(fd, src, size, expected):
    # The source is bounded by the signed expanded length. No seek supplied by a package.
    h = hashlib.sha256()
    for pos in range(0, size, tx.BLOCK):
        n = min(tx.BLOCK, size - pos)
        data = src.read(n)
        require(len(data) == n and os.pwrite(fd, data, pos) == n, "SHORT_WRITE")
        h.update(data)
        pulse()
    require(not src.read(1) and h.hexdigest() == expected, "BAD_IMAGE")
    os.fsync(fd)
    if stat.S_ISBLK(os.fstat(fd).st_mode):
        fcntl.ioctl(fd, 0x1261, 0)  # BLKFLSBUF on the exclusively held, unmounted partition
    else:
        os.posix_fadvise(fd, 0, size, os.POSIX_FADV_DONTNEED)
    require(tx.hash_stream(fd, size, pulse) == expected, "BAD_READBACK")


def emergency(misc, job, backup):
    # A rollback is only permitted for the same transaction, to the exact
    # byte images recorded before that transaction changed either partition.
    report("ROLLBACK")
    for part in ("rootfs", "boot"):
        path = backup / (part + ".old")
        require(transfer.size(path) == tx.SIZES[part], "BAD_BACKUP")
        with path.open("rb") as f:
            require(tx.hash_stream(f.fileno(), tx.SIZES[part], pulse) == job[part], "BAD_BACKUP")
    tx.save(misc, job, "rollback")
    for pos in tx.SEALS:
        tx.store(misc, pos, bytes(512))
    for part in ("rootfs", "boot"):
        with tx.partition(part, True) as fd, (backup / (part + ".old")).open("rb") as f:
            write_and_check(fd, f, tx.SIZES[part], job[part])
    tx.resume_seals(misc, job, "rolled_back")


def validate_rescue(info, channel):
    manifest.exact(info, "channel bytes sha256 public_sha256 usb_verify")
    manifest.positive(info["bytes"], tx.SIZES["recovery"])
    require(
        info["channel"] == channel
        and info["public_sha256"] == digest(read(manifest.KEY, 256))
        and type(info["usb_verify"]) is int
        and info["usb_verify"] in (1, 2)
        and info["bytes"] % 512 == 0
        and isinstance(info["sha256"], str)
        and manifest.HEX.fullmatch(info["sha256"]),
        "BAD_RECOVERY",
    )


def system_rescue(channel):
    require(read(ROOT / "etc/escreen-ota.pub", 256) == read(manifest.KEY, 256), "KEY_CHANGED")
    info = manifest.decode(read(ROOT / "etc/escreen-recovery.json", 1024))
    validate_rescue(info, channel)
    return info


def verify_rescue(info, channel):
    # Never infer the length from the partition, which may contain padding.
    validate_rescue(info, channel)
    with tx.partition("recovery") as fd:
        require(tx.hash_stream(fd, info["bytes"], pulse) == info["sha256"], "BAD_RECOVERY")


def retain_rescue(job):
    # OTA replaces boot/rootfs, not p4. A new factory FIT is not proof that
    # this keyboard has it. Preserve only the verified identity, never a key.
    system_rescue(job["channel"])
    verify_rescue(job["rescue"], job["channel"])
    atomic(ROOT / "etc/escreen-recovery.json", encode(job["rescue"]))
    require(system_rescue(job["channel"]) == job["rescue"], "BAD_RECOVERY")


def stage(misc, job, backup):
    report("BACKUP")
    if backup.exists():
        directory(backup, private=True, device=DATA.stat().st_dev)
        shutil.rmtree(backup)
    transfer.space(tx.BASE, 1536 * tx.MIB)
    backup.mkdir(mode=0o700)
    try:
        profile = backup / "profile"
        profile.mkdir(mode=0o700)
        with mounted("rootfs", ROOT, True):
            require(
                manifest.decode(read(ROOT / "etc/escreen-firmware.json"))["version"] == job["source"], "SOURCE"
            )
            require(digest(read(ROOT / preserve.KEY)) == job["official"], "KEY_CHANGED")
            job["rescue"] = system_rescue(job["channel"])
            verify_rescue(job["rescue"], job["channel"])
            require(preserve.describe(ROOT, pulse) == job["profile"], "PROFILE_CHANGED")
            preserve.copy(ROOT, profile)
            require(preserve.describe(profile, pulse) == job["profile"], "BAD_PROFILE")
        for part in ("boot", "rootfs"):
            job[part] = backup_partition(part, backup)
        os.sync()
    except Exception:
        # This invocation created the directory and has not started the
        # writing journal. Do not leave a partial image occupying userdata.
        # Once a journal write is attempted even one durable copy is enough
        # to require this backup, so never extend the cleanup past this point.
        shutil.rmtree(backup)
        sync(backup.parent)
        raise
    tx.save(misc, job, "writing")


def diagnostic(name, record):
    # A full userdata volume must never prevent restoring the old OS or
    # clearing an already completed request. The misc journal is authoritative.
    try:
        atomic(tx.BASE / name, encode(record))
    except (OSError, Problem):
        print("Diagnostic unavailable:", name, flush=True)


def install(misc, job):
    require(job["device"] == tx.identity(), "WRONG_DEVICE")
    if job["phase"] in ("trial", "rolled_back", "cancelled"):
        # Power can fail after the terminal journal write but before clearing
        # the request. A cancelled install has not touched the original seals.
        with tx.partition("boot") as fd:
            require(all(tx.chunk(misc, 512, p) == tx.seal(fd) for p in tx.SEALS), "BAD_SEAL")
        tx.command(misc, bytes(32))
        return
    require(job["phase"] in ("armed", "writing", "rollback"), "NO_JOB")
    backup = tx.BASE / ("previous-" + job["history"])
    if job["phase"] == "rollback":
        emergency(misc, job, backup)
        return
    try:
        report("VERIFY")
        channel = Path("/etc/channel").read_text().strip()
        require(channel == job["channel"], "CHANNEL")
        # Recovery cannot trust the RTC after loss of power. The arm operation
        # records a fresh online authorization time and exact signed token.
        item = handoff.artifact(
            tx.BASE, manifest.KEY, channel, job["accepted"], job["token"], job["source"], pulse
        )
        require(item["version"] == job["target"], "CHANGED")
        cid = (tx.MEDIA / "device/cid").read_text().strip().lower()
        require(Store(DATA / "pgs/backups", cid).verify(job["history"])["protected"], "BAD_BACKUP")
        if job["phase"] == "armed":
            stage(misc, job, backup)
        else:
            # Resuming after power loss: rootfs may already be overwritten.
            verify_rescue(job["rescue"], channel)
        require(preserve.describe(backup / "profile", pulse) == job["profile"], "BAD_PROFILE")
        for pos in tx.SEALS:
            tx.store(misc, pos, bytes(512))
        for part in ("rootfs", "boot"):
            report(part.upper())
            image = item["images"][part]
            with tx.partition(part, True) as fd, gzip.open(tx.BASE / (part + ".gz"), "rb") as src:
                write_and_check(fd, src, image["raw_bytes"], image["raw_sha256"])
        report("RESTORE")
        with mounted("rootfs", ROOT):
            meta = manifest.decode(read(ROOT / "etc/escreen-firmware.json"))
            require(meta["version"] == job["target"] and meta["model"] == manifest.MODEL, "BAD_TARGET")
            require(
                (ROOT / "etc/init.d/S99pgs-trial").is_file()
                and digest(read(ROOT / preserve.KEY)) == job["official"],
                "BAD_SYSTEM",
            )
            retain_rescue(job)
            preserve.restore(backup / "profile", ROOT, job["profile"], pulse)
            atomic(ROOT / "etc/escreen-trial", encode({"version": job["target"]}))
        tx.resume_seals(misc, job, "trial")
    except Exception as exc:
        diagnostic("failure.json", dict(phase=job["phase"], code=updater.error(exc),
                                        kind=type(exc).__name__, errno=getattr(exc, "errno", None)))
        if job["phase"] == "armed":
            tx.save(misc, job, "cancelled")
            tx.command(misc, bytes(32))
        elif job["phase"] == "writing":
            emergency(misc, job, backup)
        else:
            raise


def bootstrap(misc, job):
    """After Loader migration, prove the new high-LBA bytes before enabling normal boot."""
    require(job["device"] == tx.identity(), "WRONG_DEVICE")
    envelope = job["envelope"]
    body = envelope["signed"]
    manifest.authenticate(
        b"BoardDuet USB migration v2\n" + encode(body),
        base64.b64decode(envelope["signature"], validate=True),
        manifest.KEY,
    )
    require(
        body["format"] == "boardduet.usb.v2"
        and body["wipe_userdata"] is True
        and body["model"] == manifest.MODEL
        and body["layout"] == manifest.LAYOUT
        and body["channel"] == "stable"
        and Path("/etc/channel").read_text().strip() == "stable"
        and body["usb_verify"] == 2
        and body["issued"] <= job["accepted"] < body["expires"] <= body["issued"] + 31 * 86400,
        "BAD_MANIFEST",
    )
    require(set(body["images"]) == {"boot", "rootfs", "recovery", "uboot", "userdata"}, "BAD_MANIFEST")
    report("VERIFY")
    for part in ("boot", "rootfs", "userdata"):
        entry = body["images"][part]
        n = entry["bytes"]
        limit = 128 * tx.MIB if part == "userdata" else tx.SIZES[part]
        require(type(n) is int and n % 512 == 0 and 0 < n <= limit, "BAD_IMAGE")
        with tx.partition(part) as fd:
            require(tx.hash_stream(fd, n, pulse) == entry["sha256"], "BAD_READBACK")
    with mounted("rootfs", ROOT, True):
        meta = manifest.decode(read(ROOT / "etc/escreen-firmware.json"))
        require(
            meta["model"] == manifest.MODEL and meta["version"] == body["version"],
            "BAD_TARGET",
        )
        installed = system_rescue("stable")
        require(
            installed["usb_verify"] == 2
            and body["images"]["recovery"] == {k: installed[k] for k in ("bytes", "sha256")},
            "BAD_RECOVERY",
        )
        verify_rescue(installed, "stable")
    tx.resume_seals(misc, job, "provisioned")


def main():
    global WATCH
    os.umask(0o077)
    require(os.getppid() == 1 and Path("/init").samefile("/proc/1/exe"), "NOT_RECOVERY")
    require(Path("/proc/device-tree/model").read_bytes().rstrip(b"\0") == updater.MODEL, "WRONG_DEVICE")
    updater.layout(tx.MEDIA, os.makedev(179, 3), os.makedev(179, 6))
    with tx.partition("misc", True) as misc:
        job = tx.read_journal(misc)
        require(job and tx.chunk(misc, 32, tx.BCB) == tx.RECOVER, "NO_JOB")
        if job["phase"] == "commission":
            require(job["device"] == tx.identity(), "WRONG_DEVICE")
            with tx.partition("boot") as fd:
                require(all(tx.chunk(misc, 512, p) == tx.seal(fd) for p in tx.SEALS), "BAD_SEAL")
            report("DIAGNOSTIC")
            # Exercise the storage and watchdog paths without rewriting the main system.
            with mounted("userdata", DATA), mounted("rootfs", ROOT, True):
                require(digest(read(ROOT / preserve.KEY)) == job["official"], "BAD_KEY")
                require(preserve.describe(ROOT) == job["profile"], "BAD_PROFILE")
                require(transfer.size(tx.BASE / "commission") == 0, "EXISTS")
                atomic(tx.BASE / "commission", encode({"profile": job["profile"], "status": "verified"}))
            tx.save(misc, job, "cancelled")
            tx.command(misc, bytes(32))
            time.sleep(5)
            return
        WATCH = os.open("/dev/watchdog", os.O_WRONLY | os.O_CLOEXEC)
        pulse()
        if job["phase"] in ("bootstrap", "provisioned"):
            # layout() already checked p6 against the disk size and backup GPT.
            # Enable bounded readback only. The transaction writer still forbids p6.
            tx.SIZES["userdata"] = int((tx.MEDIA / "mmcblk0p6/size").read_text()) * 512
            bootstrap(misc, job)
            os.write(WATCH, b"V")
            os.close(WATCH)
            print("COMPLETE", flush=True)
            time.sleep(2)
            return
        with mounted("userdata", DATA):
            for p in (DATA / "pgs", tx.BASE):
                directory(p, private=True, device=DATA.stat().st_dev)
            with locked(tx.BASE):
                install(misc, job)
            result = tx.read_journal(misc)
            diagnostic("recovery.json", dict(phase=result["phase"], target=result.get("target", "")))
            report("COMPLETE" if result["phase"] == "trial" else "RETURN")
        os.write(WATCH, b"V")
        os.close(WATCH)
        time.sleep(2)


if __name__ == "__main__":
    main()
