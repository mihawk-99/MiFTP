#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the real desktop queue on a large tree, including history on disk.

Use a loopback-only build of ftpsrv-posix.elf as in e2e_test.py. All user
settings, files, transfer history and server paths use the temporary tree.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from e2e_test import FTPSRV_BIN, MIFTP_BIN, free_port, wait_port


def stop(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
            raise


def name(i, flat):
    if flat:
        return f"{i:07d}.txt"
    return f"{i // 500:04d}/{i:07d}.txt"


def content(i):
    return f"MiFTP small-file test {i}\n".encode()


def check_tree(tree, count, flat):
    assert sum(1 for p in tree.rglob("*") if p.is_file()) == count
    for i in range(count):
        assert (tree / name(i, flat)).read_bytes() == content(i)


def read_queue(path, children=False):
    def part(key):
        data = (path.with_suffix(".json.parts") / key).read_bytes()
        assert hashlib.sha256(data).hexdigest() == key
        return json.loads(data)

    manifest = json.loads(path.read_text())
    rows = manifest["rows"]
    for key in manifest.get("pages", []):
        rows.extend(part(key))
    if children:
        for row in rows:
            for key in row.get("parts", []):
                row["children"].extend(part(key))
    return rows


def run(root, port, count, workers, flat):
    config = root / "config/miftp"
    config.mkdir(parents=True)
    journal = config / "queue.json"
    env = dict(os.environ, HOME=str(root), XDG_CONFIG_HOME=str(root / "config"),
               XDG_CACHE_HOME=str(root / "cache"), XDG_DATA_HOME=str(root / "data"),
               SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software",
               MIFTP_REDUCED_MOTION="1", DBUS_SESSION_BUS_ADDRESS="disabled:")
    source, remote, dest = root / "local", root / "server", root / "download"
    for directory in source, remote, dest:
        directory.mkdir()
    print(f"Generating {count:,} files for {workers} simultaneous transfers")
    for i in range(count):
        p = source / "tree" / name(i, flat)
        if i == 0 or (i % 500 == 0 and not flat):
            p.parent.mkdir(parents=True)
        p.write_bytes(content(i))

    for upload in (True, False):
        direction = "upload" if upload else "download"
        target = (remote if upload else dest) / "tree"
        row = dict(host="127.0.0.1", port=port, user="anonymous", protocol="ftp",
                   upload=upload, local=str((source if upload else dest) / "tree"),
                   remote=str(remote / "tree"), size=0, priority=2, paused=False,
                   started=False, outcome=0, policy="overwrite")
        expected = count if flat else 1
        if flat:
            target.mkdir()
            items = [dict(row, local=row["local"] + "/" + name(i, True),
                          remote=row["remote"] + "/" + name(i, True), size=len(content(i)))
                     for i in range(count)]
        else:
            items = [row]
        journal.write_text(json.dumps(dict(version=1, paused=False, rows=items)))
        del items
        start = time.monotonic()
        verbose = os.environ.get("MIFTP_TEST_TRACE") == "1"
        trace = root / "protocol.log"
        with trace.open("w") as log:
            child = subprocess.Popen([MIFTP_BIN, "-H", "127.0.0.1", "-P", str(port),
                                      "-j", str(workers), *(["-v"] if verbose else []),
                                      "--no-turbo", "gui", remote], env=env, stderr=log)
        peak = 0
        modified = None
        report = start + 15
        try:
            while time.monotonic() - start < 600:
                assert child.poll() is None, (direction, child.returncode)
                for line in Path(f"/proc/{child.pid}/status").read_text().splitlines():
                    if line.startswith("VmHWM:"):
                        peak = max(peak, int(line.split()[1]))
                stamp = journal.stat().st_mtime_ns
                if stamp != modified:
                    modified = stamp
                    try:
                        rows = read_queue(journal)
                    except FileNotFoundError:
                        # A newer manifest superseded this one during the read.
                        modified = None
                        continue
                    if len(rows) == expected and all(r['outcome'] for r in rows):
                        elapsed = time.monotonic() - start
                        break
                if time.monotonic() >= report:
                    print(f"{direction} in progress, {int(report - start)} s, peak RSS {peak / 1024:.1f} MiB")
                    report += 15
                time.sleep(.05)
            else:
                raise AssertionError(f"Timeout in desktop {direction}")
        finally:
            stop(child)
        rows = read_queue(journal, children=True)
        assert len(rows) == expected, len(rows)
        children = rows if flat else rows[0]["children"]
        key = "remote" if flat else "name"
        failures = [(c[key], c.get("reason") or c.get("error")) for c in children if c["outcome"] != 1]
        if failures and verbose:
            with trace.open() as log:
                print([line.strip() for line in log if "Transfer failed:" in line][:5])
        assert rows[0]["outcome"] == 1 and not failures, (
            rows[0].get("incomplete_scan"), len(children), len(failures), failures[:5])
        assert len({c[key] for c in children}) == len(children) == count
        check_tree(target, count, flat)
        print(f"PASS {direction} {count:,} files, {elapsed:.2f} s including startup and history,"
              f" {count / elapsed:,.0f} files/s, peak RSS {peak / 1024:.1f} MiB")


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--files", type=int, default=5000)
    args.add_argument("--workers", type=int, default=16)
    args.add_argument("--flat", action="store_true", help="One queue row for every selected file")
    options = args.parse_args()
    assert 1 <= options.files <= 1000000 and 1 <= options.workers <= 128
    with tempfile.TemporaryDirectory(prefix="miftp-scale-") as folder:
        port = free_port()
        server = subprocess.Popen([FTPSRV_BIN, "-p", str(port)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            wait_port(port)
            run(Path(folder), port, options.files, options.workers, options.flat)
        finally:
            stop(server)
