#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Run an isolated round trip using only the final release file."""

import argparse
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading

from build import VERSION, check_help


def smoke_release(binary):
    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import FTPHandler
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

        def run(*args):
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
        auth = DummyAuthorizer()
        auth.add_user("fixture", "loopback", str(remote), perm="elradfmwMT")

        class Handler(FTPHandler):
            authorizer = auth

        server = FTPServer(("127.0.0.1", 0), Handler)
        port = server.socket.getsockname()[1]
        thread = threading.Thread(target=server.serve_forever,
                                  kwargs={"timeout": .05, "handle_exit": False}, daemon=True)
        thread.start()
        try:
            args = ["-H", "127.0.0.1", "-P", str(port), "-u", "fixture", "-p", "loopback",
                    "-j", "1", "--verify", "--no-turbo", "--timeout", "8", "--retries", "0", "-q"]
            name = "MiFTP test 水.bin"
            content = bytes(range(256)) * 300 + b"\n\r\n"
            (work / name).write_bytes(content)
            run(*args, "upload", str(work / name), "/")
            if (remote / name).read_bytes() != content:
                raise ValueError("Upload differs from source")
            run(*args, "download", "/" + name, str(back))
            if (back / name).read_bytes() != content:
                raise ValueError("Download differs from source")
        finally:
            server.close_all()
            thread.join(3)
        if list(app.iterdir()) != [installed] or list(scratch.glob("MiFTP-*")):
            raise ValueError("Portable build left unexpected files")
        print(f"PASS {binary.name} standalone version, CLI, Unicode FTP upload and download, cleanup")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path, nargs="+")
    logging.basicConfig(level=logging.WARNING)
    for target in parser.parse_args().binary:
        smoke_release(target.resolve(strict=True))
