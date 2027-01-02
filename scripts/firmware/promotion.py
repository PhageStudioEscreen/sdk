"""GitHub-hosted release handoff. Data from a build is never executed or used as a key."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.firmware import app_catalog, keys, ota, pack, release
from scripts.firmware import release_check as audit
from scripts.firmware.pack import require

REPO = "PhageStudioEscreen/sdk"
STABLE = "ota-191-stable"
CHANNEL = "channel.json"
VERSION = re.compile(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}")
STABLE_NAMES = (audit.USB, audit.OFFLINE, audit.SUMS, audit.SIG, "boardduet.json", CHANNEL)
RUN = "escreen-191-firmware"


def gh(*args, output=None):
    return subprocess.run(["gh", *args], check=True, stdout=output or subprocess.PIPE, timeout=900).stdout


def api(path, *args):
    return json.loads(gh("api", "repos/" + REPO + "/" + path, *args))


def releases():
    names = gh("api", "--paginate", f"repos/{REPO}/releases?per_page=100", "--jq", ".[].tag_name")
    return set(names.decode().splitlines())


def download(tag, dest, names=None):
    dest.mkdir(parents=True, exist_ok=True)
    patterns = [arg for n in names or () for arg in ("--pattern", n)]
    gh("release", "download", tag, "-R", REPO, "--dir", str(dest), *patterns)


def previous(folder, tags):
    if STABLE not in tags:
        require(
            not any(pack.TAG.fullmatch(tag) for tag in tags),
            "Missing stable history; reconcile before signing",
        )
        return None
    download(STABLE, folder, [CHANNEL])
    raw = keys.read_file(folder / CHANNEL, 16384)
    return audit.channel(raw, previous=True)


def cold_build(run, folder, head):
    require(re.fullmatch("[1-9][0-9]{0,18}", run), "Expected a firmware build run ID")
    prefix = "actions/runs/" + run
    info = api(prefix)
    require(
        info["repository"]["full_name"] == REPO
        and info["head_repository"]["full_name"] == REPO
        and info["path"] == ".github/workflows/firmware.yml"
        and info["conclusion"] == "success"
        and info["head_sha"] == head
        and info["event"] in ("push", "workflow_dispatch")
        and (info["event"] != "workflow_dispatch" or info["head_branch"] == "main"),
        "Only a successful trusted build of this main revision is eligible",
    )
    assets = [a for a in api(prefix + "/artifacts")["artifacts"] if a["name"] == RUN and not a["expired"]]
    require(len(assets) == 1 and 0 < assets[0]["size_in_bytes"] < 5 << 30, "Expected one live candidate")
    artifact = assets[0]
    folder.mkdir()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "candidate.zip"
        with path.open("xb") as dst:
            gh("api", f"repos/{REPO}/actions/artifacts/{artifact['id']}/zip", output=dst)
        require("sha256:" + pack.sha(path) == artifact["digest"], "Artifact digest mismatch")
        with zipfile.ZipFile(path) as z:
            audit.exact_zip(z, audit.COLD)
            for name in audit.COLD:
                require(0 < z.getinfo(name).file_size <= 1800 * audit.MIB, "Invalid build member length")
                with z.open(name) as src, (folder / name).open("xb") as out:
                    shutil.copyfileobj(src, out, 524288)
    meta, pin = audit.inspect(folder)
    require(
        meta["sdk"] == head
        and meta["recovery"]["usb_verify"] == 2
        and meta["version"] == Path(__file__).with_name("VERSION").read_text().strip(),
        "Candidate source, version or USB reset capability mismatch",
    )
    ref = "main" if info["event"] == "workflow_dispatch" else "firmware-v" + meta["version"]
    require(info["head_branch"] == ref, "Unexpected build ref")
    return meta, pin


def plan_digest(folder):
    # Bind the review job to exactly the input bytes downloaded by the protected job.
    listing = {p.relative_to(folder).as_posix(): pack.sha(p) for p in folder.rglob("*") if p.is_file()}
    return hashlib.sha256(ota.canonical(listing)).hexdigest()


def prepare(folder, mode, run, head, notes, days):
    require(mode in ("publish", "renew", "withdraw") and 1 <= days <= 31, "Invalid action or lifetime")
    folder.mkdir()
    tags = releases()
    old = previous(folder, tags)
    prior = old and old["release"]
    plan = dict(mode=mode, days=days, head=head, run=run, first=old is None)
    if mode == "publish":
        require(0 < len(notes) <= 160 and notes.isprintable(), "Invalid release notes")
        meta, pin = cold_build(run, folder / "input", head)
        version = meta["version"]
        require(VERSION.fullmatch(version) and "firmware-v" + version not in tags, "Version already exists")
        past = [tag.removeprefix("firmware-v") for tag in tags if pack.TAG.fullmatch(tag)]
        if prior:
            past.append(prior["version"])
        require(
            all(tuple(map(int, version.split("."))) > tuple(map(int, v.split("."))) for v in past),
            "An older version cannot replace the stable channel",
        )
        plan.update(version=version, approved=pin, notes=notes,
                    catalog=app_catalog.review(gh, meta["apps"]))
    else:
        require(
            not run and prior and VERSION.fullmatch(prior["version"]), "No active release for this action"
        )
        plan.update(version=prior["version"])
        if mode == "renew":
            source = folder / "input"
            download("firmware-v" + prior["version"], source)
            require(audit.verify(source, previous=True)["release"] == prior, "Different active payload")
            plan.update(approved=pack.sha(source / "firmware.json"))
    (folder / "plan.json").write_bytes(ota.canonical(plan))
    return plan


def sign(folder, output, key, pin, sequence):
    require(plan_digest(folder) == pin, "Reviewed inputs changed")
    plan = audit.decode((folder / "plan.json").read_bytes())
    args = {"first": plan["first"], "days": plan["days"]}
    if not plan["first"]:
        args["previous"] = folder / CHANNEL
    if plan["mode"] == "publish":
        args.update(
            source=folder / "input", approved=plan["approved"], usb=True, offline=True, notes=plan["notes"]
        )
    elif plan["mode"] == "renew":
        args["renewal"] = folder / "input"
    else:
        require(plan["mode"] == "withdraw", "Unrecognized authorization")
    return release.issue(output, key, sequence, **args)


def readback(tag, folder, names):
    with tempfile.TemporaryDirectory() as tmp:
        dst = Path(tmp)
        download(tag, dst, names)
        require({p.name for p in dst.iterdir()} == set(names), "Incomplete release download")
        for name in names:
            require(pack.sha(dst / name) == pack.sha(folder / name), "Downloaded asset differs: " + name)


def create(tag, folder, names, head, notes):
    # Draft first. Never clobber an existing version or overwrite a mismatching tag.
    gh(
        "release",
        "create",
        tag,
        "-R",
        REPO,
        "--target",
        head,
        "--draft",
        "--latest=false",
        "--title",
        "EScreen 1.91 eMMC · " + tag,
        "--notes",
        notes,
        *[str(folder / n) for n in names],
    )
    readback(tag, folder, names)
    # New release tags may not exist until the draft is published.
    refs = api("git/matching-refs/tags/" + tag)
    if any(ref["ref"] == "refs/tags/" + tag for ref in refs):
        require(api("commits/" + tag)["sha"] == head, "Tag points at another source")
    gh("release", "edit", tag, "-R", REPO, "--draft=false", "--latest=false")
    require(api("commits/" + tag)["sha"] == head, "Release tag points at another source")
    readback(tag, folder, names)


def rename(asset, name):
    changed = api(f"releases/assets/{asset}", "-X", "PATCH", "-f", "name=" + name)
    require(changed["name"] == name, "Could not switch asset")


def switch(folder, names, seq, prior_digest):
    # Stage all bytes and verify them before renaming. Commit channel.json last.
    old = api("releases/tags/" + STABLE)
    require(not old["draft"] and not old.get("immutable"), "Stable channel cannot be updated")
    assets = {a["name"]: a for a in old["assets"]}
    require(
        CHANNEL in assets and assets[CHANNEL]["digest"] == "sha256:" + prior_digest,
        "Stable release has changed",
    )
    require(set(assets) <= set(STABLE_NAMES), "Unexpected or interrupted stable release; reconcile it first")
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        stage = Path(tmp)
        incoming = {n: f"pending-{seq}-{n}" for n in names}
        for n, new in incoming.items():
            os.link(folder / n, stage / new)
        rollback = []
        try:
            gh("release", "upload", STABLE, "-R", REPO, *[str(stage / n) for n in incoming.values()])
            readback(STABLE, stage, list(incoming.values()))
            current = {a["name"]: a for a in api("releases/tags/" + STABLE)["assets"]}
            require(all(current[n]["id"] == a["id"] for n, a in assets.items()), "Concurrent channel change")
            for name in STABLE_NAMES:
                if name in assets:
                    asset = assets[name]["id"]
                    rename(asset, f"prior-{seq}-{name}")
                    rollback.append((asset, name))
                if name in incoming:
                    new = incoming[name]
                    asset = current[new]["id"]
                    rename(asset, name)
                    rollback.append((asset, new))
            readback(STABLE, folder, names)
        except Exception:
            for asset, name in reversed(rollback):
                rename(asset, name)
            raise
        finally:
            # Only delete our own temporary names, never arbitrary release assets.
            for asset in api("releases/tags/" + STABLE)["assets"]:
                if asset["name"] in incoming.values():
                    gh("api", "-X", "DELETE", f"repos/{REPO}/releases/assets/{asset['id']}")
        for asset in assets.values():
            gh("api", "-X", "DELETE", f"repos/{REPO}/releases/assets/{asset['id']}")


def publish(folder, mode, head, expected_previous):
    body = audit.verify(folder)
    candidate = body["release"]
    tags = releases()
    version_tag = "firmware-v" + candidate["version"] if candidate else None
    # A failed publish job may be retried with the SAME signed artifact.
    # Never replace existing version bytes or assume a missing channel is new.
    history = tags - {version_tag} if mode == "publish" and expected_previous == "first" else tags
    with tempfile.TemporaryDirectory() as tmp:
        prev = Path(tmp)
        old = previous(prev, history)
        actual = pack.sha(prev / CHANNEL) if old else "first"
        if actual == pack.sha(folder / CHANNEL):
            readback(STABLE, folder, [n for n in STABLE_NAMES if (folder / n).is_file()])
            return
        require(
            actual == expected_previous and (not old or body["sequence"] > old["sequence"]),
            "Stable channel changed after approval",
        )
    if mode == "publish":
        require(candidate and VERSION.fullmatch(candidate["version"]), "Missing release")
        tag = "firmware-v" + candidate["version"]
        meta = audit.decode((folder / "firmware.json").read_bytes())
        require(meta["sdk"] == head, "Unexpected source")
        # Approval can take hours. A later signed index is fine, but not a
        # withdrawn app or a downgrade since the initial version check.
        app_catalog.review(gh, meta["apps"])
        version_files = sorted(p.name for p in folder.iterdir())
        if tag in tags:
            require(api("commits/" + tag)["sha"] == head, "Version tag mismatch")
            published = api("releases/tags/" + tag)
            require(
                not published["draft"]
                and not published["prerelease"]
                and sorted(a["name"] for a in published["assets"]) == version_files,
                "Version differs",
            )
            readback(tag, folder, version_files)
        else:
            create(
                tag,
                folder,
                version_files,
                head,
                "USB 首次升级和出厂包清空数据。常规离线升级保留用户数据。请优先使用稳定入口的有效授权。",
            )
    elif mode == "renew":
        require(candidate and old and candidate == old["release"], "Cannot renew a different release")
    else:
        require(mode == "withdraw" and old and candidate is None, "Invalid withdrawal")
    names = [n for n in STABLE_NAMES if (folder / n).is_file()]
    if candidate:
        require(tuple(names) == STABLE_NAMES, "Both desktop authorizations required")
    if old:
        switch(folder, names, body["sequence"], expected_previous)
    else:
        create(STABLE, folder, names, head, "稳定通道 · USB 首次升级将清空数据，常规离线更新保留用户数据。")


def main():
    require(
        os.environ["GITHUB_REPOSITORY"] == REPO and os.environ["GITHUB_REF"] == "refs/heads/main",
        "Run only on the official main branch",
    )
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=("prepare", "sign", "publish"))
    args = parser.parse_args()
    mode = os.environ["MODE"]
    head = os.environ["GITHUB_SHA"]
    root = Path(os.environ["RUNNER_TEMP"])
    folder = root / "review"
    output = root / "signed"
    if args.step == "prepare":
        plan = prepare(
            folder, mode, os.environ["BUILD_RUN"], head, os.environ["NOTES"], int(os.environ["DAYS"])
        )
        pin = plan_digest(folder)
        prior = "first" if plan["first"] else pack.sha(folder / CHANNEL)
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print(f"pin={pin}\nprevious={prior}", file=out)
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
            print("## 维护者审批前请核对实机验收和构建来源", file=out)
            print(f"操作：{mode} · 版本：{plan['version']} · 有效期：{plan['days']} 天", file=out)
            if mode == "publish":
                print("本次将同时授权清空式 USB 首升和离线安装。请核对发行说明及硬件验收记录。", file=out)
                print("    " + plan["notes"], file=out)
                print("官方应用目录 SHA-256：" + plan["catalog"], file=out)
            print(
                f"\n构建：{plan['run']} · SDK：{head}\n\n清单：{plan.get('approved', '撤回')}\n\n审核摘要：{pin}",
                file=out,
            )
    elif args.step == "sign":
        run, attempt = int(os.environ["GITHUB_RUN_ID"]), int(os.environ["GITHUB_RUN_ATTEMPT"])
        require(0 < attempt < 100, "Invalid attempt")
        sign(folder, output, Path(os.environ["SIGN_KEY"]), os.environ["REVIEW_PIN"], run * 100 + attempt)
    else:
        publish(output, mode, head, os.environ["PREVIOUS"])


if __name__ == "__main__":
    main()
