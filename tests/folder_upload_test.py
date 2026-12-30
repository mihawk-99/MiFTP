#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise folder publication through a real, isolated desktop queue."""

from collections import Counter
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.servers import FTPServer

from restart_test import BINARY, stop, wait_for
from scale_test import history_entries, read_queue


class FolderUpload(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="miftp-upload-")
        self.addCleanup(work.cleanup)
        home = Path(work.name)
        self.env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / "config"),
                        XDG_CACHE_HOME=str(home / "cache"), XDG_DATA_HOME=str(home / "data"),
                        SDL_VIDEODRIVER="dummy", SDL_RENDER_DRIVER="software")
        self.source = home / "local" / "photos"
        self.site = home / "site"
        self.target = self.site / "photos"
        self.queue = home / "config/miftp/queue.json"
        for directory in (self.source, self.site, self.queue.parent):
            directory.mkdir(parents=True)
        self.site.chmod(0o755)
        for i in range(256):
            path = self.source / f"frame {i:03d}.jpg"
            path.write_bytes(bytes([i]) * (i * 3))
            path.chmod(0o644)
            os.utime(path, (1600000000 + i,) * 2)
        self.commands = Counter()
        self.data_connections = 0
        self.stores = []
        self.hook = None
        self.list_modes = False
        self.one_login = False
        self.logins = set()
        self.refused = 0
        self.exposed = False
        test = self

        class Server(FTPHandler):
            authorizer = DummyAuthorizer()

            def _on_dtp_connection(self):
                test.data_connections += 1
                super()._on_dtp_connection()

            def on_disconnect(self):
                test.logins.discard(self)
                super().on_disconnect()

            def pre_process_command(self, line, cmd, arg):
                test.commands[cmd] += 1
                if cmd == "USER":
                    if test.one_login and test.logins and self not in test.logins:
                        test.refused += 1
                        self.respond("421 Too many connections.")
                        self.close_when_done()
                        return
                    test.logins.add(self)
                if test.list_modes and cmd == "FEAT":
                    self._available_facts = [f for f in self._available_facts if f != "unix.mode"]
                if cmd == "STOR":
                    test.stores.append(arg)
                    test.exposed |= test.target.exists()
                if test.hook and test.hook(self, cmd, arg):
                    return
                return super().pre_process_command(line, cmd, arg)

        Server.authorizer.add_user("client", "test", str(self.site), perm="elradfmwMT")
        self.handler = Server
        server = FTPServer(("127.0.0.1", 0), Server, ioloop=IOLoop())
        port = server.socket.getsockname()[1]
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.close_all)
        self.command = [BINARY, "-H", "127.0.0.1", "-P", str(port), "-u", "client", "-p", "test",
                        "--timeout", "5", "--retries", "0", "--no-turbo", "-j", "8", "gui", "/"]
        row = dict(host="127.0.0.1", port=port, protocol="ftp", user="client", local=str(self.source),
                   remote="/photos", upload=True, priority=2, size=0, started=False,
                   outcome=0, paused=False, policy="overwrite")
        self.queue.write_text(json.dumps(dict(version=1, paused=False, rows=[row])))

    def launch(self):
        client = subprocess.Popen(self.command, env=self.env, cwd=self.source.parent)
        self.addCleanup(stop, client)
        return client

    def result(self, outcome, client=None, timeout=15):
        client = client or self.launch()

        def settled():
            rows = read_queue(self.queue)
            return len(rows) == 1 and rows[0]["outcome"]

        wait_for(client, settled, "one finished folder", timeout=timeout)
        row, = read_queue(self.queue, children=True)
        self.assertEqual(row["outcome"], outcome, (self.commands, row.get("reason")))
        return row

    def check_tree(self):
        self.assertEqual(list(self.site.iterdir()), [self.target])
        files = {item.relative_to(self.source): item for item in self.source.rglob("*")}
        self.assertEqual(set(files), {item.relative_to(self.target) for item in self.target.rglob("*")})
        for name, src in files.items():
            dst = self.target / name
            self.assertFalse(dst.is_symlink())
            if src.is_dir():
                self.assertTrue(dst.is_dir())
                continue
            self.assertEqual(dst.read_bytes(), src.read_bytes(), name)
            self.assertEqual(dst.stat().st_mtime_ns, src.stat().st_mtime_ns, name)

    def upload_batch(self, *extra, workers=1, batch=True):
        cmd = self.command[:self.command.index("-j")]
        if batch:
            cmd += ["--batch-folders"]
        return subprocess.run([*cmd, "-j", str(workers), "-q", *extra, "upload", self.source, "/"],
                              cwd=self.source.parent, env=self.env, capture_output=True, text=True, timeout=20)

    def test_cli_batch_publishes_once_after_all_files_are_ready(self):
        result = self.upload_batch(workers=4)
        self.assertEqual(result.returncode, 0, result)
        self.assertFalse(self.exposed)
        self.assertEqual(self.commands["RNTO"], 1)
        self.assertEqual(len(set(self.stores)), 256)
        self.check_tree()

    def test_cli_per_file_mode_remains_the_default(self):
        result = self.upload_batch(batch=False)
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(self.commands["RNTO"], 256)
        self.check_tree()

    def test_cli_batch_merges_an_existing_folder_without_replacing_it(self):
        self.target.mkdir()
        extra = self.target / "unrelated"
        extra.write_bytes(b"keep")
        result = self.upload_batch()
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(extra.read_bytes(), b"keep")
        self.assertEqual(self.commands["RNTO"], 256)
        extra.unlink()
        self.check_tree()

    def test_cli_batch_rejects_a_changed_file_before_the_folder_rename(self):
        changed = []

        def shorten(handler, cmd, arg):
            if cmd == "MFMT" and self.commands[cmd] == 4:
                file = self.site / arg.split(" ", 1)[1].lstrip("/")
                file.write_bytes(b"changed")
                changed.append(file)

        self.hook = shorten
        result = self.upload_batch()
        self.assertEqual(result.returncode, 1, result)
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0].read_bytes(), b"changed")
        self.assertIn(changed[0].parent.name, result.stderr + result.stdout)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["RNFR"], 0)

    def test_slow_link_batch_keeps_fresh_name_checks(self):
        # Delay only the independent login samples that select the WAN
        # path. Capture the command order without timing assertions.
        order = []

        def observe(handler, cmd, arg):
            if cmd in ("USER", "TYPE"):
                time.sleep(.022)
            order.append(cmd)

        self.hook = observe
        result = self.upload_batch()
        self.assertEqual(result.returncode, 0, result)
        self.assertIn("MFMT STAT EPSV", " ".join(order))
        self.assertEqual(self.commands["STOR"], 256)
        self.assertEqual(self.commands["RNTO"], 1)
        self.assertFalse(self.exposed)
        self.check_tree()

    def delayed_passive_reply(self, workers):
        pending = {}
        previous = {}
        protected = []

        def insert(handler, cmd, arg):
            if cmd in ("USER", "TYPE"):
                time.sleep(.022)
            # Only delay EPSV in the same worker's MFMT, STAT, EPSV group.
            # A different login may already have completed a standalone
            # name check and sent STOR before this listener is opened.
            prior = previous.get(handler)
            previous[handler] = cmd
            if cmd == "STAT" and prior == "MFMT" and not protected:
                path = self.site / arg.lstrip("/")
                if not path.exists():
                    pending[handler] = path
            if cmd == "EPSV" and prior == "STAT" and handler in pending and not protected:
                time.sleep(.1)
                protected.append(pending.pop(handler))
                protected[0].write_bytes(b"independent file")

        self.hook = insert
        result = self.upload_batch(workers=workers)
        self.assertEqual(len(protected), 1)
        self.assertEqual(result.returncode, 1, result)
        self.assertEqual(protected[0].read_bytes(), b"independent file")
        self.assertNotIn(protected[0].name, [Path(path).name for path in self.stores])
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["RNTO"], 0)

    def test_slow_link_batch_discards_a_delayed_passive_reply(self):
        self.delayed_passive_reply(1)

    def test_workers_discard_a_delayed_passive_reply_on_the_correct_login(self):
        self.delayed_passive_reply(8)

    def test_slow_link_batch_limits_unusable_predictions(self):
        grouped = []
        previous = []

        def delay(handler, cmd, arg):
            if cmd in ("USER", "TYPE"):
                time.sleep(.022)
            if cmd == "EPSV" and previous[-1:] == ["STAT"]:
                # The result for the next name has expired. Its worker
                # must check again, then back off on future predictions.
                grouped.append(cmd)
                time.sleep(.012)
            previous.append(cmd)

        self.hook = delay
        result = self.upload_batch()
        self.assertEqual(result.returncode, 0, result)
        self.assertGreaterEqual(len(grouped), 2)
        self.assertLessEqual(len(grouped), 2 + 256 // 32)
        self.assertLess(self.commands["STAT"] + self.commands["MLST"], 304)
        self.assertEqual(self.commands["STOR"], 256)
        self.assertEqual(self.commands["RNTO"], 1)
        self.check_tree()

    def test_slow_link_batch_rejects_an_unmatched_date_reply(self):
        def mismatch(handler, cmd, arg):
            if cmd in ("USER", "TYPE"):
                time.sleep(.022)
            if cmd == "MFMT" and self.commands[cmd] == 4:
                handler.respond("213 Modify=20200101000000; /not-this-file.")
                return True

        self.hook = mismatch
        result = self.upload_batch()
        self.assertEqual(result.returncode, 1, result)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["RNTO"], 0)

    def test_slow_link_batch_retires_a_desynchronized_login(self):
        invalid = []

        def unexpected(handler, cmd, arg):
            if cmd in ("USER", "TYPE"):
                time.sleep(.022)
            if cmd == "EPSV" and self.commands["MFMT"] >= 4 and not invalid:
                invalid.append(handler)
                handler.respond("250 Unrelated success.")
                return True
            if cmd == "STOR" and handler in invalid:
                handler.respond("550 Login must not be reused.")
                return True

        self.hook = unexpected
        result = self.upload_batch()
        self.assertTrue(invalid)
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(self.commands["STOR"], 256)
        self.assertEqual(self.commands["RNTO"], 1)
        self.check_tree()

    def make_albums(self):
        # Sibling directories share some basenames. One parent is a
        # container only and a third file stays at the root.
        for group, start in [("spring", 128), ("summer/June", 0)]:
            folder = self.source / group
            folder.mkdir(parents=True)
            for i in range(128):
                path = self.source / f"frame {i + start:03d}.jpg"
                path.rename(folder / f"frame {i:03d}.jpg")
        cover = self.source / "cover.jpg"
        cover.write_bytes(b"cover")
        cover.chmod(0o644)
        os.utime(cover, (1600000000,) * 2)

    def split_siblings(self, nested=False, width=16):
        for i, path in enumerate(sorted(self.source.iterdir())):
            parent = self.source / f"album-{i // 128}" if nested else self.source
            folder = parent / f"set-{i // (32 if nested else width):03d}"
            folder.mkdir(parents=True, exist_ok=True)
            path.rename(folder / path.name)

    def test_old_queue_stays_binary_after_changing_the_default(self):
        self.command[1:1] = ["--transfer-type", "ascii"]
        self.split_siblings()
        self.result(1)
        self.check_tree()
        self.assertEqual(self.commands["RNTO"], 1)

    def test_restored_auto_tree_converts_only_text(self):
        self.split_siblings()
        saved = json.loads(self.queue.read_text())
        saved["rows"][0]["transfer_type"] = "Auto"
        self.queue.write_text(json.dumps(saved))
        self.command[1:1] = ["--transfer-type", "binary"]
        text = Path("set-005/notes.TXT")
        binary = Path("set-011/payload.bin")
        for name in (text, binary):
            (self.source / name).write_bytes(b"line\r\n")
        modes = Counter()

        def record(handler, cmd, arg):
            if cmd == "STOR":
                modes[handler._current_type] += 1

        self.hook = record
        self.result(1)
        self.assertEqual(modes, {"a": 1, "i": 257})
        self.assertEqual((self.target / text).read_bytes(), b"line\n")
        self.assertEqual((self.target / binary).read_bytes(), b"line\r\n")
        self.assertFalse(list(self.target.rglob("*.part")))

    def test_parallel_folder_checks_share_the_transfer_logins(self):
        self.split_siblings(nested=True)
        reads = [set(), set()]
        uploads = set()
        peak = 0
        self.command[self.command.index("-j") + 1] = "4"

        def observe(handler, cmd, arg):
            nonlocal peak
            if cmd == "STOR":
                uploads.add(handler)
            if cmd == "MLSD" and "/set-" in arg:
                reads[bool(self.stores)].add(handler)
                peak = max(peak, len(self.logins))
                # Delay these replies without blocking the other logins.
                handler.ioloop.call_later(.015, FTPHandler.pre_process_command,
                                         handler, f"{cmd} {arg}", cmd, arg)
                return True

        self.hook = observe
        self.result(1)
        self.check_tree()
        self.assertEqual(self.commands["RNTO"], 1, self.commands)
        self.assertEqual(len(uploads), 4)
        self.assertGreater(len(reads[0]), 1)
        self.assertGreater(len(reads[1]), 1)
        self.assertTrue(reads[0] <= uploads and reads[1] <= uploads)
        self.assertLessEqual(peak, 4)

    def test_parallel_folder_checks_finish_with_one_fixed_login(self):
        self.command.insert(self.command.index("gui"), "--fixed-workers")
        self.check_one_tree_login()

    def test_parallel_siblings_resume_noncontiguous_files_without_repeating_uploads(self):
        count = 4200 if os.environ.get("MIFTP_LARGE_TESTS") == "1" else 612
        self.restart_trial(count, 12, 71, 11, 5, 45)

    def restart_trial(self, count, width, cutoff, initial, resumed, timeout):
        for i in range(256, count):
            path = self.source / f"frame {i:06d}.jpg"
            path.write_bytes(i.to_bytes(4, "little") * 256)
            path.chmod(0o644)
            os.utime(path, (1600000000 + i,) * 2)
        self.split_siblings(width=width)
        self.command[self.command.index("-j") + 1] = str(initial)
        # Hold new STOR requests before 150, leaving the event loop free
        # to commit earlier files and timestamps on all the other logins.
        admitted = []

        def stop_admitting(handler, cmd, arg):
            if cmd == "STOR":
                if len(admitted) == cutoff:
                    return True
                admitted.append(arg)

        self.hook = stop_admitting
        client = self.launch()
        wait_for(client, lambda: self.commands["MFMT"] == cutoff and self.commands["STOR"] > cutoff,
                 "concurrent siblings committed", timeout=timeout)
        stop(client, crash=True)
        self.assertFalse(self.target.exists())
        stage, = self.site.iterdir()
        self.assertEqual(len(list(stage.rglob("*.jpg"))), cutoff)
        if cutoff > width:
            self.assertGreater(len({Path(name).parent for name in admitted}), 1)
        deadline = time.monotonic() + 6
        while self.logins and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(self.logins)
        self.stores.clear()
        self.commands.clear()
        reviews, first = set(), []

        def observe(handler, cmd, arg):
            if not first:
                if cmd in ("RETR", "STOR"):
                    first.append(time.perf_counter())
                elif cmd == "MLSD" and "/set-" in arg:
                    reviews.add(handler)

        self.hook = observe
        # The saved indices still refer to the original inventory even
        # when the resumed worker limit differs from the original limit.
        self.command[self.command.index("-j") + 1] = str(resumed)
        started = time.perf_counter()
        self.result(1, timeout=timeout)
        elapsed = time.perf_counter() - started
        self.assertFalse(set(admitted).intersection(self.stores))
        self.assertEqual(len(self.stores), count - cutoff)
        self.assertEqual(self.commands["RETR"], cutoff)
        self.assertEqual(self.commands["RNTO"], 1, self.commands)
        self.check_tree()
        return dict(queue_s=round(elapsed, 6), setup_s=round(first[0] - started, 6),
                    review_sessions=len(reviews), commands=self.commands.copy())

    def test_parallel_sparse_siblings_recover_with_fewer_workers(self):
        # Exercise a direct LAN session without a network shaper.
        process = self.handler.pre_process_command

        def delayed(handler, line, cmd, arg):
            if cmd in ("USER", "FEAT", "TYPE"):
                time.sleep(.003)
            return process(handler, line, cmd, arg)

        self.handler.pre_process_command = delayed
        self.restart_trial(1024, 4, 71, 8, 5, 45)

    def test_parallel_folder_checks_finish_with_one_adaptive_login(self):
        self.check_one_tree_login()

    def check_one_tree_login(self):
        self.split_siblings()
        self.one_login = True
        self.result(1)
        self.check_tree()
        self.assertEqual(self.commands["RNTO"], 1)
        self.assertGreater(self.refused, 0)

    def test_parallel_folder_checks_reject_an_extra_file_before_transfer(self):
        self.split_siblings()
        added = []

        def add(handler, cmd, arg):
            if cmd == "MLSD" and "/set-" in arg and not added:
                path = Path(handler.fs.ftp2fs(arg)) / "not-ours"
                path.write_bytes(b"keep")
                added.append(path)

        self.hook = add
        self.result(4)
        self.assertEqual(added[0].read_bytes(), b"keep")
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["STOR"], 0)
        self.assertEqual(self.commands["RNTO"], 0)

    def test_parallel_folder_checks_reject_replaced_sibling_before_publication(self):
        self.split_siblings(nested=True)
        swapped = []

        def switch(handler, cmd, arg):
            if cmd == "MLSD" and "/set-" in arg and self.stores and not swapped:
                path = Path(handler.fs.ftp2fs(arg))
                other = self.site.parent / "moved"
                path.rename(other)
                path.symlink_to(other, target_is_directory=True)
                swapped.append(path)

        self.hook = switch
        self.result(4)
        self.assertEqual(self.commands["STOR"], 256)
        self.assertTrue(swapped[0].is_symlink())
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["RNTO"], 0)

    def test_parallel_folder_checks_reject_a_refused_listing(self):
        self.split_siblings()
        refused = []

        def deny(handler, cmd, arg):
            if cmd == "LIST" and Path(arg).name.startswith("set-") and len(self.stores) == 256 and not refused:
                refused.append(arg)
                handler.respond("550 Permission denied.")
                return True

        self.hook = deny
        self.result(4)
        self.assertEqual(len(refused), 1)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["RNTO"], 0)

    def test_dense_tree_uses_one_directory_publication(self):
        self.make_albums()
        row = self.result(1)
        self.check_tree()
        self.assertEqual(len(row["children"]), 257)
        self.assertEqual(self.commands["STOR"], 257)
        self.assertEqual(self.commands["MFMT"], 257)
        self.assertEqual(self.commands["RNTO"], 1, self.commands)
        self.assertFalse(self.exposed)

    def test_one_small_subfolder_does_not_disable_grouping(self):
        self.make_albums()
        (self.source / "extras").mkdir()
        (self.source / "cover.jpg").rename(self.source / "extras" / "cover.jpg")
        self.result(1)
        self.check_tree()
        self.assertEqual(self.commands["RNTO"], 1, self.commands)

    def restart_siblings(self):
        self.split_siblings()
        self.interrupt_mid_upload(after=1)
        self.command[self.command.index("-j") + 1] = "3"

    def test_restart_checks_siblings_concurrently_before_any_payload(self):
        self.restart_siblings()
        reviewers = set()
        pending = []
        early = []

        def observe(handler, cmd, arg):
            if cmd in ("RETR", "STOR", "MFMT", "RNFR") and len(reviewers) < 2:
                early.append(cmd)
            if cmd == "MLSD" and "/set-" in arg and not self.commands["RETR"]:
                reviewers.add(handler)
                # Hold just the first connection until another starts a
                # sibling. The pyftpdlib event loop must remain runnable.
                if len(reviewers) == 1:
                    pending.append((handler, arg))
                    return True
                if pending:
                    first, path = pending.pop()
                    FTPHandler.pre_process_command(first, "MLSD " + path, "MLSD", path)

        self.hook = observe
        self.result(1)
        self.assertFalse(pending or early, (pending, early))
        self.assertIn(len(reviewers), (2, 3))
        self.assertEqual(self.commands["STOR"], 256)
        self.assertEqual(self.commands["RNTO"], 1)
        self.check_tree()

    def test_restart_sibling_scan_adapts_to_one_login(self):
        self.restart_siblings()
        self.one_login = True
        self.result(1)
        self.assertGreater(self.refused, 0)
        self.assertEqual(self.commands["STOR"], 256)
        self.assertEqual(self.commands["RNTO"], 1)
        self.check_tree()

    def test_restart_refused_sibling_does_not_start_any_file(self):
        self.restart_siblings()
        denied = []

        def refuse(handler, cmd, arg):
            if cmd == "LIST" and "/set-" in arg and not denied:
                denied.append(arg)
                handler.respond("550 Permission denied")
                return True

        self.hook = refuse
        self.result(4)
        self.assertTrue(denied)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["STOR"], 1)
        for verb in ("RETR", "DELE", "RNFR", "RNTO"):
            self.assertEqual(self.commands[verb], 0, verb)

    def test_restart_rechecks_each_sibling_after_inspection(self):
        self.restart_siblings()
        moved = self.site.parent / "moved"

        def swap(handler, cmd, arg):
            if cmd == "MLSD" and "/set-" in arg and not moved.exists():
                original = Path(handler.fs.ftp2fs(arg))
                if not any(original.iterdir()):
                    original.rename(moved)
                    original.mkdir()
                    stamp = moved.stat().st_mtime_ns
                    os.utime(original, ns=(stamp, stamp))

        self.hook = swap
        self.result(4)
        self.assertTrue(moved.is_dir())
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["STOR"], 1)
        for verb in ("RETR", "DELE", "RNFR", "RNTO"):
            self.assertEqual(self.commands[verb], 0, verb)

    def test_dense_tree_recovers_subfolder_identities(self):
        self.make_albums()
        self.interrupt_mid_upload()
        self.result(1)
        self.check_tree()
        self.assertEqual(self.commands["STOR"], 257)
        self.assertEqual(self.commands["RNTO"], 1)

    def test_dense_tree_rejects_replaced_subfolder_on_restart(self):
        self.make_albums()
        self.interrupt_mid_upload()
        draft, = self.site.iterdir()
        other = self.site.parent / "different"
        (draft / "summer/June").rename(other)
        (draft / "summer/June").mkdir()
        self.result(4)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["STOR"], 64)

    def test_dense_tree_keeps_empty_folders_on_the_ordinary_path(self):
        self.make_albums()
        (self.source / "summer/empty").mkdir()
        self.result(1)
        self.check_tree()
        self.assertEqual(self.commands["RNTO"], 257)

    def test_dense_tree_never_publishes_a_swapped_subdirectory(self):
        self.make_albums()

        def switch(handler, cmd, arg):
            if cmd == "MFMT" and self.commands["MFMT"] == 257:
                root, = self.site.iterdir()
                (root / "summer/June").rename(self.site.parent / "moved")
                (root / "summer/June").symlink_to(self.site.parent / "moved", target_is_directory=True)

        self.hook = switch
        self.result(4)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["RNTO"], 0)
        self.assertTrue((self.site.parent / "moved/frame 007.jpg").is_file())

    def test_turbo_default_preserves_large_folder_optimization(self):
        def features(handler, cmd, arg):
            if cmd == "FEAT":
                handler._extra_feats = ["TURBO", "ALLO", "ALLOC", "PSTOR", "PRETR"]

        self.command.remove("--no-turbo")
        self.hook = features
        self.result(1)
        self.check_tree()
        self.assertEqual(self.commands["STOR"], 256)
        self.assertEqual(self.commands["RNTO"], 1, self.commands)
        self.assertEqual(self.commands["ALLO"], 0)
        self.assertEqual(self.commands["PSTOR"], 0)

    def test_one_rename_and_one_absence_check_per_file(self):
        row = self.result(1)
        self.check_tree()
        self.assertEqual(len(row["children"]), 256)
        self.assertTrue(all(file["outcome"] == 1 for file in row["children"]))
        self.assertEqual(self.commands["STOR"], 256)
        self.assertEqual(self.commands["MFMT"], 256)
        self.assertEqual(self.commands["RNTO"], 1, self.commands)
        self.assertEqual(self.commands["RNFR"], 1)
        self.assertEqual(self.commands["SIZE"], 0)
        probes = self.commands["MLST"] + self.commands["STAT"]
        self.assertGreaterEqual(probes, 256)
        self.assertLess(probes, 256 + 48)
        self.assertFalse(self.exposed)

    def interrupt_final_check(self, retries, *, verb="MLSD", failures=1, change=None, nested=False,
                              count=256):
        if retries is not None:
            self.command[self.command.index("--retries") + 1] = str(retries)
        if nested:
            self.split_siblings()
        attempts = []

        def interrupt(handler, cmd, arg):
            if len(self.stores) != count or cmd != verb:
                return
            final_view = "/set-" in arg if nested else arg.endswith(".part-dir")
            if cmd != "RNTO" and not final_view:
                return
            attempts.append(self.commands["USER"])
            if len(attempts) <= failures:
                if change:
                    change()
                handler.close()
                return True

        self.hook = interrupt
        return attempts

    def test_final_check_reconnects_without_resending_children(self):
        attempts = self.interrupt_final_check(1)
        self.result(1)
        self.assertEqual(len(attempts), 2)
        self.assertGreater(attempts[-1], attempts[0])
        self.assertEqual(self.commands["STOR"], 256)
        self.assertEqual(self.commands["RETR"], 0)
        self.assertEqual(self.commands["RNTO"], 1)
        self.assertFalse(self.exposed)
        self.check_tree()

    def test_final_check_restarts_parallel_subfolder_checks(self):
        attempts = self.interrupt_final_check(2, nested=True, verb="LIST")
        self.result(1)
        self.assertGreater(len(attempts), 16)
        self.assertEqual(self.commands["STOR"], 256)
        self.assertEqual(self.commands["RNTO"], 1)
        self.check_tree()

    def test_final_check_slow_inventory_restarts_on_another_login(self):
        self.command[self.command.index("--timeout") + 1] = "1"
        self.command[self.command.index("--retries") + 1] = "1"
        seen = []

        def slow(handler, cmd, arg):
            if cmd == "MLSD" and arg.endswith(".part-dir") and len(self.stores) == 256:
                seen.append(self.commands["USER"])
                if len(seen) == 1:
                    time.sleep(1.25)

        self.hook = slow
        self.result(1)
        self.assertEqual(len(seen), 2)
        self.assertGreater(seen[1], seen[0])
        self.assertEqual(self.commands["STOR"], 256)
        self.assertEqual(self.commands["RNTO"], 1)
        self.check_tree()

    def test_final_check_honors_retry_limit(self):
        attempts = self.interrupt_final_check(1, failures=3)
        self.result(4)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(self.commands["STOR"], 256)
        self.assertEqual(self.commands["RNFR"], 0)
        self.assertFalse(self.target.exists())

    def test_final_check_honors_disabled_retries(self):
        attempts = self.interrupt_final_check(0)
        self.result(4)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(self.commands["RNFR"], 0)

    def test_final_check_rechecks_local_sources_after_disconnect(self):
        path = self.source / "frame 116.jpg"
        attempts = self.interrupt_final_check(2, verb="LIST", change=lambda: path.write_bytes(b"changed"))
        self.result(4)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(self.commands["RNFR"], 0)
        self.assertFalse(self.target.exists())
        self.assertEqual(path.read_bytes(), b"changed")

    def test_final_check_rechecks_destination_after_disconnect(self):
        attempts = self.interrupt_final_check(2, change=lambda: self.target.mkdir())
        self.result(4)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(self.commands["RNFR"], 0)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_final_check_never_retries_ambiguous_rename(self):
        attempts = self.interrupt_final_check(2, verb="RNTO")
        self.result(4)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(self.commands["RNFR"], 1)
        self.assertFalse(self.target.exists())

    def test_new_destination_wins(self):
        def conflict(handler, cmd, arg):
            if cmd == "STOR" and len(self.stores) == 100:
                self.target.mkdir(exist_ok=True)
                (self.target / "other").write_bytes(b"untouched")

        self.hook = conflict
        self.result(4)
        self.assertEqual(list(self.target.iterdir()), [self.target / "other"])
        self.assertEqual((self.target / "other").read_bytes(), b"untouched")
        self.assertEqual(self.commands["RNTO"], 0)

    def test_unexpected_file_blocks_publication(self):
        def conflict(handler, cmd, arg):
            if cmd == "STOR" and len(self.stores) == 200:
                (Path(handler.fs.ftp2fs(arg)).parent / "extra").write_bytes(b"keep")

        self.hook = conflict
        self.result(4)
        self.assertFalse(self.target.exists())
        self.assertEqual([p.read_bytes() for p in self.site.glob("*/extra")], [b"keep"])

    def test_unexpected_child_is_not_overwritten(self):
        def insert(handler, cmd, arg):
            if cmd == "STOR" and len(self.stores) == 1:
                stage = Path(handler.fs.ftp2fs(arg)).parent
                self.other = stage / "frame 250.jpg"
                self.other.write_bytes(b"keep")

        self.hook = insert
        self.result(4)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.other.read_bytes(), b"keep")

    def check_dangling_link(self, turbo=False, disable_status=False):
        self.command[self.command.index("-j") + 1] = "1"
        links = []

        def insert(handler, cmd, arg):
            if turbo and cmd == "FEAT":
                handler._extra_feats = ["TURBO", "ALLO", "ALLOC", "PSTOR", "PRETR"]
            if disable_status and cmd == "STAT":
                handler.respond("502 Status unavailable")
                return True
            if cmd == "STOR" and not links:
                path = Path(handler.fs.ftp2fs(arg))
                leaf = "frame 250.jpg" if path.name != "frame 250.jpg" else "frame 249.jpg"
                link = path.parent / leaf
                link.symlink_to("../unrelated")
                links.append(link)

        self.hook = insert
        self.result(4)
        self.assertEqual(len(links), 1)
        self.assertTrue(links[0].is_symlink())
        self.assertFalse((self.site / "unrelated").exists())
        self.assertFalse(self.target.exists())

    def test_fresh_upload_does_not_create_the_target_of_a_dangling_link(self):
        self.check_dangling_link()

    def test_turbo_feature_alone_cannot_skip_the_link_check(self):
        self.check_dangling_link(turbo=True)

    def test_fresh_upload_checks_dangling_links_without_status_support(self):
        self.check_dangling_link(disable_status=True)

    def test_replaced_stage_is_detected_while_uploading(self):
        self.command[self.command.index("-j") + 1] = "1"

        def replace(handler, cmd, arg):
            if cmd == "STOR" and len(self.stores) == 1:
                stage = Path(handler.fs.ftp2fs(arg)).parent
                stage.rename(self.site / "moved")
                stage.mkdir()
                self.other = stage / "frame 250.jpg"
                self.other.write_bytes(b"keep")

        self.hook = replace
        self.result(4)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.other.read_bytes(), b"keep")
        self.assertLessEqual(self.commands["STOR"], 64)
        self.assertLessEqual(self.commands["USER"], 3, self.commands)

    def test_source_changed_after_upload(self):
        def edit(handler, cmd, arg):
            if cmd == "STOR" and len(self.stores) == 200:
                (self.source / Path(self.stores[0]).name).write_bytes(b"new data")

        self.hook = edit
        self.result(4)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["RNTO"], 0)

    def test_one_private_file_keeps_per_file_permissions(self):
        private = self.source / "frame 123.jpg"
        private.chmod(0o600)
        self.result(1)
        self.check_tree()
        self.assertEqual((self.target / private.name).stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.commands["RNTO"], 256)

    def setup_replacements(self):
        self.list_modes = True
        self.target.mkdir()
        for path in self.source.iterdir():
            existing = self.target / path.name
            existing.write_bytes(b"old")
            existing.chmod(0o600 if path.name == "frame 100.jpg" else 0o644)

    def replace_existing(self):
        self.setup_replacements()
        return subprocess.run(self.command[:-2] + ["-q", "upload", str(self.source), "/"],
                              env=self.env, cwd=self.source.parent, capture_output=True, timeout=50)

    def test_replacements_do_not_relist_a_wide_directory_for_each_file(self):
        client = self.replace_existing()
        self.assertEqual(client.returncode, 0, client.stderr[-600:])
        self.check_tree()
        self.assertEqual((self.target / "frame 100.jpg").stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.commands["RNTO"], 256)
        self.assertLess(self.commands["LIST"] + self.commands["MLSD"], 32, self.commands)

    def test_selected_replacements_share_the_directory_listing(self):
        self.setup_replacements()
        for path in self.target.iterdir():
            os.utime(path, (1500000000,) * 2)
        initial = json.loads(self.queue.read_text())
        base, = initial["rows"]
        initial["rows"] = [dict(base, local=str(path), remote="/photos/" + path.name,
                                size=path.stat().st_size, origin=dict(dir=False), policy="newer")
                           for path in self.source.iterdir()]
        self.queue.write_text(json.dumps(initial))
        client = self.launch()
        wait_for(client, lambda: all(row["outcome"] for row in read_queue(self.queue)),
                 "individual replacement rows", timeout=30)
        rows = read_queue(self.queue)
        self.assertEqual(len(rows), 256)
        self.assertEqual({row["outcome"] for row in rows}, {1}, self.commands)
        self.check_tree()
        self.assertEqual((self.target / "frame 100.jpg").stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.commands["RNTO"], 256)
        self.assertLess(self.commands["LIST"] + self.commands["MLSD"], 32, self.commands)

    def test_no_exclusive_parent_keeps_per_file_publication(self):
        self.site.chmod(0o775)
        self.result(1)
        self.check_tree()
        self.assertEqual(self.commands["RNTO"], 256)

    def test_restored_files_share_remote_listing_across_local_folders(self):
        self.target.mkdir()
        initial = json.loads(self.queue.read_text())
        base, = initial["rows"]
        rows = []
        for i, path in enumerate(sorted(self.source.iterdir())):
            directory = self.source / f"source-{i}"
            directory.mkdir()
            source = path.rename(directory / path.name)
            info = source.stat()
            rows.append(dict(base, local=str(source), remote="/photos/" + path.name,
                             origin=dict(dir=False, modified=info.st_mtime_ns), size=info.st_size,
                             started=True, policy="resume"))
        initial["rows"] = rows
        self.queue.write_text(json.dumps(initial))
        # A changed source fails just that row. A new directory in a
        # formerly selected file's place must not be uploaded recursively.
        changed = Path(rows[39]["local"])
        changed.write_bytes(b"changed after interruption")
        replaced = Path(rows[179]["local"])
        replaced.unlink()
        replaced.mkdir()
        (replaced / "unselected").write_bytes(b"stay local")
        client = self.launch()

        def settled():
            saved = read_queue(self.queue)
            return len(saved) == len(rows) and all(r["outcome"] for r in saved)

        wait_for(client, settled, "uploads from separate local folders", timeout=30)
        history = {r["local"]: r for r in read_queue(self.queue)}
        self.assertEqual(len(history), len(rows))
        for row in rows:
            source = Path(row["local"])
            remote = self.target / source.name
            result = history[str(source)]
            self.assertEqual(result["remote"], row["remote"])
            if source in (changed, replaced):
                self.assertEqual(result["outcome"], 4)
                self.assertFalse(remote.exists())
            else:
                self.assertEqual(result["outcome"], 1)
                self.assertEqual(remote.read_bytes(), source.read_bytes())
                self.assertEqual(remote.stat().st_mtime_ns, row["origin"]["modified"])
        self.assertEqual(len(list(self.target.iterdir())), 254)
        self.assertEqual(self.commands["STOR"], 254)
        self.assertLess(self.commands["USER"], 16, self.commands)
        self.assertLess(self.commands["LIST"] + self.commands["MLSD"], 32, self.commands)

    def test_ambiguous_missing_reply_keeps_per_file_publication(self):
        def refuse(handler, cmd, arg):
            if cmd == "MLST" and not Path(handler.fs.ftp2fs(arg)).exists():
                handler.respond("550 Cannot access path")
                return True

        self.hook = refuse
        self.result(1)
        self.check_tree()
        self.assertEqual(self.commands["RNTO"], 256)

    def test_short_upload_is_never_published(self):
        def truncate(handler, cmd, arg):
            if cmd == "MFMT" and self.commands["MFMT"] == 115:
                Path(handler.fs.ftp2fs(arg.split(" ", 1)[1])).write_bytes(b"x")

        self.hook = truncate
        self.result(4)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["RNTO"], 0)

    def test_unexpected_link_in_snapshot_is_not_followed(self):
        other = self.site.parent / "unrelated"
        other.write_bytes(b"keep")

        def insert(handler, cmd, arg):
            if cmd == "STOR" and len(self.stores) == 120:
                (Path(handler.fs.ftp2fs(arg)).parent / "link").symlink_to(other)

        self.hook = insert
        self.result(4)
        self.assertFalse(self.target.exists())
        self.assertEqual(other.read_bytes(), b"keep")
        self.assertEqual(self.commands["DELE"], 0)

    def interrupt_mid_upload(self, timeout=15, after=64):
        self.command[self.command.index("-j") + 1] = "1"
        waiting, release = threading.Event(), threading.Event()

        def block(handler, cmd, arg):
            if cmd == "MFMT" and self.commands["MFMT"] == after:
                waiting.set()
                release.wait(10)
                handler.close()
                return True

        self.hook = block
        client = self.launch()
        try:
            wait_for(client, waiting.is_set, f"first {after:,} payloads", timeout=timeout)
            stop(client, crash=True)
        finally:
            release.set()
        self.hook = None
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["STOR"], after)

    def test_restart_mid_upload_only_sends_missing_files(self):
        self.interrupt_mid_upload()
        self.result(1)
        self.check_tree()
        self.assertEqual(len(set(self.stores)), 256)
        self.assertEqual(self.commands["STOR"], 256)
        self.assertEqual(self.commands["MFMT"], 257)
        self.assertLessEqual(self.commands["RETR"], 64)
        self.assertLess(self.commands["LIST"], 32, self.commands)
        self.assertGreaterEqual(self.commands["STAT"], 192)

    def test_restart_without_file_status_still_checks_saved_names(self):
        self.interrupt_mid_upload()
        initial = self.commands["STAT"]

        def reject(handler, cmd, arg):
            if cmd == "STAT":
                handler.respond("502 Unknown command")
                return True

        self.hook = reject
        self.result(1)
        self.check_tree()
        self.assertGreaterEqual(self.commands["LIST"], 192)
        self.assertEqual(self.commands["STAT"] - initial, 1)
        self.assertLess(self.data_connections, 400, self.commands)

    def test_restart_falls_back_when_list_needs_a_data_connection_first(self):
        self.interrupt_mid_upload()
        refusals = []

        def reject(handler, cmd, arg):
            if cmd == "STAT":
                handler.respond("502 Unknown command")
                return True
            if (cmd == "LIST" and arg.endswith(".jpg") and not refusals and
                    not Path(handler.fs.ftp2fs(arg)).exists()):
                refusals.append(arg)
                handler.respond("425 Open the data connection first.")
                return True

        self.hook = reject
        self.result(1)
        self.check_tree()
        self.assertEqual(len(refusals), 1)
        self.assertGreaterEqual(self.data_connections, 480)
        self.assertEqual(self.commands["STOR"], 256)

    def test_restart_does_not_continue_after_an_unfinished_status(self):
        self.interrupt_mid_upload()
        pending, reused = set(), []

        def incomplete(handler, cmd, arg):
            if handler in pending:
                reused.append(cmd)
            if cmd == "STAT" and not pending:
                pending.add(handler)
                handler.respond("150 Status pending")
                return True

        self.hook = incomplete
        self.result(4)
        self.assertTrue(pending)
        self.assertFalse(reused)
        self.assertFalse(self.target.exists())

    def test_restart_never_converts_denied_status_to_missing(self):
        self.interrupt_mid_upload()
        denied = []

        def refuse(handler, cmd, arg):
            if cmd == "STAT" and not denied and not Path(handler.fs.ftp2fs(arg)).exists():
                denied.append(arg)
                handler.respond("550 Permission denied")
                return True

        self.hook = refuse
        self.result(4)
        self.assertEqual(len(denied), 1)
        self.assertNotIn(denied[0], self.stores)
        self.assertFalse(self.target.exists())

    def test_restart_checks_each_missing_name_for_a_dangling_link(self):
        self.interrupt_mid_upload()
        changed = []

        def insert(handler, cmd, arg):
            if cmd == "MLST" and not changed and arg.endswith(".jpg"):
                path = Path(handler.fs.ftp2fs(arg))
                if not path.exists():
                    path.symlink_to("../unrelated")
                    changed.append(path)

        self.hook = insert
        self.result(4)
        self.assertEqual(len(changed), 1)
        self.assertTrue(changed[0].is_symlink())
        self.assertFalse((self.site / "unrelated").exists())
        self.assertFalse(self.target.exists())

    def test_restart_wider_than_worker_queue_with_one_login(self):
        # Fill the producer's 4096 slots before worker zero can finish.
        # Recovery must release its scanner before blocking on the queue.
        for i in range(256, 4200):
            path = self.source / f"small {i}.bin"
            path.write_bytes(str(i).encode())
            path.chmod(0o644)
            os.utime(path, (1600000000 + i,) * 2)
        self.interrupt_mid_upload()
        self.one_login = True
        self.result(1)
        self.assertEqual(self.commands["STOR"], 4200)
        self.assertEqual(self.refused, 0)
        self.check_tree()

    @unittest.skipUnless(os.environ.get("MIFTP_LARGE_TESTS") == "1" or os.environ.get("MIFTP_MILLION_TESTS") == "1",
                         "Large upload recovery is opt-in")
    def test_large_upload_recovery(self):
        count = 1_000_000 if os.environ.get("MIFTP_MILLION_TESTS") == "1" else 100_000
        if shutil.disk_usage(self.source).free < count * 12288:
            self.skipTest("Insufficient temporary disk space for two complete trees")
        # Use a separate passive range. Do not modify the host's TCP settings.
        self.handler.passive_ports = range(20000, 20256)
        for i in range(256, count):
            path = self.source / f"{i:06d}.bin"
            path.write_bytes(i.to_bytes(4, "little") * 256)
            path.chmod(0o644)
            os.utime(path, (1600000000 + i,) * 2)
        # Exercise both extremes. A half-full folder checks the cost of
        # reading back many completed files. An early stop puts almost a
        # million still-missing names through the restart path.
        after = 64 if count == 1_000_000 else count // 2
        self.interrupt_mid_upload(timeout=max(180, after // 100), after=after)
        self.command[self.command.index("-j") + 1] = "8"
        started = time.monotonic()
        interrupted = os.environ.get("MIFTP_INTERRUPT_INVENTORY") == "1"
        if interrupted:
            # Reopen the saved queue with normal desktop timeouts and retries.
            # Lose the control channel after every byte is already staged.
            for flag in ("--timeout", "--retries"):
                i = self.command.index(flag)
                del self.command[i:i + 2]
            attempts = self.interrupt_final_check(None, count=count)
        client = self.launch()
        progress = 0
        # Inspect the manifest at most once a second. A million-file
        # journal contains thousands of references to child pages.
        while client.poll() is None and time.monotonic() - started < count / 100:
            row, = read_queue(self.queue)
            if row["outcome"]:
                break
            if len(self.stores) >= progress + count // 10:
                progress = len(self.stores)
                print(f"{progress:,}/{count:,} sent after {time.monotonic() - started:.1f} s", flush=True)
            time.sleep(1)
        else:
            self.fail(f"Interrupted recovery after {len(self.stores):,} stores")
        if row["outcome"] != 1:
            errors = Counter(item.get("error", "")[:90] for item in
                             history_entries(self.queue, row.get("children", []), row.get("parts", []))
                             if item["outcome"] != 1)
            self.fail((row.get("reason"), self.commands, errors.most_common(6)))
        self.assertFalse(row.get("folder_token"))
        self.assertFalse(self.exposed)
        self.assertEqual(self.commands["STOR"], count)
        if interrupted:
            self.assertGreaterEqual(len(attempts), 2)
            self.assertGreater(attempts[1], attempts[0])
            self.assertEqual(self.commands["RNFR"], 1)
            print(f"Recovered after {len(attempts)} final inventories in "
                  f"{time.monotonic() - started:.1f} s", flush=True)
        self.assertEqual(self.commands["RNTO"], 1)
        self.assertEqual(self.commands["RETR"], after)
        self.assertEqual(list(self.site.iterdir()), [self.target])
        self.assertEqual(sum(1 for _ in self.target.iterdir()), count)
        seen = bytearray(count)
        for file in history_entries(self.queue, row.get("children", []), row.get("parts", [])):
            name = file["name"]
            i = int(Path(name).stem.split()[-1])
            self.assertTrue(0 <= i < count and not seen[i])
            seen[i] = 1
            self.assertEqual(file["outcome"], 1)
            self.assertEqual(name, f"frame {i:03d}.jpg" if i < 256 else f"{i:06d}.bin")
            source, target = self.source / name, self.target / name
            self.assertFalse(target.is_symlink())
            self.assertEqual(source.read_bytes(), target.read_bytes(), name)
            self.assertEqual(source.stat().st_mtime_ns, target.stat().st_mtime_ns, name)
        self.assertTrue(all(seen))

    def test_restart_rejects_changed_source_even_with_restored_date(self):
        self.interrupt_mid_upload()
        staged = {Path(name).name for name in self.stores}
        old = next(f for f in self.source.iterdir() if f.name not in staged and f.stat().st_size)
        stamp = old.stat().st_mtime_ns
        new = self.source.parent / "different"
        new.write_bytes(b"Z" * old.stat().st_size)
        os.utime(new, ns=(stamp, stamp))
        new.replace(old)
        self.result(4)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["STOR"], 64)

    def interrupt_publication(self, published=False):
        waiting, release = threading.Event(), threading.Event()

        def block(handler, cmd, arg):
            if cmd == "RNTO" and not waiting.is_set():
                if published:
                    # Simulate a lost 250 response after the server's rename.
                    old, = self.site.iterdir()
                    old.rename(self.target)
                waiting.set()
                release.wait(10)
                handler.close()
                return True

        self.hook = block
        client = self.launch()
        try:
            wait_for(client, waiting.is_set, "pending directory rename")
            stop(client, crash=True)
        finally:
            release.set()
        self.hook = None
        saved, = read_queue(self.queue, children=True)
        self.assertEqual(saved["outcome"], 0)
        self.assertEqual(len(saved["folder_token"]), 64)
        self.assertEqual(len(saved["children"]), 256)
        self.assertEqual(self.commands["STOR"], 256)
        folder, = self.site.iterdir()
        return folder

    def test_restart_uses_the_staged_payloads(self):
        self.interrupt_publication()
        self.result(1)
        self.assertEqual(self.commands["STOR"], 256)
        self.assertLessEqual(self.commands["RETR"], 256)
        self.check_tree()

    def test_restart_rejects_an_unowned_prefix(self):
        draft = self.interrupt_publication()
        other = draft / "frame 101.jpg"
        other.write_bytes((self.source / other.name).read_bytes()[:3])
        self.result(4)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["STOR"], 256)
        self.assertEqual(other.read_bytes(), bytes([101]) * 3)

    def test_restart_after_lost_rename_reply_is_read_only(self):
        self.interrupt_publication(published=True)
        old = self.commands.copy()
        self.result(1)
        for cmd in ("STOR", "APPE", "MFMT", "DELE", "RNFR", "RNTO", "MKD", "RMD"):
            self.assertEqual(self.commands[cmd], old[cmd], cmd)
        self.check_tree()

    def test_restart_refuses_replaced_folder(self):
        draft = self.interrupt_publication()
        draft.rename(self.site / "moved")
        draft.mkdir()
        (draft / "new data").write_bytes(b"keep")
        self.result(4)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["STOR"], 256)
        self.assertEqual((draft / "new data").read_bytes(), b"keep")

    def test_restart_refuses_same_size_replacement(self):
        draft = self.interrupt_publication()
        other = draft / "frame 101.jpg"
        stamp = other.stat().st_mtime_ns
        other.write_bytes(b"X" * other.stat().st_size)
        os.utime(other, ns=(stamp, stamp))
        self.result(4)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands["STOR"], 256)
        self.assertEqual(other.read_bytes(), b"X" * 303)


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    unittest.main()
