"""Use ephemeral signing identities and synthetic ext4 images; never touch live keys or hardware."""

import fcntl
import json
import os
import shutil
import subprocess
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from . import keys, ota, pack, release, test_pack
from . import release_check as audit
from .test_keys import Isolated


class StableRelease(Isolated):
    def setUp(self):
        super().setUp()
        fixture = test_pack.Firmware("test_ota_promotion")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        key, public, recovery = fixture.provision_ota()
        self.pin(public.read_bytes())
        keys.write_new(self.key, key.read_bytes())
        self.cold = fixture.output
        shutil.copyfile(recovery, self.cold / "recovery.img")
        self.cold_sums()
        self.out = self.root / "signed"
        self.checkpoint = self.home / release.STATE
        self.args = {
            "source": self.cold,
            "approved": pack.sha(self.cold / "firmware.json"),
            "notes": "测试更新",
            "first": True,
        }

    def cold_sums(self):
        (self.cold / "SHA256SUMS").write_bytes(audit.checksum_list(self.cold, audit.COLD - {"SHA256SUMS"}))

    def test_offline_usb_and_detached_signature(self):
        body = release.issue(self.out, self.key, 11, **self.args, offline=True, usb=True)
        self.assertEqual(audit.verify(self.out), body)
        self.assertEqual(body["sequence"], 11)
        self.assertEqual(body["release"]["version"], "0.9.3")
        self.assertTrue({audit.USB, audit.OFFLINE, "boardduet.json"} <= {p.name for p in self.out.iterdir()})
        subprocess.run(
            [
                "openssl",
                "pkeyutl",
                "-verify",
                "-rawin",
                "-pubin",
                "-inkey",
                self.pub,
                "-in",
                audit.SUMS,
                "-sigfile",
                audit.SIG,
            ],
            cwd=self.out,
            check=True,
        )
        subprocess.run(["sha256sum", "--strict", "--check", "--quiet", audit.SUMS], cwd=self.out, check=True)
        with patch("time.time", return_value=body["expires"]), self.assertRaisesRegex(ValueError, "current"):
            audit.verify(self.out)
        usb = self.out / audit.USB
        usb.rename(self.root / "missing")
        with self.assertRaisesRegex(ValueError, "Missing"):
            audit.verify(self.out)
        (self.root / "missing").rename(usb)
        with usb.open("ab") as f:
            f.write(b"unexpected")
        with self.assertRaisesRegex(ValueError, "changed"):
            audit.verify(self.out)
        (self.out / audit.SIG).write_bytes(bytes(64))
        with self.assertRaises(InvalidSignature):
            audit.verify(self.out)

    def test_old_recovery_cannot_authorize_usb_reset(self):
        path = self.cold / "firmware.json"
        meta = json.loads(path.read_bytes())
        meta["recovery"]["usb_verify"] = 1
        path.write_bytes(ota.canonical(meta))
        self.cold_sums()
        args = {**self.args, "approved": pack.sha(path)}
        with patch.object(keys, "official_key", side_effect=AssertionError("key loaded before preflight")):
            with self.assertRaisesRegex(ValueError, "Recovery v2"):
                release.issue(self.out, self.key, 1, **args, usb=True)
        self.assertFalse(self.out.exists())
        self.assertFalse(self.checkpoint.exists())
        # Same-layout updates are not a re-partition or a factory reset.
        release.issue(self.out, self.key, 1, **args, offline=True)
        self.assertEqual(set(audit.verify(self.out)["release"]["images"]), {"boot", "rootfs"})

    def test_optional_authorizations_are_independent(self):
        release.issue(self.out, self.key, 1, **self.args, usb=True)
        self.assertFalse((self.out / audit.OFFLINE).exists())
        self.assertTrue((self.out / audit.USB).is_file())
        second = self.root / "second"
        release.issue(second, self.key, 2, **{**self.args, "first": False}, offline=True)
        self.assertTrue((second / audit.OFFLINE).is_file())
        self.assertFalse((second / audit.USB).exists())
        self.assertFalse((second / "boardduet.json").exists())

    def test_counter_survives_failure_at_final_rename(self):
        def race(*args):
            self.out.mkdir()
            (self.out / "important").write_bytes(b"untouched")
            return original(*args)

        original = release.export
        with patch.object(release, "export", race), self.assertRaises(FileExistsError):
            release.issue(self.out, self.key, 4, **self.args)
        self.assertEqual((self.out / "important").read_bytes(), b"untouched")
        with self.assertRaisesRegex(ValueError, "Sequence"):
            release.issue(self.root / "retry", self.key, 4)

    def test_online_only_withdrawal_and_replay(self):
        release.issue(self.out, self.key, 10, **self.args)
        self.assertFalse((self.out / audit.USB).exists())
        self.assertFalse((self.out / audit.OFFLINE).exists())
        next_out = self.root / "next"
        for seq in (9, 10):
            with self.assertRaisesRegex(ValueError, "Sequence"):
                release.issue(next_out, self.key, seq)
        with self.assertRaisesRegex(ValueError, "first"):
            release.issue(next_out, self.key, 11, **self.args)
        self.assertFalse(next_out.exists())
        release.issue(next_out, self.key, 11)
        self.assertIsNone(audit.verify(next_out)["release"])
        self.assertEqual({p.name for p in next_out.iterdir()}, {audit.SUMS, audit.SIG, "channel.json"})
        # A restored key must not silently start a new sequence.
        self.checkpoint.unlink()
        fresh = self.root / "fresh"
        with self.assertRaisesRegex(ValueError, "first"):
            release.issue(fresh, self.key, 12)
        previous = next_out / "channel.json"
        with self.assertRaisesRegex(ValueError, "Sequence"):
            release.issue(fresh, self.key, 11, previous=previous)
        obj = json.loads(previous.read_bytes())
        obj["signed"]["sequence"] = 1
        invalid = self.root / "bad.json"
        invalid.write_bytes(ota.canonical(obj))
        with self.assertRaises(InvalidSignature):
            release.issue(fresh, self.key, 12, previous=invalid)
        with patch("time.time", return_value=obj["signed"]["expires"] + 1):
            release.issue(fresh, self.key, 12, previous=previous)
            self.assertEqual(audit.verify(fresh)["sequence"], 12)

    def test_reject_changed_inputs_before_signing(self):
        with patch.object(keys, "official_key", side_effect=AssertionError("key accessed prematurely")):
            with self.assertRaisesRegex(ValueError, "approved"):
                release.issue(self.out, self.key, 1, **{**self.args, "approved": "0" * 64})
            for name in (audit.FACTORY, audit.SYSTEM, "recovery.img", "firmware.json"):
                path = self.cold / name
                data = path.read_bytes()
                path.write_bytes(data + b"x")
                self.cold_sums()
                with self.subTest(name=name), self.assertRaises(ValueError):
                    release.issue(self.out, self.key, 1, **self.args)
                path.write_bytes(data)
            self.assertFalse(self.checkpoint.exists())
            self.assertFalse(self.out.exists())

    def test_unsigned_inputs_cannot_select_a_different_trust_root(self):
        path = self.cold / "firmware.json"
        meta = json.loads(path.read_bytes())
        meta["ota_key"] = "b" * 64
        meta["recovery"]["public_sha256"] = meta["ota_key"]
        path.write_bytes(ota.canonical(meta))
        self.cold_sums()
        with self.assertRaisesRegex(ValueError, "Wrong firmware key"):
            release.issue(self.out, self.key, 1, **{**self.args, "approved": pack.sha(path)})
        self.assertFalse(self.out.exists())

    def test_failed_readback_and_concurrent_issuer(self):
        lock = os.open(self.home, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                release.issue(self.out, self.key, 1, **self.args)
        finally:
            os.close(lock)
        with patch.object(audit, "verify", side_effect=InvalidSignature), self.assertRaises(InvalidSignature):
            release.issue(self.out, self.key, 1, **self.args)
        self.assertFalse(self.checkpoint.exists())
        self.assertFalse(self.out.exists())
        self.out.mkdir()
        with self.assertRaisesRegex(ValueError, "new output"):
            release.issue(self.out, self.key, 1, **self.args)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_never_use_an_unrelated_or_misplaced_key(self):
        other = self.home / "other"
        keys.write_new(other, keys.key_data(Ed25519PrivateKey.generate()))
        with self.assertRaisesRegex(ValueError, "does not match"):
            release.issue(self.out, other, 1, **self.args)
        with self.assertRaisesRegex(ValueError, "release.py"):
            ota.publish(self.out, self.key, self.pub, 1, 1)
        with self.assertRaisesRegex(ValueError, "outside"):
            release.issue(self.home / "release", self.key, 1, **self.args)
        self.assertFalse(self.checkpoint.exists())
        self.assertFalse(self.out.exists())
