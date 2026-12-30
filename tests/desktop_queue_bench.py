#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in X11 waiting-queue measurements. Uses the isolated desktop_listing_bench fixture.

    python3 tests/desktop_queue_bench.py ./miftp --files 1000000 --mode query

Use a private TMPDIR with 250 MB free at one million rows. No server is
started. The application clipboard belongs to an isolated Xvfb display.
Launches use the supplied binary order and compare rows with the first
launch. Each JSON line contains milliseconds and Linux memory in KiB.
Use --mode selection for range edits, or --mode both for both workflows.
query_reaction times the first visible count change. query also requires
the matching names and direction icons. A second search checks Escape.
cancel_pending indicates matching interim count pixels and no row icons
at the time of cancellation. Short queries may already have finished.
"""

import argparse
import json
import os
import re
import tempfile
from pathlib import Path
from time import perf_counter as now, sleep

from Xlib import X, XK
from Xlib.ext import xtest

from desktop_listing_bench import Window, desktop, ms

ROWS = (1, 609, 1245, 80)
NAMES = (5, 611, 210, 72)
STATUS = (4, 728, 310, 19)
COUNT = (605, 699, 240, 19)
ARROWS = (330, 611, 22, 72)


def fixture(file, count):
    row = (b'{"host":"127.0.0.1","port":21,"user":"anonymous","protocol":"ftp",'
           b'"upload":false,"local":"/home/%s","remote":"/%s","size":1024,"priority":2,'
           b'"paused":false,"started":false,"outcome":0,"verify":true,"policy":"resume"}')
    with file.open("xb") as out:
        out.write(b'{"version":1,"paused":false,"rows":[')
        for i in range(count):
            name = f"file-{i:07d}.".encode() + (b"z" if i % 3 else b"a")
            if i:
                out.write(b",")
            out.write(row % (name, name))
        out.write(b"]}")


class QueueWindow(Window):
    def launch(self):
        path = Path(self.env["XDG_CONFIG_HOME"]) / "miftp/queue.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        os.link(self.folder.parent / "queue.json", path)
        return super().launch()

    def keys(self, *names):
        codes = [self.x.keysym_to_keycode(XK.string_to_keysym(name)) for name in names]
        self.assertTrue(all(codes))
        for code in codes:
            xtest.fake_input(self.x, X.KeyPress, code)
        for code in reversed(codes):
            xtest.fake_input(self.x, X.KeyRelease, code)
        self.x.flush()

    def verify(self, tag, areas=(ROWS, STATUS)):
        for area in areas:
            pixels = self.pixels(area)
            previous = self.reference.setdefault((tag, area), pixels)
            self.assertTrue(previous == pixels, f"Different {area} on {tag}")

    def time_key(self, tag, *keys, repeat=1, area=STATUS):
        samples = []
        for i in range(repeat):
            old = self.pixels(area)
            start = now()
            self.keys(*keys)
            samples.append(ms(self.wait(lambda: self.pixels(area) != old) - start))
            self.verify((tag, i))
            sleep(.020)
        self.samples[tag] = samples

    def details(self, indices):
        # Read the diagnostics produced by Ctrl+C, including the selected
        # source basenames. Re-query until SDL processes the new command.
        self.keys("Control_L", "c")
        atom = self.x.intern_atom
        clipboard, target, prop = map(atom, ("CLIPBOARD", "UTF8_STRING", "MIFTP_TEST"))
        receiver = self.x.screen().root.create_window(0, 0, 1, 1, 0, X.CopyFromParent)
        try:
            def matches():
                receiver.convert_selection(clipboard, target, prop, X.CurrentTime)
                self.x.flush()
                self.wait(lambda: self.x.pending_events() > 0)
                event = self.x.next_event()
                if event.type != X.SelectionNotify or not event.property:
                    return False
                value = receiver.get_full_property(prop, target)
                names = re.findall(rb'file-(\d{7})\.[az]', value.value) if value else []
                return list(map(int, names)) == indices
            self.wait(matches)
        finally:
            receiver.destroy()

    def item_menu(self, tag, y, row):
        # A leaf has no external viewer. Check its identity and open the menu.
        self.click(71, y)
        self.move()
        sleep(.06)
        self.details([row])
        region = (110, 416, 166, 50)
        closed = self.pixels(region)
        self.move(71, y)
        start = now()
        xtest.fake_input(self.x, X.ButtonPress, 3)
        xtest.fake_input(self.x, X.ButtonRelease, 3)
        self.x.flush()
        opened = self.wait(lambda: self.pixels(region) != closed)
        self.samples[tag] = [ms(opened-start)]
        self.verify(tag, (region,))
        self.keys("Escape")
        self.wait(lambda: self.pixels(region) == closed)
        self.move()
        sleep(.06)

    def selection(self):
        self.time_key("short", "Shift_L", "Down", repeat=6)
        self.time_key("page", "Shift_L", "Page_Down", repeat=40)
        self.time_key("threshold", "Shift_L", "Down", repeat=12)
        self.time_key("beyond", "Shift_L", "Down", repeat=10)
        self.time_key("jump", "Shift_L", "End")
        self.time_key("shrink", "Shift_L", "Up", repeat=10)
        self.time_key("grow", "Shift_L", "Down", repeat=8)
        self.time_key("reset", "Home")
        self.time_key("clear_range", "Escape")

    def query(self, count):
        self.click(910, 708)
        self.move()
        sleep(.15)
        unfiltered, icons = self.pixels(NAMES), self.pixels(ARROWS)
        self.assertGreater(len(set(icons)), 4, "No visible queue direction icons")
        self.verify("unfiltered", (ROWS, COUNT))
        self.samples["before_query"] = self.memory()
        baseline_count = self.pixels(COUNT)
        start = now()
        self.keys("z")
        reacted = self.wait(lambda: self.pixels(COUNT) != baseline_count)
        self.samples["query_reaction"] = [ms(reacted-start)]
        pending_count = self.pixels(COUNT)
        # While the search is incomplete the queue can be empty. Do not
        # stop until all three direction icons and changed names appear.
        ready = self.wait(lambda: self.pixels(NAMES) != unfiltered and self.pixels(ARROWS) == icons)
        self.samples["query"] = [ms(ready-start)]
        self.verify("results", (ROWS, COUNT))
        self.samples["retained"] = self.memory()
        self.time_key("first", "Down", area=ROWS)
        self.item_menu("menu_first", 621, 1)
        self.time_key("extend_top", "Shift_L", "Down", repeat=2)
        self.details([1, 2, 4])
        self.time_key("last", "End", area=NAMES)
        last = count - 1 - int((count - 1) % 3 == 0)
        self.keys("Return")
        self.item_menu("menu_last", 672, last)
        self.time_key("extend_bottom", "Shift_L", "Up", repeat=2)
        self.details([last-3, last-1 if last % 3 == 2 else last-2, last])
        self.time_key("select_all", "Control_L", "a")
        self.details([3*(i//2)+1+i%2 for i in range(200)])
        self.time_key("clear_selection", "Escape")
        self.keys("Control_L", "f")
        self.keys("Escape")
        self.wait(lambda: self.pixels(NAMES) == unfiltered)
        self.verify("unfiltered", (ROWS, COUNT))
        self.click(910, 708)
        self.move()
        sleep(.15)
        self.keys("x")
        self.wait(lambda: self.pixels(COUNT) != baseline_count)
        self.samples["cancel_pending"] = self.pixels(ARROWS) != icons and self.pixels(COUNT) == pending_count
        start = now()
        self.keys("Escape")
        cleared = self.wait(lambda: self.pixels(COUNT) == baseline_count and self.pixels(ARROWS) == icons)
        self.samples["escape_query"] = [ms(cleared-start)]
        self.verify("unfiltered", (ROWS, COUNT))

    def run_checks(self, folder, count, mode, reference):
        self.samples, self.reference = {}, reference
        self.initialize(folder)
        self.samples["initial"] = self.memory()
        if mode != "query":
            old = self.pixels(ROWS)
            self.click(71, 621)
            self.move()
            self.wait(lambda: self.pixels(ROWS) != old)
            sleep(.10)
            self.selection()
        if mode != "selection":
            self.query(count)
        self.tool("key", "ctrl+q")
        self.assertEqual(self.app.wait(20), 0)
        return self.samples


def measure(args, root):
    folder = root / "files"
    folder.mkdir()
    fixture(root / "queue.json", args.files)
    baseline = {}
    for index, binary in enumerate(args.binaries):
        app = QueueWindow()
        try:
            desktop.BINARY = binary
            result = app.run_checks(folder, args.files, args.mode, baseline)
            print(json.dumps(dict(launch=index, binary=str(binary), files=args.files, **result)), flush=True)
        finally:
            app.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binaries", nargs="+", type=lambda arg: Path(arg).resolve())
    parser.add_argument("--files", type=int, default=100000)
    parser.add_argument("--mode", choices=["query", "selection", "both"], default="both")
    options = parser.parse_args()
    if not 1000 <= options.files <= 1000000 or any(not p.is_file() or not os.access(p, os.X_OK)
                                                    for p in options.binaries):
        parser.error("Supply executable binaries and 1,000 to 1,000,000 rows")
    with tempfile.TemporaryDirectory(prefix="miftp-queue-") as temp:
        measure(options, Path(temp))
