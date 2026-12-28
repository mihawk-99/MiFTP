#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Bound repeated 421 replies after a working session closes. Use isolated loopback."""

import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from time import monotonic

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.log import config_logging
from pyftpdlib.servers import FTPServer

BINARY = Path(os.getenv("MIFTP_BIN", Path(__file__).resolve().parents[1] / "miftp")).resolve()
OUTAGE = "FTP service unavailable after repeated 421 replies"


def trial(count, case, *, retries=1, existing=False, fixed=False, wide=False, phase="user", multiline=False):
    logins, sent, dropped, probes = [], [], [], []

    class Handler(FTPHandler):
        authorizer = DummyAuthorizer()

        def ftp_MLSD(self, path):
            if wide:
                self._current_facts = [fact for fact in self._current_facts if fact != "modify"]
            return super().ftp_MLSD(path)

        def ftp_MDTM(self, path):
            if wide and not sent:
                probes.append(path)
            return super().ftp_MDTM(path)

        def rejected(self, step):
            if not dropped or step != phase:
                return False
            logins.append(monotonic())
            if case == "recover" and len(logins) >= retries:
                return False
            if case == "auth" and len(logins) > 2:
                self.respond("530 Login incorrect")
            elif multiline:
                self.respond("421-No session available\r\n421 Try again later")
            else:
                self.respond("421 No session available")
            self.close_when_done()
            return True

        def handle(self):
            if not self.rejected("greeting"):
                return super().handle()

        def ftp_USER(self, line):
            if not self.rejected("user"):
                return super().ftp_USER(line)

        def ftp_PASS(self, line):
            if not self.rejected("pass"):
                return super().ftp_PASS(line)

        def on_file_sent(self, path):
            sent.append(Path(path).name)

        def ftp_EPSV(self, line):
            # A real transfer succeeded before the control channel was
            # lost. The next file still has its original retry budget.
            if sent and not dropped:
                dropped.append(monotonic())
                self.close()
                return
            return super().ftp_EPSV(line)

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "server"
        batch = root / "batch"
        batch.mkdir(parents=True)
        dest = Path(tmp) / "out"
        (dest / "batch").mkdir(parents=True)
        for i in range(count):
            (batch / str(i)).write_bytes(str(i).encode())
            if existing:
                (dest / "batch" / str(i)).write_bytes(b"original")
        Handler.authorizer.add_user("client", "loopback-test", str(root))
        server = FTPServer(("127.0.0.1", 0), Handler, ioloop=IOLoop())
        port = server.socket.getsockname()[1]
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            cmd = [BINARY, "-H", "127.0.0.1", "-P", str(port), "-u", "client",
                   "-p", "loopback-test", "-j", "1", "--timeout", "5", "--retries", str(retries),
                   "-q", "-v", *(["--fixed-workers"] if fixed else []), "download", "/batch", dest]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
            assert len(dropped) == 1, result.stderr[-500:]
            elapsed = monotonic() - dropped[0]
            if wide:
                assert len(set(probes)) == count, len(probes)
        finally:
            server.close_all()
            thread.join(timeout=2)
            assert not thread.is_alive()

        copied = {p.name: p.read_bytes() for p in (dest / "batch").iterdir()}
        expected = {str(i): b"original" for i in range(count)} if existing else {}
        expected.update({name: (batch / name).read_bytes() for name in sent})
        assert copied == expected, copied
        ok = count if case == "recover" else 1
        assert len(set(sent)) == len(sent) == ok
        assert result.returncode == (0 if count == ok else 1), result.stderr[-500:]
        assert f"ok={ok}/{count} skipped=0 failed={count-ok}" in result.stdout, result.stdout
        assert "loopback-test" not in result.stdout + result.stderr
        reply = f"{phase} {'multiline' if multiline else 'single'}"
        print(f"{case:7s}  {reply:18s}  files={count:2}  sent={ok}  relogins={len(logins):2}  "
              f"after_disconnect={elapsed:5.2f}s  exit={result.returncode}", flush=True)
        if case == "auth":
            assert "FTP USER rejected: 530 Login incorrect" in result.stderr
        if case != "refuse":
            assert OUTAGE not in result.stderr
        if case == "recover":
            assert len(logins) == retries
        return len(logins), result.stderr


def main():
    config_logging(level=logging.ERROR)
    if sys.argv[1:] == ["--wide"]:
        logins, errors = trial(4100, "refuse", wide=True)
        assert 3 <= logins <= 5 and OUTAGE in errors, errors[-500:]
        trial(4100, "recover", wide=True)
        return
    trial(8, "recover")
    samples = [trial(n, "refuse") for n in (3, 5, 8)]
    # Assert a protocol budget instead of imposing a wall-time target.
    for logins, errors in samples[1:]:
        assert 3 <= logins <= 5, f"Persistent outage caused {logins} reconnects"
        assert errors.split("FAILED: ", 1)[1].startswith(OUTAGE), errors[-500:]
    trial(4, "auth")
    trial(5, "recover", retries=4)
    for phase in ("greeting", "user", "pass"):
        for multiline in (False, True):
            logins, errors = trial(8, "refuse", retries=0, fixed=True, phase=phase, multiline=multiline)
            assert logins == 3 and OUTAGE in errors, (phase, multiline, logins, errors[-500:])
    for retries in (0, 1):
        logins, errors = trial(8, "refuse", retries=retries, existing=True, fixed=True)
        assert 3 <= logins <= 5 and OUTAGE in errors, errors[-500:]


if __name__ == "__main__":
    main()
