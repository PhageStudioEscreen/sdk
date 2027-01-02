"""Disposable ext4 images only. These fixtures are not bootable firmware."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from . import pack


def write(root, name, data):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def format_image(folder, dest):
    subprocess.run(
        ["mke2fs", "-q", "-F", "-t", "ext4", "-d", folder, dest, "12M"],
        check=True,
        stdout=subprocess.DEVNULL,
    )


class Firmware(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        work = Path(temp.name)
        self.sdk, self.project, self.output = work / "sdk", work / "project", work / "release"
        self.etc = work / "system/etc"
        self.root = self.etc.parent
        self.userdata = work / "data"
        self.rockdev = self.sdk / "rockdev"
        self.tag, self.sdk_rev = "firmware-v0.9.3", "a" * 40
        props = (
            'RK_DEFCONFIG="pgs_escreen_191_buildroot_emmc_defconfig"\n'
            'RK_PARAMETER="parameter-escreen-191-emmc.txt"\nRK_KERNEL_DTS_NAME="rk3506g-pgs-escreen-191"\n'
            'RK_ROOTFS_TYPE="ext4"\n# RK_DISK_AUTO_FORMAT is not set\n'
        )
        self.config = write(self.sdk, "output/.config", props.encode())
        tools = self.sdk / "buildroot/output/rockchip_rk3506_pgs/host/sbin"
        tools.mkdir(parents=True)
        for tool in ["debugfs", "e2fsck"]:
            (tools / tool).symlink_to(shutil.which(tool))
        fit = bytes.fromhex("d00dfeed")
        write(self.rockdev, "MiniLoaderAll.bin", b"LDR test")
        write(self.rockdev, "uboot.img", fit)
        write(self.rockdev, "boot.img", fit + b"PhageStudio EScreen 1.91")
        self.parameter = write(self.rockdev, "parameter.txt", b"test layout")
        self.wlan = write(self.etc, "wpa_supplicant.conf", b"test default")
        self.wlan.chmod(0o600)
        pins = patch.multiple(pack, LAYOUT=pack.sha(self.parameter), WLAN=pack.sha(self.wlan))
        pins.start()
        self.addCleanup(pins.stop)
        write(self.project, "tools/ci/release_manifest.py", b'print("setting")')
        write(self.project, "tools/pgs_pkg/official.pub", b"fixture")
        write(self.root, "usr/lib/pgs/tools/pgs_pkg/official.pub", b"fixture")
        write(self.etc, "fstab", b"PARTLABEL=userdata /userdata ext4 defaults 0 2\n")
        write(self.etc, "init.d/S06escreen-data", b"PARTNAME=userdata")
        write(
            self.root,
            "usr/bin/disk-helper",
            b"Refusing to format user storage\nFailed to resize userdata; keeping existing filesystem",
        )
        write(self.root, "usr/bin/mount-helper", b"userdata check failed")
        self.modules = self.root / "lib/modules/6.1.99"
        drivers = ["uart-hid", "uart-hid-of", "phy-rockchip-inno-usb2", "dwc2", "usb_f_rndis", "usb_f_fs"]
        index = []
        for name in drivers:
            path = f"kernel/drivers/{name}.ko"
            write(self.modules, path, b"driver fixture")
            dependency = " kernel/drivers/uart-hid.ko" if name == "uart-hid-of" else ""
            index.append(f"{path}:{dependency}\n")
        self.dep = write(self.modules, "modules.dep", "".join(index).encode())
        write(self.modules, "modules.alias", b"alias of:N*T*Cpgs,hid-over-uart uart_hid_of\n")
        for d in ("etc/ssh", "root", "userdata"):
            (self.root / d).mkdir()
        (self.root / "data").symlink_to("userdata")
        for name in ("hardware", "defaults"):
            write(self.etc, "pgs/" + name + ".json", b"{}")
        write(self.etc, "ssl/certs/ca-certificates.crt", b"BEGIN CERTIFICATE\n" * 100)
        for service in ("pgs-settingsd", "pgs-radio", "pgs-session"):
            write(self.root, "usr/sbin/" + service, b"test")
        for app in ("setting", "menu"):
            info = json.dumps({"id": app, "version": "0.1.0-dev"}).encode()
            prefix = self.root / "usr/lib/pgs/apps" / app
            write(self.project, "apps/" + app + "/base/info.json", info)
            write(prefix, "info.json", info)
            write(prefix, "pgs_" + app, b"\x7fELF\x01\x01" + bytes(12) + b"\x28\x00")
            service = "com.pgsapp." + app + ".service"
            write(prefix, service, b"fixture")
            write(self.root, "usr/share/dbus-1/services/" + service, b"fixture")
        template = self.sdk / "device/rockchip/.chips/rk3506/userdata/escreen"
        for folder in (self.userdata, template):
            write(folder, "public/documents/README.txt", b"fixture")
        for d in ("pgs", "pgs/system", "pgs/cache", "pgs/apps", "pgs/backups"):
            (self.userdata / d).mkdir(mode=0o700)

        def git(*args):
            return subprocess.check_output(["git", "-C", self.project, *args], text=True).strip()

        git("init", "-q")
        git("add", ".")
        git(
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "fixture",
        )
        meta = pack.identity(self.tag, self.sdk_rev, git("rev-parse", "HEAD"))
        self.stamp = write(self.etc, "escreen-firmware.json", json.dumps(meta).encode())

    def build(self):
        format_image(self.root, self.rockdev / "rootfs.img")
        format_image(self.userdata, self.rockdev / "userdata.img")
        pack.pack(self.sdk, self.project, self.output, self.tag, self.sdk_rev)

    def reject(self, reason):
        with self.assertRaisesRegex(ValueError, reason):
            self.build()
        self.assertFalse(self.output.exists())

    def test_separate_packages_and_hashes(self):
        write(self.rockdev, "update.img", b"must not be published")
        self.build()
        meta = json.loads((self.output / "firmware.json").read_bytes())
        for name, parts in (("system", ["boot", "rootfs"]), ("factory", list(pack.FILES))):
            bundle = meta["bundles"][name]
            self.assertEqual(bundle["write"], parts)
            self.assertEqual(bundle["overwrites_userdata"], name == "factory")
            with zipfile.ZipFile(self.output / bundle["file"]) as z:
                self.assertEqual(set(z.namelist()), {pack.FILES[k] for k in parts + ["parameter"]})
        subprocess.run(["sha256sum", "--strict", "-c", "SHA256SUMS"], cwd=self.output, check=True)
        self.assertEqual(set(meta["apps"]), {"menu", "setting"})
        with self.assertRaisesRegex(ValueError, "already exists"):
            pack.pack(self.sdk, self.project, self.output, self.tag, self.sdk_rev)

    def test_wrong_layout(self):
        self.parameter.write_bytes(b"different")
        self.reject("partition layout")

    def test_missing_module_index(self):
        self.dep.unlink()
        self.reject("modules.dep")

    def test_incomplete_module_index(self):
        self.dep.write_text(self.dep.read_text().replace("kernel/drivers/usb_f_fs.ko:\n", ""))
        self.reject("usb_f_fs")

    def test_stale_module_index(self):
        (self.modules / "kernel/drivers/uart-hid.ko").unlink()
        self.reject("uart-hid.ko")

    def test_missing_hid_dependency(self):
        self.dep.write_text(self.dep.read_text().replace(": kernel/drivers/uart-hid.ko", ":"))
        self.reject("UART HID")

    def test_missing_alias_index(self):
        (self.modules / "modules.alias").unlink()
        self.reject("modules.alias")

    def test_unsafe_config(self):
        self.config.write_text(
            self.config.read_text().replace("# RK_DISK_AUTO_FORMAT is not set", "RK_DISK_AUTO_FORMAT=y")
        )
        self.reject("configuration")

    def test_no_userdata_formatting(self):
        write(self.root, "usr/bin/disk-helper", b"generic")
        self.reject("userdata protection")

    def test_no_saved_networks(self):
        self.wlan.write_bytes(b"not the factory default")
        self.reject("WLAN")

    def test_no_inherited_trust(self):
        write(self.etc, "pgs/sources.json", b"{}")
        self.reject("PGS configuration")

    def test_clean_factory_only(self):
        write(self.userdata, "pgs/system/settings.json", b"{}")
        self.reject("non-template")

    def test_private_storage_mode(self):
        (self.userdata / "pgs/backups").chmod(0o755)
        self.reject("Exposed private userdata")

    def test_no_personal_directories(self):
        (self.userdata / "private").mkdir()
        self.reject("Unexpected userdata tree")

    def test_old_or_extra_apps(self):
        write(self.root, "usr/lib/pgs/apps/extra/info.json", b"{}")
        self.reject("preinstall")

    def test_stale_identity(self):
        self.stamp.write_text("{}")
        self.reject("Stale rootfs")

    def test_no_links_to_external_files(self):
        self.wlan.unlink()
        self.wlan.symlink_to("fstab")
        self.reject("Invalid /etc/wpa")

    def test_invalid_tag(self):
        for tag in ("development-v0.9.2", "firmware-v01.0.0", "firmware-v0.9.1+test"):
            with self.assertRaises(ValueError):
                pack.identity(tag, "a" * 40, "b" * 40)

    def provision_ota(self):
        key = self.sdk.parent / "offline.key"
        public = self.etc / "escreen-ota.pub"
        subprocess.run(["openssl", "genpkey", "-algorithm", "Ed25519", "-out", key], check=True)
        subprocess.run(["openssl", "pkey", "-in", key, "-pubout", "-out", public], check=True)
        public.chmod(0o644)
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
            write(self.root, name, b"fixture")
        write(self.root, "usr/bin/pgs-ota", b'sys.path[:0] = ["/usr/lib/pgs/tools"]')
        write(self.root, "usr/libexec/pgs/ota/handoff.py", b"upgrade_backup")
        write(self.root, "usr/libexec/pgs/ota/updater.py", b"upkeep.check_space")
        symbols = b"com.pgs.Settings1.Clock1 com.pgs.Settings1.Proxy1"
        write(self.root, "usr/sbin/pgs-settingsd", symbols)
        write(self.etc, "dbus-1/system.d/com.pgs.Settings1.conf", symbols)
        write(self.root, "usr/sbin/pgs-session", b"socks5h")
        write(self.root, "usr/lib/python3.11/site-packages/pgs_proxy.pth", b"import pgs_proxy")
        write(self.root, "usr/lib/python3.11/site-packages/pgs_proxy.pyc", b"fixture")
        recovery=write(self.sdk.parent,"test-recovery.img",b"fixture".ljust(8192,b"r"))
        write(
            self.etc,
            "escreen-recovery.json",
            json.dumps(
                dict(channel="stable", bytes=8192, usb_verify=2, sha256=pack.sha(recovery), public_sha256=pack.sha(public))
            ).encode(),
        )
        boot = self.rockdev / "boot.img"
        import struct
        boot.write_bytes((boot.read_bytes()[:4]+struct.pack(">I",1536)+boot.read_bytes()[4:]).ljust(4096,b"\x00"))
        uboot=self.rockdev/"uboot.img"
        uboot.write_bytes(uboot.read_bytes().ljust(4096,b"\x00"))
        self.build()
        return key, public, recovery

    def test_ota_promotion(self):
        from . import ota
        import gzip

        key, public, recovery = self.provision_ota()
        out = self.sdk.parent / "approved"
        pin = pack.sha(self.output / "firmware.json")
        with self.assertRaisesRegex(ValueError, "approved"):
            ota.publish(out, key, public, 5, 1, self.output, "f" * 64, "测试")
        self.assertFalse(out.exists())
        ota.publish(out, key, public, 5, 1, self.output, pin, "测试")
        envelope = json.loads((out / "channel.json").read_bytes())
        body = envelope["signed"]
        self.assertEqual(body["sequence"], 5)
        self.assertEqual(body["release"]["version"], "0.9.3")
        self.assertEqual(len(list(out.iterdir())), 3)
        for part in ("boot", "rootfs"):
            z = out / f"escreen-191-emmc-{part}.img.gz"
            entry = body["release"]["images"][part]
            self.assertEqual(entry["sha256"], pack.sha(z))
            with gzip.open(z, "rb") as f:
                self.assertEqual(entry["raw_sha256"], pack.digest(f))
            self.assertEqual(entry["raw_sha256"], pack.sha(self.rockdev / (part + ".img")))
        from . import desktop
        media=self.sdk.parent/"media"
        desktop.build(media,self.output,pin,key,public,7,2,"测试",True,recovery)
        with zipfile.ZipFile(media / (pack.MODEL + "-usb.zip")) as z:
            self.assertEqual(
                set(z.namelist()),
                {"boardduet.json", "uboot.img", "boot.img", "rootfs.img", "recovery.img", "userdata.img"},
            )
            self.assertEqual(z.read("boardduet.json"), (media / "boardduet.json").read_bytes())
            usb = json.loads(z.read("boardduet.json"))["signed"]
            self.assertIs(usb["wipe_userdata"], True)
            self.assertEqual(usb["format"], "boardduet.usb.v2")
            self.assertEqual(z.read("userdata.img"), (self.rockdev / "userdata.img").read_bytes())
            self.assertEqual(usb["images"]["userdata"]["sha256"], pack.sha(self.rockdev / "userdata.img"))
        with zipfile.ZipFile(media / (pack.MODEL + "-offline.zip")) as z:
            self.assertNotIn("userdata.img", z.namelist())
            self.assertEqual(len(z.read("offline.sig")),64)
            self.assertEqual(len(z.namelist()),4)
        withdrawal = self.sdk.parent / "withdrawal"
        ota.publish(withdrawal, key, public, 6, 1)
        self.assertIsNone(json.loads((withdrawal / "channel.json").read_bytes())["signed"]["release"])
        self.assertEqual(len(list(withdrawal.iterdir())), 1)
        with self.assertRaisesRegex(ValueError, "validity"):
            ota.publish(self.sdk.parent / "bad", key, public, 7, 32)

    def test_old_settings_service(self):
        from unittest.mock import Mock

        root = Mock()
        root.read.return_value = b"legacy"
        with self.assertRaisesRegex(ValueError, "Clock or Proxy"):
            pack.audit_settings(root)

    def test_ota_missing_components(self):
        write(self.etc, "escreen-ota.pub", b"fixture-ota-key")
        self.reject("pgs-ota")

    def test_ota_no_app_key(self):
        write(self.etc, "escreen-ota.pub", b"fixture")
        self.reject("Separate OTA key")
