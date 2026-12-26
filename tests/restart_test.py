#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Restart a headless desktop against a temporary loopback FTP server."""

import json
import logging
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import warnings

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

BINARY = Path(__file__).resolve().parents[1] / "miftp"
OLD = b"previous contents"
SIZE = 6 * 1024 * 1024


def wait_for(child, check, description, timeout=15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if child.poll() is not None:
            raise AssertionError(f"MiFTP exited with {child.returncode} before {description}")
        if check():
            return
        time.sleep(.02)
    raise AssertionError(f"Timed out waiting for {description}")


def stop(child, crash=False):
    if child.poll() is None:
        if crash:
            child.kill()
        else:
            child.terminate()
        try:
            child.wait(5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
            raise


def integration(root):
    local, remote = root / "local", root / "remote"
    queue = root / "config/miftp/queue.json"
    for directory in (local, remote, queue.parent):
        directory.mkdir(parents=True)
    offsets = []
    listings, reads = [], []
    auth = DummyAuthorizer()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        auth.add_anonymous(str(remote), perm="elradfmwMT")

    class Handler(FTPHandler):
        authorizer = auth

        def ftp_MLSD(self, path):
            listings.append(Path(path))
            return super().ftp_MLSD(path)

        def ftp_RETR(self, path):
            reads.append(Path(path))
            return super().ftp_RETR(path)

        def ftp_REST(self, arg):
            offsets.append(int(arg))
            return super().ftp_REST(arg)

    server = FTPServer(("127.0.0.1", 0), Handler)
    port = server.socket.getsockname()[1]
    thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
    thread.start()
    env = dict(os.environ, HOME=str(root), XDG_CONFIG_HOME=str(root / "config"),
               XDG_CACHE_HOME=str(root / "cache"), XDG_DATA_HOME=str(root / "data"),
               SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software",
               MIFTP_REDUCED_MOTION="1", DBUS_SESSION_BUS_ADDRESS="disabled:")

    def start(*args):
        return subprocess.Popen([BINARY, "-H", "127.0.0.1", "-P", str(port),
                                 "-j", "3", "--no-turbo", *args, "gui", "/"], env=env)

    def saved():
        return json.loads(queue.read_text())["rows"]

    def row(upload, name):
        return dict(host="127.0.0.1", port=port, user="anonymous", protocol="ftp",
                    upload=upload, local=str(local / name), remote="/" + name, size=SIZE,
                    priority=2, paused=False, started=True, outcome=0, verify=True, policy="resume")

    def partial(folder):
        return list(folder.glob(".miftp-*.part"))

    def copying():
        return all(len(parts) == 1 and len(OLD) < parts[0].stat().st_size < SIZE
                   for parts in [partial(local), partial(remote)])

    try:
        for corrupt in [False, True]:
            (local / "up").write_bytes(os.urandom(SIZE))
            (remote / "down").write_bytes(os.urandom(SIZE))
            (local / "down").write_bytes(OLD)
            (remote / "up").write_bytes(OLD)
            queue.write_text(json.dumps(dict(version=1, paused=False,
                                             rows=[row(True, "up"), row(False, "down")])))
            child = start("--upload-limit", "2048", "--download-limit", "2048")
            try:
                wait_for(child, copying, "simultaneous partial uploads and downloads")
            finally:
                stop(child, crash=True)

            pending = saved()
            assert len(pending) == 2 and all(r["stage_id"] and r["verify"] for r in pending), pending
            assert (local / "down").read_bytes() == (remote / "up").read_bytes() == OLD
            parts = partial(local) + partial(remote)
            assert len(parts) == 2
            lengths = [p.stat().st_size for p in parts]
            assert all(0 < n < SIZE for n in lengths), lengths
            if corrupt:
                for part in parts:
                    with part.open("r+b") as stream:
                        value = stream.read(1)[0]
                        stream.seek(0)
                        stream.write(bytes([value ^ 1]))
            offsets.clear()
            child = start()
            try:
                wait_for(child, lambda: len(saved()) == 2 and all(r["outcome"] == 1 for r in saved()),
                         "both transfers in successful history")
            finally:
                stop(child)
            assert sorted(offsets) == sorted(lengths), (offsets, lengths)
            assert not partial(local) and not partial(remote)
            for name in ("up", "down"):
                assert (local / name).read_bytes() == (remote / name).read_bytes()
            print("PASS", "damaged prefixes detected and replaced" if corrupt else
                  "resumed both directions from persisted offsets", lengths)
        source = remote / "tree"
        (source / "nested").mkdir(parents=True)
        for n in range(32):
            parent = source if n % 2 else source / "nested"
            (parent / f"{n}.bin").write_bytes(bytes([n]) * 131072)
        queue.write_text(json.dumps(dict(version=1, rows=[row(False, "tree")])))
        child = start("--download-limit", "768")
        try:
            def checkpointed():
                saved_row = saved()[0]
                files = saved_row.get("children", [])
                return (saved_row.get("scanned") and not saved_row.get("remaining_dirs") and
                        len(files) == 32 and 0 < sum(f["outcome"] == 1 for f in files) < 32)

            wait_for(child, checkpointed, "completed child checkpoints during a folder transfer")
        finally:
            stop(child, crash=True)
        completed = {source / f["name"] for f in saved()[0]["children"] if f["outcome"] == 1}
        listings.clear()
        reads.clear()
        child = start()
        try:
            wait_for(child, lambda: saved()[0]["outcome"] == 1, "restored folder completion")
        finally:
            stop(child)
        assert not completed.intersection(reads), completed.intersection(reads)
        assert source not in listings and source / "nested" not in listings, listings
        assert len(saved()[0]["children"]) == 32
        assert not list(local.rglob(".miftp-*.part"))
        for f in source.rglob("*.bin"):
            assert f.read_bytes() == (local / "tree" / f.relative_to(source)).read_bytes()
        print("PASS restored folder without relisting or rereading", len(completed), "completed children")
    finally:
        server.close_all()
        thread.join(2)


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    with tempfile.TemporaryDirectory(prefix="miftp-restart-") as scratch:
        integration(Path(scratch))
