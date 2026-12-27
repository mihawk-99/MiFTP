#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Restart a headless desktop against a temporary loopback FTP server."""

import json
import logging
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import warnings

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

from scale_test import read_queue

BINARY = Path(__file__).resolve().parents[1] / "miftp"
OLD = b"previous contents"
SIZE = 6 * 1024 * 1024


def wait_for(child, check, description, timeout=15):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if child.poll() is not None:
            raise AssertionError(f"MiFTP exited with {child.returncode} before {description}")
        if check():
            return
        time.sleep(.02)
    raise AssertionError(f"Timed out waiting for {description}")


def stop(child, crash=False):
    if child.poll() is None:
        if crash:
            child.kill()
        else:
            child.terminate()
        try:
            child.wait(5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
            raise


def integration(root):
    local, remote = root / "local", root / "remote"
    queue = root / "config/miftp/queue.json"
    for directory in (local, remote, queue.parent):
        directory.mkdir(parents=True)
    offsets = []
    listings, reads, published = [], [], []
    auth = DummyAuthorizer()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        auth.add_anonymous(str(remote), perm="elradfmwMT")

    class Handler(FTPHandler):
        authorizer = auth

        def ftp_MLSD(self, path):
            listings.append(Path(path))
            return super().ftp_MLSD(path)

        def ftp_RETR(self, path):
            reads.append(Path(path))
            return super().ftp_RETR(path)

        def ftp_RNTO(self, path):
            published.append(Path(path))
            return super().ftp_RNTO(path)

        def ftp_REST(self, arg):
            offsets.append(int(arg))
            return super().ftp_REST(arg)

    server = FTPServer(("127.0.0.1", 0), Handler)
    port = server.socket.getsockname()[1]
    thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
    thread.start()
    env = dict(os.environ, HOME=str(root), XDG_CONFIG_HOME=str(root / "config"),
               XDG_CACHE_HOME=str(root / "cache"), XDG_DATA_HOME=str(root / "data"),
               SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software",
               MIFTP_REDUCED_MOTION="1", DBUS_SESSION_BUS_ADDRESS="disabled:")

    def start(*args, workers=3):
        return subprocess.Popen([BINARY, "-H", "127.0.0.1", "-P", str(port),
                                 "-j", str(workers), "--no-turbo", *args, "gui", "/"], env=env)

    def saved():
        return json.loads(queue.read_text())["rows"]

    def row(upload, name):
        return dict(host="127.0.0.1", port=port, user="anonymous", protocol="ftp",
                    upload=upload, local=str(local / name), remote="/" + name, size=SIZE,
                    priority=2, paused=False, started=True, outcome=0, verify=True, policy="resume")

    def partial(folder):
        return list(folder.glob(".miftp-*.part"))

    def copying():
        return all(len(parts) == 1 and len(OLD) < parts[0].stat().st_size < SIZE
                   for parts in [partial(local), partial(remote)])

    try:
        for corrupt in [False, True]:
            (local / "up").write_bytes(os.urandom(SIZE))
            (remote / "down").write_bytes(os.urandom(SIZE))
            (local / "down").write_bytes(OLD)
            (remote / "up").write_bytes(OLD)
            queue.write_text(json.dumps(dict(version=1, paused=False,
                                             rows=[row(True, "up"), row(False, "down")])))
            child = start("--upload-limit", "2048", "--download-limit", "2048")
            try:
                wait_for(child, copying, "simultaneous partial uploads and downloads")
            finally:
                stop(child, crash=True)

            pending = saved()
            assert len(pending) == 2 and all(r["stage_id"] and r["verify"] for r in pending), pending
            assert (local / "down").read_bytes() == (remote / "up").read_bytes() == OLD
            parts = partial(local) + partial(remote)
            assert len(parts) == 2
            lengths = [p.stat().st_size for p in parts]
            assert all(0 < n < SIZE for n in lengths), lengths
            if corrupt:
                for part in parts:
                    with part.open("r+b") as stream:
                        value = stream.read(1)[0]
                        stream.seek(0)
                        stream.write(bytes([value ^ 1]))
            offsets.clear()
            child = start()
            try:
                wait_for(child, lambda: len(saved()) == 2 and all(r["outcome"] == 1 for r in saved()),
                         "both transfers in successful history")
            finally:
                stop(child)
            assert sorted(offsets) == sorted(lengths), (offsets, lengths)
            assert not partial(local) and not partial(remote)
            for name in ("up", "down"):
                assert (local / name).read_bytes() == (remote / name).read_bytes()
            print("PASS", "damaged prefixes detected and replaced" if corrupt else
                  "resumed both directions from persisted offsets", lengths)
        # A second desktop in the same account must never resume a live
        # window's queue or touch its in-progress staging files.
        primary = remote / "first-window"
        secondary = remote / "second-window"
        primary.write_bytes(os.urandom(SIZE))
        secondary.write_bytes(b"independent queue")

        def window_job(path):
            return dict(row(False, path.name), started=False, policy="overwrite", verify=False,
                        size=path.stat().st_size)

        other_queue = queue.with_name("queue-2.json")
        queue.write_text(json.dumps(dict(rows=[window_job(primary)])))
        other_queue.write_text(json.dumps(dict(rows=[window_job(secondary)])))
        reads.clear()
        owner = start("--download-limit", "512")
        try:
            wait_for(owner, lambda: primary in reads and bool(partial(local)), "the first window's transfer")
            second = start()
            try:
                wait_for(second, lambda: (local / secondary.name).exists() or reads.count(primary) > 1,
                         "the second window's transfer")
                assert reads.count(primary) == 1, "second window replayed a live queue"
                assert (local / secondary.name).read_bytes() == secondary.read_bytes()
                assert not (local / primary.name).exists() and saved()[0]["outcome"] == 0
                wait_for(second, lambda: json.loads(other_queue.read_text())["rows"][0]["outcome"] == 1,
                         "second window history")
            finally:
                stop(second)
        finally:
            stop(owner, crash=True)
        owner = start()
        try:
            wait_for(owner, lambda: saved()[0]["outcome"] == 1, "the first queue after a crash")
            assert (local / primary.name).read_bytes() == primary.read_bytes()
            assert reads.count(secondary) == 1
        finally:
            stop(owner)
        print("PASS concurrent desktop windows isolate queue ownership and release it after a crash")

        # An upload owns its final path until publication. A dependent
        # download must wait, but not an independent drop behind it.
        (local / "copy").mkdir()
        (local / "long").write_bytes(os.urandom(SIZE))
        (remote / "independent").write_bytes(b"free worker")
        writer = row(True, "long")
        reader = dict(row(False, "long"), local=str(local / "copy/long"))
        free = dict(row(False, "independent"), size=len(b"free worker"))
        queue.write_text(json.dumps(dict(version=1, rows=[writer, reader, free])))
        child = start("--upload-limit", "1536")
        try:
            wait_for(child, lambda: (local / "independent").is_file(), "an independent download")
            assert (local / "independent").read_bytes() == b"free worker"
            assert not (remote / "long").exists() and not (local / "copy/long").exists()
            wait_for(child, lambda: len(saved()) == 3 and all(r["outcome"] == 1 for r in saved()),
                     "the upload and its dependent download")
            assert (local / "copy/long").read_bytes() == (local / "long").read_bytes()
        finally:
            stop(child)
        print("PASS independent transfer uses a free slot before a blocked download")

        # Resuming a folder whose remaining child is paused must leave
        # the single available file slot usable by an unrelated transfer.
        (remote / "paused-tree").mkdir()
        (local / "paused-tree").mkdir()
        (remote / "paused-tree/held").write_bytes(b"hold")
        (remote / "ready").write_bytes(b"now")
        paused = dict(row(False, "paused-tree"), scanned=True, size=4, children=[
            dict(name="held", size=4, paused=True, outcome=0),
        ])
        ready = dict(row(False, "ready"), size=3)
        queue.write_text(json.dumps(dict(version=1, rows=[paused, ready])))
        child = start(workers=1)
        try:
            wait_for(child, lambda: any(r["remote"] == "/ready" and r["outcome"] == 1 for r in saved()),
                     "the only available slot")
            assert (local / "ready").read_bytes() == b"now"
            assert not (local / "paused-tree/held").exists()
        finally:
            stop(child)
        active = [r for r in saved() if not r["outcome"]]
        assert len(active) == 1 and active[0]["children"][0]["paused"]
        print("PASS suspended child releases the only slot and remains paused")
        source = remote / "tree"
        (source / "nested").mkdir(parents=True)
        for n in range(32):
            parent = source if n % 2 else source / "nested"
            (parent / f"{n}.bin").write_bytes(bytes([n]) * 131072)
        queue.write_text(json.dumps(dict(version=1, rows=[row(False, "tree")])))
        child = start("--download-limit", "768")
        try:
            def checkpointed():
                saved_row = saved()[0]
                files = saved_row.get("children", [])
                return (saved_row.get("scanned") and not saved_row.get("remaining_dirs") and
                        len(files) == 32 and 0 < sum(f["outcome"] == 1 for f in files) < 32)

            wait_for(child, checkpointed, "completed child checkpoints during a folder transfer")
        finally:
            stop(child, crash=True)
        completed = {source / f["name"] for f in saved()[0]["children"] if f["outcome"] == 1}
        listings.clear()
        reads.clear()
        child = start()
        try:
            wait_for(child, lambda: saved()[0]["outcome"] == 1, "restored folder completion")
        finally:
            stop(child)
        assert not completed.intersection(reads), completed.intersection(reads)
        assert source not in listings and source / "nested" not in listings, listings
        assert len(saved()[0]["children"]) == 32
        assert not list(local.rglob(".miftp-*.part"))
        for f in source.rglob("*.bin"):
            assert f.read_bytes() == (local / "tree" / f.relative_to(source)).read_bytes()
        print("PASS restored folder without relisting or rereading", len(completed), "completed children")

        # Saturate the producer's 4096-file look-ahead. At the first
        # checkpoint the folder inventory spans nine pages and one nested
        # directory is still undiscovered. Kill during actual data transfer.
        if os.environ.get("MIFTP_LARGE_TESTS") == "1":
            count = 4200
            for upload in (False, True):
                name = "upload-tree" if upload else "download-tree"
                source = (local if upload else remote) / name
                target = (remote if upload else local) / name
                (source / "later").mkdir(parents=True)
                (source / "later/leaf").write_text("not discovered yet")
                for i in range(count):
                    (source / f"{i:04}.bin").write_bytes(i.to_bytes(4, "big") * 1024)
                queue.write_text(json.dumps(dict(version=1, rows=[row(upload, name)])))
                child = start("--upload-limit" if upload else "--download-limit", "256")
                try:
                    def paged_checkpoint():
                        try:
                            entry = read_queue(queue, children=True)[0]
                        except FileNotFoundError:
                            # A simultaneous atomic publish retired this page.
                            return False
                        files = entry.get("children", [])
                        return (entry.get("scanned") and entry["remaining_dirs"] == ["later"]
                                and len(files) == count and len(entry["parts"]) == 9
                                and any(item["outcome"] == 1 for item in files))

                    wait_for(child, paged_checkpoint, "a paged checkpoint during discovery")
                finally:
                    stop(child, crash=True)
                entry = read_queue(queue, children=True)[0]
                completed = {(remote / name / f["name"]) for f in entry["children"] if f["outcome"] == 1}
                assert completed and entry["remaining_dirs"] == ["later"]
                # Workers can publish additional files between the last disk
                # checkpoint and SIGKILL. Resume must verify and skip precisely
                # those files, without misreporting them as new transfers.
                on_disk = {remote / name / f.name for f in target.glob("*.bin")}
                assert completed <= on_disk
                listings.clear()
                reads.clear()
                published.clear()
                child = start()
                try:
                    wait_for(child, lambda: saved()[0]["outcome"] != 0, "paged folder completion", timeout=90)
                finally:
                    stop(child)
                entry = read_queue(queue, children=True)[0]
                assert entry["outcome"] == 1 and len(entry["children"]) == count + 1, entry["reason"]
                assert all(item["outcome"] in (1, 2) for item in entry["children"])
                skipped = {remote / name / f["name"] for f in entry["children"] if f["outcome"] == 2}
                assert skipped == on_disk - completed
                assert all(item["transferred"] == item["size"] for item in entry["children"])
                if upload:
                    assert not on_disk.intersection(published)
                else:
                    assert not completed.intersection(reads)
                    assert source not in listings and listings.count(source / "later") == 1, listings
                assert not list(target.rglob(".miftp-*.part"))
                assert len(list(target.glob("*.bin"))) == count
                for f in source.rglob("*"):
                    if f.is_file():
                        assert f.read_bytes() == (target / f.relative_to(source)).read_bytes()
                print(f"PASS {name} resumed nine pages with {len(completed)} completed files, {len(skipped)} verified skips and one unscanned folder")
    finally:
        server.close_all()
        thread.join(2)


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    with tempfile.TemporaryDirectory(prefix="miftp-restart-") as scratch:
        integration(Path(scratch))
