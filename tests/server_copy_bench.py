#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Measure a desktop relay between two isolated servers with a delayed SFTP leg."""

import argparse
import json
import os
from pathlib import Path
import statistics
import time

import accessibility_test
from server_copy_test import ServerCopies


def trial(binary, opts, upload):
    accessibility_test.BINARY = binary.resolve(strict=True)
    app = ServerCopies("test_sftp_destination" if upload else "test_sftp_source")
    try:
        app.setUp()
        app.first_tab_sftp(opts.rtt, dict(verify=opts.verify, upload_kib=opts.limit, download_kib=opts.limit))
        source, target = (app.dst, app.src) if upload else (app.src, app.dst)
        name = "relay.bin"
        data = os.urandom(opts.size)
        original = source / name
        original.write_bytes(data)
        original.chmod(0o600)
        os.utime(original, (1700000000, 1700000000))
        app.select(reverse=upload)
        dest = target / name
        begin = time.monotonic()
        app.tool("key", "Return")
        while not dest.is_file():
            now = time.monotonic()
            previous = app.packets[-1][1] if app.packets else begin
            if now - begin > opts.timeout or now - previous > 15 or app.app.poll() is not None:
                app.capture("server-benchmark-timeout")
                raise AssertionError(f"No result after {len(app.packets)} packets. "
                                     f"FTP {app.writes[-10:]}, SFTP {app.reads[-10:]}")
            time.sleep(.005)
        elapsed = time.monotonic() - begin
        assert list(target.iterdir()) == [dest] and not dest.is_symlink()
        assert original.read_bytes() == dest.read_bytes() == data
        assert dest.stat().st_mode & 0o777 == 0o600
        assert int(dest.stat().st_mtime) == int(original.stat().st_mtime)
        packets = [event for event in app.packets if event[0] == ("write" if upload else "read")]
        assert packets and sum(event[3] for event in packets) == len(data), len(packets)
        if opts.verify and upload:
            assert sum(event[3] for event in app.packets if event[0] == "read") >= len(data)
        if opts.limit:
            assert elapsed >= len(data) / (opts.limit * 1024) * .95
        print(json.dumps(dict(binary=binary.name, direction="to-sftp" if upload else "from-sftp", rtt=opts.rtt,
                              size=opts.size, verify=opts.verify, limit=opts.limit, packets=len(packets),
                              active=round(packets[-1][1] - packets[0][1], 6), seconds=round(elapsed, 6))), flush=True)
        time.sleep(.25 + .005 * opts.rtt)
        app.finish()
        return elapsed
    finally:
        if not app.doCleanups():
            raise AssertionError("Relay cleanup failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binaries", nargs="+", type=Path)
    parser.add_argument("--direction", choices=("to-sftp", "from-sftp"))
    parser.add_argument("--rtt", type=float, default=80, help="Added round-trip delay in milliseconds on SFTP")
    parser.add_argument("--size", type=int, default=8 * 1024 * 1024 + 11)
    parser.add_argument("--limit", type=int, default=0, help="Cap each direction in KiB/s")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--verify", action="store_true")
    opts = parser.parse_args()
    if not (1 <= opts.size <= 268435456 and 0 <= opts.rtt <= 250 and opts.limit >= 0 and opts.runs > 0):
        parser.error("Expected a file up to 256 MiB, RTT up to 250 ms and a positive number of runs")
    for direction in ([opts.direction] if opts.direction else ("to-sftp", "from-sftp")):
        results = {b: [] for b in opts.binaries}
        for turn in range(opts.runs):
            start = turn % len(opts.binaries)
            for binary in opts.binaries[start:] + opts.binaries[:start]:
                results[binary].append(trial(binary, opts, direction == "to-sftp"))
        for binary, timings in results.items():
            print(json.dumps(dict(binary=binary.name, direction=direction,
                                  median=round(statistics.median(timings), 6))), flush=True)


if __name__ == "__main__":
    main()
