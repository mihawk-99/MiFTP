#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Loopback-only TLS and SSH interoperability checks. Uses fresh, throwaway keys."""

import asyncio
import hashlib
import json
import logging
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading

import asyncssh
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import DTPHandler, TLS_DTPHandler, TLS_FTPHandler
from pyftpdlib.log import config_logging
from pyftpdlib.servers import FTPServer

from integrity_test import StrictUploadRace
from proxy_test import SECRET as PROXY_SECRET, USER as PROXY_USER, proxy
from sftp_performance_test import delayed_port

BINARY = Path(__file__).resolve().parents[1] / "miftp"
HOST = "127.0.0.1"
USER = "test"
PASSWORD = "loopback-only"


async def client(port, args, *command, host=HOST, failure=None, password=True, env=None):
    p = await asyncio.create_subprocess_exec(
        BINARY, "-H", host, "-P", str(port), "-u", USER, *(["-p", PASSWORD] if password else []),
        "-j", "4", "-q", "-v", *args, *command,
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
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
        expected = (failure,) if isinstance(failure, str) else failure
        assert any(reason in result for reason in expected), (failure, result)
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
    (remote / "héllo.bin").chmod(0o600)
    await client(port, args, "--resume", "--verify", "upload", source, "/dir")
    assert (remote / "héllo.bin").stat().st_mode & 0o777 == 0o600, "Widened private file permissions"
    assert (remote / "héllo.bin").read_bytes() == payload
    os.utime(remote / "héllo.bin", (1612325106,) * 2)
    partial = target / source.name / "héllo.bin"
    partial.parent.mkdir()
    partial.write_bytes(payload[:12345])
    await client(port, args, "--resume", "--verify", "download", "/dir/test files", target)
    assert int(partial.stat().st_mtime) == 1612325106
    for f in source.rglob("*"):
        if f.is_file():
            assert f.read_bytes() == (target / source.name / f.relative_to(source)).read_bytes()
    # Text representation is an FTP setting. SFTP always preserves bytes.
    text = source.parent / "line endings.txt"
    original = b"row 1\r\nrow 2\nlast"
    text.write_bytes(original)
    expected = original if "--sftp" in args else original.replace(b"\r\n", b"\n")
    await client(port, args, "--transfer-type", "auto", "--verify", "upload", text, "/")
    assert (root / "server" / text.name).read_bytes() == expected
    await client(port, args, "--transfer-type", "ascii", "--verify", "download", "/" + text.name, target)
    assert (target / text.name).read_bytes() == expected
    await client(port, args, "rm", "/" + text.name)
    outside = root / "server" / "kept"
    outside.mkdir()
    (outside / "notes").write_bytes(b"untouched")
    (remote.parent / "link").symlink_to("../kept", target_is_directory=True)
    await client(port, args, "rm", "/dir/link/notes", failure="Unsafe remote folder")
    await client(port, args, "upload", source / "empty", "/dir/link", failure="Unsafe remote folder")
    await client(port, args, "download", "/dir/link/notes", target, failure="Unsafe remote folder")
    assert not (target / "notes").exists() and not (outside / "empty").exists()
    await client(port, args, "rm", "/dir")
    assert not (root / "server" / "dir").exists()
    assert (outside / "notes").read_bytes() == b"untouched"
    print(f"PASS {args[0]} encrypted listings, nested uploads, verification, replacement, resume and removal")


async def desktop(port, args, root, *, sock=None):
    """No access to the user's session, keyring, desktop or saved settings."""
    protocol = args[0][2:]
    server = root / "server"
    if sock:
        root = root / "agent-ui"
    config = root / "config/miftp"
    config.mkdir(parents=True)
    (root / "runtime").mkdir(mode=0o700)
    env = dict(os.environ, HOME=str(root), XDG_CONFIG_HOME=str(root / "config"),
               XDG_CACHE_HOME=str(root / "cache"), XDG_DATA_HOME=str(root / "data"),
               XDG_RUNTIME_DIR=str(root / "runtime"), SDL_VIDEO_DRIVER="dummy",
               SDL_RENDER_DRIVER="software", MIFTP_REDUCED_MOTION="1",
               DBUS_SESSION_BUS_ADDRESS=f"unix:path={root}/no-session-bus")
    if "--proxy-user" in args:
        env["MIFTP_PROXY_PASSWORD"] = PROXY_SECRET
    if sock:
        env["SSH_AUTH_SOCK"] = str(sock)
    local = root / "local"
    local.mkdir(exist_ok=True)
    upload_name = "agent-up.txt" if sock else "desktop-up.txt"
    (local / upload_name).write_bytes(os.urandom(131072))
    (server / "desktop-down.txt").write_bytes(os.urandom(131074))

    def row(upload, name, account=USER, transport=protocol):
        return dict(protocol=transport, host=HOST, port=port, user=account, upload=upload,
                    local=str(local / name), remote="/" + name, size=0, priority=2, paused=False,
                    started=True, outcome=0, verify=True)

    journal = config / "queue.json"
    rows = [row(True, upload_name), row(False, "desktop-down.txt"),
            row(False, "wrong-user", account="other"), row(True, "wrong-protocol", transport="ftp")]
    checkpoints = {}
    if protocol == "sftp" and not sock:
        for policy in ("resume", "newer"):
            name = f"{policy}-checkpoint"
            item = row(True, name)
            item.update(size=6, policy=policy, started=policy == "resume", stage_id="123-456")
            (local / name).write_bytes(b"source")
            os.utime(local / name, (1_500_000_000,) * 2)
            if policy == "newer":
                (server / name).write_bytes(b"recent")
            key = f"123-456/true\0{item['local']}\0{item['remote']}"
            part = server / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part")
            part.write_bytes(b"new")
            checkpoints[item["remote"]] = part
            rows.append(item)
    journal.write_text(json.dumps(dict(version=1, paused=False, rows=rows)))
    # Start in the folder containing the key material. A desktop shortcut
    # can later reopen Quickconnect with a completely different working dir.
    # Keep the identity absolute to exercise a mixture of both kinds of path.
    initial = [arg.relative_to(root) if i == 2 and isinstance(arg, Path) and arg.is_relative_to(root) else arg
               for i, arg in enumerate(args)]
    child = await asyncio.create_subprocess_exec(
        BINARY, "-H", HOST, "-P", str(port), "-u", USER, *([] if sock else ["-p", PASSWORD]), "-j", "3",
        *initial, "gui", "/", env=env, cwd=root, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        for _ in range(250):
            assert child.returncode is None, child.returncode
            state = json.loads(journal.read_text())["rows"]
            if sum(bool(r["outcome"]) for r in state) == 2 + len(checkpoints):
                break
            await asyncio.sleep(.05)
        else:
            raise AssertionError([(r["remote"], r["outcome"], r.get("reason")) for r in state])
    finally:
        if child.returncode is None:
            child.terminate()
        try:
            output = await asyncio.wait_for(child.communicate(), 5)
        except asyncio.TimeoutError:
            child.kill()
            await child.wait()
            raise

    assert sum(r["outcome"] == 1 for r in state) == 2, state
    for path, part in checkpoints.items():
        assert part.exists() and part.read_bytes() == b"new", (path, part, state)
        assert next(r["outcome"] for r in state if r["remote"] == path) == 4, state
    if checkpoints:
        assert (server / "newer-checkpoint").read_bytes() == b"recent"
        assert not (server / "resume-checkpoint").exists()
    assert child.returncode == 0, (child.returncode, output)
    assert PASSWORD.encode() not in b"".join(output)
    for file in config.glob("*.json"):
        assert PASSWORD not in file.read_text() and PROXY_SECRET not in file.read_text(), file.name
    quick = json.loads((config / "quickconnect.json").read_text())
    assert quick["protocol"] == protocol and quick["host"] == HOST and quick["port"] == port
    assert quick["user"] == USER and not quick["keyring"]
    if "--proxy-user" in args:
        assert quick["proxy"]["user"] == PROXY_USER and quick["proxy"]["kind"] == "socks5"
        assert PROXY_SECRET.encode() not in b"".join(output)
    if protocol == "ftps":
        assert quick["ca_file"] == str(args[2]) and quick["active"]
    elif sock:
        assert quick["agent"] and not quick["identity"] and quick["known_hosts"] == str(args[2])
    else:
        assert quick["known_hosts"] == str(args[2]) and quick["identity"] == str(args[4])
    for name in (upload_name, "desktop-down.txt"):
        assert (local / name).read_bytes() == (server / name).read_bytes()
    pending = [r["remote"] for r in json.loads(journal.read_text())["rows"] if r["outcome"] == 0]
    assert sorted(pending) == ["/wrong-protocol", "/wrong-user"]
    print("PASS", protocol, "desktop transfers, account isolation and password-free Quickconnect")


def tls_pair(root, name):
    cert, key = root / f"{name}.pem", root / f"{name}.key"
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", key, "-out", cert, "-subj", "/CN=loopback",
        "-days", "1", "-addext", "subjectAltName=IP:127.0.0.1",
    ], capture_output=True, check=True)
    return cert, key


async def rotate_tls(root, handler, port, args, logins):
    # Keep the listener and hostname, replace the self-signed identity.
    cert, key = tls_pair(root, "replacement")
    handler.certfile, handler.keyfile, handler.ssl_context = str(cert), str(key), None
    before = len(logins)
    await client(port, args, "ls", "/", failure="certificate verification failed")
    assert len(logins) == before
    details = await client(port, [args[0], "--ca-file", cert], "ls", "/")
    digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text())).hexdigest().upper()
    assert len(logins) == before + 1 and digest in details
    print(f"PASS {args[0]} rejects a changed certificate before login and verifies the updated trust file")


async def stalled_handshake(options):
    # Accept the client greeting but send nothing. Readiness retries must
    # observe one inactivity deadline across the entire handshake.
    hello = asyncio.Event()

    async def silent(reader, writer):
        if await reader.read(4096):
            hello.set()
        await reader.read()
        writer.close()

    async with await asyncio.start_server(silent, HOST, 0) as server:
        args = [*options, "--timeout", "1", "--retries", "0"]
        await client(server.sockets[0].getsockname()[1], args, "ls", "/", failure="Timed out waiting for the server")
        assert hello.is_set()
    print(f"PASS Stalled {options[0]} handshake respects the inactivity deadline")


async def missing_close_notify(root, handler, port, args):
    class Abrupt(TLS_DTPHandler):
        def close(self):
            if self.receive and self.transfer_finished:
                # Complete STOR but close TCP without the TLS acknowledgement.
                return DTPHandler.close(self)
            super().close()

    source = root / "unconfirmed"
    source.write_bytes(b"new")
    target = root / "server" / source.name
    target.write_bytes(b"original")
    previous = set(target.parent.iterdir())
    original = handler.dtp_handler
    handler.dtp_handler = Abrupt
    try:
        await client(port, [*args, "--retries", "0"], "upload", source, "/", failure="TLS upload completion failed")
        assert target.read_bytes() == b"original"
        assert set(target.parent.iterdir()) == previous
    finally:
        handler.dtp_handler = original
    print("PASS FTPS keeps the original after a missing data close_notify")


async def passive_tls_batch(port, args, root, logins):
    # One authenticated control connection per command. The fixture
    # also requires TLS on every listing, upload and verification read.
    source, target = root / "album", root / "copy"
    source.mkdir()
    target.mkdir()
    for number in range(3):
        (source / str(number)).write_bytes(bytes([number]) * 8192)
    limit = [*args, "-j", "1", "--verify"]
    before = len(logins)
    await client(port, limit, "upload", source, "/")
    after = len(logins)
    await client(port, limit, "download", "/album", target)
    assert (after - before, len(logins) - after) == (1, 1)
    for item in source.iterdir():
        assert (target / "album" / item.name).read_bytes() == item.read_bytes()
    print("PASS direct passive FTPS keeps the scanner through verified transfers")


async def changed_scan_trust(port, args, root, handler):
    # The scanner authenticated with a custom CA. Replace the file at
    # the same path before the worker can take that connection.
    trust = root / "changing.pem"
    trust.write_bytes(args[2].read_bytes())
    other, _ = tls_pair(root, "other")
    old = handler.ftp_LIST
    auth = handler.ftp_AUTH
    attempts = 0
    album = root / "server" / "album"
    if os.environ.get("MIFTP_LARGE_TESTS") == "1":
        for number in range(3, 4100):
            (album / str(number)).touch()
    count = sum(1 for _ in album.iterdir())
    target = root / "refused-copy"
    target.mkdir()

    def replace(self, path):
        if Path(path).name == "album" and other.exists():
            other.replace(trust)
        return old(self, path)

    def count_auth(self, protocol):
        nonlocal attempts
        attempts += 1
        return auth(self, protocol)

    handler.ftp_LIST = replace
    handler.ftp_AUTH = count_auth
    try:
        started = asyncio.get_running_loop().time()
        result = await client(port, [*args[:2], trust, "-j", "1", "--retries", "0"],
                              "download", "/album", target, failure="certificate verification failed")
        elapsed = asyncio.get_running_loop().time() - started
    finally:
        handler.ftp_LIST = old
        handler.ftp_AUTH = auth
    assert not other.exists() and not any(path.is_file() for path in target.rglob("*"))
    # The scanner and one failed worker handshake must suffice, even
    # for a folder with many children. Retrying creates a fresh batch.
    assert f"ok=0/{count} skipped=0 failed={count}" in result
    assert attempts == 2, (attempts, count, elapsed)
    print(f"PASS FTPS rejects changed trust for {count} files in {elapsed:.3f}s with {attempts} handshakes")


async def explicit_tls(root):
    config_logging(level=logging.ERROR)
    server_root = root / "server"
    server_root.mkdir(parents=True)
    cert, key = tls_pair(root, "cert")
    await stalled_handshake(["--ftps-implicit", "--ca-file", cert])
    auth = DummyAuthorizer()
    auth.add_user(USER, PASSWORD, str(server_root), perm="elradfmwMT")
    logins = []

    class Handler(TLS_FTPHandler):
        certfile = str(cert)
        keyfile = str(key)
        authorizer = auth
        tls_control_required = True
        tls_data_required = True

        def _on_dtp_connection(self):
            # pyftpdlib 2.0.1 retains the active connector after handing
            # its socket to the data handler. Closing that stale connector
            # can unregister a different transfer which reused its fd.
            self._dtp_connector = None
            super()._on_dtp_connection()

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
        with proxy("http", auth=False, expected=HOST) as (url, seen):
            await client(port, [*args, "--proxy", url], "ls", "/")
            assert port in seen and any(p != port for p in seen)
        print("PASS HTTP CONNECT tunnels encrypted FTPS control and directory data")
        await passive_tls_batch(port, args, root, logins)
        await changed_scan_trust(port, args, root, Handler)
        await roundtrip(port, args, root)
        await missing_close_notify(root, Handler, port, args)
        await desktop(port, [*args, "--active"], root)
        assert logins
        await rotate_tls(root, Handler, port, args, logins)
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


async def agent_login(port, args, root, key):
    # Never reach the user's own agent or add anything to their keychain.
    sock = root / "test-agent.sock"
    env = dict(os.environ, HOME=str(root), SSH_AUTH_SOCK=str(sock), SSH_ASKPASS_REQUIRE="never")
    flags = [*args, "--ssh-agent"]
    await client(port, flags, "ls", "/", password=False, env=env, failure="Cannot reach SSH agent")
    agent = subprocess.Popen(["ssh-agent", "-D", "-a", sock], env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for _ in range(100):
            if sock.exists():
                break
            assert agent.poll() is None
            await asyncio.sleep(.02)
        assert sock.exists()
        await client(port, flags, "ls", "/", password=False, env=env, failure="SSH agent has no keys")
        bad = root / "unused"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", bad], env=env, check=True)
        subprocess.run(["ssh-add", "-q", bad], env=env, check=True)
        await client(port, flags, "ls", "/", password=False, env=env, failure="agent authentication failed")
        subprocess.run(["ssh-add", "-q", key], env=env, check=True)
        folder = root / "agent-upload"
        folder.mkdir()
        for i in range(8):
            (folder / str(i)).write_bytes(os.urandom(4100))
        await client(port, flags, "--verify", "upload", folder, "/", password=False, env=env)
        for f in folder.iterdir():
            assert f.read_bytes() == (root / "server" / folder.name / f.name).read_bytes()
        await desktop(port, flags, root, sock=sock)
        print("PASS SSH agent missing, empty, rejected and second key accepted across parallel transfers")
    finally:
        agent.terminate()
        agent.wait(timeout=5)


async def mixed_sftp_entries(port, args, root, lookups):
    folder = root / "server" / "mixed"
    (folder / "sub").mkdir(parents=True)
    (folder / "sub" / "empty").touch()
    (folder / "東京.txt").write_bytes(b"listed")
    (folder / "missing-size").write_bytes(b"resized")
    os.utime(folder / "東京.txt", (1612325106,) * 2)
    names = await client(port, args, "ls", "/mixed")
    assert "東京.txt" in names and "missing-size" in names and "sub" in names
    assert b"/mixed/sub" not in lookups, "A known directory needs no size lookup"
    target = root / "mixed-download"
    target.mkdir()
    await client(port, args, "--verify", "download", "/mixed", target)
    copy = target / "mixed"
    assert (copy / "sub" / "empty").read_bytes() == b""
    assert (copy / "東京.txt").read_bytes() == b"listed"
    assert int((copy / "東京.txt").stat().st_mtime) == 1612325106
    assert (copy / "missing-size").read_bytes() == b"resized"
    print("PASS SFTP recovers missing file type and size without looking up directory sizes")


async def failed_sftp_close(port, args, root):
    folder = root / "server" / "interrupted"
    folder.mkdir()
    original = folder / "report"
    original.write_bytes(b"original")
    source = root / "report"
    source.write_bytes(b"replacement")
    (root / "server" / "closing").mkdir()
    await client(port, args, "--timeout", "1", "ls", "/closing", failure="Error: ")
    await client(port, args, "sha256", "/interrupted/report", failure="SFTP close failed")
    await client(port, args, "--retries", "0", "--verify", "upload", source, "/interrupted",
                 failure="SFTP close failed")
    assert original.read_bytes() == b"original"
    print("PASS SFTP rejects incomplete readback and keeps the original after a failed close")


async def cancelled_sftp_read(port, hosts, root):
    target = root / "cancel"
    target.mkdir()
    (target / "target").write_bytes(b"original")
    (root / "server" / "target").write_bytes(b"S" * 131072)
    (root / "server" / "next").write_bytes(b"new")
    env = dict(os.environ, MIFTP_STALLED_SERVER=str(port), MIFTP_STALLED_ROOT=str(target),
               MIFTP_STALLED_SSH_HOSTS=str(hosts), BLOOD_NO_VERDICT_CACHE="1")
    process = await asyncio.create_subprocess_exec(
        "blood", "test", "--release", "-k", "Cancel one stalled socket",
        cwd=BINARY.parent, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=90)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise
    assert process.returncode == 0, (out, err)
    assert (target / "reading").exists() and (target / "target").read_bytes() == b"original"
    assert (target / "next").read_bytes() == b"new" and not list(target.glob(".miftp-*.part"))
    print("PASS cancelling a blocked SFTP read releases the worker for the next file")


async def bounded_sftp_reads(port, args, root, reads):
    folder = root / "server" / "tiny"
    folder.mkdir()
    target = root / "tiny-download"
    target.mkdir()
    data = os.urandom(8192)
    (folder / "file").write_bytes(data)
    (folder / "empty").touch()
    await client(port, args, "--verify", "download", "/tiny", target)
    assert (target / "tiny" / "file").read_bytes() == data
    assert (target / "tiny" / "empty").read_bytes() == b""
    # Both the transfer and the independent digest must read to EOF.
    # Leave room for libssh2 to pipeline a few packets per handle.
    for name in ("file", "empty"):
        offsets = [off for leaf, off in reads if leaf == name]
        assert offsets.count(0) == 2 and len(offsets) <= 8, (name, offsets)

    for name, content in (("grew", data), ("was-empty", b"")):
        (folder / name).write_bytes(content)
        await client(port, args, "--retries", "0", "download", f"/tiny/{name}", target,
                     failure="Download exceeded the expected file size")
        assert not (target / name).exists()
    print("PASS SFTP bounds read-ahead on small files and still rejects unexpected bytes")


async def delayed_sftp_reads(port, key, root):
    folder = root / "server" / "delayed"
    folder.mkdir()
    target = root / "delayed-download"
    target.mkdir()
    data = hashlib.shake_256(b"MiFTP delayed SFTP").digest(16 * 1024 * 1024 + 173)
    stamp = 1650000000
    async with delayed_port(port, 50) as forwarded:
        hosts = root / "delayed_hosts"
        hosts.write_bytes(f"[{HOST}]:{forwarded} ".encode() + key.export_public_key())
        args = ["--sftp", "--known-hosts", hosts, "--retries", "0"]
        source = folder / "payload"
        source.write_bytes(data)
        os.utime(source, (stamp, stamp))
        # Exercise an unaligned restart, a full data window and a second
        # independent pass over the remote file for verification.
        local = target / source.name
        local.write_bytes(data[:10001])
        await client(forwarded, args, "--resume", "--verify", "download", "/delayed/payload", target)
        assert local.read_bytes() == data and int(local.stat().st_mtime) == stamp
        for name, reason in (("extra", "Download exceeded the expected file size"),
                             ("short", "Incomplete download")):
            (folder / name).write_bytes(data)
            await client(forwarded, args, "download", f"/delayed/{name}", target, failure=reason)
            assert not (target / name).exists()
    print("PASS SFTP delayed reads verify a resumed file and reject short and oversized streams")


async def short_sftp_reads(port, args, root):
    folder = root / "server" / "short-reads"
    folder.mkdir()
    source = folder / "payload"
    data = os.urandom(196613)
    source.write_bytes(data)
    target = root / "short-download"
    target.mkdir()
    local = target / source.name
    local.write_bytes(data[:1001])
    await client(port, args, "--retries", "1", "--resume", "download", "/short-reads/payload", target)
    assert local.read_bytes() == data
    replacement = os.urandom(135091)
    local.write_bytes(replacement)
    await client(port, args, "--retries", "1", "--verify", "upload", local, "/short-reads")
    assert source.read_bytes() == replacement

    # A single short reply followed by a pipelined EOF can look like
    # a clean end of file instead of a libssh2 protocol error.
    small = folder / "one-more"
    small.write_bytes(data[:8193])
    copy = target / small.name
    await client(port, args, "--retries", "1", "download", "/short-reads/one-more", target)
    assert copy.read_bytes() == data[:8193]
    copy.write_bytes(replacement[:8193])
    await client(port, args, "--retries", "1", "--verify", "upload", copy, "/short-reads")
    assert small.read_bytes() == replacement[:8193]

    (folder / "refused").write_bytes(data)
    original = target / "refused"
    original.write_bytes(b"original")
    for retries in ("0", "1"):
        result = await client(port, args, "--retries", retries, "download", "/short-reads/refused", target,
                              failure="SFTP read failed")
        assert ("smaller requests" in result) == (retries == "1")
        assert original.read_bytes() == b"original"
    print("PASS SFTP recovers short replies within the retry limit and preserves originals on refusal")


async def short_sftp_readback(port, args, root, writes, reads):
    # Larger than the bounded cleanup read. Retry only the readback.
    local = root / "large"
    data = os.urandom(2 * 1024 * 1024 + 11)
    local.write_bytes(data)
    short = ("SFTP read failed", "Incomplete verification read")
    for case, retries, failure in (("retry", "1", None), ("stop", "0", short),
                                   ("edit", "2", "Partial upload changed"),
                                   ("late-edit", "1", "Partial upload changed"),
                                   ("close", "1", "SFTP close failed")):
        folder = root / "server" / ("readback-" + case)
        folder.mkdir()
        original = folder / local.name
        original.write_bytes(b"original")
        writes.clear()
        reads.clear()
        verify = "--verify-existing" if case == "late-edit" else "--verify"
        await client(port, args, "--retries", retries, verify, "upload", local, "/" + folder.name,
                     failure=failure)
        assert sum(writes) == len(data)
        starts = [i for i, (offset, _) in enumerate(reads) if offset == 0]
        expected_reads = {"retry": 2, "edit": 2, "late-edit": 3}
        assert len(starts) == expected_reads.get(case, 1), (case, starts)
        if len(starts) >= 2:
            assert max(size for _, size in reads[starts[1]:]) <= 8192
        if failure:
            assert original.read_bytes() == b"original"
            stage, = folder.glob(".miftp-*.part")
            assert stage.read_bytes() == (b"E" * len(data) if case in ("edit", "late-edit") else data)
        else:
            assert original.read_bytes() == data and not list(folder.glob(".miftp-*.part"))
    print("PASS SFTP retries short verification reads without resending or replacing changed files")


async def queued_sftp_rename(port, hosts, root, writes, renames):
    local = root / "queued"
    local.mkdir()
    remote = root / "server" / "queued"
    data = os.urandom(196613)
    expected = {"once": 2, "twice": 3, "zero": 1, "permanent": 2, "source": 1, "published": 1}
    for name in expected:
        (local / name).write_bytes(data)
        target = remote / name / "report"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"original")
        os.utime(target, (1577836800,) * 2)
    (remote.parent / "drop").mkdir()
    (remote.parent / "visible").mkdir()
    trusted = local / "known_hosts"
    trusted.write_bytes(hosts.read_bytes())
    (local / "known_hosts.fallback").write_bytes(hosts.read_bytes())
    (local / "fallback").write_bytes(data)
    env = dict(os.environ, MIFTP_RENAME_ROOT=str(local), MIFTP_RENAME_PORT=str(port),
               MIFTP_RENAME_HOSTS=str(trusted), BLOOD_NO_VERDICT_CACHE="1")
    process = await asyncio.create_subprocess_exec(
        "blood", "test", "--release", "--show-output", "-k", "Verified queued SFTP uploads",
        cwd=BINARY.parent, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=90)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise
    assert process.returncode == 0, (out, err)
    assert renames == expected, renames
    assert all((remote.parent / "drop" / name).read_bytes() == data for name in ("once", "zero", "twice", "fallback"))
    assert trusted.read_bytes() == b"@revoked " + hosts.read_bytes()
    assert (local / "known_hosts.fallback").read_bytes() == b"@revoked " + hosts.read_bytes()
    for name in expected:
        assert writes[name] == len(data), (name, writes)
        target = remote / name / "report"
        assert target.read_bytes() == (data if name in ("once", "twice", "published") else b"original")
        stages = list(target.parent.glob(".miftp-*.part"))
        if name == "source":
            assert (local / name).read_bytes() == b"E" * len(data)
            assert len(stages) == 1 and stages[0].read_bytes() == data
        else:
            assert not stages
    print("PASS SFTP refresh uses the publisher, replaces an expired worker and rejects a revoked host")
    print("PASS SFTP retries verified renames within budget and never resends an uncertain upload")


async def paused_sftp_readback(port, hosts, root, writes, reads, edit, before_hash=False, retry_rename=""):
    name = "pause-local" if before_hash else "pause-edit" if edit else "pause"
    remote = root / "server" / ("readback-" + name)
    remote.mkdir()
    original = remote / "report"
    original.write_bytes(b"original")
    data = os.urandom(2 * 1024 * 1024 + 11)
    writes.clear()
    reads.clear()
    local = root / name
    local.mkdir()
    if retry_rename == "finished-paused":
        (local / "twice").touch()
    if retry_rename:
        (local / "refuse-rename").write_text(retry_rename)
    (local / "report").write_bytes(data)
    os.utime(local / "report", (1577836800,) * 2)
    env = dict(os.environ, MIFTP_VERIFY_PORT=str(port), MIFTP_VERIFY_ROOT=str(local),
               MIFTP_VERIFY_SSH_HOSTS=str(hosts), BLOOD_NO_VERDICT_CACHE="1")
    process = await asyncio.create_subprocess_exec(
        "blood", "test", "--release", "--show-output", "-k", "Pause while retrying verification",
        cwd=BINARY.parent, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=90)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise
    assert (local / "paused").exists() and (local / "observed").exists(), (out, err)
    if retry_rename:
        assert (local / "refused").exists(), (out, err)
    assert sum(writes) == len(data)
    assert process.returncode == 0, (out, err)
    if retry_rename == "finished-paused":
        assert (local / "observed-again").exists(), (out, err)
    if retry_rename in ("finished", "finished-paused"):
        assert b"Rename not confirmed. Check the destination before retrying." in out + err, (out, err)
    if edit or retry_rename == "edit":
        assert (local / "changed").exists()
        stage, = remote.glob(".miftp-*.part")
        assert stage.read_bytes() == b"E" * len(data) and original.read_bytes() == b"original"
    else:
        assert original.read_bytes() == data and not list(remote.glob(".miftp-*.part"))
    if before_hash:
        assert reads and reads[0][0] == 0 and reads[0][1] > 8192
        if retry_rename:
            print(f"PASS SFTP checks publication after resumed verification ({retry_rename})")
            return
        print("PASS SFTP resumes after a pause at the first local verification read without resending")
        return
    # The original handle hits the short-read cap. Both the retry and
    # resumed handle must use small requests from their first packet.
    starts = [i for i, (offset, _) in enumerate(reads) if offset == 0]
    assert len(starts) >= 3, starts
    assert max(size for _, size in reads[starts[1]:]) <= 8192
    print(f"PASS SFTP paused verification checks the stage on resume (edit={edit}, retry rename={retry_rename})")


async def changed_sftp_downloads(port, args, root):
    folder = root / "server" / "retry-edits"
    folder.mkdir()
    target = root / "retry-edits"
    target.mkdir()
    data = os.urandom(196613)
    for name, reason in (("content", "Remote contents changed"),
                         ("resume", "Remote contents changed"),
                         ("resume-live", "SHA-256 differs from the approved source"),
                         ("timestamp", "Remote modification time changed"),
                         ("no-time", "Remote file changed")):
        source = folder / name
        source.write_bytes(data)
        os.utime(source, (1612325106,) * 2)
        resume = name.startswith("resume")
        original = b"L" * len(data) if resume else b"original"
        if resume or name == "no-time":
            (target / name).write_bytes(original)
        flags = ["--resume"] if resume else ["--verify"] if name == "content" else []
        retries = "0" if name == "resume-live" else "1"
        await client(port, args, "--retries", retries, *flags, "download", f"/retry-edits/{name}", target,
                     failure=reason)
        if resume or name == "no-time":
            assert (target / name).read_bytes() == original
        else:
            assert not (target / name).exists()
    for name in ("grew", "truncated"):
        source = folder / name
        source.write_bytes(data)
        flags = ["--resume"] if name == "truncated" else []
        await client(port, args, "--retries", "0", *flags, "--verify", "download",
                     f"/retry-edits/{name}", target, failure="Remote file changed")
        assert not (target / name).exists()
    assert not list(target.glob(".miftp-*.part"))
    print("PASS SFTP retries retain the first full download and recheck source metadata before publication")


async def untimed_sftp_uploads(port, args, root):
    folder = root / "server" / "untimed"
    folder.mkdir()
    for name, flag, reason in (("during-stage", "--verify", "Remote contents changed"),
                               ("during-check", "--verify-existing", "Cannot verify the original"),
                               ("resume-check", "--resume", "Cannot verify the original")):
        remote = folder / name
        source = root / name
        remote.write_bytes(b"original")
        source.write_bytes(b"replaced" if flag == "--resume" else os.urandom(196613))
        await client(port, args, "--retries", "1", flag, "upload", source, "/untimed", failure=reason)
        assert remote.read_bytes() == b"modified"
    assert not list(folder.glob(".miftp-*.part"))
    print("PASS SFTP keeps an edited destination when its modification time is unavailable")


async def sftp_stage_change(port, args, root):
    folder = root / "server" / "replaced-stage"
    folder.mkdir()
    local = root / "notes"
    original = folder / local.name
    local.write_bytes(b"new")
    original.write_bytes(b"old")
    original.chmod(0o600)
    await client(port, args, "--verify", "--retries", "1", "upload", local, "/replaced-stage",
                 failure="Partial upload changed")
    assert original.read_bytes() == b"old" and original.stat().st_mode & 0o777 == 0o600
    replacement, = folder.glob(".miftp-*.part")
    assert replacement.read_bytes() == b"another writer"
    print("PASS SFTP preserves a replacement at the temporary name after readback")


async def sftp_upload_modes(port, args, root, requests):
    source = root / "private"
    source.write_bytes(b"replacement")
    # Each request records the exclusive OPEN mode, then any CHMOD.
    for name, local, prior, expected, final in (
        ("private", 0o600, None, [0o600], 0o600),
        ("replace", 0o644, 0o600, [0o600], 0o600),
        ("readonly", 0o400, None, [0o600, 0o400], 0o400),
        ("executable", 0o644, 0o750, [0o640, 0o750], 0o750),
        ("ignored", 0o600, None, [0o600, 0o600], 0o600),
        ("masked-new", 0o640, None, [0o640], 0o600),
        ("masked-old", 0o600, 0o640, [0o640, 0o640], 0o640),
        ("denied", 0o644, 0o600, [0o600, 0o600], None),
    ):
        folder = root / "server" / ("mode-" + name)
        folder.mkdir()
        source.chmod(local)
        remote = folder / source.name
        if prior is not None:
            remote.write_bytes(b"original")
            remote.chmod(prior)
        requests.clear()
        failure = "Cannot retain remote permissions" if final is None else None
        await client(port, args, "--retries", "0", "--verify", "upload", source, "/" + folder.name, failure=failure)
        assert requests == expected, (name, requests)
        assert remote.read_bytes() == (b"original" if failure else source.read_bytes())
        assert remote.stat().st_mode & 0o777 == (prior if failure else final)
        assert not list(folder.glob(".miftp-*.part"))
    print("PASS SFTP requests restricted stages and verifies masked or ignored permissions")


async def sftp_upload_times(port, args, root):
    source = root / "dated"
    source.write_bytes(b"replacement")
    # SFTP v3 carries whole seconds. Some filesystems round to an
    # adjacent even second, in either direction.
    os.utime(source, ns=(1612325107987654321,) * 2)
    for name, expected in (("seconds", 1612325107), ("round-down", 1612325106), ("round-up", 1612325108)):
        folder = root / "server" / name
        folder.mkdir()
        await client(port, args, "--retries", "0", "upload", source, f"/{name}")
        assert int((folder / source.name).stat().st_mtime) == expected
    folder = root / "server" / "ignored-time"
    folder.mkdir()
    remote = folder / source.name
    for replace in (False, True):
        if replace:
            remote.write_bytes(b"original")
            remote.chmod(0o600)
        await client(port, args, "--retries", "0", "--verify", "upload", source, "/ignored-time",
                     failure="did not retain the modification time")
        assert (remote.read_bytes() == b"original") if replace else not remote.exists()
        assert not list(folder.glob(".miftp-*.part"))
    await client(port, args, "--no-preserve-time", "--verify", "upload", source, "/ignored-time")
    assert remote.read_bytes() == source.read_bytes() and remote.stat().st_mode & 0o777 == 0o600
    print("PASS SFTP checks reported upload times and accepts whole and two-second resolution")


async def strict_sftp_edits(port, args, root, races):
    source = root / "strict-upload"
    for edit_stage in (True, False):
        folder = root / "server" / ("strict-stage" if edit_stage else "strict-original")
        folder.mkdir()
        race = StrictUploadRace(source, folder, edit_stage)
        races[folder] = race
        await client(port, args, "--verify-existing", "--retries", "1", "upload", source, "/" + folder.name,
                     failure="Partial upload changed" if edit_stage else "Remote contents changed")
        race.check()
    print("PASS SFTP keeps same-time edits to either file during strict upload comparison")


async def same_time_sftp_uploads(port, args, root, reads):
    local = root / "same-time"
    remote = root / "server" / local.name
    local.mkdir()
    remote.mkdir()
    source = local / "report"
    target = remote / source.name
    source.write_bytes(b"client")
    for flags in (["--resume"], ["--resume", "--verify"], ["--skip", "--verify"]):
        # Matching folder contents need only the existing equality read.
        target.write_bytes(source.read_bytes())
        os.utime(target, (1612325106,) * 2)
        before = target.stat()
        reads.clear()
        result = await client(port, args, "--retries", "0", *flags, "upload", local, "/")
        assert "skipped=1" in result and reads == ["report"], (flags, result, reads)
        assert target.stat().st_ino == before.st_ino and target.stat().st_mtime_ns == before.st_mtime_ns

        # A different equal-length file needs a replacement. The server
        # edits the destination during staging, retaining size and time.
        target.write_bytes(b"server")
        os.utime(target, (1612325106,) * 2)
        await client(port, args, "--retries", "0", *flags, "upload", source, "/same-time",
                     failure="Remote contents changed")
        assert target.read_bytes() == b"edited" and not list(remote.glob(".miftp-*.part"))
    print("PASS SFTP preserves same-second edits and reads an unchanged resume or skip target once")


async def sftp_scanner_login(port, args, root, hosts, auth_attempts):
    # A complete, flat inventory can hand its authenticated session to
    # one worker without skipping either direction's verification.
    source = root / "handoff"
    source.mkdir()
    files = {"one": b"first", "two": b"second"}
    for name, data in files.items():
        (source / name).write_bytes(data)
    flags = [*args, "-j", "1", "--verify", "--retries", "0"]
    for transfer in [("upload", source, "/"), ("download", "/handoff", root / "received")]:
        before = len(auth_attempts)
        await client(port, flags, *transfer)
        assert len(auth_attempts) == before + 1, transfer[0]
    assert {p.name: p.read_bytes() for p in (root / "received" / "handoff").iterdir()} == files

    # Replacing the policy during discovery or during the final root
    # probe must stop the transfer before a file is opened.
    trusted = hosts.read_bytes()
    for name in ("revoked-at-handoff", "revoked-during-probe"):
        source = root / name
        source.write_bytes(b"must stay local")
        before = len(auth_attempts)
        try:
            await client(port, flags, "upload", source, "/", failure="revocation")
            assert len(auth_attempts) == before + 1 and hosts.read_bytes() == b"@revoked " + trusted
            assert not (root / "server" / name).exists()
        finally:
            hosts.write_bytes(trusted)

    # The server can close the channel immediately after a successful
    # scan. A fresh login is still available with retries disabled.
    source = root / "expired-scanner"
    source.write_bytes(b"fresh channel")
    before = len(auth_attempts)
    await client(port, flags, "upload", source, "/")
    assert len(auth_attempts) == before + 2 and (root / "server" / source.name).read_bytes() == source.read_bytes()
    print("PASS SFTP reuses a clean scanner, rechecks host revocation and replaces an expired login")


async def ssh(root):
    server_root = root / "server"
    server_root.mkdir(parents=True)
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    key = root / "key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", PASSWORD, "-f", key], check=True)
    user_key = asyncssh.read_public_key(str(key) + ".pub")
    plain = root / "unprotected-test-key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", plain], check=True)
    plain_key = asyncssh.read_public_key(str(plain) + ".pub")
    auth_attempts = []
    lookups = []
    attempts = {}
    mode_requests = []
    same_time_reads = []
    tiny_reads = []
    races = {}
    readback_writes = []
    readback_reads = []
    queued_writes, renames = {}, {}

    class Files(asyncssh.SFTPServer):
        async def posix_rename(self, oldpath, newpath):
            target = server_root / os.fsdecode(newpath).lstrip("/")
            if newpath.startswith(b"/queued/"):
                name = target.parent.name
                renames[name] = renames.get(name, 0) + 1
                assert target.read_bytes() == b"original"
                if name == "published":
                    super().posix_rename(oldpath, newpath)
                elif name == "source":
                    source = root / "queued" / name
                    stamp = source.stat()
                    source.write_bytes(b"E" * stamp.st_size)
                    os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                if name == "permanent" or renames[name] <= (2 if name == "twice" else 1):
                    raise asyncssh.SFTPFailure("Temporary rename refusal")
            local = root / target.parent.name.removeprefix("readback-")
            if newpath in (b"/readback-pause-local/report", b"/readback-pause/report") and (local / "refuse-rename").exists():
                assert (local / "observed").exists()
                assert target.read_bytes() == b"original"
                mode = (local / "refuse-rename").rename(local / "refused").read_text()
                if mode == "edit":
                    stage = server_root / os.fsdecode(oldpath).lstrip("/")
                    stamp = stage.stat()
                    stage.write_bytes(b"E" * stamp.st_size)
                    os.utime(stage, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                    assert stage.stat().st_mtime_ns == stamp.st_mtime_ns
                    (local / "changed").touch()
                elif mode in ("finished", "finished-paused"):
                    # The operation succeeded but the reply did not.
                    super().posix_rename(oldpath, newpath)
                    (local / "changed").touch()
                    if mode == "finished-paused":
                        # Pause after publication, before the negative reply.
                        (local / "retry-again").touch()
                        for _ in range(500):
                            if (local / "paused-again").exists():
                                (local / "observed-again").touch()
                                break
                            await asyncio.sleep(.005)
                raise asyncssh.SFTPFailure("Temporary rename refusal")
            return super().posix_rename(oldpath, newpath)

        def rename(self, oldpath, newpath):
            result = super().rename(oldpath, newpath)
            if newpath in (b"/drop/once", b"/drop/zero", b"/drop/twice", b"/drop/fallback"):
                self.published = newpath
                (server_root / "visible" / "sibling").touch()
                if newpath in (b"/drop/zero", b"/drop/fallback"):
                    asyncio.get_running_loop().call_soon(self.channel.close)
            return result

        async def scandir(self, path):
            if path == b"/visible":
                if not getattr(self, "published", None) and not (server_root / "drop" / "zero").exists():
                    raise asyncssh.SFTPPermissionDenied("Only the publishing session can refresh")
                if getattr(self, "published", None) == b"/drop/twice":
                    trusted = root / "queued" / "known_hosts"
                    trusted.write_bytes(b"@revoked " + trusted.read_bytes())
                if (server_root / "drop" / "fallback").exists():
                    # The publisher expired. Trust can change during the fresh listing too.
                    assert not getattr(self, "published", None)
                    trusted = root / "queued" / "known_hosts.fallback"
                    trusted.write_bytes(b"@revoked " + trusted.read_bytes())
            if path == b"/closing":
                # End the session after READDIR returns EOF, before CLOSE.
                asyncio.get_running_loop().call_soon(self.channel.close)
                return
            async for item in super().scandir(path):
                if path == b"/mixed":
                    if item.filename == "東京.txt".encode():
                        item.attrs.permissions &= 0o7777  # No file type in READDIR
                    elif item.filename in (b"missing-size", b"sub"):
                        item.attrs.size = None
                yield item

        async def lstat(self, path):
            lookups.append(path)
            if path == b"/revoked-during-probe":
                self.revoke_after_scan = True
            if path == b"/revoked-at-handoff" or (path == b"/" and getattr(self, "revoke_after_scan", False)):
                replacement = hosts.with_suffix(".new")
                replacement.write_bytes(b"@revoked " + hosts.read_bytes())
                replacement.replace(hosts)
            if path == b"/expired-scanner" and lookups.count(path) == 1:
                asyncio.get_running_loop().call_soon(self.channel.close)
            attrs = super().lstat(path)
            if path.startswith(b"/readback-pause-local/") and path.endswith(b".part"):
                # Hold the completed stage's metadata reply so the pause
                # lands before hash_local and before any stage readback.
                local = root / "pause-local"
                if not (local / "retry").exists():
                    assert not readback_reads and sum(readback_writes) == (local / "report").stat().st_size
                    (local / "retry").touch()
                    for _ in range(500):
                        if (local / "paused").exists():
                            (local / "observed").touch()
                            break
                        await asyncio.sleep(.005)
            if path == b"/retry-edits/no-time" or (path.startswith(b"/untimed/") and not path.endswith(b".part")):
                attrs = asyncssh.SFTPAttrs.from_local(attrs)
                attrs.atime = attrs.mtime = None
            return attrs

        def open(self, path, pflags, attrs):
            f = super().open(path, pflags, attrs)
            if races and pflags & asyncssh.FXF_WRITE:
                name = Path(os.fsdecode(f.name))
                if name.parent in races:
                    races[name.parent].stores.append(name)
            if path.startswith(b"/mode-") and pflags & asyncssh.FXF_EXCL:
                mode_requests.append(attrs.permissions & 0o777)
                if path.startswith(b"/mode-masked-"):
                    os.fchmod(f.fileno(), 0o600)
                if path.startswith((b"/mode-ignored/", b"/mode-denied/")):
                    os.fchmod(f.fileno(), 0o644)
            return f

        def setstat(self, path, attrs):
            if path.startswith(b"/mode-") and attrs.permissions is not None:
                mode_requests.append(attrs.permissions & 0o777)
                if path.startswith(b"/mode-denied/"):
                    return
            if attrs.mtime is not None:
                if path.startswith(b"/ignored-time/"):
                    return
                if path.startswith(b"/round-down/"):
                    attrs.mtime &= ~1
                if path.startswith(b"/round-up/"):
                    attrs.mtime = (attrs.mtime + 1) & ~1
            return super().setstat(path, attrs)

        def write(self, file_obj, offset, data):
            path = Path(os.fsdecode(file_obj.name))
            if path.parent.name.startswith("readback-"):
                readback_writes.append(len(data))
            if path.parent.parent == server_root / "queued":
                name = path.parent.name
                queued_writes[name] = queued_writes.get(name, 0) + len(data)
            if path.parent.name == "same-time" and path.suffix == ".part" and offset == 0:
                target = path.parent / "report"
                if target.read_bytes() == b"server":
                    target.write_bytes(b"edited")
                    os.utime(target, (1612325106,) * 2)
            return super().write(file_obj, offset, data)

        async def read(self, file_obj, offset, size):
            path = Path(os.fsdecode(file_obj.name))
            if offset == 0 and path.parent in races:
                races[path.parent].reading(path)
            if path.parent.name.startswith("readback-") and path.suffix == ".part":
                readback_reads.append((offset, size))
            if path.parent.name == "readback-late-edit" and path.name == "large" and offset == 0:
                # The second destination read follows the successful
                # verification retry. Change the sibling during that read.
                attempts[path] = attempts.get(path, 0) + 1
                if attempts[path] == 2:
                    assert sum(off == 0 for off, _ in readback_reads) == 2
                    stage, = path.parent.glob(".miftp-*.part")
                    stamp = stage.stat()
                    stage.write_bytes(b"E" * stamp.st_size)
                    os.utime(stage, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                    assert stage.stat().st_mtime_ns == stamp.st_mtime_ns
            if path.parent.name in ("readback-pause", "readback-pause-edit") and path.suffix == ".part":
                if offset == 0:
                    attempts[path] = attempts.get(path, 0) + 1
                    if attempts[path] == 2:
                        local = root / path.parent.name.removeprefix("readback-")
                        (local / "retry").touch()
                        for _ in range(500):
                            if (local / "paused").exists():
                                if local.name == "pause-edit":
                                    stamp = path.stat()
                                    path.write_bytes(b"E" * stamp.st_size)
                                    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                                    assert path.stat().st_mtime_ns == stamp.st_mtime_ns
                                    (local / "changed").touch()
                                (local / "observed").touch()
                                break
                            await asyncio.sleep(.005)
            if (path.parent.name.startswith("readback-") and path.parent.name != "readback-pause-local"
                    and path.suffix == ".part" and offset >= 750000):
                size = min(size, 8192)
            if path == server_root / "target" and offset == 0:
                (root / "cancel" / "reading").touch()
                await asyncio.sleep(3.5)
            if path.parent.name == "delayed" and offset == 0:
                if path.name == "extra":
                    with path.open("ab") as out:
                        out.write(b"+")
                elif path.name == "short":
                    with path.open("r+b") as out:
                        out.truncate(path.stat().st_size - 1)
            if path.parent.name == "tiny":
                tiny_reads.append((path.name, offset))
                if offset == 0 and path.name in ("grew", "was-empty"):
                    with path.open("ab") as out:
                        out.write(b"+")
            if path.parent.name == "same-time" and offset == 0:
                same_time_reads.append(path.name)
            if path.parent.name == "retry-edits":
                if offset == 0:
                    attempts[path] = attempts.get(path, 0) + 1
                if path.name in ("content", "resume", "resume-live"):
                    # Edit after a complete download or resume comparison,
                    # keeping the original size and timestamp.
                    if attempts[path] == 2 and offset == 0:
                        path.write_bytes(b"X" * path.stat().st_size)
                        os.utime(path, (1612325106,) * 2)
                        if path.name != "resume-live":
                            raise asyncssh.SFTPFailure("Interrupted verification")
                elif attempts[path] == 1 and path.name not in ("grew", "truncated"):
                    raise asyncssh.SFTPFailure("Retry this read")
                elif attempts[path] == 3 and offset == 0 and path.name == "timestamp":
                    os.utime(path, (1612328706,) * 2)
            if path.parent.name == "untimed" and offset == 0:
                target = path.parent / ("during-stage" if path.suffix == ".part" else path.name)
                if target.name in ("during-check", "resume-check") or path.suffix == ".part":
                    if target.read_bytes() == b"original":
                        target.write_bytes(b"modified")
                        raise asyncssh.SFTPFailure("File edited concurrently")
            if b"/short-reads/" in os.fsencode(file_obj.name):
                if os.fsencode(file_obj.name).endswith(b"/refused"):
                    raise asyncssh.SFTPPermissionDenied("Read refused")
                size = min(size, 8192)
            return super().read(file_obj, offset, size)

        def close(self, file_obj):
            sending = not file_obj.writable()
            interrupt = sending and b"/interrupted/" in os.fsencode(file_obj.name)
            path = Path(os.fsdecode(file_obj.name))
            super().close(file_obj)
            if sending and path.parent in races:
                races[path.parent].sent(path)
            if sending and path.suffix == ".part":
                if path.parent.name == "readback-close":
                    raise asyncssh.SFTPFailure("Read close interrupted")
                if path.parent.name == "readback-edit" and path not in attempts:
                    attempts[path] = 1
                    stamp = path.stat()
                    path.write_bytes(b"E" * stamp.st_size)
                    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            if sending and path.parent.name == "replaced-stage" and path.suffix == ".part":
                replacement = path.with_name("new-file")
                replacement.write_bytes(b"another writer")
                replacement.replace(path)
            if path.name == "no-time" and attempts.get(path) == 3:
                # The second full stream ended. The file then grew before publication.
                with path.open("ab") as out:
                    out.write(b"more")
            if path.name in ("grew", "truncated") and attempts.get(path) == 2:
                # A fresh verified download can finish both reads without
                # needing to recover from an earlier SFTP failure.
                with path.open("ab") as out:
                    if path.name == "grew":
                        out.write(b"more")
                    else:
                        out.truncate(23)
            if interrupt:
                raise asyncssh.SFTPFailure("Read close interrupted")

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
            return username == USER and key in (user_key, plain_key)

    async with await asyncssh.create_server(
        Server, HOST, 0, server_host_keys=[host_key],
        sftp_factory=lambda ch: Files(ch, chroot=os.fsencode(server_root)),
    ) as server:
        port = server.get_port()
        hosts = root / "known_hosts"
        args = ["--sftp", "--known-hosts", hosts]
        await stalled_handshake(args)
        address = f"[{HOST}]:{port} ".encode()
        await client(port, args, "ls", "/", failure="known_hosts")
        hosts.write_bytes(address + user_key.export_public_key())
        await client(port, args, "ls", "/", failure="host key mismatch")
        hosts.write_bytes(f"[{HOST}]:1 ".encode() + host_key.export_public_key())
        await client(port, args, "ls", "/", failure="Unknown SSH host")
        assert not auth_attempts
        print("PASS SSH refuses missing, changed and wrong-port host keys before login")
        # DNS case is immaterial even when the saved entry is mixed-case,
        # hashed with ssh-keygen or associated with an OpenSSH restriction.
        name = f"[localhost]:{port} ".encode()
        mixed = f"[LocalHost]:{port} ".encode()
        hosts.write_bytes(name + user_key.export_public_key())
        await client(port, args, "ls", "/", host="LOCALHOST", failure="host key mismatch")
        hosts.write_bytes(b"@revoked " + mixed + host_key.export_public_key())
        await client(port, args, "ls", "/", host="localhost", failure="revocation")
        assert not auth_attempts
        hosts.write_bytes(mixed + host_key.export_public_key())
        await client(port, args, "ls", "/", host="localhost")
        hosts.write_bytes(name + host_key.export_public_key())
        subprocess.run(["ssh-keygen", "-H", "-f", hosts], check=True, capture_output=True)
        assert hosts.read_bytes().startswith(b"|1|")
        await client(port, args, "ls", "/", host="LOCALHOST")
        print("PASS SSH matches DNS case for literal and hashed host keys, mismatches and revocations")
        hosts.write_bytes(address + host_key.export_public_key())
        await client(port, [*args, "--identity", key], "ls", "/", password=False, failure="passphrase")
        await client(port, [*args, "--identity", key], "ls", "/")
        await client(port, [*args, "--identity", plain], "ls", "/", password=False)
        print("PASS SSH key authentication with and without a passphrase")
        await sftp_scanner_login(port, args, root, hosts, auth_attempts)
        await agent_login(port, args, root, plain)
        with proxy("socks5", auth=False, expected=HOST, ports=[port]) as (url, seen):
            await client(port, [*args, "--proxy", url], "ls", "/")
            assert port in seen
        print("PASS SOCKS5 tunnels SFTP and checks the original target host key")
        await roundtrip(port, args, root)
        with proxy("socks5", expected=HOST, ports=[port]) as (url, seen):
            await desktop(port, [*args, "--identity", key, "--proxy", url, "--proxy-user", PROXY_USER], root)
            assert len(seen) >= 3
        assert auth_attempts
        await mixed_sftp_entries(port, args, root, lookups)
        await failed_sftp_close(port, args, root)
        await cancelled_sftp_read(port, hosts, root)
        await bounded_sftp_reads(port, args, root, tiny_reads)
        await delayed_sftp_reads(port, host_key, root)
        await short_sftp_reads(port, args, root)
        await short_sftp_readback(port, args, root, readback_writes, readback_reads)
        await paused_sftp_readback(port, hosts, root, readback_writes, readback_reads, False, before_hash=True)
        for edit in (False, True):
            await paused_sftp_readback(port, hosts, root, readback_writes, readback_reads, edit)
        # Repeat both pauses with one temporary rename refusal after resume.
        for name, mode in (("pause-local", "retry"), ("pause", "retry"),
                           ("pause-local", "edit"), ("pause-local", "finished"),
                           ("pause-local", "finished-paused")):
            (root / name).rename(root / f"{name}-before-{mode}")
            remote = server_root / ("readback-" + name)
            remote.rename(remote.with_name(f"{remote.name}-before-{mode}"))
            for path in list(attempts):
                if path.parent == remote:
                    del attempts[path]
            await paused_sftp_readback(port, hosts, root, readback_writes, readback_reads, False,
                                       before_hash=name == "pause-local", retry_rename=mode)
        await queued_sftp_rename(port, hosts, root, queued_writes, renames)
        await changed_sftp_downloads(port, args, root)
        await untimed_sftp_uploads(port, args, root)
        await sftp_upload_modes(port, args, root, mode_requests)
        await sftp_upload_times(port, args, root)
        await sftp_stage_change(port, args, root)
        await same_time_sftp_uploads(port, args, root, same_time_reads)
        await strict_sftp_edits(port, args, root, races)


async def main():
    with tempfile.TemporaryDirectory(prefix="miftp-secure-") as d:
        if "--sftp" not in sys.argv:
            await refuse_tls()
            await explicit_tls(Path(d) / "ftps")
        if "--ftps" not in sys.argv:
            await ssh(Path(d) / "sftp")


if __name__ == "__main__":
    asyncio.run(main())
