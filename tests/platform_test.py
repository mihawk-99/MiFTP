#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Test the native adapter locally. Add --wine for an isolated MinGW/Wine run on Linux."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

SOURCE = Path(__file__).with_suffix(".c")


def compile_probe(compiler, binary, *libraries):
    subprocess.run([compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2",
                    SOURCE, "-o", binary, *libraries], check=True, timeout=60)


def compile_windows_paths(root, binary):
    # Keep the test package and Blood's workspace store out of the checkout.
    package = root / "paths"
    src = package / "src"
    src.mkdir(parents=True)
    shutil.copyfile(SOURCE.parents[1] / "src/local_paths.blood", src / "local_paths.blood")
    shutil.copyfile(SOURCE.with_name("windows_paths.blood.in"), src / "main.blood")
    (package / "package.blood").write_text('Package { name: "miftp", entry: "miftp.main" }\n')
    env = dict(os.environ, BLOOD_CPU="generic", BLOOD_OFFLINE="1", XDG_CACHE_HOME=str(root / "cache"))
    ir = root / "ir"
    subprocess.run(["blood", "check"], cwd=package, env=env, check=True, timeout=90)
    subprocess.run(["blood", "--frozen", "build", "--target", "windows-x64",
                    "--emit", "ir", "-o", ir], cwd=package, env=env, check=True, timeout=90)
    # Blood emits the MSVC triple. For this standalone runtime test only,
    # use Clang's MinGW backend to select the installed CRT and stack probes.
    subprocess.run(["clang", "--target=x86_64-w64-windows-gnu", "-Wno-override-module",
                    "-c", *sorted(ir.glob("*.ll"))], cwd=ir, check=True, timeout=90)
    subprocess.run(["x86_64-w64-mingw32-gcc", "-fuse-ld=lld", *sorted(ir.glob("*.o")),
                    "-lws2_32", "-lbcrypt", "-lsynchronization", "-o", binary], check=True, timeout=60)


def run_isolated(root, paths_only=False):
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
        "--setenv", "MIFTP_TEST_PROFILE", "private",
        "/bin/sh", "-ec", ("" if paths_only else "(cd linux && ./probe); ") +
        "(cd windows && wine probe.exe); wineserver -w",
    ])
    result = subprocess.run(command, text=True, stderr=subprocess.PIPE, timeout=150)
    if result.returncode:
        raise SystemExit(f"{result.stderr}Isolated probe exited with {result.returncode}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    probes = parser.add_mutually_exclusive_group()
    probes.add_argument("--wine-paths", action="store_true", help="Test Blood profile paths under Wine")
    probes.add_argument("--wine", action="store_true", help="Require MinGW, Wine and Bubblewrap")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="miftp-platform-") as tmp:
        root = Path(tmp)
        if args.wine_paths:
            windows = root / "home/windows"
            windows.mkdir(parents=True)
            compile_windows_paths(root, windows / "probe.exe")
            run_isolated(root, paths_only=True)
            print("PASS Windows Blood profile paths and settings I/O under Wine")
            return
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
