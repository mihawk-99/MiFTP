#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Check queue selection while a folder search is pending in the real desktop.

Run python3 tests/queue_search_test.py ./miftp on Linux with cc and SDL3
development files installed. Requires a dynamically linked SDL3/Pango client.
Uses SDL's dummy driver and a disposable offline queue. No server is needed.
"""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from scale_test import read_queue, write_paged_queue


def folder_rows(root):
    for outcome, tab in [(0, "offline"), (1, "completed")]:
        row = dict(host="127.0.0.1", port=21, protocol="ftp", user="anonymous",
                   upload=False, outcome=outcome, priority=2, paused=False, started=True)
        # The only match follows the first slice of the folder. Neither
        # search may select the adjacent control file on the same tab.
        files = [dict(name=f"受信/part-{i}.txt", size=1, outcome=outcome) for i in range(65_535)]
        files.append(dict(name="needle-É.txt", size=2, outcome=outcome))
        yield dict(row, local=str(root / tab / "tree"), remote=f"/{tab}/tree",
                   size=65_537, children=files, scanned=outcome == 0)
        yield dict(row, local=str(root / tab / "control.bin"), remote=f"/{tab}/control.bin", size=1)


def exercise(binary, root):
    probe = Path(__file__).with_name("queue_search_ui.c")
    library = root / "probe.so"
    subprocess.run(["cc", "-O2", "-fPIC", "-shared", probe, "-o", library, "-ldl", "-lSDL3"], check=True)
    (root / "probe-ready.bin").touch()
    queue = root / "config/miftp/queue.json"
    write_paged_queue(queue, folder_rows(root))
    env = dict(os.environ, HOME=str(root), XDG_CONFIG_HOME=str(root / "config"),
               XDG_CACHE_HOME=str(root / "cache"), XDG_DATA_HOME=str(root / "data"),
               XDG_STATE_HOME=str(root / "state"), XDG_RUNTIME_DIR=str(root),
               TMPDIR=str(root), DBUS_SESSION_BUS_ADDRESS="disabled:", MIFTP_ATSPI="0",
               SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software",
               MIFTP_REDUCED_MOTION="1", LD_PRELOAD=str(library))
    subprocess.run([binary.resolve(), "gui"], env=env, cwd=root, timeout=30, check=True)
    assert not queue.with_suffix(".json.new").exists()
    remaining = sorted((row["outcome"], row["remote"]) for row in read_queue(queue))
    assert remaining == [(0, "/offline/control.bin"), (1, "/completed/control.bin")], remaining
    print("Queue search retained both unrelated transfers after deleting the matching folders.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--scratch", type=Path, help="Parent of the temporary queue directory")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="miftp-search-", dir=args.scratch) as temp:
        exercise(args.binary, Path(temp).resolve())
