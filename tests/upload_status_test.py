#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Check literal file status, fallback and conflicts during FTP replacement."""

from collections import Counter
import logging
from pathlib import Path
import tempfile
import unittest

from integrity_test import EARLY, FTPHandler, MIDDLE, config_logging, server, write


class ReplacementStatus(unittest.TestCase):
    def replace(self, reply, name="report.txt", files=1):
        work = tempfile.TemporaryDirectory(prefix="miftp-replace-")
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        local, remote = root / "reports", root / "site"
        local.mkdir()
        remote.mkdir()
        (remote / "reports").mkdir()
        self.original = remote / "reports" / name
        for i in range(128):
            leaf = name if not i else f"file {i}.txt"
            write(local / leaf, b"new file", MIDDLE)
            if i < files:
                write(remote / "reports" / leaf, b"old", EARLY)
        self.renames = []
        renames = self.renames
        counts = self.commands = Counter()

        class Handler(FTPHandler):
            def ftp_FEAT(self, line):
                self._available_facts = [f for f in self._available_facts if f != "unix.mode"]
                return super().ftp_FEAT(line)

            def pre_process_command(self, line, cmd, argument):
                counts[cmd] += 1
                if cmd == "RNTO":
                    renames.append(Path(argument).name)
                if cmd == "STAT" and reply(self, argument):
                    return
                return super().pre_process_command(line, cmd, argument)

        with server(remote, Handler) as run:
            return run("-j", "1", "upload", local, "/")

    def test_unavailable_status_falls_back_once_per_session(self):
        def unsupported(handler, path):
            handler.respond("502 Status not available.")
            return True

        result = self.replace(unsupported, files=4)
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(self.commands["STAT"], 1)
        self.assertGreaterEqual(self.commands["LIST"], 4)
        self.assertEqual(self.original.read_bytes(), b"new file")

    def test_session_status_instead_of_file_status_disables_the_probe(self):
        def status(handler, path):
            handler.respond("211-FTP server status\r\n Logged in\r\n Binary mode\r\n211 End of status.")
            return True

        result = self.replace(status, files=3)
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(self.commands["STAT"], 1)
        self.assertEqual(self.original.read_bytes(), b"new file")

    def test_fallback_keeps_the_original_stage_identity(self):
        for probe in ("stage", "target"):
            with self.subTest(probe=probe):
                draft = None

                def change(handler, path):
                    nonlocal draft
                    if path.endswith(".part"):
                        draft = Path(handler.fs.ftp2fs(path))
                    if (probe == "target") != path.endswith("/report.txt"):
                        return False
                    replacement = draft.with_name("changed")
                    write(replacement, b"not ours", draft.stat().st_mtime)
                    replacement.replace(draft)
                    handler.respond("502 Path status unavailable")
                    return True

                result = self.replace(change)
                self.assertNotEqual(result.returncode, 0, result)
                self.assertNotIn("report.txt", self.renames)
                self.assertEqual(self.original.read_bytes(), b"old")
                self.assertEqual(draft.read_bytes(), b"not ours")

    def test_globs_keep_directory_checks(self):
        for name in ("report[1].txt", "report?.txt", "report*.txt", "report{a}.txt"):
            with self.subTest(name=name):
                probes = []
                result = self.replace(lambda _, path: probes.append(path), name)
                self.assertEqual(result.returncode, 0, result)
                # Fresh, literal siblings also check for late links.
                self.assertEqual(len(probes), self.commands["STAT"])
                self.assertNotIn("/reports/" + name, probes)
                self.assertTrue(all(Path(path).name.startswith("file ") for path in probes))
                self.assertEqual(self.original.read_bytes(), b"new file")

    def test_changed_destination_after_mlst_blocks_publication(self):
        def change(handler, path):
            if path.endswith("/report.txt"):
                self.original.chmod(0o600)
            return False

        result = self.replace(change)
        self.assertNotEqual(result.returncode, 0, result)
        self.assertEqual(self.original.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.original.read_bytes(), b"old")
        self.assertNotIn("report.txt", self.renames)

    def test_link_to_the_moved_original_is_never_replaced(self):
        def link(handler, path):
            if path.endswith("/report.txt"):
                self.original.rename(self.original.with_name("moved"))
                self.original.symlink_to("moved")
            return False

        result = self.replace(link)
        self.assertNotEqual(result.returncode, 0, result)
        self.assertTrue(self.original.is_symlink())
        self.assertEqual(self.original.read_bytes(), b"old")
        self.assertNotIn("report.txt", self.renames)

    def test_broken_status_cannot_authorize_overwrite(self):
        regular = "-rw-r--r--   1 owner    group           3 Feb 23  2026 report.txt"
        for fault in ("size", "mode", "name", "path", "duplicate", "link", "links", "denied", "preliminary"):
            def interfere(handler, path):
                if not path.endswith("/report.txt"):
                    return False
                row = regular
                if fault == "denied":
                    handler.respond("550 Permission denied")
                    return True
                if fault == "preliminary":
                    handler.respond("150 Still waiting")
                    return True
                if fault == "size":
                    row = row.replace(" 3 Feb", " 7 Feb")
                if fault == "mode":
                    row = row.replace("rw-r--r--", "rw-------")
                if fault == "name":
                    row = row.replace("report", "unrelated")
                if fault == "path":
                    path = "/other/report.txt"
                if fault == "duplicate":
                    row += "\r\n" + regular
                if fault == "link":
                    row = "l" + row[1:] + " -> target"
                if fault == "links":
                    row = row.replace("1 owner", "2 owner")
                handler.respond(f'213-Status of "{path}":\r\n{row}\r\n213 End of status.')
                return True

            with self.subTest(fault=fault):
                result = self.replace(interfere)
                self.assertNotEqual(result.returncode, 0, result)
                self.assertNotIn("report.txt", self.renames)
                self.assertEqual(self.original.read_bytes(), b"old")


if __name__ == "__main__":
    config_logging(level=logging.ERROR)
    unittest.main()
