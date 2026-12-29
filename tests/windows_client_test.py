#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Smoke-test a staged Windows client under isolated Wine, Xvfb and loopback servers."""

import argparse
import asyncio
from contextlib import contextmanager
import importlib.util
import json
import logging
import os
from pathlib import Path
import select
import shutil
import subprocess
import tempfile
import threading
import time


def wine(*args, failure=None, timeout=45):
    # Wine background services can inherit a pipe beyond the command's life.
    with tempfile.TemporaryFile() as log:
        result = subprocess.run(["wine", "/app/miftp.exe", *args], stdout=log, stderr=log, timeout=timeout)
        log.seek(0)
        output = log.read().decode("utf-8", errors="replace")
    if result.returncode != (1 if failure else 0) or (failure and failure not in output):
        raise RuntimeError(f"MiFTP exited with {result.returncode}\n{output[-2048:]}")
    return output


def round_trip():
    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import FTPHandler
    from pyftpdlib.servers import FTPServer

    logging.basicConfig(level=logging.WARNING)
    root = Path(os.environ["WINEPREFIX"]) / "drive_c"
    profile = root / "users/fixture"
    with tempfile.TemporaryDirectory(dir=profile) as local, tempfile.TemporaryDirectory() as remote:
        auth = DummyAuthorizer()
        auth.add_user("fixture", "fixture", remote, perm="elradfmwMT")
        auth.add_user("browser", "loopback", remote, perm="elradfmwMT")
        listed = set()

        class LiveDirectoryHandler(FTPHandler):
            authorizer = auth

            def ftp_RETR(self, path):
                if Path(path).name != "cancel.bin":
                    return super().ftp_RETR(path)
                # Leave the data channel silent until the desktop cancels.
                self.respond("150 Opening data connection")
                channel = self.data_channel
                listed.add("stalled")
                if channel and select.select([channel.socket], [], [], 6)[0]:
                    try:
                        if not channel.socket.recv(1):
                            listed.add("cancelled")
                    except ConnectionResetError:
                        listed.add("cancelled")
                    channel.close()
                self.respond("426 Transfer aborted")

            def pre_process_command(self, line, cmd, arg):
                super().pre_process_command(line, cmd, arg)
                if cmd == "XQUOTA":
                    listed.add(arg)

            def ftp_LIST(self, path):
                if Path(path) == Path(remote, "data"):
                    # The log grew between MLSD and LIST. The sibling
                    # directory must still be reachable in the Windows UI.
                    self.push_dtp_data(
                        b"drwxr-xr-x 2 0 0 65536 Dec 28 20:19 stable\r\n"
                        b"-rw-r--r-- 1 0 0 5 Dec 28 20:19 status.log\r\n", cmd="LIST")
                    return path
                return super().ftp_LIST(path)

        server = FTPServer(("127.0.0.1", 0), LiveDirectoryHandler)
        port = server.socket.getsockname()[1]
        thread = threading.Thread(target=server.serve_forever,
                                  kwargs={"timeout": .05, "handle_exit": False}, daemon=True)
        thread.start()
        options = ["-H", "127.0.0.1", "-P", str(port), "-u", "fixture", "-p", "fixture",
                   "-j", "1", "--verify", "--no-turbo", "--timeout", "5", "--retries", "0", "-q"]
        try:
            for slash, name in [("/", "Málaga 水.bin"), ("\\", "José β.bin")]:
                data = bytes(range(256)) * 112 + name.encode()
                base = "C:" + slash + slash.join(Path(local).relative_to(root).parts)
                (Path(local) / name).write_bytes(data)
                wine(*options, "upload", base + slash + name, "/")
                if (Path(remote) / name).read_bytes() != data:
                    raise RuntimeError(f"Upload mismatch for {name}")
                wine(*options, "download", "/" + name, base + slash + "back")
                if (Path(local) / "back" / name).read_bytes() != data:
                    raise RuntimeError(f"Download mismatch for {name}")
            desktop(profile, Path(remote), port, listed)
        finally:
            server.close_all()
            thread.join(timeout=2)


def drive(path):
    root = Path(os.environ["WINEPREFIX"]) / "drive_c"
    return "C:/" + path.relative_to(root).as_posix()


def secure_options(protocol, port, host="127.0.0.1"):
    return [protocol, "-H", host, "-P", str(port), "-u", "fixture", "-j", "4",
            "--verify", "--no-turbo", "--timeout", "10", "--retries", "0", "-q"]


def folder_round_trip(local, remote, options):
    folder = "Málaga 水"
    relative = Path(folder) / "sub" / "José β.bin"
    source = local / relative
    source.parent.mkdir(parents=True)
    source.with_name("empty").touch()
    back = local / "back"
    # The second pass replaces a file of exactly the same length on both ends.
    for marker in (b"A", b"B"):
        payload = marker + bytes(range(256)) * 10023
        source.write_bytes(payload)
        wine(*options, "upload", drive(local / folder), "/")
        wine(*options, "download", "/" + folder, drive(back))
        for root in (remote, back):
            if (root / relative).read_bytes() != payload or (root / relative).with_name("empty").read_bytes():
                raise RuntimeError(f"{options[0]} folder round trip mismatch at {root}")


async def sftp(local, remote):
    import asyncssh
    from sftp_performance_test import delayed_port

    host = asyncssh.generate_private_key("ssh-ed25519")
    plain = asyncssh.generate_private_key("ssh-ed25519")
    identity = local / "clé 水"
    identity.write_bytes(plain.export_private_key("openssh"))
    locked = local / "id_ed25519"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "test-key-only", "-f", locked], check=True)
    encrypted = local / "clé privée 水"
    encrypted.write_bytes(locked.read_bytes())
    public_keys = (plain.convert_to_public(), asyncssh.read_public_key(str(locked) + ".pub"))
    attempts = []

    class Server(asyncssh.SSHServer):
        def begin_auth(self, username):
            attempts.append(username)
            return True

        def password_auth_supported(self):
            return True

        def validate_password(self, username, password):
            return username == password == "fixture"

        def public_key_auth_supported(self):
            return True

        def validate_public_key(self, username, key):
            return username == "fixture" and key in public_keys

    def check(port):
        hosts = local / "hôtes 水"
        args = [*secure_options("--sftp", port), "--known-hosts", drive(hosts)]
        address = f"[127.0.0.1]:{port} ".encode()
        wine(*args, "-p", "fixture", "ls", "/", failure="known_hosts")
        hosts.write_bytes(address + plain.export_public_key())
        wine(*args, "-p", "fixture", "ls", "/", failure="host key mismatch")
        if attempts:
            raise RuntimeError("SFTP attempted login before verifying the host key")
        hosts.write_bytes(address + host.export_public_key())
        wine(*args, "-p", "fixture", "ls", "/")
        for key in (locked, encrypted):
            wine(*args, "--identity", drive(key), "-p", "test-key-only", "ls", "/")
        wine(*args, "--identity", drive(local / "missing"), "ls", "/", failure="Cannot read SSH private key")
        wine(*args, "--identity", drive(encrypted), "ls", "/", failure="passphrase")
        folder_round_trip(local, remote, [*args, "--identity", drive(identity)])

    writers = set()

    class Files(asyncssh.SFTPServer):
        def write(self, handle, offset, data):
            writers.add(self)
            return super().write(handle, offset, data)

    def check_upload(port, verify):
        hosts = local / "upload hosts"
        hosts.write_bytes(f"[127.0.0.1]:{port} ".encode() + host.export_public_key())
        source = local / "distante β.bin"
        payload = os.urandom((32 if verify else 64) * 1024 * 1024 + 11)
        source.write_bytes(payload)
        os.utime(source, (1577836800,) * 2)
        wine("--sftp", "-H", "127.0.0.1", "-P", str(port), "--known-hosts", drive(hosts),
             "-u", "fixture", "-p", "fixture", "-j", "4", "-s", "4", *(["--verify"] if verify else []),
             "--timeout", "10", "--retries", "0", "-q", "upload", drive(source), "/")
        target = remote / source.name
        if target.read_bytes() != payload or int(target.stat().st_mtime) != 1577836800:
            raise RuntimeError("Windows SFTP range upload mismatch")

    async with await asyncssh.create_server(
        Server, "127.0.0.1", 0, server_host_keys=[host],
        sftp_factory=lambda ch: Files(ch, chroot=os.fsencode(remote)),
    ) as server:
        await asyncio.to_thread(check, server.get_port())
        for verify in (True, False):
            writers.clear()
            async with delayed_port(server.get_port(), 40) as port:
                await asyncio.to_thread(check_upload, port, verify)
            if len(writers) != 4:
                raise RuntimeError(f"Expected four SFTP writers, observed {len(writers)}")
    print("PASS Wine parallel SFTP uploads with and without verification, four sessions")
    print("PASS Wine SFTP host key rejection, Unicode identities and verified folder replacement")


@contextmanager
def reference_ftp(local, remote, secure):
    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import FTPHandler
    from pyftpdlib.ioloop import IOLoop
    from pyftpdlib.servers import FTPServer
    from smoke_server import serving

    if secure:
        from pyftpdlib.handlers import TLS_FTPHandler
        cert, key = local / "certificat 水.pem", local / "cert.key"
        subprocess.run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-config", "/dev/null",
            "-keyout", key, "-out", cert, "-subj", "/CN=loopback",
            "-days", "1", "-addext", "subjectAltName=IP:127.0.0.1",
        ], capture_output=True, check=True)
    auth = DummyAuthorizer()
    auth.add_user("fixture", "fixture", str(remote), perm="elradfmwMT")
    attempts = []

    class Handler(TLS_FTPHandler if secure else FTPHandler):
        authorizer = auth
        if secure:
            certfile = str(cert)
            keyfile = str(key)
            tls_control_required = True
            tls_data_required = True

        def ftp_USER(self, line):
            attempts.append(line)
            super().ftp_USER(line)

    with serving(FTPServer(("127.0.0.1", 0), Handler, ioloop=IOLoop())) as port:
        yield port, ["--ca-file", drive(cert)] if secure else [], attempts


def ftps(local, remote):
    with reference_ftp(local, remote, True) as (port, trust, attempts):
        args = [*secure_options("--ftps", port), "-p", "fixture"]
        wine(*args, "ls", "/", failure="certificate verification failed")
        wine(*secure_options("--ftps", port, "localhost"), "-p", "fixture",
             *trust, "ls", "/", failure="certificate verification failed")
        if attempts:
            raise RuntimeError("FTPS sent USER before verifying the certificate")
        folder_round_trip(local, remote, [*args, *trust])
    print("PASS Wine FTPS unknown certificate and hostname rejection, verified folder replacement")


def desktop_transfers(window, profile, local, remote, port, listed):
    def key(*keys):
        subprocess.run(["xdotool", "key", "--delay", "100", *keys], check=True, timeout=5)

    def wait_for(test, operation):
        deadline = time.monotonic() + 15
        while not test():
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Windows desktop timed out during {operation}")
            time.sleep(.1)

    def contents(path):
        return {file.name: file.read_bytes() for file in path.iterdir()
                if file.is_file() and not file.name.startswith(".miftp-")}

    settings = profile / "AppData/Local/miftp"
    subprocess.run(["xdotool", "windowfocus", window], check=True, timeout=5)
    # Wine maps the window before SDL accepts input. Toggle the language
    # until MiFTP actually saves a preference in this fresh profile.
    for _ in range(25):
        key("ctrl+shift+l")
        time.sleep(.5)
        if (settings / "desktop.json").is_file():
            break
    else:
        raise RuntimeError("Windows desktop never accepted keyboard input")

    # Navigate to the Unicode folder from the user's profile by name.
    key("F6", "x", "Return")
    time.sleep(.5)
    key("ctrl+n")
    for field, value in enumerate(("127.0.0.1", "browser", "loopback", str(port))):
        if field:
            key("Tab")
        subprocess.run(["xdotool", "type", "--delay", "40", value], check=True, timeout=5)
    key("Return")
    saved = settings / "quickconnect.json"
    wait_for(saved.is_file, "Quickconnect")
    raw = saved.read_text()
    endpoint = json.loads(raw)
    if (endpoint["host"], endpoint["port"], endpoint["user"]) != ("127.0.0.1", port, "browser") or "loopback" in raw:
        raise RuntimeError("Unexpected saved Quickconnect endpoint")

    initial = contents(local)
    server = contents(remote)
    downloaded = {name: server[name] for name in ("wán.bin", "x água.bin")}
    uploaded = {name: initial[name] for name in ("dough 水.bin", "día β.bin")}
    # Guard files on both sides make a stale anchor, a failed D cycle or
    # an extra transfer visible in the directory comparisons.
    key("w", "shift+Down", "Return")
    wait_for(lambda: contents(local) == initial | downloaded, "range download")
    key("Tab", "d", "d", "shift+Down", "Return")
    wait_for(lambda: contents(remote) == server | uploaded, "repeated-letter range upload")
    key("ctrl+c", "f", "Return")
    time.sleep(.5)
    key("ctrl+v")
    target = local / "folder"
    wait_for(lambda: contents(target) == uploaded, "multi-file local copy")
    key("BackSpace")
    time.sleep(.5)
    key("e", "ctrl+x", "f", "Return")
    time.sleep(.5)
    key("ctrl+v")
    moved = {"end.bin": initial.pop("end.bin")}
    wait_for(lambda: contents(target) == uploaded | moved and contents(local) == initial | downloaded,
             "local cut and paste")
    if contents(remote) != server | uploaded or any(local.rglob(".miftp-*")) or any(remote.rglob(".miftp-*")):
        raise RuntimeError("Unexpected remote files or unfinished desktop transfers")

    if Path("/test/files.exe").is_file():
        incoming = profile / "incoming"
        incoming.mkdir()
        copied = {"水 #1.bin": b"clipboard test", "50%.txt": b"second file"}
        for name, data in copied.items():
            (incoming / name).write_bytes(data)
        subprocess.run(["wine", "/test/files.exe"], check=True, timeout=10,
                       env=dict(os.environ, MIFTP_PRIVATE_CLIPBOARD="1"))
        subprocess.run(["xdotool", "windowfocus", window], check=True, timeout=5)
        key("ctrl+v")
        wait_for(lambda: contents(target) == uploaded | moved | copied, "native Windows clipboard paste")
        if contents(incoming) != copied:
            raise RuntimeError("External Paste changed the originals")
        moved.update(copied)
        print("PASS Windows Explorer format, multiple Unicode and percent filenames, originals intact")

    key("Tab", "Home", "Return")
    wait_for(lambda: "/data" in listed, "open /data with a growing log")
    key("Home", "Return")
    wait_for(lambda: "/data/stable" in listed, "open confirmed directory /data/stable")
    key("End", "Return")
    wait_for(lambda: contents(target) == uploaded | moved | {"proof.bin": b"confirmed"},
             "download from /data/stable next to a growing log")
    key("c", "Return")
    wait_for(lambda: "stalled" in listed, "starting stalled download")
    time.sleep(.35)
    if "cancelled" in listed:
        raise RuntimeError("Windows closed the connection before Cancel")
    start = time.monotonic()
    key("Escape")
    wait_for(lambda: "cancelled" in listed, "closing the stalled data socket")
    elapsed = time.monotonic() - start
    if elapsed >= 2 or (target / "cancel.bin").exists():
        raise RuntimeError(f"Cancel was slow or published the stalled download ({elapsed:.2f}s)")
    print(f"PASS Windows desktop Cancel closed a stalled data channel in {elapsed:.2f}s")


def desktop(profile, remote, port, listed):
    local = profile / "Xenon Córdoba"
    (local / "folder").mkdir(parents=True)
    (remote / "data/stable").mkdir(parents=True)
    (remote / "data/stable").chmod(0o755)
    (remote / "data/status.log").write_bytes(b"live")
    (remote / "data/stable/proof.bin").write_bytes(b"confirmed")
    (remote / "data/stable/cancel.bin").write_bytes(b"never published")
    for directory, names in [(local, ("alpha.bin", "da.dat", "día β.bin", "dough 水.bin", "end.bin")),
                             (remote, ("victory.bin", "wán.bin", "x água.bin", "yard.bin"))]:
        for name in names:
            (directory / name).write_bytes(bytes(range(256)) * 79 + name.encode())
    with tempfile.TemporaryFile() as log:
        app = subprocess.Popen(["wine", "/app/miftp.exe"], stdout=log, stderr=log)
        try:
            for _ in range(150):
                result = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", "^MiFTP"],
                                        capture_output=True, text=True, timeout=5)
                if app.poll() is not None:
                    break
                if result.returncode == 0 and result.stdout.strip():
                    window = result.stdout.splitlines()[0]
                    desktop_transfers(window, profile, local, remote, port, listed)
                    subprocess.run(["xdotool", "windowfocus", window, "key", "alt+F4"],
                                   check=True, timeout=5)
                    if app.wait(timeout=15) == 0:
                        # The sandbox starts in /test, away from /app/assets.
                        log.seek(0)
                        if b"Missing MiFTP artwork" in log.read():
                            raise RuntimeError("Desktop could not find assets next to miftp.exe")
                        return
                    break
                time.sleep(.1)
            log.seek(0)
            raise RuntimeError("Desktop startup or shutdown failed\n" + log.read().decode(errors="replace")[-2048:])
        finally:
            if app.poll() is None:
                app.kill()
                app.wait()


@contextmanager
def upload_endpoint(local, root, link, secure):
    if Path("/ftpsrv").is_file():
        from performance_test import ftpsrv_endpoint
        with ftpsrv_endpoint(root, link) as (port, _):
            yield "ftpsrv", root, port, ["-u", "anonymous", "-p", "temporary"]
    else:
        with reference_ftp(local, root, secure) as (port, trust, _):
            login = ["-u", "fixture", "-p", "fixture"]
            if secure:
                login.extend(["--ftps", *trust])
            yield "FTPS" if secure else "FTP", Path("/"), port, login


def native_ftp(profile, link=None, mib=100, streams=4, upload_only=False, secure=False):
    """Check the final file on disk, then optionally transfer it back."""
    import hashlib
    from performance_test import latency_probe, loaded_latency

    def fingerprint(path):
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").digest(), int(path.stat().st_mtime)

    with tempfile.TemporaryDirectory(dir=profile) as local, tempfile.TemporaryDirectory() as remote:
        source = Path(local) / "parallel upload.bin"
        back = source.parent / "back"
        back.mkdir()
        with source.open("wb") as stream:
            for i in range(mib):
                stream.write(bytes([i % 256]) * (1024 * 1024))
            stream.write(b"last block!")
        os.utime(source, (1600000000, 1600000000))
        expected = fingerprint(source)
        root = Path(remote)
        with upload_endpoint(Path(local), root, link, secure) as (server, folder, port, login):
            opts = ["-H", "127.0.0.1", "-P", str(port), *login, "-j", str(streams), "-s", str(streams),
                    "--timeout", "10", "--retries", "0", "-q", "--verbose" if link else "--verify"]
            target = root / source.name
            with latency_probe(bool(link)) as samples:
                started = time.perf_counter()
                trace = wine(*opts, "upload", drive(source), str(folder), timeout=240 if link else 45)
                finished = time.perf_counter()
            if list(root.iterdir()) != [target] or fingerprint(target) != expected:
                raise RuntimeError(f"Windows {server} upload mismatch")
            if link:
                # The adaptive planner can choose fewer ranges than requested.
                # With retries disabled, count actual data commands, not logins.
                parts = trace.count(">> PSTOR ") + trace.count(">> STOR ")
                if not 1 <= parts <= streams:
                    raise RuntimeError(f"Unexpected upload command count {parts} for limit {streams}")
                result = dict(client="Wine", server=server, link=link, bytes=source.stat().st_size,
                              stream_limit=streams, upload_parts=parts, upload_s=round(finished - started, 6),
                              **loaded_latency(samples, started, finished))
            if not upload_only:
                started = time.perf_counter()
                wine(*opts, "download", str(folder / source.name), drive(back), timeout=240 if link else 45)
                if link:
                    result["download_s"] = round(time.perf_counter() - started, 6)
                if list(back.iterdir()) != [back / source.name] or fingerprint(back / source.name) != expected:
                    raise RuntimeError(f"Windows {server} download mismatch")
        if link:
            print(json.dumps(result), flush=True)
            return
        print("PASS Windows ftpsrv, 100 MiB plus short tail, verified contents and timestamps, no retries")


def inside(secure, link=None, mib=100, streams=4, upload_only=False):
    if link:
        from performance_test import calibrate_link
        logging.basicConfig(level=logging.WARNING)
        print(json.dumps(calibrate_link(link)), flush=True)
    xvfb = subprocess.Popen(["Xvfb", ":89", "-screen", "0", "1440x960x24", "-nolisten", "tcp",
                             "-noreset", "-ac", "-extension", "GLX"])
    try:
        for _ in range(80):
            if subprocess.run(["xdotool", "getdisplaygeometry"], capture_output=True).returncode == 0:
                break
            time.sleep(.1)
        else:
            raise RuntimeError("Private X server failed to start")
        subprocess.run(["wineserver", "-p90"], check=True)
        help_text = wine("--help")
        if "MiFTP v" not in wine("--version") or "Usage:" not in help_text:
            raise RuntimeError("Unexpected version or help output")
        if "check-desktop" in help_text:
            try:
                for driver in ("dummy", "windows"):
                    os.environ["SDL_VIDEO_DRIVER"] = driver
                    if "MiFTP desktop and artwork OK" not in wine("check-desktop"):
                        raise RuntimeError(f"Bundled desktop artwork check failed on {driver}")
            finally:
                del os.environ["SDL_VIDEO_DRIVER"]
        from smoke_server import delayed_round_trip
        profile = Path(os.environ["WINEPREFIX"]) / "drive_c/users/fixture"
        if link:
            native_ftp(profile, link, mib, streams, upload_only, secure)
            return
        delayed_round_trip(wine, profile, drive)
        if Path("/ftpsrv").is_file():
            native_ftp(profile)
        round_trip()
        if secure:
            profile = Path(os.environ["WINEPREFIX"]) / "drive_c/users/fixture"
            with tempfile.TemporaryDirectory(dir=profile) as local, tempfile.TemporaryDirectory() as remote:
                asyncio.run(sftp(Path(local), Path(remote)))
            with tempfile.TemporaryDirectory(dir=profile) as local, tempfile.TemporaryDirectory() as remote:
                ftps(Path(local), Path(remote))
    finally:
        subprocess.run(["wineserver", "-k"], timeout=10)
        xvfb.terminate()
        xvfb.wait(timeout=10)
    print("PASS isolated Wine CLI, verified Unicode FTP round trips, desktop Quickconnect, "
          "range transfers, local copy/move and browsing past an inconsistent listing")


def run(root, app, tools, secure, ftpsrv=None, link=None, mib=100, streams=4, upload_only=False):
    if not (app / "miftp.exe").is_file():
        raise SystemExit("Pass a staged Windows client directory")
    etc, home, runtime = root / "etc", root / "home", root / "runtime"
    for directory in (etc, home, runtime):
        directory.mkdir(mode=0o700)
    (etc / "fonts").mkdir()
    (home / "prefix").mkdir(mode=0o700)
    (etc / "passwd").write_text(f"fixture:x:{os.getuid()}:{os.getgid()}:Test:/home/fixture:/bin/sh\n")
    (etc / "group").write_text(f"fixture:x:{os.getgid()}:\n")
    (etc / "nsswitch.conf").write_text("passwd: files\ngroup: files\nhosts: files\n")
    (etc / "hosts").write_text("127.0.0.1 localhost\n")
    (home / "fonts.conf").write_text(
        "<fontconfig><dir>Z:/usr/share/fonts</dir>"
        "<cachedir>C:/users/fixture/AppData/Local/fontconfig</cachedir></fontconfig>\n")
    # Only a private display and loopback are reachable. Never mount the SDK,
    # a host Wine prefix, a host X11 socket or the developer's home.
    command = [
        "bwrap", "--unshare-all", "--new-session", "--die-with-parent", "--clearenv",
        "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
        "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
        "--ro-bind", etc, "/etc", "--ro-bind", "/etc/fonts", "/etc/fonts",
        "--ro-bind", Path(__file__).with_name("sftp_performance_test.py"), "/test/sftp_performance_test.py",
        "--ro-bind", app, "/app", "--ro-bind", Path(__file__).resolve(), "/test/client.py",
        "--ro-bind", Path(__file__).resolve().parents[1] / "packaging/smoke_server.py", "/test/smoke_server.py",
        "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", "/run",
        "--dir", "/tmp/.X11-unix", "--dir", "/var/lib/xkb",
        "--bind", home, "/home/fixture", "--bind", runtime, "/run/fixture", "--chdir", "/test",
    ]
    if ftpsrv:
        server = ftpsrv.resolve()
        if not server.is_file() or not os.access(server, os.X_OK):
            raise SystemExit("--ftpsrv needs the Linux server executable")
        command.extend(["--ro-bind", server, "/ftpsrv"])
    if ftpsrv or link:
        marker = root / ".private"
        marker.touch()
        command.extend(["--ro-bind", marker, "/bench/.private",
                        "--ro-bind", Path(__file__).with_name("performance_test.py"), "/test/performance_test.py"])
    compiler = shutil.which("x86_64-w64-mingw32-gcc")
    if compiler:
        program = root / "files.exe"
        subprocess.run([compiler, "-O2", "-Wall", "-Wextra", "-Werror",
                        Path(__file__).with_name("windows_clipboard.c"), "-o", program], check=True, timeout=60)
        command.extend(["--ro-bind", program, "/test/files.exe"])
    else:
        print("SKIP Windows Explorer clipboard test, install MinGW-w64 to include it")
    # Python 3.12+ installs the asyncore/asynchat modules separately.
    modules = ["pyftpdlib", "asyncore", "asynchat"]
    if secure:
        modules.extend(["OpenSSL", "asyncssh", "cryptography", "typing_extensions", "_cffi_backend"])
    for name in modules:
        module = importlib.util.find_spec(name)
        if not module or not module.origin:
            raise SystemExit(f"Missing test module {name}")
        source = Path(module.origin)
        path = source.parent if module.submodule_search_locations else source
        command.extend(["--ro-bind", path, "/test/" + path.name])
        if name == "cryptography" and (path.parent / "cryptography.libs").is_dir():
            command.extend(["--ro-bind", path.parent / "cryptography.libs", "/test/cryptography.libs"])
    env = {
        "HOME": "/home/fixture", "USER": "fixture", "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8", "XDG_RUNTIME_DIR": "/run/fixture", "WINEPREFIX": "/home/fixture/prefix",
        "DISPLAY": ":89", "LIBGL_ALWAYS_SOFTWARE": "1", "SDL_RENDER_DRIVER": "software",
        "__EGL_VENDOR_LIBRARY_FILENAMES": "/usr/share/glvnd/egl_vendor.d/50_mesa.json",
        "PANGOCAIRO_BACKEND": "fontconfig", "FONTCONFIG_FILE": "Z:/home/fixture/fonts.conf",
        "WINEDLLOVERRIDES": "mscoree,mshtml=", "WINEDEBUG": "-all,err+all",
    }
    if tools:
        command.extend(["--ro-bind", tools, "/tools"])
        env.update(PATH="/tools/bin:/usr/bin:/bin", LD_LIBRARY_PATH="/tools/lib")
    for key, value in env.items():
        command.extend(["--setenv", key, value])
    if link:
        command.extend(["--setenv", "PYTHONPATH", "/test",
                        "--uid", "0", "--gid", "0", "--cap-add", "CAP_NET_ADMIN", "--cap-add", "CAP_SETFCAP",
                        "python3", "-B", "-c",
                        "import performance_test as p,sys; p.shape_link(sys.argv[1], sys.argv[2], sys.argv[3:])",
                        link, os.readlink("/proc/self/ns/net")])
    result = subprocess.run([*command, "python3", "-B", "-c",
                             f"import client; client.inside({secure}, {link!r}, {mib}, {streams}, {upload_only})"],
                            timeout=540 if link else 180)
    if result.returncode:
        raise SystemExit(f"Isolated Wine test exited with {result.returncode}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path, help="Staged Windows client directory")
    parser.add_argument("--tools", type=Path, help="Optional prefix containing Xvfb, xdotool and their libraries")
    parser.add_argument("--secure", action="store_true", help="Also exercise SFTP and explicit FTPS on loopback")
    parser.add_argument("--ftpsrv", type=Path, help="Also verify large transfers against a local ftpsrv Linux build")
    parser.add_argument("--link", choices=("ethernet", "broadband", "routed", "distant", "distant-100", "variable"),
                        help="Measure a private FTP route. Add --secure for FTPS or --ftpsrv for parallel FTP")
    parser.add_argument("--large-mib", type=int, help="Payload MiB before the last 11 bytes (default 100)")
    parser.add_argument("--streams", type=int, choices=(1, 2, 4), help="Maximum streams on the simulated route (default 4)")
    parser.add_argument("--upload-only", action="store_true", help="Verify the received file on disk and skip the download")
    args = parser.parse_args()
    if not args.link and (args.streams or args.upload_only):
        parser.error("--streams and --upload-only require --link")
    if args.link and args.secure and args.ftpsrv:
        parser.error("Use separate --link runs for FTPS and ftpsrv")
    if args.large_mib is not None and (not args.link or not 1 <= args.large_mib <= 1024):
        parser.error("--large-mib requires --link and 1 to 1024 MiB")
    with tempfile.TemporaryDirectory(prefix="miftp-wine-") as temporary:
        run(Path(temporary), args.app.resolve(), args.tools.resolve() if args.tools else None, args.secure, args.ftpsrv, args.link,
            args.large_mib or 100, args.streams or 4, args.upload_only)
