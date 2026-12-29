#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise a single, long-lived MiFTP desktop with disposable files and loopback FTP, FTPS or SFTP."""

import argparse
import asyncio
from collections import Counter
from contextlib import AsyncExitStack
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import time

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.log import config_logging
from pyftpdlib.servers import FTPServer

from accessibility_test import BINARY, DesktopTest
from restart_test import wait_for
from scale_test import page, read_queue

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging"))
from smoke_server import loopback_certificate, serving


def resources(pid):
    root = Path(f"/proc/{pid}")
    status = (root / "status").read_text().splitlines()
    out = {key: int(value.split()[0]) for key, value in (s.split(":", 1) for s in status)
           if key in {"VmRSS", "VmHWM", "Threads"}}
    out["fds"] = len(list((root / "fd").iterdir()))
    return out


def completed(path, name, upload):
    if not path.is_file():
        return False
    manifest = json.loads(path.read_bytes())
    rows = manifest["rows"]
    if manifest.get("pages"):
        try:
            rows.extend(page(path, manifest["pages"][-1]))
        except FileNotFoundError:
            # A concurrent save can replace the last history page.
            if json.loads(path.read_bytes())["pages"] != manifest["pages"]:
                return False
            raise
    for row in reversed(rows):
        if row["remote"] == "/" + name and row["upload"] == upload:
            if row["outcome"] not in (0, 1):
                raise AssertionError(f"Unexpected outcome for {name}: {row['outcome']}")
            return row["outcome"] == 1
    return False


class Endurance(DesktopTest):
    def launch(self):
        self.local, self.remote = self.home / "files", self.home / "server"
        self.local.mkdir()
        self.remote.mkdir()
        self.queue = self.home / "cfg/miftp/queue.json"
        self.env["HOME"] = str(self.local)
        counts = self.counts = Counter()
        if self.args.sftp:
            result = asyncio.run_coroutine_threadsafe(self.sftp_server(), self.loop)
            port, hosts = result.result(timeout=10)
            self.open_client(port, ["--sftp", "--known-hosts", str(hosts)])
            return
        delay = self.args.control_ms / 1000
        interrupt = self.args.interrupt_every

        handler = FTPHandler
        options = []
        if self.args.ftps:
            from pyftpdlib.handlers import TLS_FTPHandler
            handler = TLS_FTPHandler
            cert, key = loopback_certificate(self.home, 1 + (self.args.seconds or 0) // 86400)
            options = ["--ftps", "--ca-file", str(cert)]

        class Data(handler.dtp_handler):
            stalled = False

            def recv(self, size):
                if not self.stalled and not self.tot_bytes_received and counts["uploads"] % 7 == 0:
                    self.stalled = True
                    counts["stalls"] += 1
                    time.sleep(.35)
                return super().recv(size)

        class Server(handler):
            authorizer = DummyAuthorizer()
            dtp_handler = Data
            if options:
                certfile = str(cert)
                keyfile = str(key)
                tls_control_required = tls_data_required = True

            def on_connect(self):
                counts["logins"] += 1

            def pre_process_command(self, line, cmd, arg):
                if delay:
                    time.sleep(delay)
                if cmd == "STOR":
                    counts["uploads"] += 1
                if cmd == "STAT":
                    counts["status_checks"] += 1
                if cmd == "RETR":
                    counts["reads"] += 1
                    if (interrupt and arg.endswith(".bin") and counts["uploads"] % interrupt == 0 and
                            counts["interruptions"] < counts["uploads"] // interrupt):
                        counts["interruptions"] += 1
                        self.respond("426 Transfer interrupted.")
                        return self.close_when_done()
                if cmd == "XQUOTA":
                    counts["views"] += 1
                    return self.respond("213 1099511627776")
                return super().pre_process_command(line, cmd, arg)

        Server.authorizer.add_user("fixture", "temporary", str(self.remote), perm="elradfmwMT")
        srv = FTPServer(("127.0.0.1", 0), Server, ioloop=IOLoop())
        srv.max_cons_per_ip = 4
        port = self.enterContext(serving(srv))
        self.open_client(port, [*options, "--no-turbo"])

    def open_client(self, port, options):
        self.app = subprocess.Popen([BINARY, *options, "-H", "127.0.0.1", "-P", str(port),
                                     "-u", "fixture", "-p", "temporary", "-j", "4", "--timeout", "5",
                                     "--verify", "--retries", "2", "gui", "/"], env=self.env, cwd=self.local)
        self.addCleanup(self.stop, self.app)
        wait_for(self.app, lambda: self.counts["views"], "initial server listing")
        windows = self.tool("search", "--onlyvisible", "--pid", str(self.app.pid), "--name", "^MiFTP$").splitlines()
        self.tool("windowfocus", "--sync", windows[-1])
        time.sleep(.2)

    async def sftp_server(self):
        import asyncssh
        from sftp_performance_test import delayed_port

        counts = self.counts
        interrupt = self.args.interrupt_every
        last = 0

        class Server(asyncssh.SSHServer):
            def password_auth_supported(self):
                return True

            def validate_password(self, user, password):
                counts["logins"] += 1
                return user == "fixture" and password == "temporary"

        class Files(asyncssh.SFTPServer):
            async def scandir(self, path):
                async for entry in super().scandir(path):
                    yield entry
                counts["views"] += 1

            def open(self, path, flags, attrs):
                nonlocal last
                if flags & asyncssh.FXF_WRITE:
                    counts["writers"] += 1
                    if flags & asyncssh.FXF_EXCL:
                        counts["uploads"] += 1
                elif flags & asyncssh.FXF_READ:
                    counts["reads"] += 1
                    # Drop a download once, leaving verification reads intact.
                    if interrupt and path.startswith(b"/sample-"):
                        cycle = int(path.split(b"-")[1])
                        if cycle != last and cycle % interrupt == 0:
                            last = cycle
                            counts["interruptions"] += 1
                            self.channel.abort()
                            raise asyncssh.SFTPFailure("fixture disconnected")
                return super().open(path, flags, attrs)

        key = asyncssh.generate_private_key("ssh-ed25519")
        server = await self.stack.enter_async_context(await asyncssh.create_server(
            Server, "127.0.0.1", 0, server_host_keys=[key],
            sftp_factory=lambda ch: Files(ch, chroot=os.fsencode(self.remote))))
        port = await self.stack.enter_async_context(delayed_port(server.get_port(), self.args.control_ms))
        hosts = self.home / "known_hosts"
        hosts.write_bytes(f"[127.0.0.1]:{port} ".encode() + key.export_public_key())
        return port, hosts

    def refresh(self):
        old = self.counts["views"]
        self.tool("key", "F5")
        wait_for(self.app, lambda: self.counts["views"] > old, "remote refresh")
        time.sleep(.1 + (self.args.control_ms / 250 if self.args.sftp else 0))

    def round_trip(self, cycle, content):
        name = f"sample-{cycle:08d}-é.bin"
        local, remote = self.local / name, self.remote / name
        stamp = 1_600_000_000 + cycle
        local.write_bytes(content)
        os.utime(local, (stamp, stamp))
        for upload, dest in ((True, remote), (False, local)):
            self.refresh()
            self.tool("key", "--delay", "35", "Left" if upload else "Right", "End", "Return")
            wait_for(self.app, lambda: completed(self.queue, name, upload), f"completion of {name}, upload={upload}")
            self.assertEqual(dest.stat().st_mtime_ns, stamp * 1_000_000_000)
            if dest.read_bytes() != content:
                raise AssertionError(f"Corrupt file {name}, upload={upload}")
            self.assertEqual(list(dest.parent.iterdir()), [dest])
            if upload:
                local.unlink()
            time.sleep(.1)
        local.unlink()
        remote.unlink()

    def exercise(self, args):
        self.args = args
        self.start(1280, 800, 1)
        start = time.monotonic()
        cycle = volume = 0
        last = start
        while not cycle or (cycle < args.cycles if args.cycles else time.monotonic() - start < args.seconds):
            cycle += 1
            size = (1024, 65537, 0, 2 ** 21 + 1, 2 ** 22 + 17, 4096, 2 ** 20 + 7)[(cycle - 1) % 7]
            if cycle % 100 == 0:
                size = 100 * 1024 * 1024 + 11
            self.round_trip(cycle, os.urandom(size))
            volume += size * 2
            now = time.monotonic()
            if now - last >= 60 or cycle <= 2:
                print(json.dumps(dict(elapsed_s=round(now-start, 2), cycles=cycle, bytes=volume,
                                      **self.counts, **resources(self.app.pid))), flush=True)
                last = now
        self.tool("key", "ctrl+q")
        self.assertEqual(self.app.wait(timeout=12), 0)
        rows = read_queue(self.queue)
        self.assertEqual(len(rows), 2 * cycle)
        self.assertTrue(all(row["outcome"] == 1 for row in rows))
        saved = {(row["remote"], row["upload"]) for row in rows}
        for index in range(1, cycle + 1):
            name = f"/sample-{index:08d}-é.bin"
            self.assertIn((name, True), saved)
            self.assertIn((name, False), saved)
        self.assertEqual(self.counts["uploads"], cycle)
        if args.interrupt_every:
            self.assertEqual(self.counts["interruptions"], cycle // args.interrupt_every)
        if args.check_reuse:
            # Count live server observations, including both explicit
            # refreshes. FTP records the capacity query, SFTP a directory read.
            self.assertGreaterEqual(self.counts["views"], 1 + 4 * cycle)
            self.assertEqual(self.counts["logins"], 1)
        print(json.dumps(dict(elapsed_s=round(time.monotonic()-start, 2), cycles=cycle, bytes=volume,
                              saved=len(rows), **self.counts)), flush=True)


async def sftp_exercise(desktop, args):
    async with AsyncExitStack() as stack:
        desktop.loop = asyncio.get_running_loop()
        desktop.stack = stack
        await asyncio.to_thread(desktop.exercise, args)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    budget = parser.add_mutually_exclusive_group(required=True)
    budget.add_argument("--seconds", type=int)
    budget.add_argument("--cycles", type=int)
    protocol = parser.add_mutually_exclusive_group()
    protocol.add_argument("--ftps", action="store_true", help="Require explicit TLS on both FTP channels")
    protocol.add_argument("--sftp", action="store_true", help="Exercise SFTP with Turbo and a disposable host key")
    parser.add_argument("--control-ms", type=int, default=0, help="FTP command delay or SFTP round trip in ms")
    parser.add_argument("--interrupt-every", type=int, default=0, help="Drop the first download on every Nth round trip")
    parser.add_argument("--check-reuse", action="store_true",
                        help="Require a single login and fresh listings during a short uninterrupted test")
    limits = parser.parse_args()
    if limits.check_reuse and (not 2 <= (limits.cycles or 0) <= 10 or limits.interrupt_every):
        parser.error("--check-reuse needs 2–10 cycles without forced disconnections")
    if (limits.seconds or limits.cycles or 0) <= 0:
        parser.error("Provide a positive duration or cycle count")
    if not 0 <= limits.control_ms <= 50 or limits.interrupt_every < 0:
        parser.error("Use a control delay of 0–50 ms and a nonnegative interruption interval")
    config_logging(level=logging.ERROR)
    desktop = Endurance()
    try:
        if limits.sftp:
            asyncio.run(sftp_exercise(desktop, limits))
        else:
            desktop.exercise(limits)
    finally:
        desktop.doCleanups()
