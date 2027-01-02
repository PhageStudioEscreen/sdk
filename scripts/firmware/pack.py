"""Read-only RK3506 image checks; emit explicit, disjoint flash policies for BoardDuet."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

MODEL = "escreen-191-emmc"
LAYOUT = "497220faebf051467f7257977819e0531fd093f9c73e83fcf1704340c8737790"
WLAN = "6f8fea10094091e6292c9ae4735b8b5f881daabce0c30f7362dbfc9471a809e4"
FILES = {
    "loader": "MiniLoaderAll.bin",
    "parameter": "parameter.txt",
    "uboot": "uboot.img",
    "boot": "boot.img",
    "rootfs": "rootfs.img",
    "userdata": "userdata.img",
}
SYSTEM = ("boot", "rootfs")
LIMITS = {"uboot": 0x2000 * 512, "boot": 0x6000 * 512, "rootfs": 0x300000 * 512}
TAG = re.compile(r"firmware-v((?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(stream):
    result = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        result.update(chunk)
    return result.hexdigest()


def sha(path):
    with path.open("rb") as stream:
        return digest(stream)


class Ext:
    def __init__(self, image, tools):
        self.image = image
        self.debugfs = tools / "debugfs"
        subprocess.run(
            [tools / "e2fsck", "-fn", image],
            check=True,
            timeout=180,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def query(self, command):
        p = subprocess.run([self.debugfs, "-R", command, self.image], capture_output=True, timeout=30)
        # debugfs can exit zero even on a missing file or an unreadable directory.
        require(
            not p.returncode
            and not any(line for line in p.stderr.splitlines() if line and not line.startswith(b"debugfs ")),
            "Cannot verify " + command,
        )
        return p.stdout

    def names(self, path):
        lines = self.query("ls -p " + path).decode().splitlines()
        entries = [line.split("/") for line in lines if line]
        require(
            all(len(row) == 8 and row[1].isdecimal() for row in entries),
            "Bad listing: " + path,
        )
        # debugfs lists unused directory slots (notably in lost+found) as inode 0.
        result = {row[5] for row in entries if row[1] != "0"}
        require("" not in result, "Invalid directory entry")
        require({".", ".."} <= result, "Missing directory: " + path)
        return result - {".", ".."}

    def read(self, path, limit=2 * 1024 * 1024):
        stat = self.query("stat " + path)
        size = re.search(rb"\bSize:\s+(\d+)", stat)
        require(
            b"Type: regular" in stat and size and 0 < int(size[1]) <= limit,
            "Invalid " + path,
        )
        data = self.query("cat " + path)
        require(len(data) == int(size[1]), "Short read: " + path)
        return data


def audit_settings(fs):
    """Do not promote an old daemon alongside a new settings UI."""
    daemon = fs.read("/usr/sbin/pgs-settingsd")
    policy = fs.read("/etc/dbus-1/system.d/com.pgs.Settings1.conf")
    for interface in (b"com.pgs.Settings1.Clock1", b"com.pgs.Settings1.Proxy1"):
        require(interface in daemon and interface in policy, "Missing Clock or Proxy interface")
    require(b"socks5h" in fs.read("/usr/sbin/pgs-session"), "Missing desktop proxy propagation")
    site = "/usr/lib/python3.11/site-packages"
    require(
        b"pgs_proxy" in fs.read(site + "/pgs_proxy.pth")
        and bool({"pgs_proxy.pyc", "pgs_proxy.py"} & fs.names(site)),
        "Missing Python proxy support",
    )


def audit_modules(fs):
    """Check what BusyBox modprobe will see in the finished image, not the build host."""
    versions = [v for v in fs.names("/lib/modules") if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+[\w.+-]*", v)]
    require(len(versions) == 1, "Expected one kernel module tree")
    root = "/lib/modules/" + versions[0] + "/"
    index = {}
    for line in fs.read(root + "modules.dep").decode().splitlines():
        path, sep, deps = line.partition(":")
        require(
            sep and re.fullmatch(r"(?:[\w+-]+/)+[\w+-]+\.ko", path) and path not in index,
            "Invalid modules.dep entry",
        )
        index[path] = deps.split()

    # S03modules_init and S45usbconfig use these names. Merely finding .ko
    # files does not ensure that the loader can resolve them or their dependencies.
    needed = set()
    for name in ("uart-hid-of", "phy-rockchip-inno-usb2", "dwc2", "usb_f_rndis", "usb_f_fs"):
        matches = [p for p in index if p.endswith("/" + name + ".ko")]
        require(len(matches) == 1, "Missing or ambiguous module in modules.dep: " + name)
        path = matches[0]
        if name == "uart-hid-of":
            require(any(p.endswith("/uart-hid.ko") for p in index[path]), "Missing UART HID dependency")
        needed.add(path)
        needed.update(index[path])
    for path in sorted(needed):
        require(path in index, "Unindexed driver dependency: " + path)
        fs.read(root + path)
    require(b" uart_hid_of" in fs.read(root + "modules.alias"), "Missing UART HID alias")


def audit_root(fs, project):
    audit_modules(fs)
    require(".auto_mkfs" not in fs.names("/"), "Automatic formatting enabled")
    mounts = [
        line.split()
        for line in fs.read("/etc/fstab").decode().splitlines()
        if len(line.split()) >= 2 and line.split()[1] == "/userdata"
    ]
    require(
        len(mounts) == 1 and mounts[0][:3] == ["PARTLABEL=userdata", "/userdata", "ext4"],
        "Missing dedicated userdata mount",
    )
    helper = fs.read("/usr/bin/disk-helper")
    require(
        b"Refusing to format user storage" in helper
        and b"Failed to resize userdata; keeping existing filesystem" in helper
        and b"userdata check failed" in fs.read("/usr/bin/mount-helper"),
        "Missing userdata protection",
    )
    require(
        b'Fast link dest: "userdata"' in fs.query("stat /data"),
        "Unexpected /data mapping",
    )
    require(
        not fs.names("/userdata") and b"PARTNAME=userdata" in fs.read("/etc/init.d/S06escreen-data"),
        "Missing user storage guard or nonempty mount point",
    )
    require(
        sha256_bytes(fs.read("/etc/wpa_supplicant.conf")) == WLAN
        and re.search(rb"Mode:\s+0600\b", fs.query("stat /etc/wpa_supplicant.conf")),
        "Unexpected WLAN configuration",
    )
    require(
        fs.names("/etc/pgs") == {"defaults.json", "hardware.json"},
        "Unexpected PGS configuration",
    )
    require(
        not any(n.startswith("ssh_host_") for n in fs.names("/etc/ssh"))
        and not {".ssh", ".config", ".aws", ".gnupg"} & fs.names("/root"),
        "Unexpected device or user identity",
    )
    require(
        fs.read("/etc/ssl/certs/ca-certificates.crt").count(b"BEGIN CERTIFICATE") >= 100,
        "Incomplete system CA bundle",
    )
    require(
        fs.read("/usr/lib/pgs/tools/pgs_pkg/official.pub")
        == (project / "tools/pgs_pkg/official.pub").read_bytes(),
        "Unexpected official package key",
    )
    require(
        {"pgs-settingsd", "pgs-radio", "pgs-session"} <= fs.names("/usr/sbin"),
        "Missing system services",
    )
    listed = subprocess.check_output(
        ["python3", "-IB", "tools/ci/release_manifest.py", "--preinstall"],
        cwd=project,
        text=True,
        timeout=30,
    ).strip()
    expected = {"menu", *filter(None, listed.split(";"))}
    require(
        fs.names("/usr/lib/pgs/apps") == expected,
        "Firmware apps differ from preinstall.json",
    )
    services = fs.names("/usr/share/dbus-1/services")
    installed = {}
    for app in sorted(expected):
        prefix = "/usr/lib/pgs/apps/" + app
        names = fs.names(prefix)
        require(
            "pgs_" + app in names and ".pgs-origin.json" not in names,
            "Not a factory bundle: " + app,
        )
        binary = fs.read(prefix + "/pgs_" + app, 32 * 1024 * 1024)
        require(
            binary.startswith(b"\x7fELF\x01\x01") and binary[18:20] == b"\x28\x00",
            "Not an ARM application: " + app,
        )
        service = "com.pgsapp." + app + ".service"
        require(service in names and service in services, "Missing app service: " + app)
        info = json.loads(fs.read(prefix + "/info.json"))
        source = json.loads((project / "apps" / app / "base/info.json").read_bytes())
        require(
            info["id"] == app and info["version"] == source["version"],
            "Wrong preinstalled version: " + app,
        )
        installed[app] = info["version"]
    return installed


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def audit_factory(fs, template):
    # Only SDK-managed public README files and empty factory directories.
    # This is the filesystem created by S06escreen-data image, not an export
    # of a device. Even unexpected empty folder names can disclose user data.
    allowed = {
        "/",
        "/lost+found",
        "/lib",
        "/lib/samba",
        "/nes",
        "/themes",
        "/pgs",
        "/pgs/system",
        "/pgs/apps",
        "/pgs/backups",
        "/pgs/cache",
        "/pgs/inbox",
        "/public",
        "/public/apps",
        "/public/apps/keyboard",
        "/public/apps/keyboard/themes",
        "/public/apps/nes",
        "/public/apps/nes/roms",
        "/public/documents",
        "/public/downloads",
        "/public/packages",
        "/public/media",
        "/public/media/music",
        "/public/media/pictures",
        "/public/media/videos",
    }
    stack = ["/"]
    expected = {str(p.relative_to(template)): sha(p) for p in (template / "public").rglob("README.txt")}
    seen = set()
    while stack:
        path = stack.pop()
        require(path in allowed and path not in seen, "Unexpected userdata tree")
        if path == "/pgs" or path.startswith("/pgs/"):
            require(
                re.search(rb"Mode:\s+0700\b", fs.query("stat " + path)),
                "Exposed private userdata",
            )
        seen.add(path)
        for name in fs.names(path):
            sub = path.rstrip("/") + "/" + name
            require(
                re.fullmatch(r"/[A-Za-z0-9_+./-]+", sub) and len(sub) < 256,
                "Unexpected userdata path",
            )
            if b"Type: directory" in fs.query("stat " + sub):
                stack.append(sub)
            else:
                require(
                    sub[1:] in expected and sha256_bytes(fs.read(sub)) == expected.pop(sub[1:]),
                    "Factory image contains non-template data",
                )
    require(
        not expected and {"/pgs", "/pgs/backups", "/pgs/system", "/pgs/apps", "/pgs/cache"} <= seen,
        "Incomplete factory userdata",
    )


def images(sdk):
    config = (sdk / "output/.config").read_text().splitlines()
    require(
        all(
            line in config
            for line in (
                'RK_DEFCONFIG="pgs_escreen_191_buildroot_emmc_defconfig"',
                'RK_PARAMETER="parameter-escreen-191-emmc.txt"',
                'RK_KERNEL_DTS_NAME="rk3506g-pgs-escreen-191"',
                'RK_ROOTFS_TYPE="ext4"',
                "# RK_DISK_AUTO_FORMAT is not set",
            )
        ),
        "Unsupported SDK configuration",
    )
    paths = {}
    for part, name in FILES.items():
        p = (sdk / "rockdev" / name).resolve(strict=True)
        require(
            p.is_relative_to(sdk) and p.is_file() and 0 < p.stat().st_size <= LIMITS.get(part, 128 << 20),
            "Invalid image path or capacity: " + part,
        )
        paths[part] = p
    require(sha(paths["parameter"]) == LAYOUT, "Unexpected partition layout")
    require(
        paths["boot"].read_bytes().startswith(bytes.fromhex("d00dfeed"))
        and b"PhageStudio EScreen 1.91" in paths["boot"].read_bytes(),
        "Wrong boot image",
    )
    require(
        paths["loader"].read_bytes().startswith(b"LDR ")
        and paths["uboot"].read_bytes().startswith(bytes.fromhex("d00dfeed")),
        "Wrong loader or U-Boot",
    )
    return paths


def bundle(folder, kind, paths, hashes):
    parts = list(SYSTEM) if kind == "system" else list(FILES)
    # BoardDuet needs parameter.txt for recognition, not as an upgrade write target.
    members = ["parameter", *SYSTEM] if kind == "system" else parts
    target = folder / (MODEL + "-" + kind + ".zip")
    with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for part in members:
            archive.write(paths[part], FILES[part])
    with zipfile.ZipFile(target) as archive:
        require(
            archive.namelist() == [FILES[p] for p in members],
            "Unexpected archive entries",
        )
        for part in members:
            with archive.open(FILES[part]) as stream:
                require(digest(stream) == hashes[part], "Archive changed: " + part)
    return dict(
        file=target.name,
        bytes=target.stat().st_size,
        sha256=sha(target),
        write=parts,
        overwrites_userdata="userdata" in parts,
    )


def identity(tag, revision, project):
    match = TAG.fullmatch(tag)
    require(
        match and all(re.fullmatch("[0-9a-f]{40}", rev) for rev in (revision, project)),
        "Invalid release identity",
    )
    return dict(format=1, model=MODEL, version=match[1], sdk=revision, project=project)


def pack(sdk, project, output, tag, revision):
    meta = identity(
        tag,
        revision,
        subprocess.check_output(["git", "-C", project, "rev-parse", "HEAD"], text=True).strip(),
    )
    require(not os.path.lexists(output), "Output already exists")
    paths = images(sdk)
    hashes = {k: sha(p) for k, p in paths.items()}
    tools = sdk / "buildroot/output/rockchip_rk3506_pgs/host/sbin"
    root = Ext(paths["rootfs"], tools)
    installed = audit_root(root, project)
    require(
        json.loads(root.read("/etc/escreen-firmware.json")) == meta,
        "Stale rootfs build identity",
    )
    audit_factory(
        Ext(paths["userdata"], tools),
        sdk / "device/rockchip/.chips/rk3506/userdata/escreen",
    )
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        folder = Path(work) / "release"
        folder.mkdir()
        bundles = {k: bundle(folder, k, paths, hashes) for k in ("system", "factory")}
        manifest = dict(meta, apps=installed, files=hashes, bundles=bundles)
        # Leave USB-only builds usable, but never promote one as an OTA candidate.
        if "escreen-ota.pub" in root.names("/etc"):
            pub = root.read("/etc/escreen-ota.pub", 256)
            require(
                pub != root.read("/usr/lib/pgs/tools/pgs_pkg/official.pub"),
                "Separate OTA key required",
            )
            for name in (
                "usr/bin/pgs-ota",
                "usr/bin/pgs-backup",
                "usr/libexec/pgs/ntp-online",
                "etc/init.d/S05pgs-watchdog",
                "usr/libexec/pgs/ota/manifest.py",
                "usr/libexec/pgs/ota/transfer.py",
                "usr/libexec/pgs/ota/updater.py",
                "usr/libexec/pgs/ota/upkeep.py",
                "usr/libexec/pgs/ota/preserve.py",
                "usr/libexec/pgs/ota/transaction.py",
                "usr/libexec/pgs/ota/handoff.py",
                "etc/init.d/S99pgs-trial",
            ):
                root.read("/" + name)
            require(b'"/usr/lib/pgs/tools"' in root.read("/usr/bin/pgs-ota")
                    and b"upgrade_backup" in root.read("/usr/libexec/pgs/ota/handoff.py")
                    and b"upkeep.check_space" in root.read("/usr/libexec/pgs/ota/updater.py"),
                    "Missing OTA package lock, protected backup reuse or storage preflight")
            audit_settings(root)
            rescue = json.loads(root.read("/etc/escreen-recovery.json", 1024))
            require(
                set(rescue) == {"channel", "usb_verify", "public_sha256", "bytes", "sha256"}
                and rescue.get("channel") == "stable"
                and type(rescue.get("usb_verify")) is int
                and rescue["usb_verify"] == 2
                and rescue.get("public_sha256") == sha256_bytes(pub)
                and type(rescue.get("bytes")) is int
                and 0 < rescue["bytes"] <= 128 << 20
                and rescue["bytes"] % 512 == 0
                and re.fullmatch("[0-9a-f]{64}", rescue.get("sha256", "")),
                "Recovery identity missing or incorrect",
            )
            manifest["recovery"] = rescue
            manifest["ota_key"] = sha256_bytes(pub)
        (folder / "firmware.json").write_text(json.dumps(manifest, indent=2) + "\n")
        (folder / "SHA256SUMS").write_text("".join(f"{sha(p)}  {p.name}\n" for p in sorted(folder.iterdir())))
        folder.rename(output)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--stamp"]:
        meta = identity(*sys.argv[2:])
        path = Path("buildroot/board/rockchip/rk3506/pgs-overlay/etc/escreen-firmware.json")
        with path.open("x") as out:
            out.write(json.dumps(meta) + "\n")
        sys.exit(0)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sdk", type=Path)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("tag")
    parser.add_argument("revision")
    args = parser.parse_args()
    pack(
        args.sdk.resolve(),
        args.project.resolve(),
        args.output.absolute(),
        args.tag,
        args.revision,
    )
