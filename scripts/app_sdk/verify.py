#!/usr/bin/env python3
"""Validate the four release assets before upload and again after download."""
import argparse
import csv
import io
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
import subprocess
import sys
import tarfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from inputs import locked, sha

BIN = "rk3506-sdk.tar.zst"
SRC = "rk3506-sdk-sources.tar.zst"
META = "rk3506-sdk.json"
SDK = "buildroot/output/rk3506/"
BUNDLE = "app-sdk-sources/"
TRIPLE = "arm-buildroot-linux-gnueabihf"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def inspect(path, source):
    files, notices, meta = set(), {}, {}
    downloads = locked()
    by_name = {Path(rel).name: digest for rel, digest in downloads.items()}
    require(len(by_name) == len(downloads), "ambiguous download name")
    present = set()
    prefix = BUNDLE if source else SDK
    notice = prefix+("notices/" if source else "licenses/")
    with subprocess.Popen(["zstd","-qdc",path],stdout=subprocess.PIPE) as proc:
        with proc.stdout, tarfile.open(fileobj=proc.stdout, mode="r|") as archive:
            for item in archive:
                name = item.name
                require(name not in files and (name == prefix[:-1] or name.startswith(prefix))
                        and ".." not in PurePosixPath(name).parts and name == posixpath.normpath(name)
                        and name.isprintable(), "invalid archive path: "+name)
                files.add(name)
                require(not item.mode & 0o6000 and (item.isdir() or item.isfile() or item.issym() or item.islnk()),
                        "unexpected archive member: "+name)
                if item.isdir():
                    continue
                if item.issym() or item.islnk():
                    parent = posixpath.dirname(name) if item.issym() else ""
                    link = posixpath.normpath(posixpath.join(parent,item.linkname))
                    require(link.startswith(prefix if source else SDK+"host/"), "external link: "+name)
                    if name == SDK+"staging":
                        require(item.issym() and item.linkname == "host/"+TRIPLE+"/sysroot", "bad staging")
                    if item.issym():
                        continue
                if not source:
                    require(name.startswith((SDK+"host/", notice)), "unexpected SDK file: "+name)
                    require(not name.lower().endswith((".pem",".pfx",".p12",".ppk",".key")),
                            "unexpected key file: "+name)
                if item.islnk():
                    continue
                if name.startswith(notice) or (source and Path(name).name in by_name):
                    import hashlib
                    h = hashlib.sha256()
                    with archive.extractfile(item) as stream:
                        if name.startswith(notice) and name.endswith("manifest.csv"):
                            body = stream.read()
                            meta[name[len(notice):]] = body.decode("utf8")
                            h.update(body)
                        else:
                            for block in iter(lambda: stream.read(1024*1024), b""):
                                h.update(block)
                    if name.startswith(notice):
                        notices[name[len(notice):]] = h.hexdigest()
                    else:
                        key = Path(name).name
                        require(h.hexdigest() == by_name[key], "incorrect source: "+key)
                        present.add(key)
        require(proc.wait()==0, "zstd failed")
    require("NOTICE.md" in notices and "host-licenses/COPYING.RUNTIME" in notices
            and "licenses/Linux-LICENSES/exceptions/Linux-syscall-note" in notices, "missing notices")
    components = []
    for side in ("host-",""):
        for row in csv.DictReader(io.StringIO(meta[side+"manifest.csv"])):
            if row["PACKAGE"]=="buildroot":
                continue
            component = row["PACKAGE"]+"-"+row["VERSION"]
            components.append(side+row["PACKAGE"])
            require(any(f.startswith(side+"licenses/"+component+"/") for f in notices), "missing license: "+component)
            if source:
                require(BUNDLE+side+"sources/"+component+"/"+row["SOURCE ARCHIVE"] in files, "missing archive: "+component)
    require(sorted(components)==sorted((HERE/"packages.txt").read_text().split()), "wrong component inventory")
    if source:
        require(present==set(by_name), "missing download inputs")
        for rel in ("buildroot.config","toolchain-wrapper.c","scripts/app_sdk/build.sh",
                    "scripts/app_sdk/downloads.sha256","scripts/app_sdk/pack.py","scripts/export_app_sdk.py"):
            require(BUNDLE+rel in files,"incomplete sources: "+rel)
    else:
        for rel in ("staging","host/bin/cmake","host/bin/"+TRIPLE+"-gcc","host/bin/"+TRIPLE+"-g++",
                    "host/"+TRIPLE+"/sysroot/usr/include/stdio.h"):
            require(SDK+rel in files,"incomplete SDK: "+rel)
    return notices


def verify(folder, tag):
    require(re.fullmatch(r"toolchain-v(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)",tag,re.ASCII),
            "expected toolchain-vX.Y.Z")
    names = [BIN,SRC,META]
    require({p.name for p in folder.iterdir()} == set(names+["SHA256SUMS"])
            and all(p.is_file() and not p.is_symlink() for p in folder.iterdir()), "unexpected files in release")
    hashes = {name:sha(folder/name) for name in names}
    require((folder/"SHA256SUMS").read_text().splitlines() == [f"{hashes[n]}  {n}" for n in sorted(names)],
            "wrong checksums")
    spec = json.loads((folder/META).read_text())
    url = f"https://github.com/PhageStudioEscreen/sdk/releases/download/{tag}/{BIN}"
    require(spec == dict(version=1,target="rk3506",sha256=hashes[BIN],size=(folder/BIN).stat().st_size,url=url),
            "wrong distribution manifest")
    require(inspect(folder/BIN, False)==inspect(folder/SRC, True), "mismatched license inventories")
    print(f"PASS: {tag}, {spec['size']} bytes, SHA-256 {hashes[BIN]}, {len(locked())} verified sources")


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    parser.add_argument("tag")
    args=parser.parse_args()
    verify(args.directory,args.tag)
