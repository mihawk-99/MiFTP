#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the release checks without downloading a runtime or running a desktop."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import build
import verify


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="MiFTP test ")
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.image = self.work / "MiFTP.AppImage"
        self.image.touch()
        self.prefix = self.work / "squashfs-root/usr"
        build.stage(self.prefix, self.image)
        build.copy(build.ROOT / "packaging/update.py", self.prefix / "share/miftp/update.py")
        self.launcher = self.prefix.parent / "AppRun"
        self.launcher.symlink_to("usr/bin/miftp")
        self.library = self.prefix / "lib/libexample.so.1"
        build.copy(self.image, self.library)
        manifest = self.prefix / "share/licenses/miftp/libraries.sha256"
        manifest.write_text(f"{build.sha256(self.library)}  {self.library.name}\n")
        self.help = f"MiFTP v{build.VERSION} — FTP\n  --ftps\n  --sftp\n"
        self.loader = (f"libexample.so.1 => {self.library} (0x0123)\n"
                       "libc.so.6 => /usr/lib/libc.so.6 (0x0456)\n")

    def output(self, args, **kwargs):
        if args[0] == "ldd":
            self.assertEqual(args[1], (self.prefix / "bin/miftp").resolve())
            return self.loader
        if args[-1] == "--help":
            return self.help
        if args[-1] == "--appimage-extract":
            return ""  # Already staged in setUp.
        return self.check_output(args, **kwargs)

    def check(self):
        self.check_output = verify.subprocess.check_output
        with patch.object(verify.subprocess, "check_output", self.output), patch("builtins.print"):
            verify.verify(self.image, self.work)

    def test_bundle_in_directory_with_spaces(self):
        self.check()

    def test_refuse_unexpected_launcher(self):
        self.launcher.unlink()
        self.launcher.symlink_to(self.image)
        with self.assertRaisesRegex(RuntimeError, "AppRun"):
            self.check()

    def test_refuse_stale_binary(self):
        self.help = self.help.replace(f"v{build.VERSION}", "v0.0.0")
        with self.assertRaisesRegex(RuntimeError, "version"):
            self.check()

    def test_require_explicit_ftps_option(self):
        self.help = self.help.replace("--ftps", "--ftps-implicit")
        with self.assertRaisesRegex(RuntimeError, "protocol"):
            self.check()

    def test_refuse_partial_bundle(self):
        self.loader += "libssh2.so.1 => /usr/lib/libssh2.so.1 (0x0789)\n"
        with self.assertRaisesRegex(RuntimeError, "libssh2"):
            self.check()

    def test_require_complete_inventory(self):
        self.loader += f"libextra.so.1 => {self.prefix}/lib/libextra.so.1 (0x0789)\n"
        with self.assertRaisesRegex(RuntimeError, "inventory"):
            self.check()


if __name__ == "__main__":
    unittest.main()
