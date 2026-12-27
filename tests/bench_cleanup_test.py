#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Run the optimized bench command against a disposable loopback FTP server."""

import logging
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

BINARY = Path(os.environ.get("MIFTP_BIN", Path(__file__).resolve().parents[1] / "miftp")).resolve()
OTHER = b"x" * (1024 * 1024)
LIST_ONLY = ("MLST", "MLSD", "SIZE")


class BenchCleanup(unittest.TestCase):
    def run_bench(self, scenario, without=()):
        with tempfile.TemporaryDirectory(prefix="miftp-bench-") as home:
            scratch = Path(home, "client")
            remote = Path(home, "server")
            scratch.mkdir()
            remote.mkdir()
            uploaded = []
            changed = []
            reads = []
            deletes = []

            def replace(path, identical=False):
                # Keep the original size and timestamp, including subsecond precision.
                stamp = path.stat().st_mtime_ns
                if scenario == "inplace":
                    path.write_bytes(OTHER)
                    os.utime(path, ns=(stamp, stamp))
                else:
                    new = path.with_name("other")
                    new.write_bytes(path.read_bytes() if identical else OTHER)
                    os.utime(new, ns=(stamp, stamp))
                    new.replace(path)
                changed.append((path, path.stat().st_ino, path.read_bytes()))

            class Handler(FTPHandler):
                authorizer = DummyAuthorizer()

                def on_login(self, username):
                    if scenario == "download" and reads and not changed:
                        for obj in scratch.glob(".miftp-*.part"):
                            if obj != uploaded[0]:
                                replace(obj)

                def ftp_RNTO(self, path):
                    result = super().ftp_RNTO(path)
                    uploaded.extend(scratch.glob(".miftp-*.part"))
                    if scenario == "local" and uploaded:
                        replace(uploaded[0])
                    return result

                def ftp_RETR(self, path):
                    reads.append(Path(path))
                    if (scenario == "denied" and len(reads) == 1) or (scenario == "unverified" and len(reads) == 2):
                        self.respond("550 Test interruption")
                        return
                    return super().ftp_RETR(path)

                def on_file_sent(self, path):
                    if scenario == "late" and len(reads) == 2:
                        replace(Path(path))
                    if scenario in ("remote", "identical", "inplace") and len(reads) == 1:
                        replace(Path(path), scenario == "identical")

                def ftp_DELE(self, path):
                    deletes.append(Path(path))
                    return super().ftp_DELE(path)

            Handler.proto_cmds = {k: v for k, v in Handler.proto_cmds.items() if k not in without}
            Handler.authorizer.add_user("bench", "temporary", str(remote), perm="elradfmwMT")
            server = FTPServer(("127.0.0.1", 0), Handler)
            thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
            thread.start()
            try:
                result = subprocess.run(
                    [BINARY, "-H", "127.0.0.1", "-P", str(server.socket.getsockname()[1]),
                     "-u", "bench", "-p", "temporary", "--retries", "0", "-q", "bench", "/", "1"],
                    env=dict(os.environ, HOME=home, TMPDIR=str(scratch)), cwd=home,
                    capture_output=True, text=True, timeout=15)
            finally:
                server.close_all()
                thread.join(timeout=2)
            if scenario == "unverified":
                self.assertEqual(len(reads), 2, result)
                self.assertEqual(deletes, [])
                self.assertEqual(list(remote.iterdir()), [reads[0]])
                self.assertIn(reads[0].name, result.stderr)
                self.assertEqual(list(scratch.iterdir()), [])
                self.assertNotEqual(result.returncode, 0, result)
                return
            if scenario in ("local", "download", "remote", "identical", "inplace", "late"):
                self.assertEqual(len(changed), 1, result)
                path, inode, data = changed[0]
                self.assertTrue(path.exists(), f"Benchmark deleted replacement {path}: {result}")
                self.assertEqual(path.stat().st_ino, inode)
                self.assertTrue(path.read_bytes() == data)
                self.assertNotIn(path, deletes)
                self.assertIn(path.name, result.stderr)
            else:
                self.assertEqual(len(deletes), 1, result)
            self.assertEqual(set(remote.iterdir()) | set(scratch.iterdir()), {p for p, _, _ in changed}, result)
            if scenario == "normal":
                self.assertEqual(result.returncode, 0, result)
                self.assertIn("SHA-256 check: PASS", result.stdout)
            else:
                self.assertNotEqual(result.returncode, 0, result)

    def test_replacement_after_download(self):
        self.run_bench("remote")

    def test_same_bytes_different_unique(self):
        for without in ((), ("MLSD",)):
            with self.subTest(without=without):
                self.run_bench("identical", without)

    def test_replaced_local_source(self):
        self.run_bench("local")

    def test_replaced_local_download(self):
        self.run_bench("download")

    def test_in_place_remote_change(self):
        for without in ((), LIST_ONLY):
            with self.subTest(without=without):
                self.run_bench("inplace", without)

    def test_replacement_during_cleanup_readback(self):
        self.run_bench("late")

    def test_refused_cleanup_readback(self):
        self.run_bench("unverified")

    def test_interrupted_download(self):
        self.run_bench("denied")

    def test_ordinary_and_list_only_servers(self):
        for without in ((), LIST_ONLY):
            with self.subTest(without=without):
                self.run_bench("normal", without)


if __name__ == "__main__":
    logging.disable(logging.INFO)
    unittest.main()
