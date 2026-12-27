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


def failed_metadata(tmp, step, replacement):
    """Do not reuse a name that changed while finishing a successful STOR."""
    local = tmp / step / ("new" if replacement else "same")
    remote = local / "remote"
    remote.mkdir(parents=True)
    src, target = local / "report", remote / "report"
    write(src, b"client", MIDDLE)
    write(target, b"server", LATE)
    target.chmod(0o600)
    names, changed, reads = [], [], []

    class Handler(FTPHandler):
        def on_file_received(self, path):
            names.append(Path(path))
            Path(path).chmod(0o644)

        def refuse(self):
            changed.append(names[0])
            if replacement and step != "during-check":
                copy = remote / "editor"
                write(copy, b"edited", MIDDLE)
                copy.replace(names[0])
            self.respond("451 Unable to finish metadata.")

        def ftp_MFMT(self, path, timeval):
            if step in ("MFMT", "during-check") and not changed:
                return self.refuse()
            return super().ftp_MFMT(path, timeval)

        def ftp_SITE_CHMOD(self, path, mode):
            if step == "CHMOD" and not changed:
                return self.refuse()
            return super().ftp_SITE_CHMOD(path, mode)

        def ftp_RETR(self, path):
            reads.append(Path(path))
            if step == "during-check" and replacement:
                # The download can finish from the old descriptor even
                # though a replacement already owns its former name.
                current = Path(path)
                data = current.read_bytes()
                copy = remote / "editor"
                write(copy, b"edited", int(current.stat().st_mtime))
                copy.chmod(current.stat().st_mode & 0o777)
                copy.replace(current)
                return self.push_dtp_data(data, isproducer=False, cmd="RETR")
            return super().ftp_RETR(path)

        def ftp_RNTO(self, path):
            if step == "RNTO" and not changed:
                self._rnfr = None
                return self.refuse()
            return super().ftp_RNTO(path)

    with server(remote, Handler) as run:
        result = run("--retries", "1", "upload", src, "/")
    assert changed and changed == names[:1], (step, result)
    if replacement:
        assert result.returncode and len(names) == 1, (step, result)
        if step == "during-check":
            assert reads == changed
        assert target.read_bytes() == b"server" and target.stat().st_mtime == LATE, result
        assert changed[0].read_bytes() == b"edited", result
        assert set(remote.iterdir()) == {target, changed[0]}
    else:
        assert result.returncode == 0 and len(names) == 2, (step, result)
        assert target.read_bytes() == b"client" and target.stat().st_mtime == MIDDLE, result
        assert set(remote.iterdir()) == {target}
    assert target.stat().st_mode & 0o777 == 0o600
    print("PASS", step, "preserves replacement" if replacement else "retries unchanged upload")


def refused_through_link(tmp, local_link):
    """A moved folder can keep the same child, size, time and MLST Unique."""
    root = tmp / ("redirect-local" if local_link else "redirect-remote")
    local, remote = root / "local", root / "server"
    folder = remote / "folder"
    local.mkdir(parents=True)
    folder.mkdir(parents=True)
    src, target = local / "report", folder / "report"
    write(src, b"client", MIDDLE)
    write(target, b"server", LATE)
    stages = []

    class Handler(FTPHandler):
        def ftp_MFMT(self, path, timeval):
            stages.append(Path(path))
            self.respond("451 Cannot update timestamp.")

        def ftp_RETR(self, path):
            data = Path(path).read_bytes()
            parent = local if local_link else folder
            moved = parent.with_name("moved")
            parent.rename(moved)
            parent.symlink_to(moved, target_is_directory=True)
            self.push_dtp_data(data, isproducer=False, cmd="RETR")

    with server(remote, Handler) as run:
        result = run("upload", src, "/folder")
    assert result.returncode and len(stages) == 1, result
    assert (local if local_link else folder).is_symlink()
    assert target.read_bytes() == b"server"
    assert stages[0].exists() and stages[0].read_bytes() == b"client", result
    print("PASS declined cleanup after", "local" if local_link else "remote", "folder redirection")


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
        for step in ("MFMT", "CHMOD", "RNTO", "during-check"):
            for replacement in (False, True):
                try:
                    failed_metadata(Path(tmp), step, replacement)
                except AssertionError as exc:
                    errors.append((step, replacement))
                    print("FAIL", step, replacement, exc)
        for local_link in (False, True):
            try:
                refused_through_link(Path(tmp), local_link)
            except AssertionError as exc:
                errors.append(("redirect", local_link))
                print("FAIL redirect", local_link, exc)
    assert not errors, errors
