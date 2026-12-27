#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Keyboard-only first launch and editing on a private virtual display."""

import json
import time
import unittest

from PIL import ImageChops

from accessibility_test import DesktopTest


class FirstLaunchTest(DesktopTest):
    def key(self, *keys):
        self.tool("key", *keys)
        time.sleep(.1)

    def test_menus(self):
        self.start(1024, 640, 1)
        initial = self.capture("welcome-en")
        self.key("F10")
        menu = self.capture("keyboard-file")
        self.assertIsNotNone(ImageChops.difference(initial, menu).crop((0, 26, 275, 182)).getbbox(),
                             "F10 did not open the File menu")
        self.key("Right", "Right", "Home", "Return")
        french = self.capture("welcome-fr")
        self.assertIsNotNone(ImageChops.difference(initial, french).crop((0, 0, 400, 25)).getbbox())
        self.key("alt+Down")
        self.capture("keyboard-protocol")
        self.key("End", "Return")
        secure = self.capture("welcome-sftp")
        self.assertIsNotNone(ImageChops.difference(secure, french).crop((760, 65, 884, 100)).getbbox())
        self.key("ctrl+q")
        self.assertEqual(self.app.wait(5), 0)
        config = json.loads((self.home / "cfg/miftp/desktop.json").read_text())
        self.assertTrue(config["layout"]["french"])

    def test_masked_clipboard(self):
        self.start(1600, 1000, 1)
        self.tool("type", "public")
        self.key("ctrl+a", "ctrl+c", "Tab", "Tab")
        self.tool("type", "sample-secret")
        self.key("ctrl+shift+Left", "ctrl+c", "ctrl+x")
        self.capture("masked-selection")
        self.key("Escape", "Left", "ctrl+shift+n", "ctrl+v", "Return")
        for _ in range(50):
            if (self.home / "public").is_dir():
                break
            time.sleep(.05)
        self.assertTrue((self.home / "public").is_dir())
        self.assertFalse((self.home / "sample-secret").exists())

    def test_select_range(self):
        self.start(1600, 1000, 1)
        self.key("Escape", "Left", "ctrl+shift+n")
        self.tool("type", "project-alpha")
        self.key("ctrl+shift+Left")
        self.capture("selected-suffix")
        self.tool("type", "beta")
        self.key("Return")
        for _ in range(50):
            if (self.home / "project-beta").is_dir():
                break
            time.sleep(.05)
        self.assertTrue((self.home / "project-beta").is_dir())


if __name__ == "__main__":
    unittest.main(verbosity=2)
