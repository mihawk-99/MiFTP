#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Offer real file-manager clipboard types on DesktopTest's private X display."""

import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from Xlib import X, Xatom, display
from Xlib.protocol.event import SelectionNotify

from accessibility_test import DesktopTest


class FilePaste(DesktopTest):
    def paste(self, name, data, expected):
        with patch.dict(os.environ, self.env):
            connection = display.Display(self.env["DISPLAY"])
        try:
            atom = connection.intern_atom
            clip, targets, mime = map(atom, ("CLIPBOARD", "TARGETS", name))
            window = connection.screen().root.create_window(0, 0, 1, 1, 0, X.CopyFromParent)
            window.set_selection_owner(clip, X.CurrentTime)
            self.assertEqual(connection.get_selection_owner(clip).id, window.id)
            requested = False
            queries = []
            start = time.monotonic()
            deadline = start + 6
            sent = False
            while time.monotonic() < deadline:
                while connection.pending_events():
                    req = connection.next_event()
                    if req.type != X.SelectionRequest:
                        continue
                    queries.append(connection.get_atom_name(req.target))
                    prop = req.property or req.target
                    if req.target == targets:
                        req.requestor.change_property(prop, Xatom.ATOM, 32, [targets, mime])
                    elif req.target == mime:
                        requested = True
                        req.requestor.change_property(prop, mime, 8, data)
                    else:
                        prop = X.NONE
                    req.requestor.send_event(SelectionNotify(time=req.time, requestor=req.requestor,
                                             selection=req.selection, target=req.target, property=prop))
                    connection.flush()
                if not sent and time.monotonic() > start + .3:
                    self.tool("key", "ctrl+v")
                    sent = True
                if requested and all((self.home / p).is_file() for p in expected):
                    if not expected:
                        time.sleep(.4)
                    return
                time.sleep(.01)
            self.fail(f"Paste did not finish for {name}, requested formats {queries}")
        finally:
            connection.close()

    def test_file_lists(self):
        self.start(1024, 640, 1)
        self.tool("key", "Escape", "Left")
        incoming = tempfile.TemporaryDirectory(prefix="miftp external ")
        self.addCleanup(incoming.cleanup)
        folder = Path(incoming.name)
        for name, content in (("水 #1.txt", b"one"), ("50%.bin", b"two"), ("notes.txt", b"three")):
            (folder / name).write_bytes(content)
        names = ["水 #1.txt", "50%.bin"]
        urls = "".join((folder / name).as_uri() + "\r\n" for name in names)
        self.paste("text/uri-list", ("# Selection\r\n" + urls).encode(), names)
        self.paste("x-special/gnome-copied-files", ("cut\n" + (folder / "notes.txt").as_uri()).encode(),
                   ["notes.txt"])
        self.assertEqual(len(list(folder.iterdir())), 3)
        for item in folder.iterdir():
            self.assertEqual((self.home / item.name).read_bytes(), item.read_bytes())
        (folder / "skip.txt").write_bytes(b"no partial paste")
        invalid = (folder / "skip.txt").as_uri() + "\nfile://elsewhere/skip2.txt\n"
        self.paste("text/uri-list", invalid.encode(), [])
        self.assertFalse((self.home / "skip.txt").exists())
        self.assertIsNone(self.app.poll())


if __name__ == "__main__":
    unittest.main()
