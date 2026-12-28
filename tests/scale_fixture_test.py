#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the real flat queue fixture writer without creating a million files."""

import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import scale_test as scale


def saved_file(i):
    leaf = scale.name(i, True)
    return dict(host="127.0.0.1", port=12345, user="anonymous", protocol="ftp", upload=True,
                local="/source/" + leaf, remote="/target/" + leaf, size=len(scale.content(i)),
                priority=2, paused=False, started=True, outcome=1)


def add_page(journal, rows):
    data = json.dumps(rows).encode()
    key = hashlib.sha256(data).hexdigest()
    folder = journal.with_suffix(".json.parts")
    folder.mkdir(exist_ok=True)
    (folder / key).write_bytes(data)
    return key


class ScaleFixture(unittest.TestCase):
    def test_history_rejects_unrestorable_manifests_and_pages(self):
        # Keep the hashes, file identities and counts correct in each fixture.
        for version, inline, sizes in ((1, 0, [1]), (2, 1, []), (2, 1, [1]),
                                       (2, 0, [1, 0]), (2, 0, [513])):
            with self.subTest(version=version, inline=inline, sizes=sizes), tempfile.TemporaryDirectory() as root:
                journal = Path(root) / "queue.json"
                count = inline + sum(sizes)
                files = iter(saved_file(i) for i in range(count))
                rows = [next(files) for _ in range(inline)]
                keys = [add_page(journal, [next(files) for _ in range(n)]) for n in sizes]
                journal.write_text(json.dumps(dict(version=version, rows=rows, pages=keys)))
                with self.assertRaises(AssertionError):
                    scale.check_history(journal, count, True)

    def test_history_checks_both_endpoints_and_size(self):
        fixture = dict(saved_file(0), local="/source", remote="/target")
        with tempfile.TemporaryDirectory() as root:
            journal = Path(root) / "queue.json"
            for key, wrong in (("local", "/wrong/0000000.txt"), ("remote", "/wrong/0000000.txt"),
                               ("size", 0), ("upload", False), ("port", 23)):
                with self.subTest(key=key), self.assertRaises(AssertionError):
                    bad = dict(saved_file(0), outcome=2)
                    bad[key] = wrong
                    journal.write_text(json.dumps(dict(version=1, rows=[bad])))
                    scale.check_history(journal, 1, True, recovery=True, fixture=fixture)
            scale.write_paged_queue(journal, (saved_file(i) for i in reversed(range(1025))))
            with patch.object(scale, "read_queue", side_effect=AssertionError("materialized the full history")):
                self.assertEqual(scale.check_history(journal, 1025, True, fixture=fixture)[0], 3)

    def test_folder_history_checks_every_child_and_rejects_mixed_storage(self):
        fixture = dict(saved_file(0), local="/source", remote="/target")
        with tempfile.TemporaryDirectory() as root:
            journal = Path(root) / "queue.json"
            file = dict(name=scale.name(0, False), size=len(scale.content(0)), outcome=1)
            folder = dict(fixture, parts=[add_page(journal, [file])], children=[])
            journal.write_text(json.dumps(dict(version=2, rows=[folder])))
            self.assertEqual(scale.check_history(journal, 1, False, fixture=fixture)[0], 1)
            with self.assertRaises(AssertionError):
                scale.check_history(journal, 1, False, fixture=dict(fixture, remote="/wrong"))
            folder["children"].append(dict(file, outcome=4))
            journal.write_text(json.dumps(dict(version=2, rows=[folder])))
            with self.assertRaises(AssertionError):
                scale.check_history(journal, 1, False)

    def test_interrupt_stops_as_soon_as_the_whole_transfer_finished(self):
        with tempfile.TemporaryDirectory() as root:
            journal = Path(root) / "queue.json"
            journal.write_text("{}")
            # The mocked sleep can leave both writes on the same filesystem tick.
            os.utime(journal, (1, 1))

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

    def test_interruption_requires_success_and_work_left(self):
        done, pending = dict(outcome=1), dict(outcome=0)
        with tempfile.TemporaryDirectory() as root:
            journal = Path(root) / "queue.json"
            for other in (dict(outcome=2), dict(outcome=4)):
                with self.subTest(outcome=other["outcome"]):
                    self.assertFalse(scale.partial_checkpoint(journal, dict(rows=[pending, other]), True))
                    folder = dict(outcome=0, children=[pending, other])
                    self.assertFalse(scale.partial_checkpoint(journal, dict(rows=[folder]), False))
                    with self.assertRaisesRegex(AssertionError, "completed before"):
                        scale.partial_checkpoint(journal, dict(rows=[other]), True)
            folder = dict(outcome=0, children=[done])
            self.assertFalse(scale.partial_checkpoint(journal, dict(rows=[folder]), False))
            folder["remaining_dirs"] = ["later"]
            self.assertTrue(scale.partial_checkpoint(journal, dict(rows=[folder]), False))
            keys = [add_page(journal, [done] * 512), add_page(journal, [pending]), add_page(journal, [done])]
            folder = dict(outcome=0, parts=keys)
            self.assertTrue(scale.partial_checkpoint(journal, dict(rows=[folder]), False))
            keys.pop(1)
            self.assertFalse(scale.partial_checkpoint(journal, dict(rows=[folder]), False))

    def test_paged_folder_header_at_interruption(self):
        # A header with 512 inline children occupies a top-level page itself.
        with tempfile.TemporaryDirectory() as root:
            journal = Path(root) / "queue.json"
            children = [dict(outcome=1)] * 511 + [dict(outcome=0)]
            folder = dict(outcome=0, children=children)
            scale.write_paged_queue(journal, [folder])
            self.assertTrue(scale.partial_checkpoint(journal, json.loads(journal.read_bytes()), False))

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
