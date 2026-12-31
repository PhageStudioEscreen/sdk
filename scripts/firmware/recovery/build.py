"""Build an isolated, diagnostic-only 1.91 recovery FIT from existing SDK outputs."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def prop(path, node, field, kind="s"):
    return subprocess.check_output(["fdtget", "-t", kind, path, node, field], text=True).strip()


def resources(blob):
    """Read the bounded 1.91 RSCE layout; never extract arbitrary paths."""
    check(
        512 <= len(blob) <= 32 << 20 and blob[:11] == b"RSCE" + bytes(4) + bytes([1] * 3),
        "unexpected Rockchip resource header",
    )
    count = struct.unpack_from("<I", blob, 12)[0]
    check(1 <= count <= 32 and (count + 1) * 512 <= len(blob), "invalid resource count")
    result = {}
    end = (count + 1) * 512
    for index in range(1, count + 1):
        tag, raw, checksum, length, offset, size = struct.unpack_from("<4s220s32sIII", blob, index * 512)
        name = raw.partition(b"\0")[0].decode("ascii")
        check(
            tag == b"ENTR"
            and name not in result
            and (name == "rk-kernel.dtb" or re.fullmatch(r"logo[a-z0-9_]*\.bmp", name)),
            "bad resource entry",
        )
        start = offset * 512
        check(start >= end and 0 < size <= len(blob) - start, "invalid resource extent")
        end = start + size
        data = blob[start:end]
        # RSCE uses its own legacy file checksums inside the SHA-256 protected FIT component.
        check(
            length in (20, 32)
            and hashlib.new({20: "sha1", 32: "sha256"}[length], data).digest() == checksum[:length],
            "resource checksum mismatch: " + name,
        )
        result[name] = data
    check("rk-kernel.dtb" in result, "missing resource device tree")
    return result


def recovery_resource(kernel, work, dtb, original):
    # U-Boot may reuse its preprocessed resource DTB instead of the /images/fdt blob.
    src = kernel / "resource.img"
    check(src.stat().st_size <= 32 << 20, "oversize resource image")
    entries = resources(src.read_bytes())
    check(entries["rk-kernel.dtb"] == original.read_bytes(), "kernel and resource DTBs disagree")
    entries["rk-kernel.dtb"] = dtb.read_bytes()
    output = work / "probe-resource.img"
    with tempfile.TemporaryDirectory(dir=work) as stage:
        for name, data in entries.items():
            (Path(stage) / name).write_bytes(data)
        subprocess.run(
            [
                kernel / "scripts/resource_tool",
                "--pack",
                "--image=" + str(output),
                "rk-kernel.dtb",
                *(n for n in entries if n != "rk-kernel.dtb"),
            ],
            cwd=stage,
            check=True,
        )
    check(resources(output.read_bytes()) == entries, "repacked recovery resources differ")
    return output


def verify(fit, files):
    check(prop(fit, "/configurations", "default") == "conf", "wrong FIT configuration")
    for name, original in files.items():
        field = "multi" if name == "resource" else name
        check(prop(fit, "/configurations/conf", field) == name, "unbound FIT component")
        node = "/images/" + name
        position = int(prop(fit, node, "data-position", "u"))
        size = int(prop(fit, node, "data-size", "u"))
        check(position >= 2048 and 0 < size == original.stat().st_size, "unexpected FIT extent")
        with fit.open("rb") as f:
            f.seek(position)
            data = f.read(size)
        check(data == original.read_bytes(), "FIT payload mismatch: " + name)
        check(prop(fit, node + "/hash", "algo") == "sha256", "unexpected FIT hash")
        expected = bytes(int(x, 16) for x in prop(fit, node + "/hash", "value", "bx").split())
        check(hashlib.sha256(data).digest() == expected, "incorrect FIT hash: " + name)
        if name == "resource":
            check(
                resources(data)["rk-kernel.dtb"] == files["fdt"].read_bytes(),
                "FIT and resource recovery DTBs disagree",
            )


def build(sdk, dest):
    check(not os.path.lexists(dest), "use a new output directory")
    check(not dest.is_relative_to(sdk), "keep diagnostics outside the SDK")
    kernel = sdk / "kernel-6.1"
    host = sdk / "buildroot/output/rockchip_rk3506_pgs/host"
    board = sdk / "device/rockchip/.chips/rk3506"
    config = set((kernel / ".config").read_text().splitlines())
    for option in (
        "BLK_DEV_INITRD",
        "PROC_FS",
        "SYSFS",
        "BINFMT_ELF",
        "MMC_BLOCK",
        "FB",
        "DRM_FBDEV_EMULATION",
        "DRM_ROCKCHIP",
        "ROCKCHIP_DW_MIPI_DSI",
        "DRM_PANEL_SIMPLE",
    ):
        check("CONFIG_" + option + "=y" in config, "kernel lacks " + option)
    check(
        'CONFIG_INITRAMFS_SOURCE=""' in config and "CONFIG_CMDLINE_FORCE=y" not in config,
        "unexpected embedded initramfs or fixed boot arguments",
    )
    with tempfile.TemporaryDirectory(dir=dest.parent) as t:
        work = Path(t)

        def run(*cmd):
            subprocess.run(cmd, cwd=work, check=True)

        recipe = Path(__file__).resolve().parent
        if os.getenv("ESCREEN_LABELS"):
            shutil.copyfile(os.environ["ESCREEN_LABELS"],work/"labels.h")
        else:
            run(sys.executable, "-IB", recipe / "labels.py", work / "labels.h")
        run(
            host / "bin/arm-buildroot-linux-gnueabihf-gcc",
            "-static",
            "-Os",
            "-s",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-o",
            "init",
            "-I",
            work,
            recipe / "probe.c",
            recipe / "display.c",
        )
        # The normal kernel has no CONFIG_RD_GZIP. Keep the minimal cpio uncompressed.
        (work / "init.list").write_text(
            "dir /proc 0555 0 0\ndir /sys 0555 0 0\ndir /dev 0755 0 0\n"
            "nod /dev/console 0600 0 0 c 5 1\nnod /dev/fb0 0600 0 0 c 29 0\nfile /init init 0755 0 0\n"
        )
        with (work / "probe.cpio").open("xb") as output:
            subprocess.run([kernel / "usr/gen_init_cpio", "init.list"], cwd=work, stdout=output, check=True)
        dtb = work / "probe.dtb"
        original = kernel / "arch/arm/boot/dts/rk3506g-pgs-escreen-191.dtb"
        shutil.copyfile(original, dtb)
        check(prop(dtb, "/", "model") == "PhageStudio EScreen 1.91", "wrong board")
        args = [
            x for x in prop(dtb, "/chosen", "bootargs").split() if x.startswith(("earlycon=", "console="))
        ]
        args.extend(["rdinit=/init", "escreen.recovery=probe"])
        run("fdtput", "-t", "s", dtb, "/chosen", "bootargs", " ".join(args))
        check(prop(dtb, "/chosen", "bootargs").split() == args, "incorrect ramdisk arguments")
        files = dict(
            kernel=kernel / "arch/arm/boot/zImage",
            fdt=dtb,
            ramdisk=work / "probe.cpio",
            resource=recovery_resource(kernel, work, dtb, original),
        )
        # Reuse the board's FIT load addresses. No release signing or Rockchip update tools.
        fit = work / "diagnostic-only.itb"
        run(
            sdk / "device/rockchip/common/scripts/mk-fitimage.sh",
            fit,
            board / "zboot4recovery.its",
            files["kernel"],
            dtb,
            files["resource"],
            files["ramdisk"],
        )
        verify(fit, files)
        check(fit.stat().st_size <= 128 << 20, "exceeds candidate recovery budget")
        summary = dict(
            purpose="probe-only",
            device_tree_sha256=hashlib.sha256(dtb.read_bytes()).hexdigest(),
            display="rockchipdrmfb:240x536:xrgb8888",
            flashable_release=False,
            bootargs=args,
            bytes=fit.stat().st_size,
            ramdisk_bytes=files["ramdisk"].stat().st_size,
            sha256=hashlib.sha256(fit.read_bytes()).hexdigest(),
        )
        (work / "probe.json").write_text(json.dumps(summary, indent=2) + "\n")
        work.rename(dest)
    print(json.dumps(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sdk", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.sdk.resolve(), args.output.parent.resolve() / args.output.name)
