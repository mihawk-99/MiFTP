#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Measure visible file-row hover and context menu response on a private X11 display."""

import json
import os
import statistics
import tempfile
import time
import unittest
from pathlib import Path

from PIL import ImageGrab
from accessibility_test import DesktopTest


class PointerResponse(DesktopTest):
    def launch(self):
        self.env["HOME"] = str(self.files)
        cfg = Path(self.env["XDG_CONFIG_HOME"]) / "miftp" / "desktop.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"layout": {"log": False, "tree_height": 57},
                                  "bookmarks": [], "sites": []}))
        return super().launch()

    def test_pointer(self):
        tree = tempfile.TemporaryDirectory(prefix="miftp-pointer-")
        self.addCleanup(tree.cleanup)
        self.files = Path(tree.name)
        count = int(os.getenv("MIFTP_RESPONSE_FILES", "8192"))
        self.assertTrue(128 <= count <= 1000000)
        for index in range(count):
            name = f"project-{index:07d}.txt"
            with (self.files / name).open("xb"):
                pass
        _, h = self.start(1280, 800, 1)
        x, y = self.bounds[:2]
        # Only compare the filename at the left of the status bar. Exercise
        # two different rows with the same hint, including the selected one.
        status = (x + 2, y + h - 26, x + 180, y + h - 2)
        popup = (x + 109, y + 332, x + 296, y + 387)

        def pixels(rect=status):
            return ImageGrab.grab(bbox=rect, xdisplay=self.env["DISPLAY"]).tobytes()

        def point(row):
            # Menu, toolbar and quickconnect occupy 113 px. The path,
            # two tree lines and splitter add 102 px above the list.
            row_y = 215 + 58 + int((row + .5) * 25.6)
            self.tool("mousemove", "--window", self.window, "93", str(row_y))

        def elapsed(started, rect, target):
            while pixels(rect) != target:
                self.assertIsNone(self.app.poll())
                if time.perf_counter_ns() - started > 5_000_000_000:
                    self.fail("No matching visible response after five seconds")
            return round((time.perf_counter_ns() - started) / 1e6, 3)

        def menu_times():
            # Calibrate from an open menu. The sampled caption area lies
            # below the clicked row so its selection alone cannot pass.
            self.tool("click", "3")
            time.sleep(.35)
            opened = pixels(popup)
            self.tool("key", "Escape")
            time.sleep(.35)
            closed = pixels(popup)
            self.assertNotEqual(opened, closed, "Expected a visible file context menu")
            samples = []
            for _ in range(8):
                self.assertEqual(pixels(popup), closed)
                started = time.perf_counter_ns()
                try:
                    self.tool("mousedown", "3")
                    samples.append(elapsed(started, popup, opened))
                finally:
                    self.tool("mouseup", "3")
                self.tool("key", "Escape")
                elapsed(time.perf_counter_ns(), popup, closed)
            return samples

        old = os.environ.get("XAUTHORITY")
        try:
            os.environ["XAUTHORITY"] = self.env["XAUTHORITY"]
            self.tool("key", "Escape", "Left", "Home")
            expected = []
            for row in (0, 1):
                point(row)
                time.sleep(.35)
                expected.append(pixels())
            self.assertNotEqual(*expected, "The two rows need distinct visible status labels")
            values = []
            for n in range(24):
                row = n % 2
                self.assertIsNone(self.app.poll())
                self.assertEqual(pixels(), expected[1-row])
                started = time.perf_counter_ns()
                point(row)
                values.append(elapsed(started, status, expected[row]))
            top = menu_times()
            self.tool("key", "ctrl+End")
            time.sleep(.35)
            point(0)
            time.sleep(.35)
            self.assertNotIn(pixels(), expected, "Scroll to the end before measuring the last page")
            end = menu_times()
            print(json.dumps({"files": count, "median_ms": round(statistics.median(values), 3),
                              "max_ms": max(values), "ms": values, "menu_top_ms": top,
                              "menu_end_ms": end}))
            self.tool("key", "ctrl+q")
            self.assertEqual(self.app.wait(10), 0)
        finally:
            if old is None:
                os.environ.pop("XAUTHORITY", None)
            else:
                os.environ["XAUTHORITY"] = old


if __name__ == "__main__":
    unittest.main()
