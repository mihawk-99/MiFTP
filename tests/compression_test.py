#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""MODE Z negotiation, independent data streams and safe publication."""

import logging
import os
from pathlib import Path
import tempfile
import unittest
import zlib

from integrity_test import FTPHandler, MIDDLE, config_logging, server, write


def compressed_handler(base=FTPHandler):
    class Compressed:
        def __init__(self, source):
            self.source = source
            self.stream = zlib.compressobj(1)

        def more(self):
            while self.source:
                chunk = self.source.more()
                if not chunk:
                    self.source = None
                    block = self.stream.flush()
                else:
                    block = self.stream.compress(chunk)
                if block:
                    Handler.wire.append(len(block))
                    return block
            return b""

    class Data(base.dtp_handler):
        def use_sendfile(self):
            return not self.cmd_channel.compressed and super().use_sendfile()

        def enable_receiving(self, type, cmd):
            super().enable_receiving(type, cmd)
            if self.cmd_channel.compressed:
                stream = zlib.decompressobj()
                self.cmd_channel.uploads.append(stream)
                convert = self._data_wrapper

                def decode(chunk):
                    self.cmd_channel.wire.append(len(chunk))
                    raw = stream.decompress(chunk)
                    return convert(raw) if convert else raw

                self._data_wrapper = decode

    class Handler(base):
        dtp_handler = Data
        compressed = False
        advertise = True
        reject = False
        reject_stream = False
        bad = None
        commands = []
        uploads = []
        wire = []

        def on_connect(self):
            if self.advertise:
                self._extra_feats = [*self._extra_feats, "MODE Z LEVEL"]
            super().on_connect()

        def pre_process_command(self, line, cmd, arg):
            if cmd not in ("USER", "PASS"):
                self.commands.append((cmd, arg, self.compressed))
            return super().pre_process_command(line, cmd, arg)

        def ftp_MODE(self, mode):
            if (mode == "Z" and self.reject) or (mode == "S" and self.reject_stream):
                self.respond("504 Compression unavailable")
                return
            self.compressed = mode == "Z"
            self.respond("200 Mode changed")

        def push_dtp_data(self, data, isproducer=False, file=None, cmd=None):
            if self.compressed and isproducer and not self.bad:
                data = Compressed(data)
            elif self.compressed:
                if isproducer:
                    data = b"".join(iter(data.more, b""))
                data = zlib.compress(data, 1)
                if self.bad and cmd == "RETR":
                    data = type(self).bad(data)
                self.wire.append(len(data))
                isproducer = False
            return super().push_dtp_data(data, isproducer, file, cmd)

    return Handler


class CompressionTests(unittest.TestCase):
    def setUp(self):
        config_logging(level=logging.ERROR)
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.remote, self.local, self.out = [Path(home.name) / name for name in ("ftp", "local", "out")]
        for folder in (self.remote, self.local, self.out):
            folder.mkdir()
        self.handler = compressed_handler()

    def ok(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_optional(self):
        write(self.remote / "data.bin", b"hello", MIDDLE)
        for options, advertise, reject, count in [
                ([], True, False, 0), (["--compress"], False, False, 0),
                (["--compress"], True, True, 1), (["--compress"], True, False, 1)]:
            self.handler.advertise, self.handler.reject = advertise, reject
            self.handler.commands.clear()
            with server(self.remote, self.handler) as run:
                result = run(*options, "ls", "/")
                self.ok(result)
                self.assertIn("data.bin", result.stdout)
            self.assertEqual(sum(cmd == "MODE" for cmd, *_ in self.handler.commands), count)
            self.assertTrue(any(cmd == "MLSD" and mode == bool(count and not reject)
                                for cmd, arg, mode in self.handler.commands))

    def test_prepare_transfer_for_each_channel(self):
        events, mistakes = [], []

        class Prepare(self.handler):
            announced = None
            identified = False
            refused = False

            def on_connect(self):
                self._extra_feats = [*self._extra_feats, "PRET", "CLNT"]
                super().on_connect()

            def pre_process_command(self, line, cmd, arg):
                if cmd == "CLNT":
                    self.identified = arg == "MiFTP"
                    self.respond("200 Welcome")
                    return
                if cmd == "PRET":
                    self.announced = arg
                    self.respond("550 Transfer denied" if self.refused else "200 Ready")
                    return
                if cmd in ("PORT", "EPRT", "PASV", "EPSV"):
                    if not self.identified or self.announced is None:
                        mistakes.append(cmd)
                    events.append(cmd)
                if cmd in ("MLSD", "LIST", "NLST", "RETR", "STOR"):
                    if self.announced != line:
                        mistakes.append((line, self.announced))
                    events.append(cmd)
                    self.announced = None
                super().pre_process_command(line, cmd, arg)

        data = b"hello\n" * 40000
        write(self.local / "two words.txt", data, MIDDLE)
        with server(self.remote, Prepare) as run:
            self.ok(run("--compress", "-j", "2", "--verify", "upload", self.local, "/"))
            self.ok(run("--active", "--compress", "download", "/local", self.out))
            self.assertEqual((self.out / "local/two words.txt").read_bytes(), data)
            self.assertIn("STOR", events)
            self.assertIn("RETR", events)
            self.assertIn("MLSD", events)
            self.assertIn("LIST", events)
            self.assertFalse(mistakes)
            Prepare.refused = True
            events.clear()
            self.assertNotEqual(run("ls", "/").returncode, 0)
            self.assertFalse(events)

    def test_pool(self):
        payload = b"the quick brown fox\n" * 180000
        for name, content in [("a", b""), ("b", payload), ("c", os.urandom(524291)), ("d", b"hi")]:
            write(self.local / name, content, MIDDLE)
        with server(self.remote, self.handler) as run:
            options = ["--compress", "-j", "2", "--verify"]
            self.ok(run(*options, "upload", self.local, "/"))
            self.ok(run(*options, "download", "/local", self.out))
        self.assertEqual(len(self.handler.uploads), 4)
        self.assertTrue(all(x.eof and not x.unused_data for x in self.handler.uploads))
        self.assertLess(sum(self.handler.wire), len(payload))
        for f in self.local.iterdir():
            for parent in (self.remote, self.out):
                dst = parent / "local" / f.name
                self.assertEqual(dst.read_bytes(), f.read_bytes())
                self.assertEqual(int(dst.stat().st_mtime), MIDDLE)

    def test_ascii_active(self):
        data = b"hello\nworld\n" * 16000
        write(self.local / "text.txt", data, MIDDLE)
        with server(self.remote, self.handler) as run:
            args = ["--active", "--transfer-type", "auto", "--compress", "--verify"]
            self.ok(run(*args, "upload", self.local / "text.txt", "/"))
            self.ok(run(*args, "download", "/text.txt", self.out))
        self.assertEqual((self.out / "text.txt").read_bytes(), data)
        self.assertTrue(any(cmd == "STOR" and mode for cmd, _, mode in self.handler.commands))

    def test_ftps(self):
        from pyftpdlib.handlers import TLS_FTPHandler
        from secure_test import tls_pair
        cert, key = tls_pair(self.local.parent, "loopback")
        handler = compressed_handler(TLS_FTPHandler)
        handler.certfile, handler.keyfile = str(cert), str(key)
        handler.tls_control_required = handler.tls_data_required = True
        data = b"private file\n" * 60000
        write(self.local / "a.bin", data, MIDDLE)
        with server(self.remote, handler) as run:
            options = ["--ftps", "--ca-file", cert, "--compress", "--verify"]
            self.ok(run(*options, "upload", self.local / "a.bin", "/"))
            self.ok(run(*options, "download", "/a.bin", self.out))
        self.assertEqual((self.out / "a.bin").read_bytes(), data)
        for command in ("STOR", "RETR"):
            self.assertTrue(any(cmd == command and mode for cmd, _, mode in handler.commands))

    def test_broken_streams_keep_destination(self):
        original = self.out / "a.bin"
        write(self.remote / "a.bin", b"abc" * 1024, MIDDLE)
        for bad in (lambda b: b[:-1], lambda b: b + b"extra",
                    lambda b: b + zlib.compress(b""), lambda b: zlib.compress(b"0" * 69632),
                    lambda b: b"garbage", lambda b: b""):
            write(original, b"keep", MIDDLE)
            self.handler.bad = bad
            with server(self.remote, self.handler) as run:
                result = run("--compress", "download", "/a.bin", self.out)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(original.read_bytes(), b"keep")

    def test_resume_in_stream_mode(self):
        data = b"abc" * 90000
        write(self.remote / "a.bin", data, MIDDLE)
        write(self.out / "a.bin", data[:1000], MIDDLE)
        with server(self.remote, self.handler) as run:
            self.ok(run("--compress", "--resume", "download", "/a.bin", self.out))
        self.assertEqual((self.out / "a.bin").read_bytes(), data)
        self.assertFalse(any(mode for cmd, _, mode in self.handler.commands if cmd == "REST"))
        self.assertTrue(any(cmd == "MODE" and arg == "S" for cmd, arg, _ in self.handler.commands))

    def test_refused_mode_switch_does_not_send_rest(self):
        data = b"abc" * 90000
        write(self.remote / "a.bin", data, MIDDLE)
        write(self.out / "a.bin", data[:1000], MIDDLE)
        self.handler.reject_stream = True
        with server(self.remote, self.handler) as run:
            result = run("--compress", "--resume", "download", "/a.bin", self.out)
            self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.out / "a.bin").read_bytes(), data[:1000])
        self.assertFalse(any(cmd == "REST" for cmd, _, _ in self.handler.commands))


if __name__ == "__main__":
    unittest.main()
