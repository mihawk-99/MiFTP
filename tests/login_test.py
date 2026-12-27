#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""A fresh site starts in the server's account folder, retaining explicit choices."""

import json
import logging
import os
from pathlib import Path
import subprocess
import tempfile
import time

from integrity_test import BINARY, FTPHandler, config_logging, server


def test_login(tmp):
    root = tmp / "server"
    inbox = root / 'My "shared" files'
    inbox.mkdir(parents=True)
    (inbox / "welcome.txt").write_text("hello")
    (root / "elsewhere").mkdir()
    events = []

    class Handler(FTPHandler):
        def on_login(self, username):
            self.fs.chdir(str(inbox))

        def ftp_MLSD(self, path):
            events.append(Path(path))
            super().ftp_MLSD(path)

    with server(root, Handler) as run:
        result = run("ls")
        assert result.returncode == 0 and "welcome.txt" in result.stdout, result
        assert events == [inbox], events
        args = result.args[:-1]
        assert args[0] == BINARY
        for n, (extra, expected) in enumerate([([], inbox), (["/"], root), (["/elsewhere"], root / "elsewhere")]):
            home = tmp / f"home-{n}"
            home.mkdir()
            env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / "config"),
                       XDG_CACHE_HOME=str(home / "cache"), XDG_DATA_HOME=str(home / "data"),
                       SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software",
                       DBUS_SESSION_BUS_ADDRESS=f"unix:path={home}/disabled", MIFTP_REDUCED_MOTION="1")
            saved = home / "config/miftp/quickconnect.json"
            child = subprocess.Popen([*args, "gui", *extra], env=env, cwd=Path(__file__).resolve().parents[1])
            try:
                end = time.monotonic() + 8
                while time.monotonic() < end and not saved.is_file():
                    assert child.poll() is None
                    time.sleep(.03)
                assert events[-1] == expected and saved.is_file(), events
                assert json.loads(saved.read_text())["remote"] == "/" + str(expected.relative_to(root)).removesuffix(".")
                assert "loopback" not in saved.read_text()
            finally:
                child.terminate()
                child.wait(timeout=5)
    print("PASS FTP login directory, escaped quotes, explicit root, custom folder and Quickconnect persistence")


if __name__ == "__main__":
    config_logging(level=logging.ERROR)
    with tempfile.TemporaryDirectory(prefix="miftp-login-") as temporary:
        test_login(Path(temporary))
