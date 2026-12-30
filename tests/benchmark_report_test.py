#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Test reporting offline with generated benchmark logs."""

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import benchmark_report as report


class BenchmarkReport(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "measurements.jsonl"
        self.names = ("old", "new")
        self.rows = [dict(client=client, direction="upload", files=2, size=1024, workers=8,
                          link="routed", cc="bbr", fixed_tcp="bbr", wine=False, server="pyftpdlib",
                          run=i, planned_runs=3, elapsed_s=seconds, verified=2, mtime=2)
                     for i, pair in enumerate(((10, 6), (20, 22), (30, 15)), 1)
                     for client, seconds in zip(self.names, pair)]

    def results(self, rows=None, runs=None):
        if rows is None:
            rows = self.rows
        self.path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        return report.compare(self.path, self.names, runs)

    def test_pair_by_round_and_measure_percent_inside_each_pair(self):
        result, = self.results(self.rows[::2] + self.rows[1::2][::-1])
        self.assertEqual(result["paired"], dict(n=3, faster=2, slower=1, tied=0,
                                                median_saved_s=4, median_saved_pct=40))
        self.assertEqual(result["times"]["new"]["verified"], dict(n=3, median_s=15))

    def test_out_of_band_round_stays_visible_but_cannot_earn_a_win(self):
        rows = [dict(row, target_rtt_ms=200, measured_rtt_ms=204.131) for row in self.rows]
        result, = self.results(rows)
        self.assertIn("paired", result)
        rows[-1]["measured_rtt_ms"] = 227.825
        result, = self.results(rows)
        self.assertNotIn("paired", result)
        self.assertEqual(result["times"]["new"]["verified"]["n"], 3)
        self.assertEqual(result["measured_rtt_ms"], dict(minimum=204.131, maximum=227.825))
        for wrong in (None, False, -1, float("nan"), float("inf"), "203"):
            with self.subTest(wrong=wrong):
                rows[-1]["measured_rtt_ms"] = wrong
                result, = self.results(rows)
                self.assertNotIn("paired", result)

    def test_failed_partial_and_missing_dates_never_earn_a_win(self):
        for change in (dict(failed=1), dict(elapsed_s=0), dict(elapsed_s=float("nan")),
                       dict(verified=None), dict(verified=1), dict(mtime=0), dict(mtime=1),
                       dict(mtime=None), dict(verified=True)):
            with self.subTest(change=change):
                result, = self.results([*self.rows[:-1], dict(self.rows[-1], **change)])
                self.assertNotIn("paired", result)
                self.assertTrue(result["issues"])
                self.assertEqual(result["times"]["new"]["verified"]["n"], 2)

    def test_never_drop_a_failed_row_without_calibration(self):
        failed = dict(self.rows[-1], failed=2)
        for key in ("fixed_tcp", "elapsed_s", "verified", "mtime"):
            del failed[key]
        result, = self.results([*self.rows[:-1], failed])
        self.assertNotIn("paired", result)
        self.assertEqual(result["counts"]["new"]["failed"], 1)

    def test_reject_duplicate_gaps_and_truncated_last_round(self):
        for rows in (self.rows[:-1], self.rows[:-2], self.rows[2:], self.rows + self.rows[:1],
                     self.rows[1::2], [dict(r, run=None) for r in self.rows]):
            with self.subTest(count=len(rows)):
                result, = self.results(rows)
                self.assertNotIn("paired", result)
        result, = self.results(runs=2)
        self.assertNotIn("paired", result)

    def test_legacy_log_needs_expected_rounds_and_explicit_checks(self):
        for item in self.rows:
            del item["planned_runs"]
        self.assertNotIn("paired", self.results()[0])
        self.assertIn("paired", self.results(runs=3)[0])
        for item in self.rows:
            del item["verified"]
        self.assertNotIn("paired", self.results(runs=3)[0])

    def test_platform_profile_and_workload_boundaries(self):
        for change in (dict(wine=True), dict(workers=2), dict(files=1, size=2048),
                       dict(direction="download"), dict(server="busybox"), dict(link="ethernet"),
                       dict(cc="cubic", fixed_tcp="cubic"), dict(batch_folders=True), dict(populated=True),
                       dict(fixed_tcp="cubic"), dict(mtu=1500), dict(downlink_mbps=55)):
            with self.subTest(change=change):
                rows = [dict(r, **change) if r["client"] == "new" else r for r in self.rows]
                self.assertTrue(all("paired" not in result for result in self.results(rows)))

    def test_desktop_and_command_clocks_are_independent(self):
        gui = [dict(row, case="large-file", bytes=2048, ready_s=2, seconds=1, action_s=1.5)
               for row in self.rows]
        for row in gui:
            del row["elapsed_s"], row["size"]
        cli = [dict(row, wall_s=3) for row in gui]
        for row in cli:
            del row["ready_s"]
        reports = self.results([*self.rows, *gui, *cli])
        self.assertEqual([r["workload"]["clock"] for r in reports], ["elapsed_s", "ready_s", "wall_s"])
        self.assertEqual([r["paired"]["tied"] for r in reports], [0, 3, 3])
        gui[0]["elapsed_s"] = 1
        with self.assertRaises(ValueError):
            self.results(gui)

    def test_nearest_rank_p95_needs_twenty_observations(self):
        self.assertNotIn("p95_s", report.distribution(list(range(1, 20))))
        self.assertEqual(report.distribution(list(range(20, 0, -1)))["p95_s"], 19)

    def test_json_output_and_nonzero_on_incomplete_series(self):
        self.results(self.rows[:-1])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = report.main(["--baseline", "old", "--candidate", "new", "--json", str(self.path)])
        self.assertEqual(code, 1)
        self.assertNotIn("paired", json.loads(output.getvalue())["reports"][0])
        self.path.write_text('{"client": "new",')
        with self.assertRaisesRegex(ValueError, "measurements.jsonl:1"):
            report.compare(self.path, self.names)


if __name__ == "__main__":
    unittest.main(verbosity=2)
