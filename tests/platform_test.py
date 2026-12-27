#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Test the native adapter locally. Add --wine for an isolated MinGW/Wine run on Linux."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile

SOURCE = Path(__file__).with_suffix(".c")


def compile_probe(compiler, binary, *libraries):
    subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2",
                    SOURCE, "-o", binary, *libraries], check=True, timeout=60)


def run_isolated(root):
    # Wine initializes a new prefix. Give it only the compiled probes, a
    # disposable home and the system runtime, with no host display or network.
    etc = root / "etc"
    etc.mkdir()
    (etc / "passwd").write_text(f"fixture:x:{os.getuid()}:{os.getgid()}:Test:/home/fixture:/bin/sh\n")
    (etc / "group").write_text(f"fixture:x:{os.getgid()}:\n")
    (etc / "nsswitch.conf").write_text("passwd: files\ngroup: files\nhosts: files\n")
    (etc / "hosts").write_text("127.0.0.1 localhost\n")
    command = ["bwrap", "--unshare-all", "--new-session", "--die-with-parent", "--clearenv"]
    for path in ("/usr/bin", "/usr/lib", "/usr/lib64", "/lib64", "/usr/share/wine",
                 "/usr/share/fonts", "/usr/share/locale"):
        if Path(path).is_dir():
            command.extend(["--ro-bind", path, path])
    command.extend([
        "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
        "--ro-bind", etc, "/etc", "--dev", "/dev", "--proc", "/proc",
        "--tmpfs", "/tmp", "--tmpfs", "/run", "--bind", root / "home", "/home/fixture",
        "--chdir", "/home/fixture", "--setenv", "HOME", "/home/fixture",
        "--setenv", "USER", "fixture", "--setenv", "PATH", "/usr/bin:/bin",
        "--setenv", "LANG", "C.UTF-8",
        "--setenv", "WINEPREFIX", "/home/fixture/prefix",
        "--setenv", "WINEDLLOVERRIDES", "mscoree,mshtml=",
        "/bin/sh", "-ec", "(cd linux && ./probe); (cd windows && wine probe.exe); wineserver -w",
    ])
    result = subprocess.run(command, text=True, stderr=subprocess.PIPE, timeout=150)
    if result.returncode:
        raise SystemExit(result.stderr or f"Isolated probe exited with {result.returncode}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wine", action="store_true", help="Require MinGW, Wine and Bubblewrap")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="miftp-platform-") as tmp:
        root = Path(tmp)
        native = root / "home/linux"
        native.mkdir(parents=True)
        compile_probe("cc", native / "probe")
        if args.wine:
            windows = root / "home/windows"
            windows.mkdir()
            compile_probe("x86_64-w64-mingw32-gcc", windows / "probe.exe", "-lws2_32")
            run_isolated(root)
        else:
            subprocess.run([native / "probe"], cwd=native, check=True, timeout=30)


if __name__ == "__main__":
    main()
