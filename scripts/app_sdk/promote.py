"""Promote a reviewed build from this repository; never change its binary or sources."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from verify import BIN, META, SRC, require, sha, verify

REPO = "PhageStudioEscreen/sdk"
CANDIDATE = "toolchain-v0.0.0"


def download(pin, archive):
    require(type(pin["run"]) is int and type(pin["artifact"]) is int, "Invalid candidate IDs")
    run = f"repos/{REPO}/actions/runs/{pin['run']}"
    meta = json.loads(subprocess.check_output(["gh", "api", run]))
    require(meta["head_repository"]["full_name"] == REPO and meta["head_branch"] == "main"
            and meta["head_sha"] == pin["revision"] and meta["event"] == "workflow_dispatch"
            and meta["path"] == ".github/workflows/toolchain.yml" and meta["conclusion"] == "success",
            "Expected a successful main toolchain candidate")
    assets = json.loads(subprocess.check_output(["gh", "api", run+"/artifacts"]))["artifacts"]
    require(any(a["id"] == pin["artifact"] and a["name"] == "toolchain" and not a["expired"]
                and a["digest"] == "sha256:"+pin["sha256"] for a in assets), "Missing or changed candidate")
    with archive.open("xb") as out:
        subprocess.run(["gh", "api", f"repos/{REPO}/actions/artifacts/{pin['artifact']}/zip"],
                       stdout=out, check=True, timeout=900)


def promote(pin, archive, folder, tag):
    require(sha(archive) == pin["sha256"], "Candidate digest mismatch")
    require(re.fullmatch(r"toolchain-v0\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)",tag)
            and tag != CANDIDATE, "Expected a versioned preview")
    with zipfile.ZipFile(archive) as z:
        require(sorted(z.namelist()) == sorted([BIN, SRC, META, "SHA256SUMS"]), "Unexpected candidate files")
        folder.mkdir()
        for name in z.namelist():
            with z.open(name) as src, (folder/name).open("xb") as dest:
                shutil.copyfileobj(src, dest)
    verify(folder, CANDIDATE)
    manifest = folder/META
    spec = json.loads(manifest.read_bytes())
    spec["url"] = f"https://github.com/{REPO}/releases/download/{tag}/{BIN}"
    manifest.write_text(json.dumps(spec, indent=2)+"\n")
    (folder/"SHA256SUMS").write_text("".join(f"{sha(folder/n)}  {n}\n" for n in sorted([BIN,SRC,META])))
    verify(folder, tag)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    require(re.fullmatch(r"toolchain-v0\.[0-9]+\.[0-9]+",args.tag), "Invalid preview tag")
    pin = json.loads((HERE/"candidates"/(args.tag+".json")).read_bytes())
    archive = args.output.parent/"candidate.zip"
    download(pin, archive)
    promote(pin, archive, args.output, args.tag)
