#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""An advertised metadata feature must work or fail before publication."""
import logging
from pathlib import Path
import tempfile

from integrity_test import FTPHandler, config_logging, server, write, MIDDLE, LATE


def check(tmp, case):
    local, remote = tmp / case / "client", tmp / case / "server"
    remote.mkdir(parents=True)
    local.mkdir()
    src, target = local / "account", remote / "account"
    stamp = {"epoch": 0, "pre-epoch": -86400}.get(case, MIDDLE)
    write(src, b"before", stamp)
    write(target, b"remote", LATE)
    src.chmod(0o600)
    mutations = []

    class Handler(FTPHandler):
        def ftp_MFMT(self, path, timeval):
            if case in ("denied", "no-preserve"):
                self.respond("550 Timestamp denied.")
            else:
                return super().ftp_MFMT(path, timeval)

        def ftp_STOR(self, path, mode="w"):
            if case.startswith("appeared") and not mutations:
                write(target, b"edited", LATE)
            mutations.append(path)
            return super().ftp_STOR(path, mode)

        def ftp_MLST(self, path):
            if case == "appeared-denied" and path == str(target):
                self.respond("550 Permission denied.")
                return
            return super().ftp_MLST(path)

        def ftp_SIZE(self, path):
            if case.startswith("appeared") and path == str(target):
                self.respond("550 Access denied.")
                return
            return super().ftp_SIZE(path)

    with server(remote, Handler) as run:
        if case == "private":
            result = run("download", "/account", local)
            assert result.returncode == 0 and src.read_bytes() == b"remote", result
            assert src.stat().st_mode & 0o777 == 0o600, (oct(src.stat().st_mode), result)
        elif case.startswith("appeared"):
            target.unlink()
            result = run("--newer", "upload", src, "/")
            assert mutations and target.read_bytes() == b"edited" and result.returncode, result
        else:
            options = ["--no-preserve-time"] if case == "no-preserve" else []
            result = run(*options, "upload", src, "/")
            if case == "denied":
                assert result.returncode != 0 and target.read_bytes() == b"remote", result
                assert "modification time" in result.stderr.lower(), result
            else:
                assert result.returncode == 0 and target.read_bytes() == b"before", result
                if not options:
                    assert target.stat().st_mtime == stamp, (target.stat().st_mtime, result)
        assert set(remote.iterdir()) == {target} and set(local.iterdir()) == {src}, result


if __name__ == "__main__":
    config_logging(level=logging.ERROR)
    errors = []
    with tempfile.TemporaryDirectory(prefix="miftp-metadata-") as tmp:
        for case in ("epoch", "pre-epoch", "private", "denied", "no-preserve", "appeared", "appeared-denied"):
            try:
                check(Path(tmp), case)
                print("PASS", case)
            except AssertionError as exc:
                errors.append(case)
                print("FAIL", case, exc)
    assert not errors, errors
