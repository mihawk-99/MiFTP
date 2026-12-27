#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the per-user installer in a disposable copy of the application."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP_ID = "io.github.mihawk99.MiFTP"
BINARY = os.environ.get("MIFTP_BIN", ROOT / "miftp")


class InstallerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.data = self.home / "desktop data"
        self.app = self.home / 'Portable MiFTP "Sol" $HOME'
        self.app.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), XDG_DATA_HOME=str(self.data),
                        XDG_CONFIG_HOME=str(self.home / "config"),
                        XDG_CACHE_HOME=str(self.home / "cache"), XDG_CURRENT_DESKTOP="",
                        DBUS_SESSION_BUS_ADDRESS="disabled:")
        shutil.copy2(ROOT / "install-desktop.sh", self.app)
        shutil.copytree(ROOT / "assets/sol", self.app / "assets/sol")
        self.binary = self.app / "miftp"

    def install(self):
        return subprocess.run(["bash", self.app / "install-desktop.sh"], cwd=self.home,
                              env=self.env, text=True, capture_output=True, timeout=15)

    def test_register_and_refresh(self):
        shutil.copy2(BINARY, self.binary)
        entry = self.data / "applications" / f"{APP_ID}.desktop"
        icons = self.data / "icons/hicolor"
        png = icons / "256x256/apps" / f"{APP_ID}.png"
        svg = icons / "scalable/apps" / f"{APP_ID}.svg"
        for _ in range(2):
            result = self.install()
            self.assertEqual(result.returncode, 0, result)
            self.assertEqual(entry.read_bytes(), (self.app / "MiFTP.desktop").read_bytes())
            self.assertTrue(os.access(self.app / "MiFTP.desktop", os.X_OK))
            self.assertIn(f"Icon={png}\n", entry.read_text())
            expected = str(self.binary).replace("%", "%%").replace('"', '\\\\"').replace("$", "\\\\$")
            self.assertIn(f'Exec="{expected}" gui\n', entry.read_text())
            self.assertIn("GenericName[fr]=Client FTP\n", entry.read_text())
            self.assertEqual(png.read_bytes(), (ROOT / "assets/sol/miftp.png").read_bytes())
            self.assertEqual(svg.read_bytes(), (ROOT / "assets/sol/miftp.svg").read_bytes())
            if shutil.which("desktop-file-validate"):
                subprocess.run(["desktop-file-validate", entry], check=True)
            png.write_bytes(b"stale")

    @unittest.skipUnless(shutil.which("gio"), "requires GIO desktop entry support")
    def test_launch_from_special_path(self):
        # GIO also resolves the executable before expanding percent field codes.
        # desktop-file-validate checks the syntax but never tries opening the entry.
        self.app = self.app.rename(self.app.with_name(self.app.name + " 100% = %f"))
        binary = self.app / "miftp"
        binary.write_text('#!/bin/sh\nprintf "%s\\n" "$0" "$@" > "$HOME/launched"\n')
        binary.chmod(0o755)
        result = self.install()
        self.assertEqual(result.returncode, 0, result)
        entry = self.data / "applications" / f"{APP_ID}.desktop"
        subprocess.run(["gio", "launch", entry], cwd=self.home, env=self.env, check=True, timeout=5)
        launched = self.home / "launched"
        for _ in range(50):
            if launched.exists() and launched.stat().st_size:
                break
            time.sleep(.05)
        self.assertEqual(launched.read_text().splitlines(), [str(binary), "gui"])

    def test_relative_install_with_cdpath(self):
        shutil.copy2(BINARY, self.binary)
        script = self.app.relative_to(self.home) / "install-desktop.sh"
        subprocess.run(["bash", script], cwd=self.home, env=dict(self.env, CDPATH="."),
                       check=True, capture_output=True, timeout=15)
        self.assertTrue((self.app / "MiFTP.desktop").is_file())

    def test_refuse_directory_instead_of_launcher(self):
        shutil.copy2(BINARY, self.binary)
        entry = self.data / "applications" / f"{APP_ID}.desktop"
        entry.mkdir(parents=True)
        self.assertNotEqual(self.install().returncode, 0)
        self.assertEqual(list(entry.iterdir()), [])
        self.assertFalse((self.data / "icons").exists())

    def test_refuse_empty_executable(self):
        self.binary.touch(mode=0o755)
        self.assertNotEqual(self.install().returncode, 0)
        self.assertFalse(self.data.exists())

    def test_refuse_incomplete_artwork_before_registration(self):
        shutil.copy2(BINARY, self.binary)
        for name in ("butterfly.png", "tide.png", "miftp.png", "miftp.svg"):
            with self.subTest(name=name):
                asset = self.app / "assets/sol" / name
                asset.unlink()
                result = self.install()
                self.assertNotEqual(result.returncode, 0, result)
                self.assertIn(name, result.stderr)
                self.assertFalse(self.data.exists())
                self.assertFalse((self.app / "MiFTP.desktop").exists())
                shutil.copy2(ROOT / "assets/sol" / name, asset)

    def test_refuse_missing_binary_or_relative_data_path(self):
        self.assertNotEqual(self.install().returncode, 0)
        self.assertFalse(self.data.exists())
        shutil.copy2(BINARY, self.binary)
        self.env["XDG_DATA_HOME"] = "relative"
        self.assertNotEqual(self.install().returncode, 0)
        self.assertFalse((self.home / "relative").exists())
        self.assertFalse((self.app / "MiFTP.desktop").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
