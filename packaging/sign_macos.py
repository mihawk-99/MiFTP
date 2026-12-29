#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Rehearse offline, or sign a separate macOS candidate for notarization."""

import argparse
import base64
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import zipfile

from portable import package


def private_command(*args):
    # security takes passwords as arguments. Never print its command line,
    # captured diagnostics or a CalledProcessError containing those values.
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"Could not complete {args[0]} {args[1]}")
    return result.stdout


def secret_file(file, encoded):
    data = base64.b64decode(encoded, validate=True)
    if not data:
        raise ValueError("Empty signing input")
    with file.open("xb") as stream:
        file.chmod(0o600)
        stream.write(data)


@contextmanager
def developer_id(work):
    # A per-job keychain. Do not change the runner's default or search list.
    keys = ("APPLE_CERT_P12_BASE64", "APPLE_CERT_PASSWORD", "APPLE_TEAM_ID",
            "APPLE_NOTARY_P8_BASE64", "APPLE_NOTARY_KEY_ID", "APPLE_NOTARY_ISSUER")
    values = {key: os.environ.pop(key, "") for key in keys}
    if not all(values.values()):
        raise ValueError("Missing Apple publisher inputs")
    team = values["APPLE_TEAM_ID"]
    if not re.fullmatch("[A-Z0-9]{10}", team):
        raise ValueError("Invalid Apple team identifier")
    keychain = work / "signing.keychain-db"
    p12 = work / "identity.p12"
    api_key = work / "notary.p8"
    secret_file(p12, values["APPLE_CERT_P12_BASE64"])
    secret_file(api_key, values["APPLE_NOTARY_P8_BASE64"])
    password = secrets.token_urlsafe(32)
    private_command("security", "create-keychain", "-p", password, keychain)
    try:
        private_command("security", "unlock-keychain", "-p", password, keychain)
        private_command("security", "import", p12, "-P", values["APPLE_CERT_PASSWORD"],
                        "-T", "/usr/bin/codesign", "-k", keychain)
        p12.unlink()
        private_command("security", "set-key-partition-list", "-S", "apple-tool:,apple:,codesign:",
                        "-s", "-k", password, keychain)
        listing = private_command("security", "find-identity", "-v", "-p", "codesigning", keychain)
        identity = select_identity(listing, team)
        yield [identity, "--keychain", keychain, "--timestamp"], team, [
            "--key", api_key, "--key-id", values["APPLE_NOTARY_KEY_ID"], "--issuer", values["APPLE_NOTARY_ISSUER"]]
    finally:
        private_command("security", "delete-keychain", keychain)


def select_identity(listing, team):
    matches = re.findall(r'\b([0-9a-fA-F]{40}) "Developer ID Application: [^"\n]+ \('
                         + re.escape(team) + r'\)"', listing)
    if len(matches) != 1:
        raise ValueError("Expected exactly one valid Developer ID Application identity for the configured team")
    return matches[0]


def sign_code(path, identity, team):
    subprocess.run(["codesign", "--force", "--options", "runtime", "--sign", *identity, path], check=True)
    subprocess.run(["codesign", "--verify", "--strict", path], check=True)
    info = subprocess.run(["codesign", "-d", "--verbose=4", path], check=True,
                          capture_output=True, text=True).stderr
    if not re.search(r"flags=.*\([^)]*runtime", info):
        raise ValueError("Hardened runtime missing")
    if team and (f"TeamIdentifier={team}" not in info.splitlines() or "\nTimestamp=" not in info):
        raise ValueError("Missing secure timestamp or unexpected signing team")


def submission(archive, launcher, stage, payload):
    # The launcher embeds compressed files. Include the same signed Mach-O
    # images as separate entries so Apple's scanner can see every one.
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED) as out:
        out.write(launcher, launcher.name)
        for file in payload:
            out.write(file, "payload/" + file.relative_to(stage).as_posix())
    with zipfile.ZipFile(archive) as check:
        if len(check.namelist()) != 1 + len(payload) or check.testzip():
            raise ValueError("Invalid notarization archive")


def notarize(archive, credentials):
    raw = private_command("xcrun", "notarytool", "submit", archive, *credentials,
                          "--wait", "--timeout", "20m", "--output-format", "json")
    result = json.loads(raw)
    if result.get("status") != "Accepted" or not result.get("id"):
        raise RuntimeError("Apple has not accepted this submission")
    print("Accepted Apple submission", result["id"])


def sign_package(stage, target, arch, work, identity, team=None, credentials=None):
    if bool(team) != bool(credentials) or (identity[0] == "-") != (team is None):
        raise ValueError("Inconsistent signing mode")
    libraries = sorted((stage / "lib").glob("*.dylib"))
    payload = [*libraries, stage / "bin/miftp"]
    if not libraries or any(f.is_symlink() or not f.is_file() for f in payload):
        raise ValueError("Incomplete macOS signing inputs")

    def sign(path):
        subprocess.run(["lipo", path, "-verify_arch", arch], check=True)
        sign_code(path, identity, team)

    for file in payload:
        file.chmod(0o755)
        sign(file)
    package(stage, target, "macos", arch=arch, mac_signer=sign)
    archive = work / "submission.zip"
    submission(archive, target, stage, payload)
    if credentials:
        notarize(archive, credentials)
        for file in [*payload, target]:
            subprocess.run(["codesign", "--verify", "--strict", "--check-notarization", file], check=True)
    else:
        # Check the installed toolchain without submitting any code.
        subprocess.run(["xcrun", "notarytool", "--version"], check=True)
        # Exercise the signed launcher, embedded executable and libraries
        # together. Publisher builds run this after the signing job exits.
        subprocess.run([sys.executable, Path(__file__).with_name("portable_test.py"),
                        "--native", "--secure", target], check=True)
        print(f"PASS macOS {arch} hardened ad-hoc signatures and offline notary ZIP ({len(payload)+1} images)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("--arch", required=True, choices=("arm64", "x86_64"))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--rehearse", action="store_true")
    mode.add_argument("--publisher-output", type=Path)
    opts = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("Requires a macOS signing runner")
    with tempfile.TemporaryDirectory(prefix="miftp-sign-") as folder:
        work = Path(folder)
        stage = work / "stage"
        shutil.copytree(opts.stage, stage, symlinks=True)
        target = work / f"MiFTP-macos-{opts.arch}"
        if opts.rehearse:
            sign_package(stage, target, opts.arch, work, ["-", "--timestamp=none"])
        else:
            with developer_id(work) as (identity, team, credentials):
                sign_package(stage, target, opts.arch, work, identity, team, credentials)
            opts.publisher_output.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, opts.publisher_output / target.name)


if __name__ == "__main__":
    main()
