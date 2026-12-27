#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Destructive operations must not start until every subfolder is readable."""

import logging
import tempfile
from pathlib import Path

from integrity_test import FTPHandler, config_logging, server


def check(root, requested):
    folder = root / "reports"
    folder.mkdir()
    hidden = folder / "zeta"
    hidden.mkdir()
    (folder / "alpha").write_text("first file")
    (hidden / "inside").write_text("second file")
    attempted = []

    class Handler(FTPHandler):
        def ftp_MLSD(self, path):
            if Path(path) == hidden:
                self.push_dtp_data(b"unsupported row\r\n", cmd="MLSD")
            elif Path(path) == folder:
                self.push_dtp_data(b"type=file;size=10; alpha\r\ntype=dir; zeta\r\n", cmd="MLSD")
            else:
                super().ftp_MLSD(path)

        def ftp_DELE(self, path):
            attempted.append(path)
            return super().ftp_DELE(path)

        def ftp_RMD(self, path):
            attempted.append(path)
            return super().ftp_RMD(path)

    with server(root, Handler) as run:
        result = run("rm", requested)
        assert result.returncode == 1, result
        assert not attempted, (requested, attempted)
        assert (folder / "alpha").read_text() == "first file"
        assert (hidden / "inside").read_text() == "second file"
        print("PASS no partial deletion for", requested)


if __name__ == "__main__":
    config_logging(level=logging.ERROR)
    for path in ("/reports", "/", ".", "/reports/..", "/reports/../reports"):
        with tempfile.TemporaryDirectory(prefix="miftp-delete-") as temp:
            check(Path(temp), path)
