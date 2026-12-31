"""Release catalog generation is independent of BoardDuet and a local firmware build."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import development as dev


class DevelopmentCatalog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.spec = Path(tmp.name)/"rk3506-sdk.json"
        self.binary = self.spec.with_name("rk3506-sdk.tar.zst")
        self.binary.write_bytes(b"toolchain")
        self.spec.write_text(json.dumps(dict(target="rk3506", version=1, size=9,
            sha256=hashlib.sha256(self.binary.read_bytes()).hexdigest(),
            url=dev.ORG+"/sdk/releases/download/toolchain-v4.5.6/rk3506-sdk.tar.zst")))
        self.image = dev.IMAGE+"1.2.3@sha256:"+"a"*64
        self.modules = b'''[submodule "ui"]
path = lvgl
url = https://github.com/example/ui.git
[submodule "ring"]
path = modules/cherryrb
url = https://github.com/example/ring.git
'''

    def git(self, repo, *args):
        if repo == dev.ROOT:
            if args[0] == "rev-parse":
                return b"3"*40
            return {"prepare.py":b"script","default.xml":b"<manifest><project/></manifest>",
                    "sdk.lock.json":b'{"parts":[{"size":17}]}'}[args[1].split(":")[1]]
        if args[0] == "rev-parse":
            return (b"1" if args[-1].startswith("refs/tags/v1.2.3^") else b"2")*40
        if args[0] == "check-ref-format":
            return b""
        return {"1"*40+":Dockerfile":b"recipe", "2"*40+":firmware/compose.yaml": b"compose",
                "refs/remotes/origin/master:.gitmodules":self.modules}[args[1]]

    def generate(self):
        with patch.object(dev, "git", self.git):
            return dev.generate("docker", "escreen", "master", self.image, self.spec, "origin/main", "full")

    def test_lock_separate_commits_and_read_submodule_urls(self):
        result = self.generate()
        self.assertEqual((result["full"]["revision"],result["full"]["projects"],result["full"]["size"]), ("3"*40,1,17))
        self.assertEqual(result["dockerfile"]["revision"], "1"*40)
        self.assertEqual(result["firmware"]["revision"], "2"*40)
        self.assertEqual(result["firmware"]["sha256"], hashlib.sha256(b"compose").hexdigest())
        self.assertEqual(result["submodules"]["lvgl"], "https://github.com/example/ui.git")
        self.assertEqual(result["sdk"], json.loads(self.spec.read_bytes()))

    def test_bootstrap_pin_binds_all_inputs_and_rejects_empty_seed(self):
        revision = "3"*40
        files = [self.git(dev.ROOT, "show", revision+":"+name) for name in dev.BOOTSTRAP]
        record = self.generate()["full"]
        self.assertEqual(dev.describe_full(revision,files),record)
        for index in range(len(files)):
            changed = files[:]
            changed[index] += b"\n"
            self.assertNotEqual(dev.describe_full(revision,changed)["sha256"],record["sha256"])
        for seed in (b'{"parts":[]}', b'{"parts":[{"size":true}]}'):
            with self.assertRaises(ValueError):
                dev.describe_full(revision,[*files[:2],seed])

    def test_unsafe_modules_moving_tags_and_damaged_archive_are_rejected(self):
        self.modules = self.modules.replace(b"https://github.com", b"file:///tmp")
        with self.assertRaisesRegex(ValueError, "submodule"):
            self.generate()
        self.binary.write_bytes(b"corrupted")
        with self.assertRaisesRegex(ValueError, "digest"):
            self.generate()
        self.image = dev.IMAGE+"latest"
        with self.assertRaisesRegex(ValueError, "image"):
            self.generate()

    def test_ci_authorization_only_on_exact_release_metadata_request(self):
        from scripts import check_development as checker
        endpoint = "https://api.github.com/repos/PhageStudioEscreen/sdk/releases/tags/toolchain-v0.9.2"
        with patch.dict("os.environ",SDK_RELEASE_READ_TOKEN="fixture"), patch.object(checker,"urlopen") as request:
            for url in (endpoint, endpoint+"?other", endpoint.replace("sdk/","other/"),
                        "https://raw.githubusercontent.com/PhageStudioEscreen/docker/main/Dockerfile"):
                checker.download(url)
                headers = request.call_args.args[0]
                self.assertNotIn("Authorization",headers.headers)
                self.assertEqual(headers.get_header("Authorization"),"Bearer fixture" if url==endpoint else None)
