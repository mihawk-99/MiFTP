#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Extract and smoke-test local packages without installing anything."""

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from build import APP, ARCH, ROOT, WAYLAND_CLIENT, check_help, check_wayland_client, libraries, sha256


def check_desktop(app, prefix):
    # --help bypasses the exported launcher and its icons entirely.
    entry = Path(f"share/applications/{APP}.desktop")
    png = Path(f"share/icons/hicolor/256x256/apps/{APP}.png")
    svg = Path(f"share/icons/hicolor/scalable/apps/{APP}.svg")
    files = {entry: ROOT / "packaging" / entry.name,
             png: ROOT / "assets/sol/miftp.png", svg: ROOT / "assets/sol/miftp.svg"}
    expected = {prefix / name: source for name, source in files.items()}
    if prefix == app / "usr":
        expected.update({app / entry.name: files[entry], app / png.name: files[png],
                         app / ".DirIcon": files[png]})
    else:
        expected.update({app / "export" / name: source for name, source in files.items()})
    for path, source in expected.items():
        if not path.is_file() or sha256(path) != sha256(source):
            raise RuntimeError(f"Missing or changed desktop file: {path.relative_to(app)}")


def verify(package, work, *, glibc=False, desktop=False):
    env = dict(os.environ, HOME=str(work), XDG_CONFIG_HOME=str(work / "config"),
               XDG_DATA_HOME=str(work / "data"), XDG_CACHE_HOME=str(work / "cache"),
               XDG_RUNTIME_DIR=str(work / "runtime"), DBUS_SESSION_BUS_ADDRESS="disabled:")
    (work / "runtime").mkdir(mode=0o700)

    def run(*args):
        return subprocess.check_output(args, cwd=work, env=env, text=True, timeout=60)

    bundled = None
    if package.suffix == ".AppImage":
        run(package, "--appimage-extract")
        app = work / "squashfs-root"
        prefix = app / "usr"
        if sha256(prefix / "share/miftp/update.py") != sha256(ROOT / "packaging/update.py"):
            raise RuntimeError("Missing or changed AppImage updater")
        launcher = app / "AppRun"
        binary = launcher.resolve(strict=True)
        if binary != app.resolve() / "usr/bin/miftp":
            raise RuntimeError("AppRun must point to the bundled executable")
        help_text = run(launcher, "--help")
        # Debian 13's ldd expands $ORIGIN relative to the name it receives,
        # while execve follows AppRun's symlink before expanding $ORIGIN.
        bundled = dict(libraries(binary, env=env))
        for name, path in bundled.items():
            if path.resolve() != prefix.resolve() / "lib" / name:
                raise RuntimeError(f"AppImage used a host library: {name}")
    elif package.suffix == ".flatpak":
        repo = f"--repo={work}/repo"
        run("ostree", repo, "init", "--mode=archive")
        run("flatpak", "build-import-bundle", work / "repo", package)
        app = work / "extracted"
        run("ostree", repo, "checkout", "--user-mode", f"app/{APP}/{ARCH}/stable", app)
        prefix = app / "files"
        sandbox = ["flatpak", "build", "--runtime", "--readonly", "--unshare=network", app]
        help_text = run(*sandbox, "/app/bin/miftp", "--help")
        source = prefix / "share/licenses/miftp/keyring.c"
        if source.exists() or (prefix / "libexec/miftp-keyring").exists():
            if not source.is_file() or sha256(source) != sha256(ROOT / "packaging/keyring.c"):
                raise RuntimeError("Missing or changed Flatpak keyring helper source")
            run(*sandbox, "/app/libexec/miftp-keyring", "--help")
    else:
        raise ValueError(f"Unsupported package: {package}")
    check_help(help_text)
    assets = {prefix / "bin/assets/sol" / name: ROOT / "assets/sol" / name
              for name in ("butterfly.png", "miftp.png", "tide.png", "README.md")}
    assets[prefix / "share/licenses/miftp/LICENSE"] = ROOT / "LICENSE"
    for path, source in assets.items():
        if not path.is_file() or sha256(path) != sha256(source):
            raise RuntimeError(f"Missing or changed package asset: {path.relative_to(prefix)}")
    check_desktop(app, prefix)
    run("desktop-file-validate", prefix / "share/applications" / f"{APP}.desktop")
    inventory = set()
    for line in (prefix / "share/licenses/miftp/libraries.sha256").read_text().splitlines():
        digest, library = line.split("  ")
        if sha256(prefix / "lib" / library) != digest:
            raise RuntimeError(f"Changed library: {library}")
        inventory.add(library)
    if inventory != {path.name for path in (prefix / "lib").glob("*")}:
        raise RuntimeError("Packaged libraries differ from the library inventory")
    if bundled is not None and (not bundled or set(bundled) != inventory):
        raise RuntimeError("AppImage dependencies differ from the library inventory")
    if bundled is not None and WAYLAND_CLIENT in bundled:
        check_wayland_client(prefix / "lib" / WAYLAND_CLIENT)
    if glibc:
        report_glibc(app)
    if desktop:
        check_first_launch(app)
    print(f"PASS {package.name}  {sha256(package)}")


def report_glibc(app):
    # Inspect the whole dependency tree. A bundled library can need a newer
    # glibc than MiFTP. Launch on each target to check actual compatibility.
    files = [app / "usr/bin/miftp", *sorted((app / "usr/lib").iterdir())]
    output = subprocess.check_output(["readelf", "--version-info", "--wide", *files],
                                     env=dict(os.environ, LC_ALL="C"), text=True, timeout=60)
    versions = re.findall(r"\bName: GLIBC_([0-9]+(?:\.[0-9]+)+)\b", output)
    if not versions:
        raise RuntimeError("No numeric GLIBC symbol requirements found")
    latest = max(versions, key=lambda version: tuple(map(int, version.split("."))))
    print(f"Highest required numeric glibc symbol version: GLIBC_{latest}")
    tags = sorted(set(re.findall(r"\bName: (GLIBC_[A-Z][A-Z0-9_]+)\b", output)))
    if tags:
        print("Additional glibc tags: " + ", ".join(tags))


def check_first_launch(app):
    env = dict(os.environ, MIFTP_BIN=str(app / "AppRun"))
    subprocess.run([sys.executable, ROOT / "tests/first_launch_test.py",
                    "FirstLaunchTest.test_menus"], env=env, cwd=app, check=True, timeout=90)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", nargs="+", type=Path)
    parser.add_argument("--glibc", action="store_true", help="Report AppImage glibc symbols with readelf")
    parser.add_argument("--desktop", action="store_true", help="Exercise the AppImage in Xvfb")
    args = parser.parse_args()
    for path in args.packages:
        if (args.glibc or args.desktop) and path.suffix != ".AppImage":
            parser.error("--glibc and --desktop require an AppImage")
        with tempfile.TemporaryDirectory(prefix="miftp-smoke-") as directory:
            verify(path.resolve(strict=True), Path(directory), glibc=args.glibc, desktop=args.desktop)
