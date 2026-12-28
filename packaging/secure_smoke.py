# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Exercise the final native file with ephemeral, loopback-only FTPS and SFTP servers."""

import asyncio
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from pathlib import Path
import subprocess
import threading

import asyncssh
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import TLS_FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.servers import FTPServer

HOST = "127.0.0.1"


def tls_certificate(work):
    # Trust only a temporary CA file passed to this client invocation.
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "MiFTP loopback")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(private.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(hours=2))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address(HOST))]), critical=False)
            .sign(private, hashes.SHA256()))
    public, key = work / "test.pem", work / "test.key"
    public.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key.write_bytes(private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    return public, key


def ftps(work, root, exercise):
    public, private = tls_certificate(work)
    auth = DummyAuthorizer()
    auth.add_user("fixture", "loopback", str(root), perm="elradfmwMT")
    attempts = []

    class Handler(TLS_FTPHandler):
        certfile = str(public)
        keyfile = str(private)
        authorizer = auth
        tls_control_required = True
        tls_data_required = True

        def ftp_USER(self, line):
            attempts.append(line)
            return super().ftp_USER(line)

    server = FTPServer((HOST, 0), Handler, ioloop=IOLoop())
    port = server.socket.getsockname()[1]
    thread = threading.Thread(target=server.serve_forever,
                              kwargs={"timeout": .05, "handle_exit": False}, daemon=True)
    thread.start()
    try:
        exercise("--ftps", port, [], ["--ca-file", str(public)], attempts, "certificate verification failed")
    finally:
        server.close_all()
        thread.join(3)


async def sftp(work, root, exercise):
    host = asyncssh.generate_private_key("ssh-ed25519")
    other = asyncssh.generate_private_key("ssh-ed25519")
    attempts = []

    class Server(asyncssh.SSHServer):
        def begin_auth(self, username):
            attempts.append(username)
            return True

        def password_auth_supported(self):
            return True

        def validate_password(self, username, password):
            return username == "fixture" and password == "loopback"

    async with await asyncssh.create_server(
            Server, HOST, 0, server_host_keys=[host],
            sftp_factory=lambda chan: asyncssh.SFTPServer(chan, chroot=str(root))) as server:
        port = server.get_port()

        def trust(key, label):
            file = work / label
            file.write_bytes(f"[{HOST}]:{port} ".encode() + key.export_public_key())
            return ["--known-hosts", str(file)]

        await asyncio.to_thread(exercise, "--sftp", port, trust(other, "changed"), trust(host, "expected"),
                                attempts, "host key mismatch")


def check_protocols(cmd, app, env, work, remote, back):
    def exercise(kind, port, untrusted, trusted, attempts, message):
        prefix = [*cmd, kind, "-H", HOST, "-P", str(port), "-u", "fixture", "-p", "loopback",
                  "-j", "1", "--verify", "--timeout", "8", "--retries", "0", "-q"]
        result = subprocess.run([*prefix, *untrusted, "ls", "/"], cwd=app, env=env, timeout=45,
                                capture_output=True, encoding="utf-8", errors="replace")
        if result.returncode != 1 or message not in (result.stderr + result.stdout).lower() or attempts:
            raise RuntimeError(f"{kind} failed to reject an unknown server before login: {result}")
        name = kind[2:] + " test 水.bin"
        data = bytes(range(256)) * 521 + b"\r\n"
        (work / name).write_bytes(data)
        for operation in (["upload", str(work / name), "/"], ["download", "/" + name, str(back)]):
            subprocess.run([*prefix, *trusted, *operation], check=True, cwd=app, env=env, timeout=60)
        if not attempts or any((parent / name).read_bytes() != data for parent in [remote, back]):
            raise ValueError(f"{kind} verified transfer differs from source")
        print(f"PASS {Path(cmd[0]).name} {kind[2:].upper()} server identity and verified Unicode round trip")

    ftps(work, remote, exercise)
    asyncio.run(sftp(work, remote, exercise))
