#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Drive two private desktop tabs against separate, loopback-only FTP servers."""

import asyncio
import json
import logging
import os
import threading
import time
import unittest

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.log import config_logging
from pyftpdlib.servers import FTPServer

from accessibility_test import DesktopTest


class ServerCopies(DesktopTest):
    def setUp(self):
        config_logging(level=logging.ERROR)
        self.w, self.h = self.start(1152, 768, 1)
        self.scale = min(self.w / 960, self.h / 636, 1)
        self.src, self.dst = self.home / "source", self.home / "target"
        self.reads, self.writes = [], []
        self.on_command = None
        self.src.mkdir()
        self.dst.mkdir()
        self.a = self.serve(self.src, self.reads)
        self.b = self.serve(self.dst, self.writes)

    def serve(self, root, commands, base=FTPHandler):
        case = self

        class Site(base):
            authorizer = DummyAuthorizer()

            def pre_process_command(self, line, cmd, arg):
                commands.append((cmd, "" if cmd in ("PASS", "USER") else arg))
                if case.on_command and case.on_command(self, root, cmd, arg):
                    return
                super().pre_process_command(line, cmd, arg)

        Site.authorizer.add_user("tester", "temporary", str(root), perm="elradfmwMT")
        server = FTPServer(("127.0.0.1", 0), Site, ioloop=IOLoop())
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.close_all)
        return server.socket.getsockname()[1]

    def wait(self, condition, timeout=6):
        deadline = time.monotonic() + timeout
        while not condition():
            self.assertIsNone(self.app.poll())
            if time.monotonic() > deadline:
                self.capture("server-timeout")
                self.fail(f"No result. Source {self.reads[-20:]}, destination {self.writes[-20:]}")
            time.sleep(.02)
        time.sleep(.14)

    def key(self, *keys):
        self.tool("key", *keys)
        time.sleep(.09)

    def click(self, left, top):
        x, y = self.w / 2 + (left - 378) * self.scale, self.h / 2 + (top - 277) * self.scale
        self.tool("mousemove", "--window", self.window, str(round(x)), str(round(y)), "click", "1")
        time.sleep(.1)

    def connect(self, port, commands):
        for value in ("127.0.0.1", "tester", "temporary"):
            self.tool("key", "ctrl+a")
            self.tool("type", value)
            self.tool("key", "Tab")
        self.tool("key", "ctrl+a")
        self.tool("type", str(port))
        self.key("Return")
        self.wait(lambda: any(cmd in ("XQUOTA", "SFTP_READDIR") for cmd, _ in commands))

    def select(self, reverse=False, drag=False):
        self.connect(self.a, self.reads)
        self.key("ctrl+t")
        self.connect(self.b, self.writes)
        if not reverse:
            self.key("ctrl+Tab")
        self.key("Right", "ctrl+a")
        if drag:
            self.capture("server-drag-before")
            self.tool("mousemove", "--window", self.window, "535", "430", "mousedown", "1",
                      "mousemove", "--window", self.window, "540", "330", "sleep", ".12",
                      "mousemove", "--window", self.window, "370", "243", "sleep", ".12", "mouseup", "1")
            time.sleep(.2)
            self.capture("server-drag")
        else:
            self.key("ctrl+shift+b")

    def preset(self, transfer_type=None, **options):
        self.key("ctrl+q")
        self.assertEqual(self.app.wait(5), 0)
        config = self.home / "cfg/miftp/quickconnect.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        if transfer_type:
            settings = config.with_name("desktop.json")
            saved = json.loads(settings.read_text()) if settings.exists() else {"layout": {}, "sites": [], "bookmarks": []}
            saved["layout"]["transfer_type"] = transfer_type
            settings.write_text(json.dumps(saved))
        profile = dict(host="127.0.0.1", port=self.a, user="tester", remote="/", remember=False,
                       keyring=False, **options)
        config.write_text(json.dumps(profile))
        self.launch()

    def finish(self):
        self.key("Escape", "ctrl+q")
        self.assertEqual(self.app.wait(5), 0)

    def test_direct_multiselect_folder_and_zero(self):
        folder = self.src / "Photos"
        (folder / "empty").mkdir(parents=True)
        folder.chmod(0o700)
        payload = os.urandom(1024 * 1024 + 1)
        (folder / "summer 1.bin").write_bytes(payload)
        os.utime(folder / "summer 1.bin", (1670000000, 1670000000))
        (self.src / "zero.bin").write_bytes(b"")
        self.select()
        self.capture("server-selection")
        self.key("Return")
        self.wait(lambda: (self.dst / "zero.bin").is_file() and (self.dst / "Photos/summer 1.bin").is_file())
        self.capture("server-direct")
        self.assertTrue((self.dst / "Photos/empty").is_dir())
        self.assertEqual((self.dst / "Photos").stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.dst / "Photos/summer 1.bin").read_bytes(), payload)
        self.assertEqual(int((self.dst / "Photos/summer 1.bin").stat().st_mtime), 1670000000)
        self.assertEqual((self.src / "Photos/summer 1.bin").read_bytes(), payload)
        self.assertEqual((self.dst / "zero.bin").read_bytes(), b"")
        self.assertEqual(sum(cmd == "RETR" for cmd, _ in self.reads), 2)
        self.assertEqual(sum(cmd == "PORT" for cmd, _ in self.writes), 2)
        self.assertEqual(sum(cmd == "STOR" for cmd, _ in self.writes), 2)
        self.assertFalse(any(self.dst.rglob("*.part")))
        self.finish()

    def test_refusal_falls_back_once(self):
        def refuse(handler, root, cmd, arg):
            if cmd == "PORT":
                handler.respond("501 FXP disabled")
                return True
        self.on_command = refuse
        payload = os.urandom(3 * 1024 * 1024 + 13)
        (self.src / "a.bin").write_bytes(payload)
        (self.src / "b.bin").write_bytes(b"second")
        self.select()
        self.key("Return")
        self.wait(lambda: (self.dst / "b.bin").is_file())
        self.capture("server-fallback")
        self.assertEqual((self.dst / "a.bin").read_bytes(), payload)
        self.assertEqual((self.dst / "b.bin").read_bytes(), b"second")
        self.assertEqual(sum(cmd == "PORT" for cmd, _ in self.writes), 1)
        self.assertEqual(sum(cmd == "STOR" for cmd, _ in self.writes), 2)
        self.finish()

    def test_relay_only(self):
        (self.src / "message.txt").write_bytes(b"line\n" * 10000)
        self.select()
        self.click(365, 140)
        self.click(664, 140)
        self.wait(lambda: (self.dst / "message.txt").is_file())
        self.assertEqual((self.dst / "message.txt").read_bytes(), (self.src / "message.txt").read_bytes())
        self.assertNotIn("PORT", [cmd for cmd, _ in self.writes])
        self.finish()

    def test_drag_onto_tab_still_requires_confirmation(self):
        (self.src / "drag.bin").write_bytes(b"drag me")
        self.select(drag=True)
        self.assertFalse(list(self.dst.iterdir()))
        self.assertNotIn("RETR", [cmd for cmd, _ in self.reads])
        self.key("Return")
        self.wait(lambda: (self.dst / "drag.bin").is_file())
        self.assertEqual((self.dst / "drag.bin").read_bytes(), b"drag me")
        self.finish()

    def first_tab_sftp(self):
        import asyncssh

        root, events = self.src, self.reads

        class Files(asyncssh.SFTPServer):
            async def scandir(self, path):
                async for name in super().scandir(path):
                    yield name
                events.append(("SFTP_READDIR", path))

        class Login(asyncssh.SSHServer):
            def password_auth_supported(self):
                return True

            def validate_password(self, username, password):
                return username == "tester" and password == "temporary"

        key = asyncssh.generate_private_key("ssh-ed25519")
        loop = asyncio.new_event_loop()
        server = loop.run_until_complete(asyncssh.create_server(
            Login, "127.0.0.1", 0, server_host_keys=[key],
            sftp_factory=lambda channel: Files(channel, chroot=os.fsencode(root))))
        thread = threading.Thread(target=loop.run_forever, daemon=True)
        thread.start()

        async def close():
            server.close()
            await server.wait_closed()

        def stop():
            asyncio.run_coroutine_threadsafe(close(), loop).result(timeout=3)
            loop.call_soon_threadsafe(loop.stop)
            thread.join(3)
            loop.close()

        self.addCleanup(stop)
        self.a = server.get_port()
        hosts = self.home / "known_hosts"
        hosts.write_bytes(f"[127.0.0.1]:{self.a} ".encode() + key.export_public_key())
        self.preset(protocol="sftp", known_hosts=str(hosts))

    def sftp_relay(self, reverse):
        self.first_tab_sftp()
        source, target = (self.dst, self.src) if reverse else (self.src, self.dst)
        payload = os.urandom(512 * 1024 + 17)
        (source / "private.bin").write_bytes(payload)
        (source / "private.bin").chmod(0o600)
        self.select(reverse=reverse)
        self.key("Return")
        self.wait(lambda: (target / "private.bin").is_file())
        self.assertEqual((target / "private.bin").read_bytes(), payload)
        self.assertEqual((target / "private.bin").stat().st_mode & 0o777, 0o600)
        self.assertNotIn("PORT", [cmd for cmd, _ in self.writes])
        self.finish()

    def test_sftp_source(self):
        self.sftp_relay(False)

    def test_sftp_destination(self):
        self.sftp_relay(True)

    def test_protected_source_compressed_relay(self):
        from compression_test import compressed_handler
        from pyftpdlib.handlers import TLS_FTPHandler
        from secure_test import tls_pair

        cert, key = tls_pair(self.home, "private")

        class Encrypted(compressed_handler(TLS_FTPHandler)):
            certfile = str(cert)
            keyfile = str(key)
            tls_control_required = True
            tls_data_required = True

        self.a = self.serve(self.src, self.reads, Encrypted)
        self.preset(protocol="ftps", ca_file=str(cert), compress=True)
        payload = b"lines of text\n" * 120000 + os.urandom(300000)
        (self.src / "secure.bin").write_bytes(payload)
        self.select()
        self.key("Return")
        self.wait(lambda: (self.dst / "secure.bin").is_file())
        self.assertEqual((self.dst / "secure.bin").read_bytes(), payload)
        self.assertIn(("PROT", "P"), self.reads)
        self.assertIn(("MODE", "Z"), self.reads)
        self.assertNotIn("PORT", [cmd for cmd, _ in self.writes])
        self.assertEqual(sum(cmd == "AUTH" for cmd, _ in self.reads), 1)
        self.finish()

    def test_changed_ca_releases_protected_tab_login(self):
        from pyftpdlib.handlers import TLS_FTPHandler
        from secure_test import tls_pair

        cert, key = tls_pair(self.home, "first")
        replacement, _ = tls_pair(self.home, "other")
        trust = self.home / "trust.pem"
        trust.write_bytes(cert.read_bytes())

        class Encrypted(TLS_FTPHandler):
            certfile = str(cert)
            keyfile = str(key)
            tls_control_required = True
            tls_data_required = True

        self.a = self.serve(self.src, self.reads, Encrypted)
        self.preset(protocol="ftps", ca_file=str(trust))
        self.connect(self.a, self.reads)
        self.key("F5")
        self.wait(lambda: self.reads.count(("LIST", "/")) == 2)
        self.assertEqual(sum(cmd == "AUTH" for cmd, _ in self.reads), 1)
        replacement.replace(trust)
        self.key("F5")
        self.wait(lambda: sum(cmd == "AUTH" for cmd, _ in self.reads) >= 2)
        self.finish()
        self.assertEqual(self.reads.count(("LIST", "/")), 2)
        self.assertEqual(self.reads.count(("USER", "")), 1)

    def test_direct_only_has_no_implicit_relay(self):
        def refuse(handler, root, cmd, arg):
            if cmd == "PORT":
                handler.respond("501 Direct route unavailable")
                return True
        self.on_command = refuse
        (self.src / "only.bin").write_bytes(b"direct only")
        self.select()
        self.click(208, 140)
        self.click(664, 140)
        self.wait(lambda: any(cmd == "PORT" for cmd, _ in self.writes))
        self.capture("server-refused")
        self.finish()
        self.assertFalse(list(self.dst.iterdir()))
        self.assertNotIn("RETR", [cmd for cmd, _ in self.reads])

    def test_no_replace_at_publication(self):
        arrived = threading.Event()

        def create(handler, root, cmd, arg):
            if root == self.dst and cmd == "MFMT":
                (self.dst / "existing.bin").write_bytes(b"another writer")
                arrived.set()
        self.on_command = create
        (self.src / "existing.bin").write_bytes(b"original")
        self.select()
        self.key("Return")
        self.wait(arrived.is_set)
        self.wait(lambda: any(cmd == "MLST" and arg == "/existing.bin" for cmd, arg in self.writes))
        self.finish()
        self.assertEqual((self.dst / "existing.bin").read_bytes(), b"another writer")
        self.assertNotIn("RNTO", [cmd for cmd, _ in self.writes])
        self.assertFalse(list(self.dst.glob("*.part")))

    def test_replaced_stage_is_never_cleaned_up(self):
        swapped = threading.Event()

        def replace(handler, root, cmd, arg):
            if root == self.dst and cmd == "MLST" and arg == "/existing.bin" and not swapped.is_set():
                stage = next(root.glob("*.part"), None)
                if stage:
                    stage.write_bytes(b"intruder")
                    (root / "existing.bin").write_bytes(b"another writer")
                    swapped.set()

        self.on_command = replace
        (self.src / "existing.bin").write_bytes(b"original")
        self.select()
        self.key("Return")
        self.wait(swapped.is_set)
        self.finish()
        self.assertEqual((self.dst / "existing.bin").read_bytes(), b"another writer")
        self.assertEqual(next(self.dst.glob("*.part")).read_bytes(), b"intruder")
        self.assertNotIn("DELE", [cmd for cmd, _ in self.writes])

    def test_link_inside_folder_stops_before_destination_creation(self):
        folder = self.src / "docs"
        folder.mkdir()
        (folder / "a").write_text("original")
        (folder / "b").symlink_to("a")
        self.select()
        self.key("Return")
        self.wait(lambda: ("LIST", "/docs") in self.reads)
        self.finish()
        self.assertFalse(list(self.dst.iterdir()))
        self.assertNotIn("RETR", [cmd for cmd, _ in self.reads])

    def interrupt_copy(self, relay=False, folder=False):
        payload = os.urandom(384 * 1024 + 39)
        split = 131087
        sent = threading.Event()

        class SlowReceiver(FTPHandler.dtp_handler):
            # The source can hit EOF while the destination is still
            # draining the data connection into the private stage.
            def recv(self, size):
                time.sleep(.003)
                return super().recv(min(size, 4096))

        def truncate(handler, root, cmd, arg):
            if relay and root == self.dst and cmd in ("EPSV", "PASV"):
                handler.dtp_handler = SlowReceiver
            if folder and root == self.src and cmd == "MLSD":
                # The server can legitimately enumerate siblings in a
                # different order on the next connection.
                handler.fs.listdir = lambda path: sorted(os.listdir(path), reverse=not sent.is_set())
            if root == self.src and cmd == "RETR" and not sent.is_set():
                sent.set()
                handler.push_dtp_data(payload[:split], cmd="RETR")
                return True
        self.on_command = truncate
        parent = self.src / "photos" if folder else self.src
        target = self.dst / "photos" if folder else self.dst
        if folder:
            parent.mkdir()
            (parent / "other.bin").write_bytes(b"another file")
        (parent / "asset.bin").write_bytes(payload)
        self.select()
        if relay:
            self.click(365, 140)
        self.key("Return")
        self.wait(lambda: sent.is_set() and any(p.stat().st_size == split for p in target.glob("*.part")))
        stage, = target.glob("*.part")
        self.assertFalse((target / "asset.bin").exists())
        self.assertEqual(stage.read_bytes(), payload[:split])
        self.capture("server-partial")
        return payload, split, stage

    def resume_copy(self, relay):
        data, split, stage = self.interrupt_copy(relay)
        self.click(280, 518)
        target = self.dst / "asset.bin"
        self.wait(target.is_file)
        self.assertEqual(target.read_bytes(), data)
        self.assertFalse(stage.exists())
        self.assertIn(("REST", str(split)), self.reads)
        self.assertIn(("REST", str(split)), self.writes)
        self.assertEqual(sum(cmd == "PORT" for cmd, _ in self.writes), 0 if relay else 2)
        self.capture("server-resumed")
        self.finish()

    def test_resume_direct_copy(self):
        self.resume_copy(False)

    def test_resume_relay_copy(self):
        self.resume_copy(True)

    def relaunch_after_interruption(self):
        self.app.kill()
        self.app.wait(5)
        folder = self.home / "cfg/miftp"
        journal, = folder.glob("queue*.servers")
        self.assertEqual(len(json.loads(journal.read_bytes())["orders"]), 1)
        for path in folder.glob("queue*.servers*"):
            self.assertNotIn(b"temporary", path.read_bytes())
            self.assertNotIn(b"password", path.read_bytes())
        # Open the new window without a remembered connection. The
        # restored order must never reconnect or start on its own.
        (folder / "quickconnect.json").unlink(missing_ok=True)
        self.reads.clear()
        self.writes.clear()
        self.launch()
        self.assertFalse(self.reads or self.writes)
        self.select()
        self.capture("server-restored")
        self.assertFalse(any(cmd in ("STOR", "PORT") for cmd, _ in self.writes))
        return journal

    def test_resume_partial_survives_restart(self):
        data, split, stage = self.interrupt_copy()
        journal = self.relaunch_after_interruption()
        self.click(280, 518)
        target = self.dst / "asset.bin"
        self.wait(target.is_file)
        self.assertIn(("REST", str(split)), self.writes)
        self.assertEqual(target.read_bytes(), data)
        self.assertFalse(stage.exists())
        self.wait(lambda: not json.loads(journal.read_bytes())["orders"])
        self.assertFalse(list(journal.parent.glob("queue*.servers.*.log")))
        self.finish()

    def test_resume_prioritizes_interrupted_stage_on_reordered_listing(self):
        data, split, stage = self.interrupt_copy(folder=True)
        journal = self.relaunch_after_interruption()
        self.click(280, 518)
        self.wait(lambda: not json.loads(journal.read_bytes())["orders"])
        writes = [(cmd, arg) for cmd, arg in self.writes if cmd in ("REST", "STOR")]
        self.assertEqual(writes[0], ("REST", str(split)))
        self.assertEqual(len(writes), 3)
        self.assertEqual((self.dst / "photos/asset.bin").read_bytes(), data)
        self.assertEqual((self.dst / "photos/other.bin").read_bytes(), b"another file")
        self.assertFalse(stage.exists())
        self.finish()

    def test_resume_folder_after_crash_skips_verified_file(self):
        folder = self.src / "photos"
        folder.mkdir()
        for name in ("a.jpg", "b.jpg"):
            (folder / name).write_bytes(os.urandom(8193))
        holding = threading.Event()

        def hold(handler, root, cmd, arg):
            if cmd == "PORT" and sum(k == "PORT" for k, _ in self.writes) == 2:
                holding.set()
                return True
        self.on_command = hold
        self.select()
        self.key("Return")
        self.wait(holding.is_set)
        self.assertTrue((self.dst / "photos/a.jpg").exists())
        self.on_command = None
        journal = self.relaunch_after_interruption()
        self.click(226, 518)
        self.wait(lambda: (self.dst / "photos/b.jpg").is_file())
        self.assertEqual(sum(cmd == "STOR" for cmd, _ in self.writes), 1)
        for item in folder.iterdir():
            self.assertEqual((self.dst / "photos" / item.name).read_bytes(), item.read_bytes())
        self.wait(lambda: not json.loads(journal.read_bytes())["orders"])
        self.finish()

    def test_resume_refuses_unrelated_partial(self):
        data, split, stage = self.interrupt_copy()
        changed = bytes((data[0] ^ 1,)) + data[1:split]
        stage.write_bytes(changed)
        self.click(280, 518)
        self.wait(lambda: sum(cmd == "RETR" for cmd, _ in self.reads) == 2)
        self.assertEqual(sum(cmd == "STOR" for cmd, _ in self.writes), 1)
        self.assertFalse(any(cmd in ("REST", "RNTO", "DELE") for cmd, _ in self.writes))
        self.assertFalse((self.dst / "asset.bin").exists())
        self.assertEqual(stage.read_bytes(), changed)
        self.finish()

    def test_resume_rejects_ignored_restart(self):
        data, split, stage = self.interrupt_copy()

        def ignore(handler, root, cmd, arg):
            if cmd == "REST" and root == self.dst:
                handler.respond("350 Restart accepted")
                return True
        self.on_command = ignore
        self.click(280, 518)
        self.wait(lambda: stage.exists() and stage.stat().st_size == len(data) - split)
        self.assertFalse(any(cmd in ("RNTO", "DELE") for cmd, _ in self.writes))
        self.assertFalse((self.dst / "asset.bin").exists())
        self.finish()

    def test_bulk_retry_and_clear_completed(self):
        def refuse(handler, root, cmd, arg):
            if cmd == "PORT":
                handler.respond("500 Direct route temporarily disabled")
                return True
        self.on_command = refuse
        for name in ("a.bin", "b.bin"):
            (self.src / name).write_bytes(os.urandom(1307))
        self.select()
        self.key("Escape", "End", "Up", "ctrl+shift+b")
        self.click(210, 140)
        self.click(664, 140)
        self.wait(lambda: sum(cmd == "PORT" for cmd, _ in self.writes) == 1)
        self.key("Escape", "End", "ctrl+shift+b")
        self.click(664, 140)
        self.wait(lambda: sum(cmd == "PORT" for cmd, _ in self.writes) == 2)
        self.assertFalse(list(self.dst.iterdir()))
        self.capture("server-bulk-failed")
        self.on_command = None
        self.key("Home", "Page_Down", "Up")
        self.click(90, 472)
        self.wait(lambda: all((self.dst / name).is_file() for name in ("a.bin", "b.bin")))
        self.assertEqual(sum(cmd == "STOR" for cmd, _ in self.writes), 2)
        for item in self.src.iterdir():
            self.assertEqual((self.dst / item.name).read_bytes(), item.read_bytes())
        self.capture("server-bulk-done")
        self.click(636, 472)
        self.capture("server-bulk-clear")
        self.finish()

    def test_stop_and_retry_only_unfinished(self):
        holding = threading.Event()

        def hold(handler, root, cmd, arg):
            if cmd == "PORT" and sum(k == "PORT" for k, _ in self.writes) == 2:
                holding.set()
                return True
        self.on_command = hold
        for name in ("a.bin", "b.bin"):
            (self.src / name).write_text(name)
        self.select()
        self.key("Return")
        self.wait(holding.is_set)
        self.assertTrue((self.dst / "a.bin").is_file())
        self.assertFalse((self.dst / "b.bin").exists())
        self.capture("server-running")
        self.click(664, 140)
        journal, = (self.home / "cfg/miftp").glob("queue*.servers")
        self.assertEqual(len(json.loads(journal.read_bytes())["orders"]), 1)
        self.click(80, 518)
        time.sleep(.5)
        self.capture("server-stopped")
        self.click(226, 518)
        self.wait(lambda: (self.dst / "b.bin").is_file())
        self.assertEqual(sum(cmd == "STOR" for cmd, _ in self.writes), 2)
        self.assertEqual((self.dst / "a.bin").read_text(), "a.bin")
        self.assertEqual((self.dst / "b.bin").read_text(), "b.bin")
        self.finish()

    def test_retry_after_line_ending_conversion(self):
        self.preset(transfer_type="Auto")
        holding = threading.Event()

        def hold(handler, root, cmd, arg):
            if cmd == "PORT" and not holding.is_set():
                holding.set()
                return True

        self.on_command = hold
        (self.src / "a.txt").write_bytes(b"one\r\ntwo\n")
        (self.src / "b.bin").write_bytes(b"three\r\n")
        self.select()
        self.key("Return")
        self.wait(holding.is_set)
        self.assertIn(("TYPE", "A"), self.writes)
        self.assertEqual((self.dst / "a.txt").read_bytes(), b"one\ntwo\n")
        self.click(80, 518)
        time.sleep(.5)
        self.click(226, 518)
        self.wait(lambda: (self.dst / "b.bin").is_file())
        self.assertEqual((self.dst / "b.bin").read_bytes(), b"three\r\n")
        self.assertEqual(sum(cmd == "STOR" for cmd, _ in self.writes), 2)
        self.finish()


if __name__ == "__main__":
    unittest.main()
