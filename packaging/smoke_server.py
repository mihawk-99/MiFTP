# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Run a release fixture without closing a live kqueue from another thread."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import filecmp
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time


def loopback_certificate(work, days=1):
    """Issue a temporary certificate valid only for the private test server."""
    cert, key = work / "loopback.pem", work / "loopback.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-keyout", key, "-out", cert, "-subj", "/CN=loopback", "-days", str(days),
                    "-addext", "subjectAltName=IP:127.0.0.1"], check=True, capture_output=True, timeout=15)
    return cert, key


@contextmanager
def serving(server):
    port = server.socket.getsockname()[1]
    stop = threading.Event()

    def poll():
        try:
            while not stop.is_set():
                server.ioloop.loop(timeout=.05, blocking=False)
        finally:
            server.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(poll)
        try:
            yield port
        finally:
            stop.set()
            # The polling thread owns cleanup. Report any thread failure to CI.
            task.result()


def delayed_round_trip(run, profile, drive=str):
    """Check recovery from repeated pauses, and refusal to publish a stalled transfer."""
    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import DTPHandler, FTPHandler
    from pyftpdlib.ioloop import IOLoop
    from pyftpdlib.servers import FTPServer

    class SlowData(DTPHandler):
        checkpoints = (0, 16 * 1024 * 1024, 64 * 1024 * 1024)
        next_pause = 0

        def pause(self):
            if self.cmd_channel.operation != Handler.pause_at or self.next_pause == len(self.checkpoints):
                return
            if self.tot_bytes_sent + self.tot_bytes_received < self.checkpoints[self.next_pause]:
                return
            self.next_pause += 1
            Handler.pauses += 1
            if Handler.pauses == 1:
                Handler.started = time.monotonic()
            Handler.release.wait(Handler.delay)

        def recv(self, size):
            self.pause()
            return super().recv(size)

        def send(self, data):
            self.pause()
            return super().send(data)

    class Handler(FTPHandler):
        authorizer = DummyAuthorizer()
        dtp_handler = SlowData
        use_sendfile = False
        operation = pause_at = ""
        delay = .35
        pauses = 0
        release = threading.Event()

        def pre_process_command(self, line, cmd, arg):
            # Exercise latency-sensitive upload paths on native release runners.
            if Handler.pause_at == "STOR" and cmd in ("USER", "TYPE"):
                time.sleep(.04)
            self.operation = cmd
            return super().pre_process_command(line, cmd, arg)

    with tempfile.TemporaryDirectory(dir=profile) as local, tempfile.TemporaryDirectory() as remote:
        Handler.authorizer.add_user("fixture", "fixture", remote, perm="elradfmwMT")
        server = FTPServer(("127.0.0.1", 0), Handler, ioloop=IOLoop())
        with serving(server) as port:
            options = ["-H", "127.0.0.1", "-P", str(port), "-u", "fixture",
                       "-p", "fixture", "-j", "1", "-s", "1", "--no-turbo", "--retries", "0"]

            def exercise(command, *args, timeout=5, failure=None, pauses=1):
                Handler.pause_at = command
                Handler.pauses = 0
                start = time.monotonic()
                result = run(*options, "--timeout", str(timeout), *args, failure=failure)
                if Handler.pauses != pauses:
                    raise AssertionError(f"{command} encountered {Handler.pauses} pauses, expected {pauses}")
                if not failure:
                    print(f"PASS {command} with {pauses} x {Handler.delay:.2f}s pauses in {time.monotonic() - start:.2f}s",
                          flush=True)
                return result

            local, remote = Path(local), Path(remote)
            original = local / "long.bin"
            with original.open("wb") as output:
                for _ in range(100):
                    output.write(os.urandom(1024 * 1024))
                output.write(b"uneven final chunk")
            exercise("STOR", "-q", "upload", drive(original), "/", pauses=3)
            if not filecmp.cmp(original, remote / original.name, shallow=False):
                raise AssertionError("Delayed upload differed from its source")
            if original.name not in exercise("MLSD", "ls", "/"):
                raise AssertionError("Delayed listing missed the uploaded file")
            exercise("RETR", "-q", "download", "/" + original.name, drive(local / "back"), pauses=3)
            if not filecmp.cmp(original, local / "back" / original.name, shallow=False):
                raise AssertionError("Delayed download differed from its source")
            capped = local / "limited.bin"
            capped.write_bytes(os.urandom(8 * 1024 * 1024 + 1))
            exercise("STOR", "--upload-limit", "4096", "-q", "upload", drive(capped), "/", timeout=1)
            if not filecmp.cmp(capped, remote / capped.name, shallow=False):
                raise AssertionError("Rate-limited upload differed from its source")
            exercise("RETR", "--active", "-q", "download", "/" + capped.name, drive(local / "active"))
            if not filecmp.cmp(capped, local / "active" / capped.name, shallow=False):
                raise AssertionError("Active download differed from its source")

            # Measure from the server's stall, excluding portable launcher startup.
            # Release after the client exits so a slow CI machine cannot fake a pass.
            def stall(command, target, *args):
                Handler.delay = 10
                Handler.release = threading.Event()
                try:
                    exercise(command, "-q", *args, timeout=1, failure="Timed out waiting for the server")
                    elapsed = time.monotonic() - Handler.started
                    if not .85 < elapsed < 5 or target.exists():
                        raise AssertionError(f"Stalled {command} published or missed its deadline ({elapsed:.2f}s)")
                    print(f"PASS stalled {command} aborted after {elapsed:.2f}s without publishing", flush=True)
                finally:
                    Handler.release.set()

            stall("RETR", local / "stall" / capped.name, "download", "/" + capped.name, drive(local / "stall"))
            original = original.rename(local / "blocked.bin")
            stall("STOR", remote / original.name, "upload", drive(original), "/")
