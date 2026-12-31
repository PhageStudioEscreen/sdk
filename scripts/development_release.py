"""Build reviewed GitHub pre-release notes for BoardDuet, without publishing anything."""
import argparse
import hashlib
import json
from pathlib import Path
import re
from development import ROOT, SEMVER, git


def notes(version, sdk_version, escreen, manifest):
    if not all(re.fullmatch(SEMVER,v) for v in (version,sdk_version)):
        raise ValueError("Use numeric release versions")
    catalog=json.loads((ROOT/"development.json").read_bytes())
    revision=git(escreen,"rev-parse","--verify","refs/remotes/origin/"+catalog["branch"]).decode().strip()
    data=manifest.read_bytes()
    if not catalog["image"].endswith("@sha256:"+hashlib.sha256(data).hexdigest()):
        raise ValueError("Image manifest digest mismatch")
    layers={layer["digest"][7:19]:layer["size"] for layer in json.loads(data)["layers"]}
    info=dict(version=version,project=revision,fullVersion=sdk_version,catalog=catalog,layers=layers)
    return (f"EScreen 工程 {version} · [固定源码]({catalog['repository'][:-4]}/tree/{revision})。\n\n"
            f"完整 SDK {sdk_version} · [系统清单](https://github.com/PhageStudioEscreen/sdk/blob/{catalog['full']['revision']}/default.xml)。\n\n"
            "供 BoardDuet 开发环境选择和兼容检查使用，不含键盘固件和应用发布包。请勿将 GitHub 自动生成的仓库快照当作工具链。\n\n"
            "<!-- boardduet-development-v1\n"+json.dumps(info,separators=(",",":"))+"\n-->")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("full_version")
    parser.add_argument("image_manifest",type=Path)
    parser.add_argument("--escreen",type=Path,default=ROOT.parent/"escreen")
    args=parser.parse_args()
    print(notes(args.version,args.full_version,args.escreen,args.image_manifest))
