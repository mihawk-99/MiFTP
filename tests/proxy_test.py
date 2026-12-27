#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise CONNECT and SOCKS5 without external servers or DNS."""

import base64
from contextlib import contextmanager
import logging
import os
from pathlib import Path
import select
import socket
import socketserver
import tempfile
import threading

from network_test import config_logging, ftp, run

SECRET = "test-proxy-password"
USER = "user"
AUTH = base64.b64encode(f"{USER}:{SECRET}".encode())
LOOPBACK = "127.0.0.1"
HOST = "test-only.invalid"


@contextmanager
def proxy(kind, *, auth=True, address=LOOPBACK, expected=HOST, ports=None):
    """Only relay to loopback. Record the targets sent by the client."""
    seen = []

    class Tunnel(socketserver.StreamRequestHandler):
        timeout = 10

        def http(self):
            command, addr, version = self.rfile.readline(1024).split()
            assert command == b"CONNECT" and version == b"HTTP/1.1"
            headers = {}
            while (line := self.rfile.readline(1024)) not in (b"", b"\r\n"):
                name, value = line.split(b":", 1)
                headers[name.lower()] = value.strip()
            assert headers[b"host"] == addr
            if auth and headers.get(b"proxy-authorization") != b"Basic " + AUTH:
                self.wfile.write(b"HTTP/1.1 407 Unauthorized\r\n\r\n")
                return None
            if not auth:
                assert b"proxy-authorization" not in headers
            host, port = addr.decode().rsplit(":", 1)
            self.wfile.write(b"HTTP/1.1 200 OK\r\nVia: test\r\n\r\n")
            return host.strip("[]"), int(port)

        def socks(self):
            read = self.rfile.read
            hello = read(3)
            assert hello == bytes([5, 1, 2 if auth else 0])
            self.wfile.write(hello[::2])
            if auth:
                assert read(1) == b"\x01"
                user = read(read(1)[0])
                password = read(read(1)[0])
                if (user, password) != (USER.encode(), SECRET.encode()):
                    self.wfile.write(b"\x01\x01")
                    return None
                self.wfile.write(b"\x01\x00")
            assert read(3) == b"\x05\x01\x00"
            family = read(1)[0]
            if family == 3:
                host = read(read(1)[0]).decode()
            else:
                assert family in (1, 4)
                host = socket.inet_ntop(socket.AF_INET if family == 1 else socket.AF_INET6,
                                        read(4 if family == 1 else 16))
            port = int.from_bytes(read(2), "big")
            self.wfile.write(b"\x05\x00\x00\x03\x04test\x00\x01")
            return host, port

        def handle(self):
            target = self.socks() if kind == "socks5" else self.http()
            if target is None:
                return
            host, port = target
            assert host == expected and address in ("127.0.0.1", "::1")
            assert ports is None or port in ports
            seen.append(port)
            with socket.create_connection((address, port), 5) as other:
                peers = [other, self.connection]
                while peers:
                    r, _, _ = select.select(peers, [], [], 5)
                    if not r:
                        return
                    for source in r:
                        dest = self.connection if source is other else other
                        try:
                            chunk = source.recv(65536)
                            if chunk:
                                dest.sendall(chunk)
                            else:
                                peers.remove(source)
                                dest.shutdown(socket.SHUT_WR)
                        except OSError:
                            return

    with socketserver.ThreadingTCPServer((LOOPBACK, 0), Tunnel) as listener:
        thread = threading.Thread(target=listener.serve_forever, args=(.05,), daemon=True)
        thread.start()
        try:
            yield f"{kind}://{LOOPBACK}:{listener.server_address[1]}", seen
        finally:
            listener.shutdown()
            thread.join(2)


def check(tmp, kind, port, address):
    source = tmp / "sample"
    source.write_bytes(bytes(range(256)) * 1049)
    with proxy(kind, address=address) as (url, seen):
        options = ["--proxy", url, "--proxy-user", USER]
        env = dict(os.environ, MIFTP_PROXY_PASSWORD=SECRET)
        for command in (["--verify", "upload", source, "/"], ["ls", "/"],
                        ["--verify", "download", "/sample", tmp / "received"]):
            seen.clear()
            out = run(HOST, port, *options, *command, env=env)
            assert SECRET not in out and AUTH.decode() not in out
            assert port in seen and any(p != port for p in seen), seen
        assert (tmp / "received/sample").read_bytes() == source.read_bytes()
        seen.clear()
        bad = dict(env, MIFTP_PROXY_PASSWORD="wrong")
        run(address, port, *options, "ls", "/", env=bad, failure="proxy authentication failed")
        run(address, port, *options, "--active", "ls", "/", env=env, failure="passive FTP")
        assert not seen
    with proxy(kind, address=address, expected=address, auth=False) as (url, seen):
        assert "sample" in run(address, port, "--proxy", url, "ls", "/")
        assert port in seen and len(seen) >= 2
    print(f"PASS {kind} to {address} and proxy-only DNS, both channels, no-auth, auth and refusal")


def main():
    config_logging(level=logging.ERROR)
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        root = tmp / "server"
        root.mkdir()
        (tmp / "received").mkdir()
        for address in ("127.0.0.1", "::1"):
            with ftp(root, address) as (port, _):
                for kind in ("socks5", "http"):
                    check(tmp, kind, port, address)


if __name__ == "__main__":
    main()
