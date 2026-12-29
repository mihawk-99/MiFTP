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

    def test_transfer_type(self):
        self.start(1090, 720, 1)
        menu = ("F10", "Right", "Right", "Right", "End", "Up", "Right")
        self.key(*menu)
        binary = self.capture("transfer-binary")
        self.key("Home", "Return", "ctrl+q")
        self.assertEqual(self.app.wait(5), 0)
        settings = self.home / "cfg/miftp/desktop.json"
        self.assertEqual(json.loads(settings.read_text())["layout"]["transfer_type"], "Auto")
        self.launch()
        self.key(*menu)
        auto = self.capture("transfer-auto")
        self.assertIsNotNone(ImageChops.difference(binary, auto).crop((430, 138, 625, 225)).getbbox())
        # Choosing the middle row by mouse also persists across a restart.
        self.tool("mousemove", "--window", self.window, "495", "182", "click", "1")
        self.key("ctrl+q")
        self.assertEqual(self.app.wait(5), 0)
        self.assertEqual(json.loads(settings.read_text())["layout"]["transfer_type"], "Ascii")

    def test_remote_welcome(self):
        self.start(1024, 640, 1)
        self.key("Escape", "ctrl+shift+l")
        home = self.capture("welcome-compact")
        w, h = home.size

        def split_at(image):
            bars = [x for x in range(w // 3, 4 * w // 5)
                    if sum(image.getpixel((x, y)) == (18, 47, 98)
                           for y in range(h // 3, 2 * h // 3)) >= h // 5]
            self.assertTrue(bars, "Missing pane divider")
            return bars[len(bars) // 2]

        split = split_at(home)
        x = (w + split) // 2
        # The two ends of the button have a solid fill in every language.
        button = [y for y in range(h // 2, 3 * h // 4)
                  if all(home.getpixel((edge, y)) == (16, 46, 104) for edge in (x - 105, x + 105))]
        self.assertGreater(len(button), 18, "Missing Site Manager welcome button")
        self.tool("mousemove", "--window", self.window, str(x), str(button[len(button) // 2]), "click", "1")
        opened = self.capture("welcome-manager")
        self.assertIsNotNone(ImageChops.difference(home, opened).crop((160, 80, 315, 180)).getbbox(),
                             "The welcome button did not open Site Manager")
        self.key("Escape")
        self.tool("mousemove", "--window", self.window, str(split), str(h // 2),
                  "mousedown", "1", "sleep", ".08",
                  "mousemove", "--window", self.window, str(3 * w // 4), str(h // 2),
                  "sleep", ".08", "mouseup", "1")
        self.tool("mousemove", "--window", self.window, "8", str(h - 8))
        narrow = self.capture("welcome-narrow")
        self.assertGreater(split_at(narrow), split + 100)

    def test_keyboard_queue(self):
        w, h = self.start(1024, 640, 1)
        self.key("F6")  # Quickconnect to the local files
        local = self.capture("focus-local")
        self.key("F6")
        tabs = (0, h - 52, 330, h - 24)
        changed = lambda a, b, box: ImageChops.difference(a, b).crop(box).getbbox() is not None
        queue = self.capture("focus-queue", until=lambda im: changed(local, im, tabs))
        self.key("Right")
        failed = self.capture("focus-failed", until=lambda im: changed(queue, im, tabs))
        self.key("ctrl+f")
        self.tool("type", "sample")
        search = self.capture("queue-search", until=lambda im: changed(failed, im, (600, h - 52, w, h - 24)))
        self.assertFalse(changed(failed, search, (0, 0, w, h // 2)), "Ctrl+F opened file search")
        self.key("Escape", "alt+Down")
        self.capture("queue-filter-menu", until=lambda im: changed(failed, im, (w - 200, h - 110, w, h - 60)))
        self.key("Escape", "shift+F10")
        self.capture("queue-actions", until=lambda im: changed(failed, im, (100, h - 110, 250, h - 60)))
        self.key("Escape", "Left", "shift+F6", "ctrl+shift+n")
        self.tool("type", "back-in-files")
        self.key("Return")
        for _ in range(50):
            if (self.home / "back-in-files").is_dir():
                break
            time.sleep(.05)
        self.assertTrue((self.home / "back-in-files").is_dir())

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


class BrowserSelectionTest(DesktopTest):
    def launch(self):
        for name in ("Documents", "Downloads", "Projects"):
            (self.home / name).mkdir()
        return super().launch()

    def test_queue_paste(self):
        self.start(1600, 1000, 1)
        self.tool("key", "Escape", "Left", "d", "ctrl+c", "F6")
        self.capture("before-queue-paste")
        self.tool("key", "ctrl+v")
        self.capture("after-queue-paste")
        self.assertEqual(list(self.home.glob("Documents*")), [self.home / "Documents"])
        self.tool("key", "shift+F6", "ctrl+v")
        for _ in range(60):
            if len(list(self.home.glob("Documents*"))) > 1:
                break
            time.sleep(.05)
        self.capture("after-browser-paste")
        self.assertEqual(len(list(self.home.glob("Documents*"))), 2,
                         "Only the paste issued from the local pane should copy a folder")

    def test_folder_after_switching_tabs(self):
        self.start(1600, 1000, 1)
        self.tool("key", "Escape", "Left", "d", "d", "ctrl+End")
        self.capture("folder-caret")
        self.tool("key", "ctrl+t", "Escape", "Left", "p", "ctrl+shift+Tab")
        self.capture("folder-tabs")
        self.tool("key", "Return")
        self.capture("folder-opened")
        self.tool("key", "ctrl+shift+n")
        self.tool("type", "selection-check")
        self.tool("key", "Return")
        for _ in range(50):
            if (self.home / "Downloads/selection-check").is_dir():
                break
            time.sleep(.05)
        self.assertTrue((self.home / "Downloads/selection-check").is_dir())
        self.assertFalse((self.home / "Projects/selection-check").exists())
        self.assertFalse((self.home / "selection-check").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
