#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Rotate one-file builds and measure warm-cache process launch through exit."""
import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import tempfile
import time


def benchmark(clients, count, option):
    if count < 1:
        raise ValueError("At least one measured run is required")
    samples = {exe: [] for exe in clients}
    expected = None
    with tempfile.TemporaryDirectory(prefix="miftp-launch-") as temp:
        root = Path(temp)
        scratch = root / "scratch"
        scratch.mkdir()
        env = dict(os.environ, TMPDIR=str(scratch), TMP=str(scratch), TEMP=str(scratch),
                   HOME=temp, XDG_CONFIG_HOME=temp, XDG_CACHE_HOME=temp, XDG_DATA_HOME=temp)
        for i in range(-1, count):
            rotate = max(i, 0) % len(clients)
            for exe in clients[rotate:] + clients[:rotate]:
                start = time.perf_counter_ns()
                data = subprocess.check_output([exe, option], cwd=root, env=env, timeout=45)
                elapsed = (time.perf_counter_ns() - start) / 1e6
                if expected is None:
                    if not data.startswith(b"MiFTP v"):
                        raise ValueError("Expected MiFTP version banner")
                    expected = data
                if data != expected or any(scratch.iterdir()):
                    raise ValueError(f"Unexpected output or incomplete cleanup from {exe}")
                if i >= 0:
                    samples[exe].append(round(elapsed, 3))
        for exe, values in samples.items():
            print(json.dumps(dict(client=exe.name, option=option, samples_ms=values, bytes=exe.stat().st_size,
                                  median_ms=round(statistics.median(values), 3),
                                  p95_ms=sorted(values)[(95*count-1)//100])))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("client", type=Path, nargs="+")
    parser.add_argument("--runs", type=int, default=21)
    parser.add_argument("--option", choices=["version", "help"], default="version")
    args = parser.parse_args()
    benchmark([p.resolve(strict=True) for p in args.client], args.runs, "--" + args.option)
