#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Drive recurring sync on a private X display and a gated loopback FTP server."""

import json
import logging
import threading
import time
import unittest

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.log import config_logging
from pyftpdlib.servers import FTPServer

from accessibility_test import DesktopTest


class RecurringDesktopTest(DesktopTest):
    def launch(self):
        # Keep the synchronized directory separate from X credentials and
        # application configuration, even when opening the default folder.
        self.local = self.home / "workspace"
        self.local.mkdir(exist_ok=True)
        self.env["HOME"] = str(self.local)
        self.config = self.home / "cfg/miftp"
        self.sync = self.config / "sync.json"
        self.queue = self.config / "queue.json"
        self.width, self.height = super().launch()
        self.scale = min(1, self.width / 960, self.height / 636)
        return self.width, self.height

    def start_server(self):
        config_logging(level=logging.ERROR)
        self.remote = self.home / "remote"
        self.remote.mkdir()
        self.commands = []
        self.block = threading.Event()
        self.scanning = threading.Event()
        self.resume = threading.Event()
        case = self

        class Handler(FTPHandler):
            authorizer = DummyAuthorizer()

            def pre_process_command(self, line, cmd, arg):
                case.commands.append(cmd)
                if cmd == "MLSD" and case.block.is_set():
                    case.scanning.set()
                    case.resume.wait(10)
                super().pre_process_command(line, cmd, arg)

        Handler.authorizer.add_user("tester", "loopback-only", str(self.remote), perm="elradfmwMT")
        self.server = FTPServer(("127.0.0.1", 0), Handler, ioloop=IOLoop())
        self.thread = threading.Thread(target=self.server.serve_forever, args=(.025,), daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        return self.server.socket.getsockname()[1]

    def stop_server(self):
        self.resume.set()
        self.server.close_all()
        self.thread.join(2)
        self.assertFalse(self.thread.is_alive())

    def wait_for(self, condition, message):
        until = time.monotonic() + 10
        while time.monotonic() < until:
            self.assertIsNone(self.app.poll())
            if condition():
                return
            time.sleep(.05)
        self.fail(f"{message}. FTP commands: {self.commands}")

    def rules(self):
        return json.loads(self.sync.read_text())["items"] if self.sync.is_file() else []

    def key(self, *keys):
        self.tool("key", *keys)
        time.sleep(.1)

    def point(self, x, y, size=(728, 490)):
        return (round(self.width / 2 + (x - size[0] / 2) * self.scale),
                round(self.height / 2 + (y - size[1] / 2) * self.scale))

    def click(self, *args):
        x, y = self.point(*args)
        self.tool("mousemove", "--window", self.window, str(x), str(y), "click", "1")

    def dialog(self, name):
        corners = self.point(10, 10), self.point(718, 480)
        self.capture(name, until=lambda im: all(im.getpixel(p) == (12, 33, 81) for p in corners))

    def menu(self):
        # With an empty queue, Process queue, Transfer type and Settings
        # follow Recurring sync in both languages.
        self.key("F10", "Right", "Right", "Right", "End", "Up", "Up", "Up", "Return")

    def test_save_cancel_and_resume(self):
        self.start(1024, 640, 1)
        port = self.start_server()
        (self.local / "upload").write_bytes(b"from desktop")
        (self.remote / "remote-only").write_bytes(b"leave here")
        (self.local / "both").write_bytes(b"local")
        (self.remote / "both").write_bytes(b"remote")
        (self.local / ".private").write_bytes(b"not shared")
        for value in ("127.0.0.1", "tester", "loopback-only"):
            self.tool("type", value)
            self.key("Tab")
        self.tool("type", str(port))
        self.key("Return")
        self.wait_for((self.config / "quickconnect.json").exists, "No saved connection")
        # Quickconnect is persisted before the initial directory is drawn.
        self.capture("recurring-connected", until=lambda im:
                     any(im.getpixel((im.width - 2, y)) == (25, 60, 121)
                         for y in range(im.height // 4, im.height // 2)))
        self.menu()
        self.dialog("recurring-new")
        self.key("Return", "Escape")
        self.assertFalse(self.rules(), "Opening or cancelling a rule scheduled it")
        self.key("ctrl+shift+s", "2")
        self.capture("recurring-preview")
        self.click(381, 571, (922, 608))  # Repeat in the comparison dialog.
        self.dialog("recurring-upload")
        self.click(206, 203)  # Every five minutes.
        self.block.set()
        self.key("shift+Tab", "Return")
        self.wait_for(self.scanning.is_set, "Save and run never started the comparison")
        rule, = self.rules()
        self.assertEqual((rule["local"], rule["remote"]), (str(self.local), "/"))
        self.assertEqual((rule["minutes"], rule["direction"]), (5, "upload"))
        self.assertTrue(rule["new_only"] and rule["enabled"] and not rule["hidden"])
        self.assertGreater(rule["next"], time.time() + 260)
        self.assertNotIn("loopback-only", self.sync.read_text())

        # The worker is waiting for MLSD. Do not accept browser commands
        # while this scan is active or enqueue any work after cancelling.
        self.capture("recurring-comparing")
        self.key("ctrl+t", "ctrl+shift+n", "Escape")
        self.resume.set()
        self.block.clear()
        self.capture("recurring-cancelled")
        self.assertNotIn("STOR", self.commands)
        self.key("ctrl+shift+l")
        self.menu()
        self.dialog("recurring-saved-fr")
        self.click(92, 455)  # Pause
        self.wait_for(lambda: not self.rules()[0]["enabled"], "Could not pause saved rule")
        self.key("ctrl+q")
        self.assertEqual(self.app.wait(5), 0)
        if self.queue.exists():
            self.assertFalse(json.loads(self.queue.read_text())["rows"])
        self.launch()
        self.menu()
        self.dialog("recurring-restored-fr")
        self.assertFalse(self.rules()[0]["enabled"])
        self.assertNotIn("STOR", self.commands)
        self.click(92, 455)  # Resume while disconnected
        self.wait_for(lambda: self.rules()[0]["enabled"], "Could not resume while offline")
        self.assertNotIn("STOR", self.commands)
        self.key("Right", "Tab", "Tab")  # Password for the restored Quickconnect endpoint
        self.tool("type", "loopback-only")
        self.key("Return")

        def complete():
            return self.queue.is_file() and any(row["outcome"] == 1 and row["remote"] == "/upload"
                                                for row in json.loads(self.queue.read_text())["rows"])
        self.wait_for(complete, "Resumed comparison did not publish the missing file")
        self.assertEqual((self.remote / "upload").read_bytes(), b"from desktop")
        self.assertEqual((self.remote / "both").read_bytes(), b"remote")
        self.assertFalse((self.local / "remote-only").exists())
        self.assertFalse((self.remote / ".private").exists())
        self.assertEqual(self.commands.count("STOR"), 1)
        self.menu()
        self.dialog("recurring-finished-fr")
        self.click(238, 455)  # Remove just the schedule.
        self.wait_for(lambda: self.sync.exists() and not self.rules(), "Rule was not removed")
        self.assertTrue(complete())
        self.assertTrue((self.remote / "upload").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
