#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Configure conflict rules on a private display, then read saved settings."""

import json
import time
import unittest

from accessibility_test import DesktopTest


class RuleEditor(DesktopTest):
    def click(self, x, y):
        self.tool("mousemove", "--window", self.window, str(round(self.x + x * self.scale)),
                  str(round(self.y + y * self.scale)), "click", "1")
        time.sleep(.07)

    def key(self, *keys):
        self.tool("key", *keys)
        time.sleep(.08)

    def check_editor(self, width, height, french):
        w, h = self.start(width, height, 1)
        self.scale = min(w / 960, h / 636, 1)
        self.x, self.y = w / 2 - 263 * self.scale, h / 2 - 288 * self.scale
        self.key("Escape")
        if french:
            self.key("ctrl+shift+l")
        self.key("F10", "Right", "Right", "Right", "End", "Return")
        self.click(480, 73)
        self.click(339, 203)
        self.key("ctrl+a")
        self.tool("type", "*.JpG")
        self.key("Tab")
        self.tool("type", "128")
        self.key("Tab")
        self.tool("type", "2048")
        self.key("Tab")
        self.tool("type", "15")
        self.click(472, 383)
        self.click(301, 270)
        self.click(339, 203)
        self.key("ctrl+a")
        self.tool("type", "work-*.log")
        self.click(440, 270)
        self.click(223, 201)
        self.capture("rules-fr" if french else "rules")
        self.key("Escape", "ctrl+q")
        self.assertEqual(self.app.wait(5), 0)
        f = json.loads((self.home / "cfg/miftp/desktop.json").read_text())["filters"]
        self.assertEqual(f["fallback"], "ask")
        other, photo = f["rules"]
        self.assertFalse(other["enabled"])
        self.assertEqual(other["mask"], "work-*.log")
        self.assertEqual(photo, dict(enabled=True, mask="*.JpG", minimum=128, maximum=2048, days=15, action="copy"))

    def test_rules(self):
        self.check_editor(1080, 760, False)

    def test_compact_french_rules(self):
        self.check_editor(800, 480, True)


if __name__ == "__main__":
    unittest.main()
