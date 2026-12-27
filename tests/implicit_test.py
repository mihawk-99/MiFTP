#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Implicit FTPS starts encryption before the greeting, on both data modes."""
import asyncio
import hashlib
import ssl
import logging
import os
from pathlib import Path
import subprocess
import tempfile
import threading

from pyftpdlib.ioloop import IOLoop
import secure_test as secure
from secure_test import (HOST, USER, PASSWORD, TLS_FTPHandler, FTPServer,
                         DummyAuthorizer, client, config_logging, roundtrip)

secure.BINARY = Path(os.environ.get("MIFTP_BIN", secure.BINARY)).resolve()


async def test_tls(root):
    cert, key = root / "authority.pem", root / "private.pem"
    shared = root / "server"
    shared.mkdir()
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", key, "-out", cert, "-subj", "/CN=loopback",
        "-days", "1", "-addext", "subjectAltName=IP:127.0.0.1",
    ], capture_output=True, check=True)
    auth = DummyAuthorizer()
    auth.add_user(USER, PASSWORD, str(shared), perm="elradfmwMT")
    logins, upgrades = [], []

    class Implicit(TLS_FTPHandler):
        certfile = str(cert)
        keyfile = str(key)
        authorizer = auth
        tls_control_required = True
        tls_data_required = True

        def handle(self):
            self.secure_connection(self.ssl_context)

        def handle_ssl_established(self):
            super().handle()

        def on_login(self, username):
            logins.append(username)

        def ftp_AUTH(self, line):
            upgrades.append(line)
            self.respond("500 Already encrypted.")

    server = FTPServer((HOST, 0), Implicit, ioloop=IOLoop())
    port = server.socket.getsockname()[1]
    worker = threading.Thread(target=server.serve_forever, args=(.04,), daemon=True)
    worker.start()
    args = ["--ftps-implicit", "--ca-file", cert]
    try:
        await client(port, ["--ftps-implicit", "--timeout", "2"], "ls", failure="certificate verification failed")
        await client(port, args, "ls", host="localhost", failure="certificate verification failed")
        await client(port, [*args, "--ca-file", root / "missing"], "ls", failure="trusted CA")
        assert not logins
        details = await client(port, ["--ca-file", cert, "--ftps-implicit", "--active"], "ls")
        digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest().upper()
        assert digest in details and "UTC" in details and "TLSv" in details, details
        await roundtrip(port, args, root)
        assert logins and not upgrades, upgrades
        print("PASS Implicit FTPS rejects invalid trust before login and protects active and passive data")
    finally:
        server.close_all()
        worker.join(3)
        assert not worker.is_alive()


if __name__ == "__main__":
    config_logging(level=logging.ERROR)
    with tempfile.TemporaryDirectory(prefix="miftp-implicit-") as tmp:
        asyncio.run(test_tls(Path(tmp)))
