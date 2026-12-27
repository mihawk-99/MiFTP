#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise repeatable sync on a disconnected/restarted private desktop."""

from contextlib import contextmanager
import json
import logging
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.log import config_logging
from pyftpdlib.servers import FTPServer

from integrity_test import EARLY, LATE, MIDDLE, write
from restart_test import BINARY, stop, wait_for


def run(root):
    client, server = root / "local", root / "remote"
    config = root / "config/miftp"
    for folder in (client / "notes", server / "pub/other", config):
        folder.mkdir(parents=True)
    remote = server / "pub"
    saved = config / "sync.json"
    queue = config / "queue.json"
    visits = []
    work, mirror = root / "work", server / "mirror"
    write(client / "notes/page", b"upload", MIDDLE)
    write(remote / "other/edition", b"download", MIDDLE)
    write(client / "both", b"before", EARLY)
    write(remote / "both", b"revised", LATE)
    write(client / "unsettled", b"small", MIDDLE)
    write(remote / "unsettled", b"conflict", MIDDLE)
    (client / "skip.tmp").write_bytes(b"filtered")
    (client / ".private").write_bytes(b"hidden")
    (client / "unrelated").mkdir()
    (client / "alias").symlink_to("notes", target_is_directory=True)

    class Handler(FTPHandler):
        def ftp_MLSD(self, path):
            # The local scan has finished. Simulate a save that retains
            # the inode, length and modification time of both local files.
            if Path(path) == mirror and mirror not in visits:
                write(work / "incoming", b"edit", EARLY)
                write(work / "outgoing", b"edit", LATE)
            visits.append(Path(path))
            return super().ftp_MLSD(path)

    Handler.authorizer = DummyAuthorizer()
    Handler.authorizer.add_user("repeat", "generated", str(server), perm="elradfmwMT")
    srv = FTPServer(("127.0.0.1", 0), Handler, ioloop=IOLoop())
    port = srv.socket.getsockname()[1]
    thread = threading.Thread(target=srv.serve_forever, args=(.025,), daemon=True)
    thread.start()
    env = dict(os.environ, HOME=str(root), XDG_CONFIG_HOME=str(config.parent),
               XDG_CACHE_HOME=str(root / "cache"), XDG_DATA_HOME=str(root / "data"),
               XDG_RUNTIME_DIR=str(root), SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software",
               MIFTP_REDUCED_MOTION="1", DBUS_SESSION_BUS_ADDRESS="disabled:")

    @contextmanager
    def open_client():
        cmd = [BINARY, "-H", "127.0.0.1", "-P", str(port), "-u", "repeat", "-p", "generated",
               "-j", "3", "--exclude", "*.tmp", "gui", "/"]
        proc = subprocess.Popen(cmd, env=env, cwd=root)
        try:
            yield proc
        finally:
            stop(proc)

    def finished(count):
        if not queue.is_file():
            return False
        rows = json.loads(queue.read_text())["rows"]
        return len(rows) >= count and all(row["outcome"] == 1 for row in rows)

    def rules():
        return json.loads(saved.read_text())["items"]

    rule = dict(protocol="ftp", host="127.0.0.1", user="repeat", port=port, encoding="UTF-8",
                local=str(client), remote="/pub", minutes=5, next=1, checksum=True)
    # These must stay dormant even when the transfer site is open.
    other = dict(rule, user="unrelated", remote="/other-account")
    paused = dict(rule, enabled=False, remote="/paused")
    saved.write_text(json.dumps(dict(version=1, items=[other, paused, rule])))
    try:
        with open_client() as child:
            wait_for(child, lambda: (remote / "notes/page").exists() and (client / "other/edition").exists()
                     and finished(5), "both directions of the missing-only sync")
            assert (remote / "notes/page").read_bytes() == b"upload"
            assert (client / "other/edition").read_bytes() == b"download"
            assert (client / "both").read_bytes() == b"before"
            assert (remote / "both").read_bytes() == b"revised"
            assert (remote / "unrelated").is_dir()
            assert not any((remote / leaf).exists() for leaf in ("skip.tmp", ".private", "alias"))
            assert rules()[0]["next"] == rules()[1]["next"] == 1
            assert rules()[2]["next"] > time.time() + 270
            assert "generated" not in saved.read_text()
        print("PASS overdue two-way sync, saved deadlines, exclusions and new-only safeguards")

        (client / "local-after").write_bytes(b"local")
        (remote / "remote-after").write_bytes(b"remote")
        visits.clear()
        with open_client() as child:
            wait_for(child, lambda: server in visits, "initial listing on reconnect")
            time.sleep(1.5)
            assert remote not in visits and not (client / "remote-after").exists(), visits
        print("PASS reconnect does not repeat a completed interval")

        plan = rules()
        plan[2].update(next=1, direction="download", new_only=False)
        saved.write_text(json.dumps(dict(version=1, items=plan)))
        with open_client() as child:
            wait_for(child, lambda: (client / "remote-after").exists() and (client / "both").read_bytes() == b"revised"
                     and finished(7), "one-way update")
            assert (client / "unsettled").read_bytes() == b"small"
            assert (remote / "unsettled").read_bytes() == b"conflict"
            assert (client / "local-after").read_bytes() == b"local"
            assert not (remote / "local-after").exists()
            assert not (server / "paused").exists() and not (server / "other-account").exists()
        print("PASS directional updates preserve conflicting files and never delete the other side")

        work.mkdir()
        mirror.mkdir()
        for name, stamp in (("incoming", EARLY), ("outgoing", LATE)):
            write(work / name, b"home", stamp)
            write(mirror / name, b"away", MIDDLE)
        pair = dict(rule, local=str(work), remote="/mirror", checksum=False, new_only=False)
        saved.write_text(json.dumps(dict(version=1, items=[pair])))

        def outcomes():
            return {row["remote"]: row["outcome"] for row in json.loads(queue.read_text())["rows"]
                    if row["remote"].startswith("/mirror/")}

        with open_client() as child:
            wait_for(child, lambda: len(outcomes()) == 2 and all(outcomes().values()), "compared edits")
            for name in ("incoming", "outgoing"):
                assert (work / name).read_bytes() == b"edit", (name, outcomes())
                assert (mirror / name).read_bytes() == b"away", (name, outcomes())
            assert outcomes() == {"/mirror/incoming": 4, "/mirror/outgoing": 4}
        print("PASS two-way metadata sync stops after same-length local saves with restored timestamps")
    finally:
        srv.close_all()
        thread.join(2)
        assert not thread.is_alive()


if __name__ == "__main__":
    config_logging(level=logging.ERROR)
    with tempfile.TemporaryDirectory(prefix="miftp-repeat-") as d:
        run(Path(d))
