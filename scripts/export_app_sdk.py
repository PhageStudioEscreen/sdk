"""Export only the Linux x64 ARM application toolchain. Does not publish anything."""
import argparse
import hashlib
import json
import posixpath
from pathlib import Path
import subprocess
import tarfile

TRIPLE = "arm-buildroot-linux-gnueabihf"


PATTERNS = ["bin/toolchain-wrapper", "bin/cmake", "bin/"+TRIPLE+"-*", "lib/gcc", "libexec/gcc",
            "lib/libgmp.so*", "lib/libmpc.so*", "lib/libmpfr.so*", "lib/libz.so*", "lib/libzstd.so*",
            "share/cmake-*/Modules", "share/cmake-*/include", TRIPLE+"/bin", TRIPLE+"/lib", TRIPLE+"/include",
            TRIPLE+"/sysroot/lib", TRIPLE+"/sysroot/usr/include", TRIPLE+"/sysroot/usr/lib"]


def normalize(info):
    if not (info.isfile() or info.isdir() or info.issym() or info.islnk()):
        raise ValueError(info.name)
    if info.issym() or info.islnk():
        parent = posixpath.dirname(info.name) if info.issym() else ""
        target = posixpath.normpath(posixpath.join(parent, info.linkname))
        if not target.startswith("buildroot/output/rk3506/host/"):
            raise ValueError("SDK link outside host: "+info.name)
    if info.name.lower().endswith((".pfx", ".p12", ".pem", ".key", ".ppk")):
        raise ValueError("Unexpected key material: "+info.name)
    info.uid = info.gid = info.mtime = 0
    info.uname = info.gname = ""
    info.mode &= 0o755
    return info


def export(host, output, url=None, *, notices=None):
    host = host.resolve(strict=True)
    output.mkdir(exist_ok=False)
    compiler = host/"bin"/(TRIPLE+"-gcc")
    if subprocess.check_output([compiler, "-dumpmachine"], text=True).strip() != TRIPLE:
        raise ValueError("Wrong compiler")
    archive = output/"rk3506-sdk.tar.zst"
    prefix = "buildroot/output/rk3506/"
    with subprocess.Popen(["zstd", "-T2", "-6", "-q", "-o", archive], stdin=subprocess.PIPE) as proc:
        with proc.stdin, tarfile.open(fileobj=proc.stdin, mode="w|") as out:
            for pattern in PATTERNS:
                for path in sorted(host.glob(pattern)):
                    out.add(path, arcname=prefix+"host/"+str(path.relative_to(host)), filter=normalize)
            if notices is not None:
                out.add(notices, arcname=prefix+"licenses", filter=normalize)
            link = tarfile.TarInfo(prefix+"staging")
            link.type, link.linkname, link.mode = tarfile.SYMTYPE, "host/"+TRIPLE+"/sysroot", 0o777
            out.addfile(link)
        if proc.wait():
            raise RuntimeError("zstd failed")
    digest = hashlib.sha256()
    with archive.open("rb") as f:
        for chunk in iter(lambda: f.read(1024*1024), b""):
            digest.update(chunk)
    manifest = dict(target="rk3506", version=1, sha256=digest.hexdigest(), size=archive.stat().st_size)
    if url:
        manifest["url"] = url
    (output/"rk3506-sdk.json").write_text(json.dumps(manifest, indent=2)+"\n", "utf8")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--url", help="Approved HTTPS distribution URL of this exact archive")
    args = parser.parse_args()
    print(json.dumps(export(args.host, args.output, args.url)))
