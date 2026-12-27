#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise desktop cut guards against generated data on a loopback site."""

import logging
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import warnings

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer


def run(root):
    local = root / "local"
    remote = root / "remote"
    for directory in ("files", "info"):
        (root / "xdg/Trash" / directory).mkdir(mode=0o700, parents=True)
    for base in (local, remote):
        for name in ("local-edit", "remote-edit"):
            (base / name).mkdir(parents=True)
            (base / name / "first").write_bytes(b"data")
            (base / name / "second").write_bytes(b"more")
        for name in ("last-check", "short-read"):
            (base / name).mkdir()
            (base / name / "file").write_bytes(b"data")
        (base / "cancel").mkdir()
        (base / "chain/dir").mkdir(parents=True)
        (base / "chain/dir/first").write_bytes(b"first")
        (base / "chain/second").write_bytes(b"second")
    for name in ("paste-copy", "paste-move"):
        folder = remote / name
        (folder / "src").mkdir(parents=True)
        (folder / "dst").mkdir()
        for leaf in ("first", "second"):
            (folder / "src" / leaf).write_text(leaf)
    (remote / "replacement").mkdir()
    (remote / "replacement/first").write_bytes(b"first")
    (remote / "cancel/stop").write_bytes(b"stop")
    (remote / "cancel/ready").write_bytes(b"ready")
    for name in ("blocked", "link-up", "link-down", "clean-up", "clean-down"):
        source, target = (local, remote) if name.endswith("-up") else (remote, local)
        (target / name).mkdir()
        inner = source / name / "folder/inner"
        inner.mkdir(parents=True)
        (inner / "data").write_bytes(b"data")
        (inner / "empty").mkdir()
        if name.startswith("link-"):
            (inner / "link").symlink_to("data")
    auth = DummyAuthorizer()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        auth.add_anonymous(str(remote), perm="elradfmwMT")
    edited = set()

    class Handler(FTPHandler):
        authorizer = auth
        readbacks = 0

        def ftp_MLSD(self, path):
            if Path(path) == remote / "blocked/folder/inner":
                self.respond("550 Folder unavailable.")
                return
            return super().ftp_MLSD(path)

        def ftp_LIST(self, path):
            if self.readbacks == 2 and "last-check" not in edited:
                item = local / "last-check/file"
                stamp = item.stat().st_mtime_ns
                item.write_bytes(b"edit")
                os.utime(item, ns=(stamp, stamp))
                edited.add("last-check")
            if Path(path) == remote / "blocked/folder/inner":
                self.respond("550 Folder unavailable.")
                return
            return super().ftp_LIST(path)

        def ftp_RNTO(self, path):
            if Path(path) == remote / "paste-move/dst/first":
                (remote / "paste-move/dst/second").write_text("late")
                edited.add("paste-move")
            return super().ftp_RNTO(path)

        def ftp_RETR(self, path):
            if Path(path) == remote / "short-read/file":
                # The source grew after the initial inventory. The server
                # still ends each short read with a positive completion.
                if "short-read" not in edited:
                    Path(path).write_bytes(b"data and more")
                    edited.add("short-read")
                return self.push_dtp_data(b"data", isproducer=False, cmd="RETR")
            if Path(path) == remote / "last-check/file":
                self.readbacks += 1
            if Path(path) == remote / "paste-copy/src/second":
                (remote / "paste-copy/dst/second").write_text("late")
                edited.add("paste-copy")
            if Path(path) == remote / "chain/second" and "chain" not in edited:
                (remote / "chain/dir").rename(remote / "original")
                (remote / "chain/dir").symlink_to(remote / "replacement", target_is_directory=True)
                edited.add("chain")
            for base, name in ((local, "local-edit"), (remote, "remote-edit")):
                if Path(path) == remote / name / "second" and name not in edited:
                    first = base / name / "first"
                    stamp = first.stat().st_mtime_ns
                    first.write_bytes(b"edit")
                    os.utime(first, ns=(stamp, stamp))
                    edited.add(name)
            return super().ftp_RETR(path)

    server = FTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
    thread.start()
    try:
        # GIO requires HOME and its Trash directory on the same mount.
        # Keep the compiler's package store available in the private home.
        cache = os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache"))
        env = dict(os.environ, HOME=str(root), XDG_CACHE_HOME=cache,
                   MIFTP_CUT_REVIEW_PORT=str(server.socket.getsockname()[1]),
                   MIFTP_CUT_REVIEW_ROOT=str(local), BLOOD_NO_VERDICT_CACHE="1",
                   XDG_DATA_HOME=str(root / "xdg"), GIO_USE_VFS="local",
                   DBUS_SESSION_BUS_ADDRESS="disabled:")
        result = subprocess.run(["blood", "test", "-k", "Cut review"], env=env,
                                cwd=Path(__file__).resolve().parents[1], timeout=120)
        assert edited == {"local-edit", "remote-edit", "chain", "paste-copy", "paste-move",
                          "last-check", "short-read"}, edited
        assert (local / "last-check/file").read_bytes() == b"edit"
        assert (remote / "last-check/file").read_bytes() == b"data"
        assert (local / "short-read/file").read_bytes() == b"data"
        assert (remote / "short-read/file").read_bytes() == b"data and more"
        pasted = {name: (remote / name / "dst/second").read_text()
                  for name in ("paste-copy", "paste-move")}
        assert pasted == {"paste-copy": "late", "paste-move": "late"}, pasted
        for name in pasted:
            folder = remote / name
            assert (folder / "dst/first").read_text() == "first", name
            assert (folder / "src/second").read_text() == "second", name
            assert not any(p.name.startswith(".miftp-") for p in (folder / "dst").iterdir())
        assert (remote / "original/first").read_bytes() == b"first"
        assert (remote / "replacement/first").read_bytes() == b"first"
        for base, name in ((local, "local-edit"), (remote, "remote-edit")):
            assert (base / name / "first").read_bytes() == b"edit"
        assert (remote / "cancel/stop").read_bytes() == b"stop"
        assert (remote / "cancel/ready").read_bytes() == b"ready"
        for name in ("blocked", "link-up", "link-down", "clean-up", "clean-down"):
            source, target = (local, remote) if name.endswith("-up") else (remote, local)
            original = source / name / "folder"
            if name.startswith("clean-"):
                assert not original.exists(), name
                assert (target / name / "folder/inner/data").read_bytes() == b"data"
                assert (target / name / "folder/inner/empty").is_dir()
            else:
                assert (original / "inner/data").read_bytes() == b"data"
        result.check_returncode()
    finally:
        server.close_all()
        thread.join(2)


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    scratchdir = Path(__file__).resolve().parents[1] / "build/.blood"
    scratchdir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="miftp-cut-review-", dir=scratchdir) as scratch:
        run(Path(scratch))
