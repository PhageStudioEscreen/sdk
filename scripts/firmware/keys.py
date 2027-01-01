"""Offline custody of the EScreen firmware key. No key generation, network or signing here."""

import argparse
import ctypes
import getpass
import hashlib
import hmac
import os
import re
import resource
import stat
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization as pem
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ANCHOR = Path(__file__).resolve().with_name("escreen-ota.pub")
PIN = "d9e2d253be2bf86b98bfcb4c762a288d519e5122016d1bb84c043bc354ed7ac8"
DEFAULT_KEY = Path.home() / ".config/escreen/firmware-release/firmware-v1.key"


def check(condition, error):
    if not condition:
        raise ValueError(error)


def read_file(path, limit, *, private=False):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(fd)
        check(stat.S_ISREG(st.st_mode) and 0 < st.st_size <= limit, "Invalid file type or length")
        if private:
            check(
                st.st_uid == os.geteuid() and st.st_nlink == 1 and not st.st_mode & 0o077,
                "Private key must be owned by you, unshared and owner-only",
            )
        data = f.read(limit + 1)
        check(len(data) == st.st_size and os.fstat(fd).st_ctime_ns == st.st_ctime_ns, "File changed")
        return data


def anchor():
    raw = read_file(ANCHOR, 256)
    check(hashlib.sha256(raw).hexdigest() == PIN, "Unexpected firmware trust anchor")
    return raw


def public_bytes(key):
    return key.public_key().public_bytes(pem.Encoding.PEM, pem.PublicFormat.SubjectPublicKeyInfo)


def matching(data, public):
    try:
        key = pem.load_pem_private_key(data, password=None)
    except (ValueError, TypeError, UnsupportedAlgorithm):
        raise ValueError("Invalid unencrypted private key") from None
    check(isinstance(key, Ed25519PrivateKey), "Expected an Ed25519 firmware key")
    check(public_bytes(key) == public, "Key does not match the firmware trust anchor")
    return key


def key_data(key):
    return key.private_bytes(pem.Encoding.PEM, pem.PrivateFormat.PKCS8, pem.NoEncryption())


def private_key(path, public):
    return matching(read_file(path, 4096, private=True), public)


def outside_checkout(path):
    parent = path.parent.resolve(strict=True)
    check(
        not any(os.path.lexists(p / ".git") for p in (parent, *parent.parents)),
        "Keep keys and backups outside Git checkouts",
    )
    check(not parent.is_relative_to(ANCHOR.parent), "Keep keys outside the signing tools")
    return parent


def private_home(path):
    parent = outside_checkout(path)
    st = parent.stat()
    check(
        parent == path.parent.absolute() and st.st_uid == os.geteuid() and not st.st_mode & 0o077,
        "Use a private signing directory (0700) without symlinks",
    )
    return parent


def official_key(path):
    private_home(path)
    return private_key(path, anchor())


def sync_dir(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def install_new(staged, dest):
    # Same-filesystem atomic, no-clobber commit for files and directories.
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    if rename(-100, os.fsencode(staged), -100, os.fsencode(dest), 1):  # RENAME_NOREPLACE
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
    sync_dir(dest.parent)


def write_new(path, data):
    # Never follow or replace an existing file, even on removable filesystems.
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400), "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    sync_dir(path.parent)


def password(prompt):
    # No command-line, environment, pipe, or getpass echo fallback.
    with open("/dev/tty", "w") as tty, warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        value = getpass.getpass(prompt, stream=tty)
    check(
        value and len(value.encode()) <= 512 and not any(c in value for c in "\x00\n\r"), "Invalid passphrase"
    )
    return value.encode("utf-8")


def pkcs8(data, secret, *, encrypt):
    # OpenSSL reads the key on stdin and the passphrase on a separate pipe.
    check(0 < len(secret) <= 512 and not re.search(rb"[\x00\r\n]", secret), "Invalid passphrase")
    r, w = os.pipe()
    with os.fdopen(r, "rb"):
        with os.fdopen(w, "wb") as writer:
            writer.write(secret + b"\n")
        args = ["/usr/bin/openssl", "pkcs8"]
        if encrypt:
            args += ["-topk8", "-scrypt", "-scrypt_p", "8", "-v2", "aes-256-cbc", "-passout"]
        else:
            args += ["-passin"]
        proc = subprocess.run(
            [*args, f"fd:{r}"],
            check=False,
            input=data,
            pass_fds=(r,),
            timeout=30,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    check(proc.returncode == 0 and proc.stdout, "Cannot process backup: wrong passphrase or damaged file")
    return proc.stdout


def decrypt(data, secret):
    check(
        re.fullmatch(
            rb"-----BEGIN ENCRYPTED PRIVATE KEY-----\n[A-Za-z0-9+/=\n]+\n"
            rb"-----END ENCRYPTED PRIVATE KEY-----\n",
            data,
        ),
        "Not an encrypted PKCS#8 backup",
    )
    return matching(pkcs8(data, secret, encrypt=False), anchor())


def backup(key_path, dest):
    outside_checkout(dest)
    check(not os.path.lexists(dest), "Backup destination already exists")
    key = official_key(key_path)
    secret = password("新备份口令（至少 12 个字符）：")
    check(len(secret.decode()) >= 12, "Use a longer backup passphrase")
    check(hmac.compare_digest(secret, password("再次输入备份口令：")), "Passphrases differ")
    encrypted = pkcs8(key_data(key), secret, encrypt=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        staged = Path(tmp) / "encrypted"
        write_new(staged, encrypted)
        decrypt(read_file(staged, 4096), secret)
        install_new(staged, dest)
    saved = read_file(dest, 4096)
    check(saved == encrypted, "Backup readback differs")
    decrypt(saved, secret)
    return key_path.stat().st_dev != dest.stat().st_dev


def recover(path, dest=None):
    if dest is not None:
        private_home(dest)
        check(not os.path.lexists(dest), "Key destination already exists")
    key = decrypt(read_file(path, 4096), password("备份口令："))
    if dest is not None:
        # An interrupted write must not leave a partial key at the live name.
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            staged = Path(tmp) / "restored"
            write_new(staged, key_data(key))
            official_key(staged)
            install_new(staged, dest)
        official_key(dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="op", required=True)
    for op in ("check", "backup", "verify", "restore"):
        child = sub.add_parser(op)
        if op != "check":
            child.add_argument("file", type=Path, help="Encrypted PKCS#8 file")
        if op != "verify":
            child.add_argument("--key", type=Path, default=DEFAULT_KEY)
    args = parser.parse_args()
    if args.op == "check":
        official_key(args.key)
    elif args.op == "backup":
        if not backup(args.key, args.file):
            print("注意：备份和私钥在同一文件系统，不能防止磁盘丢失。", file=sys.stderr)
    elif args.op == "restore":
        recover(args.file, args.key)
    else:
        recover(args.file)
    print(f"{args.op} OK · Ed25519 · 公钥文件 SHA-256: {PIN}")


if __name__ == "__main__":
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        main()
    except (ValueError, OSError, EOFError, getpass.GetPassWarning, subprocess.SubprocessError) as exc:
        sys.exit(f"固件密钥操作失败：{exc}")
