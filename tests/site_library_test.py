#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the actual Site Manager on an authenticated, transient Xvfb display."""

import json
import time
import unittest

from PIL import ImageChops

from accessibility_test import DesktopTest


class SiteLibraryTest(DesktopTest):
    def launch(self):
        self.config = self.home / "cfg/miftp/desktop.json"
        if not self.config.exists():
            self.config.parent.mkdir(parents=True)
            sites = [dict(name="Delete", host=f"node{i}.invalid", folder="Work/Projects",
                          favorite=False, user="tester") for i in range(12)]
            sites.append(dict(name="Archive", host="archive.invalid", user="reader"))
            self.config.write_text(json.dumps(dict(layout={}, sites=sites, bookmarks=[])))
        return super().launch()

    def click(self, x, y):
        # Coordinates are relative to the centered 876 x 565 logical dialog.
        self.tool("mousemove", "--window", self.window, str(int(self.x + x)), str(int(self.y + y)),
                  "click", "1")
        time.sleep(.1)

    def key(self, *keys):
        self.tool("key", *keys)
        time.sleep(.1)

    def quit_and_read_sites(self):
        self.key("ctrl+q")
        self.assertEqual(self.app.wait(5), 0)
        return json.loads(self.config.read_text())["sites"]

    def test_search_and_favorites(self):
        width, height = self.start(1600, 1000, 1)
        self.x, self.y = (width - 876) / 2, (height - 565) / 2
        self.key("Escape", "ctrl+shift+l", "ctrl+s")
        root = self.capture("sites-root")
        self.click(75, 190)  # Work
        self.click(75, 190)  # Projects
        nested = self.capture("sites-nested")
        self.assertIsNotNone(ImageChops.difference(root, nested).getbbox())
        self.click(245, 478)  # Next page
        self.key("ctrl+f")
        self.tool("type", "node1")
        self.capture("sites-search")
        self.key("Down", "Down", "Return")  # node1, node10, node11
        self.capture("sites-selected")
        self.click(776, 22)  # Favorite
        self.click(479, 22)
        self.key("ctrl+a")
        self.tool("type", "Work/Design")
        self.capture("sites-edited")
        self.key("ctrl+s")
        saved = self.quit_and_read_sites()
        self.assertEqual(len(saved), 13)
        self.assertEqual([s["host"] for s in saved if s["favorite"]], ["node11.invalid"])
        self.assertEqual(saved[11]["folder"], "Work/Design")
        self.assertEqual(saved[11]["name"], "Delete")
        self.assertEqual(saved[10]["folder"], "Work/Projects")
        self.launch()
        self.key("Escape", "ctrl+s")
        self.click(199, 143)  # Favorites
        self.capture("sites-favorites")
        self.click(81, 190)
        self.click(132, 480)  # Remove twice
        self.capture("sites-removal")
        self.click(132, 480)
        self.key("Escape")
        retained = self.quit_and_read_sites()
        self.assertEqual([s["host"] for s in retained],
                         [s["host"] for s in saved if s["host"] != "node11.invalid"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
