#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Extract and smoke-test local packages without installing anything."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from build import APP, ARCH, ROOT, check_help, libraries, sha256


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


def verify(package, work):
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
    for name in ("butterfly.png", "miftp.png", "tide.png"):
        if sha256(prefix / "bin/assets/sol" / name) != sha256(ROOT / "assets/sol" / name):
            raise RuntimeError(f"Changed artwork: {name}")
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
    print(f"PASS {package.name}  {sha256(package)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", nargs="+", type=Path)
    for path in parser.parse_args().packages:
        with tempfile.TemporaryDirectory(prefix="miftp-smoke-") as directory:
            verify(path.resolve(strict=True), Path(directory))
