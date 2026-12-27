#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Check restored timers against the actual desktop queue and a loopback server."""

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

from restart_test import BINARY, stop, wait_for


def integration(root):
    local, remote = root / "local", root / "remote"
    journal = root / "config/miftp/queue.json"
    for directory in (local, remote, journal.parent):
        directory.mkdir(parents=True)
    for leaf in ("ready", "later", "manual"):
        (remote / leaf).write_text(leaf)
    (local / "folder").mkdir()
    (local / "folder/file").write_text("upload")
    requests = []
    auth = DummyAuthorizer()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        auth.add_anonymous(str(remote), perm="elradfmwMT")

    class Handler(FTPHandler):
        authorizer = auth

        def ftp_RETR(self, path):
            requests.append((Path(path).name, time.time()))
            return super().ftp_RETR(path)

        def ftp_STOR(self, path, mode="w"):
            requests.append(("upload", time.time()))
            return super().ftp_STOR(path, mode)

    server = FTPServer(("127.0.0.1", 0), Handler)
    port = server.socket.getsockname()[1]
    thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
    thread.start()
    env = dict(os.environ, HOME=str(root), XDG_CONFIG_HOME=str(root / "config"),
               XDG_CACHE_HOME=str(root / "cache"), XDG_DATA_HOME=str(root / "data"),
               XDG_RUNTIME_DIR=str(root), SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software",
               MIFTP_REDUCED_MOTION="1", DBUS_SESSION_BUS_ADDRESS="disabled:")

    def row(name):
        item = dict(host="127.0.0.1", port=port, user="anonymous", protocol="ftp",
                    upload=name == "folder", local=str(local / name), remote="/" + name,
                    priority=1 if name == "ready" else 3, paused=name != "ready",
                    started=False, size=0, outcome=0, policy="overwrite")
        if item["paused"]:
            item["schedule"] = dict(start_utc=due, paused=name == "manual")
        return item

    def start():
        return subprocess.Popen([BINARY, "-H", "127.0.0.1", "-P", str(port),
                                 "-j", "2", "--no-turbo", "gui", "/"], env=env)

    def rows():
        return {r["remote"]: r for r in json.loads(journal.read_text())["rows"]}

    try:
        due = int(time.time()) + 6
        pending = [row(n) for n in ("later", "manual", "folder", "ready")]
        journal.write_text(json.dumps(dict(version=1, rows=pending)))
        child = start()
        try:
            wait_for(child, lambda: rows()["/ready"]["outcome"] == 1, "independent transfer")
            assert time.time() < due and [name for name, _ in requests] == ["ready"], requests
            assert rows()["/later"]["schedule"]["start_utc"] == due
        finally:
            stop(child, crash=True)

        child = start()
        try:
            wait_for(child, lambda: rows()["/later"]["outcome"] and rows()["/folder"]["outcome"],
                     "the timed upload and download")
            saved = rows()
            assert saved["/later"]["outcome"] == saved["/folder"]["outcome"] == 1, saved
            assert saved["/manual"]["paused"] and not saved["/manual"]["outcome"]
            assert sorted(name for name, _ in requests) == ["later", "ready", "upload"], requests
            assert all(at >= due for name, at in requests if name != "ready"), requests
            assert (local / "later").read_text() == "later"
            assert (remote / "folder/file").read_text() == "upload"
            assert not (local / "manual").exists()
        finally:
            stop(child)
    finally:
        server.close_all()
        thread.join(2)


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    with tempfile.TemporaryDirectory(prefix="miftp-schedule-") as scratch:
        integration(Path(scratch))
    print("PASS scheduled upload and download survive restart, unrelated work runs first and manual pause holds")
