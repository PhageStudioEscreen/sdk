"""Repack a checked diagnostic FIT as a separate, offline installer. No signing keys are copied."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build import check, prop, verify


def ramdisk(sdk, work, key, channel):
    output = sdk / "buildroot/output/rockchip_rk3506_pgs"
    target = output / "target"
    overlay = sdk / "buildroot/board/rockchip/rk3506/pgs-overlay/usr/libexec/pgs"
    py = target / "usr/lib/python3.11"
    recipe = Path(__file__).resolve().parent
    # Include a bounded set of standard modules, never site-packages, credentials
    # or the device's user-supplied Python programs.
    with zipfile.ZipFile(work / "python311.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for folder in ("", "encodings", "json", "re", "collections", "urllib", "importlib", "ctypes"):
            for path in sorted((py / folder).glob("*.pyc")):
                z.write(path, str(path.relative_to(py)))
    public = key.read_bytes()
    check(
        re.fullmatch(
            rb"-----BEGIN PUBLIC KEY-----\nMCowBQYDK2VwAyEA[A-Za-z0-9+/]{43}=\n-----END PUBLIC KEY-----\n?",
            public,
        ),
        "supply canonical Ed25519 public key only",
    )
    (work / "channel").write_text(channel)
    files = {
        "/etc/channel": work / "channel",
        "/etc/escreen-ota.pub": key,
        "/ota/install.py": recipe / "install.py",
        "/usr/lib/python311.zip": work / "python311.zip",
        "/init": work / "init",
    }
    for name in (
        "ota/transaction",
        "ota/handoff",
        "ota/preserve",
        "ota/transfer",
        "ota/updater",
        "ota/upkeep",
        "ota/manifest",
        "history/schedule",
        "history/storage",
    ):
        files["/ota/" + name.split("/")[1] + ".py"] = overlay / (name + ".py")

    def elf(path):
        if path in files:
            return
        source = (target / path.lstrip("/")).resolve(strict=True)
        check(source.is_relative_to(target), "non-target dependency")
        files[path] = source
        # readelf translates "Shared library" on localized build hosts.
        info = subprocess.check_output(["readelf", "-d", source], text=True,
                                       env=dict(os.environ, LC_ALL="C", LANGUAGE="C"))
        needed = re.findall(r"\(NEEDED\).*?\[([^/\]]+)\]", info)
        check(len(needed)==info.count("(NEEDED)"), "Unrecognized dynamic dependency")
        for lib in needed:
            elf("/usr/lib/" + lib)

    elf("/usr/lib/ld-linux-armhf.so.3")
    elf("/usr/bin/python3.11")
    elf("/usr/bin/openssl")
    for path in sorted((py / "lib-dynload").glob("*.so")):
        if path.name.split(".")[0] in (
            "_hashlib",
            "_sha256",
            "_sha512",
            "_ctypes",
            "_struct",
            "_datetime",
            "_json",
            "_random",
            "_posixsubprocess",
            "_bisect",
            "_opcode",
            "_typing",
            "_socket",
            "_blake2",
            "_sha1",
            "_md5",
            "array",
            "binascii",
            "fcntl",
            "math",
            "select",
            "zlib",
            "unicodedata",
            "_heapq",
            "_pickle",
            "_csv",
            "_contextvars",
            "_queue",
            "_multibytecodec",
            "_sha3",
            "_statistics",
            "_uuid",
        ):
            elf("/usr/lib/python3.11/lib-dynload/" + path.name)
    required = {"/usr/lib/" + name for name in ("libpython3.11.so.1.0","libc.so.6","libcrypto.so.3","libz.so.1")}
    check(required <= files.keys(), "Incomplete Recovery runtime")
    lines = [
        "dir /" + d + " 0755 0 0"
        for d in (
            "dev",
            "proc",
            "sys",
            "tmp",
            "system",
            "userdata",
            "etc",
            "ota",
            "usr",
            "usr/bin",
            "usr/lib",
            "usr/lib/python3.11",
            "usr/lib/python3.11/lib-dynload",
        )
    ]
    lines += [
        "slink /lib usr/lib 0777 0 0",
        "nod /dev/console 0600 0 0 c 5 1",
        "nod /dev/null 0666 0 0 c 1 3",
        "nod /dev/urandom 0444 0 0 c 1 9",
        "nod /dev/fb0 0600 0 0 c 29 0",
        "nod /dev/watchdog 0600 0 0 c 10 130",
    ]
    lines += [f"nod /dev/mmcblk0p{i} 0600 0 0 b 179 {i}" for i in (2, 3, 4, 5, 6)]
    lines += [f"file {dst} {src} 0755 0 0" for dst, src in files.items()]
    (work / "init.list").write_text("\n".join(lines) + "\n")
    with (work / "install.cpio").open("wb") as out:
        subprocess.run(
            [sdk / "kernel-6.1/usr/gen_init_cpio", "init.list"], stdout=out, cwd=work, check=True
        )


def build(sdk, probe, key, dest, channel):
    recipe = Path(__file__).resolve().parent
    check(not dest.exists() and not dest.is_relative_to(sdk), "use new directory outside SDK")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        work = Path(tmp)
        files = {
            "fdt": probe / "probe.dtb",
            "ramdisk": probe / "probe.cpio",
            "resource": probe / "probe-resource.img",
        }
        fit = probe / "diagnostic-only.itb"
        kernel = work / "zImage"
        with fit.open("rb") as f:
            f.seek(int(prop(fit, "/images/kernel", "data-position", "u")))
            kernel.write_bytes(f.read(int(prop(fit, "/images/kernel", "data-size", "u"))))
        files["kernel"] = kernel
        verify(fit, files)
        check(
            prop(files["fdt"], "/", "model") == "PhageStudio EScreen 1.91"
            and "rdinit=/init" in prop(files["fdt"], "/chosen", "bootargs").split(),
            "bad diagnostic kernel",
        )
        if os.getenv("ESCREEN_LABELS"):
            shutil.copyfile(os.environ["ESCREEN_LABELS"],work/"labels.h")
        else:
            subprocess.run(["python3", "-IB", recipe / "labels.py", work / "labels.h"], check=True)
        cc = sdk / "buildroot/output/rockchip_rk3506_pgs/host/bin/arm-buildroot-linux-gnueabihf-gcc"
        subprocess.run(
            [
                cc,
                "-static",
                "-Os",
                "-s",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-DESCREEN_OTA",
                "-I",
                work,
                recipe / "probe.c",
                recipe / "display.c",
                "-o",
                work / "init",
            ],
            check=True,
        )
        ramdisk(sdk, work, key, channel)
        files["ramdisk"] = work / "install.cpio"
        result = work / "recovery.img"
        subprocess.run(
            [
                sdk / "device/rockchip/common/scripts/mk-fitimage.sh",
                result,
                sdk / "device/rockchip/.chips/rk3506/zboot4recovery.its",
                kernel,
                files["fdt"],
                files["resource"],
                files["ramdisk"],
            ],
            check=True,
        )
        verify(result, files)
        check(result.stat().st_size < 32 << 20, "check load addresses for this ramdisk")
        dest.mkdir()
        # Provision the main firmware against this exact image and key. Do not
        # use the size of the recovery partition, which can include padding.
        identity = dict(
            channel=channel,
            usb_verify=2,
            bytes=result.stat().st_size,
            sha256=hashlib.sha256(result.read_bytes()).hexdigest(),
            public_sha256=hashlib.sha256(key.read_bytes()).hexdigest(),
        )
        (dest / "escreen-recovery.json").write_text(json.dumps(identity, indent=2) + "\n")
        for name in ("recovery.img", "install.cpio", "init.list", "init"):
            shutil.copy2(work / name, dest / name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sdk", "probe", "public", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--channel", choices=["stable", "engineering"], required=True)
    args = parser.parse_args()
    build(
        args.sdk.resolve(), args.probe.resolve(), args.public.resolve(), args.output.resolve(), args.channel
    )
