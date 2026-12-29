#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Exercise the benchmark safeguards without ever configuring the test machine."""

import unittest
from collections import Counter
from unittest.mock import patch

import performance_test as bench


class IsolatedLink(unittest.TestCase):
    def test_large_folder_preparation_is_bounded_progress(self):
        stats = dict(finished=0, commands=Counter())
        before = bench.scaled_progress(stats, 5000)
        stats["commands"].update({"USER": 3, "PASS": 3, "NOOP": 200})
        self.assertEqual(bench.scaled_progress(stats, 5000), before)
        stats["commands"].update({"MKD": 5001, "MLSD": 5001, "LIST": 5001})
        prepared = bench.scaled_progress(stats, 5000)
        self.assertNotEqual(prepared, before)
        stats["commands"].update({"MKD": 10, "LIST": 15})
        self.assertEqual(bench.scaled_progress(stats, 5000), prepared)
        stats["finished"] += 1
        self.assertNotEqual(bench.scaled_progress(stats, 5000), prepared)

    def test_never_configures_the_parent_or_a_connected_interface(self):
        cases = [
            ([(1, "lo"), (2, "eth0")], True, "child", 0),
            ([(1, "lo")], False, "child", 0),
            ([(1, "lo")], True, "parent", 0),
            ([(1, "lo")], True, "child", 1000),
        ]
        for interfaces, marker, namespace, uid in cases:
            with self.subTest(interfaces=interfaces, marker=marker, namespace=namespace, uid=uid), \
                    patch.object(bench.socket, "if_nameindex", return_value=interfaces), \
                    patch.object(bench.Path, "is_file", return_value=marker), \
                    patch.object(bench.os, "readlink", return_value=namespace), \
                    patch.object(bench.os, "getuid", return_value=uid), \
                    patch.object(bench.os, "execvp") as run, patch.object(bench.subprocess, "run") as setup:
                with self.assertRaises(RuntimeError):
                    bench.shape_link("wan", "parent", ["fixture"])
                setup.assert_not_called()
                run.assert_not_called()

    def test_profiles_are_add_only_and_drop_permissions(self):
        for name, delay, rate in [("lan", "500us", "1000mbit"), ("wan", "20000us", "100mbit"),
                                  ("longhaul", "50000us", "1000mbit"), ("routed", "50000us", "1000mbit")]:
            with self.subTest(link=name), patch.object(bench, "private_loopback"), \
                    patch.object(bench.os, "getuid", return_value=0), \
                    patch.object(bench.os, "readlink", return_value="child"), \
                    patch.object(bench.shutil, "which", side_effect=lambda tool, **kw: "/usr/bin/" + tool), \
                    patch.object(bench.os, "execvp") as run, patch.object(bench.subprocess, "run") as setup:
                bench.shape_link(name, "parent", ["fixture"])
                self.assertEqual(setup.call_count, 2 if name == "routed" else 1)
                if name == "routed":
                    setup.assert_any_call(["/usr/bin/ip", "link", "set", "dev", "lo", "mtu", "1500"], check=True)
                setup.assert_called_with(["/usr/bin/tc", "qdisc", "add", "dev", "lo", "root",
                                          "netem", "delay", delay, "rate", rate, "limit",
                                          "20000" if name == "routed" else "4096"], check=True)
                args = run.call_args.args[1]
                self.assertIn("--unshare-user", args)
                self.assertEqual(args[args.index("--uid") + 1], "1000")
                self.assertEqual(args[-7:], ["setpriv", "--bounding-set=-all", "--inh-caps=-all",
                                             "--ambient-caps=-all", "--no-new-privs", "--", "fixture"])

    def test_refuses_to_measure_privileged_clients(self):
        with patch.object(bench, "private_loopback"), patch.object(bench.os, "getuid", return_value=1000), \
                patch.object(bench.socket, "socket") as sock:
            for attr in ("CapEff", "CapPrm", "CapInh", "CapBnd", "CapAmb"):
                with self.subTest(attr=attr), patch.object(bench.Path, "read_text", return_value=f"{attr}: 1000"):
                    with self.assertRaisesRegex(RuntimeError, "capabilities"):
                        bench.calibrate_link("lan")
            sock.assert_not_called()

    def test_rotate_in_separate_namespaces_for_large_uploads(self):
        opts = dict(case=["wide"], direction=["upload"], verify=False, wide=(100000, 1024, 0, 0),
                    wide_folders=5000, clients=["FileZilla", "MiFTP"], runs=2)
        groups = list(bench.batches(opts))
        self.assertEqual([len(g) for g in groups], [1, 1, 1, 1])
        self.assertEqual([g[0][2] for g in groups], ["FileZilla", "MiFTP", "MiFTP", "FileZilla"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
