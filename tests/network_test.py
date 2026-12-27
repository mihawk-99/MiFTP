#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Test data channel negotiation with isolated IPv4 and IPv6 FTP servers."""

from contextlib import contextmanager
import json
import logging
import os
import sys
import time
from pathlib import Path
import select
import shutil
import subprocess
import tempfile
import threading

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.log import config_logging
from pyftpdlib.servers import FTPServer, ThreadedFTPServer

BINARY = Path(os.environ.get("MIFTP_BIN", Path(__file__).resolve().parents[1] / "miftp")).resolve()


def run(host, port, *args, failure=None, env=None):
    completed = subprocess.run([BINARY, "-H", host, "-P", str(port), "-u", "client",
                                "-p", "loopback-test", "-j", "3", "--timeout", "5",
                                "--retries", "0", "-q", "-v", *args],
                               env=env, capture_output=True, text=True, timeout=25)
    out = completed.stdout + completed.stderr
    assert "loopback-test" not in out, "FTP password leak in verbose mode"
    assert completed.returncode == (1 if failure else 0), (args, out[-2000:])
    if failure:
        assert failure in out, (failure, out)
    return out


@contextmanager
def ftp(root, address, *, delay=0, delay_download=0, epsv_error=None, allo_code=None,
        incomplete=None, sessions=None, refresh_error=None, login_limit=None):
    events = []

    class Handler(FTPHandler):
        authorizer = DummyAuthorizer()

        def on_connect(self):
            if delay:
                time.sleep(delay)
            if allo_code or incomplete == "ALLO":
                self._extra_feats = [*self._extra_feats, "ALLO"]

        def pre_process_command(self, line, cmd, arg):
            events.append(cmd)
            if cmd == "USER" and login_limit and events.count("USER") > login_limit[0]:
                self.respond(login_limit[1])
                self.close_when_done()
                return
            if incomplete and (line == incomplete or line.startswith(incomplete + " ")):
                return self.respond("350 Waiting for more information.")
            if sessions is not None:
                sessions.setdefault(self.remote_port, []).append(cmd)
                if refresh_error and cmd == "PASV" and "RNTO" in sessions[self.remote_port]:
                    self.respond(f"{refresh_error} Cannot refresh.")
                    if refresh_error == 421:
                        self.close_when_done()
                    return
            if cmd == "RETR" and delay_download:
                time.sleep(delay_download)
            super().pre_process_command(line, cmd, arg)

        def ftp_FEAT(self, line):
            if epsv_error or allo_code or incomplete:
                return super().ftp_FEAT(line)
            self.respond("502 Features unavailable")

        def ftp_EPSV(self, line):
            if epsv_error and events.count("EPSV") == 1:
                return self.respond(f"{epsv_error} Cannot use EPSV")
            return super().ftp_EPSV(line)

        def ftp_ALLO(self, line):
            if allo_code == "broken":
                return self.push("Missing reply code\r\n")
            if allo_code:
                return self.respond(f"{allo_code} Allocation reply")
            return super().ftp_ALLO(line)

    Handler.authorizer.add_user("client", "loopback-test", str(root), perm="elradfmwMT")
    loop = IOLoop()
    server = FTPServer((address, 0), Handler, ioloop=loop)
    thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
    thread.start()
    try:
        yield server.socket.getsockname()[1], events
    finally:
        server.close_all()
        thread.join(timeout=2)
        assert not thread.is_alive()


def transfer(tmp, host, port, events, command, *options):
    events.clear()
    data = bytes(range(256)) * 8193
    local = tmp / "sample"
    local.write_bytes(data)
    download = tmp / "download"
    download.mkdir(exist_ok=True)
    run(host, port, *options, "--verify", "upload", local, "/")
    assert (tmp / "server/sample").read_bytes() == data
    assert "sample" in run(host, port, *options, "ls", "/")
    run(host, port, *options, "--verify", "download", "/sample", download)
    assert (download / "sample").read_bytes() == data
    assert set(events) & {"EPSV", "PASV", "PORT", "EPRT"} == {command}, events
    print(f"PASS {host} with {command} for upload, download, verification and directory listing")


def passive_fallback(root):
    # The same control session reads both the MLSD and LIST views. After
    # permanent refusal only PASV should be tried on the next data socket.
    for code in (500, 502, 504, 425):
        with ftp(root, "127.0.0.1", epsv_error=code) as (port, events):
            run("127.0.0.1", port, "ls", "/")
            assert events.count("USER") == 1 and "MLSD" in events and "LIST" in events, events
            methods = [cmd for cmd in events if cmd in ("EPSV", "PASV")]
            assert methods == ["EPSV", "PASV", "EPSV" if code == 425 else "PASV"], (code, events)
    print("PASS EPSV fallback distinguishes permanent and temporary refusals")


def allocation(tmp, root):
    # A malformed reply may leave the control channel out of sync.
    source = tmp / "bad-reply"
    source.write_bytes(b"content")
    with ftp(root, "127.0.0.1", allo_code="broken") as (port, events):
        run("127.0.0.1", port, "upload", source, "/", failure="Malformed FTP reply")
        assert "ALLO" in events and "STOR" not in events, events
        assert not (root / source.name).exists()

    for code in (202, 500, 502, 504, 200, 450, 501, 550):
        local = tmp / f"alloc-{code}"
        local.mkdir()
        for i in range(3):
            (local / str(i)).write_bytes(bytes([i]) * 1024)
        with ftp(root, "127.0.0.1", allo_code=code) as (port, events):
            run("127.0.0.1", port, "-j", "1", "upload", local, "/")
            expected = 1 if code in (202, 500, 502, 504) else 3
            assert events.count("ALLO") == expected, (code, events)
            for path in local.iterdir():
                assert (root / local.name / path.name).read_bytes() == path.read_bytes()
    print("PASS ALLO remembered only when unnecessary or unsupported")


def incomplete_commands(tmp, root):
    local = tmp / "incomplete"
    local.write_bytes(b"data")
    for command in ("FEAT", "OPTS MLST", "OPTS UTF8", "EPSV", "ALLO"):
        with ftp(root, "127.0.0.1", incomplete=command) as (port, events):
            run("127.0.0.1", port, "upload", local, "/", failure="Incomplete FTP reply")
            assert events[-1] == command.split()[0] and "STOR" not in events, (command, events)
            assert not (root / local.name).exists()
    print("PASS incomplete optional commands stop before fallback or upload")


def reuse_login(tmp, root):
    local = tmp / "batch"
    local.mkdir()
    (local / "test.bin").write_bytes(b"session test")
    target = tmp / "target"
    target.mkdir()
    with ftp(root, "127.0.0.1") as (port, events):
        for allowed, command in [(2, ("upload", local, "/")),
                                 (2, ("download", "/batch", target)),
                                 (1, ("sha256", "/batch/test.bin")),
                                 (1, ("mkdir", "/empty")),
                                 (1, ("rm", "/empty"))]:
            events.clear()
            run("127.0.0.1", port, "-j", "1", *command)
            # At most one scan/control connection plus a single file worker.
            assert events.count("USER") <= allowed and events.count("FEAT") == 1, (command, events)
    assert (target / "batch/test.bin").read_bytes() == (local / "test.bin").read_bytes()
    print("PASS CLI reuses its initial login for scans and single-session commands")


def upload_start(tmp, workers, fault=None, policy=None):
    # Only authentication may overlap discovery. Hold MLSD until the
    # second login arrives, and a rejected login until its peers finish,
    # so these orderings do not depend on the speed of the loopback link.
    local = tmp / "source"
    root = tmp / "server"
    local.mkdir(parents=True)
    root.mkdir()
    for i in range(8):
        path = local / str(i)
        path.write_bytes(bytes([i]) * 128)
        os.utime(path, (1600000000 + i,) * 2)
    commands = []
    sessions = {}
    logged_in = threading.Event()
    published = threading.Event()
    disconnected = threading.Event()

    class Handler(FTPHandler):
        authorizer = DummyAuthorizer()

        def pre_process_command(self, line, cmd, arg):
            commands.append(cmd)
            sessions.setdefault(self.remote_port, []).append(cmd)
            if cmd == "USER" and len(sessions) > 1:
                logged_in.set()
                if fault == "listing":
                    # Failed discovery leaves no file for this login. The
                    # client must close it without waiting for a USER reply.
                    if select.select([self.socket], [], [], 2)[0] and not self.socket.recv(1):
                        disconnected.set()
                        return
                    return self.respond("530 Login refused.")
                if fault in ("login", "busy"):
                    published.wait(2)
                    return self.respond("530 Too many users." if fault == "busy" else "530 Login refused.")
            if cmd == "MLSD" and workers > 1 and not logged_in.wait(2):
                return self.respond("451 No concurrent login.")
            if cmd == "LIST" and fault == "listing":
                return self.respond("550 Listing denied.")
            super().pre_process_command(line, cmd, arg)
            if cmd == "RNTO" and commands.count("RNTO") == 7:
                published.set()

    Handler.authorizer.add_user("client", "loopback-test", str(root), perm="elradfmwMT")
    server = ThreadedFTPServer(("127.0.0.1", 0), Handler, ioloop=IOLoop())
    thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
    thread.start()
    try:
        failure = {"login": "530 Login refused", "listing": "550 Listing denied"}.get(fault)
        mode = ["--retries", "1"] if fault == "busy" else ["--fixed-workers"]
        run("127.0.0.1", server.socket.getsockname()[1], "-j", str(workers), *mode,
            *([policy] if policy else []), "upload", local, "/", failure=failure)
        if fault == "listing":
            assert disconnected.wait(2), "Waited for an unused login after discovery failed"
    finally:
        server.close_all()
        thread.join(timeout=2)
        assert not thread.is_alive()

    assert len(sessions) == workers and commands.count("USER") == workers, sessions
    assert commands.index("MKD") < commands.index("MLSD") < commands.index("LIST"), commands
    count = 0 if fault == "listing" else 7 if fault == "login" else 8
    if count:
        assert commands.index("LIST") < commands.index("STOR"), commands
    files = list((root / "source").iterdir())
    assert len(files) == count, files
    for name in files:
        source = local / name.name
        assert source.read_bytes() == name.read_bytes() and source.stat().st_mtime == name.stat().st_mtime
    for cmd in ("STOR", "MFMT", "SIZE", "MLST", "RNFR", "RNTO"):
        assert commands.count(cmd) == count, commands
    for trace in sessions.values():
        for i, cmd in enumerate(trace):
            if cmd == "STOR":
                assert trace[i:i+6] == ["STOR", "MFMT", "SIZE", "MLST", "RNFR", "RNTO"], trace
    print("PASS upload startup with", workers, "workers,", policy or "overwrite", fault or "success")


def desktop_login(home, root, refresh_error=None):
    from restart_test import stop, wait_for

    source = home / "folder"
    source.mkdir(parents=True)
    (source / "one.txt").write_bytes(b"desktop")
    journal = home / "config/miftp/queue.json"
    journal.parent.mkdir(parents=True)
    env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / "config"),
               XDG_DATA_HOME=str(home / "data"), XDG_CACHE_HOME=str(home / "cache"),
               SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software",
               DBUS_SESSION_BUS_ADDRESS=f"unix:path={home}/no-session-bus")
    sessions = {}
    host = "127.0.0.1"
    with ftp(root, host, sessions=sessions, refresh_error=refresh_error) as (port, _):
        row = dict(host=host, port=port, protocol="ftp", user="client", local=str(source),
                   remote="/folder", upload=True, size=0, priority=2, started=False, outcome=0,
                   paused=False, verify=False, policy="overwrite")
        journal.write_text(json.dumps(dict(version=1, paused=False, rows=[row])))
        command = [BINARY, "-H", host, "-P", str(port), "-u", "client",
                   "-p", "loopback-test", "-j", "1", "gui", "/"]
        # A native SDL wait can starve the only task slot before login.
        # Constrain just the client, using a CPU available to this process.
        if hasattr(os, "sched_getaffinity") and shutil.which("taskset"):
            command = ["taskset", "-c", str(min(os.sched_getaffinity(0))), *command]
        child = subprocess.Popen(command, env=env)
        try:
            wait_for(child, lambda: any(r["outcome"] == 1 for r in json.loads(journal.read_text())["rows"]),
                     "successful desktop upload")
        finally:
            stop(child)
    assert (root / "folder/one.txt").read_bytes() == b"desktop"
    # Preflight reads the destination before the scan creates the folder.
    # The scanner must still check its contents before the worker starts.
    scan, = [commands for commands in sessions.values() if "MKD" in commands]
    split = scan.index("MKD")
    assert "LIST" in scan[:split] and "LIST" in scan[split:] and "STOR" not in scan, sessions
    worker, = [commands for commands in sessions.values() if "STOR" in commands]
    refresh = worker[worker.index("RNTO") + 1:]
    if refresh_error == 421:
        assert refresh == ["PASV"] and len(sessions) == 4, sessions
        replacement = list(sessions.values())[-1]
        assert "LIST" in replacement and "STOR" not in replacement, sessions
    elif refresh_error:
        # Keep the upload success. Do not hide a permanent refusal by
        # logging in again or repeat any file after publication.
        assert refresh == ["PASV"] and len(sessions) == 3, sessions
    else:
        assert "LIST" in refresh and len(sessions) == 3, sessions
    assert sum(s.count("STOR") for s in sessions.values()) == 1, sessions
    print("PASS desktop upload refresh on the final worker, response", refresh_error or "success")


def slow_login(tmp, root):
    # A previously hard-coded desktop timer aborted every login after 15s.
    env = dict(os.environ, HOME=str(tmp), XDG_CONFIG_HOME=str(tmp / "cfg"),
               XDG_DATA_HOME=str(tmp / "data"), XDG_CACHE_HOME=str(tmp / "cache"),
               SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software",
               DBUS_SESSION_BUS_ADDRESS=f"unix:path={tmp}/no-session-bus")
    with ftp(root, "127.0.0.1", delay=16) as (port, events):
        process = subprocess.Popen([BINARY, "-H", "127.0.0.1", "-P", str(port),
                                    "-u", "client", "-p", "loopback-test", "--timeout", "20", "gui", "/"],
                                   env=env)
        try:
            deadline = time.monotonic() + 23
            while time.monotonic() < deadline:
                if (tmp / "cfg/miftp/quickconnect.json").is_file():
                    break
                assert process.poll() is None
                time.sleep(.1)
            else:
                raise AssertionError(events)
        finally:
            process.terminate()
            process.wait(timeout=5)
        assert "LIST" in events
    print("PASS 16-second greeting with a 20-second desktop inactivity timeout")


def busy_logins(tmp):
    # A late refusal must still let the remaining worker take the last file.
    upload_start(tmp / "late", 2, "busy")
    # Only the first two sessions can log in. Keeping these sessions
    # healthy is the only way to finish the whole folder.
    for upload in (True, False):
        base = tmp / ("upload" if upload else "download")
        root = base / "server"
        root.mkdir(parents=True)
        source = (base if upload else root) / "batch"
        source.mkdir()
        for i in range(48):
            (source / str(i)).write_bytes(bytes([i]) * (1024 if i % 7 else 131072))
        dest = (root if upload else base) / "batch"
        args = ("upload", source, "/") if upload else ("download", "/batch", base)
        limit = (2, "530 Too many connections") if upload else (2, "421 No session available")
        with ftp(root, "127.0.0.1", login_limit=limit) as (port, events):
            run("127.0.0.1", port, "--retries", "2", "-j", "8", *args)
        assert limit[0] < events.count("USER") <= 9, events
        assert events.count("STOR" if upload else "RETR") == 48, events
        assert sorted(p.name for p in source.iterdir()) == sorted(p.name for p in dest.iterdir())
        assert all(p.read_bytes() == (dest / p.name).read_bytes() for p in source.iterdir())
    print("PASS adaptive transfers keep healthy sessions after login limits")


def main():
    config_logging(level=logging.ERROR)
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        root = tmp / "server"
        root.mkdir()
        passive_fallback(root)
        allocation(tmp, root)
        incomplete_commands(tmp, root)
        reuse_login(tmp, root)
        upload_start(tmp / "single", 1)
        for policy in ("--resume", "--skip", "--newer"):
            upload_start(tmp / policy, 2, policy=policy)
        for case in (None, "login", "listing"):
            upload_start(tmp / ("start-" + (case or "ok")), 2, case)
        desktop_login(tmp / "desktop", root)
        for code in (421, 550):
            server = tmp / f"server-{code}"
            server.mkdir()
            desktop_login(tmp / f"desktop-{code}", server, refresh_error=code)
        busy_logins(tmp / "busy")
        if "--slow-greeting" in sys.argv:
            slow_login(tmp, root)
        with ftp(root, "127.0.0.1") as (port, events):
            transfer(tmp, "127.0.0.1", port, events, "PASV")
            transfer(tmp, "127.0.0.1", port, events, "PORT", "--active")
            assert "sample" in run("localhost", port, "ls", "/")
        with ftp(root, "::1") as (port, events):
            transfer(tmp, "::1", port, events, "EPSV")
            transfer(tmp, "::1", port, events, "EPRT", "--active")
            assert "sample" in run("[::1]", port, "ls", "/")


if __name__ == "__main__":
    main()
