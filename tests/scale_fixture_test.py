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
