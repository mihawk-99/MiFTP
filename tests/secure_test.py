#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Loopback-only TLS and SSH interoperability checks. Uses fresh, throwaway keys."""

import asyncio
import hashlib
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

import asyncssh
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import TLS_FTPHandler
from pyftpdlib.log import config_logging
from pyftpdlib.servers import FTPServer

BINARY = Path(__file__).resolve().parents[1] / "miftp"
HOST = "127.0.0.1"
USER = "test"
PASSWORD = "loopback-only"


async def client(port, args, *command, host=HOST, failure=None):
    p = await asyncio.create_subprocess_exec(
        BINARY, "-H", host, "-P", str(port), "-u", USER, "-p", PASSWORD,
        "-j", "4", "-q", "-v", *args, *command,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(p.communicate(), timeout=25)
    except asyncio.TimeoutError:
        p.kill()
        await p.wait()
        raise
    result = (out + err).decode("utf-8", "replace")
    assert PASSWORD not in result, "Password leaked in verbose log"
    assert p.returncode == (1 if failure else 0), (args, command, p.returncode, result[-2400:])
    if failure:
        assert failure in result, (failure, result)
    return result


async def roundtrip(port, args, root):
    source = root / "local" / "test files"
    target = root / "download"
    nested = source / "sub"
    target.mkdir()
    nested.mkdir(parents=True)
    payload = bytes(range(256)) * 10023
    (source / "héllo.bin").write_bytes(payload)
    (source / "empty").touch()
    for n in range(8):
        (nested / f"{n}.txt").write_text("Hello " * (n + 1))
    await client(port, args, "mkdir", "/dir/subdir")
    await client(port, args, "--verify", "upload", source, "/dir")
    remote = root / "server" / "dir" / source.name
    assert (remote / "héllo.bin").read_bytes() == payload
    assert "héllo.bin" in await client(port, args, "ls", "/dir/test files")
    sha = await client(port, args, "sha256", "/dir/test files/héllo.bin")
    assert hashlib.sha256(payload).hexdigest() in sha
    (remote / "héllo.bin").write_bytes(b"X" * len(payload))
    await client(port, args, "--resume", "--verify", "upload", source, "/dir")
    assert (remote / "héllo.bin").read_bytes() == payload
    partial = target / source.name / "héllo.bin"
    partial.parent.mkdir()
    partial.write_bytes(payload[:12345])
    await client(port, args, "--resume", "--verify", "download", "/dir/test files", target)
    for f in source.rglob("*"):
        if f.is_file():
            assert f.read_bytes() == (target / source.name / f.relative_to(source)).read_bytes()
    await client(port, args, "rm", "/dir")
    assert not (root / "server" / "dir").exists()
    print(f"PASS {args[0]} encrypted listings, nested uploads, verification, replacement, resume and removal")


async def explicit_tls(root):
    config_logging(level=logging.ERROR)
    cert = root / "cert.pem"
    key = root / "key.pem"
    server_root = root / "server"
    server_root.mkdir(parents=True)
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", key, "-out", cert, "-subj", "/CN=loopback",
        "-days", "1", "-addext", "subjectAltName=IP:127.0.0.1",
    ], capture_output=True, check=True)
    auth = DummyAuthorizer()
    auth.add_user(USER, PASSWORD, str(server_root), perm="elradfmwMT")
    logins = []

    class Handler(TLS_FTPHandler):
        certfile = str(cert)
        keyfile = str(key)
        authorizer = auth
        tls_control_required = True
        tls_data_required = True

        def on_login(self, username):
            logins.append(username)

    server = FTPServer((HOST, 0), Handler)
    port = server.socket.getsockname()[1]
    thread = threading.Thread(target=server.serve_forever, kwargs={"timeout": 0.05}, daemon=True)
    thread.start()
    args = ["--ftps", "--ca-file", cert]
    try:
        await client(port, ["--ftps"], "ls", "/", failure="certificate verification failed")
        await client(port, args, "ls", "/", host="localhost", failure="certificate verification failed")
        assert not logins
        print("PASS FTPS rejects unknown CA and hostname mismatch before login")
        await roundtrip(port, args, root)
        assert logins
    finally:
        server.close_all()
        thread.join(2)


async def refuse_tls():
    commands = []

    async def plain(reader, writer):
        writer.write(b"220 plain FTP\r\n")
        while line := await reader.readline():
            commands.append(line)
            writer.write(b"500 not supported\r\n")
        writer.close()

    async with await asyncio.start_server(plain, HOST, 0) as server:
        await client(server.sockets[0].getsockname()[1], ["--ftps"], "ls", failure="refused AUTH TLS")
        assert commands == [b"AUTH TLS\r\n"]
        print("PASS FTPS never falls back to plain FTP")


async def ssh(root):
    server_root = root / "server"
    server_root.mkdir(parents=True)
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    key = root / "key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", PASSWORD, "-f", key], check=True)
    user_key = asyncssh.read_public_key(str(key) + ".pub")
    auth_attempts = []

    class Server(asyncssh.SSHServer):
        def begin_auth(self, username):
            auth_attempts.append(username)
            return True

        def password_auth_supported(self):
            return True

        def validate_password(self, username, password):
            return username == USER and password == PASSWORD

        def public_key_auth_supported(self):
            return True

        def validate_public_key(self, username, key):
            return username == USER and key == user_key

    async with await asyncssh.create_server(
        Server, HOST, 0, server_host_keys=[host_key],
        sftp_factory=lambda ch: asyncssh.SFTPServer(ch, chroot=os.fsencode(server_root)),
    ) as server:
        port = server.get_port()
        hosts = root / "known_hosts"
        args = ["--sftp", "--known-hosts", hosts]
        address = f"[{HOST}]:{port} ".encode()
        await client(port, args, "ls", "/", failure="known_hosts")
        hosts.write_bytes(address + user_key.export_public_key())
        await client(port, args, "ls", "/", failure="host key mismatch")
        hosts.write_bytes(f"[{HOST}]:1 ".encode() + host_key.export_public_key())
        await client(port, args, "ls", "/", failure="Unknown SSH host")
        assert not auth_attempts
        print("PASS SSH refuses missing, changed and wrong-port host keys before login")
        hosts.write_bytes(address + host_key.export_public_key())
        await client(port, [*args, "--identity", key], "ls", "/")
        print("PASS SSH encrypted private key authentication")
        await roundtrip(port, args, root)
        assert auth_attempts


async def main():
    with tempfile.TemporaryDirectory(prefix="miftp-secure-") as d:
        if "--sftp" not in sys.argv:
            await refuse_tls()
            await explicit_tls(Path(d) / "ftps")
        if "--ftps" not in sys.argv:
            await ssh(Path(d) / "sftp")


if __name__ == "__main__":
    asyncio.run(main())
