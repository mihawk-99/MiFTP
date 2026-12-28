#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Time desktop recovery of verified Resume rows on disposable loopback FTP.

Requires pyftpdlib. Each run launches fresh upload and download clients.
This server has no remote hash command. Count one completed RETR per file
as one remote hash and reject extra reads or attempts to change the files.
Timing includes startup and observing the complete terminal queue, excluding
fixture creation, shutdown and the independent file and history checks.
"""

import argparse
from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time

from scale_test import check_pages, finished, history_entries, name, stop, write_paged_queue

PENDING, COMPLETED, SKIPPED, FAILED = 0, 1, 2, 4


def modified(i):
    return (1_700_000_000 + i) * 10**9


def snapshot(path):
    st = path.lstat()
    return (st.st_dev, st.st_ino, st.st_nlink, st.st_mode, st.st_size, st.st_mtime_ns,
            st.st_ctime_ns, hashlib.sha256(path.read_bytes()).digest())


def seed(local, remote, options):
    expected = {}
    for directory in (local, remote):
        directory.mkdir()
        for i in range(options.pending):
            path = directory / name(i, True)
            data = hashlib.shake_256(str(i).encode()).digest(64)
            # Row 0 differs in content only, even before verification starts.
            path.write_bytes(data[::-1] if options.changes and i == 0 and directory == remote else data)
            path.chmod(0o600 if i % 2 else 0o644)
            os.utime(path, ns=(modified(i), modified(i)))
            expected[path] = snapshot(path)
    return expected


@contextmanager
def endpoint(local, remote, options, expected, commands):
    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import FTPHandler
    from pyftpdlib.ioloop import IOLoop
    from pyftpdlib.servers import FTPServer

    sent = Counter()
    changed = set()
    late = remote / name(5, True)
    first_read = None

    class Handler(FTPHandler):
        authorizer = DummyAuthorizer()

        def on_connect(self):
            if options.legacy:
                self._available_facts = [f for f in self._available_facts if f != "unix.mode"]

        def pre_process_command(self, line, cmd, arg):
            nonlocal first_read
            # An unfinished page can flush early after 500 ms. Count that
            # allowance once per observed group of reads, never for slow
            # startup, queue serialization, or redundant back-to-back scans.
            if cmd == "RETR" and first_read is None:
                first_read = time.monotonic()
            elif cmd == "MLSD" and first_read is not None:
                if time.monotonic() - first_read >= .5:
                    commands["slow_batches"] += 1
                first_read = None
            commands[cmd] += 1
            return super().pre_process_command(line, cmd, arg)

        def process_command(self, cmd, arg, **kwargs):
            # Edit after the read, at the start of the confirming metadata request.
            # With unix.mode the client checks MLST directly. Otherwise it needs LIST.
            probe = cmd == "LIST" if options.legacy else cmd == "MLST" and Path(arg) == late
            if options.changes and probe and sent[late] and 5 not in changed:
                assert snapshot(late) == expected[late], late
                late.write_bytes(b"edited")
                expected[late] = snapshot(late)
                changed.add(5)
            return super().process_command(cmd, arg, **kwargs)

        def on_file_sent(self, filename):
            path = Path(filename)
            sent[path] += 1
            i = int(path.stem)
            if not options.changes or i not in (1, 2, 3, 4):
                return
            if i == 4:
                path = local / path.name
            assert snapshot(path) == expected[path], path
            if i == 1:
                path.chmod(0o640)
            elif i == 2:
                os.utime(path, ns=(modified(i), modified(i + 2)))
            else:
                # Replace one remote and one local inode, preserving size, mode and date.
                swap = path.with_suffix(".other")
                swap.write_bytes(path.read_bytes()[::-1])
                swap.chmod(path.stat().st_mode)
                os.utime(swap, ns=(modified(i), modified(i)))
                swap.replace(path)
            expected[path] = snapshot(path)
            changed.add(i)

    Handler.authorizer.add_user("bench", "temporary", str(remote), perm="elradfmwMT")
    server = FTPServer(("127.0.0.1", 0), Handler, ioloop=IOLoop())
    thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
    thread.start()
    try:
        yield server.socket.getsockname()[1]
    finally:
        server.close_all()
        thread.join(timeout=2)
        assert not thread.is_alive(), "Private FTP server did not exit"
    if options.changes:
        assert changed == {1, 2, 3, 4, 5}, changed
    assert sent == Counter(remote / name(i, True) for i in range(options.pending)), sent
    assert commands["RETR"] == options.pending, commands
    mutations = {"STOR", "STOU", "APPE", "DELE", "RNFR", "RNTO", "MFMT", "SITE", "MKD", "RMD"}
    assert not mutations.intersection(commands), commands


def measure(binary, local, home, port, journal, total):
    command = [binary, "-H", "127.0.0.1", "-P", str(port), "-u", "bench", "-p", "temporary",
               "-j", "4", "--fixed-workers", "--no-turbo", "--retries", "0", "gui", "/"]
    env = dict(PATH=os.defpath, HOME=str(home), TMPDIR=str(home), LANG="C.UTF-8", TZ="UTC",
               XDG_CONFIG_HOME=str(home / ".config"), XDG_DATA_HOME=str(home / ".data"),
               XDG_CACHE_HOME=str(home / ".cache"), XDG_RUNTIME_DIR=str(home),
               SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software",
               MIFTP_REDUCED_MOTION="1", DBUS_SESSION_BUS_ADDRESS="disabled:")

    def version():
        stat = journal.stat()
        return stat.st_ino, stat.st_mtime_ns

    stamp = version()
    start = time.perf_counter()
    child = subprocess.Popen(command, cwd=local, env=env)
    try:
        while time.perf_counter() - start < 300:
            assert child.poll() is None, child.returncode
            current = version()
            if current != stamp:
                stamp = current
                try:
                    # A terminal first page can coexist with pending rows on later pages.
                    if finished(journal, total):
                        return time.perf_counter() - start
                except FileNotFoundError:
                    stamp = None  # A newer checkpoint retired this page mid-read.
            time.sleep(.01)
        raise TimeoutError("Desktop recovery did not finish within 300 seconds")
    finally:
        stop(child)


def check_queue(journal, options, total, fixture):
    manifest = json.loads(journal.read_bytes())
    keys = manifest.get("pages", [])
    assert manifest["version"] == (2 if keys else 1)
    seen = bytearray(total)
    outcomes = Counter()
    for row in history_entries(journal, manifest["rows"], keys):
        i = int(Path(row["local"]).stem)
        assert 0 <= i < total and not seen[i], row
        seen[i] = 1
        expected = fixture(i)
        row.setdefault("preserve_time", True)
        row["origin"].setdefault("size_known", True)
        for field in ("host", "port", "user", "protocol", "local", "remote", "size", "upload",
                      "policy", "verify", "preserve_time", "origin"):
            assert row[field] == expected[field], (field, row, expected)
        assert not row.get("parts") and not row.get("children") and not row.get("remaining_dirs"), row
        outcome = SKIPPED if i < options.pending else COMPLETED
        if options.changes and i < 6:
            outcome = FAILED
        assert row["outcome"] == outcome, row
        outcomes[outcome] += 1
    assert all(seen), seen.count(0)
    check_pages(journal, [])
    return outcomes


def trial(root, options, upload, run):
    home, local, remote = root / "home", root / "local", root / "remote"
    home.mkdir(mode=0o700)
    journal = home / ".config/miftp/queue.json"
    expected = seed(local, remote, options)
    commands = Counter()
    total = options.pending + options.archived
    with endpoint(local, remote, options, expected, commands) as port:
        def fixture(i):
            leaf = name(i, True)
            pending = i < options.pending
            return dict(host="127.0.0.1", port=port, user="bench", protocol="ftp", upload=upload,
                        local=str(local / leaf), remote="/" + leaf, priority=2, paused=False,
                        started=True, size=64, policy="resume", verify=True, preserve_time=True,
                        stage_id="126-452" if pending else "", outcome=PENDING if pending else COMPLETED,
                        origin=dict(dir=False, size_known=True, modified=modified(i)))

        write_paged_queue(journal, (fixture(i) for i in range(total)))
        elapsed = measure(options.binary, local, home, port, journal, total)
    outcomes = check_queue(journal, options, total, fixture)
    assert expected.keys() == {p for directory in (local, remote) for p in directory.iterdir()}
    for path, original in expected.items():
        assert snapshot(path) == original, path
    if options.bounded:
        limit = 4 + (options.pending + 511) // 512 + commands["slow_batches"]
        assert max(commands["LIST"], commands["MLSD"]) <= limit, commands
    print(json.dumps(dict(run=run, direction="upload" if upload else "download", legacy=options.legacy,
                          changes=options.changes, archived=outcomes[COMPLETED], skipped=outcomes[SKIPPED],
                          failed=outcomes[FAILED], hashes=commands["RETR"], LIST=commands["LIST"],
                          MLSD=commands["MLSD"], MLST=commands["MLST"], slow_batches=commands["slow_batches"],
                          elapsed_s=round(elapsed, 6))),
          flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path, help="MiFTP desktop executable")
    parser.add_argument("--pending", type=int, default=544, help="live files (1–2048, default 544)")
    parser.add_argument("--archived", type=int, default=512, help="completed rows (0–200000, default 512)")
    parser.add_argument("--runs", type=int, default=1, help="repetitions per direction (default 1)")
    parser.add_argument("--changes", action="store_true", help="expect six conflicts (requires at least 6 live files)")
    parser.add_argument("--legacy", action="store_true", help="omit the unix.mode FTP fact")
    parser.add_argument("--bounded", action="store_true", help="check listing counts per page and allow early checks for read groups lasting ≥500 ms")
    options = parser.parse_args()
    options.binary = options.binary.resolve()
    if not __debug__:
        parser.error("Run without Python optimization so correctness checks are enabled")
    if not options.binary.is_file() or not os.access(options.binary, os.X_OK):
        parser.error("--binary must be executable")
    if not (6 if options.changes else 1) <= options.pending <= 2048:
        parser.error("--pending must be 1–2048 (at least 6 with --changes)")
    if not 0 <= options.archived <= 200_000 or options.runs < 1:
        parser.error("--archived must be 0–200000 and --runs must be positive")
    logging.basicConfig(level=logging.WARNING)
    for run in range(1, options.runs + 1):
        for upload in (True, False):
            with tempfile.TemporaryDirectory() as td:
                trial(Path(td), options, upload, run)


if __name__ == "__main__":
    main()
