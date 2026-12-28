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


def test_relative_commands(tmp):
    # A guessed root could target a different item with the same name.
    root, local = tmp / "folders", tmp / "local"
    inbox = root / "inbox"
    inbox.mkdir(parents=True)
    local.mkdir()
    source = local / "send"
    target = local / "report"
    source.write_bytes(b"copy")
    failures = []

    class Handler(FTPHandler):
        def on_login(self, username):
            self.fs.chdir(str(inbox))

        def ftp_PWD(self, line):
            if refused:
                return self.respond(f"{refused} Not implemented.")
            return super().ftp_PWD(line)

    with server(root, Handler) as run:
        for refused in (500, 502, 504, None):
            for parent, data in ((root, b"root"), (inbox, b"mine")):
                for name in ("report", "remove"):
                    (parent / name).write_bytes(data)
            target.write_bytes(b"home")
            for args in (("download", "report", local), ("rm", "remove"),
                         ("mkdir", f"new-{refused}"), ("upload", source, ".")):
                result = run(*args)
                if bool(result.returncode) != bool(refused):
                    failures.append((refused, args, result))
            expected = b"home" if refused else b"mine"
            good = (target.read_bytes() == expected
                    and (root / "remove").is_file()
                    and (inbox / "remove").exists() == bool(refused)
                    and not (root / f"new-{refused}").exists()
                    and (inbox / f"new-{refused}").is_dir() == (not refused)
                    and not (root / "send").exists()
                    and (inbox / "send").is_file() == (not refused))
            if not good:
                failures.append((refused, target.read_bytes(), list(root.iterdir()), list(inbox.iterdir())))
            if refused:
                # Absolute names do not require PWD, even for a restricted account.
                result = run("download", "/inbox/report", local)
                assert result.returncode == 0 and target.read_bytes() == b"mine", result
    assert not failures, failures
    assert (inbox / "send").read_bytes() == source.read_bytes()
    print("PASS relative commands respect the confirmed login folder and never guess the root")


def test_interrupted_pwd(tmp):
    root = tmp / "login-retry"
    local = tmp / "retry-local"
    inbox = root / "inbox"
    inbox.mkdir(parents=True)
    local.mkdir()
    (root / "report").write_bytes(b"root")
    (inbox / "report").write_bytes(b"mine")
    target = local / "report"
    attempts = []

    class Handler(FTPHandler):
        def on_login(self, username):
            self.fs.chdir(str(inbox))

        def ftp_PWD(self, line):
            attempts.append(self.remote_port)
            if len(attempts) == 1:
                self.close()
                return
            return super().ftp_PWD(line)

    with server(root, Handler) as run:
        for retries in (0, 1):
            attempts.clear()
            target.write_bytes(b"home")
            result = run("--retries", str(retries), "download", "report", local)
            assert bool(result.returncode) == (not retries), result
            assert len(set(attempts)) == retries + 1, attempts
            assert target.read_bytes() == (b"mine" if retries else b"home")
    print("PASS relative downloads retry a lost PWD within the configured limit")


if __name__ == "__main__":
    config_logging(level=logging.ERROR)
    with tempfile.TemporaryDirectory(prefix="miftp-login-") as temporary:
        test_login(Path(temporary))
        test_relative_commands(Path(temporary))
        test_interrupted_pwd(Path(temporary))
