#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""FTP representation, line endings, resume safety and pooled-session tests."""

import logging
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from integrity_test import BINARY, FTPHandler, MIDDLE, config_logging, server, write


class TransferTypeTests(unittest.TestCase):
    def setUp(self):
        config_logging(level=logging.ERROR)
        temp = tempfile.TemporaryDirectory(prefix="miftp-types-")
        self.addCleanup(temp.cleanup)
        self.here = Path(temp.name)
        self.local = self.here / "local"
        self.remote = self.here / "remote"
        self.back = self.here / "back"
        for directory in (self.local, self.remote, self.back):
            directory.mkdir()
        self.commands = []
        self.received = []
        commands = self.commands
        received = self.received

        class Capture(FTPHandler.dtp_handler):
            def _posix_ascii_data_wrapper(self, chunk):
                received.append(bytes(chunk))
                return super()._posix_ascii_data_wrapper(chunk)

        class Handler(FTPHandler):
            dtp_handler = Capture

            def pre_process_command(self, line, cmd, arg):
                if cmd not in ("USER", "PASS"):
                    commands.append((id(self), self._current_type, cmd, arg))
                return super().pre_process_command(line, cmd, arg)

        self.handler = Handler

    def ok(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def modes(self, command):
        return [mode for _, mode, cmd, _ in self.commands if cmd == command]

    def test_default_and_forced_binary_preserve_all_bytes(self):
        data = bytes(range(256)) * 20 + b"\nline\r\n\r\n"
        with server(self.remote, self.handler) as run:
            for name, options in [("default.txt", []), ("forced.TXT", ["--transfer-type", "Binary"])]:
                write(self.local / name, data, MIDDLE)
                self.ok(run(*options, "--verify", "upload", self.local / name, "/"))
                self.assertEqual((self.remote / name).read_bytes(), data)
                self.ok(run(*options, "--verify", "download", "/" + name, self.back))
                self.assertEqual((self.back / name).read_bytes(), data)
        self.assertEqual(self.modes("STOR"), ["i", "i"])
        self.assertNotIn("a", self.modes("RETR"))

    def test_ascii_upload_converts_wire_and_keeps_metadata(self):
        data = b"x" * 65535 + b"\r\nUTF-8 \xe6\xb0\xb4\nkept\rhere\r\nlast"
        wire = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        write(self.local / "source.bin", data, MIDDLE)
        with server(self.remote, self.handler) as run:
            self.ok(run("--verify", "--transfer-type", "ASCII", "upload", self.local / "source.bin", "/"))
        self.assertEqual(b"".join(self.received), wire)
        self.assertEqual(self.modes("STOR"), ["a"])
        self.assertEqual((self.remote / "source.bin").read_bytes(), wire.replace(b"\r\n", b"\n"))
        self.assertEqual((self.remote / "source.bin").stat().st_mtime, MIDDLE)
        self.assertNotIn("a", self.modes("MFMT") + self.modes("SIZE") + self.modes("RNFR"))

    def test_mixed_folder_changes_type_on_a_single_connection(self):
        tree = self.local / "tree"
        tree.mkdir()
        data = b"a\r\nb\nc\r\n"
        names = ("a.Md", "b.bin", "c.txt", "d.txt.bak", "e.zip", ".htaccess", "Makefile")
        text = {"a.Md", "c.txt", ".htaccess", "Makefile"}
        for name in names:
            write(tree / name, data, MIDDLE)
        with server(self.remote, self.handler) as run:
            self.ok(run("-j", "1", "--transfer-type", "auto", "upload", tree, "/"))
            sends = [(conn, mode) for conn, mode, cmd, _ in self.commands if cmd == "STOR"]
            self.assertEqual(len({conn for conn, _ in sends}), 1)
            self.assertEqual(self.modes("STOR").count("a"), len(text))
            self.assertEqual(self.modes("STOR").count("i"), len(names) - len(text))
            self.ok(run("-j", "1", "--verify", "--transfer-type", "Auto", "download", "/tree", self.back))
        for name in names:
            expected = data.replace(b"\r\n", b"\n") if name in text else data
            self.assertEqual((self.remote / "tree" / name).read_bytes(), expected)
            self.assertEqual((self.back / "tree" / name).read_bytes(), expected)
        self.assertEqual(self.modes("RETR").count("a"), len(text))

    def test_ascii_download_crlf_mixed_lf_empty_and_no_final_newline(self):
        with server(self.remote, self.handler) as run:
            for i, data in enumerate((b"", b"abc\r\n\r\nend", b"a\n\n", b"a\r\nb\nc", b"z" * 65535 + b"\r\nend")):
                name = f"source{i}.txt"
                write(self.remote / name, data, MIDDLE)
                self.ok(run("--verify", "--transfer-type", "ascii", "download", "/" + name, self.back))
                dest = self.back / name
                self.assertEqual(dest.read_bytes(), data.replace(b"\r\n", os.linesep.encode()))
                self.assertEqual(dest.stat().st_mtime, MIDDLE)
        self.assertEqual(self.modes("RETR").count("a"), 5)

    def test_resume_restarts_text_without_raw_offsets(self):
        name = "document.txt"
        data = b"abc\r\ndef\r\nlast"
        write(self.local / name, data, MIDDLE)
        (self.remote / name).write_bytes(b"abc")
        (self.back / name).write_bytes(b"ab")
        with server(self.remote, self.handler) as run:
            self.ok(run("--resume", "--transfer-type", "auto", "upload", self.local / name, "/"))
            self.ok(run("--resume", "--transfer-type", "auto", "download", "/" + name, self.back))
        self.assertEqual((self.back / name).read_bytes(), b"abc\ndef\nlast")
        self.assertFalse(self.modes("REST") + self.modes("APPE") + self.modes("ALLO"))

    def test_refused_ascii_keeps_both_originals(self):
        class Reject(self.handler):
            def ftp_TYPE(self, line):
                if line == "A":
                    self.respond("504 ASCII unavailable")
                    return
                super().ftp_TYPE(line)

        (self.local / "doc.txt").write_bytes(b"new")
        (self.remote / "doc.txt").write_bytes(b"server")
        (self.back / "doc.txt").write_bytes(b"local")
        with server(self.remote, Reject) as run:
            for args in (("upload", self.local / "doc.txt", "/"), ("download", "/doc.txt", self.back)):
                result = run("--transfer-type", "ascii", *args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("TYPE A", result.stdout + result.stderr)
        self.assertEqual((self.remote / "doc.txt").read_bytes(), b"server")
        self.assertEqual((self.back / "doc.txt").read_bytes(), b"local")
        self.assertFalse(list(self.here.rglob("*.part")))

    def test_active_text_roundtrip_and_empty_stream(self):
        with server(self.remote, self.handler) as run:
            for name, data in [("blank", b""), ("notes", b"one\r\ntwo\nthree")]:
                write(self.local / name, data, MIDDLE)
                options = ("--active", "--transfer-type", "ascii", "--verify")
                self.ok(run(*options, "upload", self.local / name, "/"))
                self.ok(run(*options, "download", "/" + name, self.back))
                self.assertEqual((self.back / name).read_bytes(), data.replace(b"\r\n", b"\n"))
        self.assertEqual(self.modes("STOR"), ["a", "a"])
        self.assertEqual(self.modes("RETR").count("a"), 2)
        self.assertTrue(self.modes("PORT") or self.modes("EPRT"))

    def test_equal_size_resume_still_converts(self):
        name = "old.txt"
        data = b"line\r\n"
        for local in (self.remote, self.back):
            write(local / name, data, MIDDLE)
        with server(self.remote, self.handler) as run:
            self.ok(run("--resume", "--transfer-type", "ascii", "download", "/" + name, self.back))
        self.assertEqual((self.back / name).read_bytes(), b"line\n")
        self.assertEqual(self.modes("RETR").count("a"), 1)
        self.assertFalse(self.modes("REST"))

    def test_short_text_with_success_reply_never_publishes(self):
        class Short(self.handler):
            def ftp_RETR(self, path):
                if self._current_type != "a":
                    return super().ftp_RETR(path)
                # Six wire bytes normalize to four. A length-only check
                # would accept this reply for a five-byte remote file.
                self.push_dtp_data(b"a\r\nb\r\n", isproducer=False, cmd="RETR")

        (self.remote / "doc.txt").write_bytes(b"a\nb\nc")
        (self.back / "doc.txt").write_bytes(b"original")
        with server(self.remote, Short) as run:
            result = run("--transfer-type", "ascii", "download", "/doc.txt", self.back)
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("mismatch", result.stdout + result.stderr)
        self.assertEqual((self.back / "doc.txt").read_bytes(), b"original")
        self.assertFalse(list(self.back.glob("*.part")))

    def test_failed_mode_restore_preserves_destination(self):
        class NoRestore(self.handler):
            def ftp_TYPE(self, line):
                if line == "I" and getattr(self, "converted", False):
                    self.respond("504 Cannot change back")
                    return
                if line == "A":
                    self.converted = True
                super().ftp_TYPE(line)

        write(self.remote / "doc.txt", b"remote\n", MIDDLE)
        (self.back / "doc.txt").write_bytes(b"original")
        with server(self.remote, NoRestore) as run:
            result = run("--transfer-type", "auto", "download", "/doc.txt", self.back)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("TYPE I", result.stdout + result.stderr)
        self.assertEqual((self.back / "doc.txt").read_bytes(), b"original")
        self.assertFalse(list(self.back.glob("*.part")))

    def test_same_size_corruption_detected_before_publish(self):
        class Corrupt(self.handler):
            def on_file_received(self, path):
                file = Path(path)
                data = file.read_bytes()
                file.write_bytes(b"X" + data[1:])

        (self.local / "doc.txt").write_bytes(b"new\r\ntext")
        (self.remote / "doc.txt").write_bytes(b"original")
        with server(self.remote, Corrupt) as run:
            result = run("--verify", "--transfer-type", "auto", "upload", self.local / "doc.txt", "/")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("mismatch", result.stdout + result.stderr)
        self.assertEqual((self.remote / "doc.txt").read_bytes(), b"original")
        self.assertFalse(self.modes("RNTO"))

    def test_invalid_type_is_rejected_before_login(self):
        result = subprocess.run([BINARY, "--transfer-type", "unknown", "ls"], capture_output=True, text=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("binary, ascii or auto", result.stderr)


if __name__ == "__main__":
    unittest.main()
