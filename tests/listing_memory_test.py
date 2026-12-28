# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Measure the Linux FTP client's peak RSS while checking generated directory listings."""

import argparse
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.log import config_logging
from pyftpdlib.servers import FTPServer


class Listing:
    """Generate bounded blocks without storing the full listing on the server."""
    def __init__(self, count, machine, reverse=False):
        self.count, self.machine, self.reverse = count, machine, reverse
        self.offset = 0

    def more(self):
        start, self.offset = self.offset, min(self.count, self.offset + 1024)
        block = range(start, self.offset)
        if self.reverse:
            block = range(self.count - 1 - start, self.count - 1 - self.offset, -1)
        if self.machine:
            return b"".join(b"type=file;size=42;modify=20261015172456;unix.mode=0644;unique=AB%d; sample-%d.dat\r\n"
                            % (i, i) for i in block)
        return b"".join(b"-rw-r--r-- 1 demo group 42 Oct 15 17:24 sample-%d.dat\r\n" % i for i in block)


def trial(binary, count, kind):
    seen = []

    class Handler(FTPHandler):
        authorizer = DummyAuthorizer()

        def ftp_FEAT(self, line):
            self.respond("211-Features\r\n MLST type*;size*;modify*;unique*;unix.mode*;\r\n211 End")

        def ftp_MLSD(self, path):
            seen.append("MLSD")
            self.push_dtp_data(Listing(count, True), isproducer=True, cmd="MLSD")

        def ftp_LIST(self, path):
            seen.append("LIST")
            data = Listing(count, kind == "machine", kind == "reversed")
            self.push_dtp_data(data, isproducer=True, cmd="LIST")

    with tempfile.TemporaryDirectory(prefix="listing-") as root:
        server_root = Path(root, "server")
        server_root.mkdir()
        home = Path(root, "home")
        home.mkdir()
        env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / "config"),
                   XDG_CACHE_HOME=str(home / "cache"), XDG_DATA_HOME=str(home / "data"))
        Handler.authorizer.add_user("fixture", "local", str(server_root), perm="elr")
        server = FTPServer(("127.0.0.1", 0), Handler, ioloop=IOLoop())
        worker = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
        worker.start()
        try:
            command = [binary, "-H", "127.0.0.1", "-P", str(server.socket.getsockname()[1]),
                       "-u", "fixture", "-p", "local", "--bytes", "-q", "--retries", "0", "ls", "/"]
            start = time.monotonic()
            child = subprocess.Popen(command, env=env, cwd=home, stdout=subprocess.PIPE)
            watchdog = threading.Timer(120, child.kill)
            watchdog.start()
            try:
                n = 0
                for line in child.stdout:
                    if line.startswith(b"FILE"):
                        assert line == b"FILE  42  20261015172456  sample-%d.dat\n" % n, (n, line)
                        n += 1
                _, status, usage = os.wait4(child.pid, 0)
                child.returncode = os.waitstatus_to_exitcode(status)
                elapsed = time.monotonic() - start
                assert child.returncode == 0 and seen == ["MLSD", "LIST"] and n == count, (child.returncode, seen, n)
            finally:
                watchdog.cancel()
                child.stdout.close()
                if child.returncode is None:
                    child.kill()
                    child.wait()
        finally:
            server.close_all()
            worker.join(2)
    print(json.dumps(dict(binary=binary.name, kind=kind, count=n, wall_s=round(elapsed, 4),
                          rss_mib=round(usage.ru_maxrss / 1024, 2), cpu_s=round(usage.ru_utime + usage.ru_stime, 4))),
          flush=True)


if __name__ == "__main__":
    config_logging(level=logging.ERROR)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binaries", nargs="+", type=Path)
    parser.add_argument("--count", type=int, default=100000)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--kind", choices=["ordered", "reversed", "machine"], action="append")
    options = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("This benchmark uses Linux wait4 peak RSS units")
    if options.count < 1 or options.runs < 1:
        parser.error("Use a positive count and number of runs")
    for kind in options.kind or ["ordered", "reversed", "machine"]:
        for run in range(options.runs):
            i = run % len(options.binaries)
            for path in options.binaries[i:] + options.binaries[:i]:
                trial(path.resolve(), options.count, kind)
