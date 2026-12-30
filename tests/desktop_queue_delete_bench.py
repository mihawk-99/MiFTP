#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Check deleting a selected transfer from a large restored queue on X11.

Run python3 tests/desktop_queue_delete_bench.py ./before ./after ./after ./before
--files 1000000. Uses desktop_queue_bench's private Xvfb display, dependencies
and generated version 1 journal. Allow 600 MB of scratch space in TMPDIR.

The first timing ends on a changed count or filename. The second requires a
visible row. The third also waits for a fresh Down and Ctrl+C to identify the
next file. The last includes process shutdown and the first conversion to
paged storage. All timers exclude checking every persisted file and hash.
"""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter as now, sleep

from desktop_queue_bench import QueueWindow, desktop, ms, NAMES, COUNT, ARROWS, fixture
from scale_test import check_pages, history_entries


def exercise(binary, root, count):
    folder = root / "files"
    window = QueueWindow()
    desktop.BINARY = binary.resolve()
    try:
        window.initialize(folder)
        queue = Path(window.env["XDG_CONFIG_HOME"]) / "miftp" / "queue.json"
        window.click(910, 708)
        window.move()
        sleep(.15)
        original, icons = window.pixels(NAMES), window.pixels(ARROWS)
        window.keys("z")
        window.wait(lambda: window.pixels(NAMES) != original and window.pixels(ARROWS) == icons)
        window.keys("Down")
        window.details([1])
        old = window.pixels(NAMES)
        old_count = window.pixels(COUNT)
        start = now()
        window.keys("Delete")
        response = window.wait(lambda: window.pixels(COUNT) != old_count or window.pixels(NAMES) != old)
        result = window.wait(lambda: window.pixels(NAMES) != old and window.pixels(ARROWS) == icons)
        window.keys("Down")
        window.details([2])
        verified_input = now()
        peak = int(next(x.split()[1] for x in Path(f"/proc/{window.app.pid}/status").read_text().splitlines()
                        if x.startswith("VmHWM:"))) / 1024
        window.tool("key", "ctrl+q")
        window.assertEqual(window.app.wait(90), 0)
        closed = now()
        manifest = json.loads(queue.read_bytes())
        assert manifest["version"] == 2 and not manifest["rows"] and not queue.with_suffix(".json.new").exists()
        pages, size = check_pages(queue, [])
        assert pages == (count-1+511)//512
        seen = 0
        for entry in history_entries(queue, [], manifest["pages"]):
            i = seen + int(seen >= 1)
            name = f"file-{i:07d}." + ("z" if i%3 else "a")
            assert entry["local"] == "/home/"+name and entry["remote"] == "/"+name, (seen, entry)
            assert entry["host"] == "127.0.0.1" and entry["port"] == 21 and entry["user"] == "anonymous"
            assert not entry["upload"] and entry["size"] == 1024 and entry["verify"] and entry["policy"] == "resume"
            assert not entry["outcome"] and not entry.get("started", False) and not entry.get("paused", False)
            seen += 1
        assert seen == count-1
        print(json.dumps({
            "binary": str(binary.resolve()), "verified": seen, "pages": pages, "journal_bytes": size,
            "delete_reaction_ms": ms(response-start), "next_visible_ms": ms(result-start),
            "next_command_ms": ms(verified_input-start), "delete_through_exit_ms": ms(closed-start),
            "peak_rss_mib": round(peak, 1),
        }), flush=True)
    finally:
        window.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binaries", nargs="+", type=Path)
    parser.add_argument("--files", type=int, default=100000)
    args = parser.parse_args()
    if not 65536 < args.files <= 1000000:
        parser.error("Supply 65,537 to 1,000,000 rows")
    with TemporaryDirectory() as temp:
        root = Path(temp)
        (root/"files").mkdir()
        fixture(root/"queue.json", args.files)
        for binary in args.binaries:
            exercise(binary, root, args.files)
