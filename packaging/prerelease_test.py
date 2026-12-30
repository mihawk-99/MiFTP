#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Exercise the prerelease gates offline, without credentials or a remote."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build_macos
import check_targets
import preview_source
import retry_preview
import sign_macos
from portable import manifest
from portable_test import check_clean
from prerelease import ASSETS, download_links, prepare, preview_name, publish, publish_build, pushed, release_files, revisions
from smoke_server import serving


class Prerelease(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.head = "a" * 40
        self.other = "b" * 40

    def test_historical_build_uses_only_its_declared_desktop_adapters(self):
        old = 'common: Link { c_sources: ["native/platform.c"] }'
        self.assertEqual(check_targets.native_adapters(old), check_targets.BASE_ADAPTERS)
        new = old + ' ["native/clipboard.c", "native/announce.c"]'
        self.assertEqual(set(check_targets.native_adapters(new)),
                         {*check_targets.BASE_ADAPTERS, "clipboard", "announce"})
        for bad in [old + ' "miftp_screen_*"', old + ' "native/announce.c"', old + ' "native/clipboard.c"']:
            with self.assertRaises(ValueError):
                check_targets.native_adapters(bad)

    def test_sftp_attribute_layout_follows_the_handle_binding(self):
        fields = "i32, i64, i32, i32, i32, i32, i32"
        ir = f"""
%WindowsAttrs = type {{ {fields} }}
%Other = type {{ i64 }}
define void @probe() {{
  %out = alloca %WindowsAttrs, align 8
  %wrong = alloca %Other, align 8
  %status = call i32 @libssh2_sftp_fstat_ex(i64 %h, ptr noalias %out, i32 %op)
  %status2 = call i32 @libssh2_sftp_stat_ex(i64 %s, ptr %p, i32 4, i32 1, ptr noalias %wrong)
}}
"""
        self.assertEqual(dict(check_targets.sftp_layouts(ir.encode())), {"fstat_ex": fields, "stat_ex": "i64"})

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

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("cc"), "Needs Linux cc and zlib")
    def test_parallel_launcher_checks_every_chunk_and_cleans_private_files(self):
        self.check_launcher(False)

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("cc") and shutil.which("zstd"),
                         "Needs Linux cc and Zstandard")
    def test_linux_launcher_checks_each_frame_and_handles_partial_writes(self):
        self.check_launcher(True)

    def check_launcher(self, zstd):
        # Exercise the real launcher, including the empty entry, multiple
        # windows and a short final block. A fake child reports if it ran.
        tmp = self.root / "tmp"
        tmp.mkdir()
        child = self.root / "client"
        child.write_text("#!/bin/sh\nset -eu\n"
                         'cd "$(dirname "$0")/.."\n'
                         'test "$(wc -c < lib/empty)" = 0\n'
                         'cmp lib/a "$1"\ncmp lib/b "$1"\ncmp lib/c "$1"\nprintf launched\n')
        empty = self.root / "empty"
        empty.touch()
        source = self.root / "library"
        source.write_bytes(bytes(range(251)) * 50001)
        files = {"bin/miftp": child, "lib/empty": empty, **{f"lib/{c}": source for c in "abc"}}
        if zstd:
            # Exercise several descriptor groups as well as partial writes.
            files.update({f"lib/blank-{i}": empty for i in range(29)})
        manifest(self.root, files, zstd=zstd)
        payload = self.root / "payload.bin"
        (self.root / "payload.S").write_text('.section .rodata\n.globl miftp_payload\nmiftp_payload:\n'
                                             '.incbin "payload.bin"\n.section .note.GNU-stack,"",@progbits\n')
        launcher = Path(__file__).with_name("portable.c").resolve()
        # Simulate thread creation failure and a memory limit smaller than
        # a whole group, but sufficient for a single library.
        (self.root / "limits.c").write_text(
            "#include <errno.h>\n#include <stdlib.h>\n#include <pthread.h>\n"
            "int __wrap_pthread_create(pthread_t *t, const pthread_attr_t *a, void *(*f)(void *), void *v) "
            "{ (void)t; (void)a; (void)f; (void)v; return EAGAIN; }\n"
            "void *__real_malloc(size_t);\n"
            "void *__wrap_malloc(size_t n) { return n > (14u << 20) ? NULL : __real_malloc(n); }\n")
        binary = self.root / "start"
        library = ["-DMIFTP_ZSTD", "-lzstd"] if zstd else ["-lz"]
        if zstd:
            # Force a smaller worker set, EINTR, a partial write and
            # an out-of-space failure. Only successful builds may launch.
            limits = self.root / "limits.c"
            limits.write_text(limits.read_text().replace("14u << 20", "2u << 20"))
            (self.root / "writes.c").write_text(
                "#include <errno.h>\n#include <sys/types.h>\n"
                "ssize_t __real_pwrite(int, const void *, size_t, off_t);\n"
                "ssize_t __wrap_pwrite(int fd, const void *p, size_t n, off_t off) {\n"
                "#ifdef NO_SPACE\nerrno = ENOSPC; return -1;\n#else\n"
                "static _Thread_local int first = 1;\n"
                "if (first) { first = 0; errno = EINTR; return -1; }\n"
                "return __real_pwrite(fd, p, n > 7777 ? 7777 : n, off);\n#endif\n}\n")

        def build(*extra):
            subprocess.run(["cc", "-std=c11", "-Os", "-pthread", "-I.", launcher, "payload.S",
                            *extra, *library, "-o", binary], cwd=self.root, check=True)
            result = subprocess.run([binary, source], cwd=self.root, capture_output=True, timeout=30,
                                    env=dict(PATH=os.defpath, TMPDIR=str(tmp)))
            self.assertEqual(list(tmp.iterdir()), [], result)
            return result

        for options in ([], ["limits.c", "-Wl,--wrap=pthread_create", "-Wl,--wrap=malloc"]):
            result = build(*options)
            self.assertEqual(result.returncode, 0, result)
            self.assertEqual(result.stdout, b"launched")
        if zstd:
            result = build("writes.c", "-Wl,--wrap=pwrite")
            self.assertEqual(result.stdout, b"launched", result)
            self.assertEqual(result.returncode, 0, result)
            result = build("writes.c", "-Wl,--wrap=pwrite", "-DNO_SPACE")
            self.assertNotEqual(result.returncode, 0, result)
            self.assertFalse(result.stdout)
            self.assertIn(b"Could not unpack", result.stderr)
        # Corrupt the final stream after the launcher has unpacked earlier
        # groups. It must refuse to launch and remove all prior output.
        data = bytearray(payload.read_bytes())
        data[-1] ^= 1
        payload.write_bytes(data)
        result = build()
        self.assertNotEqual(result.returncode, 0, result)
        self.assertFalse(result.stdout)
        self.assertIn(b"Could not unpack", result.stderr)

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

    def test_preview_order_uses_source_time_and_history_even_with_identical_seconds(self):
        def name(sha, epoch, depth):
            with patch("prerelease.command", side_effect=['    version: "1.0.0"', str(epoch), str(depth)]):
                return preview_name(sha)

        earlier, _ = name(self.other, 1798487366, 484)
        later, title = name(self.head, 1798489143, 485)
        simultaneous, _ = name("0" * 40, 1798489143, 486)
        self.assertLess(earlier, later)
        self.assertLess(later, simultaneous)
        self.assertTrue(later.startswith("v1.0.0-preview.20261228201903.485.g"))
        self.assertIn("2026-12-28 20:19 UTC", title)
        self.assertIn(self.head[:12], title)
        notes = download_links("example/MiFTP", later, self.head)
        base = f"https://github.com/example/MiFTP/releases/download/{later}/"
        self.assertEqual(notes.count(base), len(ASSETS) + 1)
        for asset in [*ASSETS, "SHA256SUMS"]:
            self.assertIn(f"({base}{asset})", notes)

    def simulate(self, existing=None, corrupt=None, interrupt=None, legacy=False, rebuilt=False):
        state = {"targetCommitish": self.head, "isDraft": True, "isPrerelease": True, "url": "test"}
        present = existing is not None
        files = []
        tag = "preview-" + self.head if legacy else "v1.0.0-preview.1.2.g" + self.head
        if existing:
            state.update(existing)

        def run(args, **kwargs):
            nonlocal present
            self.assertEqual(args[:2], ["gh", "release"])
            self.steps.append(args[2])
            if args[2] == "view":
                if interrupt == "late" and self.steps[-2:] in (["create", "view"], ["edit", "view"]):
                    return subprocess.CompletedProcess(args, 1, "", "release not found\n")
                if interrupt == "denied":
                    return subprocess.CompletedProcess(args, 1, "", "HTTP 403: denied")
                if interrupt == "unavailable":
                    return subprocess.CompletedProcess(args, 1, "", "HTTP 503")
                if not present or args[3] != tag:
                    return subprocess.CompletedProcess(args, 1, "", "release not found\n")
                return subprocess.CompletedProcess(args, 0, json.dumps(state))
            self.assertEqual(args[3], tag)
            if args[2] in ("create", "upload"):
                if args[2] == "create":
                    self.assertIn("--draft", args)
                    self.assertIn("--prerelease", args)
                    self.assertFalse(present)
                    target = args[args.index("--target") + 1]
                    self.assertEqual(target, self.other if rebuilt else self.head)
                    if rebuilt:
                        self.assertIn("rebuilt", args[args.index("--title") + 1])
                        notes = args[args.index("--notes") + 1]
                        self.assertIn("/commit/" + self.other, notes)
                        self.assertIn("/archive/" + self.head + ".zip", notes)
                        state["body"] = notes
                    state["targetCommitish"] = target
                    present = True
                self.assertTrue(state["isDraft"])
                files[:] = [path for path in args if isinstance(path, Path)]
                state["assets"] = [{"name": path.name, "size": path.stat().st_size} for path in files]
                if corrupt == "digest":
                    state["assets"][0]["digest"] = "sha256:" + "0" * 64
            elif args[2] == "download":
                self.assertTrue(state["isDraft"])
                directory = args[args.index("--dir") + 1]
                for path in files:
                    if corrupt != "missing" or path != files[0]:
                        shutil.copyfile(path, directory / path.name)
                if corrupt in ("binary", "checksums"):
                    victim = files[-1] if corrupt == "checksums" else files[0]
                    (directory / victim.name).write_bytes(b"changed")
            elif args[2] == "edit":
                self.assertIn("--latest=false", args)
                self.assertIn("--prerelease", args)
                state["isDraft"] = False
            else:
                self.fail("Unexpected release operation")
            if interrupt == "timeout" and args[2] == "create":
                raise subprocess.TimeoutExpired(args, 120)
            if interrupt == args[2] and self.steps.count(args[2]) == 1:
                return subprocess.CompletedProcess(args, 1, "", "connection reset by peer")
            return subprocess.CompletedProcess(args, 0)

        self.steps = []
        with patch.dict(os.environ, GITHUB_REPOSITORY="local/test", GITHUB_STEP_SUMMARY=""), \
                patch("prerelease.subprocess.run", side_effect=run), \
                patch("prerelease.release_target", return_value=self.other), \
                patch("prerelease.preview_name", return_value=("v1.0.0-preview.1.2.g" + self.head, "preview")), \
                patch("prerelease.time.sleep"), patch("builtins.print"):
            if rebuilt:
                publish(self.head, self.root, self.other, self.other)
            else:
                publish(self.head, self.root)

    def test_rebuilt_preview_still_verifies_every_download_and_reconciles_drafts(self):
        self.packages()
        self.simulate(rebuilt=True, interrupt="timeout")
        self.assertEqual(self.steps.count("create"), 1)
        self.assertEqual(self.steps[-3:], ["download", "edit", "view"])
        with self.assertRaises(ValueError):
            self.simulate(rebuilt=True, corrupt="binary")
        self.assertNotIn("edit", self.steps)

    def test_draft_upload_verification_and_retry(self):
        self.packages()
        self.simulate()
        self.assertEqual(self.steps, ["view", "view", "create", "view", "download", "edit", "view"])
        self.simulate({"isDraft": True})
        self.assertEqual(self.steps, ["view", "upload", "view", "download", "edit", "view"])
        self.simulate({"isDraft": False})
        self.assertEqual(self.steps, ["view"])
        self.simulate({"isDraft": False}, legacy=True)
        self.assertEqual(self.steps, ["view", "view"])
        self.simulate({"isDraft": True}, legacy=True)
        self.assertEqual(self.steps, ["view", "view", "upload", "view", "download", "edit", "view"])
        with self.assertRaises(ValueError):
            self.simulate({"targetCommitish": self.other})
        self.assertEqual(self.steps, ["view"])
        for fault in ("digest", "binary", "checksums", "missing"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                self.simulate(corrupt=fault)
            self.assertNotIn("edit", self.steps)

    def test_reconcile_lost_responses_without_publishing_twice(self):
        self.packages()
        for step in ("create", "download", "edit", "timeout", "late"):
            with self.subTest(step=step):
                self.simulate(interrupt=step)
                self.assertEqual(self.steps.count("create"), 1)
                self.assertEqual(self.steps.count("edit"), 1)
                self.assertEqual(self.steps.count("upload"), int(step in ("create", "download", "timeout")))
        for cause, attempts in [("denied", 1), ("unavailable", 3)]:
            with self.assertRaises(RuntimeError):
                self.simulate(interrupt=cause)
            self.assertEqual(self.steps, ["view"] * attempts)


class BuildIdentity(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c",
                                        "user.email=build@example.invalid", *args], text=True).strip()

    def commit(self, path, content="new"):
        Path(path).write_text(content)
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(temp.name)
        self.git("init", "-q", "-b", "main")
        for directory in ("src", "native", "tests", "assets", "packaging", ".github/workflows"):
            Path(directory).mkdir(parents=True)
            (Path(directory) / "file").write_text("original")
        for path in ("package.blood", "package.lock", "LICENSE"):
            Path(path).write_text("original")
        self.source = self.commit("README.md", "original")
        self.builder = self.commit(".github/workflows/file")
        self.repo = "local/test"

    def test_fixed_launcher_can_share_a_new_build_after_a_windows_package_failure(self):
        old = dict(event="push", path=".github/workflows/prerelease.yml", id=23, head_branch="main",
                   status="completed", conclusion="failure", run_attempt=1, head_sha=self.builder,
                   head_repository={"full_name": self.repo})
        failure = dict(run_id=23, status="completed", conclusion="failure",
                       name=f"preview ({self.builder}) / windows (windows-11-arm, windows-arm64)",
                       steps=[dict(name="Link and test the one-file Windows app", conclusion="failure")])
        head = self.commit("packaging/portable.c")

        def candidate(run=old, failed=failure, commit=head, other=None):
            with patch.object(retry_preview, "pages", return_value=[
                    dict(jobs=[other or dict(run_id=23, status="queued", conclusion=None)]),
                    dict(jobs=[failed])]):
                return retry_preview.missed_package(run, self.repo, commit)

        prior = candidate()
        self.assertEqual(prior, self.builder)
        self.assertEqual(preview_source.builds([head, prior], head),
                         [dict(commit=head, additional=json.dumps([prior]))])
        self.assertEqual(candidate(run=dict(old, status="queued", conclusion=None)), prior)
        for change in (dict(conclusion="cancelled"), dict(event="workflow_dispatch"),
                       dict(head_repository={"full_name": "another/project"})):
            self.assertIsNone(candidate(run=dict(old, **change)))
        for change in (dict(run_id=59), dict(name="a different job"), dict(steps=[]),
                       dict(status="in_progress", conclusion=None)):
            self.assertIsNone(candidate(failed=dict(failure, **change)))
        self.assertIsNone(candidate(other=dict(run_id=23, status="completed", conclusion="cancelled")))
        self.assertIsNone(candidate(run=dict(old, head_sha=self.source), commit=self.builder))
        self.assertIsNone(candidate(commit=self.commit("src/file")))
        self.git("tag", "v1-preview.1.g" + prior, prior)
        self.assertIsNone(candidate())

    def test_cleanup_reports_leftovers_and_missing_program(self):
        app, scratch = Path("app"), Path("scratch")
        app.mkdir()
        scratch.mkdir()
        exe = app / "MiFTP.exe"
        exe.touch()
        check_clean(exe, scratch)
        for extra in (app / "unexpected.dll", scratch / "MiFTP-test/bin/locked.dll"):
            extra.parent.mkdir(parents=True, exist_ok=True)
            extra.touch()
            with self.assertRaisesRegex(ValueError, extra.name):
                check_clean(exe, scratch)
            self.assertTrue(extra.is_file())
            extra.unlink()
        with self.assertRaisesRegex(ValueError, "MiFTP-test"):
            check_clean(exe, scratch)
        exe.unlink()
        with self.assertRaisesRegex(ValueError, "Installed file present: False"):
            check_clean(exe, scratch)

    def test_group_only_matching_application_inputs_and_prefer_the_current_push(self):
        head = self.commit("packaging/file")
        groups = preview_source.builds([self.source, self.builder, head, self.source], head)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["commit"], head)
        self.assertEqual(json.loads(groups[0]["additional"]), [self.source, self.builder])
        self.assertEqual(preview_source.builds([], head), [])
        self.assertEqual(preview_source.checked_sources(head, [self.source], head), [self.source, head])
        for name in preview_source.APPLICATION:
            with self.subTest(name=name):
                changed = self.commit(name + "/file" if Path(name).is_dir() else name)
                self.assertEqual(len(preview_source.builds([head, changed], changed)), 2)
                with self.assertRaises(ValueError):
                    preview_source.checked_sources(changed, [head], changed)
                head = changed
        with self.assertRaises(subprocess.CalledProcessError):
            preview_source.checked_sources(head, [], self.source)

    def test_publish_current_even_when_the_historical_release_fails(self):
        self.git("update-ref", "refs/remotes/origin/main", self.builder)
        with patch.dict(os.environ, GITHUB_SHA=self.builder, MIFTP_DEFAULT_BRANCH="main", GITHUB_REPOSITORY=self.repo,
                        MIFTP_ADDITIONAL=json.dumps([self.source])), patch("builtins.print"), \
                patch("prerelease.current_default", return_value=self.builder), \
                patch("prerelease.publish", side_effect=[ValueError("bad draft"), None]) as submit:
            with self.assertRaisesRegex(ValueError, "bad draft"):
                publish_build(self.builder, Path("downloads"))
            self.assertEqual([c.args[0] for c in submit.call_args_list], [self.source, self.builder])

    def test_checkout_reset_and_moving_default_do_not_retarget_a_branch(self):
        self.git("update-ref", "refs/remotes/origin/main", self.source)
        latest = self.commit("src/file")
        self.git("checkout", "-q", "--detach", self.source)
        for changes, count in (([self.builder, latest], 2), ([latest, latest], 1)):
            def reference(repo, path):
                self.assertEqual((repo, path), (self.repo, "ref/heads/main"))
                return {"ref": "refs/heads/main", "object": dict(type="commit", sha=next(live))}

            live = iter(changes)
            with self.subTest(count=count), patch.dict(os.environ, GITHUB_SHA=self.source, MIFTP_DEFAULT_BRANCH="main",
                    GITHUB_REPOSITORY=self.repo, MIFTP_ADDITIONAL="[]"), patch("preview_source.api", reference), \
                    patch("prerelease.publish", side_effect=[RuntimeError("HTTP 403: denied"), None]) as send, \
                    patch("builtins.print"):
                if count == 1:
                    with self.assertRaisesRegex(RuntimeError, "HTTP 403"):
                        publish_build(self.source, Path("downloads"))
                else:
                    publish_build(self.source, Path("downloads"))
                self.assertEqual([c.args[3] for c in send.call_args_list], changes[:count])
                self.assertEqual(self.git("rev-parse", "HEAD"), self.source)
                self.assertEqual(self.git("rev-parse", "origin/main"), self.source)

    def test_default_advanced_after_checkout_uses_only_tree_metadata(self):
        current = self.commit("assets/file")
        live = "d" * 40
        base = self.tree(preview_source.entries(current))
        wanted = preview_source.entries(current)
        wanted.update(preview_source.entries(self.source, *preview_source.APPLICATION))
        target = self.tree(wanted)
        commit = {"sha": "e" * 40, "tree": {"sha": target["sha"]}}
        with patch("preview_source.api", side_effect=[{"tree": {"sha": base["sha"]}}, base, target, commit]) as api:
            self.assertEqual(preview_source.release_target(self.repo, self.source, current, live), commit["sha"])
            self.assertEqual([c.args[1] for c in api.call_args_list],
                             ["commits/" + live, "trees/" + base["sha"], "trees", "commits"])
            self.assertEqual(api.call_args_list[-1].kwargs["parents"], [live])
        with patch("preview_source.api", return_value={"ref": "refs/heads/other"}):
            with self.assertRaises(ValueError):
                preview_source.current_default(self.repo, "main")

    def test_original_and_identical_rebuild_both_use_existing_commits(self):
        later = self.commit("src/file")
        with patch("preview_source.api") as api:
            target = preview_source.release_target
            self.assertEqual(target(self.repo, self.source, self.builder, self.builder), self.builder)
            self.assertEqual(target(self.repo, self.builder, later, later), self.builder)
            self.assertEqual(target(self.repo, later, later, later), later)
            api.assert_not_called()

    @staticmethod
    def tree(entries):
        return dict(sha="b" * 40, tree=[dict(path=p, mode=m, type=t, sha=s)
                                         for p, (m, t, s) in entries.items()])

    def test_archive_preserves_original_application_and_current_packager_without_moving_a_branch(self):
        self.commit("packaging/file")
        head = self.commit("assets/file")
        contents = preview_source.entries(head)
        contents.update(preview_source.entries(self.source, *preview_source.APPLICATION))
        tree = self.tree(contents)
        commit = {"sha": "c" * 40, "tree": {"sha": tree["sha"]}}
        with patch("preview_source.api", side_effect=[tree, commit, tree]) as api:
            target = preview_source.release_target(self.repo, self.source, head, head)
            self.assertEqual(target, commit["sha"])
            self.assertEqual(preview_source.release_target(self.repo, self.source, head, head, target), target)
            self.assertEqual([c.args[1] for c in api.call_args_list], ["trees", "commits", "trees/" + target])
            self.assertEqual([e["path"] for e in api.call_args_list[0].kwargs["tree"]], ["assets"])
            self.assertEqual(api.call_args_list[1].kwargs["parents"], [head])
        with patch("preview_source.api", return_value=self.tree(preview_source.entries(head))) as api:
            with self.assertRaisesRegex(ValueError, "archive"):
                preview_source.release_target(self.repo, self.source, head, head)
            self.assertEqual(api.call_count, 1)
            with self.assertRaisesRegex(ValueError, "Release target"):
                preview_source.release_target(self.repo, self.source, head, head, target)
        self.assertEqual(self.git("rev-parse", "HEAD"), head)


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
        def read(args, **kwargs):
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

    def test_require_assignment_evidence_and_capacity_annotation_on_each_retry(self):
        for n in range(1, 6):
            event = dict(self.run, run_attempt=n)
            missed = dict(self.missed, run_attempt=n)
            with self.subTest(attempt=n):
                send = self.exercise([missed], event, event)
                self.assertEqual(send.call_count, int(n < 5))
                self.exercise([missed], event, event, dict(self.reason, message="Cancelled")).assert_not_called()
                self.exercise([dict(missed, runner_id=12)], event, event).assert_not_called()
                self.exercise([dict(missed, run_attempt=n + 1)], event, event).assert_not_called()
        for key in ("runner_id", "runner_name", "steps"):
            incomplete = self.missed.copy()
            del incomplete[key]
            self.exercise([incomplete]).assert_not_called()

    def test_ignore_manual_publisher_stale_duplicate_or_foreign_events(self):
        for change in [dict(conclusion="success"), dict(conclusion="cancelled"), dict(event="workflow_dispatch"),
                       dict(head_repository={"full_name": "other/MiFTP"}), dict(path="unrelated.yml"),
                       dict(status="queued"), dict(run_attempt=0), dict(run_attempt=3),
                       dict(run_attempt=5), dict(run_attempt=6)]:
            self.exercise([self.missed], event=dict(self.run, **change)).assert_not_called()
        for change in [dict(run_attempt=2), dict(status="queued"), dict(head_sha="b" * 40)]:
            self.exercise([self.missed], current=dict(self.run, **change)).assert_not_called()
        second = dict(self.run, run_attempt=2)
        self.exercise([self.missed], event=second, current=second).assert_called_once()

    def test_first_push_can_restore_only_a_verified_capacity_failure(self):
        old = dict(self.run, head_branch="main", run_attempt=5, created_at="2026-12-28T14:00:00Z",
                   updated_at="2026-12-28T14:47:00Z")
        previous = dict(old, id=24, head_sha="b" * 40, conclusion="success", created_at="2026-12-28T14:30:00Z")
        current = dict(previous, id=25, head_sha="c" * 40, created_at="2026-12-28T15:00:00Z")

        def choose(failed=old, prev=previous, tagged=False, ancestor=True, jobs=None):
            history = {"workflow_runs": [current, prev, failed]}

            def read(args, **kwargs):
                if args[:2] == ["gh", "api"]:
                    return json.dumps(history)
                self.assertEqual(args[:3], ["git", "tag", "--list"])
                return b"preview" if tagged else b""

            def git(args):
                self.assertEqual(args[1:3], ["merge-base", "--is-ancestor"])
                return subprocess.CompletedProcess(args, int(not ancestor))

            with patch.object(subprocess, "check_output", side_effect=read), \
                    patch.object(subprocess, "run", side_effect=git), \
                    patch.object(retry_preview, "missed_publication", return_value=None), \
                    patch.object(retry_preview, "unassigned_jobs", side_effect=jobs or [[88]] * 5) as check:
                result = retry_preview.missed_push(self.repo, current["id"], current["head_sha"])
                if result:
                    self.assertEqual([call.args[0]["run_attempt"] for call in check.call_args_list], [1, 2, 3, 4, 5])
                return result

        self.assertEqual(choose(), old["head_sha"])
        self.assertEqual(choose(prev=old), old["head_sha"])
        # Two revisions missed their Mac runners. One got a machine on
        # attempt three. The unpublished head can retry with the same tools.
        self.assertEqual(choose(jobs=[[11, 12], [21, 22], [31], [41], [51]]), old["head_sha"])
        for options in (dict(tagged=True), dict(ancestor=False), dict(jobs=[[88], None]),
                        dict(jobs=[[88]] * 4 + [None]), dict(failed=dict(old, run_attempt=4)),
                        dict(prev=dict(previous, created_at="2026-12-28T14:49:00Z")),
                        dict(failed=dict(old, conclusion="cancelled")), dict(failed=dict(old, run_attempt=2)),
                        dict(failed=dict(old, head_branch="topic")), dict(failed=dict(old, event="workflow_dispatch"))):
            with self.subTest(options=options):
                self.assertIsNone(choose(**options))

    def test_recovery_never_reissues_withdrawn_binary(self):
        head = "d" * 40
        withdrawn = "ea2be63e04f8d96c341c2369510c1d2249462d62"
        event = {"before": "0" * 40, "commits": [{"id": head}]}
        env = dict(GITHUB_EVENT_NAME="push", GITHUB_RUN_ATTEMPT="1", GITHUB_REF="refs/heads/main",
                   GITHUB_RUN_ID="65", GITHUB_REPOSITORY=self.repo)
        with patch.dict(os.environ, env), patch("prerelease.missed_push", return_value=withdrawn), patch("builtins.print"):
            self.assertEqual(revisions(event, head), [head])
            event["commits"].insert(0, {"id": withdrawn})
            self.assertEqual(revisions(event, head), [head])
        with patch.dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch"), patch("builtins.print"):
            self.assertEqual(revisions({"inputs": {"revision": withdrawn}}, head), [])

    def test_history_outage_never_blocks_current_push_or_changes_manual_builds(self):
        head = "d" * 40
        event = {"before": "0" * 40, "commits": [{"id": head}]}
        env = dict(GITHUB_EVENT_NAME="push", GITHUB_RUN_ATTEMPT="1", GITHUB_REF="refs/heads/main",
                   GITHUB_RUN_ID="65", GITHUB_REPOSITORY=self.repo)
        with patch.dict(os.environ, env), patch("prerelease.missed_push") as check, patch("builtins.print"):
            check.side_effect = subprocess.TimeoutExpired("gh", 20)
            self.assertEqual(revisions(event, head), [head])
            check.side_effect = None
            check.return_value = self.run["head_sha"]
            self.assertEqual(revisions(event, head), [head, self.run["head_sha"]])
            check.return_value = head
            self.assertEqual(revisions(event, head), [head])
            check.reset_mock()
            for values in (dict(GITHUB_EVENT_NAME="workflow_dispatch"), dict(GITHUB_RUN_ATTEMPT="2"),
                           dict(GITHUB_REF="refs/heads/topic")):
                with patch.dict(os.environ, values):
                    self.assertEqual(revisions(event, head), [head])
            self.assertEqual(revisions({"deleted": True}, head), [])
            check.assert_not_called()

    def test_late_publisher_is_considered_once_while_the_next_push_is_already_building(self):
        old = dict(self.run, head_branch="main", run_attempt=2, created_at="2026-12-29T06:01:00Z",
                   updated_at="2026-12-29T06:35:00Z")
        previous = dict(old, id=24, head_sha="b" * 40, created_at="2026-12-29T06:25:00Z",
                        status="queued", conclusion=None)
        current = dict(previous, id=25, head_sha="c" * 40, created_at="2026-12-29T07:00:00Z")
        prefix = "preview (" + old["head_sha"] + ") / "
        jobs = [dict(name=prefix + name, conclusion="success", run_id=23)
                for name in ("windows (x64)", "windows (arm64)", "linux (x64)", "linux (arm64)", "macos")]
        step = dict(name="Validate all eight files and publish this revision", conclusion="failure")
        failed = dict(name=prefix + "publish", conclusion="failure", run_id=23, steps=[step])

        def select(updated=old["updated_at"], changed=True, failed_job=failed):
            def git(args, **kwargs):
                if args[0] == "gh":
                    return json.dumps({"workflow_runs": [current, previous, dict(old, updated_at=updated)]})
                self.assertEqual(args[:3], ["git", "tag", "--list"])
                return b""

            def compare(args):
                if args[1] == "merge-base":
                    return subprocess.CompletedProcess(args, 0)
                if args[-1] == ".github/workflows":
                    self.assertEqual(args[3:5], [old["head_sha"], previous["head_sha"]])
                    return subprocess.CompletedProcess(args, int(changed))
                return subprocess.CompletedProcess(args, int(args[-1] == "packaging/preview_source.py"))

            with patch("retry_preview.pages", return_value=[dict(jobs=[*jobs, failed_job])]), \
                    patch.object(subprocess, "run", side_effect=compare), \
                    patch.object(subprocess, "check_output", side_effect=git):
                return retry_preview.missed_push(self.repo, 25, current["head_sha"])

        self.assertEqual(select(), old["head_sha"])
        self.assertIsNone(select(changed=False))
        self.assertIsNone(select(updated="2026-12-29T06:24:00Z"))
        self.assertIsNone(select(updated="2026-12-29T07:01:00Z"))
        self.assertIsNone(select(failed_job=dict(failed, steps=[])))

    def test_repair_a_historical_publication_only_after_platform_success_and_a_packaging_fix(self):
        source = "b" * 40
        head = "c" * 40
        prefix = f"preview ({source}) / "
        jobs = [dict(name=prefix + name, conclusion="success", run_id=23)
                for name in ("windows (x64)", "windows (arm64)", "linux (x64)", "linux (arm64)", "macos")]
        step = dict(name="Validate all eight files and publish this revision", conclusion="failure")
        failed = dict(name=prefix + "publish", conclusion="failure", run_id=23, steps=[step])

        def select(platforms=jobs, failure=failed, changed=True, different=True, tagged=False):
            def git(args):
                if args[1] == "merge-base":
                    return subprocess.CompletedProcess(args, 0)
                self.assertEqual(args[1], "diff")
                result = different if args[-1] == ".github/workflows" else changed
                return subprocess.CompletedProcess(args, int(result))

            with patch("retry_preview.pages", return_value=[dict(jobs=platforms), dict(jobs=[failure])]), \
                    patch.object(subprocess, "run", side_effect=git), \
                    patch.object(subprocess, "check_output", return_value=b"present" if tagged else b""):
                return retry_preview.missed_publication(self.run, self.repo, head)

        self.assertEqual(select(), source)
        for options in (dict(platforms=jobs[:-1]), dict(platforms=jobs + [failed]), dict(different=False),
                        dict(failure=dict(failed, steps=[])), dict(failure=dict(failed, run_id=11)),
                        dict(failure=dict(failed, name=prefix + "publisher")), dict(changed=False),
                        dict(failure=dict(failed, conclusion="cancelled")), dict(tagged=True)):
            with self.subTest(options=options):
                self.assertIsNone(select(**options))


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
            commands.assert_called_with([sign_macos.sys.executable, Path(sign_macos.__file__).with_name("portable_test.py"),
                                         "--native", "--secure", self.target], check=True)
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
