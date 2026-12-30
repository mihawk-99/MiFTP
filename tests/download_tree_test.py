#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Verify ordered discovery and ordinary recovery on sparse download trees."""

from collections import Counter
import json
import logging
import os
from pathlib import Path
import time
import unittest

from pyftpdlib.handlers import FTPHandler
from pyftpdlib.log import config_logging

import folder_upload_test as folders
from restart_test import stop, wait_for
from scale_test import read_queue


class DownloadTree(unittest.TestCase):
    def setUp(self):
        fixture = self.fixture = folders.FolderUpload()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.split_siblings(width=2)
        fixture.source.rename(fixture.target)
        for folder in fixture.target.iterdir():
            folder.chmod(0o755)
        queue = json.loads(fixture.queue.read_text())
        queue["rows"][0].update(upload=False, origin=dict(dir=True))
        fixture.queue.write_text(json.dumps(queue))
        self.listings, self.reads = set(), set()
        self.views = Counter()
        self.peak = 0
        self.events = []
        self.change = None

        def observe(handler, cmd, arg):
            self.peak = max(self.peak, len(fixture.logins))
            if cmd in ("USER", "FEAT", "TYPE"):
                time.sleep(.004)
            if cmd == "RETR":
                self.reads.add(handler)
                self.events.append(arg)
            if cmd in ("MLSD", "LIST", "MLST") and "/set-" in arg:
                self.views[(cmd, arg)] += 1
                self.listings.add(handler)
            if self.change and self.change(handler, cmd, arg):
                return True
            if cmd == "MLSD" and "/set-" in arg:
                handler.ioloop.call_later(.004, FTPHandler.pre_process_command,
                                         handler, f"{cmd} {arg}", cmd, arg)
                return True

        fixture.hook = observe

    def test_verified_siblings_share_existing_logins(self):
        q = self.fixture
        row = q.result(1)
        q.check_tree()
        self.assertGreater(len(self.listings & self.reads), 1)
        self.assertLessEqual(self.peak, 8)
        self.assertEqual(len(self.events), 256)
        self.assertEqual(len(set(self.events)), 256)
        checks = [n for (cmd, _), n in self.views.items() if cmd == "MLST"]
        self.assertTrue(checks)
        self.assertEqual(set(checks), {2})
        for path in q.target.iterdir():
            for cmd in ("MLSD", "LIST"):
                self.assertEqual(self.views[(cmd, f"/photos/{path.name}")], 1)
        self.assertEqual(len(row["children"]), 256)

    def test_one_login(self):
        q = self.fixture
        q.one_login = True
        # A refused login still consumes an attempt. Leave the child
        # eligible to use the scanner after discovery completes.
        q.command[q.command.index("--retries") + 1] = "1"
        q.result(1)
        q.check_tree()
        self.assertLessEqual(self.peak, 1)

    def test_fixed_one_login(self):
        q = self.fixture
        q.command.insert(q.command.index("gui"), "--fixed-workers")
        self.test_one_login()

    def test_ordinary_scan_for_dense_directories(self):
        q = self.fixture
        for index, file in enumerate(sorted(q.target.rglob("*.jpg"))):
            path = q.target / f"set-{index // 8:03d}" / file.name
            if file != path:
                file.rename(path)
        q.result(1)
        q.check_tree()
        self.assertFalse([path for cmd, path in self.views if cmd == "MLST"])

    def test_restart_preserves_discovery_order(self):
        q = self.fixture
        q.command[1:1] = ["--download-limit", "32"]
        client = q.launch()

        def checkpointed():
            entry = read_queue(q.queue, children=True)[0]
            files = entry.get("children", [])
            return entry.get("scanned") and 0 < sum(item["outcome"] == 1 for item in files) < 256

        try:
            wait_for(client, checkpointed, "a partial folder checkpoint")
        finally:
            stop(client, crash=True)
        before = read_queue(q.queue, children=True)[0]
        completed = [f["name"] for f in before["children"] if f["outcome"] == 1]
        self.assertTrue(completed)
        self.events.clear()
        self.views.clear()
        del q.command[1:3]
        try:
            row = q.result(1, timeout=25)
        except AssertionError as error:
            self.fail((str(error), q.commands, q.queue.read_text()[:700]))
        q.check_tree()
        self.assertEqual(len(row["children"]), 256)
        self.assertFalse(set("/photos/" + name for name in completed).intersection(self.events))
        self.assertEqual([f["name"] for f in before["children"]],
                         [f["name"] for f in row["children"][:len(before["children"])]])

    def test_embedded_symlinks(self):
        q = self.fixture
        outside = q.site / "private"
        outside.mkdir()
        (outside / "secret").write_bytes(b"private")
        middle = q.target / "set-064"
        (middle / "link").symlink_to(outside / "secret")
        (middle / "alias").symlink_to(outside, target_is_directory=True)
        q.result(1)
        expected = [p for p in q.target.rglob("*.jpg") if not p.is_symlink()]
        self.assertEqual(len(expected), 256)
        for p in expected:
            copy = q.source / p.relative_to(q.target)
            self.assertEqual(copy.read_bytes(), p.read_bytes())
            self.assertEqual(copy.stat().st_mtime_ns, p.stat().st_mtime_ns)
        self.assertFalse([name for name in self.events if name.endswith(("/secret", "/link"))])
        self.assertFalse((q.source / "set-064/link").is_symlink())
        self.assertFalse((q.source / "set-064/alias").exists())

    def test_mixed_depth(self):
        q = self.fixture
        for n in (7, 33, 47, 87):
            nested = q.target / f"set-{n:03d}" / "docs" / "2026"
            nested.mkdir(parents=True)
            (nested / "check.txt").write_text("independent")
            os.utime(nested / "check.txt", (1600000000 + n,) * 2)
        q.result(1)
        q.check_tree()
        self.assertEqual(len(set(self.events)), 260)

    def test_refused_second_view(self):
        q = self.fixture
        denied = []

        def refuse(handler, cmd, arg):
            if cmd == "LIST" and "/set-" in arg and self.views["MLST", arg] == 1 and not denied:
                denied.append(arg)
                handler.respond("550 Listing denied.")
                return True

        self.change = refuse
        q.result(4)
        self.assertTrue(denied)
        self.assertFalse(any(name.startswith(denied[0] + "/") for name in self.events))

    def test_replaced_local_permissions(self):
        q = self.fixture
        raced = []

        def alter(handler, cmd, arg):
            if cmd == "MLST" and "/set-" in arg and not raced:
                q.source.chmod((q.source.stat().st_mode & 0o777) ^ 0o010)
                raced.append(arg)

        self.change = alter
        q.result(4)
        self.assertTrue(raced)
        self.assertFalse(any(name.startswith(raced[0] + "/") for name in self.events))

    def test_mlsd_list_disagreement(self):
        q = self.fixture
        raced = []

        def alter(handler, cmd, arg):
            if cmd == "LIST" and "/set-" in arg and not raced and self.views["MLST", arg] == 1:
                folder = Path(handler.fs.ftp2fs(arg))
                (folder / "new").write_bytes(b"extra")
                raced.append(arg)

        self.change = alter
        q.result(4)
        self.assertTrue(raced)
        self.assertFalse(any(name.startswith(raced[0] + "/") for name in self.events))

    def test_replaced_source_not_accepted(self):
        q = self.fixture
        raced = []

        def alter(handler, cmd, arg):
            if cmd == "MLST" and "/set-" in arg and not raced and self.views["MLST", arg] == 2:
                folder = Path(handler.fs.ftp2fs(arg))
                folder.rename(q.site / "saved")
                folder.mkdir()
                raced.append(arg)

        self.change = alter
        q.result(4)
        self.assertTrue(raced)
        self.assertFalse(any(name.startswith(raced[0] + "/") for name in self.events))

    def test_symlink_in_destination(self):
        q = self.fixture
        other = q.source.parent / "other"
        other.mkdir()
        raced = []

        def alter(handler, cmd, arg):
            if cmd == "MLST" and "/set-" in arg and not raced and self.views["MLST", arg] == 1:
                (q.source / Path(arg).name).symlink_to(other)
                raced.append(arg)

        self.change = alter
        q.result(4)
        self.assertTrue(raced)
        self.assertFalse(list(other.iterdir()))
        self.assertFalse(any(name.startswith(raced[0] + "/") for name in self.events))


if __name__ == "__main__":
    config_logging(level=logging.ERROR)
    unittest.main()
