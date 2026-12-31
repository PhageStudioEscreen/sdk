"""Boot the Recovery FIT's actual initramfs in a diskless ARM VM, not on the keyboard."""

import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build import check, prop, verify  # noqa: E402


def boot(qemu, kernel, folder, memory, model, expected, interrupt=False):
    dtb = folder / "virt.dtb"
    args = [
        qemu,
        "-cpu",
        "cortex-a7",
        "-smp",
        "1",
        "-m",
        f"{memory}M",
        "-nodefaults",
        "-nic",
        "none",
        "-display",
        "none",
        "-serial",
        "stdio",
        "-no-reboot",
    ]
    subprocess.run(
        [*args, "-M", "virt,dumpdtb=" + str(dtb)],
        check=True,
        timeout=10,
        stdin=subprocess.DEVNULL,
        capture_output=True,
    )
    subprocess.run(["fdtput", "-t", "s", dtb, "/", "model", model], check=True)
    # QEMU virt has a PL011 and neither the Rockchip secure monitor nor its display engine.
    # These switches are exclusively for this VM, never written to the deliverable FIT.
    cmdline = (
        "console=ttyAMA0,115200 earlycon=pl011,0x09000000 rdinit=/init "
        "initcall_blacklist=sip_firmware_init,rockchip_drm_init panic=1"
    )
    cmd = [
        *args,
        "-M",
        "virt",
        "-kernel",
        kernel,
        "-dtb",
        dtb,
        "-initrd",
        folder / "from-fit.cpio",
        "-append",
        cmdline,
    ]
    marker = "ESCREEN_RECOVERY_PROBE "
    init = "Run /init as init process"
    logfile = folder / "console.log"
    with (
        logfile.open("wb") as console,
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=console, stderr=subprocess.STDOUT) as vm,
    ):
        try:
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                text = logfile.read_text(errors="replace")
                if vm.poll() is not None or "Kernel panic" in text or "Oops:" in text:
                    raise RuntimeError("virtual kernel stopped: " + text[-900:])
                if init in text and interrupt:
                    time.sleep(0.5)
                    check(
                        vm.poll() is None and marker not in logfile.read_text(errors="replace"),
                        "guest did not stay in the inspection stage",
                    )
                    vm.kill()
                    vm.wait(timeout=5)
                    print(f"{memory} MiB: interrupted after /init, before diagnosis")
                    return
                if marker in text and "power cycle to exit" in text:
                    line = next(x for x in text.splitlines() if marker in x)
                    check(init in text and text.index(init) < text.index(marker), "missing PID 1 log")
                    check(
                        line
                        == marker + expected + "; panel=unavailable; no disk writes, power cycle to exit",
                        "unexpected result: " + line,
                    )
                    print(f"{memory} MiB: {line}")
                    return
                time.sleep(0.1)
            raise RuntimeError("guest timeout: " + text[-900:])
        finally:
            if vm.poll() is None:
                vm.kill()
                vm.wait(timeout=5)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("sdk", type=Path)
    ap.add_argument("probe", type=Path)
    ap.add_argument("virt_kernel", type=Path)
    ap.add_argument("--qemu", default="qemu-system-arm")
    args = ap.parse_args()
    dest = args.probe.resolve(strict=True)
    fit = dest / "diagnostic-only.itb"
    files = dict(
        kernel=args.sdk / "kernel-6.1/arch/arm/boot/zImage",
        fdt=dest / "probe.dtb",
        ramdisk=dest / "probe.cpio",
        resource=dest / "probe-resource.img",
    )
    verify(fit, files)
    position = int(prop(fit, "/images/ramdisk", "data-position", "u"))
    size = int(prop(fit, "/images/ramdisk", "data-size", "u"))
    with fit.open("rb") as f:
        f.seek(position)
        cpio = f.read(size)
    check(cpio == files["ramdisk"].read_bytes(), "changed ramdisk")
    contents = subprocess.check_output(["cpio", "-it", "--quiet"], input=cpio).decode().splitlines()
    check(
        contents == ["proc", "sys", "dev", "dev/console", "dev/fb0", "init"], "unexpected initramfs entries"
    )
    print("Verified FIT initramfs SHA256:", hashlib.sha256(cpio).hexdigest(), flush=True)
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work)
        (folder / "from-fit.cpio").write_bytes(cpio)
        model = prop(files["fdt"], "/", "model")
        boot(args.qemu, args.virt_kernel, folder, 88, model, "NO_EMMC", interrupt=True)
        boot(args.qemu, args.virt_kernel, folder, 88, model, "NO_EMMC")
        boot(args.qemu, args.virt_kernel, folder, 64, "QEMU wrong board", "WRONG_MODEL")
        boot(args.qemu, args.virt_kernel, folder, 64, model, "NO_EMMC")


if __name__ == "__main__":
    main()
