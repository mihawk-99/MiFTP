#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Extract and smoke-test local packages without installing anything."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from build import APP, ARCH, ROOT, sha256


def verify(package, work):
    env = dict(os.environ, HOME=str(work), XDG_CONFIG_HOME=str(work / "config"),
               XDG_DATA_HOME=str(work / "data"), XDG_CACHE_HOME=str(work / "cache"),
               XDG_RUNTIME_DIR=str(work / "runtime"), DBUS_SESSION_BUS_ADDRESS="disabled:")
    (work / "runtime").mkdir(mode=0o700)

    def run(*args):
        return subprocess.check_output(args, cwd=work, env=env, text=True, timeout=60)

    if package.suffix == ".AppImage":
        run(package, "--appimage-extract")
        app = work / "squashfs-root"
        prefix = app / "usr"
        if sha256(prefix / "share/miftp/update.py") != sha256(ROOT / "packaging/update.py"):
            raise RuntimeError("Missing or changed AppImage updater")
        help_text = run(app / "AppRun", "--help")
        if str(prefix) not in run("ldd", app / "AppRun"):
            raise RuntimeError("AppImage loader did not use its bundled libraries")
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
    if "MiFTP" not in help_text or "--ftps" not in help_text or "--sftp" not in help_text:
        raise RuntimeError("The packaged command did not return MiFTP help")
    for name in ("butterfly.png", "miftp.png", "tide.png"):
        if sha256(prefix / "bin/assets/sol" / name) != sha256(ROOT / "assets/sol" / name):
            raise RuntimeError(f"Changed artwork: {name}")
    run("desktop-file-validate", prefix / "share/applications" / f"{APP}.desktop")
    for line in (prefix / "share/licenses/miftp/libraries.sha256").read_text().splitlines():
        digest, library = line.split("  ")
        if sha256(prefix / "lib" / library) != digest:
            raise RuntimeError(f"Changed library: {library}")
    print(f"PASS {package.name}  {sha256(package)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", nargs="+", type=Path)
    for path in parser.parse_args().packages:
        with tempfile.TemporaryDirectory(prefix="miftp-smoke-") as directory:
            verify(path.resolve(strict=True), Path(directory))
