#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Smoke-test a staged Windows client under isolated Wine, Xvfb and loopback FTP."""

import argparse
import importlib.util
import logging
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time


def wine(*args):
    # Wine background services can inherit a pipe beyond the command's life.
    with tempfile.TemporaryFile() as log:
        result = subprocess.run(["wine", "/app/miftp.exe", *args], stdout=log, stderr=log, timeout=45)
        log.seek(0)
        output = log.read().decode("utf-8", errors="replace")
    if result.returncode:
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
        FTPHandler.authorizer = auth
        server = FTPServer(("127.0.0.1", 0), FTPHandler)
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
        finally:
            server.close_all()
            thread.join(timeout=2)


def desktop():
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


def inside():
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
        if "MiFTP v" not in wine("--version") or "Usage:" not in wine("--help"):
            raise RuntimeError("Unexpected version or help output")
        round_trip()
        desktop()
    finally:
        subprocess.run(["wineserver", "-k"], timeout=10)
        xvfb.terminate()
        xvfb.wait(timeout=10)
    print("PASS isolated Wine CLI, verified Unicode FTP round trips and desktop open/close")


def run(root, app, tools):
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
        "--ro-bind", app, "/app", "--ro-bind", Path(__file__).resolve(), "/test/client.py",
        "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", "/run",
        "--dir", "/tmp/.X11-unix", "--dir", "/var/lib/xkb",
        "--bind", home, "/home/fixture", "--bind", runtime, "/run/fixture", "--chdir", "/test",
    ]
    # Python 3.12+ installs the asyncore/asynchat modules separately.
    for name in ("pyftpdlib", "asyncore", "asynchat"):
        module = importlib.util.find_spec(name)
        if not module or not module.origin:
            raise SystemExit(f"Missing pyftpdlib or its dependencies ({name})")
        source = Path(module.origin)
        path = source.parent if module.submodule_search_locations else source
        command.extend(["--ro-bind", path, "/test/" + path.name])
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
    result = subprocess.run([*command, "python3", "-B", "-c", "import client; client.inside()"], timeout=180)
    if result.returncode:
        raise SystemExit(f"Isolated Wine test exited with {result.returncode}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path, help="Staged Windows client directory")
    parser.add_argument("--tools", type=Path, help="Optional prefix containing Xvfb, xdotool and their libraries")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="miftp-wine-") as temporary:
        run(Path(temporary), args.app.resolve(), args.tools.resolve() if args.tools else None)
