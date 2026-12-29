#!/usr/bin/env python3
"""RK3506 SDK bootstrap. Local worktrees are created only by the vendor Repo tool."""
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

ORG = "https://github.com/PhageStudioEscreen"
SELECTED = {"u-boot":"u-boot", "kernel-6.1":"kernel", "device/rockchip":"device-rockchip", "buildroot":"buildroot"}


def hash_file(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()


def split(root):
    fixed, online = {}, {}
    default = root.find("default").get("remote")
    for p in root.findall("project"):
        path, name, rev = p.get("path"), p.get("name"), p.get("revision")
        for v in (path,name):
            if not v or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._/-]*",v) or ".." in PurePosixPath(v).parts or str(PurePosixPath(v)) != v:
                raise ValueError("Invalid SDK project path")
        if path in fixed or path in online or not re.fullmatch("[a-f0-9]{40}",rev or ""):
            raise ValueError("Invalid or duplicate project: "+path)
        remote = p.get("remote",default)
        if remote == "github" and SELECTED.get(path)==name:
            online[path] = (name,rev)
        elif remote == "rk" and path not in SELECTED:
            fixed[path] = (name,rev)
        else:
            raise ValueError("Unexpected remote: "+path)
    if set(online) != set(SELECTED) or not fixed:
        raise ValueError("Incomplete RK3506 manifest")
    return fixed,online


def project_dir(base, path, objects, rev):
    project = base/"projects"/(path+".git")
    project.mkdir(parents=True)
    for item in ("objects","hooks","info","rr-cache","svn"):
        (objects/item).mkdir(exist_ok=True)
        (project/item).symlink_to(os.path.relpath(objects/item,project))
    (project/"refs/seed").mkdir(parents=True)
    (project/"refs/seed"/rev).write_text(rev+"\n")
    (project/"shallow").write_text(rev+"\n")
    (project/"HEAD").write_text(rev+"\n")
    (project/"config").write_text("[core]\n\trepositoryformatversion = 0\n\tbare = false\n\tfilemode = true\n")


def git(directory, *args):
    return subprocess.check_output(["git", "--git-dir="+str(directory), *args], text=True).strip()


def github_project(base, path, name, rev):
    """Prefetch only a pinned GitHub project. Do not touch an existing checkout."""
    import tempfile
    if SELECTED.get(path) != name or not re.fullmatch("[0-9a-f]{40}", rev):
        raise ValueError("Invalid online project")
    objects = base/"project-objects"/(name+".git")
    project = base/"projects"/(path+".git")
    url = ORG+"/"+name+".git"
    if not objects.exists():
        with tempfile.TemporaryDirectory(dir=base, prefix="fetch-") as tmp:
            new = Path(tmp)/"store"
            git(new, "init", "-q", "--bare", "--template=")
            git(new, "fetch", "-q", "--no-tags", "--depth=1", url, rev)
            if git(new, "rev-parse", "FETCH_HEAD") != rev:
                raise ValueError("Unexpected revision: "+path)
            git(new, "update-ref", "refs/seed/"+rev, rev)
            git(new, "fsck", "--connectivity-only", "--no-dangling", rev)
            new.rename(objects)
    if git(objects, "rev-parse", "--verify", rev+"^{commit}") != rev:
        raise ValueError("Cannot verify objects: "+path)
    if not project.exists():
        project_dir(base, path, objects, rev)
        git(project, "config", "remote.github.url", url)
        git(project, "config", "remote.github.fetch", "+refs/heads/*:refs/remotes/github/*")
        git(project, "update-ref", "refs/remotes/github/main", rev)
    if git(project, "config", "--get", "remote.github.url") != url or git(project, "rev-parse", rev+"^{commit}") != rev:
        raise ValueError("Unexpected project metadata: "+path)
    print(name, rev, flush=True)


def check_tree(root, projects, xml, complete):
    for path, (_, rev) in projects.items():
        target = root/path
        if not os.path.lexists(target):
            if complete:
                raise ValueError("Missing project: "+path)
            continue
        if target.resolve() != target or not (target/".git").is_dir():
            raise ValueError("Not a managed checkout: "+path)
        gitdir = root/".repo/projects"/(path+".git")
        if (target/".git/objects").resolve() != (gitdir/"objects").resolve():
            raise ValueError("Different checkout at "+path)
        if git(target/".git","rev-parse","HEAD") != rev:
            raise ValueError("Local HEAD differs from lock: "+path)
    for p in xml.findall("project"):
        for link in p.findall("linkfile"):
            dest = root/link.get("dest")
            src = root/p.get("path")/link.get("src")
            if not os.path.lexists(dest) and not complete:
                continue
            if not dest.is_symlink() or not src.exists() or dest.resolve()!=src.resolve():
                raise ValueError("Unexpected or missing link: "+str(dest))


def fetch_asset(root, lock, part):
    origin = subprocess.check_output(["git","-C",str(root),"remote","get-url","origin"],text=True).strip()
    match = re.fullmatch(r"(?:https://github.com/|git@github.com:)PhageStudioEscreen/([\w.-]+)",origin)
    if not match:
        raise ValueError("Provide --assets DIR or use the official GitHub checkout")
    name = match.group(1).removesuffix(".git")
    if name != "sdk":
        raise ValueError("Use the official PhageStudioEscreen/sdk checkout or provide --assets DIR")
    cache = root/".downloads"
    cache.mkdir(exist_ok=True)
    target = cache/part["name"]
    if target.is_symlink() or cache.is_symlink():
        raise ValueError("Unsafe download path")
    if not target.exists() or target.stat().st_size != part["size"]:
        import tempfile
        if not shutil.which("gh"):
            raise ValueError("Sign in with GitHub CLI or download the Release and pass --assets DIR")
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            subprocess.run(["gh", "release", "download", lock["tag"], "--repo", "github.com/PhageStudioEscreen/sdk",
                            "--pattern", part["name"], "--dir", tmp], check=True)
            downloaded = Path(tmp)/part["name"]
            if downloaded.stat().st_size != part["size"] or hash_file(downloaded) != part["sha256"]:
                raise ValueError("Downloaded SDK does not match sdk.lock.json")
            downloaded.replace(target)
    return target


def extract(root, lock, assets):
    import tempfile
    parts = []
    for part in lock["parts"]:
        name = part["name"]
        if not re.fullmatch(r"rk3506-offline-[0-9a-f]{12}\.tar\.gz(?:\.[0-9]{3})?",name):
            raise ValueError("Unexpected archive name")
        target = (assets or root)/name
        if not assets and not target.exists():
            target = fetch_asset(root,lock,part)
        if target.stat().st_size != part["size"] or hash_file(target) != part["sha256"]:
            raise ValueError("Archive size or digest mismatch: "+str(target))
        parts.append(target)
    if not parts:
        raise ValueError("No SDK archive in lock")
    with tempfile.TemporaryDirectory(dir=root,prefix=".unpack-") as tmp:
        with subprocess.Popen(["tar","--no-same-owner","--no-same-permissions","-xzf","-","-C",tmp],
                              stdin=subprocess.PIPE) as tar:
            with tar.stdin:
                for part in parts:
                    with part.open("rb") as stream:
                        shutil.copyfileobj(stream,tar.stdin,1024*1024)
            if tar.wait():
                raise RuntimeError("SDK extraction failed")
        base = Path(tmp)/".repo"
        if hash_file(base/"manifests/default.xml") != lock["xml"]:
            raise ValueError("Manifest mismatch")
        if os.path.lexists(root/".repo"):
            raise ValueError("SDK directory appeared during extraction")
        base.rename(root/".repo")


def bootstrap(root, lock, assets=None, offline=False, sync=False, verify=False):
    import concurrent.futures
    if lock.get("version") != 1 or not re.fullmatch("sdk-[0-9a-f]{12}",lock["tag"]):
        raise ValueError("Unrecognized SDK lock")
    base = root/".repo"
    if not os.path.lexists(base):
        if verify:
            raise ValueError("No SDK here")
        if offline and assets is None:
            assets = root
        extract(root,lock,assets)
    pointer = base/"manifest.xml"
    if (base.is_symlink() or not (base/"offline.xml").is_file() or not pointer.is_symlink()
            or os.readlink(pointer) not in ("offline.xml","manifests/default.xml")):
        raise ValueError("Not this bootstrap's .repo; use a fresh directory")
    xml = base/"manifests/default.xml"
    if (hash_file(xml) != lock["xml"] or git(base/"manifests.git","rev-parse","HEAD") != lock["manifest"]
            or git(base/"repo/.git","rev-parse","HEAD") != lock["repo"]):
        raise ValueError("Different SDK baseline; use a fresh directory")
    full = ET.parse(xml).getroot()
    fixed, online = split(full)
    if len(fixed) != lock["offline"] or {p:v[1] for p,v in online.items()} != lock["online"]:
        raise ValueError("Unexpected SDK projects")
    for p in list(full.findall("project")):
        if p.get("path") in online:
            full.remove(p)
    if ET.tostring(full) != ET.tostring(ET.parse(base/"offline.xml").getroot()):
        raise ValueError("Offline manifest mismatch")
    full = ET.parse(xml).getroot()
    installed = os.readlink(pointer) == "manifests/default.xml"
    if offline and installed and not verify:
        raise ValueError("Refusing to remove active GitHub projects")
    projects = fixed if offline or (verify and not installed) else {**fixed,**online}
    active = ET.parse(base/"offline.xml").getroot() if len(projects)==len(fixed) else full
    check_tree(root,projects,active,verify)
    if verify:
        print(f"Verified {len(projects)} project revisions and {len(active.findall('.//linkfile'))} links")
        return
    if not offline:
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            tasks = [pool.submit(github_project,base,path,*item) for path,item in online.items()]
            for task in tasks:
                task.result()
        if not installed:
            switch = base/"manifest.next"
            switch.symlink_to("manifests/default.xml")
            switch.replace(pointer)
    if sync:
        interpreter = shutil.which("python2") or shutil.which("python2.7")
        if not interpreter:
            raise RuntimeError("This vendor Repo snapshot needs Python 2.7. Do not change system Python.")
        subprocess.run([interpreter,".repo/repo/repo","sync","-l"],cwd=root,check=True)
        check_tree(root,projects,active,True)
        print(f"Verified {len(projects)} projects and {len(active.findall('.//linkfile'))} links")
    else:
        print(f"Ready for local checkout ({len(projects)} projects): .repo/repo/repo sync -l")


def main():
    import argparse
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets",type=Path,help="Directory with local Release files")
    parser.add_argument("--offline-only",action="store_true",help="No network; only restore fixed projects")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--sync",action="store_true",help="Run vendor Repo locally after preparation")
    mode.add_argument("--verify",action="store_true",help="Check the installed projects and links, no fetch")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    lock = json.loads((root/"sdk.lock.json").read_text("utf8"))
    bootstrap(root, lock, args.assets, args.offline_only, args.sync, args.verify)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"SDK: {exc}") from None
