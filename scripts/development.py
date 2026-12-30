#!/usr/bin/env python3
"""Promote one reviewed set of upstream inputs; never publish or modify an SDK checkout."""
import argparse
import configparser
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
ORG = "https://github.com/PhageStudioEscreen"
IMAGE = "ghcr.io/phagestudioescreen/escreen-ubuntu:"
SEMVER = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args])


def pin(repo, ref, path):
    revision = git(repo, "rev-parse", "--verify", "--end-of-options", ref+"^{commit}").decode().strip()
    data = git(repo, "show", revision+":"+path)
    return dict(revision=revision, sha256=hashlib.sha256(data).hexdigest())


def generate(docker, escreen, branch, image, sdk_file, firmware_ref):
    match = re.fullmatch(re.escape(IMAGE)+"("+SEMVER+r")@sha256:[0-9a-f]{64}", image)
    if not match:
        raise ValueError("Expected verified version and digest of the official image")
    recipe = pin(docker, "refs/tags/v"+match[1], "Dockerfile")
    firmware = pin(docker, firmware_ref, "firmware/compose.yaml")
    sdk = json.loads(sdk_file.read_bytes())
    archive = sdk_file.with_name("rk3506-sdk.tar.zst")
    if (set(sdk) != {"version","target","size","sha256","url"} or sdk["version"] != 1 or sdk["target"] != "rk3506"
            or not re.fullmatch(ORG+r"/sdk/releases/download/toolchain-v"+SEMVER+r"/rk3506-sdk\.tar\.zst", sdk["url"])
            or archive.stat().st_size != sdk["size"] or not 0 < sdk["size"] <= 4*1024**3):
        raise ValueError("Expected an official toolchain release and matching archive")
    digest = hashlib.sha256()
    with archive.open("rb") as stream:
        for block in iter(lambda: stream.read(1024*1024), b""):
            digest.update(block)
    if digest.hexdigest() != sdk["sha256"]:
        raise ValueError("Wrong toolchain digest")
    git(escreen, "check-ref-format", "refs/heads/"+branch)
    modules = configparser.ConfigParser(interpolation=None)
    modules.read_string(git(escreen, "show", "refs/remotes/origin/"+branch+":.gitmodules").decode())
    paths = {section["path"]:section["url"] for section in (modules[s] for s in modules.sections())}
    if len(modules.sections()) != len(paths) or set(paths) != {"lvgl","modules/cherryrb"} or not all(
            re.fullmatch(r"https://github\.com/[\w-]+/[\w.-]+\.git", url, re.ASCII) for url in paths.values()):
        raise ValueError("Check submodule layout before publishing")
    return dict(version=1, repository=ORG+"/escreen.git", branch=branch, submodules=paths,
                image=image, dockerfile=recipe, firmware=firmware, sdk=sdk)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docker", type=Path, default=ROOT.parent/"docker")
    parser.add_argument("--escreen", type=Path, default=ROOT.parent/"escreen")
    parser.add_argument("--branch", default="master")
    parser.add_argument("--firmware-ref", default="origin/main")
    parser.add_argument("--sdk", type=Path, required=True, help="Verified Release rk3506-sdk.json next to its package")
    parser.add_argument("--image", required=True, help="Verified GHCR reference VERSION@sha256:DIGEST")
    args = parser.parse_args()
    catalog = generate(args.docker, args.escreen, args.branch, args.image, args.sdk, args.firmware_ref)
    (ROOT/"development.json").write_text(json.dumps(catalog, indent=2)+"\n", encoding="utf8")
