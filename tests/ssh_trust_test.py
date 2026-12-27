#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""First-contact SSH checks with throwaway keys and a private Xvfb desktop."""

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile

import asyncssh

ROOT = Path(__file__).resolve().parents[1]
BINARY = Path(os.environ.get("MIFTP_BIN", ROOT / "miftp")).resolve()
HOST = "127.0.0.1"


async def wait(test, timeout=6):
    for _ in range(timeout * 20):
        if test():
            return
        await asyncio.sleep(.05)
    raise AssertionError(f"Timed out waiting for {test!r}")


async def test(root, env, listener):
    key = asyncssh.generate_private_key("ssh-ed25519")
    other = asyncssh.generate_private_key("ssh-ed25519")
    fingerprint = key.get_fingerprint("sha256")
    password = secrets.token_hex(12)
    attempts, sessions = [], []
    config = root / "config/miftp"
    pins = config / "ssh-trust"
    hosts = root / ".ssh/known_hosts"
    hosts.parent.mkdir(mode=0o700)

    class Server(asyncssh.SSHServer):
        def connection_made(self, conn):
            sessions.append(conn)

        def begin_auth(self, username):
            attempts.append(username)
            return True

        def password_auth_supported(self):
            return True

        def validate_password(self, username, value):
            return username == "bench" and value == password

    def listen(hostkey):
        # Keep the same loopback port reserved during host-key rotation.
        # Each server closes only its own duplicate of the socket.
        return asyncssh.listen(sock=listener.dup(), server_factory=Server, server_host_keys=[hostkey],
                               sftp_factory=lambda chan: asyncssh.SFTPServer(chan, chroot=os.fsencode(root)))

    def mouse(*args):
        subprocess.run(["xdotool", *args], env=env, check=True, timeout=4)

    def enter(value):
        mouse("key", "ctrl+a")
        mouse("type", "--delay", "4", "--", value)
        mouse("key", "Return")

    @asynccontextmanager
    async def desktop(*extra):
        sessions.clear()
        child = await asyncio.create_subprocess_exec(*command, *extra, "gui", "/", env=env, cwd=root,
                                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            await wait(lambda: sessions or child.returncode is not None)
            await asyncio.sleep(.7)
            assert child.returncode is None, await child.communicate()
            mouse("search", "--onlyvisible", "--name", "^MiFTP$", "windowfocus")
            yield
        finally:
            if child.returncode is None:
                child.terminate()
            try:
                output = await asyncio.wait_for(child.communicate(), 5)
            except asyncio.TimeoutError:
                child.kill()
                await child.wait()
                raise
            assert password.encode() not in b"".join(output)

    async with await listen(key) as server:
        port = server.get_port()
        command = [BINARY, "--sftp", "-H", HOST, "-P", str(port), "-u", "bench", "-p", password, "--retries", "0"]
        entry = f"[{HOST}]:{port} ".encode()
        # A known DNS endpoint with a changed key must stay blocked even
        # if the user pastes the new fingerprint with another host casing.
        hosts.write_bytes(f"[localhost]:{port} ".encode() + other.export_public_key())
        async with desktop("-H", "LOCALHOST"):
            enter(fingerprint)
            await asyncio.sleep(.3)
        assert not attempts and not list(pins.glob("*.json"))
        # Neither a previously recorded different algorithm nor an OpenSSH
        # revocation is a new host. An unrelated host entry is harmless.
        for data in (entry + asyncssh.generate_private_key("ecdsa-sha2-nistp256").export_public_key(),
                     b"@revoked " + entry + key.export_public_key()):
            hosts.write_bytes(data)
            async with desktop():
                enter(fingerprint)
                await asyncio.sleep(.3)
                assert not attempts and not list(pins.glob("*.json")), data
        hosts.unlink()
        async with desktop():
            mouse("key", "Return", "Escape")
            await asyncio.sleep(.2)
            assert not attempts and not list(pins.glob("*.json"))
        async with desktop():
            if os.environ.get("MIFTP_TRUST_SCREENSHOT"):
                subprocess.run(["magick", "import", "-window", "root", os.environ["MIFTP_TRUST_SCREENSHOT"]],
                               env=env, check=True)
            enter(other.get_fingerprint("sha256"))
            await asyncio.sleep(.2)
            assert not attempts and not list(pins.glob("*.json"))
            enter(fingerprint)
            await wait(lambda: (config / "quickconnect.json").is_file())
            assert attempts == ["bench"]
        records = list(pins.glob("*.json"))
        assert len(records) == 1 and not hosts.exists()
        stored = records[0].read_bytes()
        assert json.loads(stored)["fingerprint"] == fingerprint
        assert password.encode() not in stored
        attempts.clear()
        async with desktop():
            await wait(lambda: attempts)
        attempts.clear()
        # A desktop decision cannot implicitly authorize the CLI or override
        # an explicitly selected host file.
        proc = await asyncio.create_subprocess_exec(*command, "ls", "/", env=env, cwd=root,
                                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(), 6)
        assert proc.returncode == 1 and b"known_hosts" in err and not attempts, (out, err)
        custom = root / "custom"
        custom.write_text("")
        async with desktop("--known-hosts", custom):
            enter(fingerprint)
            await asyncio.sleep(.2)
            assert not attempts and custom.read_text() == ""
        hosts.write_bytes(f"[{HOST}]:{port} ".encode() + other.export_public_key())
        async with desktop():
            enter(fingerprint)
            await asyncio.sleep(.2)
            assert not attempts, "MiFTP pin overrode a changed OpenSSH key"
        hosts.unlink()

    # Queue recovery must not log in or write a byte after the key changes.
    source = root / "queued.bin"
    source.write_bytes(os.urandom(2048))
    target = root / "downloads" / source.name
    target.parent.mkdir()
    queue = config / "queue.json"
    row = dict(protocol="sftp", host=HOST, port=port, user="bench", upload=False,
               local=str(target), remote="/" + source.name, size=0, priority=2,
               paused=False, started=True, outcome=0, verify=True)
    queue.write_text(json.dumps(dict(version=1, paused=False, rows=[row])))

    async with await listen(other):
        async with desktop():
            enter(other.get_fingerprint("sha256"))
            await asyncio.sleep(.3)
            assert not attempts and records[0].read_bytes() == stored
    assert not list(target.parent.iterdir()) and json.loads(queue.read_text())["rows"][0]["outcome"] == 0
    async with await listen(key):
        async with desktop():
            await wait(lambda: json.loads(queue.read_text())["rows"][0]["outcome"] == 1)
    assert target.read_bytes() == source.read_bytes()
    print("PASS Queued SFTP waits for the originally verified server key")
    print("PASS SSH first contact, cancellation, wrong fingerprint, reuse, CLI isolation and changed keys")


def main():
    with tempfile.TemporaryDirectory(prefix="miftp-trust-") as tmp:
        root = Path(tmp)
        (root / "runtime").mkdir(mode=0o700)
        auth = root / "xauth"
        auth.touch(mode=0o600)
        display = f":{1000 + secrets.randbelow(20000)}"
        env = dict(HOME=tmp, XDG_CONFIG_HOME=str(root / "config"), XDG_CACHE_HOME=str(root / "cache"),
                   XDG_RUNTIME_DIR=str(root / "runtime"), XDG_DATA_HOME=str(root / "data"),
                   DISPLAY=display, XAUTHORITY=str(auth), DBUS_SESSION_BUS_ADDRESS="disabled:",
                   LANG="C.UTF-8", SDL_VIDEO_DRIVER="x11", LIBGL_ALWAYS_SOFTWARE="1", SDL_RENDER_DRIVER="software",
                   __EGL_VENDOR_LIBRARY_DIRS=str(root / "runtime"),
                   MIFTP_REDUCED_MOTION="1", NO_AT_BRIDGE="1", PATH=os.environ["PATH"],
                   LD_LIBRARY_PATH=os.environ.get("LD_LIBRARY_PATH", ""))
        subprocess.run(["xauth", "-f", auth, "add", display, ".", secrets.token_hex(16)], env=env, check=True)
        with subprocess.Popen(["Xvfb", display, "-auth", auth, "-nolisten", "tcp",
                               "-extension", "GLX", "-screen", "0", "1400x900x24"], env=env, cwd=root) as xvfb:
            try:
                xvfb.wait(timeout=.5)
                raise AssertionError("Private X display did not start")
            except subprocess.TimeoutExpired:
                try:
                    with socket.create_server((HOST, 0)) as listener:
                        asyncio.run(test(root, env, listener))
                finally:
                    xvfb.terminate()


if __name__ == "__main__":
    main()
