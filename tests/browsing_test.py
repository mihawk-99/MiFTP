#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise real folder navigation on a private X display and loopback server."""

import hashlib
import logging
import os
from pathlib import Path
import signal
import socket
import sys
import time
import unittest

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.log import config_logging
from pyftpdlib.servers import FTPServer

from accessibility_test import DesktopTest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging"))
from smoke_server import serving


class BrowseTest(DesktopTest):
    def launch(self):
        self.local = self.home / "work"
        self.local.mkdir()
        self.wan_upload = self._testMethodName.startswith("test_wan_upload")
        self.ranges = self._testMethodName.startswith("test_wan_upload_ftpsrv_range")
        self.distant = self.ranges and "_distant" in self._testMethodName
        self.fresh = self._testMethodName.startswith("test_wan_upload_fresh_")
        if self.wan_upload:
            block = 1024 * 1024
            self.payload = b"A" * (5 * block) + b"B" * (5 * block + 11) if self.ranges else b"original"
            source = self.local / "sample.bin"
            if self.fresh:
                blocks = 4096 if "_small_" in self._testMethodName else 16384
                self.payload = bytes(range(256)) * blocks + b"tested tail"
                if "_single_" not in self._testMethodName:
                    (self.local / "archive").mkdir()
                    source = self.local / "archive/sample.bin"
                source.write_bytes(self.payload)
                os.utime(source, (1_700_000_001, 1_700_000_001))
            elif self.distant:
                with source.open("wb") as stream:
                    for i in range(256):
                        stream.write(bytes([i]) * block)
                    stream.write(b"last eleven")
            else:
                source.write_bytes(self.payload)
            if self._testMethodName.startswith("test_wan_upload_repeat"):
                (self.local / "alpha.bin").write_bytes(b"first alphabetically")
                (self.local / "bravo.bin").write_bytes(b"second alphabetically")
        self.env["HOME"] = str(self.local)
        if self._testMethodName in ("test_idle_530_reconnects_once", "test_idle_timeout_reconnects_once"):
            config = self.home / "cfg/miftp/desktop.json"
            config.parent.mkdir(parents=True)
            config.write_text('{"layout":{"timeout":1,"retries":0},"sites":[],"bookmarks":[]}')
        return super().launch()

    def setUp(self):
        self.start(1280, 800, 1)
        self.supports_quota = self._testMethodName == "test_timing"
        self.delay = .04 if self.supports_quota else 0
        self.folder = self.home / "remote"
        if self._testMethodName.startswith("test_live_directory"):
            (self.folder / "data/stable").mkdir(parents=True)
            (self.folder / "data/status.log").write_bytes(b"live")
        else:
            (self.folder / "photos").mkdir(parents=True)
        self.wan = self._testMethodName.startswith("test_wan_")
        if self.wan:
            self.delay = .024
            if not self.wan_upload:
                (self.folder / "sample.bin").write_bytes(b"original")
            elif self._testMethodName.endswith("_empty"):
                (self.folder / "photos").rmdir()
        self.ftpsrv = self._testMethodName.startswith("test_wan_upload_ftpsrv")
        if self.ftpsrv and self._testMethodName.endswith("_known"):
            (self.folder / "sample.bin").write_bytes(b"existing")
        self.parts = []
        self.commands = []
        self.sessions = []
        self.requests = []
        self.listed = []
        self.closed = 0
        self.expire = 0
        self.idle_fault = None
        self.hold = False
        self.closed_port = False
        self.break_list = False
        self.invalid = None
        self.root_changes = self._testMethodName == "test_live_directory_on_initial_connection"
        self.rejected = 0
        self.incomplete = False
        case = self
        config_logging(level=logging.ERROR)

        class Handler(FTPHandler):
            authorizer = DummyAuthorizer()

            def handle(self):
                if not case.ftpsrv:
                    return super().handle()
                self.on_connect()
                self.respond("220-Welcome to ftpsrv.elf running on pid 42\r\n220 Ready.")

            def on_connect(self):
                self.active_test = True
                self.history = []
                case.sessions.append(self.history)

            def handle_max_cons_per_ip(self):
                case.rejected += 1
                super().handle_max_cons_per_ip()

            def pre_process_command(self, line, cmd, arg):
                case.commands.append(cmd)
                self.history.append(cmd)
                if case.fresh and case.invalid:
                    if case.invalid == "hidden_link":
                        # The broken link exists throughout the checks. Only
                        # the server's real Unix LIST names it as a link.
                        if cmd == "MLST" and arg == "/sample.bin":
                            return self.respond("550 No such file or directory.")
                        if cmd == "STAT" and arg == "/":
                            return self.respond('213-Status of "/":\r\n213 End of status.')
                        if cmd == "MLSD":
                            return self.push_dtp_data(b"", cmd=cmd)
                    if case.invalid == "refuse_list" and cmd == "LIST" and "STAT" in self.history:
                        return self.respond("502 Unsupported command.")
                    if case.invalid == "list_only_link" and cmd == "LIST" and "STAT" in self.history:
                        (case.folder / "sample.bin").symlink_to("missing")
                    if case.invalid == "mlsd_only_file" and cmd == "MLSD" and "STAT" in self.history:
                        return self.push_dtp_data(
                            b"type=file;size=13;modify=20261225153000; sample.bin\r\n", cmd=cmd)
                    if case.invalid in ("stage_name", "stage_link") and cmd == "MLSD" and "STAT" in self.history:
                        from scale_test import read_queue
                        row, = read_queue(case.home / "cfg/miftp/queue.json")
                        key = f"{row['stage_id']}/true\0{row['local']}\0{row['remote']}"
                        case.occupant = case.folder / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part")
                        if case.invalid == "stage_link":
                            case.occupant.symlink_to("missing")
                            return self.push_dtp_data(b"", cmd=cmd)
                        case.occupant.write_bytes(b"another writer")
                    target = case.folder / "archive/sample.bin"
                    if case.invalid == "folder_taken" and cmd == "MKD":
                        target.parent.mkdir()
                        target.write_bytes(b"another writer")
                    if case.invalid == "changed_parent" and cmd == "MLST" and arg == "/archive" and "MKD" in case.commands:
                        return self.respond("250-Listing follows\r\n type=file;size=12; /archive\r\n250 End.")
                    if case.invalid == "refuse_status" and cmd == "STAT":
                        return self.respond("502 No status")
                    if "STOR" in case.commands:
                        if case.invalid == "late_file" and cmd == "MLST" and arg == "/archive/sample.bin":
                            target.write_bytes(b"another writer")
                        if case.invalid == "wrong_length" and cmd == "SIZE":
                            return self.respond("213 1")
                        if case.invalid in ("deny_time", "changed_stage") and cmd == "MFMT":
                            if case.invalid == "changed_stage":
                                # The uploader must prove the bytes before removing a stage.
                                stage, = target.parent.iterdir()
                                stage.write_bytes(b"X" * len(case.payload))
                            return self.respond("550 Permission denied")
                        if case.invalid == "wrong_time" and cmd == "MFMT":
                            return self.respond("213 Modify=19800101000000; /some-other-file.")
                        if case.invalid == "incomplete" and cmd == "MLST":
                            return self.respond("350 File command pending")
                if cmd == "TYPE" and case.invalid == "expired_after_upload":
                    case.invalid = None
                    self.respond("530 Session expired.")
                    self.close_when_done()
                    return
                if cmd in ("MLSD", "LIST", "NLST") or (case.wan and cmd in ("STAT", "MLST")):
                    case.requests.append((cmd, arg))
                if case.root_changes and cmd == "LIST" and arg == "/":
                    return self.push_dtp_data(
                        b"drwxr-xr-x 2 0 0 65536 Dec 28 20:19 data\r\n"
                        b"-rw-r--r-- 1 0 0 7 Dec 28 20:19 vanished\r\n", cmd=cmd)
                if arg == "/data" and cmd == "MLSD" and case.invalid == "empty-primary":
                    return self.push_dtp_data(b"", cmd=cmd)
                if arg == "/data" and cmd == "NLST" and case.invalid == "bad-names":
                    return self.push_dtp_data(b"stable\r\nother\r\n", cmd=cmd)
                if arg == "/data" and cmd == "LIST" and case.invalid not in (None, "empty-primary"):
                    directory = b"drwxrwxrwx 2 0 0 65536 Dec 28 20:19 stable\r\n"
                    if case.invalid in ("empty", "bad-names"):
                        return self.push_dtp_data(b"", cmd=cmd)
                    if case.requests.count((cmd, arg)) == 2:
                        if case.invalid == "duplicate":
                            return self.push_dtp_data(directory * 2, cmd=cmd)
                        if case.invalid == "truncated":
                            return self.push_dtp_data(directory + b"-rw-r--", cmd=cmd)
                    if case.invalid == "transient":
                        case.invalid = None
                    # A live log grows between commands. Another name is
                    # visible in only one of the two complete responses.
                    return self.push_dtp_data(directory +
                        b"-rw-r--r-- 1 0 0 5 Dec 28 20:19 status.log\r\n"
                        b"-rw-r--r-- 1 0 0 7 Dec 28 20:19 vanished\r\n", cmd=cmd)
                if case.delay:
                    time.sleep(.17 if case.distant and cmd in ("USER", "TYPE") else case.delay)
                if case.ftpsrv:
                    if cmd == "TYPE" and case.invalid == "hold_login" and any(
                            self.history is history for history in case.sessions[2:]):
                        case.held += 1
                        return
                    if cmd == "FEAT":
                        return self.respond("211-Features\r\n MLST type*;size*;modify*;unique*;\r\n EPSV\r\n"
                                            " AVBL\r\n XQUOTA\r\n SIZE\r\n MFMT\r\n TURBO\r\n ALLOC\r\n PSTOR\r\n PRETR\r\n211 End")
                    if case.parts and cmd == "SIZE" and arg.endswith(".part") and case.invalid in (
                            "short_stage", "late_target", "pending_stage"):
                        # Hold the SIZE reply until the next read-only name
                        # check. A rename must still wait for both replies.
                        self.waiting_size = True
                        return
                    if getattr(self, "waiting_size", False):
                        self.waiting_size = False
                        case.paired = cmd, arg
                        if case.invalid == "short_stage":
                            self.respond("213 1")
                        elif case.invalid == "pending_stage":
                            self.respond("150 Waiting for size")
                        else:
                            (case.folder / "sample.bin").write_bytes(b"another writer")
                            self.respond(f"213 {len(case.payload)}")
                    if cmd == "MLST" and arg and arg.endswith(".part"):
                        occupant = Path(self.fs.ftp2fs(arg))
                        if case.invalid == "stage_taken" and not occupant.exists():
                            occupant.write_bytes(b"unrelated file")
                        elif case.invalid == "stage_replaced" and case.parts and not hasattr(case, "swapped"):
                            case.swapped = occupant
                            replacement = case.folder / "unrelated"
                            replacement.write_bytes(b"unrelated file")
                            replacement.replace(occupant)
                    if cmd == "ALLOC":
                        size, name = arg.split(" ", 1)
                        with Path(self.fs.ftp2fs(name)).open("xb") as out:
                            out.truncate(int(size))
                        return self.respond("200 Allocated.")
                    if cmd == "PSTOR":
                        start, length, name = arg.split(" ", 2)
                        self._restart_position = int(start)
                        case.parts.append((int(start), int(length), self.remote_port))
                        return self.ftp_STOR(self.fs.ftp2fs(name), mode="r+")
                    if cmd == "AVBL":
                        if case.invalid == "partial_space":
                            return self.respond("350 Waiting for more information.")
                        if case.invalid == "swapped_space":
                            return self.respond("213-Quota\r\nDisk usage: 90\r\nDisk limit: 92\r\n213 End.")
                        available = 900_000_000 if case.distant else 90_000_000
                        return self.respond("213 1" if case.invalid == "volume_full" else f"213 {available}")
                    if cmd == "XQUOTA":
                        if case.invalid == "hold_space":
                            return
                        case.listed.append(time.monotonic())
                        if case.invalid == "swapped_space":
                            return self.respond("213 9000")
                        total = 92 if case.invalid == "account_full" else (800_000_000 if case.distant else 20_000_000)
                        return self.respond(f"213-Quota\r\nDisk usage: 90\r\nDisk limit: {total}\r\n213 End.")
                    if arg == "/sample.bin" and cmd == "MLST" and case.invalid == "after_mlst":
                        (case.folder / "sample.bin").write_bytes(b"another writer")
                        case.invalid = None
                        return self.respond("550 No such file or directory")
                    if arg == "/sample.bin" and cmd == "SIZE":
                        if case.invalid == "partial_size":
                            return self.respond("150 Still pending.")
                        if case.invalid == "unclear_size":
                            return self.respond("550 Cannot tell.")
                        if not (case.folder / "sample.bin").exists():
                            return self.respond("550 No such file or directory")
                if cmd == "MLST" and arg == "/sample.bin" and case.invalid == "unknown_missing":
                    case.invalid = None
                    self.respond("550 Cannot tell.")
                    return
                if cmd == "STAT" and arg == "/" and case.invalid == "arrived" and "MLST" in case.commands:
                    (case.folder / "sample.bin").write_bytes(b"another writer")
                    case.invalid = None
                if cmd == "STAT" and case.invalid == "status_disabled":
                    self.respond("502 Unsupported command.")
                    return
                if cmd == "STAT" and case.invalid == "status_partial":
                    self.respond('213-Status of "/":\r\n-rw-r--r-- incomplete\r\n213 End of status.')
                    return
                if cmd == "STAT" and case.invalid == "status_link":
                    (case.folder / "sample.bin").rename(case.folder / "changed.bin")
                    (case.folder / "sample.bin").symlink_to("changed.bin")
                    case.invalid = None
                if cmd == "STAT" and case.invalid == "incomplete_status":
                    return self.respond("150 Status still pending.")
                if cmd == "MLSD" and "STAT" in case.commands:
                    if case.invalid in ("reset_passive", "need_epsv"):
                        reply = 425 if case.invalid == "reset_passive" else 503
                        case.invalid = None
                        return self.respond(f"{reply} Use PASV again.")
                    if case.invalid == "changed_after_status":
                        (case.folder / "sample.bin").write_bytes(b"another writer")
                        case.invalid = None
                if cmd == "STOR" and case.invalid == "refuse_store":
                    return self.respond("550 Cannot create file.")
                if cmd == "STOR" and case.invalid in ("need_connect", "refuse_after_create"):
                    if case.invalid == "refuse_after_create":
                        (case.folder / os.path.basename(arg)).write_bytes(b"keep this")
                    case.invalid = None
                    return self.respond("425 Data connection required.")
                if cmd == "STOR" and case.invalid == "lost_store":
                    # A dropped reply must not authorize another STOR over
                    # an unrecognized occupant of the private stage name.
                    (case.folder / os.path.basename(arg)).write_bytes(b"keep this")
                    case.invalid = None
                    return self.close()
                if cmd == "EPSV" and case.invalid == "passive":
                    self.respond("invalid reply: 421 now")
                    return
                if cmd == "EPSV" and case.invalid == "partial":
                    self.push("229 Entering")
                    self.close_when_done()
                    return
                if cmd == "EPSV" and case.invalid == "preliminary":
                    self.respond("150 Still working.")
                    return
                if cmd == "EPSV" and case.invalid == "malformed_expiry":
                    self.respond("530x Not logged in.")
                    return
                if cmd == "MLSD" and case.invalid == "machine":
                    self.push_dtp_data(b"not a listing: 421 now\r\n", isproducer=False, cmd=cmd)
                    return
                if cmd == "LIST" and case.invalid == "dispute":
                    row = b"-rw-r--r--   1 ftp ftp 0 Dec 23 09:43 absent.txt\r\n"
                    self.push_dtp_data(row, isproducer=False, cmd=cmd)
                    return
                if cmd == "EPSV" and case.idle_fault:
                    fault, case.idle_fault = case.idle_fault, None
                    if fault == "signed_out":
                        self.flush_account()
                        self.respond("530 Not logged in.")
                    # The other failure leaves the connection open but silent.
                    return
                if cmd == "EPSV" and case.hold:
                    return
                if cmd == "EPSV" and case.closed_port:
                    case.closed_port = False
                    self.close()
                    return
                if cmd == "MLSD" and case.break_list:
                    case.break_list = False
                    self.respond("150 Opening data connection.")
                    self.close_when_done()
                    return
                if cmd == "EPSV" and case.expire:
                    case.expire -= 1
                    self.respond("421 Session expired.")
                    self.close_when_done()
                    return
                if cmd == "XQUOTA" and case.supports_quota:
                    # Keep the timing endpoint available on every refresh.
                    # A definitive refusal is cached on a high-latency login.
                    self.respond("213-Quota\r\nDisk usage: 0\r\nDisk limit: 1073741824\r\n213 End.")
                elif cmd == "XQUOTA" and case.incomplete:
                    case.incomplete = False
                    self.respond("350 Incomplete capacity information")
                else:
                    super().pre_process_command(line, cmd, arg)
                if cmd == "XQUOTA":
                    case.listed.append(time.monotonic())

            def on_disconnect(self):
                if getattr(self, "active_test", False):
                    case.closed += 1

        Handler.authorizer.add_user("tester", "temporary", str(self.folder),
                                    perm="elradfmwMT" if self.wan_upload else "elr")
        self.server = FTPServer(("127.0.0.1", 0), Handler, ioloop=IOLoop())
        # The server releases its slot at close. on_disconnect can run after
        # a replacement has already been accepted in the same poll cycle.
        self.server.max_cons_per_ip = 1
        port = self.enterContext(serving(self.server))
        for value in ("127.0.0.1", "tester", "temporary"):
            self.tool("type", value)
            self.tool("key", "Tab")
        self.tool("type", str(port))
        self.tool("key", "Return")
        self.wait_for(lambda: len(self.listed) == 1)
        if self.distant:
            # Wait for the initial navigation to finish on a busy desktop.
            time.sleep(.25)

    def wait_for(self, condition):
        deadline = time.monotonic() + 10
        while not condition():
            self.assertIsNone(self.app.poll())
            if time.monotonic() >= deadline:
                self.fail(f"Timed out after {self.commands}")
            time.sleep(.02)
        time.sleep(.12)

    @unittest.skipUnless(os.getenv("MIFTP_BROWSE_BENCH") == "1", "optional latency benchmark")
    def test_timing(self):
        """Time F5 invocation through server handling of XQUOTA, in milliseconds."""
        samples = []
        for i in range(4):
            start = time.monotonic()
            self.tool("key", "F5")
            self.wait_for(lambda: len(self.listed) == i + 2)
            samples.append(round((self.listed[-1] - start) * 1000, 1))
        self.assertEqual(self.commands.count("LIST"), 5)
        self.assertEqual(self.commands.count("MLSD"), 5)
        self.assertEqual(self.commands.count("XQUOTA"), 5)
        print("ELAPSED", *samples, "LOGINS", self.commands.count("USER"))

    def test_wan_refresh_remembers_unsupported_quota_but_refreshes_directory(self):
        for expected in (2, 3):
            self.tool("key", "F5")
            self.wait_for(lambda: self.commands.count("LIST") == expected)
        self.assertEqual(self.commands.count("MLSD"), 3)
        self.assertEqual(self.commands.count("USER"), 1)
        self.assertEqual(self.commands.count("XQUOTA"), 1)

    def test_browse_fresh_views_then_download(self):
        self.tool("key", "Right", "End", "Return")
        self.wait_for(lambda: len(self.listed) == 2)
        (self.folder / "photos" / "new.txt").write_bytes(b"created after listing")
        self.tool("key", "F5")
        self.wait_for(lambda: len(self.listed) == 3)
        self.assertEqual(self.commands.count("TYPE"), 1, self.commands)
        self.assertEqual(self.commands.count("MLSD"), 3, self.commands)
        self.assertEqual(self.commands.count("LIST"), 3, self.commands)
        self.tool("key", "Right", "End", "Return")
        target = self.local / "new.txt"
        self.wait_for(lambda: target.is_file())
        self.assertEqual(target.read_bytes(), b"created after listing")
        self.assertGreaterEqual(self.commands.count("MLSD"), 4)
        self.assertEqual(self.commands.count("TYPE"), 2)
        self.assertEqual(self.rejected, 0)
        self.assertEqual(self.commands.count("USER"), 1, self.commands)
        self.wait_for(lambda: self.closed == 1)

    def test_wan_download_then_new_file_on_same_login(self):
        self.tool("key", "Right", "End", "Return")
        self.wait_for(lambda: (self.local / "sample.bin").is_file())
        self.assertEqual((self.local / "sample.bin").read_bytes(), b"original")
        old = self.commands.count("MLSD")
        (self.folder / "zulu.bin").write_bytes(b"new after the download")
        self.tool("key", "F5")
        self.wait_for(lambda: self.commands.count("MLSD") > old)
        self.tool("key", "Right", "End", "Return")
        self.wait_for(lambda: (self.local / "zulu.bin").is_file())
        self.assertEqual((self.local / "zulu.bin").read_bytes(), b"new after the download")
        self.assertEqual(self.commands.count("USER"), 1, self.commands)
        self.assertEqual(self.commands.count("RETR"), 2, self.commands)
        self.assertEqual(self.rejected, 0)
        self.tool("key", "ctrl+d")
        self.wait_for(lambda: self.closed == 1)

    def warm_arrival(self, change):
        # Use only this test's private handler. Record every command
        # through the normal hook, including any post-transfer probe.
        target = self.folder / "sample.bin"
        handler = self.server.handler
        old_store, old_probe, old_status = handler.ftp_STOR, handler.ftp_MLST, handler.ftp_STAT

        def store(ftp, path, mode="w"):
            if change.startswith("link"):
                target.symlink_to("missing")
            else:
                target.write_bytes(b"another writer")
            return old_store(ftp, path, mode)

        def probe(ftp, path):
            if Path(path) == target and change in ("file", "file_no_stat", "before"):
                return ftp.respond("550 No such file or directory.")
            return old_probe(ftp, path)

        def status(ftp, path):
            if change.endswith("no_stat"):
                return ftp.respond("502 Unsupported command.")
            return old_status(ftp, path)

        if change == "before":
            target.write_bytes(b"another writer")
        else:
            handler.ftp_STOR = store
        handler.ftp_MLST, handler.ftp_STAT = probe, status
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: self.closed or "RNTO" in self.commands)
        self.assertEqual(self.commands.count("STOR"), int(change != "before"), self.commands)
        self.assertNotIn("RNFR", self.commands)
        self.assertNotIn("RNTO", self.commands)
        if change.startswith("link"):
            self.assertTrue(target.is_symlink())
            self.assertEqual(str(target.readlink()), "missing")
        else:
            self.assertEqual(target.read_bytes(), b"another writer")

    def test_wan_upload_warm_late_link(self):
        self.warm_arrival("link")

    def test_wan_upload_warm_late_file(self):
        self.warm_arrival("file")

    def test_wan_upload_warm_late_link_no_stat(self):
        self.warm_arrival("link_no_stat")

    def test_wan_upload_warm_late_file_no_stat(self):
        self.warm_arrival("file_no_stat")

    def test_wan_upload_warm_late_visible(self):
        self.warm_arrival("visible")

    def test_wan_upload_warm_visible_in_mlsd(self):
        self.warm_arrival("before")

    def test_wan_upload_fresh_single_late_link_empty(self):
        self.warm_arrival("link")

    def test_wan_upload_fresh_single_late_file_empty(self):
        self.warm_arrival("file")

    def test_wan_download_warm_link_followed_by_status(self):
        # Preserve the inode, size, timestamp and bytes, replacing the
        # selected name with a link after the initial directory scan.
        # MLST and the server's STAT follow it. LIST still shows a link.
        handler = self.server.handler
        old_probe, old_status = handler.ftp_MLST, handler.ftp_STAT
        target = self.folder / "sample.bin"
        original = self.folder / "photos" / "original"
        before = []

        def probe(ftp, path):
            if Path(path) == target and not before:
                before.extend(ftp.fs.format_list(str(self.folder), ["photos", "sample.bin"]))
                target.rename(original)
                target.symlink_to("photos/original")
            return old_probe(ftp, path)

        def status(ftp, path):
            if before and Path(path) == self.folder:
                lines = b"".join(before).decode("ascii")
                return ftp.respond(f'213-Status of "/":\r\n{lines}213 End of status.')
            return old_status(ftp, path)

        handler.ftp_MLST, handler.ftp_STAT = probe, status
        self.tool("key", "Right", "End", "Return")
        self.wait_for(lambda: self.closed or "RETR" in self.commands)
        self.assertTrue(target.is_symlink(), self.commands)
        self.assertNotIn("RETR", self.commands)
        self.assertFalse((self.local / "sample.bin").exists())

    def test_wan_upload_then_expired_login_never_replays_the_upload(self):
        remote = self.folder / "sample.bin"
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: remote.is_file() and "RNTO" in self.commands and
                      "MLSD" in self.commands[self.commands.index("RNTO"):])
        self.assertEqual(self.commands.count("USER"), 1)
        self.invalid = "expired_after_upload"
        (self.local / "sample.bin").unlink()
        views = self.commands.count("MLSD")
        self.tool("key", "F5")
        self.wait_for(lambda: self.commands.count("MLSD") > views)
        self.tool("key", "Right", "End", "Return")
        self.wait_for(lambda: (self.local / "sample.bin").is_file())
        self.assertIsNone(self.invalid)
        self.assertEqual(self.commands.count("USER"), 2, self.commands)
        self.assertEqual(self.commands.count("STOR"), 1)
        self.assertEqual(self.commands.count("RNTO"), 1)
        self.assertEqual((self.local / "sample.bin").read_bytes(), remote.read_bytes())

    def check_warm_download_group(self, incomplete):
        # A warmed root selection may overlap TYPE with read-only checks.
        # Withhold its reply until MLST arrives to prove that ordering.
        handler = self.server.handler
        binary, probe = handler.ftp_TYPE, handler.ftp_MLST
        waiting, paired = [], []

        def hold(ftp, mode):
            if not paired and not waiting and mode == "I":
                waiting.append(ftp)
                return
            return binary(ftp, mode)

        def release(ftp, path):
            if waiting and waiting[0] is ftp:
                paired.append(Path(path))
                binary(waiting.pop(), "I")
                if incomplete:
                    return ftp.respond("150 Still preparing file status")
            return probe(ftp, path)

        handler.ftp_TYPE, handler.ftp_MLST = hold, release
        self.tool("key", "Right", "End", "Return")
        output = self.local / "sample.bin"
        self.wait_for(lambda: self.closed or output.exists())
        self.assertEqual(paired, [self.folder / "sample.bin"], self.commands)
        self.assertEqual(self.commands.count("USER"), 1)
        if incomplete:
            self.assertNotIn("RETR", self.commands)
            self.assertFalse(output.exists())
        else:
            self.assertEqual(output.read_bytes(), b"original")
            before = self.commands[:self.commands.index("RETR")]
            self.assertEqual(before.count("MLSD"), 2)
            self.assertEqual(before.count("LIST"), 2)

    def test_wan_warm_download_groups_type_with_inspection(self):
        self.check_warm_download_group(False)

    def test_wan_warm_download_rejects_incomplete_group(self):
        self.check_warm_download_group(True)

    def test_wan_warm_download_gets_two_fresh_control_views(self):
        self.tool("key", "Right", "End", "Return")
        self.wait_for(lambda: (self.local / "sample.bin").is_file())
        self.assertEqual((self.local / "sample.bin").read_bytes(), b"original")
        self.assertEqual(self.requests[:4], [("MLSD", "/"), ("LIST", "/"),
                                            ("MLST", "/sample.bin"), ("STAT", "/")])
        self.assertEqual(self.commands[:self.commands.index("RETR")].count("LIST"), 2)
        self.assertEqual(self.commands[:self.commands.index("RETR")].count("MLSD"), 2)

    def test_wan_refused_status_uses_fresh_list(self):
        self.invalid = "status_disabled"
        self.tool("key", "Right", "End", "Return")
        self.wait_for(lambda: (self.local / "sample.bin").is_file())
        self.assertEqual(self.requests[3:6], [("STAT", "/"), ("MLSD", "/"), ("LIST", "/")])

    def test_wan_partial_status_uses_fresh_list(self):
        self.invalid = "status_partial"
        self.tool("key", "Right", "End", "Return")
        self.wait_for(lambda: (self.local / "sample.bin").is_file())
        self.assertEqual(self.requests[3:6], [("STAT", "/"), ("MLSD", "/"), ("LIST", "/")])

    def test_wan_warm_download_rejects_changed_status(self):
        # Only STAT exposes the link. The name, length, inode and mtime
        # still match the initial listing and both later data channels.
        handler = self.server.handler
        previous = handler.ftp_STAT

        def status(ftp, path):
            if Path(path) == self.folder:
                return ftp.respond('213-Status of "/":\r\n'
                                   'lrwxrwxrwx   1 user group 8 Sep 10 12:34 sample.bin -> original\r\n'
                                   '213 End of status.')
            return previous(ftp, path)

        handler.ftp_STAT = status
        self.tool("key", "Right", "End", "Return")
        output = self.local / "sample.bin"
        self.wait_for(lambda: self.closed or output.exists())
        self.assertIn(("STAT", "/"), self.requests)
        self.assertNotIn("RETR", self.commands)
        self.assertFalse(output.exists())

    def test_wan_changed_link_blocks_download(self):
        self.invalid = "status_link"
        self.tool("key", "Right", "End", "Return")
        self.wait_for(lambda: self.closed > 0)
        self.assertIn(("STAT", "/"), self.requests)
        self.assertNotIn("RETR", self.commands)
        self.assertFalse((self.local / "sample.bin").exists())

    def send_fresh(self, fault=None):
        self.invalid = fault
        self.tool("key", "Left", "End", "ctrl+c", "Right", "ctrl+v")
        single = "_single_" in self._testMethodName
        target = self.folder / ("sample.bin" if single else "archive/sample.bin")
        if not fault or fault == "refuse_status":
            self.wait_for(target.is_file)
            self.assertEqual(target.read_bytes(), self.payload)
            self.assertEqual(target.stat().st_mtime, 1_700_000_001)
            self.assertEqual(self.commands.count("STOR"), 1)
            self.assertEqual(self.commands.count("RNTO"), 1)
            self.assertEqual(list(target.parent.iterdir()), [target])
        else:
            self.wait_for(lambda: self.closed or "RNTO" in self.commands)
            self.assertNotIn("RNFR", self.commands)
            self.assertNotIn("RNTO", self.commands)
            if fault in ("changed_parent", "folder_taken"):
                self.assertNotIn("STOR", self.commands)
            else:
                self.assertIn("STOR", self.commands)
            if fault in ("folder_taken", "late_file"):
                self.assertEqual(target.read_bytes(), b"another writer")
            else:
                self.assertFalse(target.exists())

    def test_wan_upload_fresh_folder_empty(self):
        self.send_fresh()
        start = self.commands.index("MKD")
        self.assertEqual(self.commands[start - 3:start + 6],
                         ["TYPE", "MLST", "STAT", "MKD", "MLST", "MLST", "STAT", "EPSV", "STOR"])
        self.assertEqual(self.commands[start + 6:start + 12], ["MFMT", "SIZE", "MLST", "STAT", "RNFR", "RNTO"])

    def test_wan_upload_fresh_single_populated(self):
        self.tool("key", "Left", "End", "ctrl+c", "Right", "ctrl+v")
        target = self.folder / "sample.bin"
        self.wait_for(target.is_file)
        self.assertEqual(target.read_bytes(), self.payload)
        self.assertEqual(target.stat().st_mtime, 1_700_000_001)
        self.assertCountEqual(self.folder.iterdir(), [self.folder / "photos", target])
        self.assertEqual(self.commands.count("USER"), 1)
        self.assertEqual(self.commands.count("STOR"), 1)
        self.assertEqual(self.commands.count("RNTO"), 1)
        start = self.commands.index("STOR")
        self.assertEqual(self.commands[start - 8:start],
                         ["TYPE", "MLST", "STAT", "EPSV", "MLSD", "EPSV", "LIST", "EPSV"])
        self.assertEqual(self.commands[start + 1:start + 7], ["MFMT", "SIZE", "MLST", "STAT", "RNFR", "RNTO"])

    def check_fresh_dispute(self, fault):
        self.invalid = fault
        self.tool("key", "Left", "End", "ctrl+c", "Right", "ctrl+v")
        self.wait_for(lambda: self.closed or "STOR" in self.commands)
        self.assertIn("STAT", self.sessions[0])
        self.assertEqual(self.sessions[0].count("MLSD"), 2)
        self.assertEqual(self.sessions[0].count("LIST"), 2)
        self.assertNotIn("STOR", self.commands)
        self.assertNotIn("RNFR", self.commands)
        self.assertNotIn("DELE", self.commands)

    def test_wan_upload_fresh_single_link_only_in_list(self):
        self.check_fresh_dispute("list_only_link")
        self.assertEqual((self.folder / "sample.bin").readlink(), Path("missing"))

    def test_wan_upload_fresh_single_link_only_in_list_empty(self):
        self.check_fresh_dispute("list_only_link")
        self.assertEqual((self.folder / "sample.bin").readlink(), Path("missing"))

    def test_wan_upload_fresh_single_small_link_only_in_list(self):
        self.check_fresh_dispute("list_only_link")
        self.assertEqual((self.folder / "sample.bin").readlink(), Path("missing"))

    def test_wan_upload_fresh_single_small_link_only_in_list_empty(self):
        self.check_fresh_dispute("list_only_link")
        self.assertEqual((self.folder / "sample.bin").readlink(), Path("missing"))

    def test_wan_upload_fresh_single_small_existing_stage_empty(self):
        self.check_fresh_dispute("stage_name")
        self.assertEqual(self.occupant.read_bytes(), b"another writer")
        self.assertFalse((self.folder / "sample.bin").exists())

    def test_wan_upload_fresh_single_hidden_link_empty(self):
        target = self.folder / "sample.bin"
        target.symlink_to("missing")
        self.check_fresh_dispute("hidden_link")
        self.assertEqual(target.readlink(), Path("missing"))

    def test_wan_upload_fresh_single_small_stage_link_empty(self):
        self.check_fresh_dispute("stage_link")
        self.assertEqual(self.occupant.readlink(), Path("missing"))
        self.assertFalse((self.folder / "missing").exists())

    def test_wan_upload_fresh_single_refused_list_empty(self):
        self.check_fresh_dispute("refuse_list")
        self.assertFalse(any(self.folder.iterdir()))

    def test_wan_upload_fresh_single_file_only_in_mlsd(self):
        self.check_fresh_dispute("mlsd_only_file")
        self.assertFalse((self.folder / "sample.bin").exists())

    def test_wan_upload_fresh_single_arrives_during_mlsd(self):
        self.check_fresh_dispute("changed_after_status")
        self.assertEqual((self.folder / "sample.bin").read_bytes(), b"another writer")

    def test_wan_upload_fresh_single_existing_stage(self):
        self.check_fresh_dispute("stage_name")
        self.assertEqual(self.occupant.read_bytes(), b"another writer")
        self.assertFalse((self.folder / "sample.bin").exists())

    def test_wan_upload_fresh_single_ambiguous_reply(self):
        self.invalid = "unknown_missing"
        self.tool("key", "Left", "End", "Return")
        target = self.folder / "sample.bin"
        self.wait_for(target.is_file)
        self.assertEqual(target.read_bytes(), self.payload)
        before = self.commands[:self.commands.index("STOR")]
        self.assertEqual(before.count("MLST"), 1, before)
        self.assertEqual(before.count("MLSD"), 3, before)
        self.assertEqual(before.count("LIST"), 3, before)

    def test_wan_upload_fresh_single_empty(self):
        self.send_fresh()
        self.assertEqual(self.commands[:self.commands.index("STOR")].count("MLSD"), 2)

    def test_wan_upload_fresh_fallback_empty(self):
        self.send_fresh("refuse_status")
        self.assertGreaterEqual(self.commands[:self.commands.index("STOR")].count("LIST"), 3)

    def test_wan_upload_fresh_folder_taken_empty(self):
        self.send_fresh("folder_taken")

    def test_wan_upload_fresh_changed_parent_empty(self):
        self.send_fresh("changed_parent")

    def test_wan_upload_fresh_late_empty(self):
        self.send_fresh("late_file")

    def test_wan_upload_fresh_length_empty(self):
        self.send_fresh("wrong_length")

    def test_wan_upload_fresh_time_empty(self):
        self.send_fresh("wrong_time")

    def test_wan_upload_fresh_denied_time_empty(self):
        # Unrequested readback is bounded. The server refused MFMT on
        # a file larger than that budget, so keep the unverified stage.
        self.send_fresh("deny_time")
        self.assertNotIn("RETR", self.commands)
        self.assertNotIn("DELE", self.commands)
        stage, = (self.folder / "archive").iterdir()
        self.assertEqual(stage.read_bytes(), self.payload)

    def test_wan_upload_fresh_small_denied_time_empty(self):
        self.send_fresh("deny_time")
        self.assertIn("RETR", self.commands)
        self.assertIn("DELE", self.commands)
        self.assertFalse(any(path.is_file() for path in self.folder.rglob("*")))

    def test_wan_upload_fresh_small_changed_stage_empty(self):
        self.send_fresh("changed_stage")
        self.assertIn("RETR", self.commands)
        self.assertNotIn("DELE", self.commands)
        stage, = (self.folder / "archive").iterdir()
        self.assertEqual(stage.read_bytes(), b"X" * len(self.payload))

    def test_wan_upload_fresh_incomplete_empty(self):
        self.send_fresh("incomplete")

    def wan_upload_to_new_name(self):
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: (self.folder / "sample.bin").is_file())
        self.assertEqual((self.folder / "sample.bin").read_bytes(), b"original")
        before = self.commands[:self.commands.index("STOR")]
        probe = before.index("STAT")
        self.assertEqual(before[probe - 2:probe + 6],
                         ["TYPE", "MLST", "STAT", "EPSV", "MLSD", "EPSV", "LIST", "EPSV"])
        # A name probe is only a hint. Both views must follow it, and
        # the source and destination must still agree at publication.
        self.assertLess(before.index("MLST"), probe)
        self.assertEqual(before.count("MLSD"), 2, before)
        self.assertEqual(before.count("LIST"), 2, before)
        self.assertEqual(before.count("STAT"), 1, before)
        self.assertEqual(before.count("MLST"), 1, before)
        store = self.commands.index("STOR")
        self.assertEqual(self.commands[store:store + 7], ["STOR", "MFMT", "SIZE", "MLST", "STAT", "RNFR", "RNTO"])

    def test_wan_upload_new_file(self):
        self.wan_upload_to_new_name()

    def test_wan_upload_empty(self):
        self.wan_upload_to_new_name()

    def retry_reserved_listing(self, fault):
        self.invalid = fault
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: (self.folder / "sample.bin").is_file())
        probe = self.commands.index("STAT")
        self.assertEqual(self.commands[probe:probe + 7],
                         ["STAT", "EPSV", "MLSD", "EPSV", "MLSD", "EPSV", "LIST"])
        self.assertEqual(self.commands.count("USER"), 1)
        self.assertEqual(self.commands.count("STOR"), 1)
        self.assertEqual((self.folder / "sample.bin").read_bytes(), b"original")

    def test_wan_upload_status_invalidates_passive_socket(self):
        self.retry_reserved_listing("reset_passive")

    def test_wan_upload_needs_fresh_epsv_after_503_empty(self):
        self.retry_reserved_listing("need_epsv")

    def test_wan_upload_incomplete_status_stops_before_listing(self):
        self.invalid = "incomplete_status"
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: self.closed > 0)
        # Failure may trigger a display refresh on a fresh login. Never
        # reuse the connection still awaiting a status completion.
        self.assertEqual(self.sessions[0][-2:], ["STAT", "EPSV"], self.sessions)
        self.assertEqual(self.commands.count("USER"), 1)
        self.assertNotIn("STOR", self.commands)

    def test_wan_upload_denied_status_gets_a_second_data_listing(self):
        self.invalid = "status_disabled"
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: (self.folder / "sample.bin").is_file())
        probe = self.commands.index("STAT")
        self.assertEqual(self.commands[probe:probe + 6], ["STAT", "EPSV", "EPSV", "MLSD", "EPSV", "LIST"])
        self.assertEqual(self.commands.count("STOR"), 1)
        self.assertEqual((self.folder / "sample.bin").read_bytes(), b"original")

    def test_wan_upload_destination_arrives_between_control_and_data(self):
        self.invalid = "changed_after_status"
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: self.closed > 0)
        self.assertEqual((self.folder / "sample.bin").read_bytes(), b"another writer")
        self.assertNotIn("STOR", self.commands)

    def test_wan_upload_refused_store_is_never_published(self):
        self.invalid = "refuse_store"
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: self.closed > 0)
        self.assertEqual(self.commands.count("STOR"), 1)
        self.assertNotIn("RNFR", self.commands)
        self.assertEqual(list(self.folder.iterdir()), [self.folder / "photos"])

    def test_wan_upload_lost_store_reply_preserves_unknown_stage(self):
        self.check_unknown_stage("lost_store")

    def test_wan_upload_fresh_single_lost_store_reply(self):
        self.check_unknown_stage("lost_store")

    def test_wan_upload_fresh_single_refused_store_with_draft(self):
        self.check_unknown_stage("refuse_after_create")

    def check_unknown_stage(self, fault):
        self.invalid = fault
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: self.commands.count("USER") > 1 and self.closed > 1)
        self.assertEqual(self.commands.count("STOR"), 1)
        self.assertNotIn("DELE", self.commands)
        self.assertNotIn("RNFR", self.commands)
        self.assertFalse((self.folder / "sample.bin").exists())
        self.assertEqual([p.read_bytes() for p in self.folder.glob(".miftp-*.part")], [b"keep this"])

    def test_wan_upload_repeat_empty(self):
        # A successful STAT of an empty directory teaches no named
        # entries. On the next upload learn against a new full LIST.
        for i, name in enumerate(("sample.bin", "bravo.bin", "alpha.bin")):
            previous = len(self.commands)
            self.tool("key", "Left", "End", *(["Up"] * i), "Return")
            self.wait_for(lambda: (self.folder / name).is_file() and
                          "MLSD" in self.commands[self.commands.index("RNTO", previous):])
            self.assertEqual((self.folder / name).read_bytes(), (self.local / name).read_bytes())
            checks = self.commands[previous:self.commands.index("STOR", previous)]
            self.assertIn("MLST", checks)
            self.assertIn("MLSD", checks)
            self.assertIn("STAT", checks)
            self.assertIn("LIST", checks)
            self.assertLess(checks.index("MLSD"), checks.index("LIST"))
        self.assertEqual(self.commands.count("USER"), 1)
        self.assertEqual(self.commands.count("STOR"), 3)
        self.assertEqual(self.commands.count("RNTO"), 3)

    def test_wan_upload_connect_first_server_rechecks_on_fresh_login(self):
        self.invalid = "need_connect"
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: (self.folder / "sample.bin").is_file())
        self.assertEqual(self.sessions[0][-1], "STOR", self.sessions)
        first = self.commands.index("STOR")
        again = self.commands.index("STOR", first + 1)
        self.assertIn("USER", self.commands[first:again])
        self.assertTrue({"MLST", "LIST"} & set(self.commands[first:again]), self.commands)
        self.assertNotIn("DELE", self.commands)
        self.assertEqual((self.folder / "sample.bin").read_bytes(), b"original")

    def test_wan_upload_connect_refusal_cannot_replace_a_surprise_stage(self):
        self.check_unknown_stage("refuse_after_create")

    def check_range_upload(self, count):
        self.server.max_cons_per_ip = count
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: (self.folder / "sample.bin").is_file())
        source = self.local / "sample.bin"
        with source.open("rb") as original, (self.folder / "sample.bin").open("rb") as saved:
            while block := original.read(1024 * 1024):
                if block != saved.read(len(block)):
                    self.fail(f"Range content mismatch near byte {original.tell()}")
            self.assertFalse(saved.read(1))
        self.assertEqual(self.commands.count("ALLOC"), 1, self.commands)
        self.assertEqual(self.commands.count("PSTOR"), count, self.commands)
        self.assertEqual(len(set(port for _, _, port in self.parts)), count)
        end = 0
        for start, size, _ in sorted(self.parts):
            self.assertEqual(start, end)
            self.assertGreater(size, 0)
            end += size
        self.assertEqual(end, source.stat().st_size)

    @unittest.skipUnless(os.getenv("MIFTP_BROWSE_BENCH") == "1", "optional 256 MiB upload")
    def test_wan_upload_ftpsrv_range_distant(self):
        self.check_range_upload(4)
        self.assertEqual(self.rejected, 0)

    @unittest.skipUnless(os.getenv("MIFTP_BROWSE_BENCH") == "1", "optional 256 MiB upload")
    def test_wan_upload_ftpsrv_range_distant_limit(self):
        self.check_range_upload(2)
        self.assertEqual(self.rejected, 2)

    @unittest.skipUnless(os.getenv("MIFTP_BROWSE_BENCH") == "1", "optional 256 MiB upload")
    def test_wan_upload_ftpsrv_range_distant_one(self):
        self.check_range_upload(1)
        self.assertEqual(self.rejected, 1)

    @unittest.skipUnless(os.getenv("MIFTP_BROWSE_BENCH") == "1", "optional 256 MiB upload")
    def test_wan_upload_ftpsrv_range_distant_cancel(self):
        self.server.max_cons_per_ip = 4
        self.held = 0
        self.invalid = "hold_login"
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: self.held == 2 and "ALLOC" in self.commands)
        self.tool("key", "Escape")
        started = time.monotonic()
        self.wait_for(lambda: self.closed >= 4)
        self.assertLess(time.monotonic() - started, 3.)
        self.assertNotIn("PSTOR", self.commands)
        self.assertNotIn("RNTO", self.commands)
        self.assertFalse((self.folder / "sample.bin").exists())

    def check_paired_publication(self, problem):
        self.invalid = problem
        self.paired = None
        self.server.max_cons_per_ip = 2
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: self.paired and self.closed >= 2)
        self.assertEqual(self.paired, ("MLST", "/sample.bin"))
        self.assertNotIn("RNFR", self.commands)
        self.assertNotIn("RNTO", self.commands)
        if problem == "late_target":
            self.assertEqual((self.folder / "sample.bin").read_bytes(), b"another writer")
        else:
            self.assertNotIn("DELE", self.commands)
            self.assertFalse((self.folder / "sample.bin").exists())
            stage, = self.folder.glob("*.part")
            self.assertEqual(stage.read_bytes(), self.payload)

    def test_wan_upload_ftpsrv_range_size_mismatch(self):
        self.check_paired_publication("short_stage")

    def test_wan_upload_ftpsrv_range_size_unfinished(self):
        self.check_paired_publication("pending_stage")

    def test_wan_upload_ftpsrv_range_late_target(self):
        self.check_paired_publication("late_target")

    def test_wan_upload_ftpsrv_range_pair(self):
        self.check_range_upload(2)
        before = self.commands[:self.commands.index("ALLOC")]
        self.assertEqual(before.count("USER"), 2, before)
        self.assertNotIn("STOR", self.commands)

    def test_wan_upload_ftpsrv_range_renews_only_the_publisher(self):
        self.check_range_upload(2)
        self.wait_for(lambda: len(self.listed) >= 3)
        self.assertEqual(self.commands.count("USER"), 2, self.sessions)
        published, = (s for s in self.sessions if "RNTO" in s)
        self.assertIn("MLSD", published[published.index("RNTO") + 1:])
        self.tool("key", "F5")
        self.wait_for(lambda: len(self.listed) >= 4)
        self.assertEqual(self.commands.count("USER"), 2, self.sessions)
        self.tool("key", "ctrl+d")
        self.wait_for(lambda: self.closed == 2)

    def test_wan_upload_ftpsrv_range_one_login(self):
        self.check_range_upload(1)
        self.assertEqual(self.rejected, 1)

    def test_wan_upload_ftpsrv_range_taken(self):
        self.server.max_cons_per_ip = 2
        self.invalid = "stage_taken"
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: self.closed >= 2)
        self.assertNotIn("ALLOC", self.commands)
        self.assertNotIn("PSTOR", self.commands)
        occupant, = self.folder.glob("*.part")
        self.assertEqual(occupant.read_bytes(), b"unrelated file")

    def test_wan_upload_ftpsrv_range_replaced(self):
        self.server.max_cons_per_ip = 2
        self.invalid = "stage_replaced"
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: self.closed >= 2)
        self.assertIn("PSTOR", self.commands)
        self.assertNotIn("RNFR", self.commands)
        self.assertNotIn("DELE", self.commands)
        self.assertFalse((self.folder / "sample.bin").exists())
        self.assertEqual(self.swapped.read_bytes(), b"unrelated file")

    def test_wan_upload_ftpsrv_range_cancel(self):
        self.server.max_cons_per_ip = 2
        self.invalid = "hold_space"
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: self.commands.count("XQUOTA") == 2 and len(self.sessions) == 2)
        self.tool("key", "Escape")
        self.wait_for(lambda: self.closed >= 2)
        self.assertNotIn("ALLOC", self.commands)
        self.assertNotIn("PSTOR", self.commands)
        self.assertFalse((self.folder / "sample.bin").exists())

    def test_wan_upload_ftpsrv_range_no_space(self):
        self.server.max_cons_per_ip = 2
        self.invalid = "account_full"
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: self.closed >= 2)
        self.assertNotIn("ALLOC", self.commands)
        self.assertNotIn("PSTOR", self.commands)
        self.assertFalse((self.folder / "sample.bin").exists())

    def test_wan_upload_ftpsrv_new(self):
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: (self.folder / "sample.bin").is_file())
        before = self.commands[:self.commands.index("STOR")]
        self.assertEqual(before.count("USER"), 1, before)
        self.assertEqual(before.count("MLSD"), 1, before)
        self.assertEqual(before.count("LIST"), 1, before)
        self.assertIn(["MLST", "SIZE"], [before[i:i + 2] for i in range(len(before))], before)
        self.assertEqual((self.folder / "sample.bin").read_bytes(), b"original")

    def test_wan_upload_ftpsrv_known(self):
        start = len(self.commands)
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: self.commands.count("LIST") >= 2)
        self.assertNotIn("MLST", self.commands[start:self.commands.index("LIST", start)])
        self.assertNotIn("STOR", self.commands)
        self.assertEqual((self.folder / "sample.bin").read_bytes(), b"existing")

    def test_wan_upload_ftpsrv_changed(self):
        self.invalid = "after_mlst"
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: self.commands.count("LIST") >= 2)
        self.assertIn("SIZE", self.commands)
        self.assertNotIn("STOR", self.commands)
        self.assertNotIn("RNTO", self.commands)
        self.assertEqual((self.folder / "sample.bin").read_bytes(), b"another writer")

    def test_wan_upload_ftpsrv_ambiguous(self):
        self.invalid = "unclear_size"
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: (self.folder / "sample.bin").is_file())
        before = self.commands[:self.commands.index("STOR")]
        self.assertGreaterEqual(before.count("LIST"), 2, before)
        self.assertGreaterEqual(before.count("MLSD"), 2, before)
        self.assertEqual((self.folder / "sample.bin").read_bytes(), b"original")

    def check_ftpsrv_space(self, fault):
        self.invalid = fault
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: self.closed > 0)
        self.assertEqual(self.commands.count("AVBL"), 2, self.commands)
        self.assertNotIn("STOR", self.commands)
        self.assertNotIn("RNTO", self.commands)
        self.assertFalse((self.folder / "sample.bin").exists())

    def test_wan_upload_ftpsrv_volume_full(self):
        self.check_ftpsrv_space("volume_full")

    def test_wan_upload_ftpsrv_account_full(self):
        self.check_ftpsrv_space("account_full")

    def test_wan_upload_ftpsrv_incomplete_space(self):
        self.check_ftpsrv_space("partial_space")

    def test_wan_upload_ftpsrv_swapped_space(self):
        self.check_ftpsrv_space("swapped_space")

    def test_wan_upload_ftpsrv_incomplete(self):
        self.invalid = "partial_size"
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: self.closed > 0)
        self.assertIn("SIZE", self.commands)
        self.assertNotIn("STOR", self.commands)
        self.assertFalse((self.folder / "sample.bin").exists())

    def test_wan_upload_ambiguous_reply_rechecks_directory(self):
        self.invalid = "unknown_missing"
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: (self.folder / "sample.bin").is_file())
        before = self.commands[:self.commands.index("STOR")]
        self.assertEqual(before.count("MLST"), 1, before)
        self.assertEqual(before.count("MLSD"), 3, before)
        self.assertEqual(before.count("LIST"), 3, before)
        self.assertEqual(before.count("STAT"), 1, before)
        self.assertLess(before.index("MLST"), before.index("STAT"))

    def test_wan_upload_late_arrival_prevents_staging(self):
        self.invalid = "arrived"
        self.tool("key", "Left", "End", "Return")
        self.wait_for(lambda: self.closed > 0)
        self.assertNotIn("STOR", self.commands)
        self.assertEqual((self.folder / "sample.bin").read_bytes(), b"another writer")

    def test_tab_change_keeps_warm_login_until_disconnect(self):
        self.assertEqual(self.closed, 0)
        self.tool("key", "ctrl+t")
        time.sleep(.25)
        self.assertEqual(self.closed, 0)
        self.tool("key", "ctrl+w")
        self.tool("key", "F5")
        self.wait_for(lambda: len(self.listed) == 2)
        self.assertEqual(self.commands.count("USER"), 1)
        self.tool("key", "ctrl+d")
        self.wait_for(lambda: self.closed == 1)

    def test_overlapping_control_connection_is_rejected(self):
        with socket.create_connection(self.server.socket.getsockname(), timeout=2) as extra:
            with extra.makefile("rb") as reply:
                self.assertTrue(reply.readline().startswith(b"421 "))
        self.assertEqual(self.rejected, 1)
        self.assertEqual(self.commands.count("USER"), 1)
        self.assertEqual(self.closed, 0)

    def test_round_trip_in_one_event_drain_keeps_its_own_browser(self):
        # Queue both tab switches before SDL can return to the main loop.
        self.app.send_signal(signal.SIGSTOP)
        try:
            self.tool("key", "--delay", "0", "ctrl+t", "ctrl+w", "F5")
        finally:
            self.app.send_signal(signal.SIGCONT)
        self.wait_for(lambda: len(self.listed) == 2)
        self.assertEqual(self.closed, 0)
        self.assertEqual(self.commands.count("USER"), 1)
        self.assertEqual(self.rejected, 0)

    def second_tab(self):
        other = []
        remote = self.home / "other"
        remote.mkdir()
        (remote / "second.txt").write_bytes(b"second server")

        class Second(FTPHandler):
            authorizer = DummyAuthorizer()

            def pre_process_command(self, line, cmd, arg):
                other.append((cmd, arg if cmd in ("LIST", "MLSD", "RETR") else ""))
                super().pre_process_command(line, cmd, arg)

        Second.authorizer.add_user("second", "temporary", str(remote), perm="elr")
        server = FTPServer(("127.0.0.1", 0), Second, ioloop=IOLoop())
        port = self.enterContext(serving(server))
        self.tool("key", "ctrl+t")
        for value in ("127.0.0.1", "second", "temporary"):
            self.tool("type", value)
            self.tool("key", "Tab")
        self.tool("type", str(port))
        self.tool("key", "Return")
        self.wait_for(lambda: ("XQUOTA", "") in other)
        return other

    def test_slow_tab_does_not_block_another_site_or_its_download(self):
        self.hold = True
        count = len(self.commands)
        self.tool("key", "F5")
        self.wait_for(lambda: "EPSV" in self.commands[count:])
        other = self.second_tab()
        self.assertEqual(self.closed, 0)
        self.tool("key", "F5")
        self.wait_for(lambda: other.count(("LIST", "/")) == 2)
        self.tool("key", "ctrl+shift+Tab", "ctrl+w")
        self.wait_for(lambda: self.closed == 1)
        self.tool("key", "F5")
        self.wait_for(lambda: other.count(("LIST", "/")) == 3)
        self.tool("key", "Right", "End", "Return")
        target = self.local / "second.txt"
        self.wait_for(target.is_file)
        self.assertEqual(target.read_bytes(), b"second server")
        self.assertEqual(other.count(("USER", "")), 1)
        self.assertEqual(self.commands.count("USER"), 1)
        self.assertNotIn("RETR", self.commands)

    def test_each_site_reuses_its_own_browser(self):
        other = self.second_tab()
        self.tool("key", "ctrl+Tab", "Right", "End", "Return")
        self.wait_for(lambda: len(self.listed) == 2)
        self.assertIn(("LIST", "/photos"), self.requests)
        self.tool("key", "ctrl+Tab", "F5")
        self.wait_for(lambda: other.count(("LIST", "/")) == 2)
        self.assertNotIn(("LIST", "/photos"), other)
        self.assertEqual(other.count(("USER", "")), 1)
        self.assertEqual(self.commands.count("USER"), 1)
        self.assertEqual(self.closed, 0)

    def test_dialog_releases_without_refresh(self):
        previous = self.commands.copy()
        self.tool("key", "Right", "End", "F2")
        self.wait_for(lambda: self.closed == 1)
        self.assertEqual(previous, self.commands)

    def test_stale_socket_reconnects_once(self):
        self.closed_port = True
        self.tool("key", "F5")
        self.wait_for(lambda: len(self.listed) == 2)
        self.assertEqual(self.commands.count("USER"), 2)
        self.assertEqual(self.rejected, 0)

    def check_idle_replacement(self, fault):
        count = len(self.commands)
        self.idle_fault = fault
        start = time.monotonic()
        self.tool("key", "F5")
        self.wait_for(lambda: len(self.listed) == 2)
        if fault == "timeout":
            self.assertGreaterEqual(self.listed[-1] - start, 1)
        self.assertEqual(self.commands[count:count + 2], ["EPSV", "USER"])
        self.assertEqual(self.commands.count("USER"), 2)
        self.assertEqual(self.closed, 1)
        self.assertEqual(self.rejected, 0)

    def test_idle_530_reconnects_once(self):
        self.check_idle_replacement("signed_out")

    def test_idle_timeout_reconnects_once(self):
        self.check_idle_replacement("timeout")

    def test_second_expiration_needs_a_new_request(self):
        self.expire = 2
        self.tool("key", "F5")
        self.wait_for(lambda: self.closed == 2)
        self.assertEqual(self.commands.count("USER"), 2)
        self.assertEqual(len(self.listed), 1)
        self.tool("key", "F5")
        self.wait_for(lambda: len(self.listed) == 2)
        self.assertEqual(self.commands.count("USER"), 3)

    def check_invalid(self, kind):
        self.invalid = kind
        self.tool("key", "F5")
        self.wait_for(lambda: self.closed == 1)
        self.assertEqual(self.commands.count("USER"), 1, self.commands)
        self.assertEqual(len(self.listed), 1, self.commands)
        self.assertEqual(self.rejected, 0)

    def test_malformed_passive_reply_does_not_reconnect(self):
        self.check_invalid("passive")

    def test_partial_passive_reply_does_not_reconnect(self):
        self.check_invalid("partial")

    def test_preliminary_passive_reply_does_not_reconnect(self):
        self.check_invalid("preliminary")

    def test_malformed_expiry_does_not_reconnect(self):
        self.check_invalid("malformed_expiry")

    def test_malformed_listing_does_not_reconnect(self):
        self.check_invalid("machine")

    def test_disputed_listing_does_not_reconnect(self):
        self.check_invalid("dispute")

    def enter_live_folder(self, fault):
        self.invalid = fault
        self.tool("key", "Right", "End", "Return")
        self.wait_for(lambda: len(self.listed) == 2 or self.closed)
        self.assertEqual(len(self.listed), 2, self.requests)
        self.assertEqual(self.requests.count(("MLSD", "/data")), 2)
        self.assertEqual(self.requests.count(("LIST", "/data")), 2)
        self.assertEqual(self.commands.count("USER"), 1)
        self.assertNotIn("STOR", self.commands)
        self.assertNotIn("RETR", self.commands)

    def test_live_directory_allows_navigation_around_a_changing_file(self):
        self.enter_live_folder("persistent")
        self.capture("live-directory")
        self.tool("key", "Right", "Home", "Return")
        self.wait_for(lambda: len(self.listed) == 3)
        self.assertIn(("MLSD", "/data/stable"), self.requests)
        self.assertEqual(self.commands.count("USER"), 1)

    def test_live_directory_on_initial_connection(self):
        self.assertEqual(self.requests.count(("MLSD", "/")), 2)
        self.assertEqual(self.requests.count(("LIST", "/")), 2)
        self.tool("key", "Right", "End", "Return")
        self.wait_for(lambda: len(self.listed) == 2)
        self.assertEqual(self.requests.count(("MLSD", "/data")), 1)
        self.assertEqual(self.requests.count(("LIST", "/data")), 1)
        self.assertEqual(self.commands.count("USER"), 1)

    def test_live_directory_recovers_a_transient_mismatch(self):
        self.enter_live_folder("transient")
        self.tool("key", "F5")
        self.wait_for(lambda: len(self.listed) == 3)
        self.assertEqual(self.requests.count(("MLSD", "/data")), 3)
        self.assertEqual(self.requests.count(("LIST", "/data")), 3)

    def test_live_directory_recovers_then_downloads_with_a_fresh_check(self):
        self.enter_live_folder("persistent")
        self.invalid = None
        self.tool("key", "F5")
        self.wait_for(lambda: len(self.listed) == 3)
        self.assertEqual(self.requests.count(("LIST", "/data")), 3)
        self.capture("live-directory-refreshed")
        self.tool("key", "Right", "End", "Return")
        target = self.local / "status.log"
        self.wait_for(lambda: target.is_file())
        self.assertEqual(target.read_bytes(), b"live")
        self.assertGreaterEqual(self.requests.count(("LIST", "/data")), 4)
        self.assertEqual(self.commands.count("RETR"), 1)

    def test_live_directory_changed_file_cannot_bypass_download_checks(self):
        self.enter_live_folder("persistent")
        self.tool("key", "Right", "End", "Return")
        self.wait_for(lambda: self.closed)
        self.assertGreaterEqual(self.requests.count(("LIST", "/data")), 3)
        self.assertNotIn("RETR", self.commands)
        self.assertFalse((self.local / "status.log").exists())

    def test_live_directory_empty_secondary_needs_independent_names(self):
        self.enter_live_folder("empty")
        self.assertEqual(self.requests.count(("NLST", "/data")), 1)

    def test_live_directory_empty_primary_needs_independent_names(self):
        self.enter_live_folder("empty-primary")
        self.assertEqual(self.requests.count(("NLST", "/data")), 1)

    def reject_live_folder(self, fault):
        self.invalid = fault
        self.tool("key", "Right", "End", "Return")
        self.wait_for(lambda: self.closed or len(self.listed) > 1)
        self.assertEqual(len(self.listed), 1)
        self.assertEqual(self.commands.count("USER"), 1)
        self.assertEqual(self.requests.count(("LIST", "/data")), 2)
        self.assertEqual(self.requests.count(("NLST", "/data")), int(fault == "bad-names"))

    def test_live_directory_rejects_unconfirmed_names(self):
        self.reject_live_folder("bad-names")

    def test_live_directory_rejects_truncated_retry(self):
        self.reject_live_folder("truncated")

    def test_live_directory_rejects_duplicate_retry(self):
        self.reject_live_folder("duplicate")

    def test_unconfirmed_listing_does_not_reconnect(self):
        self.break_list = True
        self.tool("key", "F5")
        self.wait_for(lambda: self.closed == 1)
        self.assertEqual(self.commands.count("USER"), 1)
        self.assertEqual(len(self.listed), 1)

    def test_cancelled_refresh_does_not_reconnect(self):
        self.hold = True
        count = len(self.commands)
        self.tool("key", "F5")
        self.wait_for(lambda: "EPSV" in self.commands[count:])
        self.tool("key", "Escape")
        self.wait_for(lambda: self.closed == 1)
        self.assertEqual(self.commands.count("USER"), 1)
        self.assertEqual(self.rejected, 0)

    def test_unfinished_capacity_reply_prevents_reuse(self):
        self.incomplete = True
        self.tool("key", "F5")
        self.wait_for(lambda: len(self.listed) == 2 and self.closed == 1)
        self.tool("key", "F5")
        self.wait_for(lambda: len(self.listed) == 3)
        self.assertEqual(self.commands.count("USER"), 2)

    def test_idle_session_is_released_without_traffic(self):
        previous = self.commands.copy()
        self.assertEqual(self.closed, 0)
        self.wait_for(lambda: self.closed == 1)
        self.assertEqual(previous, self.commands)
        self.tool("key", "F5")
        self.wait_for(lambda: len(self.listed) == 2)
        self.assertEqual(self.commands.count("USER"), 2)

    def test_expiration_reconnects_once_and_disconnect_closes(self):
        self.expire = 1
        self.tool("key", "F5")
        self.wait_for(lambda: len(self.listed) == 2)
        self.assertEqual(self.commands.count("USER"), 2, self.commands)
        self.assertEqual(self.closed, 1)
        self.tool("key", "ctrl+d")
        self.wait_for(lambda: self.closed == 2)


if __name__ == "__main__":
    unittest.main()
