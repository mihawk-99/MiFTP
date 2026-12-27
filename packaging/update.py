#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Check a signed MiFTP AppImage release. Apply it only on explicit request."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import ssl
import stat
import subprocess
import tempfile
import time
from urllib.parse import urlsplit

NAMESPACE = "miftp-appimage-v1"
MAX_BYTES = 512 * 1024 * 1024


@contextmanager
def source_file(source, name):
    """Only use fixed filenames on the specified origin. Refuse redirects."""
    url = urlsplit(source)
    if not url.scheme:
        fd = os.open(Path(source) / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as file:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Expected a regular release file")
            yield file
        return
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.query or url.fragment):
        raise ValueError("Specify a local release folder or a plain HTTPS directory URL")
    connection = http.client.HTTPSConnection(url.hostname, url.port, timeout=30,
                                             context=ssl.create_default_context())
    try:
        connection.request("GET", url.path.rstrip("/") + "/" + name)
        with connection.getresponse() as response:
            if response.status != 200:
                raise ValueError(f"HTTP {response.status} for {name}")
            yield response
    finally:
        connection.close()


def fetch(source, name, limit):
    with source_file(source, name) as file:
        data = file.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError(f"Unexpected size of {name}")
    return data


def verify(source, key):
    # Construct one allowed signer from the separately provisioned public key.
    # No signature, key or policy supplied by a release server can add signers.
    info = key.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_size > 4096 or info.st_mode & 0o022
            or info.st_uid not in (0, os.getuid())):
        raise ValueError("The public key must be a protected local file")
    lines = key.read_text().strip().splitlines()
    if len(lines) != 1 or not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+( .*)?", lines[0]):
        raise ValueError("Expected one trusted OpenSSH Ed25519 public key")
    data = fetch(source, "update.json", 1024 * 1024)
    with tempfile.TemporaryDirectory(prefix="miftp-signature-") as directory:
        signers = Path(directory) / "signers"
        signature = Path(directory) / "update.json.sig"
        signers.write_text("release " + lines[0] + "\n")
        signature.write_bytes(fetch(source, signature.name, 4096))
        result = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", signers, "-I", "release",
                                 "-n", NAMESPACE, "-s", signature],
                                input=data, capture_output=True, timeout=15)
        if result.returncode:
            raise ValueError("Release signature verification failed")
    return json.loads(data)


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{1,9}\.\d{1,9}\.\d{1,9}", value, re.ASCII):
        raise ValueError("Invalid release version")
    return tuple(map(int, value.split(".")))


def validate(meta, installed):
    if (not isinstance(meta, dict) or meta.get("app") != "io.github.mihawk99.MiFTP"
            or meta.get("platform") != "linux-x86_64"):
        raise ValueError("Incorrect application or platform")
    if type(meta.get("expires")) is not int or meta["expires"] <= time.time():
        raise ValueError("Release metadata has expired")
    if (type(meta.get("size")) is not int or not 0 < meta["size"] <= MAX_BYTES
            or not isinstance(meta.get("sha256"), str)
            or not re.fullmatch("[0-9a-f]{64}", meta["sha256"])):
        raise ValueError("Invalid artifact size or digest")
    target = version(meta.get("version"))
    if installed == meta["sha256"]:
        return False
    predecessors = meta.get("upgrades")
    if not isinstance(predecessors, dict) or installed not in predecessors:
        raise ValueError("Installed AppImage is not a signed upgrade source")
    if target <= version(predecessors[installed]):
        raise ValueError("Refusing a rollback or same-version replacement")
    return True


def check_header(file):
    header = file.read(20)
    if (header[:6] != b"\x7fELF\x02\x01" or header[8:11] != b"AI\x02"
            or header[18:20] != b"\x3e\x00"):
        raise ValueError("Expected an x86-64 type 2 AppImage")
    file.seek(0)


def download(source, meta, staged, mode):
    name = f"MiFTP-{meta['version']}-x86_64.AppImage"
    with source_file(source, name) as data, staged.open("x+b") as file:
        digest = hashlib.sha256()
        left = meta["size"]
        while left:
            chunk = data.read(min(left, 1024 * 1024))
            if not chunk:
                raise ValueError("Incomplete AppImage")
            left -= len(chunk)
            file.write(chunk)
            digest.update(chunk)
        if data.read(1) or digest.hexdigest() != meta["sha256"]:
            raise ValueError("AppImage size or digest mismatch")
        file.seek(0)
        check_header(file)
        os.fchmod(file.fileno(), mode)
        os.fsync(file.fileno())


def update(target, source, key, apply):
    directory = target.parent.stat()
    if directory.st_uid != os.getuid() or directory.st_mode & 0o022:
        raise ValueError("Keep the AppImage in a private, user-owned directory")
    meta = verify(source, key)
    fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as original:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        old = os.fstat(fd)
        if (not stat.S_ISREG(old.st_mode) or old.st_uid != os.getuid() or old.st_nlink != 1
                or old.st_mode & 0o022 or old.st_size > MAX_BYTES):
            raise ValueError("Expected one user-owned, unshared AppImage")
        check_header(original)
        installed = hashlib.file_digest(original, "sha256").hexdigest()
        if not validate(meta, installed):
            print("Already at the signed release")
            return
        print(f"Verified release {meta['version']} for {target}")
        if not apply:
            print("Run again with --apply to download and replace this AppImage")
            return
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".miftp-update-") as temp:
            staged = Path(temp) / "new"
            download(source, meta, staged, (old.st_mode & 0o755) | 0o500)
            validate(meta, installed)
            current = target.lstat()
            if (not os.path.samestat(old, current) or current.st_ctime_ns != old.st_ctime_ns
                    or current.st_size != old.st_size):
                raise ValueError("Installed AppImage changed while downloading")
            os.replace(staged, target)
            print("Replaced the AppImage. Restart MiFTP to use the new version.")
            parent = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("appimage", type=Path)
    parser.add_argument("--source", required=True, help="Local directory or HTTPS directory URL")
    parser.add_argument("--public-key", required=True, type=Path,
                        help="Independently trusted OpenSSH Ed25519 release public key")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        update(args.appimage, args.source, args.public_key, args.apply)
    except (OSError, ValueError, subprocess.SubprocessError, http.client.HTTPException) as exc:
        parser.exit(1, f"Update error: {exc}\n")
