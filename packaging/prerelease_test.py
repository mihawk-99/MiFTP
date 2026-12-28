#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Exercise the prerelease gates offline, without credentials or a remote."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import sign_macos
from portable import manifest
from prerelease import ASSETS, prepare, publish, pushed, release_files


class Prerelease(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.head = "a" * 40
        self.other = "b" * 40

    def packages(self):
        # Synthetic headers exercise the format checks only. No program is
        # executed and the publish tests replace all gh subprocesses.
        for name, kind in ASSETS.items():
            header = bytearray(256)
            if kind.startswith("elf"):
                header[:6] = b"\x7fELF\2\1"
                header[16] = 3
                header[18] = 183 if kind.endswith("arm64") else 62
                if name.endswith("AppImage"):
                    header[8:11] = b"AI\2"
            elif kind.startswith("macos"):
                header[:4] = b"\xcf\xfa\xed\xfe"
                header[4] = 12 if kind.endswith("arm64") else 7
                header[7] = 1
                header[12] = 2
            else:
                header[:2] = b"MZ"
                header[60] = 64
                header[64:70] = b"PE\0\0\x64" + (b"\xaa" if kind == "windows-arm64" else b"\x86")
                header[86] = 2
                header[88:90] = b"\x0b\x02"
            with (self.root / name).open("wb") as f:
                f.write(header)
                f.truncate(1_000_000)

    def test_range_includes_intermediate_commits(self):
        with patch("prerelease.subprocess.run", return_value=subprocess.CompletedProcess([], 0)), \
                patch("prerelease.command", return_value=self.other + "\n" + self.head) as git:
            before = "c" * 40
            self.assertEqual(pushed({"before": before}, self.head), [self.other, self.head])
            git.assert_called_once_with("git", "rev-list", "--reverse", "--topo-order", self.head, "^" + before)

    def test_new_branch_excludes_parent_history_and_duplicate_head(self):
        event = {"before": "0" * 40, "commits": [{"id": "c" * 40, "distinct": False},
                                               {"id": self.other}, {"id": self.head}]}
        self.assertEqual(pushed(event, self.head), [self.other, self.head])
        self.assertEqual(pushed({"deleted": True}, self.head), [])
        self.assertEqual(pushed({}, self.head), [self.head])
        self.assertEqual(pushed({"inputs": {"revision": self.other}}, self.head), [self.other])

    def test_rebuild_keeps_current_tooling_and_trusts_only_the_container_checkout(self):
        def git(*args):
            return subprocess.check_output(["git", "-c", "safe.directory=" + self.root.as_posix(),
                                            "-c", "user.name=Fixture", "-c",
                                            "user.email=fixture@example.invalid", *args],
                                           cwd=self.root, text=True).strip()

        git("init", "-q")
        for directory in ("src", "native", "tests", "assets", "packaging"):
            (self.root / directory).mkdir()
            (self.root / directory / "file").write_text("source")
        for path in ("package.blood", "package.lock", "LICENSE"):
            (self.root / path).write_text("source")
        git("add", ".")
        git("commit", "-qm", "fixture")
        source = git("rev-parse", "HEAD")
        (self.root / "packaging/file").write_text("current")
        (self.root / "src/file").write_text("current")
        git("commit", "-qam", "fixture update")
        head = git("rev-parse", "HEAD")
        previous = Path.cwd()
        try:
            os.chdir(self.root)
            with patch.dict(os.environ, GITHUB_ACTIONS="true", GITHUB_WORKSPACE=str(self.root),
                            GIT_TEST_ASSUME_DIFFERENT_OWNER="1", GIT_CONFIG_GLOBAL=os.devnull):
                with self.assertRaises(subprocess.CalledProcessError):
                    subprocess.check_output(["git", "rev-parse", "HEAD"], stderr=subprocess.DEVNULL)
                prepare(source, head)
                self.assertEqual((self.root / "src/file").read_text(), "source")
                self.assertEqual((self.root / "packaging/file").read_text(), "current")
                with self.assertRaises(ValueError):
                    prepare(source, self.other)
        finally:
            os.chdir(previous)

    def test_reject_malformed_input_and_unsafe_bundle_names(self):
        with self.assertRaises(ValueError):
            pushed({"before": "--all"}, self.head)
        source = self.root / "source"
        source.touch()
        for key in ["../outside", "bin/other\\file", "lib//library", "/tmp/absolute", "bin/name."]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                manifest(self.root, {key: source})
        with self.assertRaises(ValueError):
            manifest(self.root, {"bin/Name": source, "bin/NAME": source})

    def test_require_exact_assets_correct_format_and_architecture(self):
        self.packages()
        self.assertEqual(len(release_files(self.root)), 8)
        for name, replacement in [
                ("MiFTP-linux-x86_64", "MiFTP-linux-arm64"),
                ("MiFTP-linux-arm64", "MiFTP-linux-arm64.AppImage"),
                ("MiFTP-macos-arm64", "MiFTP-macos-x86_64"),
                ("MiFTP-windows-arm64.exe", "MiFTP-windows-x86_64.exe"),
                ("MiFTP-windows-x86_64.exe", "MiFTP-linux-x86_64")]:
            with self.subTest(name=name):
                (self.root / name).write_bytes((self.root / replacement).read_bytes())
                with self.assertRaises(ValueError):
                    release_files(self.root)
                self.packages()
        (self.root / "unexpected").touch()
        with self.assertRaises(ValueError):
            release_files(self.root)
        (self.root / "unexpected").unlink()
        (self.root / "MiFTP-linux-arm64").unlink()
        with self.assertRaises(ValueError):
            release_files(self.root)

    def simulate(self, existing=None, corrupt=False):
        state = {"targetCommitish": self.head, "isDraft": True, "isPrerelease": True, "url": "test"}
        if existing:
            state.update(existing)

        def run(args, **kwargs):
            self.assertEqual(args[:2], ["gh", "release"])
            self.steps.append(args[2])
            if args[2] == "view":
                return subprocess.CompletedProcess(args, 0 if existing else 1, json.dumps(state))
            if args[2] in ("create", "upload"):
                if args[2] == "create":
                    self.assertIn("--draft", args)
                    self.assertIn("--prerelease", args)
                state["assets"] = [{"name": path.name, "size": path.stat().st_size}
                                   for path in args if isinstance(path, Path)]
                if corrupt:
                    state["assets"][0]["digest"] = "sha256:" + "0" * 64
            elif args[2] == "edit":
                self.assertIn("--latest=false", args)
                self.assertIn("--prerelease", args)
                state["isDraft"] = False
            else:
                self.fail("Unexpected release operation")
            return subprocess.CompletedProcess(args, 0)

        self.steps = []
        with patch.dict(os.environ, GITHUB_REPOSITORY="local/test"), \
                patch("prerelease.subprocess.run", side_effect=run), \
                patch("prerelease.command", side_effect=lambda *_: json.dumps(state)), patch("builtins.print"):
            publish(self.head, self.root)

    def test_draft_upload_verification_and_retry(self):
        self.packages()
        self.simulate()
        self.assertEqual(self.steps, ["view", "create", "edit"])
        self.simulate({"isDraft": True})
        self.assertEqual(self.steps, ["view", "upload", "edit"])
        self.simulate({"isDraft": False})
        self.assertEqual(self.steps, ["view"])
        with self.assertRaises(ValueError):
            self.simulate({"targetCommitish": self.other})
        self.assertEqual(self.steps, ["view"])
        with self.assertRaises(ValueError):
            self.simulate(corrupt=True)
        self.assertEqual(self.steps, ["view", "create"])


class PublisherSigning(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.stage = self.root / "stage"
        self.target = self.root / "MiFTP-macos-arm64"
        self.team = "AB12345678"
        self.hash = "A" * 40
        for name in ("bin/miftp", "lib/example.dylib"):
            path = self.stage / name
            path.parent.mkdir(parents=True)
            path.write_bytes(b"unsigned")

    def test_rehearsal_signs_every_image_before_archiving_without_credentials(self):
        order = []

        def sign(path, identity, team):
            self.assertFalse(team)
            self.assertEqual(identity, ["-", "--timestamp=none"])
            order.append(path.name)
            path.write_bytes(b"rehearsal")

        def package(stage, target, system, arch, mac_signer):
            self.assertEqual(order, ["example.dylib", "miftp"])
            mac_signer(target)

        with patch.object(sign_macos, "package", package), patch.object(sign_macos, "sign_code", sign), \
             patch.object(sign_macos, "private_command", side_effect=AssertionError("contacted a service")), \
             patch.object(subprocess, "run") as commands:
            sign_macos.sign_package(self.stage, self.target, "arm64", self.root, ["-", "--timestamp=none"])
            for call in commands.call_args_list:
                self.assertNotIn("submit", call.args[0])
        with ZipFile(self.root / "submission.zip") as archive:
            self.assertEqual(set(archive.namelist()), {self.target.name, "payload/bin/miftp", "payload/lib/example.dylib"})
            for item in archive.namelist():
                self.assertEqual(archive.read(item), b"rehearsal")

    def test_publisher_requires_one_specific_application_identity(self):
        line = f'1) {self.hash} "Developer ID Application: Example ({self.team})"'
        self.assertEqual(sign_macos.select_identity(line, self.team), self.hash)
        for wrong in ["", line.replace(self.team, "ZZ12345678"), line.replace("Application", "Installer"),
                      line + "\n" + line]:
            with self.assertRaises(ValueError):
                sign_macos.select_identity(wrong, self.team)
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(ValueError):
            with sign_macos.developer_id(self.root):
                self.fail("No credentials should never open a keychain")
        with self.assertRaises(ValueError):
            sign_macos.sign_package(self.stage, self.target, "arm64", self.root, ["-"], self.team, ["--key", "test"])

    def test_keychain_cleanup_even_when_signing_fails(self):
        env = dict(APPLE_CERT_P12_BASE64="QQ==", APPLE_CERT_PASSWORD="test", APPLE_TEAM_ID=self.team,
                   APPLE_NOTARY_P8_BASE64="QQ==", APPLE_NOTARY_KEY_ID="B", APPLE_NOTARY_ISSUER="C")
        line = f'1) {self.hash} "Developer ID Application: Example ({self.team})"'
        with patch.dict(os.environ, env, clear=True), patch.object(sign_macos, "private_command", return_value=line) as run:
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                with sign_macos.developer_id(self.root) as (identity, team, credentials):
                    self.assertEqual(identity[0], self.hash)
                    self.assertIn("--timestamp", identity)
                    self.assertEqual(team, self.team)
                    self.assertNotIn("APPLE_CERT_PASSWORD", os.environ)
                    self.assertNotIn("APPLE_NOTARY_P8_BASE64", os.environ)
                    self.assertIn("--issuer", credentials)
                    raise RuntimeError("interrupted")
            self.assertEqual(run.call_args.args[:2], ("security", "delete-keychain"))

    def test_notarization_requires_final_acceptance(self):
        for response in ["{}", '{"status":"Accepted"}', '{"status":"Invalid","id":"test"}',
                         '{"status":"In Progress","id":"test"}', "not JSON"]:
            with patch.object(sign_macos, "private_command", return_value=response), \
                 self.assertRaises((ValueError, RuntimeError)):
                sign_macos.notarize("archive.zip", ["--key", "test"])
        with patch.object(sign_macos, "private_command", return_value='{"status":"Accepted","id":"test"}') as run, \
                patch("builtins.print"):
            sign_macos.notarize("archive.zip", ["--key", "test"])
            self.assertIn("--wait", run.call_args.args)
            self.assertIn("--timeout", run.call_args.args)


if __name__ == "__main__":
    unittest.main()
