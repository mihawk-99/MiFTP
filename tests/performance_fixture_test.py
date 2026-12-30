#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Exercise the benchmark safeguards without ever configuring the test machine."""

import json
import os
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import ftp_clients_test as compare
import performance_test as bench


class ClientComparison(unittest.TestCase):
    def test_rotation_includes_each_eligible_client_once_per_run(self):
        clients = ["./miftp", "curl", "aria2c", "busybox", "lftp"]
        self.assertEqual(list(compare.schedule(clients, "upload", 256, 2)), [
            (1, "./miftp"), (1, "curl"), (1, "lftp"), (2, "curl"), (2, "lftp"), (2, "./miftp")])
        self.assertEqual(list(compare.schedule(["axel", "wget"], "upload", 1, 3)), [])
        self.assertEqual(list(compare.schedule(["busybox", "tnftp"], "download", 1, 1)),
                         [(1, "busybox"), (1, "tnftp")])

    def test_client_probes_exclude_setup_and_exit(self):
        stats = dict(first=10, last=20, peak=1, inflight=0, commands={"RETR": 1}, connections={1: 10})
        samples = [(9, 500), (10, 102), (19, 104), (20, 900)]
        report = compare.timings(stats, 5, 31, samples)
        self.assertEqual(report["loaded_probes"], 2)
        self.assertEqual(report["loaded_median_ms"], 103)
        self.assertEqual(report["loaded_p95_ms"], 104)
        brief = compare.timings(stats, 5, 31, [(9, 500), (20, 900)])
        self.assertEqual(brief["loaded_probes"], 0)
        self.assertNotIn("loaded_p95_ms", brief)
        stats["inflight"] = 1
        self.assertNotIn("loaded_probes", compare.timings(stats, 5, 31, samples))

    def test_curl_feeds_a_large_manifest_on_stdin(self):
        args, data = compare.curl_command("ftp://127.0.0.1:31000", 20000, True, 8)
        self.assertLess(len(args), 20)
        self.assertIn("--parallel", args)
        self.assertEqual(data.count(b"upload-file = "), 20000)
        self.assertEqual(data.count(b"url = "), 20000)
        self.assertIn(b"/payload/019999.dat", data)

    def test_client_timing_requires_a_complete_server_interval(self):
        stats = dict(first=10, last=30, commands={"RETR": 2}, connections={1: 10, 2: 11}, peak=2, inflight=0)
        self.assertEqual(compare.timings(stats, 5, 31),
                         dict(setup_s=5, data_s=20, tail_s=1, commands={"RETR": 2}, sessions=2, peak=2))
        stats["inflight"] = 1
        self.assertEqual(compare.timings(stats, 5, 31), dict(setup_s=5, commands={"RETR": 2}, sessions=2))
        with self.assertRaisesRegex(RuntimeError, "No timed transfer"):
            compare.timings(stats, 15, 31)

    def test_results_require_the_original_bytes_and_the_exact_tree(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            src, dst = root / "src", root / "dst"
            for side in (src, dst):
                side.mkdir()
                (side / "payload").write_bytes(b"from")
                os.utime(side / "payload", (100, 100))
            expected = {"payload": (compare.digest(src / "payload"), 100)}
            self.assertEqual(compare.verify(src, dst, expected, 4), 1)
            os.utime(dst / "payload", (101, 101))
            self.assertEqual(compare.verify(src, dst, expected, 4), 0)
            extra = dst / ".part"
            extra.touch()
            with self.assertRaisesRegex(RuntimeError, "Unexpected file tree"):
                compare.verify(src, dst, expected, 4)
            extra.unlink()
            (dst / "payload").write_bytes(b"same")
            with self.assertRaisesRegex(RuntimeError, "File mismatch"):
                compare.verify(src, dst, expected, 4)
            (src / "payload").write_bytes(b"same")
            with self.assertRaisesRegex(RuntimeError, "File mismatch"):
                compare.verify(src, dst, expected, 4)

    def test_rustfxp_uses_only_the_temporary_loopback_site(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            local = home / "local"
            self.assertEqual(bench.rustfxp(home, local, 21543), ["/clients/rustFXP", "--show", "quick"])
            config = json.loads((home / "RustFXP/config.json").read_bytes())
            self.assertEqual(config["last_local"], str(local))
            self.assertEqual(config["prefs"], dict(transfer_mode="Binary", preserve_times=True))
            self.assertEqual(len(config["history"]), 1)
            site = config["history"][0]
            self.assertEqual((site["host"], site["port"], site["anonymous"]), ("127.0.0.1", 21543, True))

    def test_rustfxp_unsupported_modes_are_refused_before_launch(self):
        args = ["benchmark", "--rustfxp", "/bin/true", "--case", "small"]
        for extra in ([], ["--cli"], ["--action", "--verify"], ["--action", "--process-server"],
                      ["--action", "--case", "ftps"], ["--action", "--sequence", "2"]):
            with self.subTest(extra=extra), patch("sys.argv", args + extra), patch("sys.stderr"), \
                    patch("subprocess.Popen") as popen, self.assertRaises(SystemExit) as error:
                bench.main()
            self.assertEqual(error.exception.code, 2)
            popen.assert_not_called()

    def test_windows_transfer_commands_use_only_the_generated_local_tree(self):
        for direction in ("upload", "download"):
            with self.subTest(direction=direction), tempfile.TemporaryDirectory() as work:
                folder = Path(work) / "trial" / "local"
                folder.mkdir(parents=True)
                options = SimpleNamespace(client="winscp", direction=direction, wine=True,
                                          files=7, workers=8, trace=False, batch_folders=False)
                cmd, stdin = compare.invocation(options, 31000, folder, {})
                self.assertEqual(cmd[:2], ["wine", "/winscp/WinSCP.com"])
                self.assertIn("/ini=nul", cmd)
                self.assertIn("/script=C:/trial/transfers.txt", cmd)
                self.assertEqual(stdin, b"")
                lines = (folder.parent / "transfers.txt").read_text().splitlines()
                self.assertIn("open ftp://bench:temporary@127.0.0.1:31000/ -passive=on", lines)
                self.assertIn("lcd C:/trial/local", lines)
                verb = "put" if direction == "upload" else "get"
                self.assertIn(f"{verb} -transfer=binary -preservetime payload", lines)
                options.client = "miftp"
                cmd, _ = compare.invocation(options, 31000, folder, {})
                self.assertEqual(cmd[:2], ["wine", "/client/miftp.exe"])
                self.assertEqual(cmd[-2:], ["C:/trial/local/payload", "/"] if direction == "upload"
                                 else ["/payload", "C:/trial/local"])
                self.assertNotIn(work, " ".join(cmd))

    def test_wine_uses_private_settings_and_only_the_portable_client(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            client = root / "winscp"
            spec = dict(link="routed", cc="cubic", wine=True)
            command = compare.isolated_command(root, spec, "winscp", None, root, None, client)
            self.assertIn("--unshare-all", command)
            self.assertIn("--clearenv", command)
            self.assertIn(root / "etc", command)
            self.assertEqual(command.count("/etc"), 1)
            self.assertNotIn(client, command)
            for ext in ("com", "exe"):
                index = command.index(client / f"WinSCP.{ext}")
                self.assertEqual(command[index - 1], "--ro-bind")
                self.assertEqual(command[index + 1], f"/winscp/WinSCP.{ext}")
            self.assertNotIn("WINEPREFIX", command)

    def test_external_clients_start_only_inside_the_shaped_namespace(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            result = compare.isolated_command(root, dict(link="routed", cc=None), "curl", None, root, None)
            self.assertTrue((root / ".private").is_file())
            self.assertIn("--unshare-all", result)
            self.assertIn("--clearenv", result)
            self.assertIn("--die-with-parent", result)
            self.assertIn(os.readlink("/proc/self/ns/net"), result)
            code = [item for item in result if isinstance(item, str) and item.startswith("import ")]
            self.assertIn("p.shape_link(", code[0])
            self.assertIn("c.trial(", code[1])


class IsolatedLink(unittest.TestCase):
    def test_explicit_ftp_uses_a_loopback_site_and_cannot_downgrade_ftps(self):
        import xml.etree.ElementTree as xml

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            local = home / "a & b"
            args = bench.filezilla(home, local, 31000, 8, plain=True)
            self.assertEqual(args[-2:], ["-c", "0/Loopback"])
            site = xml.parse(home / ".config/filezilla/sitemanager.xml").find("Servers/Server")
            self.assertEqual([site.findtext(k) for k in ("Host", "Port", "Protocol", "Name", "LocalDir")],
                             ["127.0.0.1", "31000", "6", "Loopback", str(local)])
            with self.assertRaises(ValueError):
                bench.filezilla(home, local, 31000, 8, ftps=True, plain=True)

    def test_native_server_stays_private_and_uses_the_same_remote_path(self):
        import xml.etree.ElementTree as xml

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            bench.filezilla(home, home / "local", 31000, 8, plain=True, remote=Path("/bench/a & b/ftp"))
            tree = xml.parse(home / ".config/filezilla/sitemanager.xml")
            self.assertEqual(tree.findtext(".//RemoteDir"), "1 0 5 bench 5 a & b 3 ftp")
        with patch.object(bench.socket, "if_nameindex", return_value=[(1, "lo"), (2, "eth0")]), \
                patch.object(bench.subprocess, "Popen") as start:
            with self.assertRaises(RuntimeError), bench.ftpsrv_endpoint(Path("/"), "routed"):
                self.fail("Native server started outside the test namespace")
            start.assert_not_called()

    def test_individual_upload_timing_excludes_typing_and_refresh_gaps(self):
        for filezilla in (False, True):
            submitted = []
            def expect(child, condition, timeout, interval):
                self.assertTrue(condition())
            with self.subTest(filezilla=filezilla), patch.object(bench, "wait", side_effect=expect), \
                    patch.object(bench, "run") as keys, patch.object(bench, "trigger", side_effect=[20., 40.]) as command, \
                    patch.object(bench.time, "sleep") as pause, \
                    patch.object(bench.time, "perf_counter", side_effect=[13., 21., 42.]):
                result = bench.finish_sequence(None, 10., 3, filezilla, "routed",
                                               lambda n: submitted.append(n) is None, 30, .01)
                self.assertEqual(submitted, [1, 2, 3])
                self.assertEqual(result["sequence_s"], [3., 1., 2.])
                self.assertEqual((result["warm_s"], result["active_s"]), (1.5, 6.))
                self.assertEqual([c.args for c in pause.call_args_list], [(result["gap_s"],)] * 2)
                self.assertEqual([c.args.count("Up") for c in keys.call_args_list], [1, 2])
                self.assertEqual([c.args for c in command.call_args_list],
                                 [("Return",) if filezilla else ("ctrl+v",)] * 2)

    def test_individual_uploads_require_a_stable_desktop_scenario(self):
        command = ["benchmark", "--action", "--case", "large-file", "--large-mib", "32", "--direction", "upload"]
        for extra in (["--sequence", "0"], ["--sequence", "9"], ["--sequence", "3", "--cli"],
                      ["--sequence", "2", "--link", "shifting"], ["--sequence", "4", "--direction", "download"]):
            with self.subTest(extra=extra), patch("sys.argv", command + extra), \
                    patch.object(bench.argparse.ArgumentParser, "error", side_effect=ValueError) as error:
                with self.assertRaises(ValueError):
                    bench.main()
                error.assert_called_once()
                self.assertIn("--sequence needs", error.call_args.args[0])

    def test_new_login_can_replace_a_finished_transfer_without_raising_peak(self):
        stats = dict(connections={})
        active = set()
        for i, (port, cmd) in enumerate([(1, "STOR"), (2, "STOR"), (2, "data_closed"),
                                         (3, "RETR"), (1, "data_closed"), (3, "data_closed")]):
            bench.track_connection(stats, active, port, cmd, i)
        self.assertEqual(stats, dict(first=0, connections={1: 0, 2: 1, 3: 3}, inflight=0, peak=2))
        with self.assertRaises(AssertionError):
            bench.track_connection(stats, active, 3, "data_closed", 6)
        for i in range(1, 4):
            bench.track_connection(stats, active, i, "RETR", i + 6)
        self.assertEqual(stats["peak"], 3)
        with self.assertRaises(AssertionError):
            bench.track_connection(stats, active, 2, "STOR", 10)

    def test_loaded_latency_uses_only_probes_started_during_data(self):
        samples = [(i, ms) for i, ms in enumerate([1, *range(20, 0, -1), 2000])]
        self.assertEqual(bench.loaded_latency(samples, 1, 21),
                         dict(loaded_probes=20, loaded_median_ms=10.5, loaded_p95_ms=19))
        self.assertEqual(bench.loaded_latency([(2.9, 215)], 2, 3)["loaded_p95_ms"], 215)
        with self.assertRaisesRegex(RuntimeError, "larger file"):
            bench.loaded_latency(samples, 31, 32)
        with patch.object(bench.socket, "socket") as sock, bench.latency_probe(False) as data:
            self.assertIsNone(data)
            sock.assert_not_called()

    def test_large_payload_is_repeatable_and_checked_through_the_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp, "source"), Path(tmp, "copy")
            for size in (0, 1, 4 * bench.MIB + 11):
                bench.large_fixture(a, size)
                bench.large_fixture(b, size)
                self.assertEqual(a.stat().st_size, size)
                self.assertTrue(bench.same_bytes(a, b))
                with b.open("ab") as out:
                    out.write(b"x")
                self.assertFalse(bench.same_bytes(a, b))
                self.assertFalse(bench.same_bytes(b, a))
            with b.open("r+b") as out:
                out.truncate(size)
                out.seek(-1, 2)
                byte = out.read(1)[0]
                out.seek(-1, 2)
                out.write(bytes([byte ^ 1]))
            self.assertFalse(bench.same_bytes(a, b))
            bench.large_fixture(b, size, 1)
            self.assertFalse(bench.same_bytes(a, b))
            bench.large_fixture(a, size, 1)
            self.assertTrue(bench.same_bytes(a, b))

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
                with self.assertRaises(RuntimeError):
                    bench.shape_link("wan", "parent", ["fixture"], "cubic")
                setup.assert_not_called()
                run.assert_not_called()

    def test_fixed_congestion_control_is_optional_and_local_to_the_trial(self):
        with patch.object(bench, "private_loopback"), patch.object(bench.os, "getuid", return_value=0), \
                patch.object(bench.os, "readlink", return_value="child"), \
                patch.object(bench.shutil, "which", side_effect=lambda tool, **kw: "/usr/bin/" + tool), \
                patch.object(bench.Path, "read_text", return_value="reno cubic"), \
                patch.object(bench.os, "execvp") as run, patch.object(bench.subprocess, "run") as setup:
            for algorithm in ("bbr", "reno", "unknown"):
                with self.assertRaisesRegex(RuntimeError, "Unavailable"):
                    bench.shape_link("routed", "parent", ["fixture"], algorithm)
            setup.assert_not_called()
            run.assert_not_called()
            bench.shape_link("routed", "parent", ["fixture"], "cubic")
            setup.assert_any_call(["/usr/bin/ip", "route", "replace", "table", "local", "local", "127.0.0.1/32",
                                   "dev", "lo", "src", "127.0.0.1", "congctl", "lock", "cubic"], check=True)
            run.assert_called_once()

    def test_rejects_mislabeled_tcp_run(self):
        with patch.object(bench, "private_loopback"), patch.object(bench.os, "getuid", return_value=1000), \
                patch.object(bench.Path, "read_text", return_value="CapEff: 0000"), \
                patch.object(bench, "echo_pair") as pair, patch.object(bench, "echo", return_value=(0, 100)):
            sockets = (Mock(), Mock())
            pair.return_value.__enter__.return_value = sockets
            sockets[0].getsockopt.return_value = b"cubic\0\0"
            with self.assertRaisesRegex(RuntimeError, "Fixed TCP"):
                bench.calibrate_link("routed", "bbr")
            self.assertEqual(bench.calibrate_link("routed", "cubic")["fixed_tcp"], "cubic")
            sockets[0].getsockname.return_value = ("127.0.0.1", 49152)
            sockets[1].getsockname.return_value = ("127.0.0.1", 2020)
            with self.assertRaisesRegex(RuntimeError, "distinct loopback"):
                bench.calibrate_link("routed", "cubic", 500)
            sockets[0].getsockname.return_value = ("127.0.0.2", 49152)
            profile = bench.calibrate_link("routed", "cubic", 500)
            self.assertEqual((profile["link_mbps"], profile["downlink_mbps"]), (1000, 500))

    def test_separate_uplink_and_downlink(self):
        with patch.object(bench, "private_loopback"), patch.object(bench.os, "getuid", return_value=0), \
                patch.object(bench.os, "readlink", return_value="child"), \
                patch.object(bench.shutil, "which", side_effect=lambda tool, **kw: "/usr/bin/" + tool), \
                patch.object(bench.Path, "read_text", return_value="reno cubic"), \
                patch.object(bench.os, "execvp") as run, patch.object(bench.subprocess, "run") as setup:
            for link, rate in (("wan", 500), ("shifting", 100), ("routed", -1), ("lossy", 10001)):
                with self.assertRaisesRegex(ValueError, "split link"):
                    bench.shape_link(link, "parent", ["fixture"], "cubic", rate)
            setup.assert_not_called()
            bench.shape_link("variable", "parent", ["fixture"], "cubic", 500)
            for source, dest in (("127.0.0.1", "127.0.0.2"), ("127.0.0.2", "127.0.0.1")):
                setup.assert_any_call(["/usr/bin/ip", "route", "replace", "table", "local", "local", dest + "/32",
                                       "dev", "lo", "src", source, "congctl", "lock", "cubic"], check=True)
            add = ["/usr/bin/tc", "qdisc", "add", "dev", "lo", "parent"]
            for band, rate, seed in (("1", "250mbit", "2026"), ("2", "500mbit", "2027")):
                setup.assert_any_call([*add, "1:" + band, "handle", band + "0:", "netem", "delay", "40000us",
                                       "2ms", "60%", "loss", "random", "0.02%", "seed", seed, "rate", rate,
                                       "limit", "20000"], check=True)
                setup.assert_any_call([*add, band + "0:1", "pfifo", "limit", "20000"], check=True)
            setup.assert_called_with(["/usr/bin/tc", "filter", "add", "dev", "lo", "protocol", "ip", "parent",
                                      "1:", "prio", "1", "u32", "match", "ip", "dst", "127.0.0.1/32",
                                      "flowid", "1:1"], check=True)
            self.assertIn("--bounding-set=-all", run.call_args.args[1])

    def test_profiles_are_add_only_and_drop_permissions(self):
        for name, delay, rate in [("lan", "500us", "1000mbit"), ("wan", "20000us", "100mbit"),
                                  ("longhaul", "50000us", "1000mbit"), ("routed", "50000us", "1000mbit"),
                                  ("broadband", "20000us", "100mbit"), ("variable", "40000us", "250mbit"),
                                  ("ethernet", "500us", "1000mbit"), ("lossy", "15000us", "80mbit")]:
            with self.subTest(link=name), patch.object(bench, "private_loopback"), \
                    patch.object(bench.os, "getuid", return_value=0), \
                    patch.object(bench.os, "readlink", return_value="child"), \
                    patch.object(bench.shutil, "which", side_effect=lambda tool, **kw: "/usr/bin/" + tool), \
                    patch.object(bench.os, "execvp") as run, patch.object(bench.subprocess, "run") as setup:
                bench.shape_link(name, "parent", ["fixture"])
                ethernet = name in ("ethernet", "routed", "broadband", "variable", "lossy")
                self.assertEqual(setup.call_count, 1 + ethernet + (name in ("variable", "lossy")))
                if ethernet:
                    setup.assert_any_call(["/usr/bin/ip", "link", "set", "dev", "lo", "mtu", "1500"], check=True)
                base = ["/usr/bin/tc", "qdisc", "add", "dev", "lo"]
                if name in ("variable", "lossy"):
                    loss, limit = ("0.02%", "20000") if name == "variable" else ("0.1%", "512")
                    setup.assert_any_call([*base, "root", "handle", "1:", "netem", "delay", delay, "2ms", "60%",
                                           "loss", "random", loss, "seed", "2026", "rate", rate, "limit", limit],
                                          check=True)
                    setup.assert_called_with([*base, "parent", "1:1", "pfifo", "limit", limit], check=True)
                else:
                    setup.assert_called_with([*base, "root", "netem", "delay", delay, "rate", rate, "limit",
                                              "20000" if ethernet else "4096"], check=True)
                args = run.call_args.args[1]
                self.assertIn("--unshare-user", args)
                self.assertEqual(args[args.index("--uid") + 1], "1000")
                self.assertEqual(args[-7:], ["setpriv", "--bounding-set=-all", "--inh-caps=-all",
                                             "--ambient-caps=-all", "--no-new-privs", "--", "fixture"])

    def test_bandwidth_change_requires_progress_on_both_sides_of_the_slowdown(self):
        def counter(mib):
            return "lo: " + "0 " * 8 + str(mib * 2**20)

        with patch.object(bench, "private_loopback"), patch.object(bench.os, "getuid", return_value=0), \
                patch.object(bench.os, "readlink", return_value="child"), \
                patch.object(bench.shutil, "which", side_effect=lambda tool, **kw: "/usr/bin/" + tool), \
                patch.object(bench.subprocess, "Popen") as launch, patch.object(bench.subprocess, "run") as setup, \
                patch.object(bench.time, "sleep") as delay, patch("builtins.print"):
            client = launch.return_value.__enter__.return_value
            client.poll.side_effect = [None, 0]
            client.wait.return_value = 0
            with patch.object(bench.Path, "read_text", side_effect=map(counter, [8, 32, 60, 130])):
                bench.shape_link("shifting", "parent", ["fixture"])
            self.assertIn("--bounding-set=-all", launch.call_args.args[0])
            self.assertEqual([call.args[0] for call in delay.call_args_list], [.01, 3])
            changes = [call.args[0] for call in setup.call_args_list if "change" in call.args[0]]
            self.assertEqual([args[10] for args in changes], ["80mbit", "500mbit"])
            for args in changes:
                self.assertEqual(args[:10], ["/usr/bin/tc", "qdisc", "change", "dev", "lo", "root",
                                            "netem", "delay", "40000us", "rate"])
            client.kill.assert_not_called()
            client.poll.side_effect = None
            client.poll.return_value = None
            for samples in ([32, 32], [32, 70, 85]):
                with patch.object(bench.Path, "read_text", side_effect=map(counter, samples)):
                    with self.assertRaisesRegex(RuntimeError, "Incomplete"):
                        bench.shape_link("shifting", "parent", ["fixture"])
            self.assertEqual(client.kill.call_count, 2)

    def test_refuses_to_measure_privileged_clients(self):
        with patch.object(bench, "private_loopback"), patch.object(bench.os, "getuid", return_value=1000), \
                patch.object(bench.socket, "socket") as sock:
            for attr in ("CapEff", "CapPrm", "CapInh", "CapBnd", "CapAmb"):
                with self.subTest(attr=attr), patch.object(bench.Path, "read_text", return_value=f"{attr}: 1000"):
                    with self.assertRaisesRegex(RuntimeError, "capabilities"):
                        bench.calibrate_link("lan")
            sock.assert_not_called()

    def test_transfer_checks_both_copies_against_original(self):
        with tempfile.TemporaryDirectory() as root:
            src, dst = Path(root) / "source", Path(root) / "target"
            for side in (src, dst):
                side.write_bytes(b"original")
                os.utime(side, (100, 100))
            original = bench.original_digest(src)
            bench.verify_transfer(src, dst, original, 100)
            os.utime(dst, (101, 101))
            with self.assertRaises(AssertionError):
                bench.verify_transfer(src, dst, original, 100)
            for side in (src, dst):
                side.write_bytes(b"modified")
                os.utime(side, (100, 100))
            with self.assertRaises(AssertionError):
                bench.verify_transfer(src, dst, original, 100)

    def test_rotate_in_separate_namespaces_for_large_uploads(self):
        opts = dict(case=["wide"], direction=["upload"], verify=False, wide=(100000, 1024, 0, 0),
                    wide_folders=5000, clients=["FileZilla", "MiFTP"], runs=2)
        groups = list(bench.batches(opts))
        self.assertEqual([len(g) for g in groups], [1, 1, 1, 1])
        self.assertEqual([g[0][2] for g in groups], ["FileZilla", "MiFTP", "MiFTP", "FileZilla"])
        self.assertEqual([g[0][3] for g in groups], [1, 1, 2, 2])
        for link in ("variable", "shifting", "lossy"):
            opts.update(case=["large-file"], link=link)
            groups = list(bench.batches(opts))
            self.assertEqual([len(g) for g in groups], [1, 1, 1, 1])
            self.assertEqual([g[0][2] for g in groups], ["FileZilla", "MiFTP", "MiFTP", "FileZilla"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
