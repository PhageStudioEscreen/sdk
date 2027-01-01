"""Exercise key custody without reading any real private keys."""

import os
import secrets
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from . import keys, pack


class Anchor(unittest.TestCase):
    def test_shipped_public_key_is_pinned(self):
        self.assertIsInstance(keys.pem.load_pem_public_key(keys.anchor()), Ed25519PublicKey)


class Isolated(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "signer"
        self.home.mkdir(mode=0o700)
        self.key = self.home / "firmware.key"
        self.pub = self.root / "verified" / "firmware.pub"
        self.pub.parent.mkdir()

    def pin(self, public):
        self.pub.write_bytes(public)
        p = patch.multiple(keys, ANCHOR=self.pub, PIN=pack.sha(self.pub))
        p.start()
        self.addCleanup(p.stop)


class Custody(Isolated):
    def setUp(self):
        super().setUp()
        key = Ed25519PrivateKey.generate()
        keys.write_new(self.key, keys.key_data(key))
        self.pin(keys.public_bytes(key))
        self.backup = self.root / "backup.p8"
        self.secret = secrets.token_hex(24).encode()
        prompt = patch.object(keys, "password", return_value=self.secret)
        self.prompt = prompt.start()
        self.addCleanup(prompt.stop)

    def test_interoperable_backup_and_restore_after_loss(self):
        self.assertFalse(keys.backup(self.key, self.backup))
        self.assertEqual(self.backup.stat().st_mode & 0o777, 0o400)
        self.assertTrue(self.backup.read_bytes().startswith(b"-----BEGIN ENCRYPTED PRIVATE KEY-----"))
        self.key.unlink()
        public = subprocess.check_output(
            ["openssl", "pkey", "-in", self.backup, "-pubout", "-passin", "stdin"], input=self.secret + b"\n"
        )
        self.assertEqual(public, self.pub.read_bytes())
        keys.recover(self.backup)
        self.assertFalse(self.key.exists())
        keys.recover(self.backup, self.key)
        self.assertEqual(self.key.stat().st_mode & 0o777, 0o400)
        self.assertEqual(keys.public_bytes(keys.official_key(self.key)), public)

    def test_invalid_backup_no_plaintext_and_no_overwrite(self):
        keys.backup(self.key, self.backup)
        old = pack.sha(self.key)
        with self.assertRaises(ValueError):
            keys.recover(self.backup, self.key)
        with self.assertRaises(ValueError):
            keys.backup(self.key, self.backup)
        self.assertEqual(pack.sha(self.key), old)
        other = self.home / "new"
        self.prompt.return_value = b"wrong passphrase"
        with self.assertRaises(ValueError):
            keys.recover(self.backup, other)
        self.prompt.return_value = self.secret
        with (
            patch.object(keys, "anchor", return_value=keys.public_bytes(Ed25519PrivateKey.generate())),
            self.assertRaisesRegex(ValueError, "does not match"),
        ):
            keys.recover(self.backup, other)
        corrupt = self.root / "truncated"
        corrupt.write_bytes(self.backup.read_bytes()[:-5])
        for source in (corrupt, self.key):
            with self.assertRaises(ValueError):
                keys.recover(source, other)
        self.assertFalse(other.exists())

    def test_mismatched_app_key_cannot_be_backed_up(self):
        other = self.home / "application.key"
        keys.write_new(other, keys.key_data(Ed25519PrivateKey.generate()))
        with self.assertRaisesRegex(ValueError, "does not match"):
            keys.backup(other, self.backup)
        self.prompt.assert_not_called()
        self.assertFalse(self.backup.exists())

    def test_untrusted_paths_permissions_and_replaced_anchor(self):
        link = self.home / "link"
        link.symlink_to(self.key)
        with self.assertRaises(OSError):
            keys.official_key(link)
        link.unlink()
        os.link(self.key, link)
        with self.assertRaises(ValueError):
            keys.official_key(link)
        link.unlink()
        self.key.chmod(0o644)
        with self.assertRaises(ValueError):
            keys.official_key(self.key)
        self.key.chmod(0o400)
        self.home.chmod(0o755)
        with self.assertRaises(ValueError):
            keys.official_key(self.key)
        self.home.chmod(0o700)
        (self.root / ".git").mkdir()
        with self.assertRaisesRegex(ValueError, "Git"):
            keys.backup(self.key, self.backup)
        (self.root / ".git").rmdir()
        self.pub.write_bytes(keys.public_bytes(Ed25519PrivateKey.generate()))
        with self.assertRaisesRegex(ValueError, "Unexpected firmware trust"):
            keys.official_key(self.key)
        self.assertFalse(self.backup.exists())

    def test_no_export_on_mistyped_password(self):
        self.prompt.side_effect = [self.secret, b"different value"]
        with self.assertRaisesRegex(ValueError, "differ"):
            keys.backup(self.key, self.backup)
        self.assertFalse(self.backup.exists())
