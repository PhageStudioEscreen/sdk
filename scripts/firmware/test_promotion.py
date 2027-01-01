"""Exercise the approval boundary and GitHub staging without publishing or using live credentials."""

import hashlib
import shutil
import zipfile
from pathlib import Path
from unittest.mock import patch

from . import keys, pack, promotion, release, test_pack
from . import release_check as audit
from .test_keys import Isolated


class Promotion(Isolated):
    def setUp(self):
        super().setUp()
        fixture = test_pack.Firmware("test_ota_promotion")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        key, public, rescue = fixture.provision_ota()
        self.pin(public.read_bytes())
        keys.write_new(self.key, key.read_bytes())
        cold = fixture.output
        shutil.copyfile(rescue, cold / "recovery.img")
        (cold / "SHA256SUMS").write_bytes(audit.checksum_list(cold, audit.COLD - {"SHA256SUMS"}))
        self.cold = cold
        self.sha = fixture.sdk_rev
        self.plan = self.root / "plan"
        self.dest = self.root / "version"
        self.releases = {}
        self.counter = 0
        self.fail = None
        self.writes = []
        self.gh_mock = patch.multiple(
            promotion, gh=self.gh, api=self.api, releases=lambda: set(self.releases)
        )
        self.gh_mock.start()
        self.addCleanup(self.gh_mock.stop)

    def upload(self, tag, path):
        self.counter += 1
        self.releases[tag][path.name] = (self.counter, path.read_bytes())

    def gh(self, *args, output=None):
        if args[:3] == ("api", "-X", "DELETE"):
            ident = int(args[3].split("/")[-1])
            assets = self.releases[promotion.STABLE]
            name = next(n for n, (i, _) in assets.items() if i == ident)
            del assets[name]
            return
        cmd, tag = args[1:3]
        if cmd == "download":
            dest = Path(args[args.index("--dir") + 1])
            names = [args[i + 1] for i, a in enumerate(args) if a == "--pattern"]
            for name in names or self.releases[tag]:
                (dest / name).write_bytes(self.releases[tag][name][1])
        elif cmd in ("upload", "create"):
            if cmd == "create":
                self.assertNotIn(tag, self.releases)
                self.assertIn("--draft", args)
                self.releases[tag] = {}
            for arg in args[5:]:
                if Path(arg).is_file():
                    self.upload(tag, Path(arg))
        else:
            self.assertEqual(cmd, "edit")

    def api(self, path, *args):
        if path.startswith("git/matching-refs/"):
            return []
        if path.startswith("commits/"):
            return {"sha": self.sha}
        assets = self.releases[promotion.STABLE]
        if path == "releases/tags/" + promotion.STABLE:
            return {
                "draft": False,
                "assets": [
                    dict(id=i, name=n, digest="sha256:" + hashlib.sha256(raw).hexdigest())
                    for n, (i, raw) in assets.items()
                ],
            }
        self.assertTrue(path.startswith("releases/assets/"))
        ident = int(path.split("/")[-1])
        name = args[-1].removeprefix("name=")
        if name == self.fail:
            self.fail = None
            raise RuntimeError("interrupted switch")
        self.assertNotIn(name, assets)
        previous = next(n for n, (i, _) in assets.items() if i == ident)
        assets[name] = assets.pop(previous)
        self.writes.append(name)
        return {"name": name}

    def prepare(self):
        def build(run, folder, head):
            shutil.copytree(self.cold, folder)
            return audit.inspect(folder)

        with patch.object(promotion, "cold_build", build):
            promotion.prepare(self.plan, "publish", "22", self.sha, "升级", 3)

    def publish(self):
        self.prepare()
        promotion.sign(self.plan, self.dest, self.key, promotion.plan_digest(self.plan), 100)
        promotion.publish(self.dest, "publish", self.sha, "first")

    def test_public_set_renew_expired_and_withdraw(self):
        self.publish()
        tag = "firmware-v0.9.3"
        published = self.releases[tag].copy()
        self.assertEqual(set(published), set(promotion.STABLE_NAMES) | audit.PUBLIC | set(audit.GZ.values()))
        self.assertFalse(set(published) & {audit.SYSTEM, "recovery.img", "SHA256SUMS"})
        old = audit.verify(self.dest)
        work = self.root / "renew"
        out = self.root / "new"
        with patch("time.time", return_value=old["expires"] + 1):
            promotion.prepare(work, "renew", "", self.sha, "", 4)
            new = promotion.sign(work, out, self.key, promotion.plan_digest(work), 200)
            self.assertEqual(new["release"], old["release"])
            self.assertEqual(new["sequence"], 200)
            promotion.publish(out, "renew", self.sha, pack.sha(work / "channel.json"))
            self.assertEqual(self.writes[-1], "channel.json")
            self.assertEqual(self.releases[tag], published)
            self.assertEqual(self.releases[promotion.STABLE][audit.USB][1], (out / audit.USB).read_bytes())
            withdrawal = self.root / "withdraw"
            void = self.root / "void"
            promotion.prepare(withdrawal, "withdraw", "", self.sha, "", 4)
            promotion.sign(withdrawal, void, self.key, promotion.plan_digest(withdrawal), 300)
            promotion.publish(void, "withdraw", self.sha, pack.sha(withdrawal / "channel.json"))
            self.assertEqual(set(self.releases[promotion.STABLE]), {audit.SIG, audit.SUMS, "channel.json"})
            with self.assertRaisesRegex(ValueError, "active"):
                promotion.prepare(self.root / "retry", "renew", "", self.sha, "", 2)

    def test_changed_plan_blocked_before_key_use(self):
        self.prepare()
        pin = promotion.plan_digest(self.plan)
        (self.plan / "plan.json").write_text("{}")
        with (
            patch.object(keys, "official_key", side_effect=AssertionError),
            self.assertRaisesRegex(ValueError, "changed"),
        ):
            promotion.sign(self.plan, self.dest, self.key, pin, 100)
        self.assertFalse(self.dest.exists())

    def test_stale_or_interrupted_switch_retains_previous(self):
        self.publish()
        old = self.releases[promotion.STABLE].copy()
        out = self.root / "void"
        release.issue(out, self.key, 101)
        with self.assertRaisesRegex(ValueError, "changed"):
            promotion.publish(out, "withdraw", self.sha, "first")
        self.fail = "channel.json"
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            promotion.publish(out, "withdraw", self.sha, pack.sha(self.dest / "channel.json"))
        self.assertEqual(old, self.releases[promotion.STABLE])

    def test_only_matching_main_build_can_be_signed(self):
        repo = dict(full_name=promotion.REPO)
        info = dict(
            repository=repo,
            head_repository=repo,
            head_sha=self.sha,
            head_branch="main",
            path=".github/workflows/firmware.yml",
            conclusion="success",
            event="pull_request",
        )
        with patch.object(promotion, "api", return_value=info), self.assertRaisesRegex(ValueError, "trusted"):
            promotion.cold_build("8", self.plan, self.sha)
        info["event"] = "workflow_dispatch"
        with patch.object(promotion, "api", return_value=info), self.assertRaisesRegex(ValueError, "trusted"):
            promotion.cold_build("8", self.plan, "f" * 40)
        artifact = self.root / "cold.zip"
        with zipfile.ZipFile(artifact, "x") as z:
            for p in self.cold.iterdir():
                z.write(p, p.name)
        row = dict(
            name=promotion.RUN,
            expired=False,
            size_in_bytes=artifact.stat().st_size,
            id=55,
            digest="sha256:" + pack.sha(artifact),
        )
        with (
            patch.object(promotion, "api", side_effect=[info, dict(artifacts=[row])]),
            patch.object(promotion, "gh", side_effect=lambda *a, output: output.write(artifact.read_bytes())),
            patch.object(Path, "read_text", return_value="0.9.3"),
        ):
            self.assertEqual(
                promotion.cold_build("8", self.plan, self.sha)[1], pack.sha(self.cold / "firmware.json")
            )
