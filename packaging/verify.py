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
        help_text = run("flatpak", "build", "--runtime", "--readonly", "--unshare=network",
                        app, "/app/bin/miftp", "--help")
    else:
        raise ValueError(f"Unsupported package: {package}")
    check_help(help_text)
    for name in ("butterfly.png", "miftp.png", "tide.png"):
        if sha256(prefix / "bin/assets/sol" / name) != sha256(ROOT / "assets/sol" / name):
            raise RuntimeError(f"Changed artwork: {name}")
    run("desktop-file-validate", prefix / "share/applications" / f"{APP}.desktop")
    inventory = set()
    for line in (prefix / "share/licenses/miftp/libraries.sha256").read_text().splitlines():
        digest, library = line.split("  ")
        if sha256(prefix / "lib" / library) != digest:
            raise RuntimeError(f"Changed library: {library}")
        inventory.add(library)
    if bundled is not None and (not bundled or set(bundled) != inventory):
        raise RuntimeError("AppImage dependencies differ from the library inventory")
    print(f"PASS {package.name}  {sha256(package)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", nargs="+", type=Path)
    for path in parser.parse_args().packages:
        with tempfile.TemporaryDirectory(prefix="miftp-smoke-") as directory:
            verify(path.resolve(strict=True), Path(directory))
