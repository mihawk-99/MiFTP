#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the real flat queue fixture writer without creating a million files."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import scale_test as scale


class ScaleFixture(unittest.TestCase):
    def test_interrupt_stops_as_soon_as_the_whole_transfer_finished(self):
        with tempfile.TemporaryDirectory() as root:
            journal = Path(root) / "queue.json"
            journal.write_text("{}")
            def finish(_):
                scale.write_paged_queue(journal, (dict(outcome=1) for _ in range(513)))

            with patch.object(scale.subprocess, "Popen") as launch, \
                 patch.object(scale.time, "sleep", side_effect=finish), \
                 patch.object(scale.time, "monotonic", side_effect=[0, 0, 2]):
                launch.return_value.poll.return_value = None
                with self.assertRaisesRegex(AssertionError, "completed before"):
                    scale.interrupt_transfer([], {}, journal, True, 1)
                launch.return_value.kill.assert_not_called()

    def test_slowest_frame_and_dispatch_may_be_different_samples(self):
        with tempfile.TemporaryDirectory() as root:
            samples = Path(root) / "events"
            samples.write_text("first 25000000\n"
                               "200000000 350000000 355000000\n"
                               "400000000 401000000 650000000\n"
                               "800000000 802000000 815000000\n")
            text = scale.ui_metrics(samples, 10000000)
            self.assertIn("first frame 15.0 ms", text)
            self.assertIn("dispatch p50/p95/max 2.0/150.0/150.0 ms at 0.200 s", text)
            self.assertIn("frame p50/p95/max 155.0/250.0/250.0 ms at 0.400 s", text)
            self.assertIn("2/3 frames over 100 ms", text)

    def test_single_direction_seeds_only_the_source_tree(self):
        for direction in ("upload", "download", "both"):
            with self.subTest(direction=direction), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                local, server, output = root / "local", root / "server", root / "download"
                for path in local, server, output:
                    path.mkdir()
                for flat in (False, True):
                    with self.subTest(flat=flat):
                        # In the download-only case the peer is populated
                        # without measuring a preliminary upload.
                        origin = server if direction == "download" else local
                        other = local if direction == "download" else server
                        scale.seed_tree(local, server, 513, flat, direction)
                        scale.check_tree(origin / "tree", 513, flat)
                        self.assertFalse((other / "tree").exists())
                        self.assertFalse((output / "tree").exists())
                        (origin / "tree").rename(root / f"checked-{flat}")

    def test_mixed_inline_and_paged_checkpoints(self):
        with tempfile.TemporaryDirectory() as root:
            journal = Path(root) / "queue.json"
            pending, done = dict(outcome=0), dict(outcome=1)
            self.assertTrue(scale.partial_checkpoint(journal, dict(rows=[done, pending]), True))
            self.assertFalse(scale.partial_checkpoint(journal, dict(rows=[pending]), True))
            folder = dict(outcome=0, children=[done, pending])
            self.assertTrue(scale.partial_checkpoint(journal, dict(rows=[folder]), False))
            folder["outcome"] = 1
            with self.assertRaisesRegex(AssertionError, "completed before"):
                scale.partial_checkpoint(journal, dict(rows=[folder]), False)
            # The middle page can hold pending rows even when both ends are done.
            scale.write_paged_queue(journal, [done] * 512 + [pending] + [done] * 512)
            self.assertTrue(scale.partial_checkpoint(journal, json.loads(journal.read_bytes()), True))

    def test_flat_queue_respects_manifest_size_bound(self):
        row = dict(host="127.0.0.1", port=12345, user="anonymous", protocol="ftp", upload=True,
                   local="/bench/miftp-scale-12345678/local/tree", remote="/bench/miftp-scale-12345678/server/tree",
                   size=0, priority=2, paused=False, started=False, outcome=0, policy="overwrite")
        # Scale down only the manifest byte limit. Keep normal row lengths
        # and page boundaries, including a short final page.
        with tempfile.TemporaryDirectory() as root, patch.object(scale, "MANIFEST_LIMIT", 256 * 1024):
            for count, version in ((100, 1), (1027, 2)):
                journal = Path(root) / f"queue-{count}.json"
                scale.write_fixture(journal, row, count, True)
                assert journal.stat().st_size <= scale.MANIFEST_LIMIT
                assert json.loads(journal.read_bytes())["version"] == version
                rows = scale.read_queue(journal)
                assert len(rows) == count
                for i, item in enumerate(rows):
                    assert item["local"] == row["local"] + "/" + scale.name(i, True)
                    assert item["remote"] == row["remote"] + "/" + scale.name(i, True)
                    assert item["size"] == len(scale.content(i))
                pages, _ = scale.check_pages(journal, rows)
                assert pages == (0 if version == 1 else 3)


if __name__ == "__main__":
    unittest.main()
