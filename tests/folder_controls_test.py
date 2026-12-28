#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise upload controls at deterministic FTP boundaries on an isolated Xvfb display.

Requires pyftpdlib, Xvfb, xauth, xdotool and Pillow with XCB support.
Run with MIFTP_BIN=/path/to/miftp python3 tests/folder_controls_test.py.
"""

import logging
from pathlib import Path
import shutil
import threading
import unittest

import accessibility_test as desktop
import folder_upload_test as upload


class FolderControls(desktop.DesktopTest):
    def launch(self):
        # DesktopTest.start owns a private authenticated display. Use the
        # loopback fixture's own HOME and queue, with a single worker so
        # the second child is unambiguously either active or waiting.
        ftp = self.ftp = upload.FolderUpload()
        self.addCleanup(ftp.doCleanups)
        ftp.setUp()
        if getattr(self, "nested", False):
            ftp.make_albums()
        ftp.env = dict(self.env, **{k: ftp.env[k] for k in (
            "HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME")})
        ftp.command[ftp.command.index("-j") + 1] = "1"
        ftp.command[ftp.command.index("--timeout") + 1] = "12"
        ftp.hook = self.gate
        self.app = ftp.launch()
        self.addCleanup(self.release.set)

    def gate(self, handler, command, argument):
        if self.entered.is_set():
            if command in ("STOR", "RNTO"):
                self.advanced.set()
            return
        if command != self.command or len(self.ftp.stores) != self.count:
            return
        if command == "LIST" and not argument.endswith(".part-dir"):
            return
        self.entered.set()
        if not self.release.wait(10):
            self.timed_out.set()
        # Observe the regular server's reply instead of assuming it has
        # been delivered when the main test thread releases the gate.
        respond = handler.respond

        def observe(*args, **kwargs):
            handler.respond = respond
            respond(*args, **kwargs)
            self.replied.set()

        handler.respond = observe

    def hold(self, command, count):
        self.command, self.count = command, count
        self.entered = threading.Event()
        self.release = threading.Event()
        self.replied = threading.Event()
        self.advanced = threading.Event()
        self.timed_out = threading.Event()
        self.start(1280, 960, 1)
        upload.wait_for(self.app, self.entered.is_set, f"{command} after {count} STORs", timeout=6)
        self.focus()
        self.ready(self.y)
        self.assertTrue(self.row()["folder_token"])
        self.assertFalse(self.ftp.target.exists())

    def focus(self):
        self.window = self.tool("search", "--onlyvisible", "--pid", str(self.app.pid),
                                "--name", "^MiFTP$").splitlines()[-1]
        self.tool("windowfocus", "--sync", self.window)
        self.width, self.height = self.geometry()
        # Default queue height is 19.9% above a 27 px status bar. Each
        # row is 25.6 px high underneath the 32 px column header.
        self.y = round(self.height * .801 - 27 + 32 + 12.8)
        self.second_child = self.y + round(2 * 25.6)

    def ready(self, y, *, retry=False, visible=True):
        # Wait for the red Cancel glyph or the cyan Retry glyph.
        area = (self.width - 40, y - 8, self.width - 5, y + 8)

        def drawn(image):
            colors = image.crop(area).getcolors(600)
            if retry:
                return any(r < 130 and g > 210 and b > 210 for _, (r, g, b) in colors)
            return any(r > 210 and g < 170 and b < 210 for _, (r, g, b) in colors) == visible

        self.capture(f"folder-control-{self.command}-{y}", until=drawn)

    def row(self):
        row, = upload.read_queue(self.ftp.queue, children=True)
        return row

    def click(self, x, y):
        self.tool("mousemove", "--window", self.window, str(x), str(y), "click", "1")

    def pause(self, command, count):
        self.hold(command, count)
        self.click(self.width - 51, self.y)
        upload.wait_for(self.app, lambda: self.row()["paused"], "persisted folder pause", timeout=4)
        self.release.set()
        self.assertTrue(self.replied.wait(2), command)
        self.assertFalse(self.timed_out.is_set())
        # While the pause is in effect neither the next payload nor a
        # directory rename may start, including after the last LIST.
        self.assertFalse(self.advanced.wait(.25), self.ftp.commands)
        self.assertFalse(self.ftp.target.exists())
        self.assertEqual(self.row()["outcome"], 0)
        self.click(self.width - 51, self.y)
        row = self.ftp.result(1, self.app)
        self.assertFalse(row.get("folder_token"))
        self.assertEqual(len(row["children"]), 256)
        self.assertFalse(self.ftp.exposed)
        self.assertTrue(all(child["outcome"] == 1 for child in row["children"]))
        self.assertEqual(self.ftp.commands["RNTO"], 1)
        self.ftp.check_tree()

    def test_pause_before_stor_preliminary_reply(self):
        self.pause("STOR", 40)

    def test_pause_during_mfmt(self):
        self.pause("MFMT", 40)

    def test_pause_during_final_directory_listing(self):
        self.pause("LIST", 256)

    def test_pause_while_rename_is_pending(self):
        self.pause("RNFR", 256)
        self.assertEqual(self.ftp.commands["RNFR"], 2)

    def test_cancel_parent_during_rnfr(self):
        self.hold("RNFR", 256)
        token = self.row()["folder_token"]
        self.click(self.width - 19, self.y)
        self.ready(self.y, visible=False)
        self.release.set()
        self.assertTrue(self.replied.wait(2))
        self.assertFalse(self.timed_out.is_set())
        self.assertFalse(self.advanced.wait(.25), self.ftp.commands)
        # A checkpoint can say Cancelled before the worker has stopped.
        # Wait for the final UI history entry as well.
        self.click(180, self.height - 43)
        self.ready(self.y, retry=True)
        row = self.ftp.result(4, self.app)
        self.assertEqual(self.ftp.commands["RNTO"], 0)
        self.assertFalse(self.ftp.target.exists())
        self.assertEqual(row["folder_token"], token)
        self.assertTrue(row["incomplete_scan"])
        self.assertEqual(row["reason"], "Cancelled")
        self.assertEqual(len(row["children"]), 256)

    def reload_history(self, row):
        self.tool("key", "ctrl+q")
        self.assertEqual(self.app.wait(5), 0)
        self.ftp.hook = None
        before = self.ftp.commands.copy()
        self.app = self.ftp.launch()
        upload.wait_for(self.app, lambda: self.ftp.commands["LIST"] > before["LIST"], "reconnected site")
        self.focus()
        self.click(180, self.height - 43)
        self.ready(self.y, retry=True)
        # Retry must keep this entry in Failed. Only the intentionally
        # cancelled item is missing, so no upload should be scheduled.
        self.click(self.width - 19, self.y)
        self.click(11, self.y)
        y = self.second_child
        area = (self.width - 220, y - 8, self.width - 35, y + 8)
        self.capture("folder-cancelled-child-history", until=lambda image: any(
            r > 210 and g < 170 and b < 210 for _, (r, g, b) in image.crop(area).getcolors(3000)))
        self.tool("key", "ctrl+q")
        self.assertEqual(self.app.wait(5), 0)
        self.assertEqual(self.row(), row)
        for command in ("STOR", "APPE", "MFMT", "DELE", "RNFR", "RNTO", "MKD", "RMD"):
            self.assertEqual(self.ftp.commands[command], before[command], command)

    def cancel_child(self, active):
        self.hold("STOR", 2 if active else 1)
        self.click(11, self.y)
        self.ready(self.second_child)
        name = self.row()["children"][1]["name"]
        self.assertEqual(Path(self.ftp.stores[-1]).name == name, active)
        self.click(self.width - 19, self.second_child)
        upload.wait_for(self.app, lambda: self.row()["children"][1]["cancelled"],
                        "persisted child cancellation", timeout=4)
        self.release.set()
        row = self.ftp.result(4, self.app)
        self.assertFalse(self.timed_out.is_set())
        self.assertFalse(row.get("folder_token"))
        self.assertFalse(row["incomplete_scan"])
        self.assertFalse(row["stage_id"])
        self.assertEqual(sum(Path(s).name == name for s in self.ftp.stores), int(active))
        self.assertEqual(row["reason"], "Folder uploaded except for cancelled files")
        self.assertEqual(len(row["children"]), 256)
        self.assertEqual([f["name"] for f in row["children"] if f["cancelled"]], [name])
        self.assertTrue(all(f["outcome"] == (4 if f["name"] == name else 1) for f in row["children"]))
        self.assertEqual(self.ftp.commands["RNTO"], 1)
        self.assertFalse(self.ftp.exposed)
        self.assertEqual(list(self.ftp.site.iterdir()), [self.ftp.target])
        expected = {src.name: src for src in self.ftp.source.iterdir() if src.name != name}
        self.assertEqual(set(expected), {dst.name for dst in self.ftp.target.iterdir()})
        for filename, src in expected.items():
            dst = self.ftp.target / filename
            self.assertFalse(dst.is_symlink())
            self.assertEqual(dst.read_bytes(), src.read_bytes(), filename)
            self.assertEqual(dst.stat().st_mtime_ns, src.stat().st_mtime_ns, filename)

        self.reload_history(row)

    def test_cancel_waiting_child(self):
        self.cancel_child(False)

    def test_cancel_active_child(self):
        self.cancel_child(True)

    def replace_cancelled_child(self, replace_directory):
        self.nested = True
        self.hold("STOR", 2)
        self.click(11, self.y)
        self.ready(self.second_child)
        name = self.row()["children"][1]["name"]
        self.assertGreater(len(Path(name).parts), 1)
        self.click(self.width - 19, self.second_child)
        upload.wait_for(self.app, lambda: self.row()["children"][1]["cancelled"],
                        "persisted child cancellation", timeout=4)
        copies = []

        def replace(handler, cmd, arg):
            if cmd == "MFMT" and len(self.ftp.stores) == 257 and not copies:
                draft, = self.ftp.site.iterdir()
                child = draft / name
                original = self.ftp.site.parent / "original"
                if replace_directory:
                    child.parent.rename(original)
                    shutil.copytree(original, child.parent)
                else:
                    child.rename(original)
                    shutil.copy2(original, child)
                copies.append(child)

        self.ftp.hook = replace
        self.release.set()
        self.ftp.result(4, self.app)
        self.assertEqual(len(copies), 1)
        self.assertEqual(self.ftp.commands["DELE"], 0)
        self.assertEqual(copies[0].read_bytes(), (self.ftp.source / name).read_bytes())
        self.assertFalse(self.ftp.target.exists())

    def test_cancelled_child_does_not_delete_a_copy_in_a_replaced_directory(self):
        self.replace_cancelled_child(True)

    def test_cancelled_child_does_not_delete_a_replaced_file(self):
        self.replace_cancelled_child(False)


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    unittest.main()
