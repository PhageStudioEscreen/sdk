"""Offline producer checks. No downloads, firmware builds or access to user keys."""
import io
import json
import zipfile
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from scripts import export_app_sdk as sdk
from scripts.app_sdk import inputs, pack, verify, promote


class SDKAssets(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_source_lock_and_no_unrelated_copy(self):
        self.assertTrue(inputs.locked())
        cache = self.root/"cache"
        (cache/"demo").mkdir(parents=True)
        sample = cache/"demo/sample.tar.gz"
        sample.write_bytes(b"source")
        (cache/"unlisted").write_text("not an input")
        with patch.object(inputs, "locked", return_value={"demo/sample.tar.gz":inputs.sha(sample)}):
            inputs.populate(cache, self.root/"ready")
            self.assertFalse((self.root/"ready/unlisted").exists())
            sample.write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "Wrong dependency"):
                inputs.populate(cache, self.root/"corrupt")
            sample.unlink()
            sample.symlink_to(cache/"unlisted")
            with self.assertRaisesRegex(ValueError, "unexpected link"):
                inputs.populate(cache, self.root/"link")

    def test_invalid_release_tag_or_asset_list(self):
        for tag in ("toolchain-vx", "toolchain-v1.0.0/../a", "sdk-v1", "toolchain-v01.2.3"):
            with self.assertRaisesRegex(ValueError, "expected toolchain"):
                verify.verify(self.root, tag)
        (self.root/"unrelated").touch()
        with self.assertRaisesRegex(ValueError, "unexpected files"):
            verify.verify(self.root, "toolchain-v1.0.0")

    def test_escaping_links_and_certificates_not_distributed(self):
        prefix = "buildroot/output/rk3506/host/"
        for name in ("foo.pfx", "bar.PRIVATE.key", "x.P12", "test.pem"):
            with self.assertRaises(ValueError):
                sdk.normalize(tarfile.TarInfo(prefix+name))
        link = tarfile.TarInfo(prefix+"bin/gcc")
        link.type = tarfile.SYMTYPE
        for target in ("/usr/bin/gcc", "../../outside"):
            link.linkname = target
            with self.assertRaises(ValueError):
                sdk.normalize(link)
        link.linkname = "toolchain-wrapper"
        self.assertEqual(sdk.normalize(link).linkname, link.linkname)

    def test_dirty_host_rejected(self):
        for content in (b"-----BEGIN PRIVATE KEY-----", b"/home/example/work/buildroot/output/foo"):
            with tempfile.TemporaryDirectory() as path:
                host = Path(path)/"host"
                (host/"bin").mkdir(parents=True)
                (host/"bin/cmake").write_bytes(content)
                with self.assertRaises(ValueError):
                    pack.copy_tools(host, Path(path)/"staged")

    @unittest.skipUnless(shutil.which("zstd"), "Linux release tool")
    def test_export_only_tools_not_template_key_or_unrelated_files(self):
        host = self.root/"host"
        for name in ("share/cmake-3.28/Templates/Windows/Windows_TemporaryKey.pfx", "share/cmake-3.28/Modules/test.cmake",
                     "bin/cmake", "unrelated.txt", "bin/"+sdk.TRIPLE+"-gcc"):
            f = host/name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("fixture")
        with patch.object(subprocess, "check_output", return_value=sdk.TRIPLE):
            spec = sdk.export(host, self.root/"assets")
        archive = self.root/"assets/rk3506-sdk.tar.zst"
        self.assertEqual(spec["sha256"], inputs.sha(archive))
        self.assertEqual(spec["size"], archive.stat().st_size)
        with tarfile.open(fileobj=io.BytesIO(subprocess.check_output(["zstd","-dc",archive]))) as bundle:
            names = bundle.getnames()
            self.assertTrue(any(n.endswith("Modules/test.cmake") for n in names))
            self.assertFalse(any(n.endswith((".pfx","unrelated.txt")) for n in names))
            self.assertEqual(bundle.getmember("buildroot/output/rk3506/staging").linkname, "host/"+sdk.TRIPLE+"/sysroot")

    def test_promotion_requires_full_pin_and_preserves_binaries(self):
        archive = self.root/"candidate.zip"
        with zipfile.ZipFile(archive, "w") as z:
            for name in (verify.BIN, verify.SRC, verify.META, "SHA256SUMS"):
                z.writestr(name, "{}" if name==verify.META else name)
        pin = dict(sha256=inputs.sha(archive))
        tag = "toolchain-v0.9.2"
        with self.assertRaises(ValueError):
            promote.promote(dict(sha256="0"*64), archive, self.root/"bad", tag)
        with self.assertRaises(ValueError):
            promote.promote(pin, archive, self.root/"invalid", "toolchain-v2.0.0")
        folder = self.root/"assets"
        with patch.object(promote, "verify") as check:
            promote.promote(pin, archive, folder, tag)
            self.assertEqual([c.args[1] for c in check.call_args_list], [promote.CANDIDATE, tag])
        for name in (verify.BIN,verify.SRC):
            self.assertEqual((folder/name).read_text(),name)
        self.assertTrue(json.loads((folder/verify.META).read_bytes())["url"].endswith("/"+tag+"/"+verify.BIN))
        with zipfile.ZipFile(archive,"a") as z:
            z.writestr("../unexpected", "extra")
        with self.assertRaises(ValueError):
            promote.promote(dict(sha256=inputs.sha(archive)),archive,self.root/"extra",tag)

    def test_promotion_rejects_wrong_run(self):
        pin = dict(run=11,artifact=22,revision="a"*40)
        with patch.object(subprocess,"check_output",return_value=b'{"head_repository":{"full_name":"someone/fork"}}'):
            with self.assertRaises(ValueError):
                promote.download(pin,self.root/"bad.zip")
        self.assertFalse((self.root/"bad.zip").exists())
