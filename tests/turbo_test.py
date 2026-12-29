#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Observe passive shutdown and the actual Turbo commands on private loopback."""

import hashlib
import logging
import select
import socket
import tempfile
import time
from pathlib import Path

from integrity_test import FTPHandler, MIDDLE, config_logging, server, write

CHUNK = 2 * 1024 * 1024
SIZE = 7 * CHUNK + CHUNK // 2 + 11
DOWNLOADS = ("PRETR", "RETR", "MLSD", "LIST")
EXPECTED = [(offset, min(CHUNK, SIZE - offset)) for offset in range(0, SIZE, CHUNK)]


def check(root, tuned, turbo, cap=0, invalid='', adaptive=False):
    remote = root / "remote"
    remote.mkdir()
    destination = "/one/two/three" if invalid else "/"
    if invalid:
        (remote / destination.lstrip("/")).mkdir(parents=True)
    source = root / "report"
    # Distinct bytes in every range, including a short last range.
    payload = b"".join(bytes([index]) * length for index, (_, length) in enumerate(EXPECTED))
    write(source, payload, MIDDLE)
    back = root / "back"
    back.mkdir()
    commands, allocations, hashes, shutdowns = [], [], [], []
    ranges = {"PSTOR": [], "PRETR": []}

    live, refusals, connections = set(), [], []
    peak = 0
    disrupted = []

    class Handler(FTPHandler):
        def handle(self):
            nonlocal peak
            if cap and len(live) >= cap:
                refusals.append(self.remote_port)
                self.respond("421 Too many connections.")
                self.close_when_done()
                return
            connections.append(self.remote_port)
            live.add(self.remote_port)
            peak = max(peak, len(live))
            banner = "ftpsrv.elf" if tuned else "ftpsrv.elf-compatible"
            self.respond(f"220-Welcome to {banner} running on pid 42\r\n220 Ready.")

        def on_disconnect(self):
            live.discard(self.remote_port)

        def ftp_USER(self, line):
            if cap:
                time.sleep(.025)
            super().ftp_USER(line)

        def ftp_TYPE(self, line):
            if cap:
                time.sleep(.025)
            super().ftp_TYPE(line)

        def ftp_FEAT(self, line):
            self.respond("211-Features\r\n MLST type*;size*;modify*;unique*;\r\n EPSV\r\n SIZE\r\n"
                         " MFMT\r\n TURBO\r\n ALLOC\r\n PSTOR\r\n PRETR\r\n XSHA256\r\n211 End")

        def ftp_EPSV(self, line):
            # Keep the data socket out of the event loop until its command.
            # Otherwise the framework can close it on the client's first FIN.
            with socket.create_server(("127.0.0.1", 0)) as listener:
                listener.settimeout(2)
                self.respond(f"229 Passive (|||{listener.getsockname()[1]}|)")
                self.pending, _ = listener.accept()

        def pre_process_command(self, line, cmd, arg):
            if not self.connected:
                return  # Remaining bytes in the same packet after a deliberate disconnect.
            commands.append(cmd)
            if not self.authenticated:
                return super().pre_process_command(line, cmd, arg)
            if invalid and not disrupted and ranges["PSTOR"] and cmd == "MLST" and arg == "/one/two":
                disrupted.append(self.remote_port)
                if invalid == "missing":
                    return self.respond("550 No such file or directory")
                if invalid == "wrong-name":
                    return self.respond("250-Facts\r\n type=dir; /one\r\n250 End")
                if invalid == "link":
                    return self.respond("250-Facts\r\n type=OS.unix=slink:/elsewhere; /one/two\r\n250 End")
                self.close()
                return
            if cmd == "ALLOC":
                size, name = arg.split(" ", 1)
                path = Path(self.fs.ftp2fs(name))
                allocations.append((path, int(size)))
                with path.open("xb") as out:
                    out.truncate(int(size))
                return self.respond("200 Allocated.")
            if cmd == "XSHA256":
                path = Path(self.fs.ftp2fs(arg))
                hashes.append(path)
                return self.respond("213 " + hashlib.sha256(path.read_bytes()).hexdigest())
            if cmd in DOWNLOADS or cmd in ("STOR", "PSTOR"):
                self.data_channel = self.dtp_handler(self.pending, self)
                self._on_dtp_connection()
                self.transfer = cmd
            if cmd in ranges:
                start, length, name = arg.split(" ", 2)
                path = Path(self.fs.ftp2fs(name))
                start, length = int(start), int(length)
                ranges[cmd].append((start, length, path, self.remote_port))
                if cmd == "PSTOR":
                    self._restart_position = start
                    return self.ftp_STOR(str(path), mode="r+")
                with path.open("rb") as stream:
                    stream.seek(start)
                    return self.push_dtp_data(stream.read(length), cmd="RETR")
            return super().pre_process_command(line, cmd, arg)

        def respond(self, message, *args, **kwargs):
            if message.startswith(("125 ", "150 ")) and self.transfer in DOWNLOADS:
                sock = self.data_channel.socket
                early = bool(select.select([sock], [], [], .5 if tuned else .02)[0])
                # Exercise both positive preliminary codes.
                if not turbo:
                    message = "150 Opening data connection."
                super().respond(message, *args, **kwargs)
                # Require a real EOF before sending any bytes, not just a
                # readable socket or a close at the end of the transfer.
                if select.select([sock], [], [], 1)[0] and sock.recv(1) == b"":
                    shutdowns.append((self.transfer, early))
                return
            return super().respond(message, *args, **kwargs)

    flags = ["-j", "16", "-s", "8", "--verify"]
    if not adaptive:
        flags.append("--fixed-workers")
    if not turbo:
        flags.append("--no-turbo")
    with server(remote, Handler) as run:
        for operation in (("upload", source, destination), ("ls", "/"), ("download", "/report", back)):
            if cap:
                until = time.monotonic() + 1
                while live and time.monotonic() < until:
                    time.sleep(.01)
                assert not live, live
            result = run(*flags, *operation)
            if invalid:
                assert disrupted and result.returncode, (disrupted, result, commands)
                assert source.read_bytes() == payload and "RNTO" not in commands, commands
                assert not (remote / destination.lstrip("/") / "report").exists()
                print("PASS no publication after", invalid, "during the final folder check")
                return
            assert result.returncode == 0, (result, commands, shutdowns, peak, len(connections), len(refusals))
    for folder in (remote, back):
        assert list(folder.iterdir()) == [folder / "report"]
        assert (folder / "report").read_bytes() == payload
        assert int((folder / "report").stat().st_mtime) == MIDDLE
    expected = sorted((cmd, tuned) for cmd in commands if cmd in DOWNLOADS)
    assert sorted(shutdowns) == expected, (shutdowns, expected)
    assert "MLSD" in commands and "LIST" in commands, commands
    if turbo:
        assert "STOR" not in commands and "RETR" not in commands, commands
        (stage, size), = allocations
        assert size == SIZE and stage.suffix == ".part", allocations
        for cmd, target in (("PSTOR", stage), ("PRETR", remote / "report")):
            width = 2 if adaptive and cmd == "PSTOR" else (cap or 8)
            if cap:
                assert len(ranges[cmd]) == width, ranges
                end = 0
                for offset, length, _, _ in sorted(ranges[cmd]):
                    assert offset == end and length > 0
                    end += length
                assert end == SIZE
            else:
                assert sorted((offset, n) for offset, n, _, _ in ranges[cmd]) == EXPECTED, ranges
            assert {file for _, _, file, _ in ranges[cmd]} == {target}, ranges
            assert len({port for _, _, _, port in ranges[cmd]}) == width, ranges
        if cap:
            assert peak == cap
            assert len(refusals) == 2 * (8 - cap), (refusals, commands, connections)
            assert len(connections) == (2 if adaptive else cap) + cap + 1, (refusals, commands, connections)
        assert stage in hashes and remote / "report" in hashes, hashes
    else:
        assert not allocations and not any(ranges.values()), (allocations, ranges)
        assert commands.count("RETR") == commands.count("STOR") == 1, commands
    print("PASS", "ftpsrv.elf" if tuned else "other Turbo server", "adaptive" if adaptive else "fixed",
          f"{cap or 8} PSTOR and PRETR ranges" if turbo else "standard STOR and RETR",
          "with FIN before acceptance" if tuned else "with FIN after acceptance")


def check_untimed(root, name, flags, swap):
    remote, back = root / "remote", root / "back"
    remote.mkdir()
    back.mkdir()
    source, target = remote / "report", back / "report"
    data = b"x" * (CHUNK + 11)
    write(source, data, MIDDLE)
    write(target, b"original", MIDDLE)
    before = source.stat().st_ino
    commands = []

    class Handler(FTPHandler):
        def ftp_FEAT(self, line):
            self.respond("211-Features\r\n MLST type*;size*;unique*;\r\n SIZE\r\n PRETR\r\n211 End")

        def pre_process_command(self, line, cmd, arg):
            commands.append(cmd)
            if cmd in ("MLSD", "MLST"):
                self._current_facts = ["type", "size", "unique"]
            if self.authenticated and cmd == "PRETR":
                start, length, _ = arg.split(" ", 2)
                if swap and commands.count(cmd) == 1:
                    # Even a matching digest cannot prove this is the same file.
                    other = remote / "other"
                    write(other, data, MIDDLE)
                    other.replace(source)
                with source.open("rb") as stream:
                    stream.seek(int(start))
                    return self.push_dtp_data(stream.read(int(length)), cmd="RETR")
            return super().pre_process_command(line, cmd, arg)

    with server(remote, Handler) as run:
        result = run("-j", "2", "-s", "2", "-c", "1", *flags, "download", name, back)
    assert commands.count("PRETR") == (0 if "--no-turbo" in flags else 2), (result, commands)
    assert (source.stat().st_ino != before) == swap
    assert result.returncode == int(swap), (result, commands)
    assert target.read_bytes() == (b"original" if swap else data)
    assert list(back.iterdir()) == [target]
    assert "MLST" in commands and "MDTM" not in commands, commands


if __name__ == "__main__":
    config_logging(level=logging.ERROR)
    for tuned, turbo in ((True, True), (False, True), (True, False), (False, False)):
        with tempfile.TemporaryDirectory(prefix="miftp-turbo-") as tmp:
            check(Path(tmp), tuned, turbo)
    for cap in (1, 3, 8):
        with tempfile.TemporaryDirectory(prefix="miftp-turbo-") as tmp:
            check(Path(tmp), True, True, cap)
    with tempfile.TemporaryDirectory(prefix="miftp-turbo-") as tmp:
        check(Path(tmp), True, True, 8, adaptive=True)
    for invalid in ("missing", "wrong-name", "link", "closing"):
        with tempfile.TemporaryDirectory(prefix="miftp-turbo-") as tmp:
            check(Path(tmp), True, True, 3, invalid)
    # A relative request can have an absolute MLST reply.
    for name, flags, swap in (("report", ["--no-turbo"], False), ("/report", [], False),
                              ("/report", [], True), ("/report", ["--verify-existing"], True)):
        with tempfile.TemporaryDirectory(prefix="miftp-untimed-") as tmp:
            check_untimed(Path(tmp), name, flags, swap)
    print("PASS untimed downloads recheck the server's Unique fact")
