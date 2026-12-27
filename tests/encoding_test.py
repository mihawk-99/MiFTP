#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise strict legacy filename conversions against disposable FTP servers."""

import logging
from pathlib import Path
import tempfile

from integrity_test import FTPHandler, config_logging, server


def run_case(tmp, codec, label, name):
    here = tmp / codec
    dest, root = here / "client", here / "server"
    dest.mkdir(parents=True)
    parent = root / name
    parent.mkdir(parents=True)
    src = parent / (name + ".txt")
    src.write_bytes(b"\x00\xffbinary")
    uploaded = dest / (name + ".new")
    uploaded.write_bytes(b"\x80test")
    stores = []

    class Handler(FTPHandler):
        encoding = codec
        unicode_errors = "strict"

        def ftp_STOR(self, path, mode="w"):
            stores.append(path)
            return super().ftp_STOR(path, mode)

    with server(root, Handler) as run:
        if codec == "cp1252":
            invalid = run("ls")
            assert invalid.returncode != 0 and "UTF-8" in invalid.stdout + invalid.stderr, invalid
        opts = ["--encoding", label]
        result = run(*opts, "ls")
        assert result.returncode == 0 and name in result.stdout, result
        result = run(*opts, "download", "/" + name, dest)
        assert result.returncode == 0, result
        assert (dest / name / src.name).read_bytes() == src.read_bytes()
        result = run(*opts, "upload", uploaded, "/" + name)
        assert result.returncode == 0 and (parent / uploaded.name).read_bytes() == uploaded.read_bytes(), result
        if codec != "gb18030":
            impossible = dest / "🦋.txt"
            impossible.write_bytes(b"must not be sent")
            before = list(stores)
            result = run(*opts, "upload", impossible, "/")
            assert result.returncode != 0 and stores == before and list(root.iterdir()) == [parent], result
        result = run("--encoding", "ISO-8859-1//IGNORE", "ls")
        assert result.returncode != 0 and "encoding" in (result.stdout + result.stderr).lower(), result
    print("PASS", codec, name)


if __name__ == "__main__":
    config_logging(level=logging.ERROR)
    with tempfile.TemporaryDirectory(prefix="miftp-charset-") as tmp:
        for args in (("cp1252", "windows-1252", "Café €"), ("latin-1", "latin1", "Français"),
                     ("cp850", "CP850", "Größe"), ("cp1251", "CP1251", "Привет"),
                     ("shift_jis", "SHIFT_JIS", "こんにちは"), ("gb18030", "GB18030", "文件"),
                     ("euc_kr", "EUC-KR", "한국어")):
            run_case(Path(tmp), *args)
