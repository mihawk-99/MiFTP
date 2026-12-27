#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise prefix selection, explicit file transfers and quit in a real terminal."""

import errno
import fcntl
import os
from pathlib import Path
import pty
import re
import select
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time

from e2e_test import FTPSRV_BIN, MIFTP_BIN, free_port, wait_port


def receive(master, seconds):
    deadline = time.monotonic() + seconds
    output = bytearray()
    while time.monotonic() < deadline:
        if not select.select([master], [], [], max(0, deadline - time.monotonic()))[0]:
            break
        try:
            block = os.read(master, 16384)
        except OSError as exc:
            if exc.errno != errno.EIO:
                raise
            break
        if not block:
            break
        output.extend(block)
    return re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]", b"", output).decode(errors="replace")


def exercise(root, port, isolated):
    local, remote = root / "local", root / "remote"
    local.mkdir()
    remote.mkdir()
    for name in ("A.txt", "Daffodil.bin", "Delta.bin", "local.dat"):
        (local / name).write_text(name)
    for name in ("Dandelion.txt", "Drone.dat", "remote.dat"):
        (remote / name).write_text(name)
    pid, master = pty.fork()
    if pid == 0:
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 32, 132, 0, 0))
        os.environ.update(HOME=str(local), TERM="xterm-256color",
                          XDG_CONFIG_HOME=str(root / "config"))
        os.execv(MIFTP_BIN, [str(MIFTP_BIN), "-H", "127.0.0.1", "-P", str(port),
                            "tui", "/remote" if isolated else str(remote)])

    def send(keys, seconds=.25):
        os.write(master, keys)
        return receive(master, seconds)

    reaped = False
    try:
        view = receive(master, 1)
        assert all(label in view for label in ("remote.dat", "local.dat", "Actions")), view[-520:]
        before_local, before_remote = set(local.iterdir()), set(remote.iterdir())
        send(b"dd")
        assert set(local.iterdir()) == before_local and set(remote.iterdir()) == before_remote
        assert "Upload" in send(b"\033OQ")  # F2
        send(b"\r", .75)
        assert set(remote.iterdir()) == before_remote | {remote / "Delta.bin"}
        assert (remote / "Delta.bin").read_text() == "Delta.bin"
        print("PASS repeated D selects Delta and only F2 + Enter uploads it")

        send(b"\td")
        assert set(local.iterdir()) == before_local
        assert "Download" in send(b"\033OQ")
        send(b"\r", .75)
        assert set(local.iterdir()) == before_local | {local / "Dandelion.txt"}
        assert (local / "Dandelion.txt").read_text() == "Dandelion.txt"
        print("PASS first D selects Dandelion and only F2 + Enter downloads it")

        send(b"\x11")
        # EOF at the PTY may precede the child becoming waitable.
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            exited, status = os.waitpid(pid, os.WNOHANG)
            if exited == pid:
                reaped = True
                assert os.waitstatus_to_exitcode(status) == 0, status
                print("PASS Ctrl+Q exits normally")
                return
            time.sleep(.01)
        raise AssertionError("Ctrl+Q did not exit the terminal")
    finally:
        os.close(master)
        if not reaped:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(pid, 0)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="miftp-terminal-") as tmp:
        port = free_port()
        # The CI fixture serves only the generated directory on loopback.
        # Keep the tuned server available for coverage of its dialect.
        isolated = "--loopback" in sys.argv
        command = ([sys.executable, "-m", "pyftpdlib", "-i", "127.0.0.1", "-p", str(port), "-w", "-d", tmp]
                   if isolated else [FTPSRV_BIN, "-p", str(port)])
        server = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            wait_port(port)
            exercise(Path(tmp), port, isolated)
        finally:
            server.terminate()
            server.wait(timeout=4)
