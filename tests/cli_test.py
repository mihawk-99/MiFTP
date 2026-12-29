#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Check the optimized CLI's output channels and early exits before login."""

import os
from pathlib import Path
import re
import select
import socket
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.search(r'version: "([0-9.]+)"', (ROOT / "package.blood").read_text())[1]
BINARY = Path(os.environ.get("MIFTP_BIN", ROOT / "miftp")).resolve()
MARKER = "private-test-value"


class CommandLine(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory(prefix="miftp-cli-")
        self.addCleanup(home.cleanup)
        self.env = dict(os.environ, HOME=home.name, XDG_CONFIG_HOME=home.name,
                        XDG_DATA_HOME=home.name, XDG_CACHE_HOME=home.name)
        for key in ("DISPLAY", "WAYLAND_DISPLAY", "SDL_VIDEO_DRIVER", "SDL_VIDEODRIVER"):
            self.env.pop(key, None)
        self.server = socket.socket()
        self.addCleanup(self.server.close)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen()

    def check(self, args, message, *, ok=False, exact=False):
        with self.subTest(args=args):
            address = ["-H", "127.0.0.1", "-P", str(self.server.getsockname()[1])] if args else []
            result = subprocess.run([BINARY, *address, *args], cwd=self.env["HOME"], env=self.env,
                                    capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=5)
            self.assertFalse(select.select([self.server], [], [], 0)[0], "Unexpected FTP connection")
            self.assertEqual(result.returncode, 0 if ok else 1, result)
            self.assertEqual(result.stderr if ok else result.stdout, "")
            text = (result.stdout if ok else result.stderr).strip()
            self.assertNotIn(MARKER, text)
            if exact:
                self.assertEqual(text, message)
            else:
                self.assertIn(message, text)

    def test_help_and_version(self):
        if sys.platform.startswith("linux"):
            self.check([], "--version", ok=True)
        for args in (["--help"], ["-h"], ["rm", "--help"]):
            self.check(args, "--version", ok=True)
        for args in (["--version"], ["-V"], ["-p", "--help", "--version"], ["--version", "--proxy-user", MARKER]):
            self.check(args, f"MiFTP v{VERSION}", ok=True, exact=True)

    def test_invalid_commands(self):
        self.check(["check-desktop", "unexpected"], "Usage: miftp check-desktop")
        for args in (["bogus"], ["--", "--help"]):
            self.check(args, "Unknown command")
        for args in (["--bogus"], ["rm", "--bogus"], [f"--pass={MARKER}", "ls"], ["ls", "-qv"]):
            self.check(args, "Unknown option")
        for cmd in ("gui", "tui", "ls", "mkdir", "rm", "sha256", "upload", "download", "bench"):
            usage = f"Usage: miftp {cmd}"
            extra = ["src", "dst", "extra"] if cmd in ("upload", "download", "bench") else ["a", "b"]
            self.check([cmd, *extra], usage)
            if cmd not in ("gui", "tui", "ls"):
                self.check([cmd], usage)
            if cmd in ("upload", "download"):
                self.check([cmd, "src"], usage)
        self.check(["rm", ""], "Usage: miftp rm")

    def test_batch_folder_option_is_specific_to_uploads(self):
        self.check(["--help"], "--batch-folders", ok=True)
        self.check(["--batch-folders", "download", "/files", "."], "applies only to upload")
        self.check(["--batch-folders", "ls"], "applies only to upload")

    def test_options_and_limits(self):
        self.check(["--transfer-type"], "--transfer-type")
        self.check(["--transfer-type", "not-a-mode", "ls"], "binary, ascii or auto")
        numbers = ("-j", "--workers", "-s", "--streams", "-c", "--chunk-mb", "--upload-limit",
                   "--download-limit", "--upload-workers", "--download-workers")
        paths = ("--host", "--ca-file", "--identity", "--known-hosts")
        for flag in (*numbers, *paths, "-H", "-u", "--user", "-p", "--pass", "--exclude", "--exclude-dirs"):
            self.check(["rm", flag], flag)
        for flag in paths:
            for value in ("--sftp", ""):
                self.check([flag, value, "ls"], flag)
        for flag in numbers:
            self.check([flag, "oops", "ls"], flag)
        for flag in ("-j", "-s", "-c"):
            self.check([flag, "0", "ls"], flag)
        for value in ("17592186044416", "18446744073709551616"):
            self.check(["-c", value, "ls"], "-c")
        for value in ("oops", "0", "17592186044416"):
            self.check(["bench", "/", value], "size_mb")
        for first, second in (("--skip", "--newer"), ("--resume", "--skip"), ("--newer", "--resume")):
            self.check([first, second, "upload", "src", "dst"], "--skip")


if __name__ == "__main__":
    unittest.main()
