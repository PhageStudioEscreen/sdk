"""Stage public application SDK assets from an isolated build, without uploading."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
if __package__:
    from scripts import export_app_sdk as sdk
    from scripts.app_sdk import inputs
else:
    sys.path.insert(0, str(HERE.parent))
    import export_app_sdk as sdk
    sys.path.insert(0, str(HERE))
    import inputs

PACKAGES = (HERE/"packages.txt").read_text().split()
ROOT = "/work/sdk/buildroot/output/rk3506"
ARCHIVE = "rk3506-sdk.tar.zst"


def check_legal(folder):
    found = set()
    for prefix in ("host-", ""):
        with (folder/(prefix+"manifest.csv")).open(encoding="utf-8") as stream:
            for row in csv.DictReader(stream):
                name = row["PACKAGE"]
                if name == "buildroot":
                    continue
                found.add(prefix+name)
                component = name+"-"+row["VERSION"]
                source = folder/(prefix+"sources")/component/row["SOURCE ARCHIVE"]
                license_dir = folder/(prefix+"licenses")/component
                if not source.is_file() or not any(license_dir.rglob("*")):
                    raise ValueError("Missing sources or licenses: "+component)
    if found != set(PACKAGES):
        raise ValueError("Unexpected legal inventory: "+str(found.symmetric_difference(PACKAGES)))
    for path in ("host-licenses/COPYING.RUNTIME", "licenses/Linux-COPYING", "licenses/Linux-LICENSES/exceptions/Linux-syscall-note"):
        if not (folder/path).is_file():
            raise ValueError("Missing license: "+path)


def check_staging(out):
    # A previous firmware build must not silently add unrelated target libraries.
    with (out/"legal-info/manifest.csv").open(encoding="utf-8") as stream:
        covered = {row["PACKAGE"]+"-"+row["VERSION"] for row in csv.DictReader(stream)}
    covered.update(("skeleton-init-common", "toolchain", "linux-headers-custom"))
    gcc, = (out/"build").glob("host-gcc-final-*/.stamp_host_installed")
    covered.add(gcc.parent.name.removeprefix("host-"))
    installed = {stamp.parent.name for stamp in (out/"build").glob("*/.stamp_staging_installed")}
    if installed - covered:
        raise ValueError("Unaudited staging packages: "+str(sorted(installed - covered)))
    if not covered.issubset(installed):
        raise ValueError("Missing staging packages: "+str(sorted(covered - installed)))


def check_content(path, host):
    data = path.read_bytes()
    if re.search(rb"/home/[^/\s\x00]+/[^\s\x00]*/buildroot/", data):
        raise ValueError("Workstation path in "+path.name)
    for match in re.finditer(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----", data):
        # GLib's certificate parser has a literal PEM delimiter, not a key.
        if path.name.startswith("libgio-2.0.so.") and data[match.end():match.end()+1] == b"\0":
            continue
        # The unmodified public GnuTLS library embeds its self-test vectors.
        # Check the entire literal against its own isolated build object.
        if path.name.startswith("libgnutls.so."):
            end = data.find(b"\0", match.end())
            vectors, = (host.parent/"build").glob("gnutls-*/lib/.libs/crypto-selftests-pk.o")
            if end > match.end() and data[match.start():end+1] in vectors.read_bytes():
                continue
        raise ValueError("Unexpected key material in "+path.name)


def copy_tools(host, dest):
    # Do not ship a firmware SDK's sysroot. Only the isolated application build
    # may be used, including its compiler, headers and target link libraries.
    for pattern in sdk.PATTERNS:
        for path in sorted(host.glob(pattern)):
            if path.name.endswith("-lto-dump"):
                continue
            copy = dest/path.relative_to(host)
            copy.parent.mkdir(parents=True, exist_ok=True)
            if path.is_dir() and not path.is_symlink():
                shutil.copytree(path, copy, symlinks=True, ignore=shutil.ignore_patterns(
                    "*.la", "install-tools", "plugin", "*.pyc", "__pycache__", "*-gdb.py"))
            else:
                shutil.copy2(path, copy, follow_symlinks=False)
    arm_strip = host/"bin"/(sdk.TRIPLE+"-strip")
    for path in sorted(dest.rglob("*")):
        if path.is_symlink():
            if not path.resolve(strict=True).is_relative_to(dest):
                raise ValueError("Uncontained SDK link: "+path.name)
            continue
        if path.is_dir():
            continue
        rel = path.relative_to(dest)
        if not path.is_file() or path.name.lower().startswith(("librk", "librga", "librockit", "rk_mpi_", "rk_comm_")):
            raise ValueError("Unexpected SDK component: "+str(rel))
        with path.open("rb") as stream:
            header = stream.read(20)
        if header.startswith(b"\x7fELF"):
            machine = int.from_bytes(header[18:20], "little")
            if machine == 40:
                subprocess.run([arm_strip, "--strip-debug", path], check=True)
            elif machine == 62:
                current = subprocess.check_output(["patchelf", "--print-rpath", path], text=True).strip()
                if current:
                    lib = os.path.relpath(dest/"lib", path.parent)
                    subprocess.run(["patchelf", "--set-rpath", "$ORIGIN/"+lib, path], check=True)
            else:
                raise ValueError("Unexpected ELF architecture: "+str(rel))
        if header.startswith(b"!<arch>") and path.suffix == ".a" and path.stat().st_size > 8:
            # Keep the archive symbol table independent of the packaging clock.
            subprocess.run([arm_strip, "--enable-deterministic-archives", "--strip-debug", path], check=True)
        check_content(path, host)


def collect(work, folder, tag=None):
    if tag is not None and not re.fullmatch(r"toolchain-v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", tag):
        raise ValueError("Expected an immutable toolchain-vX.Y.Z release tag")
    if (work/"packages").read_text().split() != PACKAGES:
        raise ValueError("Unexpected package selection")
    br = work/"sdk/buildroot"
    out = br/"output/rk3506"
    legal = out/"legal-info"
    check_legal(legal)
    check_staging(out)
    if (out/".config").read_bytes() != (legal/"buildroot.config").read_bytes():
        raise ValueError("Build configuration changed after legal-info")
    if ROOT+"/host/lib" not in subprocess.check_output(
            ["patchelf", "--print-rpath", out/"host/bin"/(sdk.TRIPLE+"-gcc.br_real")], text=True):
        raise ValueError("Run the isolated build first; do not publish a workstation toolchain")
    url = f"https://github.com/PhageStudioEscreen/sdk/releases/download/{tag}/{ARCHIVE}" if tag else None
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp).resolve()
        host = stage/"host"
        copy_tools(out/"host", host)
        source = stage/"app-sdk-sources"
        notices = source/"notices"
        notices.mkdir(parents=True)
        for prefix in ("", "host-"):
            shutil.copytree(legal/(prefix+"licenses"), notices/(prefix+"licenses"))
            shutil.copy2(legal/(prefix+"manifest.csv"), notices)
            shutil.copytree(legal/(prefix+"sources"), source/(prefix+"sources"))
        shutil.copy2(legal/"buildroot.config", source)
        for name in ("toolchain-wrapper.c", "toolchain-wrapper.mk"):
            shutil.copy2(br/"toolchain"/name, source)
        for rel in ("include/uapi", "arch/arm/include/uapi"):
            shutil.copytree(work/"sdk/kernel"/rel, source/"kernel"/rel)
        inputs.supplement(source, br/"dl")
        shutil.copy2(HERE/"NOTICE.md", notices)
        spec = sdk.export(host, folder, url, notices=notices)
        subprocess.run(["tar", "--sort=name", "--mtime=@0", "--owner=0", "--group=0", "--numeric-owner",
                        "--zstd", "-cf", folder/"rk3506-sdk-sources.tar.zst", "-C", stage, source.name], check=True)
    lines = []
    for path in sorted(folder.iterdir()):
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024*1024), b""):
                digest.update(chunk)
        lines.append(f"{digest.hexdigest()}  {path.name}\n")
    (folder/"SHA256SUMS").write_text("".join(lines), "ascii")
    return spec


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("tag", nargs="?", help="Omit for an offline manifest without a URL")
    args = parser.parse_args()
    print(json.dumps(collect(args.work.resolve(), args.output.resolve(), args.tag), indent=2))
