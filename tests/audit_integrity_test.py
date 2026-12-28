#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise tree boundaries with disposable loopback files."""

import logging
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from integrity_test import FTPHandler, LATE, MIDDLE, config_logging, server, write


class IntegrityTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="miftp-audit-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.local, self.remote = self.root / "local", self.root / "remote"
        self.local.mkdir()
        self.remote.mkdir()
        self.client = self.local / "report"
        self.target = self.remote / "report"
        self.compiler_env = os.environ.copy()
        home = patch.dict(os.environ, HOME=str(self.root))
        home.start()
        self.addCleanup(home.stop)

    def test_hidden_upload_target_is_not_free_to_replace(self):
        write(self.client, b"local", MIDDLE)
        target = self.target
        mutations = []

        class Handler(FTPHandler):
            def process_command(self, cmd, *args, **kwargs):
                if cmd == "FEAT":
                    return self.respond("211-Features\r\n SIZE\r\n" + features + "211 End")
                if cmd in ("MLSD", "LIST", "MLST", "MDTM") or (cmd == "SIZE" and Path(args[0]) == target):
                    return self.respond("550 Permission denied.")
                if cmd in ("STOR", "DELE", "RNFR", "RNTO"):
                    mutations.append(cmd)
                return super().process_command(cmd, *args, **kwargs)

        for features in (" MLST type*;size*;modify*;\r\n", ""):
            for flags in ([], ["--newer"], ["--skip"], ["--resume"]):
                with self.subTest(features=features, flags=flags):
                    write(target, b"newer on server", LATE)
                    mutations.clear()
                    with server(self.remote, Handler) as run:
                        result = run(*flags, "upload", self.client, "/")
                    self.assertEqual(target.read_bytes(), b"newer on server", result)
                    self.assertEqual(mutations, [], result)
                    self.assertNotEqual(result.returncode, 0, result)

    def test_named_upload_with_restricted_directory_and_working_mlst(self):
        write(self.client, b"client", MIDDLE)

        class Handler(FTPHandler):
            def ftp_MLSD(self, path):
                self.respond("550 Permission denied.")

            def ftp_LIST(self, path):
                self.respond("550 Permission denied.")

        with server(self.remote, Handler) as run:
            result = run("upload", self.client, "/")
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(self.target.read_bytes(), b"client")

    def test_download_parent_cannot_escape(self):
        (self.remote / "reports").mkdir()
        write(self.target, b"server", MIDDLE)
        sibling = self.root / "report"
        write(sibling, b"outside", LATE)

        class Handler(FTPHandler):
            pass

        with server(self.remote, Handler) as run:
            result = run("download", "/reports/..", self.local)
        self.assertEqual(sibling.read_bytes(), b"outside", result)
        self.assertFalse((self.root / "reports").exists(), result)

    def test_upload_parent_cannot_escape(self):
        # Keep the entire parent being uploaded within the disposable local tree.
        (self.local / "reports").mkdir()
        (self.remote / "selected").mkdir()
        write(self.client, b"client", MIDDLE)
        write(self.target, b"outside", LATE)

        class Handler(FTPHandler):
            pass

        with server(self.remote, Handler) as run:
            result = run("upload", self.local / "reports" / "..", "/selected")
        self.assertEqual(self.target.read_bytes(), b"outside", result)
        self.assertFalse((self.remote / "reports").exists(), result)

    def check_link(self, requested):
        real = self.remote / "real"
        real.mkdir()
        outside = real / "report"
        outside.write_bytes(b"outside")
        alias = self.remote / "link"
        alias.symlink_to(real.name, target_is_directory=True)
        removed = []

        class Handler(FTPHandler):
            def ftp_MLSD(self, path):
                if Path(path) == real.parent:
                    # Some servers dereference links for MLSD but show them
                    # as links in LIST. Never recurse into the link target.
                    return self.push_dtp_data(b"type=dir; real\r\ntype=dir; link\r\n", cmd="MLSD")
                return super().ftp_MLSD(path)

            def ftp_DELE(self, path):
                removed.append(Path(path))
                return super().ftp_DELE(path)

        with server(self.remote, Handler) as run:
            result = run("rm", requested)
        self.assertTrue(outside.is_file(), (result, removed))
        self.assertEqual(outside.read_bytes(), b"outside", result)
        self.assertFalse(any(path != alias for path in removed), removed)
        if requested != "/link" or result.returncode:
            self.assertTrue(alias.is_symlink(), result)
            self.assertEqual(result.returncode, 1, result)
        else:
            self.assertFalse(alias.is_symlink(), result)

    def test_delete_link(self):
        self.check_link("/link")

    def test_delete_through_link(self):
        self.check_link("/link/report")

    def test_recursive_directory_link(self):
        real = self.remote / "real"
        real.mkdir()
        outside = real / "report"
        outside.write_bytes(b"outside")
        tree = self.remote / "tree"
        tree.mkdir()
        (tree / "link").symlink_to("../real", target_is_directory=True)
        (tree / "normal").write_bytes(b"ok")

        class Handler(FTPHandler):
            pass

        with server(self.remote, Handler) as run:
            download = run("download", "/tree", self.local)
            deletion = run("rm", "/tree")
        self.assertTrue(outside.is_file(), deletion)
        self.assertEqual(outside.read_bytes(), b"outside", deletion)
        self.assertFalse((self.local / "tree/link").exists(), download)
        self.assertIn("skipped=1", download.stdout, download)
        self.assertEqual((self.local / "tree/normal").read_bytes(), b"ok")

    def test_download_links(self):
        self.target.write_bytes(b"server")
        (self.remote / "shortcut").symlink_to("report")
        (self.remote / "alias").symlink_to(".", target_is_directory=True)
        reads = []

        class Handler(FTPHandler):
            def ftp_RETR(self, path):
                reads.append(path)
                return super().ftp_RETR(path)

        with server(self.remote, Handler) as run:
            for path in ("/shortcut", "/alias/report", "alias/report"):
                with self.subTest(source=path):
                    result = run("download", path, self.local)
                    self.assertEqual(result.returncode, 1, result)
                    self.assertFalse(reads, result)
                    self.assertFalse(list(self.local.iterdir()), result)

    def test_listing_marks_link(self):
        self.target.write_bytes(b"server")
        (self.remote / "shortcut").symlink_to("report")

        class Handler(FTPHandler):
            pass

        with server(self.remote, Handler) as run:
            result = run("ls", "/")
        self.assertEqual(result.returncode, 0, result)
        self.assertTrue(any(row.startswith("LNK ") and row.endswith("  shortcut")
                            for row in result.stdout.splitlines()), result)

    def test_download_linked_parent(self):
        self.target.write_bytes(b"server")
        other = self.root / "other"
        other.mkdir()
        (self.local / "alias").symlink_to(other, target_is_directory=True)

        class Handler(FTPHandler):
            pass

        with server(self.remote, Handler) as run:
            result = run("download", "/report", self.local / "alias" / "new")
        self.assertFalse(list(other.iterdir()), result)
        self.assertEqual(result.returncode, 1, result)

    def test_upload_link_with_trailing_slash(self):
        folder = self.local / "folder"
        folder.mkdir()
        (folder / "kept").write_bytes(b"server")
        alias = self.local / "alias"
        alias.symlink_to(folder, target_is_directory=True)

        class Handler(FTPHandler):
            pass

        with server(self.remote, Handler) as run:
            result = run("upload", str(alias) + "/", "/")
        self.assertFalse(list(self.remote.iterdir()), result)
        self.assertEqual(result.returncode, 1, result)

    def test_upload_directory_with_trailing_slash(self):
        folder = self.local / "tree"
        (folder / "nested").mkdir(parents=True)
        (folder / "nested" / "report").write_bytes(b"client")

        class Handler(FTPHandler):
            pass

        with server(self.remote, Handler) as run:
            result = run("upload", str(folder) + "/", "/")
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual((self.remote / "tree/nested/report").read_bytes(), b"client")

    def test_upload_into_directory_link(self):
        real = self.remote / "real"
        real.mkdir()
        (self.remote / "link").symlink_to("real", target_is_directory=True)
        self.client.write_bytes(b"client")
        outside = real / "report"
        outside.write_bytes(b"outside")

        class Handler(FTPHandler):
            pass

        with server(self.remote, Handler) as run:
            result = run("upload", self.client, "/link")
        self.assertEqual(outside.read_bytes(), b"outside", result)
        self.assertEqual(result.returncode, 1, result)

    def test_upload_below_link(self):
        real = self.remote / "real"
        real.mkdir()
        (self.remote / "link").symlink_to("real", target_is_directory=True)
        self.client.write_bytes(b"client")

        class Handler(FTPHandler):
            pass

        with server(self.remote, Handler) as run:
            result = run("upload", self.client, "/link/new")
        self.assertFalse(list(real.iterdir()), result)
        self.assertEqual(result.returncode, 1, result)

    def test_upload_does_not_replace_a_link(self):
        self.client.write_bytes(b"client")
        kept = self.remote / "kept"
        kept.write_bytes(b"outside")
        self.target.symlink_to("kept")
        folder = self.local / "nested"
        folder.mkdir()
        (folder / "report").write_bytes(b"client")
        remote = self.remote / folder.name
        remote.mkdir()
        (remote / "report").symlink_to("../kept")

        class Handler(FTPHandler):
            pass

        with server(self.remote, Handler) as run:
            for source, target in ((self.client, self.target), (folder, remote / "report")):
                with self.subTest(source=source):
                    result = run("upload", source, "/")
                    self.assertTrue(target.is_symlink(), result)
                    self.assertEqual(kept.read_bytes(), b"outside", result)
                    self.assertEqual(result.returncode, 1, result)

    def test_single_download_during_an_unrelated_upload(self):
        self.target.write_bytes(b"stable")
        changing = self.remote / ".miftp-concurrent.part"
        attempts = []

        class Handler(FTPHandler):
            def ftp_LIST(self, path):
                # The other STOR may create a name or grow between MLSD and
                # LIST. The requested child still agrees in both views.
                with changing.open("ab") as output:
                    output.write(b"x")
                return super().ftp_LIST(path)

            def ftp_RETR(self, path):
                attempts.append(Path(path))
                return super().ftp_RETR(path)

        with server(self.remote, Handler) as run:
            for _ in range(2):
                result = run("download", "/report", self.local)
                self.assertEqual(result.returncode, 0, result)
                self.assertEqual(self.client.read_bytes(), b"stable")
                self.client.unlink()
            # Scanning the complete directory still requires agreement.
            full = run("ls", "/")
            self.assertEqual(full.returncode, 1, full)
        self.assertEqual(attempts, [self.target, self.target])

    def test_single_download_requires_agreement_on_requested_entry(self):
        self.target.write_bytes(b"stable")
        attempts = []
        target = self.target

        class Handler(FTPHandler):
            def ftp_LIST(self, path):
                with target.open("ab") as output:
                    output.write(b"!")
                return super().ftp_LIST(path)

            def ftp_RETR(self, path):
                attempts.append(path)
                return super().ftp_RETR(path)

        with server(self.remote, Handler) as run:
            result = run("download", "/report", self.local)
            self.assertEqual(result.returncode, 1, result)
            self.assertFalse(attempts)
            self.assertFalse(self.client.exists())

    def test_late_listing_mode_or_timestamp_conflict_stops_replacement(self):
        write(self.client, b"client", LATE)
        target = self.target
        for case in ("target-mode", "stage-mode", "target-time", "stage-time",
                     "stage-identity", "stage-hidden", "stage-omitted", "stage-link", "stage-duplicate",
                     "stage-new-link"):
            with self.subTest(case=case):
                write(target, b"server", MIDDLE)
                target.chmod(0o644)
                if case == "stage-new-link":
                    target.unlink()
                stages, changes, renames = [], [], []

                class Handler(FTPHandler):
                    def ftp_FEAT(self, line):
                        if case.endswith("link"):
                            return self.respond("211-Features\r\n SIZE\r\n MLST type*;size*;modify*;unique*;\r\n211 End")
                        self.respond("211-Features\r\n MLST type*;size*;modify*;unique*;\r\n MFMT\r\n211 End")

                    def on_file_received(self, path):
                        stages.append(Path(path))
                        stages[-1].chmod(0o644)

                    def ftp_MLST(self, path):
                        if case == "stage-new-link" and Path(path) == target:
                            return self.respond("550 Permission denied.")
                        return super().ftp_MLST(path)

                    def ftp_MLSD(self, path):
                        if case == "stage-omitted" and stages:
                            return self.push_dtp_data(b"type=file;size=6; report\r\n", cmd="MLSD")
                        if "unix.mode" not in self._current_facts:
                            self._current_facts = [*self._current_facts, "unix.mode"]
                        return super().ftp_MLSD(path)

                    def ftp_LIST(self, path):
                        if stages and not changes:
                            file = target if case.startswith("target") else stages[-1]
                            changes.append(file)
                            if case.endswith("mode"):
                                file.chmod(0o600)
                            elif case == "stage-identity":
                                copy = file.with_name("new")
                                write(copy, file.read_bytes(), file.stat().st_mtime)
                                copy.chmod(0o644)
                                copy.replace(file)
                                return self.ftp_MLSD(path)
                            elif case in ("stage-hidden", "stage-omitted"):
                                return self.push_dtp_data(b"-rw-r--r-- 1 u g 6 Dec 31 2020 report\r\n", cmd="LIST")
                            elif case.endswith("link"):
                                other = file.with_name("other")
                                file.rename(other)
                                file.symlink_to(other.name)
                            elif case == "stage-duplicate":
                                row = f"-rw-r--r-- 1 u g 6 Dec 31 2020 {file.name}\r\n".encode()
                                return self.push_dtp_data(row * 2, cmd="LIST")
                            else:
                                # Some servers reply with machine facts to both commands.
                                write(file, b"edited", LATE if file == target else MIDDLE)
                                return self.ftp_MLSD(path)
                        return super().ftp_LIST(path)

                    def ftp_RNTO(self, path):
                        renames.append(path)
                        return super().ftp_RNTO(path)

                with server(self.remote, Handler) as run:
                    result = run("--retries", "1" if case.startswith("stage") else "0", "upload", self.client, "/")
                self.assertEqual(len(changes), 1, result)
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(renames, [])
                if case == "stage-new-link":
                    self.assertFalse(target.exists())
                else:
                    self.assertEqual(target.read_bytes(), b"edited" if case == "target-time" else b"server")
                    self.assertEqual(target.stat().st_mode & 0o777, 0o600 if case == "target-mode" else 0o644)
                if case.startswith("stage"):
                    self.assertEqual(len(stages), 1, result)
                    self.assertTrue(stages[0].exists(), result)
                    self.assertEqual(stages[0].read_bytes(), b"edited" if case == "stage-time" else b"client")
                    self.assertIn(stages[0].name, result.stderr)
                    if case.endswith("link"):
                        self.assertTrue(stages[0].is_symlink())
                        stages[0].with_name("other").unlink()
                else:
                    self.assertFalse(stages[0].exists(), result)
                for stage in stages:
                    stage.unlink(missing_ok=True)

    def test_different_views_block_delete(self):
        tree = self.remote / "tree"
        tree.mkdir()
        (tree / "report").write_bytes(b"server")
        (tree / "other").write_bytes(b"other")
        attempted = []

        class Handler(FTPHandler):
            def ftp_MLSD(self, path):
                if Path(path) == tree:
                    return self.push_dtp_data(b"type=file;size=6; report\r\n", cmd="MLSD")
                return super().ftp_MLSD(path)

            def ftp_DELE(self, path):
                attempted.append(path)
                return super().ftp_DELE(path)

        with server(self.remote, Handler) as run:
            download = run("download", "/tree", self.local)
            result = run("rm", "/tree")
        self.assertEqual(download.returncode, 1, download)
        self.assertFalse((self.local / "tree/report").exists(), download)
        self.assertFalse(attempted, result)
        self.assertEqual(result.returncode, 1, result)

    def test_list_denied_is_not_unsupported(self):
        self.target.write_bytes(b"server")

        class Handler(FTPHandler):
            def ftp_LIST(self, path):
                self.respond("550 Permission denied.")

        with server(self.remote, Handler) as run:
            result = run("rm", "/report")
        self.assertTrue(self.target.exists(), result)
        self.assertEqual(result.returncode, 1, result)

    def test_desktop_link_actions(self):
        real = self.remote / "real"
        real.mkdir()
        (real / "notes").write_bytes(b"original")
        (self.local / "notes").write_bytes(b"original")
        (self.remote / "alias").symlink_to(real.name, target_is_directory=True)
        (self.remote / "shortcut").symlink_to("real/notes")
        self.target.write_bytes(b"outside")
        edits = []

        class Handler(FTPHandler):
            def ftp_SITE_CHMOD(self, path, mode):
                edits.append((path, mode))
                return super().ftp_SITE_CHMOD(path, mode)

        with server(self.remote, Handler) as run:
            start = run("ls", "/")
            self.assertEqual(start.returncode, 0, start)
            port = start.args[start.args.index("-P") + 1]
            # Blood resolves the package lock from its installed toolchain.
            env = dict(self.compiler_env, MIFTP_LINKS_ROOT=str(self.root),
                       MIFTP_LINKS_PORT=port, BLOOD_NO_VERDICT_CACHE="1")
            worker = subprocess.run(["blood", "test", "--slot", "links", "-k", "Desktop link actions"],
                                    cwd=Path(__file__).resolve().parents[1], env=env,
                                    capture_output=True, text=True, timeout=180)
        self.assertFalse(edits)
        self.assertEqual((real / "notes").read_bytes(), b"original")
        self.assertEqual(self.target.read_bytes(), b"outside")
        self.assertEqual(worker.returncode, 0, (worker.stdout, worker.stderr[-1800:]))

    def test_mlsd_only(self):
        tree = self.remote / "tree"
        tree.mkdir()
        (tree / "report").write_bytes(b"server")

        class Handler(FTPHandler):
            def ftp_LIST(self, path):
                self.respond("502 Unsupported command.")

        with server(self.remote, Handler) as run:
            download = run("download", "/tree", self.local)
            deletion = run("rm", "/tree")
        self.assertEqual(download.returncode, 0, download)
        self.assertEqual((self.local / "tree/report").read_bytes(), b"server")
        self.assertEqual(deletion.returncode, 0, deletion)
        self.assertFalse(tree.exists())

    def test_root_download_stays_inside(self):
        self.target.write_bytes(b"server")

        class Handler(FTPHandler):
            pass

        with server(self.remote, Handler) as run:
            result = run("download", "/", self.local)
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(self.client.read_bytes(), b"server")


if __name__ == "__main__":
    config_logging(level=logging.ERROR)
    unittest.main(verbosity=2)
