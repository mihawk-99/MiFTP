#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Guard the last rename against changes made during a file transfer."""

from contextlib import contextmanager
import logging
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Thread

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.log import config_logging
from pyftpdlib.servers import FTPServer

BINARY = Path(os.environ.get("MIFTP_BIN", Path(__file__).resolve().parents[1] / "miftp")).resolve()
EARLY, MIDDLE, LATE = 1420070400, 1577836800, 1767225600


def write(file, payload, stamp):
    file.write_bytes(payload)
    os.utime(file, (stamp, stamp))


class StrictUploadRace:
    """Edit one file during comparison, keeping the same size and mtime."""

    def __init__(self, source, folder, edit_stage):
        self.target = folder / source.name
        self.edit_stage = edit_stage
        self.stage = None
        self.edited = None
        self.stores = []
        self.data = b"A" * (256 * 1024 + 11)
        self.original = b"original"
        write(source, self.data, MIDDLE)
        write(self.target, self.original, EARLY)

    def edit(self, path):
        if self.edited is not None:
            return
        # Preserve the inode, size, mtime and both ends of the file.
        before = path.stat()
        with path.open("r+b") as stream:
            stream.seek(before.st_size // 2)
            stream.write(b"!")
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert path.stat().st_mtime_ns == before.st_mtime_ns
        payload = self.data if self.edit_stage else self.original
        middle = len(payload) // 2
        self.edited = payload[:middle] + b"!" + payload[middle + 1:]
        assert path.read_bytes() == self.edited

    def reading(self, path):
        if path.suffix == ".part":
            self.stage = path
        elif path == self.target and self.stage and self.edit_stage:
            self.edit(self.stage)

    def sent(self, path):
        # The old bytes have left the server, but the rename has not begun.
        if path == self.target and self.stage and not self.edit_stage:
            self.edit(self.target)

    def check(self):
        assert self.edited is not None, "Comparison was never reached"
        assert self.stores == [self.stage], self.stores
        assert self.target.read_bytes() == (self.original if self.edit_stage else self.edited)
        if self.edit_stage:
            assert self.stage.read_bytes() == self.edited
        elif self.stage.exists():
            assert self.stage.read_bytes() == self.data


@contextmanager
def server(root, handler):
    handler.authorizer = DummyAuthorizer()
    handler.authorizer.add_user("tester", "loopback", str(root), perm="elradfmwMT")
    srv = FTPServer(("127.0.0.1", 0), handler, ioloop=IOLoop())
    port = srv.socket.getsockname()[1]
    worker = Thread(target=srv.serve_forever, args=(.025,), daemon=True)
    worker.start()

    def run(*args):
        return subprocess.run([BINARY, "-H", "127.0.0.1", "-P", str(port), "-u", "tester",
                               "-p", "loopback", "-q", "--timeout", "3", "--retries", "0", *args],
                              capture_output=True, text=True, timeout=10)
    try:
        yield run
    finally:
        srv.close_all()
        worker.join(2)
        assert not worker.is_alive()


def check(root, case):
    here = root / case
    remote, local = here / "server", here / "client"
    remote.mkdir(parents=True)
    local.mkdir()
    source, target = local / "report", remote / "report"
    write(source, b"source", MIDDLE)
    write(target, b"before", EARLY)

    class Handler(FTPHandler):
        def ftp_MDTM(self, path):
            if case == "invalid-date" and path == str(target):
                self.respond("213 20191340010203")
            else:
                super().ftp_MDTM(path)

        def ftp_STOR(self, path, mode="w"):
            if case == "changed-remote":
                write(target, b"edited", LATE)
            if case == "changed-source":
                write(source, b"change", LATE)
            return super().ftp_STOR(path, mode)

        def ftp_RETR(self, path):
            if case in ("changed-local", "created-local"):
                write(source, b"edited", LATE)
            return super().ftp_RETR(path)

    with server(remote, Handler) as run:
        if case == "invalid-date":
            write(target, b"edited", LATE)
        if case in ("invalid-date", "changed-remote", "changed-source"):
            result = run("--newer", "upload", source, "/")
            expected = b"before" if case == "changed-source" else b"edited"
            assert target.read_bytes() == expected, result
        else:
            write(target, b"server", MIDDLE)
            source.unlink()
            if case == "changed-local":
                write(source, b"before", EARLY)
            if case == "dangling-link":
                source.symlink_to("missing")
            result = run("--newer", "download", "/report", local)
            if case == "dangling-link":
                assert source.is_symlink() and not (local / "missing").exists(), result
            else:
                assert source.read_bytes() == b"edited", result
        assert result.returncode == 1 or (case == "invalid-date" and "skipped=1" in result.stdout), result
        assert not list(local.glob("*.part")) and not list(remote.glob("*.part"))


if __name__ == "__main__":
    config_logging(level=logging.ERROR)
    errors = []
    with tempfile.TemporaryDirectory(prefix="miftp-integrity-") as temp:
        for name in ("invalid-date", "changed-remote", "changed-source", "changed-local", "created-local", "dangling-link"):
            try:
                check(Path(temp), name)
                print("PASS", name)
            except AssertionError as exc:
                print("FAIL", name, exc)
                errors.append(name)
    assert not errors, errors
