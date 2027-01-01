"""Read-only checks for stable 1.91 cold builds and complete signed releases."""

import base64
import gzip
import hashlib
import json
import stat
import time
import zipfile

from cryptography.hazmat.primitives.serialization import load_pem_public_key

from . import desktop, keys, ota, pack
from .pack import require

MODEL = pack.MODEL
SYSTEM = MODEL + "-system.zip"
FACTORY = MODEL + "-factory.zip"
USB = MODEL + "-usb.zip"
OFFLINE = MODEL + "-offline.zip"
GZ = {p: MODEL + "-" + p + ".img.gz" for p in pack.SYSTEM}
COLD = {SYSTEM, FACTORY, "firmware.json", "recovery.img", "SHA256SUMS"}
PUBLIC = {FACTORY, "firmware.json"}
SUMS = "RELEASE.sha256"
SIG = SUMS + ".sig"
MIB = 1 << 20
LIMITS = {
    "uboot": 4 * MIB,
    "boot": 32 * MIB,
    "rootfs": 1376 * MIB,
    "recovery": 128 * MIB,
    "userdata": 128 * MIB,
}


def decode(raw):
    def unique(values):
        obj = dict(values)
        require(len(obj) == len(values), "Duplicate JSON field")
        return obj

    return json.loads(raw.decode("utf8"), object_pairs_hook=unique)


def size(path, maximum):
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and 0 < st.st_size <= maximum, "Invalid input file or size")
    return st.st_size


def checksum_list(folder, names):
    lines = []
    for name in sorted(names):
        size(folder / name, 1800 * MIB)
        lines.append(f"{pack.sha(folder / name)}  {name}\n")
    return "".join(lines).encode()


def exact_zip(z, names):
    require(sorted(z.namelist()) == sorted(names), "Unexpected or duplicate ZIP members")


def check_image(z, name, part, expected, length=None):
    n = z.getinfo(name).file_size
    require(0 < n <= LIMITS.get(part, 128 * MIB), "Image exceeds partition")
    require(part not in LIMITS or not n % 512, "Unaligned image")
    require(length is None or length == n, "Image length differs")
    with z.open(name) as src:
        require(pack.digest(src) == expected, "Image digest differs: " + part)


def inspect(folder, approved=None, *, published=False):
    """The returned digest identifies bytes; it is not an approval."""
    raw = keys.read_file(folder / "firmware.json", 65536)
    pin = hashlib.sha256(raw).hexdigest()
    require(approved is None or approved == pin, "Not the approved firmware manifest")
    meta = decode(raw)
    fields = {
        "format",
        "model",
        "version",
        "sdk",
        "project",
        "apps",
        "files",
        "bundles",
        "recovery",
        "ota_key",
    }
    require(type(meta) is dict and set(meta) == fields, "Unexpected firmware manifest fields")
    expected = pack.identity("firmware-v" + meta["version"], meta["sdk"], meta["project"])
    require(
        all(meta[k] == v for k, v in expected.items())
        and type(meta["format"]) is int
        and all(len(s) <= 6 for s in meta["version"].split(".")),
        "Wrong firmware identity",
    )
    require(
        set(meta["files"]) == set(pack.FILES)
        and set(meta["bundles"]) == {"system", "factory"}
        and meta["files"]["parameter"] == pack.LAYOUT,
        "Wrong target layout",
    )
    require(hashlib.sha256(keys.anchor()).hexdigest() == meta["ota_key"], "Wrong firmware key")
    rescue = folder / "recovery.img"
    n = meta["recovery"]["bytes"] if published else size(rescue, LIMITS["recovery"])
    if published:
        require(type(n) is int and 0 < n <= LIMITS["recovery"], "Bad recovery length")
        require(len(meta["recovery"]["sha256"]) == 64, "Bad recovery digest")
    require(
        not n % 512
        and type(meta["recovery"].get("usb_verify")) is int
        and meta["recovery"]["usb_verify"] in (1, 2)
        and ota.canonical(meta["recovery"])
        == ota.canonical(
            {
                "channel": "stable",
                "usb_verify": meta["recovery"]["usb_verify"],
                "bytes": n,
                "sha256": meta["recovery"]["sha256"] if published else pack.sha(rescue),
                "public_sha256": keys.PIN,
            }
        ),
        "Unpaired recovery image",
    )
    for kind, name in (("system", SYSTEM), ("factory", FACTORY)):
        if published and kind == "system":
            continue  # Internal transport only. OTA raw hashes are checked against the factory images.
        bundle = meta["bundles"][kind]
        path = folder / name
        parts = list(pack.FILES) if kind == "factory" else list(pack.SYSTEM)
        require(
            bundle["file"] == name
            and bundle["write"] == parts
            and bundle["overwrites_userdata"] is (kind == "factory")
            and size(path, 1800 * MIB) == bundle["bytes"]
            and pack.sha(path) == bundle["sha256"],
            "Unapproved package or write policy: " + kind,
        )
        with zipfile.ZipFile(path) as z:
            members = set(parts) | {"parameter"}
            exact_zip(z, [pack.FILES[k] for k in members])
            for part in members:
                check_image(z, pack.FILES[part], part, meta["files"][part])
    if not published:
        require(
            keys.read_file(folder / "SHA256SUMS", 4096) == checksum_list(folder, COLD - {"SHA256SUMS"}),
            "Invalid cold build checksums",
        )
    return meta, pin


def envelope(raw, domain):
    obj = decode(raw)
    require(set(obj) == {"signature", "signed"}, "Unexpected signature envelope")
    sig = base64.b64decode(obj["signature"], validate=True)
    load_pem_public_key(keys.anchor()).verify(sig, domain + ota.canonical(obj["signed"]))
    return obj["signed"]


def channel(raw, *, previous=False):
    body = envelope(raw, ota.CHANNEL_DOMAIN)
    require(
        body["format"] == "escreen.ota.v1"
        and body["model"] == MODEL
        and body["channel"] == "stable"
        and body["layout"] == "emmc-191-r1-1376",
        "Unexpected channel",
    )
    for field in ("issued", "expires", "sequence"):
        require(type(body[field]) is int and 0 < body[field] < 2**53, "Invalid channel counter or time")
    require(0 < body["expires"] - body["issued"] <= 31 * 86400, "Invalid lifetime")
    if not previous:
        require(body["issued"] <= int(time.time()) < body["expires"], "Channel not current")
    return body


def check_payloads(folder, meta, body, raw, offline, usb):
    release = body["release"]
    require(
        release["version"] == meta["version"]
        and set(release["images"]) == set(pack.SYSTEM)
        and all(release[k] == 1 for k in ("boot_guard", "recovery", "backup")),
        "Wrong OTA release",
    )
    for part, name in GZ.items():
        image = release["images"][part]
        path = folder / name
        require(
            size(path, LIMITS[part] + 2 * MIB) == image["bytes"]
            and pack.sha(path) == image["sha256"]
            and image["raw_sha256"] == meta["files"][part],
            "Bad compressed image",
        )
        with gzip.open(path, "rb") as stream:
            h = hashlib.sha256()
            length = 0
            while chunk := stream.read(MIB):
                length += len(chunk)
                require(length <= LIMITS[part], "Oversized payload")
                h.update(chunk)
            require(length == image["raw_bytes"] and h.hexdigest() == image["raw_sha256"], "Bad OTA image")
    if offline:
        with zipfile.ZipFile(folder / OFFLINE) as z:
            exact_zip(z, ["channel.json", "offline.sig", *GZ.values()])
            require(
                z.getinfo("channel.json").file_size == len(raw)
                and z.read("channel.json") == raw
                and z.getinfo("offline.sig").file_size == 64,
                "Mismatched offline authorization",
            )
            load_pem_public_key(keys.anchor()).verify(
                z.read("offline.sig"), desktop.OFFLINE_DOMAIN + hashlib.sha256(raw).digest()
            )
            for part, name in GZ.items():
                image = release["images"][part]
                require(z.getinfo(name).file_size == image["bytes"], "Bad offline length")
                with z.open(name) as src:
                    require(pack.digest(src) == image["sha256"], "Bad offline payload")
    if usb:
        doc = keys.read_file(folder / "boardduet.json", 16384)
        obj = envelope(doc, desktop.USB_DOMAIN)
        require(
            all(obj[k] == body[k] for k in ("model", "layout", "channel", "sequence", "issued", "expires"))
            and obj["format"] == "boardduet.usb.v2"
            and obj["wipe_userdata"] is True
            and obj["usb_verify"] == meta["recovery"]["usb_verify"] == 2
            and obj["version"] == meta["version"]
            and set(obj["images"]) == set(LIMITS),
            "Mismatched USB authorization",
        )
        with zipfile.ZipFile(folder / USB) as z:
            exact_zip(z, ["boardduet.json", *(p + ".img" for p in LIMITS)])
            require(
                z.getinfo("boardduet.json").file_size == len(doc) and z.read("boardduet.json") == doc,
                "Mismatched embedded USB manifest",
            )
            for part, image in obj["images"].items():
                expected = meta["recovery"]["sha256"] if part == "recovery" else meta["files"][part]
                require(image["sha256"] == expected, "Wrong USB image")
                check_image(z, part + ".img", part, expected, image["bytes"])


def verify(folder, *, previous=False):
    """Authenticate the inventory before parsing archives; never follow paths from the list."""
    sums = keys.read_file(folder / SUMS, 4096)
    load_pem_public_key(keys.anchor()).verify(keys.read_file(folder / SIG, 64), sums)
    raw = keys.read_file(folder / "channel.json", 16384)
    body = channel(raw, previous=previous)
    names = {p.name for p in folder.iterdir()}
    expected = {"channel.json"}
    if body["release"] is not None:
        expected.update(PUBLIC, GZ.values())
        if OFFLINE in names:
            expected.add(OFFLINE)
        if USB in names:
            expected.update((USB, "boardduet.json"))
    require(
        names == expected | {SUMS, SIG} and checksum_list(folder, expected) == sums,
        "Missing, changed or unexpected release asset",
    )
    if body["release"] is not None:
        meta, _ = inspect(folder, published=True)
        check_payloads(folder, meta, body, raw, OFFLINE in names, USB in names)
    return body
