#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Run ordered conflict rules against both sides of a desktop transfer."""

import json
import logging
import subprocess
import time
import unittest

import queue_lifecycle_test as queue
from pyftpdlib.log import config_logging
from restart_test import wait_for, stop

RULES = dict(fallback="overwrite", rules=[
    dict(mask="*.log", action="skip", maximum=3),
    dict(mask="*.log", action="overwrite"),
    dict(mask="*.jpg", action="copy"),
    dict(mask="*.db", action="newer"),
    dict(mask="*.dat", action="resume"),
    dict(mask="*", days=7, action="skip"),
])


class RuleTests(unittest.TestCase):
    def setUp(self):
        config_logging(level=logging.ERROR)
        self.q = queue.DesktopQueue()
        self.addCleanup(self.q.doCleanups)
        self.q.setUp()
        self.q.workers = 3

    def run_batch(self, upload, folder=False):
        q = self.q
        source, target = (q.local, q.remote) if upload else (q.remote, q.local)
        if folder:
            source, target = source / "set" / "nested", target / "set" / "nested"
            for path in (source, target):
                path.mkdir(parents=True)
            q.env["SDL_VIDEO_DRIVER"] = "x11"
        files = {
            "small.LOG": (b"old", b"old"),
            "big.log": (b"larger", b"new"),
            "take.jpg": (b"keep", b"keep"),
            "take (1).jpg": (None, b"new"),
            "older.db": (b"overwrite", b"new"),
            "later.db": (b"later", b"later"),
            "almost.dat": (b"ne", b"new"),
            "recent.txt": (b"keep", b"keep"),
            "default.txt": (b"overwrite", b"new"),
        }
        rows = []
        for name, (old, expected) in files.items():
            q.put(source / name, b"new", 1700000000)
            if old is not None:
                stamp = 1750000000 if name == "later.db" else int(time.time()) if name == "recent.txt" else 1500000000
                q.put(target / name, old, stamp)
            rows.append(q.item(name, upload=upload, policy="overwrite", verify=False, size=3, filters=RULES, origin=dict(dir=False)))
        listings = []
        q.before_list = listings.append
        if folder:
            q.save(q.item("set", upload=upload, policy="overwrite", verify=False, filters=RULES, origin=dict(dir=True)))
        else:
            q.save(*rows)
        q.start()
        try:
            if folder:
                window = subprocess.check_output(["xdotool", "search", "--sync", "--onlyvisible", "--name", "^MiFTP$"],
                                                 timeout=6, text=True).splitlines()[-1]
                # Only the folder merge needs explicit confirmation.
                wait_for(q.child, lambda: len(listings) >= (2 if upload else 1), "live listing", timeout=4)
                time.sleep(.35)
                subprocess.run(["xdotool", "windowfocus", window, "key", "Return"], check=True)
            def complete():
                rows = json.loads(q.queue.read_text())["rows"]
                return rows and all(r["outcome"] for r in rows)
            wait_for(q.child, complete, "all conflict decisions", timeout=7)
        except AssertionError as error:
            raise AssertionError((str(error), q.queue.read_text()[:1300], sorted(p.name for p in target.iterdir()))) from error
        finally:
            stop(q.child)
        saved = list(q.saved().values())
        self.assertFalse(any(r["outcome"] == 4 for r in saved), saved)
        self.assertEqual(set(p.name for p in target.iterdir()), set(files) | {"take (2).jpg"})
        for name, (_, expected) in files.items():
            self.assertEqual((target / name).read_bytes(), expected, name)
        self.assertEqual((target / "take (2).jpg").read_bytes(), b"new")

    def test_upload(self):
        self.run_batch(True)

    def test_download(self):
        self.run_batch(False)

    def test_folder_upload(self):
        self.run_batch(True, True)

    def test_folder_download(self):
        self.run_batch(False, True)

    def recover(self, upload, changed=False):
        q = self.q
        source, target = (q.local, q.remote) if upload else (q.remote, q.local)
        for folder in (source, target):
            (folder / "set/data").mkdir(parents=True)
        q.put(source / "set/data/photo.jpg", b"source", 1700000000)
        q.put(target / "set/data/photo.jpg", b"original", 1500000000)
        q.put(source / "set/data/a.log", b"changed", 1700000000)
        q.put(target / "set/data/a.log", b"old", 1500000000)
        copy = target / "set/data/photo (2).jpg"
        if changed:
            q.put(copy, b"changed by another writer", 1500000000)
        q.save(q.item("set", upload=upload, policy="overwrite", verify=False, filters=RULES,
                      started=True, scanned=True, children=[
                          dict(name="data/photo.jpg", size=6, copy_number=2),
                          dict(name="data/a.log", size=7)]))
        q.finish()
        self.assertEqual((target / "set/data/photo.jpg").read_bytes(), b"original")
        self.assertEqual((target / "set/data/a.log").read_bytes(), b"old")
        self.assertEqual(copy.read_bytes(), b"changed by another writer" if changed else b"source")
        self.assertEqual(q.saved()["set"]["outcome"], 4 if changed else 1)

    def test_recover_upload(self):
        self.recover(True)

    def test_recover_download(self):
        self.recover(False)

    def test_late_copy_destination(self):
        self.recover(True, True)


if __name__ == "__main__":
    unittest.main()
