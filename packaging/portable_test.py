#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Run an isolated round trip using only the final release file."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import logging
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

from build import VERSION, check_help
from smoke_server import delayed_round_trip, serving


def check_clean(installed, scratch):
    work = scratch.parent
    unexpected = [p.relative_to(work) for p in installed.parent.iterdir() if p != installed]
    for folder in scratch.glob("MiFTP-*"):
        unexpected.append(folder.relative_to(work))
        unexpected.extend(p.relative_to(work) for p in folder.rglob("*"))
    if unexpected or not installed.is_file():
        raise ValueError(f"Portable cleanup failed. Installed file present: {installed.is_file()}. "
                         f"Unexpected paths: {unexpected[:12]}")


def check_windows_cleanup(run, scratch):
    # A real Windows read handle prevents deletion. Keep it open past
    # child exit, synchronizing on an earlier entry in the cleanup order.
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(15)
        task = pool.submit(run, "-H", "127.0.0.1", "-P", str(listener.getsockname()[1]),
                           "-u", "fixture", "-p", "fixture", "--retries", "0", "--timeout", "5",
                           "ls", "/", failure="Unexpected FTP greeting: 421")
        with listener.accept()[0] as peer:
            bundle, = scratch.glob("MiFTP-*")
            marker = bundle / "licenses/miftp/LICENSE"
            if not marker.is_file():
                raise AssertionError("Missing portable license before cleanup")
            with (bundle / "bin/assets/sol/butterfly.png").open("rb"):
                peer.sendall(b"421 Service not available\r\n")
                peer.shutdown(socket.SHUT_WR)
                deadline = time.monotonic() + 10
                while marker.exists():
                    if time.monotonic() >= deadline:
                        raise AssertionError("Windows launcher did not begin cleanup")
                    time.sleep(.01)
                time.sleep(.25)
        task.result()


def check_font_rules(cmd, app, work, env):
    # Exercise newer desktop rules even on the older Linux build image.
    # Keep all the normal font directories and fallback fonts available.
    rules = work / "desktop-fonts.conf"
    rules.write_text("""<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">
<fontconfig xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <include>/etc/fonts/fonts.conf</include>
  <match target="pattern">
    <test name="family" compare="contains"><string>mono</string></test>
    <test name="genericfamily" qual="all" compare="contains"><const xsi:nil="true"/></test>
    <edit name="genericfamily" mode="append"><const>monospace</const></edit>
  </match>
</fontconfig>
""", encoding="utf-8")
    result = subprocess.run([*cmd, "check-desktop"], cwd=app, timeout=60, check=True,
                            env=dict(env, FONTCONFIG_FILE=str(rules)), capture_output=True,
                            encoding="utf-8", errors="replace")
    if result.stderr:
        sys.stderr.write(result.stderr)
    if ("fontconfig warning" in result.stderr.lower() or "fontconfig error" in result.stderr.lower()
            or result.stdout.strip() != "MiFTP desktop and artwork OK"):
        raise ValueError("Portable desktop could not load modern system font rules")


def smoke_release(binary, secure=False, native=False):
    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import FTPHandler
    from pyftpdlib.ioloop import IOLoop
    from pyftpdlib.servers import FTPServer

    with tempfile.TemporaryDirectory(prefix="MiFTP smoke ") as tmp:
        work = Path(tmp).resolve()
        app = work / "standalone"
        profile = work / "profile"
        scratch = work / "temporary"
        remote = work / "remote"
        back = work / "back"
        for folder in [app, profile, scratch, remote, back]:
            folder.mkdir()
        installed = app / binary.name
        shutil.copyfile(binary, installed)
        installed.chmod(0o755)
        env = dict(os.environ, HOME=str(profile), XDG_CONFIG_HOME=str(profile),
                   XDG_CACHE_HOME=str(profile), TMPDIR=str(scratch), TMP=str(scratch),
                   TEMP=str(scratch), LD_BIND_NOW="1")
        for key in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH"):
            env.pop(key, None)
        if os.name == "nt":
            # DLLs from the build toolchain must not satisfy runtime imports.
            env["PATH"] = os.pathsep.join([os.environ["SystemRoot"] + r"\system32", os.environ["SystemRoot"]])
            env.update(USERPROFILE=str(profile), LOCALAPPDATA=str(profile), APPDATA=str(profile))
        cmd = [str(installed)]
        if installed.suffix == ".AppImage":
            cmd.append("--appimage-extract-and-run")

        def run(*args, failure=None):
            if failure:
                result = subprocess.run([*cmd, *args], cwd=app, timeout=60, env=env, capture_output=True,
                                        encoding="utf-8", errors="replace")
                output = result.stdout + result.stderr
                if result.returncode != 1 or failure not in output:
                    raise ValueError(f"Expected {failure}, got exit {result.returncode} and {output[-2048:]}")
                return output
            return subprocess.check_output([*cmd, *args], cwd=app, timeout=60, env=env,
                                           encoding="utf-8", errors="replace")

        help_text = run("--help")
        check_help(help_text)
        if run("--version").strip() != f"MiFTP v{VERSION}":
            raise ValueError("Release file does not match the expected MiFTP version")
        # The rebuild option also supports commits before this command.
        # Exercise the actual UI from the isolated file on all three OSes.
        if "check-desktop" in help_text:
            env.update(SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software")
            if run("check-desktop").strip() != "MiFTP desktop and artwork OK":
                raise ValueError("Cannot render the desktop from the portable download")
            print(f"PASS {binary.name} rendered the desktop and all three bundled PNGs")
            if "settings and queue navigation" in help_text:
                print(f"PASS {binary.name} SDL input, file selection, drag cancellation, settings and queue tabs")
            if "including search and multiselect" in help_text:
                print(f"PASS {binary.name} both panes, language menu, transfer limits, queue search and selection")
            if native:
                # Pin a single platform driver so SDL cannot silently fall
                # back to dummy. Controllers use only private test events.
                driver = {"win32": "windows", "darwin": "cocoa", "linux": "x11"}[sys.platform]
                env["SDL_VIDEO_DRIVER"] = driver
                if run("check-desktop").strip() != "MiFTP desktop and artwork OK":
                    raise ValueError(f"Cannot open the native {driver} desktop")
                print(f"PASS {binary.name} native SDL window, rendering and input ({driver})")
                env["SDL_VIDEO_DRIVER"] = "dummy"
            if sys.platform.startswith("linux"):
                check_font_rules(cmd, app, work, env)
                print(f"PASS {binary.name} modern desktop font rules")
        auth = DummyAuthorizer()
        auth.add_user("fixture", "loopback", str(remote), perm="elradfmwMT")
        modes = []

        class Handler(FTPHandler):
            authorizer = auth

            def pre_process_command(self, line, cmd, arg):
                if cmd in ("STOR", "RETR"):
                    modes.append((cmd, self._current_type))
                return super().pre_process_command(line, cmd, arg)

        server = FTPServer(("127.0.0.1", 0), Handler, ioloop=IOLoop())
        with serving(server) as port:
            args = ["-H", "127.0.0.1", "-P", str(port), "-u", "fixture", "-p", "loopback",
                    "-j", "1", "--verify", "--no-turbo", "--timeout", "8", "--retries", "0", "-q"]
            name = "MiFTP test 水.txt"
            content = bytes(range(256)) * 300 + b"\n\r\n"
            (work / name).write_bytes(content)
            stamp = 1696000000
            os.utime(work / name, (stamp, stamp))
            run(*args, "upload", str(work / name), "/")
            if (remote / name).read_bytes() != content:
                raise ValueError("Upload differs from source")
            run(*args, "download", "/" + name, str(back))
            if (back / name).read_bytes() != content:
                raise ValueError("Download differs from source")
            if any(int((parent / name).stat().st_mtime) != stamp for parent in (remote, back)):
                raise ValueError("Portable round trip lost the modification date")
            if ("STOR", "i") not in modes or ("RETR", "i") not in modes or any(m != "i" for _, m in modes):
                raise ValueError("Default mode must preserve bytes even for a .txt file")
            if "--transfer-type" in help_text:
                for kind, filename, mode in (("Auto", "Résumé.TXT", "a"), ("Auto", "Raw.bin", "i"),
                                             ("ASCII", "Lines.bin", "a"), ("Binary", "Exact.txt", "i")):
                    modes.clear()
                    source = b"x" * 65535 + "\r\nMême 水\nfinal\r\n".encode()
                    expected = source.replace(b"\r\n", b"\n").replace(b"\n", os.linesep.encode()) if mode == "a" else source
                    (work / filename).write_bytes(source)
                    run(*args, "--transfer-type", kind, "upload", str(work / filename), "/")
                    if (remote / filename).read_bytes() != expected or ("STOR", mode) not in modes:
                        raise ValueError(f"{kind} upload used the wrong mode or bytes for {filename}: {modes}")
                    modes.clear()
                    run(*args, "--transfer-type", kind, "download", "/" + filename, str(back))
                    if (back / filename).read_bytes() != expected or ("RETR", mode) not in modes:
                        raise ValueError(f"{kind} download used the wrong mode or bytes for {filename}: {modes}")
                print(f"PASS {binary.name} Auto, ASCII and Binary, including a split CRLF and native line endings")
        if native or sys.platform == "win32":
            delayed_round_trip(run, work)
        if secure:
            from secure_smoke import check_protocols
            check_protocols(cmd, app, env, work, remote, back)
        check_clean(installed, scratch)
        if sys.platform == "win32":
            check_windows_cleanup(run, scratch)
            check_clean(installed, scratch)
            print("PASS Windows launcher cleaned up after a 250 ms file lock and preserved the CLI error")
        print(f"PASS {binary.name} standalone version, CLI, Unicode FTP upload and download, dates, cleanup")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--secure", action="store_true", help="Test isolated FTPS and SFTP connections")
    parser.add_argument("--native", action="store_true", help="Also exercise the native desktop driver")
    parser.add_argument("binary", type=Path, nargs="+")
    logging.basicConfig(level=logging.WARNING)
    options = parser.parse_args()
    for target in options.binary:
        smoke_release(target.resolve(strict=True), options.secure, options.native)
