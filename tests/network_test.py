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


def run(host, port, *args, failure=None, env=None, timeout=25):
    completed = subprocess.run([BINARY, "-H", host, "-P", str(port), "-u", "client",
                                "-p", "loopback-test", "-j", "3", "--timeout", "5",
                                "--retries", "0", "-q", "-v", *args],
                               env=env, capture_output=True, text=True, timeout=timeout)
    out = completed.stdout + completed.stderr
    assert "loopback-test" not in out, "FTP password leak in verbose mode"
    assert completed.returncode == (1 if failure else 0), (args, out[-2000:])
    if failure:
        assert failure in out, (failure, out)
    return out


@contextmanager
def ftp(root, address, *, delay=0, delay_download=0, epsv_error=None, allo_code=None,
        incomplete=None, sessions=None, refresh_error=None, login_limit=None, features=False,
        wait_for_logins=0, slow_nested=False, lose_peer=False, staggered=False, late_file=None,
        missing_dates=None, localized=False, before_list_done=None, data_command=None):
    events = []
    refused = threading.Event()
    lost = threading.Event()
    scanned = threading.Event()
    downloaded = threading.Event()
    peer_gone = threading.Event()

    class Handler(FTPHandler):
        authorizer = DummyAuthorizer()

        def on_disconnect(self):
            if getattr(self, "warm_peer", False):
                peer_gone.set()

        def on_file_sent(self, file):
            downloaded.set()

        def on_connect(self):
            if localized:
                self._extra_feats = [*self._extra_feats, "UTF8"]
            if delay:
                time.sleep(delay)
            if allo_code or incomplete == "ALLO":
                self._extra_feats = [*self._extra_feats, "ALLO"]

        def pre_process_command(self, line, cmd, arg):
            events.append(cmd)
            if before_list_done:
                self.listing = arg if cmd == "LIST" else None
            # The scanner already speaks UTF-8. Other sessions may
            # require an explicit request even if the scanner refuses it.
            if localized == "mixed" and cmd == "USER" and events.count(cmd) == 1:
                self.encoding = "utf-8"
            if cmd in ("RETR", "STOR") and data_command and data_command(self, arg, cmd):
                return
            if cmd == "MDTM" and missing_dates and missing_dates(self, arg):
                return
            if late_file:
                # A selected file was absent from both inventories. Drop
                # its direct check and shrink the account to one login.
                if cmd == "USER":
                    self.warm_peer = events.count("USER") == 2
                    if events.count("USER") > 2 and not peer_gone.is_set():
                        self.respond("421 No free login")
                        self.close_when_done()
                        return
                if cmd == "MLSD" and events.count(cmd) == 3:
                    if not refused.wait(3):
                        return self.respond("451 Expected overlapping login")
                    late_file.write_bytes(late_file.name.encode())
                    self.respond("421 Try again")
                    self.close_when_done()
                    return
            if cmd == "USER" and wait_for_logins and not login_limit and events.count("USER") >= wait_for_logins:
                refused.set()
            if cmd == "USER" and login_limit and events.count("USER") > login_limit[0] and not scanned.is_set():
                if staggered:
                    # Force the scanner to be between files while its
                    # peers still own the remaining login reservations.
                    attempt = events.count("USER")
                    if attempt == wait_for_logins:
                        refused.set()
                    if not downloaded.wait(3):
                        return self.respond("451 Expected the scanner to download a file")
                    time.sleep(.05 if attempt == 2 else .25)
                if lose_peer or slow_nested:
                    if events.count("USER") >= wait_for_logins:
                        refused.set()
                    if not refused.wait(3):
                        return self.respond("451 Expected concurrent refusals")
                self.respond(login_limit[1])
                self.close_when_done()
                if events.count("USER") >= wait_for_logins:
                    refused.set()
                return
            if wait_for_logins and cmd == "LIST" and arg == ("/batch/sub" if slow_nested else "/batch"):
                if not refused.wait(3):
                    return self.respond("451 Expected overlapping logins")
                if lose_peer and not lost.wait(3):
                    return self.respond("451 Expected a failed transfer")
                if slow_nested:
                    # Keep the scanner's only session occupied beyond the
                    # first retry delay, then allow another login.
                    time.sleep(.75)
                    scanned.set()
            if incomplete and (line == incomplete or line.startswith(incomplete + " ")):
                return self.respond("350 Waiting for more information.")
            if sessions is not None:
                label = "OPTS MLST" if line.startswith("OPTS MLST ") else cmd
                if line.startswith("OPTS UTF8 "):
                    label = "OPTS UTF8"
                sessions.setdefault(self.remote_port, []).append(label)
                if refresh_error and cmd == "PASV" and "RNTO" in sessions[self.remote_port]:
                    self.respond(f"{refresh_error} Cannot refresh.")
                    if refresh_error == 421:
                        self.close_when_done()
                    return
            if cmd == "RETR" and lose_peer and not lost.is_set():
                if events.count("RETR") == 1:
                    if not refused.wait(3):
                        return self.respond("451 Expected concurrent refusals")
                    time.sleep(.15)
                elif events.count("RETR") == 2:
                    lost.set()
                    return self.respond("550 Cannot read file")
            if cmd == "RETR" and delay_download:
                time.sleep(delay_download)
            super().pre_process_command(line, cmd, arg)

        def ftp_OPTS(self, line):
            if localized and line == "UTF8 ON":
                if self.encoding == "utf-8":
                    return self.respond("501 Enabled by default.")
                self.encoding = "utf-8"
                return self.respond("200 UTF-8 enabled.")
            return super().ftp_OPTS(line)

        def respond(self, text, *args, **kwargs):
            if before_list_done and text.startswith("226 ") and self.listing:
                before_list_done(self.listing)
            if localized and text.startswith(("125 ", "150 ")):
                text = text[:4] + "Transfert démarré."
            return super().respond(text, *args, **kwargs)

        def ftp_MLSD(self, path):
            if missing_dates:
                self._current_facts = [fact for fact in self._current_facts if fact != "modify"]
            return super().ftp_MLSD(path)

        def ftp_FEAT(self, line):
            if features or epsv_error or allo_code or incomplete:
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

    if before_list_done:
        class OrderedFS(Handler.abstracted_fs):
            def listdir(self, path):
                return sorted(super().listdir(path))
        Handler.abstracted_fs = OrderedFS
    if localized:
        # Even ASCII filenames can elicit a localized preliminary reply.
        Handler.encoding = "latin-1"
    Handler.authorizer.add_user("client", "loopback-test", str(root), perm="elradfmwMT")
    loop = IOLoop()
    server_class = ThreadedFTPServer if wait_for_logins or missing_dates or before_list_done else FTPServer
    server = server_class((address, 0), Handler, ioloop=loop)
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


def shared_dates(tmp, policy):
    """All missing UTC dates must settle before a file can be submitted."""
    host = "127.0.0.1"
    source = tmp / "dates-server"
    folder = source / "batch"
    folder.mkdir(parents=True)
    for i in range(12):
        path = folder / str(i)
        path.write_bytes(path.name.encode() * 4096 if policy == "resume" else path.name.encode())
        os.utime(path, (1600000000 + i, 1600000000 + i))
    for workers, fault in ((1, 350), (1, 421), (2, 350), (2, 421), (2, None)):
        target = tmp / f"dates-{workers}-{fault}"
        shutil.copytree(folder, target / "batch")
        changed = target / "batch/0"
        original = changed.read_bytes()[:512] if policy == "resume" else b"old"
        changed.write_bytes(original)
        os.utime(changed, (1500000000, 1500000000))
        readings = []
        sessions = set()
        lock = threading.Lock()
        concurrent = threading.Event()

        def probe(handler, path):
            with lock:
                readings.append(path)
                count = len(readings)
                if count <= 12:
                    sessions.add(handler.remote_port)
                if len(sessions) > 1:
                    concurrent.set()
            # Force two probes in flight. Each file has a different
            # timestamp, so assigning replies by completion order fails.
            if count == 1 and workers > 1:
                concurrent.wait(2)
            if fault and count == 12:
                handler.respond(f"{fault} Incomplete metadata.")
                return True
            return False

        with ftp(source, host, features=True, missing_dates=probe) as (port, events):
            failure = "Incomplete FTP reply" if fault == 350 else ("421" if fault else None)
            options = [] if policy == "overwrite" else [f"--{policy}"]
            run(host, port, "-j", str(workers), "--fixed-workers", *options,
                "download", "/batch", target, failure=failure)
        assert len(sessions) == workers, (workers, sessions)
        assert sorted(readings[:12]) == sorted(f"/batch/{i}" for i in range(12)), readings
        if fault:
            assert "RETR" not in events and changed.read_bytes() == original, events
        else:
            if policy == "resume":
                assert events.count("REST") == 1 and events.count("RETR") == 13, events
            else:
                assert events.count("RETR") == (12 if policy == "overwrite" else 1), events
            assert events[:events.index("RETR")].count("MDTM") == 12, events
            for item in folder.iterdir():
                got = target / "batch" / item.name
                assert got.read_bytes() == item.read_bytes() and got.stat().st_mtime == item.stat().st_mtime
    print("PASS", policy, "shares missing dates without accepting incomplete inventories")

    if policy == "newer" and "--date-controls" in sys.argv:
        stalled_date_controls(source)


def stalled_date_controls(source):
    # Stall the only scanner on the first run. Next, stall a peer
    # while the scanner handles the remaining requests independently.
    sessions, held, closed = {}, [], []
    markers = ("solo", "first", "second")

    def stall(handler, path):
        if held and "MLSD" in sessions.get(handler.remote_port, ()):
            time.sleep(.015)
            return False
        index = len(held)
        if index >= len(markers):
            return False
        held.append(handler.remote_port)
        (target / markers[index]).touch()
        if select.select([handler.socket], [], [], 5)[0] and not handler.socket.recv(1):
            closed.append(handler.remote_port)
        handler.close()
        return True

    with tempfile.TemporaryDirectory(prefix="miftp-date-controls-") as scratch:
        target = Path(scratch)
        shutil.copytree(source / "batch", target / "batch")
        with ftp(source, "127.0.0.1", features=True, sessions=sessions, missing_dates=stall) as (port, events):
            env = dict(os.environ, MIFTP_DATES_PORT=str(port), MIFTP_DATES_ROOT=str(target), BLOOD_NO_VERDICT_CACHE="1")
            result = subprocess.run(["blood", "test", "--release", "-k", "Pause and cancel interrupt outstanding"],
                                    cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True, timeout=100)
            assert result.returncode == 0, (result.stdout[-800:], result.stderr[-800:])
            assert len(held) == len(markers) and set(held) == set(closed) and "RETR" not in events, events
    print("PASS pause and cancel release pending date probes")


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


def download_start(tmp, root):
    # One account slot is sufficient to scan and download a file or flat
    # folder. Count distinct logins, including connections with no RETR.
    folder = root / "album"
    folder.mkdir()
    for i in range(12):
        item = folder / str(i)
        item.write_bytes(bytes([i]) * (1024 + i))
        os.utime(item, (1600000000 + i,) * 2)
    for workers, name in ((1, "/album/0"), (1, "/album"), (2, "/album")):
        target = tmp / f"get-{workers}-{Path(name).name}"
        target.mkdir()
        sessions = {}
        with ftp(root, "127.0.0.1", features=True, sessions=sessions) as (port, commands):
            run("127.0.0.1", port, "-j", str(workers), "--fixed-workers", "download", name, target)
        assert commands.count("USER") <= workers, sessions
        scan = next(iter(sessions.values()))
        assert "MLSD" in scan and "LIST" in scan and "RETR" in scan, sessions
        assert scan.index("LIST") < scan.index("RETR"), scan
        files = [folder / "0"] if name.endswith("/0") else list(folder.iterdir())
        assert commands.count("RETR") == len(files), sessions
        for item in files:
            copy = target / item.name if len(files) == 1 else target / "album" / item.name
            assert copy.read_bytes() == item.read_bytes() and copy.stat().st_mtime == item.stat().st_mtime
    print("PASS normal FTP downloads reuse their scanner after a complete listing")


def download_facts(tmp, root):
    # Fresh files on a second session only need RETR. Verification also
    # reads the source facts, which must still use the negotiated options.
    folder = root / "batch"
    folder.mkdir(parents=True)
    for i in range(12):
        (folder / str(i)).write_bytes(bytes([i]) * 1024)
    for verify, localized in ((False, True), (True, True), (False, "mixed")):
        target = tmp / f"get-facts-{verify}-{localized}"
        target.mkdir()
        sessions = {}
        flags = ["--verify"] if verify else []
        with ftp(root, "127.0.0.1", features=True, sessions=sessions, delay_download=.01,
                 wait_for_logins=2, localized=localized) as (port, _):
            run("127.0.0.1", port, "-j", "2", "--fixed-workers", *flags, "download", "/batch", target)
        scan, peer = sessions.values()
        assert "RETR" in peer and "MLSD" not in peer, sessions
        assert "OPTS UTF8" in scan, sessions
        assert "OPTS UTF8" in peer[:peer.index("RETR")], sessions
        if "OPTS MLST" in scan:  # UNIX.mode is optional on this server.
            assert scan.index("OPTS MLST") < scan.index("MLSD")
            assert peer.count("OPTS MLST") == int(verify), sessions
            if verify:
                assert peer.index("RETR") < peer.index("OPTS MLST") < peer.index("MLST"), peer
        for item in folder.iterdir():
            assert (target / "batch" / item.name).read_bytes() == item.read_bytes()
    # A name outside ASCII must enable UTF-8 on every connection
    # before opening passive data sockets, including on a reused peer.
    for item in folder.iterdir():
        item.rename(folder / f"été-{item.name}.txt")
    target = tmp / "get-facts-unicode"
    target.mkdir()
    sessions = {}
    with ftp(root, "127.0.0.1", features=True, sessions=sessions, delay_download=.01, wait_for_logins=2) as (port, _):
        run("127.0.0.1", port, "-j", "2", "--fixed-workers", "download", "/batch", target)
    scan, peer = sessions.values()
    assert peer.count("OPTS UTF8") == 1 and peer.index("OPTS UTF8") < peer.index("EPSV") < peer.index("RETR"), sessions
    for item in folder.iterdir():
        assert (target / "batch" / item.name).read_bytes() == item.read_bytes()
    print("PASS download peers negotiate filename encoding and listing facts before first use")


def changed_sibling(tmp):
    # The scanner visits these sorted directories in reverse order.
    # Change the next folder before returning LIST completion for /2.
    root = tmp / "server"
    target = tmp / "local"
    target.mkdir(parents=True)
    for i in range(6):
        folder = root / "batch" / str(i)
        folder.mkdir(parents=True)
        (folder / "file").write_bytes(b"old")
        os.utime(folder / "file", (1600000000,) * 2)
    later = root / "batch/1"
    listed = threading.Event()

    def before_done(path):
        if path == "/batch/1":
            listed.set()
        elif path == "/batch/2":
            # Allow an idle worker to finish an early listing if any.
            # A serial scanner has no such worker and proceeds after the wait.
            listed.wait(.25)
            (later / "new").write_bytes(b"added")
            (later / "file").write_bytes(b"new")
            os.utime(later / "file", (1700000000,) * 2)
        elif path.startswith("/batch/"):
            time.sleep(.015)

    with ftp(root, "127.0.0.1", features=True, before_list_done=before_done) as (port, events):
        run("127.0.0.1", port, "-j", "8", "--fixed-workers", "--no-turbo", "download", "/batch", target)
    copied = target / "batch/1"
    assert (copied / "file").read_bytes() == b"new"
    assert (copied / "file").stat().st_mtime == 1700000000
    assert (copied / "new").read_bytes() == b"added" and events.count("RETR") == 7
    print("PASS folder download sees late files and timestamps in the next sibling")


def interrupted_download_start(tmp):
    # Pause LIST until we see the second login, then drop the scanner.
    # Its replacement sees a nested tree. Holding the scanner until the
    # end would block once the producer fills the ready queue.
    root = tmp / "ftp"
    source = root / "album"
    source.mkdir(parents=True)
    target = tmp / "out"
    target.mkdir()
    for i in range(4):
        (source / str(i)).write_bytes(bytes([i]) * 100)
    warm = threading.Event()
    released = threading.Event()
    commands = []

    class Handler(FTPHandler):
        authorizer = DummyAuthorizer()

        def pre_process_command(self, line, cmd, arg):
            commands.append(cmd)
            if cmd == "USER" and commands.count("USER") == 2:
                warm.set()
            if cmd == "LIST" and arg == "/album" and not released.is_set():
                if not warm.wait(3):
                    return self.respond("451 No overlapping login")
                (source / "sub").mkdir()
                (source / "sub/later").write_bytes(b"second listing")
                released.set()
                self.respond("421 Try again")
                self.close_when_done()
                return
            super().pre_process_command(line, cmd, arg)

    Handler.authorizer.add_user("client", "loopback-test", str(root), perm="elr")
    server = ThreadedFTPServer(("127.0.0.1", 0), Handler, ioloop=IOLoop())
    thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
    thread.start()
    try:
        run("127.0.0.1", server.socket.getsockname()[1], "-j", "2", "--retries", "1",
            "download", "/album", target)
    finally:
        server.close_all()
        thread.join(timeout=2)
        assert not thread.is_alive()
    assert released.is_set() and commands.count("RETR") == 5, commands
    assert commands[:commands.index("RETR")].count("LIST") >= 3, commands
    for item in source.rglob("*"):
        if item.is_file():
            assert (target / item.relative_to(root)).read_bytes() == item.read_bytes()
    print("PASS download workers wait for a fresh listing after an interrupted scan")


def bounded_upload_reply(tmp):
    source = tmp / "payload"
    source.mkdir(parents=True)
    item = source / "only.bin"
    item.write_bytes(b"upload sample")
    os.utime(item, (1600000000,) * 2)
    for stall in (False, True):
        root = tmp / ("stall" if stall else "slow")
        root.mkdir()

        def hold(handler, path, cmd):
            assert cmd == "STOR"
            if not stall:
                time.sleep(.26)
                return False
            # Return only the start of the reply, then leave it pending.
            handler.push("150 Opening")
            return True

        with ftp(root, "127.0.0.1", features=True, data_command=hold) as (port, commands):
            began = time.monotonic()
            run("127.0.0.1", port, "--timeout", "1", "upload", source, "/",
                failure="Timed out waiting for the server" if stall else None)
            elapsed = time.monotonic() - began
        target = root / source.name / item.name
        assert commands.count("STOR") == 1, commands
        if stall:
            assert 0.95 < elapsed < 4 and not target.exists(), (elapsed, commands)
            assert "RNFR" not in commands and "RNTO" not in commands, commands
        else:
            assert target.read_bytes() == item.read_bytes()
            assert target.stat().st_mtime == item.stat().st_mtime
            assert commands[commands.index("STOR"):] == ["STOR", "MFMT", "SIZE", "MLST", "STAT", "RNFR", "RNTO"], commands
    print("PASS control reads wait through short intervals and bound a stalled reply before publishing")


def single_upload(tmp):
    folder = tmp / "folder"
    folder.mkdir(parents=True)
    source = folder / "only.bin"
    source.write_bytes(b"one file")
    os.utime(source, (1600000000,) * 2)
    for path in (source, folder):
        root = tmp / ("standalone" if path == source else "tree")
        root.mkdir()
        sessions = {}
        with ftp(root, "127.0.0.1", features=True, sessions=sessions) as (port, commands):
            run("127.0.0.1", port, "upload", path, "/")
        assert commands.count("USER") == len(sessions) == 1, sessions
        assert commands.index("MLSD") < commands.index("LIST") < commands.index("STOR"), commands
        assert commands[commands.index("STOR"):] == ["STOR", "MFMT", "SIZE", "MLST", "STAT", "RNFR", "RNTO"], commands
        target = root / source.relative_to(path.parent)
        assert target.read_bytes() == source.read_bytes() and target.stat().st_mtime == source.stat().st_mtime
    print("PASS ordinary FTP reuses the scanner for a file and a one-file folder")


def upload_start(tmp, workers, fault=None, policy=None, fixed=False):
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
        mode = ["--retries", "1"] if fault == "busy" else []
        if fixed or fault != "busy":
            mode.append("--fixed-workers")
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
    for cmd in ("STOR", "MFMT", "SIZE", "MLST", "STAT", "RNFR", "RNTO"):
        assert commands.count(cmd) == count, commands
    for trace in sessions.values():
        for i, cmd in enumerate(trace):
            if cmd == "STOR":
                assert trace[i:i+7] == ["STOR", "MFMT", "SIZE", "MLST", "STAT", "RNFR", "RNTO"], trace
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
    upload_start(tmp / "late-fixed", 2, "busy", fixed=True)
    # A fixed worker with no reusable peer still has one retry for a
    # server limit. An ordinary login rejection must remain terminal.
    root = tmp / "cold"
    root.mkdir()
    source = tmp / "sample"
    source.write_bytes(b"upload")
    for reply, attempts in (("530 Too many connections", 3), ("530 Login refused", 2)):
        with ftp(root, "127.0.0.1", login_limit=(1, reply)) as (port, events):
            run("127.0.0.1", port, "--fixed-workers", "--retries", "1", "-j", "1",
                "upload", source, "/", failure=reply)
        assert events.count("USER") == attempts and "STOR" not in events, events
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


def busy_retry_listing(tmp, limit, nested=False, upload=False):
    # On 425 the scanner is still logged in beside its pending peer.
    # On 421 a late peer can claim the scanner's only login during backoff.
    root = tmp / "server"
    root.mkdir(parents=True)
    source = (tmp if upload else root) / "batch" / ("sub" if nested else "")
    source.mkdir(parents=True)
    for i in range(3):
        (source / str(i)).write_bytes(str(i).encode())
    active = set()
    peer = threading.Event()
    disconnected = threading.Event()
    events = []

    class Handler(FTPHandler):
        authorizer = DummyAuthorizer()

        def on_disconnect(self):
            active.discard(self)
            disconnected.set()

        def pre_process_command(self, line, cmd, arg):
            events.append(cmd)
            if cmd == "USER":
                if not nested and events.count("USER") == 2:
                    peer.set()
                    if limit == 1:
                        disconnected.wait(2)
                if len(active) >= limit:
                    self.respond("421 No session available")
                    self.close_when_done()
                    return
                active.add(self)
            if nested and line == "LIST /batch/sub" and events.count("LIST") == 3:
                return self.respond("425 Cannot open nested data channel")
            # An interrupted MKD can free the only server slot for a
            # speculative login just as an interrupted download LIST can.
            retry = (line == "MKD /batch" and events.count("MKD") == 1 if upload else
                     line == "LIST /batch" and events.count("LIST") == 2)
            if not nested and retry:
                if not peer.wait(2):
                    return self.respond("451 Expected a concurrent login")
                if limit == 2:
                    return self.respond("425 Cannot open data channel")
                self.respond("421 Closing")
                self.close_when_done()
                return
            super().pre_process_command(line, cmd, arg)

    Handler.authorizer.add_user("client", "loopback-test", str(root), perm="elradfmwMT")
    server = ThreadedFTPServer(("127.0.0.1", 0), Handler, ioloop=IOLoop())
    thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
    thread.start()
    try:
        args = ("upload", source, "/") if upload else ("download", "/batch", tmp)
        run("127.0.0.1", server.socket.getsockname()[1], "--retries", "1",
            "-j", "1" if nested else "2", *args)
    finally:
        server.close_all()
        thread.join(timeout=2)
        assert not thread.is_alive()
    if upload:
        assert events.count("MKD") == 2 and events.count("LIST") == 1, events
    else:
        assert events.count("LIST") == (4 if nested else 3), events
    transfer = "STOR" if upload else "RETR"
    assert events.count(transfer) == 3, events
    assert events.index(transfer) > max(i for i, cmd in enumerate(events) if cmd == "LIST"), events
    copies = (root if upload else tmp) / "batch" / ("sub" if nested else "")
    assert all(p.read_bytes() == (copies / p.name).read_bytes() for p in source.iterdir())
    print("PASS retried", "upload" if upload else "download", "reclaims its login with a server limit of", limit)


def scan_retry_budget(tmp):
    # One failed LIST and one failed reconnect use both retries. The
    # successful reconnect may finish the listing, but never start over.
    root = tmp / "server"
    (root / "batch").mkdir(parents=True)
    (root / "batch/item").write_bytes(b"contents")
    for i, (reply, failure) in enumerate((
        ("421 Busy", "425 Listing unavailable"),
        ("530 Too many connections", None),
        ("530 Login refused", "530 Login refused"),
    )):
        events = []

        class Handler(FTPHandler):
            authorizer = DummyAuthorizer()

            def pre_process_command(self, line, cmd, arg):
                events.append(cmd)
                if cmd == "USER" and events.count("USER") == 2:
                    self.respond(reply)
                    self.close_when_done()
                    return
                if line == "LIST /batch" and (events.count("LIST") == 2 or reply == "421 Busy"):
                    return self.respond("425 Listing unavailable")
                super().pre_process_command(line, cmd, arg)

        Handler.authorizer.add_user("client", "loopback-test", str(root), perm="elr")
        server = FTPServer(("127.0.0.1", 0), Handler, ioloop=IOLoop())
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        target = tmp / str(i)
        target.mkdir()
        try:
            run("127.0.0.1", server.socket.getsockname()[1], "--retries", "2", "-j", "1",
                "download", "/batch", target, failure=failure)
        finally:
            server.close_all()
            thread.join(timeout=2)
            assert not thread.is_alive()
        attempts = 2 if reply == "530 Login refused" else 3
        assert events.count("USER") == events.count("LIST") == attempts, events
        assert events.count("RETR") == (0 if failure else 1), events
        if not failure:
            assert (target / "batch/item").read_bytes() == b"contents"
    print("PASS interrupted listings and failed logins share the scanner retry budget")


def busy_cold_start(tmp, retries):
    # Without FEAT the scanner closes and both workers start their own
    # login. One succeeds and stays busy beyond the first retry delay.
    root = tmp / "server"
    source = root / "batch"
    source.mkdir(parents=True)
    for i in range(10):
        (source / str(i)).write_bytes(str(i).encode())
    with ftp(root, "127.0.0.1", login_limit=(2, "421 No session available"), delay_download=.1) as (port, events):
        run("127.0.0.1", port, "--fixed-workers", "--retries", str(retries), "-j", "2", "download", "/batch", tmp,
            failure=None if retries else "421 No session available")
    copies = list((tmp / "batch").iterdir())
    assert events.count("USER") >= 3 and events.count("RETR") == len(copies) == (10 if retries else 9), events
    assert all(p.read_bytes() == (source / p.name).read_bytes() for p in copies)
    print("PASS a fixed worker can drain its cold peer's queue after a refusal with", retries, "retries")


def busy_download_start(tmp, staggered=False, fixed=False, retries=1):
    # Refusals can arrive together before LIST finishes, or staggered
    # after RETR. No overlapping login may spend another file's retry.
    base = tmp / "overlap"
    root = base / "server"
    source = root / "batch"
    source.mkdir(parents=True)
    for i in range(8 if retries else 18):
        (source / str(i)).write_bytes(bytes([i]) * 1024)
    # Keep the fixed scanner busy past the first retry delay. Without
    # retries, only the seven files on the refused logins should fail.
    # Keep adaptive transfers active through the first capacity increase.
    # Probing another login would spend an untouched file's only attempt.
    delay = .25 if not retries and not fixed else (.1 if fixed else 0)
    mode = ["--fixed-workers"] if fixed else []
    with ftp(root, "127.0.0.1", login_limit=(1, "421 No session available"),
             delay_download=delay, features=True,
             wait_for_logins=8, staggered=staggered) as (port, events):
        run("127.0.0.1", port, *mode, "--retries", str(retries), "-j", "8", "download", "/batch", base,
            failure=None if retries else "421 No session available")
    copies = list((base / "batch").iterdir())
    assert events.count("USER") == 8 and events.count("RETR") == len(copies) == (8 if retries else 11), events
    assert all(p.read_bytes() == (source / p.name).read_bytes() for p in copies)
    print("PASS", "staggered" if staggered else "simultaneous", "refusals preserve the scanner",
          "fixed" if fixed else "adaptive", retries, "retries")


def busy_nested_download(tmp, fixed=False):
    root = tmp / "server"
    source = root / "batch"
    (source / "sub").mkdir(parents=True)
    (source / "first").write_bytes(b"first")
    (source / "sub/next").write_bytes(b"next")
    with ftp(root, "127.0.0.1", login_limit=(1, "421 No session available"),
             features=True, wait_for_logins=2, slow_nested=True) as (port, events):
        mode = ["--fixed-workers"] if fixed else []
        run("127.0.0.1", port, "--retries", "1", "-j", "1", *mode, "download", "/batch", tmp)
    assert events.count("USER") == 2 and events.count("RETR") == 2, events
    assert (tmp / "batch/first").read_bytes() == b"first"
    assert (tmp / "batch/sub/next").read_bytes() == b"next"
    print("PASS busy workers wait for a nested scan to release its only session")


def busy_without_retries(tmp, workers, fixed):
    # Only the first wave of refused files has used its attempt. Hold
    # new logins while the sole session finishes the nested listing.
    root = tmp / "server"
    source = root / "batch"
    (source / "sub").mkdir(parents=True)
    for i in range(workers + 2):
        (source / str(i)).write_bytes(str(i).encode())
    (source / "sub/next").write_bytes(b"next")
    with ftp(root, "127.0.0.1", login_limit=(1, "421 No session available"),
             features=True, wait_for_logins=workers + 1, slow_nested=True) as (port, events):
        mode = ["--fixed-workers"] if fixed else []
        run("127.0.0.1", port, *mode, "--retries", "0", "-j", str(workers), "download", "/batch", tmp,
            failure="421 No session available")
    assert events.count("USER") == workers + 1 and events.count("RETR") == 3, events
    copies = [p for p in (tmp / "batch").rglob("*") if p.is_file()]
    assert len(copies) == 3 and (tmp / "batch/sub/next").is_file()
    assert all(p.read_bytes() == (root / p.relative_to(tmp)).read_bytes() for p in copies)
    print("PASS exhausted logins leave untouched files for the scanner", workers, "fixed" if fixed else "adaptive")


def busy_lost_peer(tmp):
    # Two refusals hand off two files while a healthy worker runs.
    # Its next RETR fails, leaving one retry ahead of a full queue.
    root = tmp / "server"
    source = root / "batch"
    sub = source / "sub"
    sub.mkdir(parents=True)
    for i in range(4200):
        ((source if i < 500 else sub) / str(i)).write_bytes(str(i).encode())
    with ftp(root, "127.0.0.1", login_limit=(2, "421 No session available"), features=True,
             wait_for_logins=4, slow_nested=True, lose_peer=True) as (port, events):
        run("127.0.0.1", port, "--retries", "1", "-j", "3", "download", "/batch", tmp,
            failure="550 Cannot read file")
    assert events.count("RETR") == 4200, events[-20:]
    targets = [p for p in (tmp / "batch").rglob("*") if p.is_file()]
    assert len(targets) == 4199
    for p in targets:
        assert p.read_bytes() == (root / p.relative_to(tmp)).read_bytes()
    print("PASS a second handed-off file cannot block the scanner after the first fails")


def wide_dates(tmp):
    # A flat tree larger than the ready queue still has to finish
    # every timestamp check before handing the scanner to a worker.
    root = tmp / "server"
    source = root / "batch"
    source.mkdir(parents=True)
    count = 4210
    for i in range(count):
        item = source / str(i)
        item.write_bytes(str(i).encode())
        os.utime(item, (1600000000 + i,) * 2)
    for case in ("incomplete", "shared", "single", "changed"):
        dest = tmp / case
        dest.mkdir()
        lock, sessions, probes = threading.Lock(), {}, []
        if case == "changed":
            (dest / "batch").mkdir()
            for item in source.iterdir():
                (dest / "batch" / item.name).write_bytes(b"original")
        concurrent = threading.Event()

        def probe(handler, path):
            with lock:
                probes.append((handler.remote_port, path))
                n = len(probes)
                if n > 1 and handler.remote_port != probes[0][0]:
                    concurrent.set()
            if case != "single" and n == 1:
                concurrent.wait(2)
            if n == count and case == "changed":
                # The first request finished in the preceding batch.
                # The replacement must recheck its source date.
                changed = root / probes[0][1].lstrip("/")
                os.utime(changed, (1700000000,) * 2)
            if n == count and case == "incomplete":
                handler.respond("350 Not done")
                return True
            return False

        limit = (1, "421 No session available") if case == "single" else None
        with ftp(root, "127.0.0.1", features=True, sessions=sessions, missing_dates=probe,
                 login_limit=limit) as (port, events):
            error = {"incomplete": "Incomplete FTP reply", "changed": "Remote modification time changed"}.get(case)
            run("127.0.0.1", port, "--retries", "1" if case == "single" else "0", "-j", "4",
                "download", "/batch", dest, failure=error)
        assert len({path for _, path in probes[:count]}) == count
        assert concurrent.is_set() == (case != "single"), case
        expected = {"single": 1, "changed": 5}.get(case, 4)
        assert len(sessions) <= expected, (case, len(sessions))
        if case == "incomplete":
            assert "RETR" not in events and not list(dest.rglob("[0-9]*"))
            continue
        assert events[:events.index("RETR")].count("MDTM") == count
        assert events.count("RETR") == count and "RETR" in next(iter(sessions.values()))
        for item in source.iterdir():
            copy = dest / "batch" / item.name
            if case == "changed" and item.name == Path(probes[0][1]).name:
                assert copy.read_bytes() == b"original"
                continue
            assert copy.read_bytes() == item.read_bytes() and copy.stat().st_mtime == item.stat().st_mtime
    # A complete MLSD date used to disable the scanner handoff at
    # 4,096 files. With no retries, one extra login then failed a file.
    for workers in (1, 4):
        dest = tmp / f"dated-{workers}"
        dest.mkdir()
        sessions = {}
        with ftp(root, "127.0.0.1", features=True, sessions=sessions,
                 login_limit=(workers, "421 No session available")) as (port, events):
            run("127.0.0.1", port, "--fixed-workers", "--retries", "0", "-j", str(workers),
                "download", "/batch", dest)
        assert events.count("USER") <= workers and "RETR" in next(iter(sessions.values()))
        assert events.count("RETR") == count and "MDTM" not in events
        for item in source.iterdir():
            copy = dest / "batch" / item.name
            assert copy.read_bytes() == item.read_bytes() and copy.stat().st_mtime_ns == item.stat().st_mtime_ns
    print("PASS wide downloads finish all date checks and hand off the scanner under backpressure")


def wide_upload(tmp):
    # At the ready queue boundary the scanner must also be a worker.
    # A separate login would be refused and fail the first file.
    for workers, count in ((1, 4096), (4, 4210)):
        source = tmp / str(workers) / "batch"
        dest = tmp / str(workers) / "server"
        source.mkdir(parents=True)
        dest.mkdir()
        for i in range(count):
            item = source / f"{i:05d}"
            item.write_bytes(str(i).encode())
            os.utime(item, (1600000000 + i,) * 2)
        sessions = {}
        with ftp(dest, "127.0.0.1", features=True, sessions=sessions,
                 login_limit=(workers, "421 No session available")) as (port, events):
            result = run("127.0.0.1", port, "--fixed-workers", "--no-turbo",
                         "-j", str(workers), "upload", source, "/", timeout=90)
        assert f"ok={count}/{count} skipped=0 failed=0" in result
        assert events.count("USER") <= workers and "STOR" in next(iter(sessions.values()))
        assert events.count("LIST") == events.count("MLSD") == 1
        for command in ("STOR", "MFMT", "SIZE", "MLST", "STAT", "RNFR", "RNTO"):
            assert events.count(command) == count, (command, events.count(command))
        assert len(list((dest / "batch").iterdir())) == count
        for item in source.iterdir():
            copy = dest / "batch" / item.name
            assert copy.read_bytes() == item.read_bytes() and copy.stat().st_mtime_ns == item.stat().st_mtime_ns
        if workers == 1:
            # Existing entries keep their original snapshot after the
            # handoff. A new name must still be checked at publication.
            candidate = source / "zz-final"
            candidate.write_bytes(b"requested")
            raced = dest / "batch" / candidate.name

            def appear(_handler, _path, command):
                if command == "STOR" and not raced.exists():
                    raced.write_bytes(b"keep this")
                return False

            with ftp(dest, "127.0.0.1", features=True, data_command=appear,
                     login_limit=(1, "421 No session available")) as (port, events):
                result = run("127.0.0.1", port, "--fixed-workers", "--no-turbo", "--skip",
                             "-j", "1", "upload", source, "/", timeout=90,
                             failure="Remote file appeared since listing")
            assert events.count("USER") == events.count("STOR") == 1 and "RNTO" not in events
            assert f"skipped={count} failed=1" in result and raced.read_bytes() == b"keep this"
            assert len(list((dest / "batch").iterdir())) == count + 1
    print("PASS wide uploads publish every child at the worker login limit and reject new conflicts")


def busy_large_tree(tmp, upload=False):
    # Fill the queue twice, then make the scanner list another directory.
    # Only the original session can authenticate for this entire run.
    root = tmp / "server"
    root.mkdir(parents=True)
    source = (tmp if upload else root) / "batch"
    (source / "sub").mkdir(parents=True)
    (source / "sub/next").write_bytes(b"nested")
    for i in range(5200):
        (source / str(i)).write_bytes(str(i).encode())
    with ftp(root, "127.0.0.1", features=True, login_limit=(1, "421 No session available")) as (port, events):
        args = ("upload", source, "/") if upload else ("download", "/batch", tmp)
        run("127.0.0.1", port, "--retries", "1", "-j", "4", *args)
    start = "STOR" if upload else "RETR"
    assert 1 < events.count("USER") <= 5 and events.count(start) == 5201, events[-20:]
    assert "LIST" in events[events.index(start) + 1:], events[-20:]
    copies = (root if upload else tmp) / "batch"
    for p in source.rglob("*"):
        if p.is_file():
            assert (copies / p.relative_to(source)).read_bytes() == p.read_bytes()
    print("PASS a full queue borrows and returns the only session before the next listing for", start)


def selected_dates(home, fault=None, retries=0, workers=3):
    """Each independent download must apply its own live MDTM response."""
    from restart_test import stop, wait_for
    from scale_test import read_queue

    root, local = home / "server", home / "local"
    journal = home / "config/miftp/queue.json"
    for directory in (local, root, journal.parent):
        directory.mkdir(parents=True)
    names = [f"selected-{i}" for i in range(12)]
    for i, name in enumerate(names):
        path = root / name
        path.write_bytes(name.encode())
        os.utime(path, (1600000000 + i, 1600000000 + i))
    env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / "config"),
               XDG_CACHE_HOME=str(home / "cache"), XDG_DATA_HOME=str(home / "data"),
               SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software", DBUS_SESSION_BUS_ADDRESS="disabled:")
    seen, sessions = [], set()
    lock = threading.Lock()
    overlap = threading.Event()
    concurrent = threading.Event()
    rejected = "/" + names[3]

    def probe(handler, path):
        with lock:
            sessions.add(handler.remote_port)
            if len(sessions) > 1:
                overlap.set()
            seen.append(path)
            first = len(seen) == 1
            reject = fault and path == rejected and seen.count(path) == 1
        if first and workers > 1 and overlap.wait(2):
            concurrent.set()
        if reject:
            handler.respond(f"{fault} Incomplete date.")
            return True
        return False

    host = "127.0.0.1"
    with ftp(root, host, features=True, missing_dates=probe) as (port, events):
        rows = [dict(host=host, port=port, protocol="ftp", user="client", upload=False,
                     local=str(local / name), remote="/" + name, size=len(name), origin=dict(dir=False),
                     priority=2, started=False, outcome=0, paused=False, verify=False, policy="overwrite")
                for name in names]
        journal.write_text(json.dumps(dict(version=1, paused=False, rows=rows)))
        child = subprocess.Popen([BINARY, "-H", host, "-P", str(port), "-u", "client", "-p", "loopback-test",
                                  "-j", str(workers), "--fixed-workers", "--retries", str(retries), "gui", "/"], env=env)
        try:
            wait_for(child, lambda: all(item["outcome"] for item in read_queue(journal)),
                     "selected file dates")
        finally:
            stop(child)
    saved = {item["remote"]: item["outcome"] for item in read_queue(journal)}
    expected = {"/" + name: 1 for name in names}
    if fault and not retries:
        expected[rejected] = 4
    assert saved == expected, (saved, events)
    assert events.count("RETR") == sum(value == 1 for value in expected.values()), events
    assert sorted(seen) == sorted(list(expected) + ([rejected] if fault and retries else [])), seen
    for name, outcome in expected.items():
        path = local / name[1:]
        if outcome == 1:
            original = root / name[1:]
            assert path.read_bytes() == original.read_bytes() and path.stat().st_mtime == original.stat().st_mtime
        else:
            assert not path.exists()
    if workers > 1:
        assert concurrent.is_set(), ("Dates were serialized", sessions, events)
    print("PASS selected file dates", workers, fault, retries)


def selected_date_controls():
    with tempfile.TemporaryDirectory(prefix="miftp-selected-dates-") as scratch:
        local, source = Path(scratch), Path(scratch) / "server"
        source.mkdir()
        faults = {"retry-date": "MDTM", "retry-retr": "RETR", "retry-stor": "STOR"}
        names = ("pause", "cancel", "hold-pause", "hold-cancel", *faults)
        for i, name in enumerate(names):
            for leaf in (name, "next-" + name):
                file = (local if name == "retry-stor" else source) / leaf
                file.write_bytes(leaf.encode())
                os.utime(file, (1600000000 + i, 1600000000 + i))
        held, closed = set(), set()
        attempts = dict.fromkeys(faults, 0)
        stage = None

        def stall(handler, path, command="MDTM"):
            nonlocal stage
            name = path.lstrip("/")
            if command == "STOR":
                # One upload pair, one slot. Ignore the sibling's stage.
                stage = stage or path
                if stage != path:
                    return False
                name = "retry-stor"
            if command != faults.get(name, "MDTM"):
                return False
            if name in faults:
                # Fail once, interrupt the retry, then fail it after
                # Resume. STOR has one more retry. An extra attempt
                # would incorrectly succeed and publish the file.
                attempts[name] += 1
                if attempts[name] in (1, 3) or (command == "STOR" and attempts[name] == 4):
                    handler.respond("421 Closing." if command == "MDTM" else "450 Not available.")
                    return True
            if name not in names or name in held:
                return False
            held.add(name)
            (local / f"{name}.held").touch()
            deadline = time.monotonic() + 3
            while not (local / f"{name}.stopped").exists() and time.monotonic() < deadline:
                time.sleep(.005)
            if name.startswith("hold-") or name == "retry-date":
                if select.select([handler.socket], [], [], 2)[0] and not handler.socket.recv(1):
                    closed.add(name)
                    handler.close()
                    return True
            return False

        with ftp(source, "127.0.0.1", features=True, missing_dates=stall, data_command=stall) as (port, events):
            env = dict(os.environ, MIFTP_SELECTED_DATES_PORT=str(port), MIFTP_SELECTED_DATES_ROOT=scratch,
                       BLOOD_NO_VERDICT_CACHE="1")
            result = subprocess.run(["blood", "test", "--release", "-k", "Selected date controls"],
                                    cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True, timeout=100)
            assert result.returncode == 0, (result.stdout[-1000:], result.stderr[-1000:])
        assert attempts == {"retry-date": 3, "retry-retr": 3, "retry-stor": 4}, (attempts, events)
        assert held == set(names) and events.count("RETR") == 11, (held, events)
        assert closed == {"hold-pause", "hold-cancel", "retry-date"}, (closed, events)
        assert not (source / "retry-stor").exists()
        assert (source / "next-retry-stor").read_bytes() == b"next-retry-stor"
        for original in source.iterdir():
            if original.name == "next-retry-stor":
                continue
            target = local / original.name
            if original.name in ("cancel", "hold-cancel") or original.name in faults:
                assert not target.exists()
            else:
                assert target.read_bytes() == original.read_bytes()
                assert target.stat().st_mtime == original.stat().st_mtime
    print("PASS pause and cancel interrupt selected dates, Resume preserves file times and retry limits")


def busy_desktop_selection(home, upload, folder, count=4100, retry=False):
    # The browser login becomes the scanner. Restrict additional logins.
    # Exercise the boundary both between rows and within a mixed drag.
    from restart_test import stop, wait_for
    from scale_test import finished, read_queue

    local, root = home / "local", home / "server"
    journal = home / "config/miftp/queue.json"
    for directory in (local, root, journal.parent):
        directory.mkdir(parents=True)
    source, dest = (local, root) if upload else (root, local)
    if folder:
        (source / "tree").mkdir()
    names = [f"data-{i}" for i in range(count)]
    paths = [Path("tree") / name for name in names] + [Path("tail")] if folder else [Path(name) for name in names]
    for path in paths:
        (source / path).write_bytes(path.name.encode())
    env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / "config"),
               XDG_CACHE_HOME=str(home / "cache"), XDG_DATA_HOME=str(home / "data"),
               SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software", DBUS_SESSION_BUS_ADDRESS="disabled:")
    host = "127.0.0.1"
    limits = dict(login_limit=(1, "421 No session available"))
    if retry:
        later = root / paths[0]
        later.unlink()
        limits = dict(late_file=later, wait_for_logins=2)
    with ftp(root, host, features=True, **limits) as (port, events):
        rows = [dict(host=host, port=port, protocol="ftp", user="client", upload=upload,
                     local=str(local / name), remote="/" + name, size=0 if name == "tree" else len(name),
                     origin=dict(dir=name == "tree"), priority=2, started=False, outcome=0, paused=False,
                     verify=False, policy="overwrite") for name in (["tree", "tail"] if folder else names)]
        journal.write_text(json.dumps(dict(version=1, paused=False, rows=rows)))
        child = subprocess.Popen([BINARY, "-H", host, "-P", str(port), "-u", "client", "-p", "loopback-test",
                                  "-j", "2", "--retries", "1", "gui", "/"], env=env)
        try:
            def complete():
                assert events.count("USER") <= 5, events[-10:]
                if not retry and events.count("RNTO" if upload else "RETR") != len(paths):
                    return False
                try:
                    return finished(journal, len(rows))
                except FileNotFoundError:
                    # A newer manifest can retire a page as it is read.
                    return False
            wait_for(child, complete, "large selection with one transfer login", timeout=45)
        finally:
            stop(child)
    if retry:
        assert events.count("USER") >= 3 and events.count("RETR") == len(paths), events
    saved = read_queue(journal)
    assert len(saved) == len(rows) and all(row["outcome"] == 1 for row in saved)
    assert all((dest / path).read_bytes() == path.name.encode() for path in paths)
    print("PASS single-login desktop queue", "upload" if upload else "download", "mixed" if folder else "flat")


def main():
    config_logging(level=logging.ERROR)
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        # Each wide trial leaves thousands of short-lived data
        # connections. Run this group in a separate private network so
        # TIME_WAIT sockets cannot starve the admission tests of ports.
        if sys.argv[1:] == ["--wide-upload"]:
            wide_upload(tmp / "wide-upload")
            return
        if "--wide-upload" in sys.argv:
            raise SystemExit("Run --wide-upload separately in a fresh network namespace")
        if sys.argv[1:] == ["--wide-dates"]:
            wide_dates(tmp / "wide-dates")
            return
        if "--wide-dates" in sys.argv:
            raise SystemExit("Run --wide-dates separately in a fresh network namespace")
        root = tmp / "server"
        root.mkdir()
        passive_fallback(root)
        for policy in ("newer", "overwrite", "skip", "resume"):
            shared_dates(tmp / policy, policy)
        for fault, retries, workers in ((None, 0, 3), (350, 0, 1), (421, 0, 3), (421, 1, 3)):
            selected_dates(tmp / f"selected-dates-{fault}-{retries}", fault, retries, workers)
        if "--date-controls" in sys.argv:
            selected_date_controls()
        allocation(tmp, root)
        incomplete_commands(tmp, root)
        reuse_login(tmp, root)
        download_start(tmp, root)
        download_facts(tmp, tmp / "peer")
        changed_sibling(tmp / "changed-sibling")
        interrupted_download_start(tmp / "retry-start")
        bounded_upload_reply(tmp / "bounded")
        single_upload(tmp / "one-file")
        upload_start(tmp / "single", 1)
        for policy in ("--resume", "--skip", "--newer"):
            upload_start(tmp / policy, 2, policy=policy)
        for case in (None, "login", "listing"):
            upload_start(tmp / ("start-" + (case or "ok")), 2, case)
        desktop_login(tmp / "desktop", root)
        busy_desktop_selection(tmp / "selected", upload=False, folder=False, count=8)
        busy_desktop_selection(tmp / "retry-selected", upload=False, folder=False, count=3, retry=True)
        for code in (421, 550):
            server = tmp / f"server-{code}"
            server.mkdir()
            desktop_login(tmp / f"desktop-{code}", server, refresh_error=code)
        busy_logins(tmp / "busy")
        for limit in (1, 2):
            busy_retry_listing(tmp / f"retry-{limit}", limit)
        busy_retry_listing(tmp / "retry-nested", 1, nested=True)
        busy_retry_listing(tmp / "retry-upload", 1, upload=True)
        scan_retry_budget(tmp / "retry-budget")
        for retries in (0, 1):
            busy_cold_start(tmp / f"cold-{retries}", retries)
        busy_download_start(tmp / "warm-busy")
        busy_download_start(tmp / "late-busy", staggered=True)
        busy_download_start(tmp / "late-fixed", staggered=True, fixed=True)
        busy_download_start(tmp / "none-fixed", fixed=True, retries=0)
        busy_download_start(tmp / "none-adaptive", retries=0)
        busy_nested_download(tmp / "nested-busy")
        busy_nested_download(tmp / "nested-fixed", fixed=True)
        for workers in (1, 2, 8):
            for fixed in (False, True):
                busy_without_retries(tmp / f"exhausted-{workers}-{fixed}", workers, fixed)
        if "--large-admission" in sys.argv:
            busy_large_tree(tmp / "large-busy")
            busy_large_tree(tmp / "large-upload", upload=True)
            busy_desktop_selection(tmp / "large-files", upload=True, folder=False)
            busy_desktop_selection(tmp / "large-mixed", upload=False, folder=True)
            busy_lost_peer(tmp / "lost-peer")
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
