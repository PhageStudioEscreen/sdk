"""Operator maintenance after a successful O2 acceptance. Never run on a pending trial."""

import gzip
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile

sys.path[:0] = ["/usr/libexec/pgs/ota", "/usr/libexec/pgs/history"]


def compact(folder, part, size, expected):
    import transfer
    from storage import require, sync

    source = folder / (part + ".old")
    result = folder / (part + ".old.gz")
    if not source.exists():
        require(transfer.size(result) > 0, "MISSING")
        return
    require(transfer.size(source) == size, "BAD_BACKUP")
    if not os.path.lexists(result):
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
            name = Path(out.name)
            try:
                h = hashlib.sha256()
                with (
                    source.open("rb") as raw,
                    gzip.GzipFile(filename="", fileobj=out, mode="wb", compresslevel=1, mtime=0) as gz,
                ):
                    for i, b in enumerate(iter(lambda: raw.read(256 * 1024), b"")):
                        if i % 32 == 0:
                            require(shutil.disk_usage(folder).free > 96 << 20, "NO_SPACE")
                        h.update(b)
                        gz.write(b)
                out.flush()
                os.fsync(out.fileno())
                require(h.hexdigest() == expected, "BAD_BACKUP")
                name.rename(result)
                sync(folder)
            finally:
                name.unlink(missing_ok=True)
    require(transfer.size(result) > 0, "BAD_BACKUP")
    h = hashlib.sha256()
    total = 0
    with gzip.open(result, "rb") as gz:
        for data in iter(lambda: gz.read(256 * 1024), b""):
            total += len(data)
            require(total <= size, "BAD_BACKUP")
            h.update(data)
    require(total == size and h.hexdigest() == expected, "BAD_BACKUP")
    source.unlink()
    sync(folder)
    print(part, "verified", total, "->", result.stat().st_size, flush=True)


def main():
    import updater
    import transaction as tx
    from storage import ID, directory, locked, require, Store

    os.umask(0o077)
    os.nice(15)
    client = updater.device()
    with locked(client.folder), tx.partition("misc", True) as misc, locked(Path("/userdata/pgs/backups")):
        job = tx.read_journal(misc)
        require(
            job
            and job["phase"] == "healthy"
            and job["device"] == tx.identity()
            and client.current == job["target"]
            and sys.argv[1:] == ["--confirmed", client.current]
            and tx.chunk(misc, 32, tx.BCB) == bytes(32)
            and ID.fullmatch(job["history"]),
            "NOT_CONFIRMED",
        )
        cid = (tx.MEDIA / "device/cid").read_text().strip().lower()
        require(Store(Path("/userdata/pgs/backups"), cid).verify(job["history"])["protected"], "BAD_BACKUP")
        backup = client.folder / ("previous-" + job["history"])
        directory(backup, private=True, device=client.folder.stat().st_dev)
        for part in ("boot", "rootfs"):
            compact(backup, part, tx.SIZES[part], job[part])


if __name__ == "__main__":
    main()
