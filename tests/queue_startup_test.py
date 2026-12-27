#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Measure desktop startup with synthetic paged history. No server or transfers."""

import argparse
import os
from pathlib import Path
import select
import subprocess
import tempfile
import time

from scale_test import stop, write_paged_queue


def write_history(root, count):
    rows = (
        dict(local=f"/local/data/{i:07}.txt", remote=f"/archive/files/{i:07}.txt",
             port=21, protocol="ftp", host="127.0.0.1", user="anonymous", upload=True,
             size=25, outcome=1, priority=2, paused=False, started=True,
             origin=dict(dir=False, size_known=True, modified=1_700_000_000_000_000_000),
             policy="overwrite", encoding="UTF-8", children=[], remaining_dirs=[], parts=[],
             scanned=False, preserve_time=True, verify=False)
        for i in range(count)
    )
    pages, total_bytes = write_paged_queue(root / "config/miftp/queue.json", rows)
    print(f"Synthetic history of {count:,} completed files in {pages:,} pages")
    return total_bytes


def measure(root, binary, library, history_bytes):
    env = dict(os.environ, HOME=str(root), XDG_CONFIG_HOME=str(root / "config"),
               XDG_CACHE_HOME=str(root / "cache"), XDG_DATA_HOME=str(root / "data"),
               XDG_RUNTIME_DIR=str(root), DBUS_SESSION_BUS_ADDRESS="disabled:",
               SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software",
               MIFTP_REDUCED_MOTION="1", LD_PRELOAD=str(library))
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, "rb") as samples:
        with os.fdopen(write_fd, "wb"):
            env["MIFTP_SCALE_FD"] = str(write_fd)
            start = time.monotonic_ns()
            child = subprocess.Popen([binary.resolve(), "gui"], env=env, pass_fds=[write_fd], cwd=root)
        try:
            assert select.select([read_fd], [], [], 120)[0], "No first frame"
            label, stamp = samples.readline().split()
            assert label == b"first"
            elapsed = (int(stamp) - start) / 1e6
            proc = Path("/proc") / str(child.pid)
            status = (proc / "status").read_text().splitlines()
            peak = int(next(line.split()[1] for line in status if line.startswith("VmHWM:"))) / 1024
            io = dict(line.split(": ") for line in (proc / "io").read_text().splitlines())
            assert int(io["rchar"]) >= history_bytes, "Client read less than the saved history"
            print(f"{binary.name} first frame {elapsed:.1f} ms, peak RSS {peak:.1f} MiB, "
                  f"read calls {io['syscr']}, write calls {io['syscw']}, bytes written {io['write_bytes']}")
        finally:
            stop(child)
    assert not (root / "config/miftp/queue.json.new").exists()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binaries", type=Path, nargs="+", help="Client executables in the order to test")
    parser.add_argument("--files", type=int, default=100_000)
    parser.add_argument("--scratch", type=Path, help="Parent of the temporary history directory")
    args = parser.parse_args()
    assert 1 <= args.files <= 1_000_000
    with tempfile.TemporaryDirectory(prefix="miftp-history-", dir=args.scratch) as temp:
        root = Path(temp).resolve()
        library = root / "probe.so"
        probe = Path(__file__).with_name("scale_ui.c")
        subprocess.run(["cc", "-O2", "-fPIC", "-shared", probe, "-o", library, "-ldl", "-lSDL3"], check=True)
        history_bytes = write_history(root, args.files)
        for binary in args.binaries:
            measure(root, binary, library, history_bytes)
