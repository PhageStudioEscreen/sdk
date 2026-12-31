"""Replay two OTA transitions against the real transaction and storage modules, never a device."""

import contextlib
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


class Continuity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        buildroot = Path(
            os.environ.get("ESCREEN_BUILDROOT", Path(__file__).resolve().parents[3] / "sdk/buildroot")
        )
        lib = buildroot / "board/rockchip/rk3506/pgs-overlay/usr/libexec/pgs"
        if not (lib / "ota/transaction.py").is_file():
            if "ESCREEN_BUILDROOT" in os.environ:
                raise RuntimeError("The selected Buildroot checkout is incomplete")
            raise unittest.SkipTest("Set ESCREEN_BUILDROOT to the matching Buildroot checkout")
        paths = patch.object(sys, "path", [str(lib / "ota"), str(lib / "history"), *sys.path])
        paths.start()
        cls.addClassCleanup(paths.stop)
        from .recovery import install
        from storage import Problem

        cls.worker = install
        cls.problem = Problem

    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        tmp = stack.enter_context(tempfile.TemporaryDirectory())
        self.root = Path(tmp)
        self.etc = self.root / "etc"
        self.etc.mkdir()
        self.ota_key = self.etc / "escreen-ota.pub"
        self.key = self.root / "ramdisk.pub"
        self.key.write_bytes(b"temporary test identity")
        self.ota_key.write_bytes(self.key.read_bytes())
        self.image = self.root / "partition"
        self.data = b"r" * 8192
        self.image.write_bytes(self.data + bytes(4096))
        self.path = self.etc / "escreen-recovery.json"
        self.old = dict(
            channel="stable",
            usb_verify=1,
            bytes=len(self.data),
            sha256=hashlib.sha256(self.data).hexdigest(),
            public_sha256=hashlib.sha256(self.key.read_bytes()).hexdigest(),
        )
        self.path.write_text(json.dumps(self.old))

        @contextlib.contextmanager
        def only_read(name, write=False):
            self.assertFalse(write)
            self.assertEqual(name, "recovery")
            with self.image.open("rb") as src:
                yield src.fileno()

        stack.enter_context(patch.object(self.worker.tx, "partition", only_read))
        stack.enter_context(patch.object(self.worker.manifest, "KEY", self.key))
        stack.enter_context(patch.object(self.worker, "ROOT", self.root))

    def test_repeated_system_only_upgrades_and_power_loss(self):
        w = self.worker
        with tempfile.TemporaryFile() as misc:
            misc.truncate(w.tx.SIZES["misc"])
            for factory in ("1", "2"):
                pin = w.system_rescue("stable")
                w.verify_rescue(pin, "stable")
                job = dict(channel="stable", rescue=pin)
                w.tx.save(misc.fileno(), job, "writing")
                self.path.write_text(json.dumps(dict(self.old, sha256=factory * 64)))
                # The old rootfs no longer exists; reload the durable journal.
                resumed = w.tx.read_journal(misc.fileno())
                w.retain_rescue(resumed)
                self.assertEqual(w.system_rescue("stable"), self.old)
                self.assertEqual(self.image.read_bytes(), self.data + bytes(4096))

    def test_changed_partition_or_key_never_rebound(self):
        w = self.worker
        job = dict(channel="stable", rescue=self.old)
        self.path.write_text(json.dumps(dict(self.old, sha256="a" * 64)))
        new = self.path.read_bytes()
        for changed in (self.image, self.ota_key, self.key):
            before = changed.read_bytes()
            changed.write_bytes(b"!" + before[1:])
            with self.assertRaises(self.problem):
                w.retain_rescue(job)
            self.assertEqual(self.path.read_bytes(), new)
            changed.write_bytes(before)

    def test_reject_unknown_format_channel_and_length(self):
        w = self.worker
        for change in [
            dict(channel="engineering"),
            dict(bytes=True),
            dict(bytes=1),
            dict(bytes=0),
            dict(bytes=129 << 20),
            dict(usb_verify=True),
            dict(extra=True),
            dict(sha256=""),
        ]:
            with self.subTest(change=change), self.assertRaises(self.problem):
                w.verify_rescue(dict(self.old, **change), "stable")
