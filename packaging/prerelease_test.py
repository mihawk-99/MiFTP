#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Exercise the prerelease gates offline, without credentials or a remote."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build_macos
import retry_preview
import sign_macos
from portable import manifest
from prerelease import ASSETS, prepare, publish, pushed, release_files
from smoke_server import serving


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


class RunnerRecovery(unittest.TestCase):
    def setUp(self):
        self.repo = "example/MiFTP"
        self.run = dict(event="push", path=".github/workflows/prerelease.yml", id=23,
                        status="completed", conclusion="failure", run_attempt=1, head_sha="a" * 40,
                        head_repository={"full_name": self.repo})
        self.missed = dict(run_id=23, id=88, status="completed", conclusion="cancelled",
                           runner_id=0, runner_name="", steps=[])
        self.reason = dict(annotation_level="failure",
                           message="The job was not acquired by Runner of type hosted even after multiple attempts")

    def exercise(self, jobs, event=None, current=None, reason=None):
        def read(args):
            if args[-1].endswith("/jobs?per_page=100"):
                return json.dumps([{"jobs": [{"conclusion": "success"}]},
                                   {"jobs": [*jobs, {"conclusion": "skipped"}]}])
            if "/annotations?" in args[-1]:
                return json.dumps([[reason or self.reason]])
            self.assertEqual(args, ["gh", "api", "repos/example/MiFTP/actions/runs/23"])
            return json.dumps(current or self.run)

        with patch.object(retry_preview.subprocess, "check_output", side_effect=read), \
                patch.object(retry_preview.subprocess, "run") as send:
            retry_preview.recover(event or self.run, self.repo)
        return send

    def test_one_unassigned_job_retries_only_its_dependents_and_itself(self):
        self.exercise([self.missed]).assert_called_once_with(
            ["gh", "api", "--method", "POST", "repos/example/MiFTP/actions/jobs/88/rerun"], check=True)

    def test_multiple_unassigned_jobs_reuse_successful_outputs(self):
        self.exercise([self.missed, dict(self.missed, id=89)]).assert_called_once_with(
            ["gh", "api", "--method", "POST", "repos/example/MiFTP/actions/runs/23/rerun-failed-jobs"],
            check=True)

    def test_no_retry_after_any_real_work_or_an_unrelated_cancellation(self):
        for change in [dict(steps=[{"conclusion": "failure"}]), dict(runner_id=5),
                       dict(runner_name="hosted"), dict(run_id=24), dict(status="in_progress")]:
            self.exercise([self.missed, dict(self.missed, **change)]).assert_not_called()
        self.exercise([self.missed], reason=dict(self.reason, message="Cancelled by user")).assert_not_called()
        self.exercise([self.missed], reason=dict(self.reason, annotation_level="notice")).assert_not_called()
        self.exercise([]).assert_not_called()

    def test_ignore_manual_publisher_stale_duplicate_or_foreign_events(self):
        for change in [dict(conclusion="success"), dict(conclusion="cancelled"), dict(event="workflow_dispatch"),
                       dict(head_repository={"full_name": "other/MiFTP"}), dict(path="unrelated.yml"),
                       dict(status="queued"), dict(run_attempt=0), dict(run_attempt=3)]:
            self.exercise([self.missed], event=dict(self.run, **change)).assert_not_called()
        for change in [dict(run_attempt=2), dict(status="queued"), dict(head_sha="b" * 40)]:
            self.exercise([self.missed], current=dict(self.run, **change)).assert_not_called()
        second = dict(self.run, run_attempt=2)
        self.exercise([self.missed], event=second, current=second).assert_called_once()


class SmokeServer(unittest.TestCase):
    def test_shutdown_happens_on_the_polling_thread_and_errors_reach_ci(self):
        server = Mock()
        server.socket.getsockname.return_value = ("127.0.0.1", 2121)
        entered = threading.Event()
        threads = []

        def poll(timeout, blocking):
            threads.append(threading.get_ident())
            entered.set()
            raise OSError("test poll failure")

        server.ioloop.loop.side_effect = poll
        server.close_all.side_effect = lambda: threads.append(threading.get_ident())
        with self.assertRaisesRegex(OSError, "test poll failure"):
            with serving(server) as port:
                self.assertEqual(port, 2121)
                self.assertTrue(entered.wait(3))
        server.close_all.assert_called_once()
        self.assertNotEqual(threads[0], threading.get_ident())
        self.assertEqual(threads[0], threads[1])


class PublisherSigning(unittest.TestCase):
    def test_new_runner_sdk_keeps_the_minimum_macos_version(self):
        for value in ["11.0", "15.0", "15.0.0", "15.1", "26.0", "", "bad"]:
            record = f"cmd LC_BUILD_VERSION\n    sdk 26.0\n  minos {value}\n"
            with patch.object(build_macos, "output", return_value=record):
                if value in ("11.0", "15.0", "15.0.0"):
                    build_macos.check_deployment(Path("miftp"))
                else:
                    with self.assertRaises(ValueError):
                        build_macos.check_deployment(Path("miftp"))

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
