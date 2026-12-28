#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Time independent desktop transfers, including startup and the final saved history."""

import argparse
from collections import Counter
import json
import logging
import os
from pathlib import Path
import statistics
import subprocess
import tempfile
import threading
import time
import warnings

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.servers import FTPServer, ThreadedFTPServer

from restart_test import BINARY, stop
from scale_test import page, write_paged_queue


def run(root, binary, workers, count, delay, upload, require_full, known_files=False):
    queue = root / "config/miftp/queue.json"
    remote = root / "remote"
    queue.parent.mkdir(parents=True)
    remote.mkdir()
    arrivals = []
    commands = Counter()
    active = peak = 0
    lock = threading.Lock()
    filled = threading.Event()
    command = "STOR" if upload else "RETR"

    class Handler(FTPHandler):
        authorizer = DummyAuthorizer()

        def ftp_CWD(self, path):
            with lock:
                return super().ftp_CWD(path)

        def pre_process_command(self, line, cmd, arg):
            nonlocal active, peak
            if known_files:
                commands[cmd] += 1
            if cmd == command:
                with lock:
                    arrivals.append(time.monotonic())
                    active += 1
                    peak = max(peak, active)
                    if active == workers:
                        filled.set()
                try:
                    # In a correctness run, hold the first wave until all
                    # slots have arrived. Never time that run as a benchmark.
                    if require_full and not filled.wait(8):
                        return self.respond("451 Not all transfer slots reached the server")
                    if delay:
                        time.sleep(delay)
                finally:
                    with lock:
                        active -= 1
            return super().pre_process_command(line, cmd, arg)

    if count > 14000:
        Handler.passive_ports = range(20000, 20256)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        Handler.authorizer.add_anonymous(str(remote), perm="elradfmwMT")
    server_class = ThreadedFTPServer if require_full or delay else FTPServer
    server = server_class(("127.0.0.1", 0), Handler, ioloop=IOLoop())
    port = server.socket.getsockname()[1]
    thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
    thread.start()
    try:
        expected, rows = {}, []
        for i in range(count):
            name = f"file-{i:03}"
            data = i.to_bytes(4, "little") * 512
            # Different local parents and unknown source types keep the
            # default rows independent. The file-only case can share work.
            local = root / "local" / f"group-{i:03}" / name
            local.parent.mkdir(parents=True)
            source, target = (local, remote / name) if upload else (remote / name, local)
            source.write_bytes(data)
            expected[target] = data
            rows.append(dict(host="127.0.0.1", port=port, user="anonymous", protocol="ftp",
                             local=str(local), remote="/" + name, upload=upload, size=len(data), priority=2,
                             paused=False, started=True, outcome=0, verify=False, policy="resume"))
            if known_files:
                stamp = (1600000000 + i) * 10**9
                os.utime(source, ns=(stamp, stamp))
                rows[-1]["origin"] = dict(dir=False, modified=stamp)
        if count > 512:
            write_paged_queue(queue, rows)
        else:
            queue.write_text(json.dumps(dict(version=1, rows=rows)))
        env = dict(os.environ, HOME=str(root), XDG_CONFIG_HOME=str(root / "config"),
                   XDG_CACHE_HOME=str(root / "cache"), XDG_DATA_HOME=str(root / "data"),
                   SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software",
                   MIFTP_REDUCED_MOTION="1", DBUS_SESSION_BUS_ADDRESS="disabled:")
        start = time.monotonic()
        child = subprocess.Popen([binary, "-H", "127.0.0.1", "-P", str(port),
                                  "-j", str(workers), "--no-turbo", "gui", "/"], env=env)
        try:
            deadline = start + 30 + (count + workers - 1) // workers * (delay + .1)
            previous = None
            while True:
                assert child.poll() is None, f"Desktop exited early with {child.returncode}"
                # Finished rows can move to a content-addressed page even
                # when the starting manifest fit inline. Check page digests
                # once per snapshot. Avoid repeatedly reading a large
                # history while uploads are still reaching the server.
                if count > 512 and len(arrivals) < count:
                    last = arrivals[-1] if arrivals else start
                    if time.monotonic() < min(deadline, last + 20):
                        time.sleep(.03)
                        continue
                snapshot = queue.read_bytes()
                if snapshot != previous:
                    manifest = json.loads(snapshot)
                    saved = manifest["rows"]
                    try:
                        for key in manifest.get("pages", []):
                            saved.extend(page(queue, key))
                    except FileNotFoundError:
                        # A concurrent save can retire the old pages.
                        if queue.read_bytes() == snapshot:
                            raise
                    else:
                        if len(saved) == count and all(row["outcome"] for row in saved):
                            end = time.monotonic()
                            break
                        previous = snapshot
                assert time.monotonic() < deadline, f"Queue did not finish, peak {peak}/{workers}"
                time.sleep(.003)
            errors = [(r["remote"], r.get("reason", "")) for r in saved if r["outcome"] != 1]
            assert not errors, (peak, len(arrivals), errors[:2])
            assert sorted((r["local"], r["remote"]) for r in saved) == sorted((r["local"], r["remote"]) for r in rows)
            if known_files:
                assert set(remote.iterdir()) == set(expected)
                for r in rows:
                    dst = remote / r["remote"].lstrip("/")
                    assert not dst.is_symlink() and dst.stat().st_mtime_ns == r["origin"]["modified"]
            assert len(arrivals) == count, (len(arrivals), count)
            assert peak <= workers and (not require_full or peak == workers), (peak, workers)
            for target, data in expected.items():
                assert target.read_bytes() == data, target
            assert not list(root.rglob("*.part"))
            if known_files:
                print(f"{binary} {count} files, {commands['USER']} logins, "
                      f"{commands['MLSD'] + commands['LIST']} listings, {end-start:.4f} s")
            return peak, (arrivals[workers - 1] - arrivals[0]) * 1000, (end - start) * 1000
        finally:
            stop(child)
    finally:
        filled.set()
        server.close_all()
        thread.join(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binaries", type=Path, nargs="*", default=[BINARY])
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--files", type=int, default=12)
    parser.add_argument("--delay-ms", type=int, default=0, help="Delay each STOR or RETR request")
    parser.add_argument("--require-full", action="store_true", help="Hold requests until the worker limit is reached")
    parser.add_argument("--known-files", action="store_true",
                        help="Restore files from distinct local folders into one FTP directory (upload only)")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--direction", choices=("upload", "download", "both"), default="both")
    args = parser.parse_args()
    if args.known_files and (args.direction != "upload" or args.require_full or args.delay_ms):
        parser.error("--known-files needs --direction upload without --require-full or --delay-ms")
    limit = 100000 if args.known_files else 512
    if not (1 <= args.workers <= 128 and args.workers <= args.files <= limit and args.runs >= 1 and 0 <= args.delay_ms <= 5000):
        parser.error(f"Use 1–128 workers, at least as many files (up to {limit}), a positive run count and a 0–5000 ms delay")
    logging.disable(logging.CRITICAL)
    for direction in ("download", "upload"):
        if args.direction not in ("both", direction):
            continue
        results = {b.resolve(): [] for b in args.binaries}
        for n in range(args.runs):
            for binary in (reversed(results) if n % 2 else results):
                with tempfile.TemporaryDirectory(prefix="miftp-dispatch-") as folder:
                    sample = run(Path(folder), binary, args.workers, args.files, args.delay_ms / 1000,
                                 direction == "upload", args.require_full, args.known_files)
                    results[binary].append(sample)
        for binary, runs in results.items():
            peaks, fill, total = zip(*runs)
            note = f"all {args.workers} workers reached" if args.require_full else (
                f"median first {args.workers} requests {statistics.median(fill):.1f} ms, "
                f"median through saved history {statistics.median(total):.1f} ms")
            overlap = f"peak concurrent requests {peaks}, " if args.delay_ms or args.require_full else ""
            print(f"PASS {binary} {direction} {args.files} files, {overlap}{note}")


if __name__ == "__main__":
    main()
