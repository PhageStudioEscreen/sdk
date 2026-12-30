"""Import exactly the locked downloads. Never copy an entire firmware cache."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil

HERE = Path(__file__).resolve().parent


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def locked():
    files = {}
    for row in (HERE/"downloads.sha256").read_text("ascii").splitlines():
        match = re.fullmatch(r"([a-f0-9]{64})  ([\w+-][\w.+-]*/[\w+-][\w.+-]*)", row, re.ASCII)
        if not match or match[2] in files:
            raise ValueError("Invalid or duplicate dependency")
        files[match[2]] = match[1]
    if not files:
        raise ValueError("Empty dependency list")
    return files


def copy_checked(src, target, digest):
    if src.is_symlink() or not src.is_file() or src.resolve() != src:
        raise ValueError("Missing source or unexpected link: "+src.name)
    target.parent.mkdir(parents=True, exist_ok=True)
    with src.open("rb") as stream, target.open("xb") as out:
        shutil.copyfileobj(stream, out)
    if sha(target) != digest:
        target.unlink()
        raise ValueError("Wrong dependency digest: "+src.name)


def indexed(bundle):
    result = {}
    for name in ("sources", "host-sources", "build-sources"):
        for file in (bundle/name).glob("*/*"):
            if file.is_file() and not file.is_symlink():
                result.setdefault(file.name, file)
    return result


def populate(source, dl):
    # Input can be either the matching extracted source companion or a Buildroot dl.
    source = source.resolve(strict=True)
    bundled = indexed(source) if (source/"buildroot.config").is_file() else None
    dl.mkdir(parents=True, exist_ok=False)
    for rel, checksum in locked().items():
        path = source/rel if bundled is None else bundled.get(Path(rel).name)
        if path is None:
            raise ValueError("Missing dependency: "+rel)
        copy_checked(path, dl/rel, checksum)


def supplement(bundle, dl):
    # Buildroot legal-info covers shipped components; add non-shipped host tools
    # that are needed to bootstrap from a completely empty download cache.
    files = indexed(bundle)
    for rel, checksum in locked().items():
        source = files.get(Path(rel).name)
        if source:
            if sha(source) != checksum:
                raise ValueError("Source mismatch: "+rel)
        else:
            copy_checked(dl.resolve()/rel, bundle/"build-sources"/rel, checksum)
    scripts = bundle/"scripts/app_sdk"
    scripts.mkdir(parents=True, exist_ok=True)
    shutil.copy2(HERE.parent/"export_app_sdk.py", scripts.parent)
    for name in ("build.sh", "resume.sh", "compile.sh", "smoke.sh", "inputs.py", "downloads.sha256",
                 "packages.txt", "pack.py", "README.md", "NOTICE.md", "revisions.env", "stage.sh", "verify.py"):
        shutil.copy2(HERE/name, scripts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    populate(args.source, args.destination)
