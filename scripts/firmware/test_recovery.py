"""Run the actual recovery init against disposable proc/sys trees; never access USB."""

import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from .recovery.build import resources


class Probe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        t = tempfile.TemporaryDirectory()
        cls.addClassCleanup(t.cleanup)
        binary = Path(t.name) / "probe"
        recipe = Path(__file__).resolve().with_name("recovery")
        subprocess.run([sys.executable, "-IB", recipe / "labels.py", Path(t.name) / "labels.h"], check=True)
        subprocess.run(
            [
                "cc",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                "-o",
                binary,
                "-I",
                t.name,
                recipe / "probe.c",
                recipe / "display.c",
            ],
            check=True,
        )
        cls.layout_test = Path(t.name) / "test_display"
        subprocess.run(
            [
                "cc",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                "-I",
                t.name,
                recipe / "test_display.c",
                recipe / "display.c",
                "-o",
                cls.layout_test,
            ],
            check=True,
        )
        cls.output_test = Path(t.name) / "test_output"
        subprocess.run(
            [
                "cc",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-O2",
                "-I",
                t.name,
                recipe / "test_output.c",
                "-o",
                cls.output_test,
            ],
            check=True,
        )
        cls.commands = [[binary]]
        if os.environ.get("ESCREEN_PROBE_INIT"):
            cls.commands.append(["qemu-arm-static", Path(os.environ["ESCREEN_PROBE_INIT"]).resolve()])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.mmc = self.home / "sys/block/mmcblk0"
        (self.mmc / "device").mkdir(parents=True)
        (self.mmc / "device/type").write_text("MMC\n")
        (self.mmc / "size").write_text("7634944\n")
        self.model = self.home / "sys/firmware/devicetree/base/model"
        self.model.parent.mkdir(parents=True)
        self.model.write_bytes(b"PhageStudio EScreen 1.91\0")
        self.mounts = self.home / "proc/self/mountinfo"
        self.mounts.parent.mkdir(parents=True)
        self.mounts.write_text("1 0 0:1 / / rw - rootfs rootfs rw\n")

    def layout(self, size):
        parts = [("uboot", 4), ("boot", 32 if size else 12), ("rootfs", size or 1536)]
        if size:
            parts.extend([("recovery", 128), ("misc", 12)])
        start = 8192
        for i, (name, mib) in enumerate(parts + [("userdata", 0)], 1):
            p = self.mmc / f"mmcblk0p{i}"
            p.mkdir()
            n = mib * 2048 if mib else 7634944 - start - 33
            (p / "start").write_text(str(start))
            (p / "size").write_text(str(n))
            (p / "uevent").write_text(f"MAJOR=179\nPARTNAME={name}\n")
            start += n

    def expect(self, status):
        before = {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()}
        native = None
        for cmd in self.commands:
            actual = subprocess.check_output([*cmd, "--inspect"], cwd=self.home, timeout=5, text=True)
            self.assertEqual(actual.strip(), status)
            frame = subprocess.check_output([*cmd, "--preview"], cwd=self.home, timeout=5)
            header = b"P6\n536 240\n255\n"
            self.assertTrue(frame.startswith(header))
            self.assertEqual(len(frame), len(header) + 536 * 240 * 3)
            self.assertGreater(frame.count(b"\xff\xff\xff"), 100)
            if native is not None:
                self.assertEqual(native, frame)
            native = frame
            self.assertEqual(before, {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()})

    def test_layout_and_guard_bytes(self):
        subprocess.run([self.layout_test], cwd=self.home, check=True, timeout=5)

    def test_output_errors_and_reconnect(self):
        subprocess.run([self.output_test], cwd=self.home, check=True, timeout=5)

    def test_nonstandard_state_label_rejected(self):
        self.layout(1536)
        (self.mmc / "mmcblk0p5/uevent").write_text("PARTNAME=pgs-state\n")
        self.expect("BAD_LABEL")

    def test_original_needs_migration(self):
        self.layout(0)
        self.expect("MIGRATION_REQUIRED")

    def test_mounted_running_system_and_unmounted_layout(self):
        self.layout(0)
        self.mounts.write_text(
            "16 1 179:3 / / rw - ext4 /dev/root rw\n28 16 179:4 / /userdata rw - ext4 /dev/mmcblk0p4 rw\n"
        )
        self.expect("MOUNTED_OR_UNKNOWN")
        self.mounts.write_text("1 0 0:1 / / rw - rootfs rootfs rw\n")
        self.expect("MIGRATION_REQUIRED")

    def test_candidates(self):
        self.layout(1376)
        self.expect("PROBE_ONLY_1376")
        (self.mmc / "mmcblk0p7").mkdir()
        self.expect("UNKNOWN_LAYOUT")

    def test_wrong_position_or_size(self):
        self.layout(1536)
        self.expect("PROBE_ONLY_1536")
        (self.mmc / "mmcblk0p6/start").write_text("3186688")
        self.expect("BAD_START")
        (self.mmc / "mmcblk0p3/size").write_text("0")
        self.expect("BAD_SIZE")

    def test_wrong_name_mount_and_model(self):
        self.layout(1536)
        (self.mmc / "mmcblk0p4/uevent").write_text("PARTNAME=userdata\n")
        self.expect("BAD_LABEL")
        self.mounts.write_text("1 0 179:3 / / rw - ext4 /dev/root rw\n")
        self.expect("MOUNTED_OR_UNKNOWN")
        self.model.write_text("other")
        self.expect("WRONG_MODEL")

    def test_truncated_and_wrong_medium(self):
        self.layout(1376)
        (self.mmc / "mmcblk0p6/size").write_text("1")
        self.expect("BAD_GPT_TAIL")
        (self.mmc / "device/type").write_text("SD\n")
        self.expect("NO_EMMC")


class ResourceImage(unittest.TestCase):
    def image(self, names):
        count = len(names)
        raw = bytearray((1 + 2 * count) * 512)
        struct.pack_into("<4sHHBBBxI", raw, 0, b"RSCE", 0, 0, 1, 1, 1, count)
        for i, name in enumerate(names, 1):
            data = b"component-" + bytes([i])
            offset = count + i
            start = 512 * offset
            raw[start : start + len(data)] = data
            struct.pack_into(
                "<4s220s32sIII",
                raw,
                512 * i,
                b"ENTR",
                name,
                hashlib.sha1(data).digest(),
                20,
                offset,
                len(data),
            )
        return raw

    def test_preserve_every_logo(self):
        names = [b"rk-kernel.dtb", b"logo.bmp", b"logo_loader.bmp"]
        original = self.image(names)
        parsed = resources(original)
        self.assertEqual([name.decode() for name in names], list(parsed))
        self.assertEqual(parsed["logo_loader.bmp"], b"component-\x03")

    def test_reject_invalid_archive(self):
        for names in ([b"logo.bmp"], [b"rk-kernel.dtb"] * 2, [b"rk-kernel.dtb", b"../logo.bmp"]):
            with self.assertRaises(ValueError):
                resources(self.image(names))
        raw = self.image([b"rk-kernel.dtb", b"logo.bmp"])
        with self.assertRaises(ValueError):
            resources(raw[:-512])
        raw[1536] ^= 1
        with self.assertRaisesRegex(ValueError, "checksum"):
            resources(raw)
