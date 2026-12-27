#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise selective sync with private FTP data and deterministic races."""

import logging
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import tempfile
from threading import Thread

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.filesystems import AbstractedFS
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.log import config_logging
from pyftpdlib.servers import FTPServer

ROOT = Path(__file__).resolve().parents[1]


def races(root):
    # The editor and comparison tests may run concurrently. Avoid mutating
    # the comparison's root directory while it reconciles MLSD and LIST.
    (root / "remote/editor").mkdir(parents=True)
    for side, text in (("local", "base"), ("remote", "base plus new work")):
        folder = root / side / "short-compare"
        folder.mkdir(parents=True)
        (folder / "notes").write_text(text)
    (root / "remote/editor-short").mkdir()
    for name in ("edited", "unchanged"):
        (root / "remote/editor-short" / name).write_text("base plus new work")
    for case in ("tamper", "other", "early", "late", "conflict", "clean", "ignored", "corrupt", "replaced", "unmodified"):
        file = root / "remote" / f"editor-{case}" / "notes"
        file.parent.mkdir()
        file.write_text("base")
        file.chmod(0o600)
    for name in ("upload-source", "upload-target", "download-source", "download-target",
                 "folder", "appeared", "inflight", "download-reverted", "upload-link", "download-link"):
        for side in ("local", "remote"):
            folder = root / side / name
            folder.mkdir(parents=True)
            if side == "remote" and name in ("folder", "appeared"):
                continue
            (folder / "notes").write_text("home" if side == "local" else "away")

    for name in ("remote-file", "remote-folder", "local-folder", "remote-empty", "local-empty",
                 "upload-source-empty", "download-source-empty", "mixed", "local-file"):
        for side in ("local", "remote"):
            folder = root / side / name
            folder.mkdir(parents=True)
            if name.startswith(f"{side}-") and not name.endswith("-file"):
                continue
            if name.endswith("-empty"):
                if (name, side) not in (("upload-source-empty", "remote"), ("download-source-empty", "local")):
                    (folder / "notes").mkdir()
                continue
            if name == "mixed":
                for leaf in ("plain", "identified"):
                    file = folder / leaf
                    file.write_text("home" if side == "local" else "away")
                    stamp = 1767225600 if side == "local" else 1577836800
                    os.utime(file, (stamp, stamp))
                continue
            file = folder / "notes"
            file.write_text("home" if side == "local" else "away")
            file.chmod(0o600)
            newer = (side == "local") != (name == "local-file")
            stamp = 1767225600 if newer else 1577836800
            os.utime(file, (stamp, stamp))

    for side in ("remote", "local"):
        replacement = root / f"{side}-file-replacement"
        replacement.write_text("edit")
        replacement.chmod(0o600)
        os.utime(replacement, (1577836800, 1577836800))

    reads = []

    class PartialIdentityFS(AbstractedFS):
        def format_mlsx(self, basedir, listing, perms, facts, ignore_err=True):
            if Path(basedir).name != "mixed":
                yield from super().format_mlsx(basedir, listing, perms, facts, ignore_err)
                return
            for name in listing:
                supplied = facts
                if name == "plain" or (root / "omit-identities").exists():
                    supplied = [fact for fact in facts if fact != "unique"]
                yield from super().format_mlsx(basedir, [name], perms, supplied, ignore_err)

    class Handler(FTPHandler):
        abstracted_fs = PartialIdentityFS

        def ftp_FEAT(self, line):
            # Report permissions via LIST alone on the preview server.
            if (root / "remote/preview").exists():
                return self.respond("211-Features\r\n MLST type*;size*;modify*;\r\n MDTM\r\n MFMT\r\n SIZE\r\n211 End")
            return super().ftp_FEAT(line)

        def save_again(self, phase):
            # Atomic editor save while MiFTP verifies a staged upload.
            local = root / f"editor-{phase}"
            if local.read_text() == "first":
                replacement = local.with_suffix(".new")
                replacement.write_text("again" if phase == "early" else "second")
                replacement.replace(local)

        def on_file_received(self, path):
            if Path(path).parent.name == "editor-early":
                self.save_again("early")
            if Path(path).parent.name in ("editor-clean", "editor-ignored", "editor-corrupt", "preview"):
                Path(path).chmod(0o644)

        def ftp_SITE_CHMOD(self, path, mode):
            folder = Path(path).parent.name
            if folder == "editor-ignored":
                return self.respond("200 Command acknowledged.")
            if folder == "editor-corrupt":
                Path(path).write_bytes(b"oops")
            return super().ftp_SITE_CHMOD(path, mode)

        def ftp_RETR(self, path):
            target = Path(path)
            if target.parent.name in ("editor-other", "editor-tamper") and target.name == "notes":
                if target.parent.name == "editor-other":
                    self.save_again("other")
                stage, = target.parent.glob(".miftp-*.part")
                stamp = stage.stat().st_mtime_ns
                stage.write_bytes(b"other")
                os.utime(stage, ns=(stamp, stamp))
            if target.parent.name == "editor-late" and target.name == "notes":
                self.save_again("late")
            if target.parent.name == "editor-conflict" and target.name == "notes":
                self.save_again("conflict")
                target.write_text("away")
            if target.parent.name in ("editor-replaced", "editor-unmodified") and target.name == "notes":
                # A RETR already in progress can finish reading an old inode
                # after a second editor has published a replacement.
                original = target.read_bytes()
                replacement = target.with_name("next")
                replacement.write_bytes(b"server revision")
                replacement.chmod(0o600)
                replacement.replace(target)
                return self.push_dtp_data(original, isproducer=False, cmd="RETR")
            if target.parent.name == "short-compare":
                return self.push_dtp_data(b"base", isproducer=False, cmd="RETR")
            if target.parent.name == "editor-short" and target.name in ("edited", "unchanged"):
                return self.push_dtp_data(b"base", isproducer=False, cmd="RETR")
            if target.parent.name == "download-reverted":
                # Compare version A, transfer and verify version B, then
                # restore A just in time for the final source check.
                reads.append(path)
                if len(reads) in (2, 4):
                    stamp = target.stat().st_mtime_ns
                    target.write_text("edit" if len(reads) == 2 else "away")
                    os.utime(target, ns=(stamp, stamp))
            return super().ftp_RETR(path)

        def ftp_STOR(self, path, mode="w"):
            folder = Path(path).parent
            if (folder / "create-late").exists():
                (folder / "notes (3).txt").write_text("late")
            if Path(path).parent.name == "inflight":
                target = Path(path).parent / "notes"
                stamp = target.stat().st_mtime_ns
                target.write_text("edit")
                os.utime(target, ns=(stamp, stamp))
            return super().ftp_STOR(path, mode)

    Handler.authorizer = DummyAuthorizer()
    Handler.authorizer.add_user("sync", "loopback", str(root / "remote"), perm="elradfmwMT")
    server = FTPServer(("127.0.0.1", 0), Handler, ioloop=IOLoop())
    port = server.socket.getsockname()[1]
    worker = Thread(target=server.serve_forever, args=(.025,), daemon=True)
    worker.start()
    try:
        env = dict(os.environ, MIFTP_SYNC_ROOT=str(root), MIFTP_SYNC_PORT=str(port), BLOOD_NO_VERDICT_CACHE="1")
        if "--gui-only" not in sys.argv:
            subprocess.run(["blood", "test", "--slot", "sync", "-k", "Sync "], check=True, cwd=ROOT, env=env, timeout=180)
        if "--gui" in sys.argv or "--gui-only" in sys.argv:
            desktop(root, port)
    finally:
        server.close_all()
        worker.join(2)
        assert not worker.is_alive()


def wait_for(test, seconds=8):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if test():
            return
        time.sleep(.05)
    raise AssertionError("Desktop did not reach the expected state")


def desktop(root, port):
    (root / "assets").symlink_to(ROOT / "assets", target_is_directory=True)
    local, remote = root / "home", root / "remote/preview"
    local.mkdir()
    remote.mkdir()
    for folder, name, contents in [
            (local, "local.txt", "from home"), (remote, "remote.txt", "away"),
            (local, "conflict", "here"), (remote, "conflict", "there"),
            (local, "update.txt", "new edition"), (remote, "update.txt", "older")]:
        file = folder / name
        file.write_text(contents)
        stamp = 1767225600 if name == "update.txt" and folder == local else 1577836800
        os.utime(file, (stamp, stamp))
    (remote / "update.txt").chmod(0o600)
    (local / "type").mkdir()
    (remote / "type").write_text("keep")
    (local / "type/hidden").write_text("ignored descendant")
    (local / ".secret").write_text("ignore")
    binary = Path(os.environ.get("MIFTP_BIN", ROOT / "miftp")).resolve()
    (root / "runtime").mkdir(mode=0o700)
    auth = root / "xauth"
    auth.touch(mode=0o600)
    display = f":{1000 + secrets.randbelow(20000)}"
    env = dict(HOME=str(local), XDG_CONFIG_HOME=str(root / "config"), XDG_CACHE_HOME=str(root / "cache"),
               XDG_RUNTIME_DIR=str(root / "runtime"), XDG_DATA_HOME=str(root / "data"),
               DISPLAY=display, XAUTHORITY=str(auth), DBUS_SESSION_BUS_ADDRESS="disabled:",
               LANG="C.UTF-8", SDL_VIDEO_DRIVER="x11", LIBGL_ALWAYS_SOFTWARE="1", SDL_RENDER_DRIVER="software",
               __EGL_VENDOR_LIBRARY_DIRS=str(root / "runtime"),
               MIFTP_REDUCED_MOTION="1", NO_AT_BRIDGE="1", PATH=os.environ["PATH"],
               LD_LIBRARY_PATH=os.environ.get("LD_LIBRARY_PATH", ""))
    subprocess.run(["xauth", "-f", auth, "add", display, ".", secrets.token_hex(16)], env=env, check=True)

    def mouse(*args, check=True):
        return subprocess.run(["xdotool", *args], env=env, check=check, capture_output=True, timeout=4)

    def check_copy(up, down, update):
        assert (remote / "local.txt").exists() == up
        assert (local / "remote.txt").exists() == down
        if up:
            assert (remote / "local.txt").read_text() == "from home"
        if down:
            assert (local / "remote.txt").read_text() == "away"
        assert (remote / "update.txt").read_text() == ("new edition" if update else "older")
        mode = (remote / "update.txt").stat().st_mode & 0o777
        assert mode == 0o600, oct(mode)
        assert (remote / "conflict").read_text() == "there" and (local / "conflict").read_text() == "here"
        assert (remote / "type").read_text() == "keep" and not (remote / ".secret").exists()

    def preview(*keys):
        mouse("key", "--delay", "100", "ctrl+shift+s", *keys, "Return")
        time.sleep(.75)
        if os.environ.get("MIFTP_SYNC_SCREEN"):
            subprocess.run(["magick", "import", "-window", "root", os.environ["MIFTP_SYNC_SCREEN"]],
                           env=env, check=True, timeout=4)
        mouse("key", "ctrl+Return")

    with subprocess.Popen(["Xvfb", display, "-auth", auth, "-nolisten", "tcp",
                           "-extension", "GLX", "-screen", "0", "1400x900x24"], env=env, cwd=root) as xvfb:
        try:
            time.sleep(.5)
            assert xvfb.poll() is None
            with subprocess.Popen([binary, "-H", "127.0.0.1", "-P", str(port), "-u", "sync", "-p", "loopback",
                                   "--retries", "0", "gui", "/preview"], env=env, cwd=root) as child:
                try:
                    wait_for(lambda: mouse("search", "--onlyvisible", "--name", "^MiFTP$", "windowfocus",
                                           check=False).returncode == 0)
                    wait_for(lambda: (root / "config/miftp/quickconnect.json").is_file())
                    time.sleep(.8)
                    preview("2", "4")
                    wait_for(lambda: (remote / "local.txt").exists())
                    time.sleep(.5)
                    check_copy(True, False, False)
                    preview("3")
                    wait_for(lambda: (local / "remote.txt").exists())
                    time.sleep(.5)
                    check_copy(True, True, False)
                    preview("1")
                    wait_for(lambda: (remote / "update.txt").read_text() == "new edition")
                    time.sleep(.5)
                    check_copy(True, True, True)
                    mouse("key", "ctrl+q")
                    assert child.wait(timeout=4) == 0
                finally:
                    if child.poll() is None:
                        child.terminate()
        finally:
            xvfb.terminate()
    print("PASS desktop new-only, update remote, update local, two-way, conflicts and hidden files")


if __name__ == "__main__":
    config_logging(level=logging.ERROR)
    with tempfile.TemporaryDirectory(prefix="miftp-sync-", dir="/tmp") as tmp:
        races(Path(tmp))
