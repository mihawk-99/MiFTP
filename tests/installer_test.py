#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the per-user installer in a disposable copy of the application."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP_ID = "io.github.mihawk99.MiFTP"


class InstallerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.data = self.home / "desktop data"
        self.app = self.home / 'Portable MiFTP 100% "Sol" $HOME'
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
        shutil.copy2(os.environ.get("MIFTP_BIN", ROOT / "miftp"), self.binary)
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
            self.assertEqual(png.read_bytes(), (ROOT / "assets/sol/miftp.png").read_bytes())
            self.assertEqual(svg.read_bytes(), (ROOT / "assets/sol/miftp.svg").read_bytes())
            if shutil.which("desktop-file-validate"):
                subprocess.run(["desktop-file-validate", entry], check=True)
            png.write_bytes(b"stale")

    def test_refuse_missing_binary_or_relative_data_path(self):
        self.assertNotEqual(self.install().returncode, 0)
        self.assertFalse(self.data.exists())
        self.binary.touch(mode=0o755)
        self.env["XDG_DATA_HOME"] = "relative"
        self.assertNotEqual(self.install().returncode, 0)
        self.assertFalse((self.home / "relative").exists())
        self.assertFalse((self.app / "MiFTP.desktop").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
