#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Opt-in X11 desktop sort and refresh measurements.

Requires python-xlib, Pillow with XCB, Xvfb, xauth and xdotool. Use a
disposable TMPDIR with enough inodes for --files sparse files. No server
is contacted. The supplied binary paths run in argument order.

    python3 tests/desktop_listing_bench.py headers ./miftp --files 1000000
    python3 tests/desktop_listing_bench.py refresh ./miftp --files 1000000

Header timing ends on exact published rows. A separate File click follows
25 ms after each header press. Refresh status requests are spaced at least
25 ms apart. The longest gap includes the interval to the ready display.
The script reports measurements as JSON lines without speed thresholds.
"""

import argparse
import heapq
import json
import os
import tempfile
import zlib
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter as now, sleep

from Xlib import X, XK, display
from Xlib.ext import xtest

import accessibility_test as desktop

COLUMNS = {"Name": 47, "Size": 193, "Modified": 346, "Type": 270}
SORTS = ["Size", "Modified", "Type"]
# Private 1264 x 752 window, scale 1, two tree rows, log hidden.
MENU = (6, 33, 190, 100)
HEADERS = (3, 220, 444, 22)
ROWS = (3, 249, 444, 292)
LEAD = (25, 277, 300, 18)
SUMMARY = (3, 548, 295, 17)
CANCEL = (264, 36, 20, 21)
STATUS = (4, 728, 285, 20)
SIZE_HEADER = (150, 220, 80, 22)
SIZE_ROWS = (25, 275, 202, 240)


def size(i):
    return 100 + (i * 2654435761) % 1000003


def modified(i):
    return 1400000000 + (i * 659771921) % 500000003


def extension(i):
    return ("txt", "raw", "zip", "csv", "conf", "png", "html", "pdf")[i % 8]


def reference(count):
    # Keep the first page, plus the immediate predecessors of focus row 2
    # in each order. Reveal puts that row at the bottom after each sort.
    indices = set(range(20))
    for key in (size, modified, extension):
        target = key(2), 2
        earlier = ((key(i), i) for i in range(count) if (key(i), i) < target)
        indices.update(i for _, i in heapq.nlargest(16, earlier))
    return sorted(indices)


def populate(folder, indices, headers):
    folder.mkdir()
    for i in indices:
        suffix = extension(i) if headers else "txt"
        with (folder / f"project-{i:07d}.{suffix}").open("xb") as file:
            file.truncate(size(i))
            if headers:
                os.utime(file.fileno(), (modified(i),) * 2)


def ms(seconds):
    return round(seconds * 1000, 3)


class Window(desktop.DesktopTest):
    def launch(self):
        self.env["HOME"] = str(self.folder)
        cfg = Path(self.env["XDG_CONFIG_HOME"]) / "miftp" / "desktop.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"layout": {"log": False, "tree_height": 57},
                                   "bookmarks": [], "sites": []}))
        return super().launch()

    def assert_pixels(self, area, expected):
        self.assertTrue(self.pixels(area) == expected, f"Unexpected pixels in {area}")

    def wait(self, condition):
        start = now()
        while not condition():
            self.assertIsNone(self.app.poll())
            if now() - start > 12:
                self.fail("No matching visible response after 12 seconds")
            sleep(.001)
        return now()

    def pixels(self, area):
        return self.win.get_image(*area, X.ZPixmap, 0xffffffff).data

    def move(self, x=1000, y=12):
        xtest.fake_input(self.x, X.MotionNotify, x=x + self.bounds[0], y=y + self.bounds[1])
        self.x.flush()

    def click(self, x, y):
        self.move(x, y)
        xtest.fake_input(self.x, X.ButtonPress, 1)
        xtest.fake_input(self.x, X.ButtonRelease, 1)
        self.x.flush()

    def press(self, key):
        code = self.x.keysym_to_keycode(XK.string_to_keysym(key))
        xtest.fake_input(self.x, X.KeyPress, code)
        xtest.fake_input(self.x, X.KeyRelease, code)
        self.x.flush()

    def close_menu(self):
        self.press("Escape")
        self.wait(lambda: self.pixels(MENU) == self.closed)

    def initialize(self, folder):
        self.folder = folder
        self.assertEqual(self.start(1280, 800, 1), (1264, 752))
        os.environ["XAUTHORITY"] = self.env["XAUTHORITY"]
        self.x = display.Display(self.env["DISPLAY"])
        self.addCleanup(self.x.close)
        self.win = self.x.create_resource_object("window", int(self.window))
        self.tool("key", "Escape", "Left", "Home")
        self.move()
        sleep(.25)
        self.closed = self.pixels(MENU)
        self.click(17, 12)
        self.wait(lambda: self.pixels(MENU) != self.closed)
        sleep(.08)
        self.opened = self.pixels(MENU)
        self.close_menu()
        self.move()
        sleep(.06)

    def select_three(self):
        self.move()
        self.tool("key", "Home", "shift+Down", "shift+Down")
        sleep(.12)
        return self.pixels(ROWS), self.pixels(SUMMARY)

    def calibrate_sort(self, target, summary):
        old = self.pixels(LEAD)
        self.click(COLUMNS[target], 232)
        self.wait(lambda: self.pixels(LEAD) != old)
        self.move()
        sleep(.08)
        self.assert_pixels(SUMMARY, summary)
        page, lead = self.pixels(ROWS), self.pixels(LEAD)
        self.click(17, 12)
        self.wait(lambda: self.pixels(MENU) == self.opened)
        unfocused = self.pixels(ROWS)
        unfocused_lead = self.pixels(LEAD)
        self.close_menu()
        return page, lead, unfocused, unfocused_lead, self.pixels(HEADERS)

    def memory(self):
        # Outside the timers. Include only the application's resident pages.
        try:
            entries = Path(f"/proc/{self.app.pid}/smaps_rollup").read_text().splitlines()
            fields = {line.split()[0]: int(line.split()[1]) for line in entries[1:]
                      if line.startswith(("Rss:", "Private_Clean:", "Private_Dirty:"))}
            return dict(rss_kib=fields["Rss:"],
                        private_kib=fields["Private_Clean:"] + fields["Private_Dirty:"])
        except (OSError, KeyError):
            return {}

    def timed_tabs(self, expected):
        # Compare the tab strip and the first visible filenames, including
        # the original range after the new tabs have been closed.
        strip = (1, 114, 1150, 25)
        self.tool("key", "Escape", "Left", "Home")
        first, summary = self.select_three()
        before = self.memory()
        times = []
        for stage, key, count in (("open", "t", 4), ("switch", "Tab", 5), ("close", "w", 4)):
            for index in range(count):
                old = self.pixels(strip)
                control = self.x.keysym_to_keycode(XK.XK_Control_L)
                code = self.x.keysym_to_keycode(XK.string_to_keysym(key))
                start = now()
                xtest.fake_input(self.x, X.KeyPress, control)
                xtest.fake_input(self.x, X.KeyPress, code)
                xtest.fake_input(self.x, X.KeyRelease, code)
                xtest.fake_input(self.x, X.KeyRelease, control)
                self.x.flush()
                visible = self.wait(lambda: self.pixels(strip) != old)
                sleep(.04)
                page = (self.pixels(strip), self.pixels((3, 279, 140, 204)), self.pixels(SUMMARY))
                self.assertTrue(expected.setdefault((stage, index), page) == page,
                                f"Different visible tab or selection at {stage} {index}")
                times.append(dict(stage=stage, index=index, ms=ms(visible-start)))
            if stage == "open":
                opened = self.memory()
        self.assert_pixels(ROWS, first)
        self.assert_pixels(SUMMARY, summary)
        return dict(before=before, opened=opened, closed=self.memory(), actions=times)

    def timed_sort(self, source, target, expected, summary):
        page, lead, unfocused, unfocused_lead, heading = expected
        self.assertTrue(self.pixels(LEAD) != lead, 'Sort would leave the first row unchanged')
        start = now()
        self.click(COLUMNS[target], 232)
        sent = sorted_at = menu_at = None
        while not (sorted_at and menu_at):
            tick = now()
            if tick - start > 12:
                self.fail(f"{source} to {target} failed to show the expected page or File menu. "
                          f"Menu shown={menu_at is not None}, rows shown={sorted_at is not None}, "
                          f"matched first={self.pixels(LEAD) in (lead, unfocused_lead)}, "
                          f"matched selection={self.pixels(SUMMARY)==summary}, "
                          f"matched header={self.pixels(HEADERS)==heading}, "
                          f"actual={zlib.crc32(self.pixels(ROWS))}, "
                          f"expected={zlib.crc32(page)} or {zlib.crc32(unfocused)}")
            if not sent and tick - start >= .025:
                sent = tick
                self.click(17, 12)
            # A file-menu click during the sort can publish the new
            # order and move focus in the same frame. Check the whole
            # page in either state even if no focused frame was drawn.
            if (not sorted_at and self.pixels(LEAD) in (lead, unfocused_lead)
                    and self.pixels(ROWS) in (page, unfocused)):
                sorted_at = now()
            if sent and not menu_at and self.pixels(MENU) == self.opened:
                menu_at = now()
            if not (sorted_at and menu_at):
                sleep(.001)
        self.assert_pixels(SUMMARY, summary)
        self.assert_pixels(ROWS, unfocused)
        self.close_menu()
        self.assert_pixels(ROWS, page)
        self.assert_pixels(HEADERS, heading)
        return dict(source=source, target=target, sorted_ms=ms(sorted_at-start),
                    menu_delay_ms=ms(sent-start), menu_ms=ms(menu_at-sent), page=zlib.crc32(page))

    def warm_refresh(self):
        old = self.pixels(SIZE_ROWS)
        self.click(COLUMNS["Size"], 232)
        self.wait(lambda: self.pixels(SIZE_ROWS) != old)
        self.move()
        sleep(.08)
        self.heading = self.pixels(SIZE_HEADER)
        self.pages = [self.pixels(SIZE_ROWS), None]
        self.idle = self.pixels(CANCEL)
        self.press("F5")
        self.wait(lambda: self.pixels(CANCEL) != self.idle)
        sleep(.015)
        self.reading = self.pixels(STATUS)
        self.move(274, 47)
        self.wait(lambda: self.pixels(STATUS) != self.reading)
        self.hover = self.pixels(STATUS)
        self.assertTrue(self.pixels(CANCEL) != self.idle, "Use a larger fixture for the busy indicator")
        self.move()
        self.wait(lambda: self.pixels(STATUS) == self.reading)
        self.wait(lambda: self.pixels(CANCEL) == self.idle)
        self.assert_pixels(SIZE_ROWS, self.pages[0])

    def timed_refresh(self, trial):
        self.move()
        sleep(.1)
        self.assert_pixels(SIZE_ROWS, self.pages[trial % 2])
        marker = self.folder / "newfile.txt"
        if marker.exists():
            marker.unlink()
        else:
            marker.touch()
        start = now()
        self.press("F5")
        busy = self.wait(lambda: self.pixels(STATUS) == self.reading and self.pixels(CANCEL) != self.idle)
        next_move = busy + .010
        responses = []
        pending = None
        while True:
            tick = now()
            if tick - start > 12:
                self.fail("Refresh did not finish")
            if not pending and tick >= next_move:
                pending = tick
                if len(responses) % 2:
                    expected = self.reading
                    self.move()
                else:
                    expected = self.hover
                    self.move(274, 47)
            status = self.pixels(STATUS)
            if self.pixels(CANCEL) == self.idle:
                break
            if pending and status == expected:
                responses.append(now())
                next_move = pending + .025
                pending = None
            sleep(.001)
        ready = now()
        self.assertTrue(responses, "Use more files for visible status changes")
        self.assert_pixels(SIZE_HEADER, self.heading)
        page = self.pixels(SIZE_ROWS)
        phase = (trial + 1) % 2
        if self.pages[phase] is None:
            self.pages[phase] = page
        self.assertTrue(page == self.pages[phase], 'Wrong refreshed page')
        self.assertTrue(page != self.pages[1-phase], 'No updated page')
        clicked = now()
        self.click(17, 12)
        opened = self.wait(lambda: self.pixels(MENU) == self.opened)
        self.close_menu()
        visible = [busy, *responses, ready]
        gap = max(b - a for a, b in zip(visible, visible[1:]))
        return dict(refresh_ms=ms(ready-start), busy_ms=ms(busy-start), responses=len(responses),
                    longest_gap_ms=ms(gap), pending_ms=ms(ready-pending) if pending else None,
                    menu_ms=ms(opened-clicked), page=zlib.crc32(page))


@contextmanager
def session(folder, binary):
    app = Window()
    old_binary = desktop.BINARY
    old_auth = os.environ.get("XAUTHORITY")
    try:
        desktop.BINARY = binary
        app.initialize(folder)
        yield app
        app.tool("key", "ctrl+q")
        app.assertEqual(app.app.wait(10), 0)
    finally:
        app.doCleanups()
        desktop.BINARY = old_binary
        if old_auth is None:
            os.environ.pop("XAUTHORITY", None)
        else:
            os.environ["XAUTHORITY"] = old_auth


def benchmark(args, root):
    headers = args.mode == "headers"
    expected = {}
    if headers:
        populate(root / "small", reference(args.files), True)
        with session(root / "small", args.reference) as app:
            initial, summary = app.select_three()
            for column in SORTS:
                app.assertTrue(app.select_three() == (initial, summary), 'Initial selection changed')
                for source, target in [("Name", column), (column, "Name")]:
                    expected[source, target] = app.calibrate_sort(target, summary)
    populate(root / "files", range(args.files), headers)
    phases = {}
    for launch, binary in enumerate(args.binaries):
        with session(root / "files", binary) as app:
            if args.mode == "tabs":
                for trial in range(args.rounds):
                    print(json.dumps(dict(binary=str(binary), files=args.files, launch=launch, trial=trial,
                                          **app.timed_tabs(phases))), flush=True)
                continue
            if not headers:
                app.warm_refresh()
            for trial in range(args.rounds):
                info = dict(binary=str(binary), files=args.files, launch=launch, trial=trial)
                if not headers:
                    row = app.timed_refresh(trial)
                    page = app.pages[(trial + 1) % 2]
                    app.assertTrue(phases.setdefault(trial % 2, page) == page, "Refresh pages differ")
                    print(json.dumps(dict(**info, **row)), flush=True)
                    continue
                offset = trial % len(SORTS)
                for column in SORTS[offset:] + SORTS[:offset]:
                    app.assertTrue(app.select_three() == (initial, summary), 'Initial selection changed')
                    baseline = app.memory()
                    for source, target in [("Name", column), (column, "Name")]:
                        row = app.timed_sort(source, target, expected[source, target], summary)
                        sleep(.1)
                        print(json.dumps(dict(**info, **row, before=baseline, retained=app.memory())), flush=True)
        (root / "files" / "newfile.txt").unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=["headers", "refresh", "tabs"])
    parser.add_argument("binaries", nargs="+", type=lambda arg: Path(arg).resolve())
    parser.add_argument("--reference", type=lambda arg: Path(arg).resolve(), help="default is the first binary")
    parser.add_argument("--files", type=int, default=100000)
    parser.add_argument("--rounds", type=int, default=3)
    options = parser.parse_args()
    if not 50000 <= options.files <= 1000000 or options.rounds < 1:
        parser.error("Use 50,000–1,000,000 files and at least one round")
    options.reference = options.reference or options.binaries[0]
    if any(not p.is_file() or not os.access(p, os.X_OK) for p in [options.reference, *options.binaries]):
        parser.error("Supply executable MiFTP binary paths")
    with tempfile.TemporaryDirectory(prefix="miftp-listing-") as directory:
        benchmark(options, Path(directory))
