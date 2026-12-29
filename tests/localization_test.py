#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Switch desktop languages and restart in an isolated home and X display."""

import json
import time
import unittest

from PIL import ImageChops

from accessibility_test import DesktopTest


class LocalizationTest(DesktopTest):
    def launch(self):
        (self.home / "Delete").mkdir(exist_ok=True)
        return super().launch()

    def quit_and_check(self, french):
        self.tool("key", "ctrl+q")
        self.assertEqual(self.app.wait(5), 0)
        settings = json.loads((self.home / "cfg/miftp/desktop.json").read_text())
        self.assertIs(settings["layout"]["french"], french)

    def test_language(self):
        self.start(1024, 640, 1)
        self.tool("key", "Escape")
        english = self.capture("en")
        self.tool("key", "ctrl+shift+l")
        french = self.capture("fr")
        menu = (0, 0, 500, 25)
        self.assertIsNotNone(ImageChops.difference(english, french).crop(menu).getbbox())
        # The name column contains the literal folder "Delete". The adjacent
        # type column changes from Directory to Dossier on this compact display.
        difference = ImageChops.difference(english, french)
        self.assertIsNone(difference.crop((14, 342, 120, 413)).getbbox())
        self.assertIsNotNone(difference.crop((220, 342, 285, 413)).getbbox())
        self.tool("key", "F1")
        self.capture("fr-shortcuts")
        self.tool("key", "Escape", "Left", "ctrl+shift+n")
        dialog = self.capture("fr-create")
        self.assertIsNotNone(ImageChops.difference(french, dialog).crop((300, 185, 712, 413)).getbbox(),
                             "The French folder dialog never appeared")
        self.tool("key", "Return")
        for _ in range(60):
            if (self.home / "Nouveau dossier").is_dir():
                break
            time.sleep(.05)
        self.assertTrue((self.home / "Nouveau dossier").is_dir())
        self.quit_and_check(True)
        self.launch()
        self.tool("key", "Escape")
        restarted = self.capture("fr-restarted")
        self.assertIsNone(ImageChops.difference(french, restarted).crop(menu).getbbox())
        self.tool("mousemove", "--window", self.window, "155", "11", "click", "1")
        self.capture("fr-view")
        self.tool("key", "Down", "Return")
        self.tool("mousemove", "--window", self.window, "800", "550")
        restored = self.capture("en-restored")
        self.assertIsNone(ImageChops.difference(english, restored).crop(menu).getbbox())
        self.assertTrue((self.home / "Delete").is_dir())
        self.quit_and_check(False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
