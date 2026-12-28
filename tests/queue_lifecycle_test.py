#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Run the desktop with generated queues and a disposable loopback site."""

import hashlib
import json
import logging
import os
from pathlib import Path
import select
import subprocess
import tempfile
import threading
import time
import unittest
import warnings

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

from restart_test import BINARY, stop, wait_for
from scale_test import read_queue, write_paged_queue


class DesktopQueue(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="miftp-lifecycle-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.local, self.remote = root / "local", root / "remote"
        self.queue = root / "config/miftp/queue.json"
        for directory in (self.local, self.remote, self.queue.parent):
            directory.mkdir(parents=True)
        auth = DummyAuthorizer()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            auth.add_anonymous(str(self.remote), perm="elradfmwMT")
        self.interrupt = False
        self.logins = 0
        self.quota_reply = None
        self.interrupt_avbl = False
        self.interrupt_quota = 0
        self.quota_count = 0
        self.after_quota = []
        self.login_probe = None
        self.probes = 0
        self.reads = []
        self.replace_source = None
        self.on_first_read = None
        self.on_range = None
        self.on_file_command = None
        self.after_open = None
        self.after_retr_started = None
        self.before_transfer_reply = None
        self.mlsd_mode = False
        self.overrun_read = 0
        self.interrupt_read = 0
        self.outage_after_reads = 0
        self.refusals = 0
        self.omit_mlsd_dates = False
        self.omit_confirm_date = False
        self.disconnect_confirm = None
        self.malformed_confirm = False
        self.reject_recovery = False
        self.mdtm_confirm = False
        self.relogin_count = 0
        self.legacy_modes = False
        self.no_list = False
        self.no_mlst = False
        self.legacy_mdtm = False
        self.turbo = False
        self.folder_list_only = False
        self.omit_sizes = False
        self.omit_mlsd_unique = False
        self.omit_folder_id = False
        self.folder_mode = False
        self.before_list = None
        self.rejected_list_overlap = None
        self.before_mlsd = None
        self.leaf_log = None
        self.late_mode = False
        self.workers = 2
        self.retry_limit = None
        fixture = self

        class Handler(FTPHandler):
            authorizer = auth

            def respond(self, response, *args, **kwargs):
                if fixture.before_transfer_reply and response.startswith("226 "):
                    fixture.before_transfer_reply()
                return super().respond(response, *args, **kwargs)

            def pre_process_command(self, line, cmd, arg):
                if cmd == "USER":
                    fixture.logins += 1
                    if fixture.reads and fixture.reject_recovery:
                        fixture.relogin_count += 1
                        self.respond("421 Server unavailable.")
                        self.close_when_done()
                        return
                if cmd == fixture.disconnect_confirm and fixture.reads and Path(arg).name == "flat0":
                    fixture.disconnect_confirm = None
                    if fixture.malformed_confirm:
                        # Leave this login open until the client releases it.
                        return self.respond("Malformed MLST reply")
                    self.respond("421 Closing connection.")
                    self.close_when_done()
                    return
                if fixture.outage_after_reads and len(fixture.reads) >= fixture.outage_after_reads:
                    if cmd == "EPSV":
                        return self.close()
                    if cmd == "USER":
                        fixture.refusals += 1
                        self.respond("421 No session available.")
                        self.close_when_done()
                        return
                if getattr(self, "unfinished_quota", False) and cmd != "QUIT":
                    fixture.after_quota.append(cmd)
                if cmd == "XQUOTA":
                    fixture.quota_count += 1
                if (cmd == "AVBL" and fixture.interrupt_avbl) or (
                        cmd == "XQUOTA" and fixture.quota_count == fixture.interrupt_quota):
                    self.unfinished_quota = True
                    return self.respond("350 Waiting for more information.")
                if cmd == "XQUOTA" and fixture.quota_reply:
                    return self.respond(fixture.quota_reply)
                if cmd == "TYPE" and arg == "I":
                    if getattr(self, "binary_set", False):
                        fixture.probes += 1
                        if fixture.login_probe:
                            self.respond(fixture.login_probe)
                            self.close_when_done()
                            return
                    self.binary_set = True
                if self.authenticated and fixture.on_range:
                    if cmd == "ALLOC":
                        size, path = arg.split(" ", 1)
                        with self.fs.open(self.fs.ftp2fs(path), "wb") as out:
                            out.truncate(int(size))
                        return self.respond("200 Allocated.")
                    if cmd in {"PRETR", "PSTOR"}:
                        start, length, path = arg.split(" ", 2)
                        data = fixture.on_range(int(start), int(length), path)
                        if cmd == "PSTOR":
                            self._restart_position = int(start)
                            return self.ftp_STOR(self.fs.ftp2fs(path), mode="r+")
                        if data is None:
                            return self.respond("451 Slice interrupted.")
                        return self.push_dtp_data(data, cmd="RETR")
                return super().pre_process_command(line, cmd, arg)

            def process_command(self, cmd, *args, **kwargs):
                if fixture.leaf_log is not None and cmd in ("MKD", "MLSD", "LIST", "STOR"):
                    fixture.leaf_log.append((self.remote_port, cmd, Path(args[0])))
                if fixture.on_file_command and cmd in ("MLST", "SIZE", "STOR", "RETR", "DELE", "MDTM", "RNTO"):
                    reply = fixture.on_file_command(cmd, Path(args[0]))
                    if isinstance(reply, str):
                        return self.respond(reply)
                    if reply:
                        return self.respond("451 Retry later.")
                return super().process_command(cmd, *args, **kwargs)

            def ftp_FEAT(self, line):
                if fixture.interrupt_avbl:
                    return self.respond("211-Features\r\n AVBL\r\n MLST type*;size*;modify*;unique*;\r\n"
                                        " SIZE\r\n MDTM\r\n EPSV\r\n211 End")
                if fixture.turbo:
                    ranges = " ALLOC\r\n PSTOR\r\n" if fixture.on_range else ""
                    return self.respond("211-Features\r\n TURBO\r\n MLST type*;size*;modify*;unique*;\r\n"
                                        f"{ranges} SIZE\r\n MDTM\r\n EPSV\r\n211 End")
                if fixture.legacy_mdtm:
                    return self.respond("211-Features\r\n SIZE\r\n MDTM\r\n REST STREAM\r\n211 End")
                if fixture.no_mlst:
                    return self.respond("211-Features\r\n SIZE\r\n REST STREAM\r\n211 End")
                if fixture.legacy_modes:
                    date = " MDTM\r\n" if fixture.mdtm_confirm else ""
                    return self.respond(f"211-Features\r\n MLST type*;size*;modify*;\r\n SIZE\r\n{date}211 End")
                return super().ftp_FEAT(line)

            def on_file_received(self, path):
                if fixture.legacy_modes:
                    Path(path).chmod(0o644)

            def ftp_MLST(self, path):
                if not (fixture.omit_folder_id or fixture.folder_mode) or not Path(path).is_dir():
                    return super().ftp_MLST(path)
                facts = self._current_facts
                try:
                    self._current_facts = ([item for item in facts if item != "unique"]
                                           if fixture.omit_folder_id else [*facts, "unix.mode"])
                    return super().ftp_MLST(path)
                finally:
                    self._current_facts = facts

            def ftp_MLSD(self, path):
                if fixture.before_mlsd and fixture.before_mlsd(Path(path)) is True:
                    return self.respond("502 MLSD unavailable.")
                if fixture.mlsd_mode or fixture.omit_mlsd_dates or (fixture.omit_confirm_date and fixture.reads):
                    facts = self._current_facts
                    try:
                        if fixture.mlsd_mode:
                            self._current_facts = [*facts, "unix.mode"]
                        else:
                            self._current_facts = [key for key in facts if key != "modify"]
                        return super().ftp_MLSD(path)
                    finally:
                        self._current_facts = facts
                if not (fixture.omit_sizes or fixture.omit_mlsd_unique):
                    return super().ftp_MLSD(path)
                facts = self._current_facts
                try:
                    self._current_facts = [item for item in facts
                                           if not (fixture.omit_sizes and item == "size")
                                           and not (fixture.omit_mlsd_unique and item == "unique")]
                    return super().ftp_MLSD(path)
                finally:
                    self._current_facts = facts

            def ftp_LIST(self, path):
                if (fixture.rejected_list_overlap is not None and Path(path).name.startswith(".miftp-")
                        and not Path(path).exists()):
                    # Hold the rejected data connection open a little longer than
                    # the reply. A new command here would overtake that close.
                    self.respond("550 No such file or directory.")
                    fixture.rejected_list_overlap.append(bool(select.select([self.socket], [], [], .004)[0]))
                    return
                if fixture.before_list:
                    reply = fixture.before_list(Path(path))
                    if isinstance(reply, str):
                        return self.respond(reply)
                    if reply is not None:
                        return self.push_dtp_data(reply, cmd="LIST")
                if fixture.late_mode and not fixture.reads:
                    return self.push_dtp_data(b"01-01-15  12:00AM                    4 notes\r\n", cmd="LIST")
                if fixture.no_list:
                    return self.respond("502 LIST unavailable")
                if fixture.folder_list_only and not Path(path).is_dir():
                    return self.respond("550 Only folders can be listed.")
                return super().ftp_LIST(path)

            def ftp_RETR(self, path):
                fixture.reads.append(Path(path))
                if len(fixture.reads) == fixture.overrun_read:
                    return self.push_dtp_data(b"more!", cmd="RETR")
                if len(fixture.reads) == fixture.interrupt_read:
                    self.respond("421 Closing connection.")
                    self.close_when_done()
                    return
                if len(fixture.reads) == 1 and fixture.on_first_read:
                    if fixture.on_first_read(Path(path).name) is True:
                        return self.respond('451 Retry later.')
                if fixture.after_open and len(fixture.reads) == fixture.after_open[0]:
                    # A RETR already in progress can outlive the file name.
                    original = Path(path).read_bytes()
                    fixture.after_open[1](Path(path))
                    return self.push_dtp_data(original, isproducer=False, cmd="RETR")
                if Path(path) == fixture.replace_source:
                    fixture.put(Path(path), b"changed", 1_700_000_000)
                    fixture.replace_source = None
                if Path(path).parent.name == "upload-compare":
                    (fixture.local.parent / "comparing").touch()
                result = super().ftp_RETR(path)
                if fixture.after_retr_started:
                    fixture.after_retr_started(Path(path))
                if fixture.interrupt:
                    fixture.interrupt = False
                    fixture.child.kill()
                return result

        server = FTPServer(("127.0.0.1", 0), Handler)
        self.server = server
        self.ca_file = None
        self.port = server.socket.getsockname()[1]
        thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.close_all)
        self.env = dict(os.environ, HOME=str(root), XDG_CONFIG_HOME=str(root / "config"),
                        XDG_CACHE_HOME=str(root / "cache"), XDG_DATA_HOME=str(root / "data"),
                        XDG_RUNTIME_DIR=str(root), SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software",
                        MIFTP_REDUCED_MOTION="1", DBUS_SESSION_BUS_ADDRESS="disabled:")

    def item(self, name, **kwargs):
        row = dict(host="127.0.0.1", port=self.port, user="anonymous",
                   protocol="ftps" if self.ca_file else "ftp",
                   upload=False, local=str(self.local / name), remote="/" + name, size=0,
                   priority=2, paused=False, started=False, outcome=0, verify=True, policy="resume")
        row.update(kwargs)
        return row

    def save(self, *rows):
        self.queue.write_text(json.dumps(dict(version=1, rows=rows)))

    def saved(self):
        return {row["remote"][1:]: row for row in json.loads(self.queue.read_text())["rows"]}

    def start(self):
        retries = [] if self.retry_limit is None else ["--retries", str(self.retry_limit)]
        turbo = [] if self.turbo and self.on_range else ["--no-turbo"]
        tls = ["--ftps", "--ca-file", self.ca_file] if self.ca_file else []
        self.child = subprocess.Popen([BINARY, *tls, "-H", "127.0.0.1", "-P", str(self.port),
                                       "-j", str(self.workers), *turbo, *retries, "gui", "/"], env=self.env)
        self.addCleanup(stop, self.child)

    def finish(self):
        self.start()
        wait_for(self.child, lambda: all(row["outcome"] for row in self.saved().values()),
                 "queue completion")
        stop(self.child)

    def put(self, path, data, modified=1_600_000_000):
        path.write_bytes(data)
        os.utime(path, (modified, modified))

    def legacy_sync(self, mode, compared=None):
        self.legacy_modes = True
        self.put(self.local / "notes", b"home", 1_577_836_800)
        target = self.remote / "notes"
        self.put(target, b"away", 1_420_070_400)
        target.chmod(mode)
        local = dict(path="notes", size=4, dir=False, modified="20200101000000")
        plan = dict(path="notes", local_root=str(self.local), remote_root="/", folders_only=False,
                    local=local, remote=dict(local, modified="20150101000000"))
        if compared is not None:
            plan["remote"]["mode"] = compared
        self.save(self.item("notes", upload=True, size=4, policy="overwrite", plan=plan))
        self.finish()
        return target

    def test_legacy_sync_replacement_keeps_live_permissions(self):
        target = self.legacy_sync(0o600)
        self.assertEqual(self.saved()["notes"]["outcome"], 1)
        self.assertEqual(target.read_bytes(), b"home")
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_legacy_sync_permission_change_during_readback(self):
        self.on_first_read = lambda _: (self.remote / "notes").chmod(0o600)
        target = self.legacy_sync(0o644)
        self.assertTrue(self.reads)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(target.read_bytes(), b"away")
        self.assertEqual(self.saved()["notes"]["outcome"], 4)

    def test_legacy_sync_unreported_permissions_are_optional(self):
        self.no_list = True
        target = self.legacy_sync(0o644)
        self.assertEqual(self.saved()["notes"]["outcome"], 1)
        self.assertEqual(target.read_bytes(), b"home")

    def test_legacy_sync_permissions_appear_after_dispatch(self):
        self.late_mode = True
        target = self.legacy_sync(0o600)
        self.assertTrue(self.reads)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(target.read_bytes(), b"away")
        self.assertEqual(self.saved()["notes"]["outcome"], 4)

    def test_legacy_sync_does_not_refresh_a_known_mode(self):
        target = self.legacy_sync(0o600, compared=0o644)
        self.assertEqual(self.saved()["notes"]["outcome"], 4)
        self.assertEqual(target.read_bytes(), b"away")
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.reads)

    def checked_sync(self, upload, change):
        local, remote = self.local / "folder", self.remote / "folder"
        local.mkdir()
        remote.mkdir()
        self.put(local / "notes", b"home", 1_577_836_800)
        self.put(remote / "notes", b"away", 1_420_070_400)
        (remote / "notes").chmod(0o600)
        source = dict(path="notes", size=4, dir=False, modified="20200101000000",
                      digest=hashlib.sha256(b"home").hexdigest())
        target = dict(source, modified="20150101000000", mode=0o600, digest=hashlib.sha256(b"away").hexdigest())
        plan = dict(path="notes", local_root=str(local), remote_root="/folder", folders_only=False,
                    local=source, remote=target)
        changed = []

        def replace(path):
            changed.append(path)
            if change == "file":
                revision = remote / "revision"
                revision.write_bytes(b"server revision")
                revision.chmod(0o600)
                revision.replace(path)
            else:
                folder = local if change == "local" else remote
                moved = folder.with_name("moved")
                folder.rename(moved)
                folder.symlink_to(moved.name, target_is_directory=True)

        # The stage is verified first. Downloads also read the source for
        # transfer before the two checksum checks.
        self.after_open = (2 if upload else 3, replace)
        self.save(self.item("folder/notes", upload=upload, size=4, policy="overwrite", plan=plan))
        self.finish()
        self.assertEqual(changed, [remote / "notes"])
        self.assertEqual((remote / "notes").read_bytes(), b"server revision" if change == "file" else b"away")
        self.assertEqual((local / "notes").read_bytes(), b"home")
        self.assertEqual(self.saved()["folder/notes"]["outcome"], 4)

    def test_sync_edited_during_final_upload_check(self):
        self.checked_sync(True, "file")

    def test_sync_edited_during_final_download_check(self):
        self.checked_sync(False, "file")

    def test_sync_remote_folder_changes_during_final_check(self):
        self.checked_sync(True, "remote")

    def test_sync_local_folder_changes_during_final_check(self):
        self.checked_sync(False, "local")

    def quit_on_frame(self, message, count):
        root = self.local.parent
        library = root / "probe.so"
        if not library.exists():
            probe = Path(__file__).with_name("queue_startup_ui.c")
            subprocess.run(["cc", "-O2", "-fPIC", "-shared", probe, "-o", library,
                            "-ldl", "-lSDL3"], check=True)
        with tempfile.TemporaryFile() as frames:
            fd = frames.fileno()
            env = dict(self.env, MIFTP_HISTORY_FD=str(fd), MIFTP_HISTORY_ROWS=str(count),
                       MIFTP_QUIT_ON_QUEUE_FRAME=message, LD_PRELOAD=str(library))
            child = subprocess.Popen([BINARY, "-H", "127.0.0.1", "-P", str(self.port),
                                      "-j", "1", "--no-turbo", "gui", "/"],
                                     cwd=root, env=env, pass_fds=[fd])
            try:
                for _ in range(200):
                    try:
                        child.wait(timeout=.1)
                        break
                    except subprocess.TimeoutExpired:
                        self.assertFalse(self.reads, f"Worker started before displaying {message}")
                self.assertEqual(child.poll(), 0, f"Could not close the desktop during {message}")
            finally:
                stop(child, crash=True)
            frames.seek(0)
            self.assertIn(b"quit ", frames.read(), message)
        self.assertFalse(self.reads)
        self.assertFalse(list(self.local.iterdir()))

    def test_quit_during_large_queue_preparation(self):
        # Close the real desktop from a successful read-only frame at each
        # handoff. The next launch must find every job, still unstarted.
        count = 65_536
        write_paged_queue(self.queue, (self.item(f"{i}.txt", size=1) for i in range(count)))
        self.put(self.remote / "0.txt", b"z")
        for message in ("Matching saved transfers…", "Preparing transfers…", "Saving the transfer queue…"):
            self.quit_on_frame(message, count)
            pending = read_queue(self.queue)
            self.assertEqual(len(pending), count)
            # Resume records the stage before dispatch, in case the process
            # dies before its first progress sample. No payload was read.
            staged = message == "Saving the transfer queue…"
            self.assertTrue(all(row["remote"] == f"/{i}.txt" and row["local"] == str(self.local / f"{i}.txt")
                                and not row["outcome"] and row["policy"] == "resume" and row["verify"]
                                and bool(row.get("stage_id")) == staged and bool(row.get("started")) == staged
                                for i, row in enumerate(pending)), message)
            del pending

    def test_quit_while_saving_one_job_with_a_large_offline_backlog(self):
        # A single ready job can still have to journal several sites.
        count = 65_536
        self.put(self.remote / "0.txt", b"z")
        rows = (self.item(f"{i}.txt", size=1, protocol="sftp" if i else "ftp",
                          port=22 if i else self.port) for i in range(count))
        write_paged_queue(self.queue, rows)
        self.quit_on_frame("Saving the transfer queue…", count)
        pending = read_queue(self.queue)
        self.assertEqual(len(pending), count)
        self.assertTrue(all(row["remote"] == f"/{i}.txt" and not row["outcome"]
                            and row["protocol"] == ("sftp" if i else "ftp")
                            and bool(row.get("stage_id")) == (i == 0)
                            for i, row in enumerate(pending)))

    def test_failed_queue_save_never_starts_a_new_stage(self):
        # The old manifest is readable, but the new pages cannot be written.
        # A paused backlog ensures the journal exceeds the inline limit.
        self.put(self.remote / "report", b"untouched")
        self.save(self.item("report", size=9),
                  *(self.item(f"waiting-{i}", paused=True) for i in range(512)))
        original = self.queue.read_bytes()
        blocked = self.queue.with_suffix(".json.parts")
        blocked.write_text("occupied")
        self.quit_on_frame("Queue not saved. Check free space and permissions.", 513)
        self.assertEqual(blocked.read_text(), "occupied")
        self.assertEqual(self.queue.read_bytes(), original)
        blocked.unlink()
        self.start()
        local = self.local / "report"
        wait_for(self.child, local.exists, "download after restoring queue storage")
        self.assertEqual(local.read_bytes(), b"untouched")
        stop(self.child)
        rows = read_queue(self.queue)
        self.assertEqual(len(rows), 513)
        self.assertTrue(all(row["paused"] for row in rows if row["remote"].startswith("/waiting-")))

    def upload_refresh(self, retries, keep_changing):
        name = "report"
        self.put(self.local / name, b"new")
        original = self.remote / name
        sibling = self.remote / "other"
        lists, stores = [], []

        def before_list(path):
            if path == self.remote and original.exists():
                lists.append(path)
                if len(lists) == 1 or keep_changing:
                    self.put(sibling, b"x" * len(lists))

        self.retry_limit = retries
        self.before_list = before_list
        self.on_file_command = lambda cmd, path: stores.append(path) if cmd == "STOR" else None
        self.save(self.item(name, upload=True, policy="newer"))
        self.finish()
        self.assertEqual(self.saved()[name]["outcome"], 1)
        self.assertEqual(original.read_bytes(), b"new")
        self.assertEqual(len(stores), 1)
        self.assertEqual(len(lists), 2 if retries else 1)

    def test_new_upload_selection_reuses_inventory_session(self):
        self.workers = 1
        names = ("alpha", "beta", "gamma")
        for name in names:
            self.put(self.local / name, name.encode())
        self.save(*(self.item(name, upload=True, policy="overwrite", size=len(name), origin=dict(dir=False))
                    for name in names))
        self.finish()
        self.assertEqual(self.logins, 1)  # Browser, scanner and only worker.
        self.assertEqual(self.probes, 1)
        for name in names:
            self.assertEqual(self.saved()[name]["outcome"], 1)
            self.assertEqual((self.remote / name).read_bytes(), name.encode())

    def sparse_upload(self, count=16):
        self.workers = 8
        self.retry_limit = 0
        self.leaf_log = []
        for i in range(count):
            leaf = self.local / "export" / f"group-{i}"
            leaf.mkdir(parents=True)
            self.put(leaf / "notes", leaf.name.encode())
        self.save(self.item("export", upload=True, policy="overwrite"))
        self.finish()
        return self.remote / "export"

    def test_leaf_upload_checks_on_the_transferring_session(self):
        # Each leaf is a new directory with exactly one file. Its checks
        # can overlap discovery of the next sibling on the first session.
        target = self.sparse_upload()
        self.assertEqual(self.saved()["export"]["outcome"], 1)
        for leaf in target.iterdir():
            checks = [(cmd, port) for port, cmd, path in self.leaf_log
                      if (path == leaf and cmd in ("MLSD", "LIST")) or
                      (path.parent == leaf and cmd == "STOR")]
            self.assertEqual([cmd for cmd, _ in checks[:3]], ["MLSD", "LIST", "STOR"])
            self.assertEqual(len({port for _, port in checks[:3]}), 1, (leaf, checks))
            self.assertEqual((leaf / "notes").read_bytes(), leaf.name.encode())
        self.assertEqual(len(list(target.iterdir())), 16)

    def test_leaf_upload_never_stages_past_a_conflict(self):
        def add_file(leaf):
            if leaf.name == "group-3":
                self.put(leaf / "notes", b"new arrival", 1_700_000_000)

        self.before_mlsd = add_file
        target = self.sparse_upload()
        self.assertEqual(self.saved()["export"]["outcome"], 4)
        self.assertEqual((target / "group-3/notes").read_bytes(), b"new arrival")
        self.assertFalse(any(cmd == "STOR" and path.parent.name == "group-3"
                             for _, cmd, path in self.leaf_log))

    def test_leaf_upload_rejects_a_malformed_inventory(self):
        self.before_list = lambda leaf: b"broken record\r\n" if leaf.name == "group-5" else None
        target = self.sparse_upload()
        self.assertEqual(self.saved()["export"]["outcome"], 4)
        self.assertEqual(list((target / "group-5").iterdir()), [])
        self.assertFalse(any(cmd == "STOR" and path.parent.name == "group-5"
                             for _, cmd, path in self.leaf_log))

    def test_leaf_denial_is_final_for_this_inventory_even_with_retries(self):
        self.workers = 8
        self.retry_limit = 2
        self.leaf_log = []
        source = self.local / "export/sub"
        source.mkdir(parents=True)
        self.put(source / "report", b"source")
        refused = []

        def deny(path):
            if path == self.remote / "export/sub":
                refused.append(self.logins)
                return "550 Directory listing denied."

        self.before_list = deny
        self.save(self.item("export", upload=True, policy="overwrite", verify=False))
        self.finish()
        row = self.saved()["export"]
        self.assertEqual(row["outcome"], 4)
        self.assertFalse(row["incomplete_scan"])
        child, = row["children"]
        self.assertEqual((child["name"], child["outcome"]), ("sub/report", 4))
        self.assertEqual(len(refused), 1)
        # Only the final directory refresh needs another session.
        self.assertLessEqual(self.logins, refused[0] + 1)
        self.assertFalse(any(cmd == "STOR" for _, cmd, _ in self.leaf_log))
        self.assertEqual(list((self.remote / "export/sub").iterdir()), [])

    def test_leaf_worker_keeps_transfer_retries_after_valid_inventory(self):
        self.workers = 8
        self.retry_limit = 2
        source = self.local / "export/sub"
        source.mkdir(parents=True)
        self.put(source / "report", b"source")
        attempts = []

        def refuse_once(cmd, path):
            if cmd == "STOR":
                attempts.append(path)
                if len(attempts) == 1:
                    return "451 Temporary storage problem."

        self.on_file_command = refuse_once
        self.save(self.item("export", upload=True, policy="overwrite", verify=False))
        self.finish()
        self.assertEqual(self.saved()["export"]["outcome"], 1)
        self.assertEqual(len(attempts), 2)
        self.assertEqual((self.remote / "export/sub/report").read_bytes(), b"source")
        self.assertFalse(list(self.remote.rglob("*.part")))

    def check_nested_login(self, upload):
        self.workers = 1
        self.retry_limit = 0
        source, target = (self.local, self.remote) if upload else (self.remote, self.local)
        folder = "export/2026/invoices"
        (source / folder).mkdir(parents=True)
        names = ("alpha", "beta", "gamma")
        for name in names:
            self.put(source / folder / name, name.encode())
        self.save(self.item("export", upload=upload, policy="overwrite"))
        self.finish()
        self.assertEqual(self.saved()["export"]["outcome"], 1)
        for name in names:
            self.assertEqual((target / folder / name).read_bytes(), name.encode())
        self.assertEqual(self.logins, 1)

    def test_nested_upload_reuses_scanner(self):
        self.check_nested_login(True)

    def test_nested_download_reuses_scanner(self):
        self.check_nested_login(False)

    def test_download_reuses_login_but_reads_a_fresh_inventory(self):
        self.workers = 1
        self.put(self.remote / "notes", b"data")
        lists = []
        self.before_list = lambda path: lists.append(path)
        self.save(self.item("notes", size=4, policy="overwrite"))
        self.finish()
        self.assertEqual(self.logins, 1)
        self.assertEqual(self.probes, 1)
        self.assertEqual(lists, [self.remote, self.remote])
        self.assertEqual((self.local / "notes").read_bytes(), b"data")
        self.assertEqual(self.saved()["notes"]["outcome"], 1)

    def check_binary_before_inventory(self, folder, expired=False):
        # Refresh metadata after checking the idle login. Otherwise an
        # extra round trip separates the final inspection from the read.
        self.retry_limit = 0
        selected = self.remote / "export"
        if folder:
            selected.mkdir()
            self.put(selected / "guide", b"guide")
        source = selected / "notes" if folder else selected
        self.put(source, b"notes")
        if expired:
            self.login_probe = "421 Idle timeout."
        checks = []
        self.before_list = lambda path: checks.append((path, self.probes))
        self.save(self.item("export", verify=False, policy="overwrite"))
        self.finish()
        expected = [(self.remote, 0), (self.remote, 1)]
        if folder:
            expected.append((selected, 1))
            self.assertEqual((self.local / "export" / "guide").read_bytes(), b"guide")
        self.assertEqual(checks, expected)
        self.assertEqual((self.local / source.relative_to(self.remote)).read_bytes(), b"notes")
        self.assertEqual(self.saved()["export"]["outcome"], 1)

    def test_download_binary_before_inventory_file(self):
        self.check_binary_before_inventory(False)

    def test_download_binary_before_inventory_folder(self):
        self.check_binary_before_inventory(True)

    def test_download_binary_before_inventory_after_expiry(self):
        self.check_binary_before_inventory(True, expired=True)

    def test_incomplete_browser_space_reply_prevents_login_reuse(self):
        self.workers = 1
        self.quota_reply = "350 Waiting for more information."
        self.put(self.remote / "notes", b"data")
        self.save(self.item("notes", size=4, policy="overwrite"))
        self.finish()
        self.assertEqual(self.logins, 2)
        self.assertEqual(self.probes, 0)
        self.assertEqual((self.local / "notes").read_bytes(), b"data")

    def test_incomplete_avbl_prevents_quota_fallback(self):
        self.workers = 1
        self.interrupt_avbl = True
        self.put(self.remote / "notes", b"data")
        self.save(self.item("notes", size=4, policy="overwrite"))
        self.finish()
        self.assertEqual(self.logins, 2)
        self.assertEqual(self.after_quota, [])
        self.assertEqual((self.local / "notes").read_bytes(), b"data")

    def test_incomplete_upload_quota_stops_before_transfer(self):
        self.workers = 1
        self.retry_limit = 0
        self.interrupt_quota = 2  # Browser succeeds, scanner receives the intermediate reply.
        self.put(self.local / "notes", b"data")
        self.save(self.item("notes", upload=True, size=4, policy="overwrite", origin=dict(dir=False)))
        self.finish()
        self.assertGreaterEqual(self.quota_count, 2)
        self.assertEqual(self.after_quota, [])
        self.assertEqual(self.saved()["notes"]["outcome"], 4)
        self.assertFalse(any(self.remote.iterdir()))

    def test_expired_browser_login_falls_back_before_upload(self):
        self.workers = 1
        self.retry_limit = 0
        self.login_probe = "421 Idle timeout."
        self.put(self.local / "notes", b"data")
        self.save(self.item("notes", upload=True, size=4, policy="overwrite"))
        self.finish()
        self.assertEqual(self.logins, 2)
        self.assertEqual(self.probes, 1)
        self.assertEqual((self.remote / "notes").read_bytes(), b"data")
        self.assertEqual(self.saved()["notes"]["outcome"], 1)

    def test_upload_refresh_rechecks_one_concurrent_change(self):
        self.upload_refresh(3, False)

    def test_upload_refresh_bounds_repeated_changes(self):
        self.upload_refresh(3, True)

    def check_service_outage(self, folder, count=7):
        self.workers = self.retry_limit = 1
        self.outage_after_reads = 2  # First file and its verification finish.
        names = [f"file-{i}" for i in range(count)]
        source = self.remote / "folder" if folder else self.remote
        source.mkdir(exist_ok=True)
        for name in names:
            self.put(source / name, name.encode())
        if folder:
            self.save(self.item("folder", policy="overwrite", origin=dict(dir=True)))
        else:
            self.save(*(self.item(name, policy="overwrite", size=len(name), origin=dict(dir=False))
                        for name in names))
        self.start()

        def stopped():
            if self.refusals > 5:
                return True
            try:
                return all(row["outcome"] for row in read_queue(self.queue))
            except FileNotFoundError:
                return False  # A new manifest replaced this page while reading.

        wait_for(self.child, stopped, "outage report")
        stop(self.child)
        saved = {row["remote"][1:]: row for row in read_queue(self.queue, children=True)}
        self.assertGreater(self.refusals, 0)
        self.assertLessEqual(self.refusals, 5)
        if folder:
            self.assertEqual(saved["folder"]["outcome"], 4)
            self.assertEqual(saved["folder"]["reason"], "FTP service unavailable after repeated 421 replies")
            results = {child["name"]: child["outcome"] for child in saved["folder"]["children"]}
            self.assertIn(0, results.values())
        else:
            self.assertTrue(any(row["reason"] == "FTP service unavailable after repeated 421 replies"
                                for row in saved.values()))
            results = {name: row["outcome"] for name, row in saved.items()}
            self.assertNotIn(0, results.values())
        self.assertCountEqual(results, names)
        self.assertEqual([name for name in names if results[name] == 1], [self.reads[0].name])
        self.assertEqual(len(self.reads), 2)
        self.assertTrue(all(code in (0, 1, 4) for code in results.values()))

    def test_service_outage_keeps_unfinished_files(self):
        self.check_service_outage(False)

    def test_service_outage_keeps_unfinished_children(self):
        self.check_service_outage(True)

    @unittest.skipUnless(os.environ.get("MIFTP_LARGE_TESTS") == "1", "large queue test")
    def test_service_outage_during_folder_discovery(self):
        # Missing MLSD dates keep the scanner reserved for MDTM until
        # worker zero takes over the connection at the ready queue limit.
        self.omit_mlsd_dates = True
        self.check_service_outage(True, 4100)

    def test_download_selection_reuses_its_single_session(self):
        self.workers = 1
        names = ("alpha", "beta", "gamma")
        for name in names:
            self.put(self.remote / name, name.encode())
        self.save(*(self.item(name, policy="overwrite", size=len(name), origin=dict(dir=False))
                    for name in names))
        self.finish()
        self.assertEqual(self.logins, 1)
        for name in names:
            self.assertEqual(self.saved()[name]["outcome"], 1)
            self.assertEqual((self.local / name).read_bytes(), name.encode())

    def test_download_selection_does_not_expand_changed_files(self):
        self.put(self.remote / "alpha", b"data")
        (self.remote / "beta").mkdir()
        self.put(self.remote / "beta/child", b"late")
        self.save(*(self.item(name, policy="overwrite", size=4, origin=dict(dir=False))
                    for name in ("alpha", "beta")))
        self.finish()
        self.assertEqual(self.saved()["alpha"]["outcome"], 1)
        self.assertEqual(self.saved()["beta"]["outcome"], 4)
        self.assertEqual((self.local / "alpha").read_bytes(), b"data")
        self.assertFalse((self.local / "beta").exists())

    def test_upload_refresh_respects_zero_retries(self):
        self.upload_refresh(0, False)

    def test_upload_creates_only_new_children_of_listed_parent(self):
        folder = self.remote / "team/reports"
        folder.mkdir(parents=True)
        (self.local / "new/inner").mkdir(parents=True)
        self.put(self.local / "new/inner/file", b"report")
        self.leaf_log = []
        self.save(self.item("new", remote="/team/reports/new", upload=True, policy="overwrite"))
        self.finish()
        self.assertEqual(self.saved()["team/reports/new"]["outcome"], 1)
        self.assertEqual((folder / "new/inner/file").read_bytes(), b"report")
        self.assertEqual([path for _, cmd, path in self.leaf_log if cmd == "MKD"],
                         [folder / "new", folder / "new/inner"])

    def test_upload_does_not_recreate_removed_parent(self):
        folder = self.remote / "team/reports"
        folder.mkdir(parents=True)
        self.put(self.local / "file", b"report")

        def before_list(path):
            if path == folder:
                # Complete the empty preflight view as the parent disappears.
                self.before_list = None
                folder.rmdir()
                return b""

        self.before_list = before_list
        self.leaf_log = []
        self.save(self.item("file", remote="/team/reports/file", upload=True, policy="overwrite"))
        self.finish()
        self.assertEqual(self.saved()["team/reports/file"]["outcome"], 4)
        self.assertFalse(folder.exists())
        self.assertFalse(any(cmd in ("MKD", "STOR") for _, cmd, _ in self.leaf_log))

    def upload_root_race(self, change, empty=False):
        folder = self.remote / "tree"
        source = self.local / "tree"
        source.mkdir()
        if not empty:
            self.put(source / "report", b"upload", 1_750_000_000)
        if change != "appeared":
            folder.mkdir()
        calls, stores = [], []

        def before_list(path):
            if path == self.remote:
                calls.append(path)
                if len(calls) == 2:
                    # Return the preflight snapshot while swapping its
                    # directory. The next check sees a different inode.
                    if change != "appeared":
                        folder.rename(self.local / "original")
                    if change != "removed":
                        folder.mkdir()
                        self.put(folder / "other", b"unrelated")
                        if change == "replaced" and not empty:
                            self.put(folder / "report", b"existing")
                    return b"" if change == "appeared" else b"drwxr-xr-x 1 user group 0 Jun 6 12:34 tree\r\n"

        self.before_list = before_list
        self.on_file_command = lambda cmd, path: stores.append(path) if cmd == "STOR" else None
        self.save(self.item("tree", upload=True, policy="newer"))
        self.finish()
        self.assertGreaterEqual(len(calls), 2)
        if change == "removed":
            self.assertFalse(folder.exists())
        else:
            self.assertEqual((folder / "other").read_bytes(), b"unrelated")
            if change == "replaced" and not empty:
                self.assertEqual((folder / "report").read_bytes(), b"existing")
            else:
                self.assertFalse((folder / "report").exists())
        self.assertEqual(self.saved()["tree"]["outcome"], 4)
        self.assertEqual(stores, [])

    def test_upload_root_rejects_replaced_directory(self):
        self.upload_root_race("replaced")

    def test_upload_root_rejects_appearing_directory(self):
        self.upload_root_race("appeared")

    def test_upload_root_rejects_missing_directory(self):
        self.upload_root_race("removed")

    def test_upload_root_guards_empty_folder(self):
        self.upload_root_race("replaced", empty=True)

    def check_observed_upload(self, change):
        name = "report"
        target = self.remote / name
        self.put(self.local / name, b"new version", 1_750_000_000)
        if change != "appeared":
            self.put(target, b"original")
        replacement = b"exchange" if change == "identity" else b"older replacement"
        scans = []
        stores = []

        def before_mlsd(path):
            if path == self.remote:
                scans.append(path)
                if len(scans) == 3:
                    if change == "identity":
                        # Keep the old inode alive and preserve size and mtime.
                        target.rename(self.local / "previous")
                    self.put(target, replacement)

        self.before_mlsd = before_mlsd
        self.on_file_command = lambda cmd, path: stores.append(path) if cmd == "STOR" else None
        self.save(self.item(name, upload=True, policy="newer", verify_existing=True))
        self.finish()
        self.assertGreaterEqual(len(scans), 3)
        self.assertEqual(target.read_bytes(), replacement)
        self.assertEqual(self.saved()[name]["outcome"], 4)
        self.assertEqual(stores, [])
        self.assertNotIn(target, self.reads)

    def test_upload_cache_checks_an_appearing_target_before_discovery(self):
        self.check_observed_upload("appeared")

    def test_upload_cache_checks_a_target_replaced_before_discovery(self):
        self.check_observed_upload("replaced")

    def test_upload_cache_checks_unique_before_discovery(self):
        self.check_observed_upload("identity")

    def check_live_upload_identity(self, recovered):
        names = ("report",) if recovered else ("report", "chart")
        for name in names:
            self.put(self.local / name, b"new version", 1_750_000_000)
            self.put(self.remote / name, b"original")
        changed = self.remote / "report"
        commands = []

        def on_command(cmd, path):
            if cmd == "MDTM" and path == changed and (cmd, path) not in commands:
                # Swap after discovery, before the first digest. Both
                # readbacks would otherwise agree on the replacement.
                changed.rename(self.local / "previous")
                self.put(changed, b"exchange")
            commands.append((cmd, path))

        self.on_file_command = on_command
        self.save(*(self.item(name, upload=True, size=11, policy="newer", verify_existing=True,
                              started=recovered, stage_id="123-456" if recovered else "") for name in names))
        self.finish()
        self.assertIn(("MDTM", changed), commands)
        self.assertNotIn(("RNTO", changed), commands)
        self.assertEqual(changed.read_bytes(), b"exchange")
        self.assertEqual(self.saved()["report"]["outcome"], 4)
        if not recovered:
            self.assertEqual((self.remote / "chart").read_bytes(), b"new version")
            self.assertEqual(self.saved()["chart"]["outcome"], 1)

    def test_shared_discovery_keeps_identity_through_publication(self):
        self.check_live_upload_identity(False)

    def test_recovery_keeps_identity_through_publication(self):
        self.check_live_upload_identity(True)

    def check_fresh_download_retry(self, change=None):
        # The first RETR is refused. The next login must not publish
        # different bytes with the original source's modification time.
        self.retry_limit = 1
        self.workers = 1
        self.omit_mlsd_dates = change in ("date", "during")
        self.legacy_modes = change == "no-mdtm"

        def interrupt(name):
            if change == "identity":
                swap = self.remote / "replacement"
                self.put(swap, b"edit")
                swap.replace(self.remote / name)
            elif change and change != "during":
                self.put(self.remote / name, b"edit", 1_700_000_000)
            return True

        def edit_on_retry(cmd, path):
            if cmd == "RETR" and self.reads and self.reads[0] == path:
                self.put(path, b"edit", 1_700_000_000)

        self.on_first_read = interrupt
        if change == "during":
            self.on_file_command = edit_on_retry
        names = ("report", "sibling")
        for name in names:
            self.put(self.remote / name, b"same")
        self.save(*(self.item(name, size=4, origin=dict(dir=False), verify=False, policy="overwrite") for name in names))
        self.finish()
        self.assertTrue(self.reads)
        for name in names:
            source, target = self.remote / name, self.local / name
            if change and source == self.reads[0]:
                self.assertEqual(self.saved()[name]["outcome"], 4)
                self.assertFalse(target.exists())
                self.assertEqual(self.reads.count(source), 2 if change == "during" else 1)
            else:
                self.assertEqual(self.saved()[name]["outcome"], 1)
                self.assertEqual(target.read_bytes(), b"same")
                self.assertEqual(target.stat().st_mtime_ns, source.stat().st_mtime_ns)
                self.assertEqual(self.reads.count(source), 2 if source == self.reads[0] else 1)
        self.assertFalse(list(self.local.glob(".miftp-*.part")))

    def test_fresh_download_retry_checks_mdtm(self):
        self.check_fresh_download_retry("date")

    def test_fresh_download_retry_checks_mlsd_without_mdtm(self):
        self.check_fresh_download_retry("no-mdtm")

    def test_fresh_download_retry_checks_again_before_publication(self):
        self.check_fresh_download_retry("during")

    def test_fresh_download_retry_checks_identity(self):
        self.check_fresh_download_retry("identity")

    def test_fresh_download_retry_keeps_unchanged_file(self):
        self.check_fresh_download_retry()

    def recovered_download_identity(self, *names):
        # A successful RETR can still refer to a file that has since been
        # replaced. Preserve every visible fact except the server's Unique.
        for name in names:
            self.put(self.local / name, b"same")
            self.put(self.remote / name, b"same")

        def replace(path):
            swap = path.with_name("replacement")
            self.put(swap, b"edit")
            swap.replace(path)

        self.after_open = (1, replace)
        self.save(*(self.item(name, started=True, size=4, origin=dict(dir=False)) for name in names))
        self.finish()
        self.assertCountEqual(self.reads, [self.remote / name for name in names])
        for name in names:
            changed = self.remote / name == self.reads[0]
            self.assertEqual((self.local / name).read_bytes(), b"same")
            self.assertEqual((self.remote / name).read_bytes(), b"edit" if changed else b"same")
            self.assertEqual(self.saved()[name]["outcome"], 4 if changed else 2)

    def test_recovered_download_checks_unique_after_direct_read(self):
        self.recovered_download_identity("one")

    def test_recovered_download_checks_unique_after_indexed_read(self):
        self.legacy_modes = True
        self.recovered_download_identity("one", "two")

    def check_recovered_matches(self, upload, malformed=False):
        self.legacy_modes = True
        names = [f"flat{i}" for i in range(24)]
        for name in names:
            self.put(self.remote / name, b"same")
            self.put(self.local / name, b"same")
        checks = []

        def listing(path):
            if self.reads:
                checks.append(len(self.reads))
                if malformed:
                    return b"-rw-r--r-- 1 ftp ftp 4 Jan 01 2020 flat0\r\nbad line\r\n"
                # Only one of the paired views sees the new size.
                (self.remote / names[0]).write_bytes(b"replaced")

        self.before_list = listing
        self.save(*(self.item(name, started=True, upload=upload, size=4, origin=dict(dir=False)) for name in names))
        self.finish()
        self.assertCountEqual(self.reads, [self.remote / name for name in names])
        self.assertEqual(checks[0], len(names))
        self.assertLessEqual(len(checks), 2)  # One additional pane refresh on upload.
        results = self.saved()
        for name in names:
            self.assertEqual((self.local / name).read_bytes(), b"same")
            self.assertEqual(results[name]["outcome"], 4 if malformed or name == names[0] else 2)

    def test_recovered_upload_confirms_matches_after_reads(self):
        self.check_recovered_matches(True)

    def test_recovered_download_confirms_matches_after_reads(self):
        self.check_recovered_matches(False)

    def test_recovered_download_rejects_malformed_confirmation(self):
        self.check_recovered_matches(False, malformed=True)

    def check_recovered_confirmation(self, scenario):
        self.legacy_modes = True
        self.no_list = self.mlsd_mode = scenario == "mlsd"
        if scenario.startswith("disconnect"):
            self.interrupt_read = 1 if scenario.endswith("first") else 4
        if scenario.startswith("overrun"):
            self.overrun_read = 1 if scenario.endswith("first") else 4
        self.retry_limit = 1
        self.omit_confirm_date = scenario.startswith("date")
        self.mdtm_confirm = scenario == "date_mdtm"
        self.reject_recovery = scenario == "date_offline"
        if self.omit_confirm_date and scenario != "date":
            self.disconnect_confirm = "MDTM" if self.mdtm_confirm else "MLST"
        names = [f"flat{i}" for i in range(6)]
        for name in names:
            self.put(self.remote / name, b"same")
            self.put(self.local / name, b"same")
        self.save(*(self.item(name, started=True, size=4, origin=dict(dir=False)) for name in names))
        self.finish()
        results = self.saved()
        self.assertIsNone(self.disconnect_confirm, "The server never received the fallback probe")
        if self.reject_recovery:
            self.assertGreater(self.relogin_count, 0)
            self.assertLessEqual(self.relogin_count, 2)
        for i, name in enumerate(names):
            self.assertEqual((self.local / name).read_bytes(), b"same")
            self.assertEqual((self.remote / name).read_bytes(), b"same")
            interrupted = 1 if scenario.startswith("date_") else self.interrupt_read or self.overrun_read
            failed = self.reject_recovery or i + 1 == interrupted
            self.assertEqual(results[name]["outcome"], 4 if failed else 2, results[name])
        self.assertCountEqual(self.reads, [self.remote / name for name in names])

    def test_recovered_confirmation_without_list(self):
        self.check_recovered_confirmation("mlsd")

    def test_recovered_confirmation_falls_back_to_mlst_timestamp(self):
        self.check_recovered_confirmation("date")

    def test_recovered_confirmation_after_mlst_disconnect(self):
        self.check_recovered_confirmation("date_disconnect")

    def test_recovered_confirmation_releases_failed_ftps_login(self):
        from pyftpdlib.handlers import TLS_FTPHandler
        from secure_test import tls_pair

        self.malformed_confirm = True
        self.ca_file, key = tls_pair(self.local.parent, "loopback")

        class SecureHandler(self.server.handler, TLS_FTPHandler):
            certfile = str(self.ca_file)
            keyfile = str(key)
            tls_control_required = tls_data_required = True

        self.server.handler = SecureHandler
        self.server.max_cons_per_ip = 1
        self.check_recovered_confirmation("date_disconnect")

    def test_recovered_confirmation_after_mdtm_disconnect(self):
        self.check_recovered_confirmation("date_mdtm")

    def test_recovered_confirmation_bounds_connection_attempts(self):
        self.check_recovered_confirmation("date_offline")

    def test_recovered_confirmation_after_lost_session(self):
        self.check_recovered_confirmation("disconnected")

    def test_recovered_confirmation_after_first_disconnect(self):
        self.check_recovered_confirmation("disconnect_first")

    def test_recovered_confirmation_after_first_overrun(self):
        self.check_recovered_confirmation("overrun_first")

    def test_recovered_confirmation_after_midway_overrun(self):
        self.check_recovered_confirmation("overrun")

    def rejected_inventory(self, joined):
        # Discarding a failed snapshot and retrying it on the second
        # path would approve an older substitute as the new target.
        names = ("report", "chart")
        for name in names:
            self.put(self.local / name, b"new version", 1_750_000_000)
            self.put(self.remote / name, b"original")
        changed = self.remote / "chart"
        calls = []
        stores = []

        def before_list(path):
            if path == self.remote:
                calls.append(path)
                if len(calls) == 3:  # Initial pane, preflight, shared discovery.
                    self.put(changed, b"older replacement")
                    if joined:
                        return (b"-rw-r--r-- 1 user group 8 Jun 6 12:34 report\r\n"
                                b"-rw-r--r-- user group8 Jun 6 12:34 chart\r\n")
                    return b"not a listing\r\n"

        self.before_list = before_list
        self.on_file_command = lambda cmd, path: stores.append(path) if cmd == "STOR" else None
        self.save(*(self.item(name, upload=True, policy="newer", verify_existing=True) for name in names))
        self.finish()
        self.assertGreaterEqual(len(calls), 3)
        self.assertEqual(changed.read_bytes(), b"older replacement")
        self.assertEqual(self.saved()["chart"]["outcome"], 4)
        self.assertNotIn(changed, self.reads)
        if not joined:
            self.assertEqual((self.remote / "report").read_bytes(), b"original")
            self.assertEqual(self.saved()["report"]["outcome"], 4)
            self.assertEqual(stores, [])

    def test_upload_cache_never_rereads_a_failed_snapshot_for_the_next_name(self):
        self.rejected_inventory(False)

    def test_upload_cache_retains_failed_joined_size_check(self):
        self.rejected_inventory(True)

    def upload_listing_race(self, names, change, expected):
        # The browser takes the first snapshot. Alter the next view
        # after the upload scanner has read MLSD and before it sees LIST.
        listings = []

        def before_list(path):
            if path == self.remote:
                listings.append(path)
                if len(listings) == 2:
                    change()

        self.before_list = before_list
        for name in names:
            self.put(self.local / name, b"new version", 1_750_000_000)
            self.put(self.remote / name, b"original")
        self.save(*(self.item(name, upload=True, policy="newer", verify_existing=True) for name in names))
        self.finish()
        self.assertGreaterEqual(len(listings), 2)
        rows = self.saved()
        for name in names:
            self.assertEqual(rows[name]["outcome"], expected, rows)
            if expected == 1:
                self.assertEqual((self.remote / name).read_bytes(), b"new version")
                self.assertEqual(self.reads.count(self.remote / name), 3)
        return rows

    def check_recovered_stage_edit(self, moment, present, same_size=False, changed_date=False, inplace=False):
        skipping = moment == "skip"
        row = self.item("notes", upload=True, policy="newer" if skipping else "resume",
                        started=not skipping, size=6, stage_id="123-456")
        self.put(self.local / "notes", b"source")
        target = self.remote / "notes"
        if skipping:
            self.put(target, b"recent", 1_700_000_000)
        key = f"123-456/true\0{row['local']}\0{row['remote']}"
        stage = self.remote / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part")
        if present:
            self.put(stage, b"sou")
        scans, commands = [], []
        draft = b"new" if same_size else b"draft++"

        def edit():
            if inplace:
                self.put(stage, draft)
                return
            replacement = self.remote / "draft"
            # On a LIST-only site the replacement has the same byte count,
            # but its date differs even at the resolution shown by LIST.
            self.put(replacement, draft, 1_650_000_000 if changed_date else 1_600_000_000)
            replacement.replace(stage)

        def on_list(path):
            scans.append(path)
            # The first view belongs to the pane, the second to preflight.
            if moment == "cache" and len(scans) == 3:
                edit()
                self.omit_mlsd_unique = False

        def on_command(cmd, path):
            if moment == "probe" and (cmd, path) == ("MLST", stage) and (cmd, path) not in commands:
                edit()
            if moment == "skip" and (cmd, path) == ("MDTM", target):
                edit()
            commands.append((cmd, path))

        self.before_mlsd = on_list
        self.on_file_command = on_command
        self.before_list = lambda path: commands.append(("LIST", path))
        self.save(row)
        self.finish()
        self.assertNotIn(("STOR", stage), commands)
        self.assertNotIn(("DELE", stage), commands)
        self.assertEqual(stage.read_bytes(), draft)
        if skipping:
            self.assertEqual(target.read_bytes(), b"recent")
        else:
            self.assertFalse(target.exists())
        if skipping and not present:
            self.assertFalse(any(path == stage for _, path in commands), commands)
            self.assertEqual(self.saved()["notes"]["outcome"], 2)
        else:
            self.assertEqual(self.saved()["notes"]["outcome"], 4)

    def test_recovered_upload_checks_partial_between_inventories(self):
        self.check_recovered_stage_edit("cache", True)

    def test_recovered_upload_rejects_appearing_partial_between_inventories(self):
        self.check_recovered_stage_edit("cache", False)

    def test_recovered_upload_checks_partial_before_first_probe(self):
        self.check_recovered_stage_edit("probe", True)

    def test_recovered_upload_rejects_appearing_partial_before_first_probe(self):
        self.check_recovered_stage_edit("probe", False)

    def test_recovered_upload_checks_partial_identity_before_first_probe(self):
        self.check_recovered_stage_edit("probe", True, same_size=True)

    def test_recovered_upload_checks_a_prefix_before_unique_appears_on_mlst(self):
        self.omit_mlsd_unique = True
        self.check_recovered_stage_edit("probe", True, same_size=True)

    def test_recovered_upload_checks_a_prefix_before_unique_appears_in_cache(self):
        self.omit_mlsd_unique = True
        self.check_recovered_stage_edit("cache", True, same_size=True)

    def test_newer_skip_keeps_a_draft_when_only_mlst_reports_unique(self):
        self.omit_mlsd_unique = True
        self.check_recovered_stage_edit("skip", True, same_size=True)

    def test_newer_skip_keeps_same_size_legacy_draft(self):
        self.legacy_mdtm = True
        self.check_recovered_stage_edit("skip", True, same_size=True, changed_date=True)

    def test_newer_skip_keeps_legacy_draft_with_identical_list_fields(self):
        self.legacy_mdtm = True
        self.check_recovered_stage_edit("skip", True, same_size=True)

    def test_newer_skip_preserves_in_place_edit_with_unchanged_facts(self):
        self.check_recovered_stage_edit("skip", True, same_size=True, inplace=True)

    def test_recovered_upload_preserves_in_place_edit_with_unchanged_facts(self):
        self.check_recovered_stage_edit("probe", True, same_size=True, inplace=True)

    def test_newer_skip_preserves_replaced_stage(self):
        self.check_recovered_stage_edit("skip", True)

    def test_newer_skip_avoids_probing_absent_stage(self):
        self.check_recovered_stage_edit("skip", False)

    def check_reused_prefix_after_change(self, moment, empty_stage=False, folder_only=False):
        self.workers = 1
        self.retry_limit = 0
        self.no_mlst = moment == "read"
        row = self.item("notes", upload=True, policy="resume", size=6, stage_id="123-456")
        self.put(self.local / "notes", b"source")
        target = self.remote / "notes"
        key = f"123-456/true\0{row['local']}\0{row['remote']}"
        stage = self.remote / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part")
        if moment == "size":
            self.put(target, b"old", 1_500_000_000)
            if empty_stage:
                # This checkpoint must be discarded before restarting.
                self.put(stage, b"")
            if folder_only:
                # The server accepts LIST on directories only and omits
                # dotfiles. MLST can still identify the newly arrived file.
                self.folder_list_only = True
                visible = b"-rw-r--r-- 1 ftp ftp 3 Jul 14 2017 notes\r\n"
                self.before_list = lambda path: visible if path == self.remote and stage.exists() else None
        else:
            self.put(stage, b"sou")
        commands, replacements = [], []

        def replace(path):
            replacement = self.remote / "draft"
            self.put(replacement, b"new")
            replacement.replace(path)
            replacements.append(path)

        def on_file(cmd, path):
            commands.append((cmd, path))
            # The private name was absent when the worker inspected it.
            # A later SIZE checks whether the original can supply a prefix.
            if moment == "size" and (cmd, path) == ("SIZE", target) and not replacements:
                replace(stage)
            # MLSD reported Unique, but the per-file reply omits it.
            if moment == "identity" and (cmd, path) == ("MLST", stage):
                if not replacements:
                    replace(stage)
                return f"250-Listing\r\n type=file;size=3;modify=20200913122640; /{stage.name}\r\n250 End"

        if moment == "read":
            # LIST omits dotfiles in the directory. RETR still reads
            # the original bytes after the name moves to a new file.
            self.before_list = lambda path: b"" if path == self.remote and stage.exists() else None
            self.after_open = (1, replace)
        self.on_file_command = on_file
        self.save(row)
        self.finish()
        self.assertEqual(replacements, [stage])
        self.assertNotIn(("STOR", stage), commands)
        self.assertEqual(commands.count(("DELE", stage)), int(empty_stage))
        if empty_stage:
            self.assertLess(commands.index(("DELE", stage)), commands.index(("SIZE", target)))
        self.assertEqual(stage.read_bytes(), b"new")
        if moment == "size":
            self.assertEqual(target.read_bytes(), b"old")
        else:
            self.assertFalse(target.exists())
        self.assertEqual(self.saved()["notes"]["outcome"], 4)

    def test_hidden_partial_replaced_during_read(self):
        self.check_reused_prefix_after_change("read")

    def test_recovered_partial_loses_identity_on_stat(self):
        self.check_reused_prefix_after_change("identity")

    def test_recovered_partial_arrives_during_original_size_check(self):
        self.check_reused_prefix_after_change("size")

    def test_recovered_partial_reappears_after_empty_checkpoint_cleanup(self):
        self.check_reused_prefix_after_change("size", empty_stage=True)

    def test_recovered_partial_appears_on_folder_only_server(self):
        self.check_reused_prefix_after_change("size", folder_only=True)

    def check_hidden_partial(self, data):
        # This server has MLST but its LIST of a directory omits dotfiles.
        self.before_mlsd = lambda _: True
        row = self.item("notes", upload=True, size=6, started=True, stage_id="123-456")
        self.put(self.local / "notes", b"source")
        key = f"123-456/true\0{row['local']}\0{row['remote']}"
        stage = self.remote / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part")
        self.put(stage, data)
        target = self.remote / "notes"
        commands = []
        self.on_file_command = lambda cmd, path: commands.append((cmd, path))
        self.before_list = lambda path: b"" if path == self.remote and stage.exists() else None
        self.save(row)
        self.finish()
        self.assertIn(("RETR", stage), commands)
        if data == b"sou":
            self.assertEqual(self.saved()["notes"]["outcome"], 1)
            self.assertLess(commands.index(("RETR", stage)), commands.index(("STOR", stage)))
            self.assertEqual(target.read_bytes(), b"source")
            self.assertFalse(stage.exists())
        else:
            self.assertEqual(self.saved()["notes"]["outcome"], 4)
            self.assertNotIn(("STOR", stage), commands)
            self.assertNotIn(("DELE", stage), commands)
            self.assertEqual(stage.read_bytes(), data)
            self.assertFalse(target.exists())

    def test_hidden_partial_resumes_after_matching_prefix(self):
        self.check_hidden_partial(b"sou")

    def test_resume_preserves_hard_linked_backup(self):
        row = self.item("report", upload=True, size=6, started=True, stage_id="123-456")
        self.put(self.local / "report", b"source")
        key = f"123-456/true\0{row['local']}\0{row['remote']}"
        stage = self.remote / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part")
        backup = self.remote / "backup"
        self.put(backup, b"sou")
        stage.hardlink_to(backup)
        commands = []
        self.on_file_command = lambda cmd, path: commands.append((cmd, path))
        self.save(row)
        self.finish()
        self.assertEqual(backup.read_bytes(), b"sou")
        self.assertTrue(stage.samefile(backup))
        self.assertFalse((self.remote / "report").exists())
        self.assertEqual(self.saved()["report"]["outcome"], 4)
        self.assertNotIn(("STOR", stage), commands)
        self.assertNotIn(("DELE", stage), commands)

    def test_oversized_checkpoint_is_left_intact(self):
        row = self.item("report", upload=True, size=6, started=True, stage_id="123-456")
        self.put(self.local / "report", b"source")
        key = f"123-456/true\0{row['local']}\0{row['remote']}"
        stage = self.remote / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part")
        self.put(stage, b"unrelated material")
        commands = []
        self.on_file_command = lambda cmd, path: commands.append((cmd, path))
        self.save(row)
        self.finish()
        self.assertNotIn(("STOR", stage), commands)
        self.assertNotIn(("DELE", stage), commands)
        self.assertEqual(stage.read_bytes(), b"unrelated material")
        self.assertFalse((self.remote / "report").exists())
        self.assertEqual(self.saved()["report"]["outcome"], 4)

    def test_hidden_partial_keeps_an_unrelated_draft(self):
        self.check_hidden_partial(b"new")

    def check_recovered_joined_size(self, pair, directory=False, policy="resume"):
        row = self.item("report", upload=True, size=0 if directory else 6,
                        started=policy == "resume", stage_id="123-456", policy=policy)
        if directory:
            (self.local / "report").mkdir()
            entry = self.remote / "existing"
        else:
            self.put(self.local / "report", b"source")
            key = f"123-456/true\0{row['local']}\0{row['remote']}"
            entry = self.remote / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part")
        self.put(entry, b"sour")
        entry.chmod(0o644)
        calls = []
        commands = []

        def change(path):
            if path == self.remote:
                calls.append(path)
                if len(calls) == pair:
                    # MLSD and a joined LIST field suggest 4 bytes, but the
                    # current file is larger. Only SIZE can confirm the row.
                    self.put(entry, b"unrelated")
                    return f"-rw-r--r-- user group4 Jun 6 12:34 {entry.name}\r\n".encode()

        self.before_list = change
        self.on_file_command = lambda cmd, path: commands.append((cmd, path))
        self.save(row)
        self.finish()
        self.assertGreaterEqual(len(calls), pair)
        self.assertIn(("SIZE", entry), commands)
        self.assertNotIn(("DELE", entry), commands)
        self.assertNotIn(("STOR", entry), commands)
        self.assertEqual(entry.read_bytes(), b"unrelated")
        self.assertFalse((self.remote / "report").exists())
        self.assertEqual(self.saved()["report"]["outcome"], 4)

    def test_recovered_upload_confirms_joined_stage_size_at_preflight(self):
        self.check_recovered_joined_size(2)

    def test_recovered_upload_confirms_joined_stage_size_at_cache_load(self):
        self.check_recovered_joined_size(3)

    def test_recovered_directory_confirms_complete_inventory_at_preflight(self):
        self.check_recovered_joined_size(2, directory=True)

    def check_turbo_recovery(self, changed):
        self.turbo = True
        content = b"x" * (9 * 1024 * 1024)
        row = self.item("notes", upload=True, policy="overwrite", size=len(content), stage_id="123-456")
        self.put(self.local / "notes", content)
        key = f"123-456/true\0{row['local']}\0{row['remote']}"
        stage = self.remote / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part")
        self.put(stage, b"xx")
        target = self.remote / "notes"
        ranges = []
        touched = []
        self.on_range = lambda start, length, path: ranges.append((start, length))

        def check(cmd, path):
            if changed and not touched and cmd == "MLST" and path == target:
                self.put(stage, b"new draft")
                touched.append(path)

        self.on_file_command = check
        self.save(row)
        self.finish()
        if changed:
            self.assertEqual(touched, [target])
            self.assertEqual(self.saved()["notes"]["outcome"], 4)
            self.assertEqual(stage.read_bytes(), b"new draft")
            self.assertFalse(target.exists())
            self.assertFalse(ranges)
        else:
            self.assertEqual(self.saved()["notes"]["outcome"], 1)
            self.assertEqual(target.read_bytes(), content)
            self.assertFalse(stage.exists())
            self.assertEqual(len(ranges), 2)
            self.assertEqual(sum(length for _, length in ranges), len(content))

    def test_reused_turbo_upload_preserves_changed_partial_before_allocation(self):
        self.check_turbo_recovery(True)

    def test_reused_turbo_upload_restarts_unchanged_partial_with_ranges(self):
        self.check_turbo_recovery(False)

    def check_reused_turbo_timestamp(self, changed):
        self.turbo = True
        self.retry_limit = 0
        target = self.remote / "report"
        self.put(self.local / "report", b"source", 1_750_000_000)
        self.put(target, b"past", 1_600_000_000)
        target.chmod(0o644)
        scans = []
        commands = []

        def fallback(path):
            if path == self.remote:
                scans.append(path)
                # Keep the preflight machine time. The next inventory
                # must rely on the human date from LIST and a live MLST.
                return len(scans) == 3

        def on_command(cmd, path):
            commands.append((cmd, path))
            if changed and cmd == "MLST" and path == target and len(scans) >= 3:
                os.utime(target, (1_650_000_000, 1_650_000_000))

        self.before_mlsd = fallback
        self.on_file_command = on_command
        self.save(self.item("report", upload=True, policy="newer", size=6, stage_id="123-456", verify=False))
        self.finish()
        self.assertGreaterEqual(len(scans), 3)
        self.assertIn(("MLST", target), commands)
        self.assertEqual(self.saved()["report"]["outcome"], 4 if changed else 1)
        self.assertEqual(target.read_bytes(), b"past" if changed else b"source")
        if changed:
            self.assertFalse(any(cmd == "STOR" for cmd, _ in commands), commands)

    def test_reused_turbo_upload_keeps_machine_time_after_human_list(self):
        self.check_reused_turbo_timestamp(False)

    def test_reused_turbo_upload_rejects_direct_time_change(self):
        self.check_reused_turbo_timestamp(True)

    def test_restored_mixed_upload_retries_incomplete_preflight_size(self):
        self.retry_limit = 1
        self.workers = 1
        self.omit_sizes = True
        self.put(self.local / "alpha", b"source")
        (self.local / "reports").mkdir()
        self.put(self.local / "reports/january", b"child")
        peer = self.remote / "unfinished"
        self.put(peer, b"private")
        listings, probes = [], []

        def before_list(path):
            if path == self.remote:
                listings.append(path)
                # The pane sees a regular LIST. Preflight and its retry
                # must confirm the joined size even for an unrelated file.
                if len(listings) in (2, 3):
                    return b"-rw-r--r-- user group7 Jun 6 12:34 unfinished\r\n"

        def interrupt_size(cmd, path):
            if cmd == "SIZE" and path == peer:
                probes.append(len(listings))
                if len(probes) == 1:
                    return "421 Service temporarily unavailable."

        self.before_list = before_list
        self.on_file_command = interrupt_size
        self.save(*(self.item(name, upload=True, size=size, stage_id="123-456",
                              policy="newer", verify=False) for name, size in (("alpha", 6), ("reports", 0))))
        self.finish()
        self.assertEqual(probes[:2], [2, 3])
        for row in self.saved().values():
            self.assertEqual(row["outcome"], 1, row)
        self.assertEqual((self.remote / "alpha").read_bytes(), b"source")
        self.assertEqual((self.remote / "reports/january").read_bytes(), b"child")
        self.assertEqual(peer.read_bytes(), b"private")

    def test_unstarted_overwrite_confirms_joined_stage_size_at_preflight(self):
        self.check_recovered_joined_size(2, policy="overwrite")

    def test_unstarted_newer_confirms_joined_stage_size_at_cache_load(self):
        self.check_recovered_joined_size(3, policy="newer")

    def recovered_upload_during_publish(self, pair, disputed=None, joined=False, policy="resume"):
        row = self.item("report", upload=True, size=6, started=policy == "resume", stage_id="123-456", policy=policy)
        self.put(self.local / "report", b"source")
        key = f"123-456/true\0{row['local']}\0{row['remote']}"
        own = self.remote / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part")
        target = self.remote / "report"
        peer = self.remote / (".miftp-" + "e" * 32 + ".part")
        self.put(peer, b"copy")
        peer.chmod(0o644)
        calls = []
        sizes = []

        def change(path):
            if path != self.remote:
                return
            calls.append(path)
            # First the visible pane, then preflight, then the batch cache.
            if len(calls) == pair:
                peer.rename(self.remote / "finished")
                if joined:
                    # LIST was generated before publication. SIZE on the
                    # old name would fail an unrelated recovery.
                    return f"-rw-r--r-- user group4 Jun 6 12:34 {peer.name}\r\n".encode()
                if disputed is not None:
                    self.put(own if disputed == "stage" else target, b"earlier")

        self.on_file_command = lambda cmd, path: sizes.append(path) if cmd == "SIZE" else None
        self.before_list = change
        self.save(row)
        self.finish()
        self.assertGreaterEqual(len(calls), pair)
        self.assertEqual((self.remote / "finished").read_bytes(), b"copy")
        self.assertNotIn(peer, sizes)
        result = self.saved()["report"]
        self.assertEqual(result["outcome"], 4 if disputed else 1, result)
        if disputed == "stage":
            self.assertFalse(target.exists())
            self.assertEqual(own.read_bytes(), b"earlier")
        elif disputed:
            self.assertEqual(target.read_bytes(), b"earlier")
        else:
            self.assertEqual(target.read_bytes(), b"source")

    def test_restored_mixed_upload_rechecks_full_listing_after_conflict(self):
        self.workers = 1
        self.retry_limit = 0
        for name in ("a", "b"):
            self.put(self.local / name, b"source")
        (self.local / "folder").mkdir()
        self.put(self.local / "folder/c", b"child")
        peer = self.remote / "unfinished"
        self.put(peer, b"other")
        targets = []

        def on_command(cmd, path):
            if cmd == "MLST" and path in (self.remote / "a", self.remote / "b") and path not in targets:
                targets.append(path)
                if len(targets) == 1:
                    self.put(path, b"appeared")
                else:
                    return "550 Cannot determine file status."

        def before_list(path):
            # The first conflict forces a probe for the next file.
            # The old queue contains an untyped folder too, so an
            # inconsistent fallback listing is still a scan error.
            if path == self.remote and len(targets) == 2 and peer.exists():
                peer.rename(self.remote / "finished")

        self.on_file_command = on_command
        self.before_list = before_list
        self.save(*(self.item(name, upload=True, size=size, stage_id="123-456", policy="newer", verify=False)
                    for name, size in (("a", 6), ("b", 6), ("folder", 0))))
        self.finish()
        self.assertEqual(len(targets), 2)
        self.assertEqual(targets[0].read_bytes(), b"appeared")
        self.assertEqual((self.remote / "finished").read_bytes(), b"other")
        self.assertEqual(self.saved()[targets[1].name]["outcome"], 4)
        self.assertFalse(targets[1].exists())
        self.assertEqual((self.remote / "folder/c").read_bytes(), b"child")

    def test_late_upload_probe_rejects_new_journaled_sibling(self):
        # A conflict on the first child forces its worker to probe the
        # second destination before it can write the second stage.
        self.workers = 1
        self.retry_limit = 0
        source = self.local / "folder"
        source.mkdir()
        for name in ("a", "b"):
            self.put(source / name, b"source")
        folder = self.remote / "folder"
        targets = []
        stages = []
        commands = []

        def on_command(cmd, path):
            commands.append((cmd, path))
            if cmd != "MLST" or path.parent != folder or path.name not in ("a", "b") or path in targets:
                return
            targets.append(path)
            if len(targets) == 1:
                self.put(path, b"appeared")
            else:
                return "550 Cannot determine file status."

        def change(path):
            if path == folder and len(targets) == 2 and not stages:
                name = targets[1].name
                saved = self.saved()["folder"]["stage_id"]
                key = f"{saved}/true\0{source / name}\0/folder/{name}"
                stages.append(folder / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part"))
                self.put(stages[0], b"existing")

        self.on_file_command = on_command
        self.before_list = change
        self.save(self.item("folder", upload=True, policy="newer", verify=False))
        self.finish()
        self.assertEqual(len(stages), 1, commands)
        self.assertEqual(targets[0].read_bytes(), b"appeared")
        self.assertFalse(targets[1].exists())
        self.assertEqual(stages[0].read_bytes(), b"existing")
        self.assertNotIn(("STOR", stages[0]), commands)
        self.assertNotIn(("DELE", stages[0]), commands)
        self.assertEqual(self.saved()["folder"]["outcome"], 4)

    def test_recovered_upload_with_sibling_rename_at_preflight(self):
        self.recovered_upload_during_publish(2)

    def test_recovered_upload_with_sibling_rename_at_cache_load(self):
        self.recovered_upload_during_publish(3)

    def test_recovered_upload_ignores_joined_peer_at_preflight(self):
        self.recovered_upload_during_publish(2, joined=True)

    def test_recovered_upload_ignores_joined_peer_at_cache_load(self):
        self.recovered_upload_during_publish(3, joined=True)

    def test_unstarted_newer_checks_own_stage_at_preflight(self):
        self.recovered_upload_during_publish(2, "stage", policy="newer")

    def test_recovered_upload_checks_own_target_at_preflight(self):
        self.recovered_upload_during_publish(2, "target")

    def test_recovered_upload_checks_own_stage_at_preflight(self):
        self.recovered_upload_during_publish(2, "stage")

    def test_recovered_upload_checks_own_target_at_cache_load(self):
        self.recovered_upload_during_publish(3, "target")

    def test_recovered_upload_checks_own_stage_at_cache_load(self):
        self.recovered_upload_during_publish(3, "stage")

    def test_upload_preflight_while_sibling_starts(self):
        stage = self.remote / (".miftp-" + "8" * 32 + ".part")
        self.upload_listing_race(["report"], lambda: self.put(stage, b"in progress"), 1)
        self.assertEqual(stage.read_bytes(), b"in progress")

    def test_upload_preflight_while_sibling_finishes(self):
        stage = self.remote / (".miftp-" + "8" * 32 + ".part")
        self.put(stage, b"other")
        target = self.remote / "finishing"
        self.upload_listing_race(["report", "chart"], lambda: stage.rename(target), 1)
        self.assertEqual(target.read_bytes(), b"other")

    def test_upload_preflight_rejects_target_disagreement(self):
        # Even a single inconsistent pair for the requested name is an
        # error. A second pair would see only the substituted older file.
        target = self.remote / "report"
        rows = self.upload_listing_race(["report"], lambda: self.put(target, b"replacement"), 4)
        self.assertEqual(rows["report"]["reason"], "Server listings disagree. Refresh and retry.")
        self.assertEqual(target.read_bytes(), b"replacement")
        self.assertEqual(self.reads, [])

    def test_upload_preflight_does_not_size_a_disappearing_sibling(self):
        self.omit_sizes = True
        sibling = self.remote / "unfinished"
        self.put(sibling, b"private")
        commands = []
        self.on_file_command = lambda cmd, path: commands.append((cmd, path))
        self.upload_listing_race(["report", "chart"], sibling.unlink, 1)
        self.assertNotIn(("SIZE", sibling), commands)

    def cache_race(self, fault):
        sibling = self.remote / "unfinished"
        self.put(sibling, b"private")
        self.omit_sizes = fault == "unknown"
        names = ("report", "chart")
        changed = self.remote / "chart"
        commands = []
        calls = []
        self.on_file_command = lambda cmd, path: commands.append((cmd, path))

        def before_list(path):
            if path != self.remote:
                return
            calls.append(path)
            if len(calls) == 3:  # Initial pane, preflight, then shared discovery.
                self.put(changed, b"older replacement")
                if fault == "joined":
                    # The third entry disappears after its LIST row.
                    sibling.unlink()
                    return (b"-rw-r--r-- 1 user group 8 Jun 6 12:34 report\r\n"
                            b"-rw-r--r-- 1 user group 17 Jun 6 12:34 chart\r\n"
                            b"-rw-r--r-- user group7 Jun 6 12:34 unfinished\r\n")
                sibling.unlink()

        self.before_list = before_list
        for name in names:
            self.put(self.local / name, b"new version", 1_750_000_000)
            self.put(self.remote / name, b"original")
        self.save(*(self.item(name, upload=True, policy="newer", verify_existing=True) for name in names))
        self.finish()
        self.assertGreaterEqual(len(calls), 3)
        self.assertEqual(changed.read_bytes(), b"older replacement")
        self.assertNotIn(("RETR", changed), commands)
        self.assertNotIn(("SIZE", sibling), commands)
        rows = self.saved()
        self.assertEqual(rows["chart"]["outcome"], 4, rows)
        self.assertEqual((self.remote / "report").read_bytes(), b"new version")
        self.assertEqual(rows["report"]["outcome"], 1, rows)

    def test_upload_cache_keeps_conflict_after_legacy_sibling_disappears(self):
        self.cache_race("joined")

    def test_upload_cache_keeps_conflict_after_unsized_sibling_disappears(self):
        self.cache_race("unknown")

    def test_queued_verification_can_protect_originals_without_server_checksums(self):
        for name in ("normal", "strict", "normal2"):
            self.put(self.local / name, b"new version", 1_750_000_000)
            self.put(self.remote / name, b"original")
        # The legacy rows deliberately have no verify_existing field.
        self.save(self.item("normal", upload=True, policy="newer"),
                  self.item("strict", upload=True, policy="newer", verify_existing=True),
                  self.item("normal2", upload=True, policy="newer"))
        self.finish()
        rows = self.saved()
        for name in ("normal", "strict", "normal2"):
            path = self.remote / name
            self.assertEqual(rows[name]["outcome"], 1, rows)
            self.assertEqual(path.read_bytes(), b"new version")
            self.assertEqual(self.reads.count(path), 3 if name == "strict" else 0)
            self.assertEqual(rows[name].get("verify_existing", False), name == "strict")
        self.assertEqual(len(self.reads), 7, self.reads)

    def test_preflight_of_untyped_files(self):
        for i in range(1024):
            self.put(self.local / f"doc-{i}", b"example")
        env = dict(os.environ, MIFTP_PREFLIGHT_PORT=str(self.port), MIFTP_PREFLIGHT_ROOT=str(self.local),
                   BLOOD_NO_VERDICT_CACHE="1")
        subprocess.run(["blood", "test", "--show-output", "-k", "Complete inventories do not stat"], check=True,
                       env=env, cwd=Path(__file__).resolve().parents[1], timeout=120)

    def test_pausing_while_retrying_verification_preserves_the_staged_upload(self):
        self.check_paused_readback()

    def test_paused_readback_rejects_source_edit(self):
        self.check_paused_readback("source")

    def test_paused_readback_preserves_a_new_draft(self):
        self.check_paused_readback("replace")

    def test_paused_readback_preserves_same_size_stage_edit(self):
        self.check_paused_readback("stage")

    def test_paused_readback_rejects_matching_edits_to_both_files(self):
        self.check_paused_readback("both")

    def test_pausing_twice_during_verification_reuses_the_staged_upload(self):
        self.check_paused_readback(twice=True)

    def test_pausing_twice_during_verification_preserves_a_replacement(self):
        self.check_paused_readback("replace", twice=True)

    def test_pausing_twice_during_verification_rechecks_bytes(self):
        self.check_paused_readback("stage", twice=True)

    def test_pause_during_first_verification_keeps_the_staged_upload(self):
        self.check_paused_readback(phase="first")

    def test_pause_during_first_verification_preserves_matching_edits(self):
        self.check_paused_readback("both", phase="first")

    def test_pause_after_readback_before_rename_keeps_the_staged_upload(self):
        self.check_paused_readback(phase="publication")

    def test_pause_during_first_small_verification_keeps_the_staged_upload(self):
        self.check_paused_readback(phase="first", small=True)

    def test_cancel_paused_upload_preserves_edit_before_completion_reply(self):
        self.check_paused_readback("stage", phase="cancel", small=True)

    def test_resume_live_partial_after_edit(self):
        self.check_paused_readback("stage", phase="partial", small=True)

    def test_newer_skip_live_partial_after_edit(self):
        self.check_paused_readback("stage", phase="partial", small=True, newer=True)

    def test_newer_skip_live_readback_after_edit(self):
        self.check_paused_readback("stage", phase="first", small=True, newer=True)

    def check_paused_readback(self, change=None, twice=False, phase="retry", small=False, newer=False):
        data = b"report01" * (1024 if small else 1024 * 1024) + b"tail"
        self.put(self.local / "report", data, 1_577_836_800)
        if twice:
            (self.local / "twice").touch()
        stores, deletes = [], []
        edited = data[:1024] + b"!" + data[1025:]

        if newer:
            (self.local / "newer").touch()
            self.put(self.remote / "report", b"old", 1_500_000_000)
        if phase == "partial":
            edited = edited[:4096]

        def change_while_paused():
            if newer:
                self.put(self.remote / "report", b"now", 1_700_000_000)
            if change:
                (self.local / "changed").touch()
                if change in ("source", "both"):
                    self.put(self.local / "report", edited, 1_577_836_800)
                if change in ("stage", "replace", "both"):
                    stage = stores[0]
                    stamp = stage.stat().st_mtime_ns
                    if change == "replace":
                        stage.rename(self.local / "previous")
                    stage.write_bytes(edited)
                    os.utime(stage, ns=(stamp, stamp))

        def record(cmd, path):
            if cmd == "STOR":
                stores.append(path)
            if cmd == "DELE":
                deletes.append(path)
            ready = cmd in ("MLST", "RETR") and len(self.reads) == 1
            if phase == "first":
                ready = cmd == "RETR" and not self.reads
            if phase in ("cancel", "partial"):
                ready = cmd == "226" and bool(stores)
                if phase == "partial" and self.logins > 2 and cmd == "MLST" and path in stores and not (self.local / "changed").exists():
                    change_while_paused()
            if ready and not (self.local / "retry").exists():
                (self.local / "retry").touch()
                deadline = time.monotonic() + 3
                while not (self.local / "paused").exists() and time.monotonic() < deadline:
                    time.sleep(.002)
                if phase == "partial":
                    stores[0].write_bytes(data[:4096])
                elif not twice:
                    change_while_paused()
                (self.local / "observed").touch()
            elif (twice and self.logins > 1 and cmd == "RETR" and (self.local / "observed").exists()
                  and not (self.local / "retry-again").exists()):
                (self.local / "retry-again").touch()
                deadline = time.monotonic() + 3
                while not (self.local / "paused-again").exists() and time.monotonic() < deadline:
                    time.sleep(.002)
                change_while_paused()
                (self.local / "observed-again").touch()

        if phase == "cancel":
            (self.local / "cancel").touch()
        if phase in ("cancel", "partial"):
            self.before_transfer_reply = lambda: record("226", None)
        self.on_file_command = record
        self.on_first_read = lambda _: phase not in ("publication", "partial")
        env = dict(os.environ, MIFTP_VERIFY_PORT=str(self.port), MIFTP_VERIFY_ROOT=str(self.local),
                   BLOOD_NO_VERDICT_CACHE="1")
        subprocess.run(["blood", "test", "-k", "Pause while retrying verification"], check=True,
                       env=env, cwd=Path(__file__).resolve().parents[1], timeout=120)
        self.assertEqual(len(stores), 1)
        self.assertEqual(deletes, [])
        if twice:
            self.assertTrue((self.local / "observed-again").exists())
        if change:
            if newer:
                self.assertEqual((self.remote / "report").read_bytes(), b"now")
            else:
                self.assertFalse((self.remote / "report").exists())
            self.assertEqual(stores[0].read_bytes(), data if change == "source" else edited)
            return
        self.assertEqual(len(self.reads), 3 if twice else 2)
        self.assertEqual(list(self.remote.iterdir()), [self.remote / "report"])
        self.assertEqual((self.remote / "report").read_bytes(), data)

    def test_turbo_streams_release_before_final_checks(self):
        mib = 1024 * 1024
        data = b"A" * (2 * mib) + b"B" * mib
        self.put(self.remote / "report", data, 1_577_836_800)
        for mode in ("verify", "pause", "cancel", "fail", "upload"):
            with self.subTest(mode=mode):
                folder = self.local / mode
                folder.mkdir()
                upload = mode == "upload"
                if upload:
                    (self.remote / "report").unlink()
                    self.put(folder / "report", data, 1_577_836_800)
                else:
                    self.put(folder / "report", b"previous", 1_420_070_400)
                ranges = []
                self.reads.clear()

                def signal(start, finish):
                    (folder / start).touch()
                    deadline = time.monotonic() + 3
                    while not (folder / finish).exists() and time.monotonic() < deadline:
                        time.sleep(.002)

                def send(offset, length, path):
                    if mode in ("verify", "upload") and not ranges:
                        signal("transferring", "begin")
                    ranges.append((offset, length))
                    if mode == "fail":
                        return None
                    return data[offset:offset + length]

                self.on_range = send
                self.on_first_read = (lambda name: signal("checking", "resume")) if mode in ("verify", "upload") else None
                env = dict(os.environ, MIFTP_TURBO_PORT=str(self.port), MIFTP_TURBO_ROOT=str(folder),
                           MIFTP_TURBO_MODE=mode, BLOOD_NO_VERDICT_CACHE="1")
                subprocess.run(["blood", "test", "-k", "Turbo streams return"], check=True, env=env,
                               cwd=Path(__file__).resolve().parents[1], timeout=120)
                parts = list(folder.glob(".miftp-*.part"))
                if mode == "fail":
                    self.assertIn(len(ranges), (1, 2))
                    self.assertEqual(parts, [])
                    self.assertEqual((folder / "report").read_bytes(), b"previous")
                    continue
                self.assertEqual(sorted(ranges), [(0, 2*mib), (2*mib, mib)])
                if upload:
                    self.assertEqual(list(self.remote.glob(".miftp-*.part")), [])
                    self.assertEqual((self.remote / "report").read_bytes(), data)
                elif mode == "cancel":
                    self.assertEqual((folder / "report").read_bytes(), b"previous")
                    self.assertEqual(len(parts), 1)
                    self.assertEqual(parts[0].read_bytes(), data)
                else:
                    self.assertEqual(parts, [])
                    self.assertEqual((folder / "report").read_bytes(), data)
                if mode in ("verify", "upload"):
                    for marker in ("transferring", "begin", "checking", "resume"):
                        self.assertTrue((folder / marker).exists())

    def test_paused_child_download_keeps_the_original_approval(self):
        for name in ("unchanged", "changed", "appeared", "download-cancel", "download-replaced", "download-edited",
                     "download-cancel-replaced", "download-cancel-edited", "upload-unchanged", "upload-target", "upload-source",
                     "upload-compare", "upload-replaced", "upload-replaced-edit", "upload-replaced-same"):
            (self.local / name).mkdir()
            (self.remote / name).mkdir()
            source, target = (self.local, self.remote) if name.startswith("upload-") else (self.remote, self.local)
            size = 4 if name.endswith("-edited") or name == "unchanged" else 2
            self.put(source / name / "child", b"x" * (size * 1024 * 1024))
            if name != "appeared":
                self.put(target / name / "child", b"before" * (262144 if name == "upload-compare" else 1))
        env = dict(os.environ, MIFTP_PAUSED_PORT=str(self.port),
                   MIFTP_PAUSED_ROOT=str(self.local.parent), BLOOD_NO_VERDICT_CACHE="1")
        subprocess.run(["blood", "test", "-k", "Paused child download"], env=env,
                       cwd=Path(__file__).resolve().parents[1], timeout=120, check=True)
        paused = {p.parent.name: p.read_bytes() for p in self.local.rglob(".miftp-*.part")}
        self.assertEqual(sorted(paused), ["download-cancel-edited", "download-cancel-replaced",
                                          "download-edited", "download-replaced"])
        for name, data in paused.items():
            if name.endswith("-edited"):
                self.assertEqual(len(data), 2 * 1024 * 1024)
                self.assertEqual(data, b"x" * (len(data) - 6) + b"edited")
            else:
                self.assertEqual(data, b"unrelated")
        same, = (self.remote / "upload-replaced-same").glob(".miftp-*.part")
        self.assertTrue(same.read_bytes().endswith(b"edited"))
        same.unlink()
        self.assertEqual(sorted((p.parent.name, p.read_bytes()) for p in self.remote.rglob(".miftp-*.part")),
                         [("upload-replaced", b"unrelated"), ("upload-replaced-edit", b"unrelated")])

    def test_approval_after_preflight(self):
        for name in ("send-new", "get-new", "send-prompt", "get-prompt"):
            source, target = (self.local, self.remote) if name.startswith("send") else (self.remote, self.local)
            (source / name / "tree").mkdir(parents=True)
            (target / name).mkdir()
            for item in ("late", "tree/child"):
                self.put(source / name / item, b"source")
            if name.endswith("prompt"):
                for item in ("stable", "changed"):
                    self.put(source / name / item, b"source")
                    self.put(target / name / item, b"before")
        env = dict(os.environ, MIFTP_PROMPT_PORT=str(self.port),
                   MIFTP_PROMPT_ROOT=str(self.local.parent), BLOOD_NO_VERDICT_CACHE="1")
        subprocess.run(["blood", "test", "-k", "Destination approval"], env=env,
                       cwd=Path(__file__).resolve().parents[1], timeout=120, check=True)

    def test_conflicting_child_is_a_file_failure_not_an_interrupted_scan(self):
        source = self.local / "children"
        target = self.remote / "children"
        source.mkdir()
        (target / "conflict").mkdir(parents=True)
        for name in ("conflict", "independent"):
            self.put(source / name, b"source")
        self.save(self.item("children", upload=True))
        self.finish()
        row = self.saved()["children"]
        self.assertEqual(row["outcome"], 4)
        self.assertFalse(row["incomplete_scan"])
        self.assertEqual({c["name"]: c["outcome"] for c in row["children"]},
                         {"conflict": 4, "independent": 1})
        self.assertTrue((target / "conflict").is_dir())
        self.assertEqual((target / "independent").read_bytes(), b"source")


    def restored_stage_link(self, dangling=False):
        self.put(self.local / "report", b"source")
        originals = self.remote / "draft"
        if not dangling:
            self.put(originals, b"sou")
        row = self.item("report", upload=True, size=6, started=True, stage_id="123-456")
        key = f"123-456/true\0{row['local']}\0{row['remote']}"
        stage = self.remote / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part")
        stage.symlink_to("draft")
        commands = []

        def track(cmd, path):
            if path == stage:
                commands.append(cmd)
            return False

        self.on_file_command = track
        self.save(row)
        self.finish()
        if dangling:
            self.assertFalse(originals.exists(), commands)
        else:
            self.assertEqual(originals.read_bytes(), b"sou", commands)
        self.assertTrue(stage.is_symlink(), commands)
        self.assertFalse((self.remote / "report").exists(), commands)
        self.assertEqual(self.saved()["report"]["outcome"], 4)
        self.assertNotIn("STOR", commands)
        self.assertNotIn("DELE", commands)

    def test_restored_upload_link_at_saved_partial_name(self):
        self.restored_stage_link()

    def test_restored_upload_dangling_link_at_saved_partial_name(self):
        self.no_list = True
        self.restored_stage_link(dangling=True)

    def test_restored_upload_needs_type_at_saved_partial_name(self):
        self.no_list = True
        self.restored_stage_link()

    def test_restored_upload_size_only_at_saved_partial_name(self):
        self.no_mlst = True
        self.restored_stage_link()

    def test_restored_upload_checks_a_regular_saved_partial_name_with_folder_list(self):
        self.folder_list_only = True
        row = self.item("report", upload=True, size=6, started=True, stage_id="123-456")
        self.put(self.local / "report", b"source")
        key = f"123-456/true\0{row['local']}\0{row['remote']}"
        stage = self.remote / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part")
        self.put(stage, b"sou")
        self.save(row)
        self.finish()
        self.assertEqual(self.saved()["report"]["outcome"], 1)
        self.assertEqual((self.remote / "report").read_bytes(), b"source")
        self.assertFalse(stage.exists())

    @unittest.skipIf(os.name == "nt", "POSIX passive data socket cleanup")
    def test_restored_upload_releases_rejected_data_socket_before_next_command(self):
        self.rejected_list_overlap = []
        self.workers = 1
        self.put(self.local / "report", b"source")
        self.save(self.item("report", upload=True, size=6, started=True, stage_id="123-456"))
        self.finish()
        self.assertEqual((self.remote / "report").read_bytes(), b"source")
        self.assertEqual(self.rejected_list_overlap, [False])

    def test_recovered_folder_checks_each_missing_partial_name(self):
        self.check_missing_siblings()

    def test_recovered_folder_falls_back_to_parent_for_ambiguous_list(self):
        self.folder_list_only = True
        self.check_missing_siblings()

    def check_missing_siblings(self):
        self.workers = 1
        (self.local / "folder").mkdir()
        (self.remote / "folder").mkdir()
        children = [dict(name=f"new{i}", size=6, started=True, outcome=0) for i in range(4)]
        for child in children:
            self.put(self.local / "folder" / child["name"], b"source")
        seen = set()
        changed = []

        def track(cmd, path):
            if cmd == "MLST" and path.name.startswith(".miftp-") and path not in seen:
                seen.add(path)
                if len(seen) == 2:
                    # A sibling was missing when discovery ran. This server's
                    # MLST follows the new dangling link and still reports ENOENT.
                    path.symlink_to("../draft")
                    changed.append(path)
            return False

        self.on_file_command = track
        self.save(self.item("folder", upload=True, size=24, started=True, stage_id="123-456",
                            scanned=True, children=children))
        self.finish()
        self.assertEqual(len(changed), 1)
        self.assertFalse((self.remote / "draft").exists())
        self.assertTrue(changed[0].is_symlink())
        self.assertEqual(self.saved()["folder"]["outcome"], 4)
        self.assertEqual(sum(f["outcome"] == 1 for f in self.saved()["folder"]["children"]), 3)

    def check_interrupted_stage(self, upload):
        name = "report"
        source, dest = (self.local, self.remote) if upload else (self.remote, self.local)
        self.put(source / name, b"source")
        row = self.item(name, upload=upload, size=6, started=True, stage_id="123-456")
        self.save(row)
        key = f"123-456/{str(upload).lower()}\0{row['local']}\0{row['remote']}"
        stage = dest / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part")
        self.put(stage, b"source")
        changed = []

        def change(_):
            if stage.exists():
                changed.append(stage)
                self.put(stage, b"another writer", 1_700_000_000)
            return True

        self.on_first_read = change
        self.finish()
        self.assertEqual(changed, [stage], self.reads)
        self.assertTrue(stage.exists(), self.saved())
        self.assertEqual(stage.read_bytes(), b"another writer")
        self.assertFalse((dest / name).exists())
        self.assertEqual(self.saved()[name]["outcome"], 4)

    def test_changed_stage_during_restored_download_readback(self):
        self.check_interrupted_stage(False)

    def test_changed_stage_during_restored_upload_readback(self):
        self.check_interrupted_stage(True)

    def check_refused_stage(self, trigger):
        row = self.item("report", upload=True, size=6, started=True, stage_id="123-456")
        self.put(self.local / "report", b"source")
        key = f"123-456/true\0{row['local']}\0{row['remote']}"
        stage = self.remote / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part")
        if trigger == "DELE":
            self.put(stage, b"")
        attempts = []

        def track(cmd, path):
            if cmd in ("STOR", "DELE") and path == stage:
                attempts.append(cmd)
                if attempts == [trigger]:
                    replacement = self.remote / "replacement"
                    self.put(replacement, b"unrelated material", 1_700_000_000)
                    replacement.replace(stage)
                    return True
            return False

        self.on_file_command = track
        self.save(row)
        self.finish()
        self.assertEqual(attempts, [trigger], self.saved())
        self.assertEqual(stage.read_bytes(), b"unrelated material")
        self.assertFalse((self.remote / "report").exists())
        self.assertEqual(self.saved()["report"]["outcome"], 4)

    def test_failed_store_does_not_authorize_deleting_a_new_partial_on_retry(self):
        self.check_refused_stage("STOR")

    def test_failed_cleanup_does_not_authorize_deleting_a_new_partial_on_retry(self):
        self.check_refused_stage("DELE")

    def check_changed_upload_prefix(self, interrupt):
        row = self.item("report", upload=True, size=6, started=True, stage_id="123-456")
        self.put(self.local / "report", b"source", 1_700_000_000)
        target = self.remote / "report"
        self.put(target, b"old", 1_600_000_000)
        key = f"123-456/true\0{row['local']}\0{row['remote']}"
        stage = self.remote / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part")
        self.put(stage, b"sou")
        commands, changed = [], []

        def track(cmd, path):
            if cmd == "SIZE" and path == target and ("MLST", stage) in commands and not changed:
                changed.append(path)
                replacement = stage.with_name("replacement")
                self.put(replacement, b"xyz")
                replacement.replace(stage)
                if interrupt:
                    return True
            commands.append((cmd, path))
            return False

        self.on_file_command = track
        self.save(row)
        self.finish()
        self.assertTrue(changed, commands)
        self.assertTrue(stage.exists(), (commands, self.saved()))
        self.assertEqual(stage.read_bytes(), b"xyz")
        self.assertEqual(target.read_bytes(), b"old")
        self.assertEqual(self.saved()["report"]["outcome"], 4)
        self.assertNotIn(("STOR", stage), commands)

    def test_changed_prefix_before_restored_upload_write(self):
        self.check_changed_upload_prefix(False)

    def test_changed_prefix_before_restored_upload_retry(self):
        self.check_changed_upload_prefix(True)

    def test_recovery_rejects_local_edits_during_a_mismatched_comparison(self):
        for root in (self.local, self.remote):
            (root / "tree").mkdir()
        target = self.local / "tree/report"
        self.put(target, b"old!")
        self.put(self.remote / "tree/report", b"copy", 1_700_000_000)
        # The first comparison rejects these unequal bytes. A later worker
        # must not adopt an intervening local edit as the original target.
        self.after_open = (1, lambda _: self.put(target, b"edit", 1_650_000_000))
        self.save(self.item("tree", started=True, scanned=True, size=4,
                            children=[dict(name="report", size=4, outcome=0)]))
        self.finish()
        self.assertTrue(self.reads)
        self.assertEqual(target.read_bytes(), b"edit")
        self.assertEqual(self.saved()["tree"]["children"][0]["outcome"], 4)

    def test_changed_download_source_during_recovery(self):
        self.replace_source = self.remote / "restore"
        self.put(self.replace_source, b"initial")
        self.save(self.item("restore", size=7, started=True, stage_id="123-456"))
        self.finish()
        self.assertIsNone(self.replace_source)
        self.assertFalse((self.local / "restore").exists())
        self.assertEqual(self.saved()["restore"]["outcome"], 4)

    def test_recovered_directory_progress(self):
        for base in (self.local, self.remote):
            (base / "inventory").mkdir()
            for index in range(640):
                self.put(base / "inventory" / str(index), b"data")
        self.put(self.local / "inventory/up", b"send")
        self.put(self.remote / "inventory/down", b"recv")
        env = dict(os.environ, MIFTP_PROGRESS_PORT=str(self.port),
                   MIFTP_PROGRESS_ROOT=str(self.local), BLOOD_NO_VERDICT_CACHE="1")
        subprocess.run(["blood", "test", "-k", "Recovered directory progress"], env=env,
                       cwd=Path(__file__).resolve().parents[1], timeout=120, check=True)
        self.assertEqual((self.remote / "inventory/up").read_bytes(), b"send")
        self.assertEqual((self.local / "inventory/down").read_bytes(), b"recv")
        self.assertEqual(self.reads, [self.remote / "inventory/down"])

    def test_crash_before_the_first_progress_update(self):
        # Kill immediately upon opening the first data stream. The last
        # checkpoint can predate both the first byte and meter.started.
        data = b"source" * 400000
        self.put(self.remote / "early", data)
        self.save(self.item("early", size=len(data)))
        self.interrupt = True
        self.start()
        self.child.wait(timeout=10)
        self.assertFalse(self.interrupt)
        snapshot = self.saved()["early"]
        self.assertEqual(snapshot["outcome"], 0)
        self.assertTrue(snapshot["stage_id"])
        self.put(self.local / "early", b"newer edits", 1_900_000_000)
        self.finish()
        self.assertEqual((self.local / "early").read_bytes(), b"newer edits")
        self.assertEqual(self.saved()["early"]["outcome"], 4)

    def test_interrupted_selection_keeps_its_source_before_the_first_sample(self):
        # Overwrite must still ask before replacing a destination. A missing
        # destination must not allow a different file to resume the stage.
        data = b"first" * 400000
        self.put(self.remote / "early", data)
        origin = dict(dir=False, modified=1_600_000_000_000_000_000)
        self.save(self.item("early", size=len(data), policy="overwrite", origin=origin))
        self.interrupt = True
        self.start()
        self.child.wait(timeout=10)
        self.assertFalse(self.interrupt)
        snapshot = self.saved()["early"]
        self.assertTrue(snapshot["stage_id"])
        self.assertFalse(snapshot["started"])
        self.put(self.remote / "early", b"later" * 400000, 1_700_000_000)
        self.finish()
        self.assertFalse((self.local / "early").exists())
        self.assertEqual(self.saved()["early"]["outcome"], 4)
        self.assertIn("Recovery failed", self.saved()["early"]["reason"])

    def test_unstarted_newer_upload_rechecks_only_a_journaled_source(self):
        origin = dict(dir=False, modified=1_600_000_000_000_000_000)
        jobs = []
        for name, stage in (("interrupted", "123-456"), ("waiting", "")):
            self.put(self.local / name, b"edit", 1_700_000_000)
            self.put(self.remote / name, b"old", 1_500_000_000)
            jobs.append(self.item(name, upload=True, size=4, policy="newer", origin=origin, stage_id=stage))
        self.save(*jobs)
        self.finish()
        self.assertEqual((self.remote / "interrupted").read_bytes(), b"old")
        self.assertEqual(self.saved()["interrupted"]["outcome"], 4)
        self.assertEqual((self.remote / "waiting").read_bytes(), b"edit")
        self.assertEqual(self.saved()["waiting"]["outcome"], 1)

    def test_previous_unstarted_stages_recheck_both_destinations(self):
        jobs = []
        destinations = []
        for upload in (False, True):
            for policy in ("resume", "skip"):
                name = f"{policy}-{upload}"
                source, dest = (self.local, self.remote) if upload else (self.remote, self.local)
                self.put(source / name, b"original contents")
                self.put(dest / name, b"newer edits", 1_900_000_000)
                destinations.append(dest / name)
                jobs.append(self.item(name, upload=upload, policy=policy, stage_id="123-456"))
        self.save(*jobs)
        self.finish()
        for path in destinations:
            self.assertEqual(path.read_bytes(), b"newer edits", path.name)
            self.assertEqual(self.saved()[path.name]["outcome"], 4)

    def test_per_transfer_timestamp_preferences_survive_dispatch(self):
        self.put(self.remote / "down", b"example")
        self.put(self.local / "up", b"example")
        self.save(self.item("down", preserve_time=False),
                  self.item("up", preserve_time=False, upload=True))
        self.finish()
        for path in (self.local / "down", self.remote / "up"):
            self.assertEqual(self.saved()[path.name]["outcome"], 1)
            self.assertFalse(self.saved()[path.name]["preserve_time"])
            self.assertNotEqual(path.stat().st_mtime, 1_600_000_000)

    def test_paused_recovered_child_does_not_trigger_readback(self):
        for base in (self.local, self.remote):
            (base / "tree").mkdir()
            self.put(base / "tree/held", b"same")
        self.put(self.remote / "tree/ready", b"item")
        self.put(self.remote / "other", b"done")
        files = [dict(name="held", size=4, paused=True, outcome=0),
                 dict(name="ready", size=4, paused=False, outcome=0)]
        self.save(self.item("tree", started=True, scanned=True, children=files), self.item("other"))
        self.start()
        wait_for(self.child, lambda: self.saved()["other"]["outcome"] and
                 self.saved()["tree"]["children"][1]["outcome"], "unpaused transfers")
        stop(self.child)
        self.assertNotIn(self.remote / "tree/held", self.reads)
        tree = self.saved()["tree"]
        self.assertEqual(tree["outcome"], 0)
        self.assertEqual(tree["children"][0]["outcome"], 0)
        self.assertTrue(tree["children"][0]["paused"])
        self.assertEqual((self.local / "tree/ready").read_bytes(), b"item")
        self.assertEqual((self.local / "other").read_bytes(), b"done")

    def check_recovered_folder_after_interrupted_read(self, upload):
        self.retry_limit = 1
        names = ("sub/first", "sub/pending", "sub/done")
        for base in (self.local, self.remote):
            (base / "tree/sub").mkdir(parents=True)
            for name in names:
                self.put(base / "tree" / name, b"same")
        children = [dict(name=name, size=4, outcome=int(name == "sub/done")) for name in names]
        self.save(self.item("tree", upload=upload, started=True, scanned=True, children=children))
        self.finish()
        row = self.saved()["tree"]
        self.assertEqual(row["outcome"], 4)
        self.assertEqual({child["name"]: child["outcome"] for child in row["children"]},
                         {"sub/first": 4, "sub/pending": 2, "sub/done": 1}, row)
        self.assertEqual(self.reads, [self.remote / "tree" / name for name in names])
        for base in (self.local, self.remote):
            for name in names:
                self.assertEqual((base / "tree" / name).read_bytes(), b"same")

    def test_recovered_folder_after_disconnected_read(self):
        self.interrupt_read = 1
        self.check_recovered_folder_after_interrupted_read(False)

    def test_recovered_folder_after_oversized_read(self):
        self.overrun_read = 1
        self.check_recovered_folder_after_interrupted_read(True)

    def test_verified_recovery_rechecks_both_files_after_comparison(self):
        # Replace one endpoint while RETR still serves the old, matching
        # version. Both pending and previously completed children need proof.
        def change(path):
            if path.name == "mode":
                path.chmod(0o600)
            elif path.name != "same":
                target = self.local / path.parent.name / path.name if path.name == "local" else path
                replacement = target.with_name("replacement")
                self.put(replacement, b"longer" if path.name == "size" else b"edit",
                         1_700_000_000 if path.name == "time" else 1_600_000_000)
                replacement.chmod(0o640)
                replacement.replace(target)

        self.after_retr_started = change
        jobs = []
        for upload in (True, False):
            folder = "upload" if upload else "download"
            children = []
            for base in (self.local, self.remote):
                (base / folder / "later").mkdir(parents=True)
                path = base / folder / "later/mode"
                self.put(path, b"same")
                path.chmod(0o640)
            for name in ("size", "time", "mode", "local", "same"):
                children.append(dict(name=name, size=4, outcome=int(name != "size")))
                for base in (self.local, self.remote):
                    path = base / folder / name
                    self.put(path, b"same")
                    path.chmod(0o640)
            jobs.append(self.item(folder, upload=upload, started=True, scanned=True, children=children,
                                  remaining_dirs=["later"]))
        self.save(*jobs)
        self.finish()
        for folder in ("upload", "download"):
            row = self.saved()[folder]
            outcomes = {entry["name"]: entry["outcome"] for entry in row["children"]}
            self.assertEqual(outcomes, {"size": 4, "time": 4, "mode": 4, "local": 4, "same": 1, "later/mode": 4}, folder)
            self.assertEqual(row["outcome"], 4)
            for name in outcomes:
                self.assertEqual(self.reads.count(self.remote / folder / name), 1)

    def test_resume_retries_an_interrupted_equality_check_before_replacing(self):
        for base in (self.local, self.remote):
            (base / "resume").mkdir()
        target = self.local / "resume/report"
        source = self.remote / "resume/report"
        self.put(target, b"same")
        self.put(source, b"same", 1_700_000_000)
        before = target.stat()
        # Refuse only the first comparison. The next session can prove
        # equality and skip the transfer without republishing the file.
        self.on_first_read = lambda _: True
        self.save(self.item("resume", verify=False))
        self.finish()
        self.assertEqual(target.stat().st_ino, before.st_ino)
        self.assertEqual(target.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(self.reads, [source, source])
        self.assertEqual(self.saved()["resume"]["children"][0]["outcome"], 2)

    def test_folder_of_skips_keeps_its_result(self):
        for base in (self.local, self.remote):
            (base / "skips").mkdir()
            self.put(base / "skips/file", b"same")
        self.save(self.item("skips"))
        self.finish()
        row = self.saved()["skips"]
        self.assertEqual(row["children"][0]["outcome"], 2)
        self.assertEqual(row["outcome"], 2)

    def check_download_preflight(self, folder):
        changes = ("appeared", "replaced", "removed", "mode", "timestamp", "link")
        names = (*changes, "stable", "new")

        def file(path):
            return path / "child" if folder else path

        def create(path, data, modified=1_600_000_000):
            if folder:
                path.mkdir()
            self.put(file(path), data, modified)

        for name in names:
            create(self.remote / name, b"server", 1_750_000_000)
            if name not in ("appeared", "new"):
                create(self.local / name, b"before")
        if folder:
            create(self.remote / "new/sub", b"nested", 1_750_000_000)
        scans = []

        def before_mlsd(path):
            if path != self.remote:
                return
            scans.append(path)
            # The browser listed the root once. The queue has checked
            # local names and now lists the remote selection.
            if len(scans) != 2:
                return
            create(self.local / "appeared", b"edited")
            target = self.local / "replaced"
            stamp = target.stat().st_mtime_ns
            target.rename(self.local / "original")
            create(target, b"edited")
            os.utime(target, ns=(stamp, stamp))
            (self.local / "removed").rename(self.local / "aside")
            mode = self.local / "mode"
            mode.chmod((mode.stat().st_mode & 0o777) ^ 0o040)
            os.utime(self.local / "timestamp", (1_500_000_000, 1_500_000_000))
            (self.local / "link").rename(self.local / "outside")
            (self.local / "link").symlink_to("outside", target_is_directory=folder)

        self.before_mlsd = before_mlsd
        self.save(*(self.item(name, policy="newer") for name in names))
        self.finish()
        self.assertGreaterEqual(len(scans), 2)
        rows = self.saved()
        for name in names:
            self.assertEqual(rows[name]["outcome"], 4 if name in changes else 1, name)
            target = self.local / name
            if name == "removed":
                self.assertFalse(target.exists())
                continue
            expected = b"before" if name in changes else b"server"
            if name in ("appeared", "replaced"):
                expected = b"edited"
            self.assertEqual(file(target).read_bytes(), expected, name)
        self.assertTrue((self.local / "link").is_symlink())
        reads = {file(self.remote / name) for name in ("stable", "new")}
        if folder:
            self.assertEqual((self.local / "new/sub/child").read_bytes(), b"nested")
            reads.add(self.remote / "new/sub/child")
        self.assertEqual(set(self.reads), reads)

    def test_download_preflight_preserves_local_files_during_discovery(self):
        self.check_download_preflight(False)

    def test_download_preflight_preserves_local_folders_during_discovery(self):
        self.check_download_preflight(True)

    def check_folder_during_upload(self, *, nested=True, replace="root"):
        source, target = self.local / "reports", self.remote / "reports"
        for parent in (source, target):
            (parent / "sub").mkdir(parents=True)
        name = "sub/notes" if nested else "notes"
        self.put(source / name, b"upload", 1_750_000_000)
        self.put(target / name, b"before", 1_500_000_000)
        if not replace:
            for i in range(8):
                self.put(source / "sub" / f"extra-{i}", bytes([i]))
        saved = self.remote / "previous"
        changed = target / "sub" if replace == "child" else target
        commands = []

        def during_scan(path):
            if replace and path == (target / name).parent and not saved.exists():
                changed.rename(saved)
                (target / "sub").mkdir(parents=True)
                self.put(target / name, b"edited", 1_500_000_000)

        self.before_mlsd = during_scan
        self.on_file_command = lambda cmd, path: commands.append((cmd, path))
        self.save(self.item("reports", upload=True, policy="newer", verify_existing=True))
        self.finish()
        if replace:
            self.assertTrue(saved.exists())
            self.assertEqual((target / name).read_bytes(), b"edited")
            self.assertEqual(self.saved()["reports"]["outcome"], 4)
            self.assertFalse(any(cmd == "STOR" for cmd, _ in commands))
        else:
            self.assertEqual((target / name).read_bytes(), b"upload")
            self.assertEqual(self.saved()["reports"]["outcome"], 1)
            for i in range(8):
                self.assertEqual((target / "sub" / f"extra-{i}").read_bytes(), bytes([i]))
            # Confirm each directory once for the whole page of children.
            self.assertEqual(commands.count(("MLST", target)), 1)
            self.assertEqual(commands.count(("MLST", target / "sub")), 1)

    def check_turbo_folder(self, *, replace=False, tighten=False, mode=False):
        # Some Turbo servers report UNIX.mode only through LIST and
        # Unique only in MLSD. The second lookup still needs both facts.
        self.turbo = True
        self.retry_limit = 0
        self.folder_mode = mode
        root = self.remote / "reports"
        child = root / "January"
        child.mkdir(parents=True)
        root.chmod(0o755)
        local = self.local / "reports/January"
        local.mkdir(parents=True)
        for i in range(8):
            self.put(local / f"report-{i}", bytes([i]))
        lists, probes = [], []
        old = self.remote / "previous"
        def during_probe(cmd, path):
            probes.append((cmd, path))
            if tighten and cmd == "MLST" and path == root:
                root.chmod(0o700)
        def during_scan(path):
            if ("MLST", root) in probes and not any(cmd == "STOR" for cmd, _ in probes):
                lists.append(path)
            if replace and path == child and not old.exists():
                root.rename(old)
                child.mkdir(parents=True)
        self.before_mlsd = during_scan
        self.on_file_command = during_probe
        self.save(self.item("reports", upload=True, policy="newer", verify=False))
        self.finish()
        if replace or tighten:
            self.assertEqual(self.saved()["reports"]["outcome"], 4)
            self.assertFalse(any(cmd == "STOR" for cmd, _ in probes))
            self.assertTrue(old.exists() if replace else root.stat().st_mode & 0o777 == 0o700)
            return
        self.assertEqual(self.saved()["reports"]["outcome"], 1)
        for entry in local.iterdir():
            self.assertEqual((child / entry.name).read_bytes(), entry.read_bytes())
        self.assertEqual(lists.count(child), 1)
        self.assertEqual(lists.count(self.remote), 0 if mode else 1 + int(self.omit_folder_id))

    def test_turbo_folder_uses_listing_for_missing_mode(self):
        self.check_turbo_folder()

    def test_turbo_folder_uses_complete_probe_without_listing_again(self):
        self.check_turbo_folder(mode=True)

    def test_turbo_folder_uses_listing_for_missing_identity(self):
        self.omit_folder_id = True
        self.check_turbo_folder()

    def test_turbo_folder_rejects_replacement_if_probe_omits_identity(self):
        self.omit_folder_id = True
        self.check_turbo_folder(replace=True)

    def test_turbo_folder_rejects_changed_mode_when_probe_omits_it(self):
        self.check_turbo_folder(tighten=True)

    def test_upload_rechecks_folder_via_listing_if_probe_omits_unique(self):
        self.omit_folder_id = True
        self.check_folder_during_upload(replace=None)

    def test_upload_rechecks_changed_folder_if_probe_omits_unique(self):
        self.omit_folder_id = True
        self.check_folder_during_upload(replace="child")

    def test_upload_rechecks_root_during_direct_discovery(self):
        self.check_folder_during_upload(nested=False)

    def test_upload_rechecks_root_during_nested_discovery(self):
        self.check_folder_during_upload()

    def test_upload_rechecks_child_during_nested_discovery(self):
        self.check_folder_during_upload(replace="child")

    def test_upload_rechecks_unchanged_folder_during_nested_discovery(self):
        self.check_folder_during_upload(replace=None)

    def test_download_preflight_checks_the_root_during_nested_discovery(self):
        source, target = self.remote / "tree", self.local / "tree"
        for folder in (source, target):
            (folder / "sub").mkdir(parents=True)
        self.put(source / "sub/notes", b"server", 1_750_000_000)
        original = self.local / "original"

        def before_mlsd(path):
            if path == source / "sub" and not original.exists():
                target.rename(original)
                (target / "sub").mkdir(parents=True)
                self.put(target / "sub/notes", b"edited")

        self.before_mlsd = before_mlsd
        self.save(self.item("tree", policy="newer"))
        self.finish()
        self.assertEqual((target / "sub/notes").read_bytes(), b"edited")
        self.assertEqual(self.saved()["tree"]["outcome"], 4)
        self.assertEqual(self.reads, [])

    def test_download_preflight_keeps_the_original_resume_prefix(self):
        source = self.remote / "docs"
        source.mkdir()
        self.put(source / "notes", b"server", 1_750_000_000)
        target = self.local / "notes"
        self.put(target, b"old")

        def before_mlsd(path):
            if path == source and target.read_bytes() == b"old":
                target.rename(self.local / "original")
                self.put(target, b"ser")

        self.before_mlsd = before_mlsd
        self.save(self.item("docs/notes", local=str(target)))
        self.finish()
        self.assertEqual(target.read_bytes(), b"ser")
        self.assertEqual(self.saved()["docs/notes"]["outcome"], 4)
        self.assertEqual(self.reads, [])

    def test_waiting_downloads_keep_local_edits(self):
        self.workers = 1
        names = ("first", "second", "third")
        for name in names:
            self.put(self.remote / name, b"server")
            if name != "third":
                self.put(self.local / name, b"before", 1_400_000_000)

        # While the sole slot is occupied, edit the waiting destinations.
        # One is new, one has its original size and modification time.
        def edit_siblings(active):
            for name in names:
                if name != active:
                    self.put(self.local / name, b"edited", 1_400_000_000)

        self.on_first_read = edit_siblings
        self.save(*(self.item(name, size=6) for name in names))
        self.finish()
        self.assertTrue(self.reads)
        results = self.saved()
        first = self.reads[0].name
        for name in names:
            self.assertEqual((self.local / name).read_bytes(), b"server" if name == first else b"edited", name)
            self.assertEqual(results[name]["outcome"], 1 if name == first else 4)
        self.assertEqual({p.name for p in self.reads}, {first})

    def test_top_level_source_changes_leave_unrelated_work_intact(self):
        jobs = []
        expected = {}
        for upload in (False, True):
            source, target = (self.local, self.remote) if upload else (self.remote, self.local)
            for case in ("folder", "file", "edited", "empty", "unchanged", "legacy"):
                name = f"{case}-{upload}"
                if case == "folder":
                    (source / name).mkdir()
                    self.put(source / name / "unselected", b"unselected")
                else:
                    self.put(source / name, b"data", 1_600_000_010 if case == "edited" else 1_600_000_000)
                saved = dict(dir=case == "file", modified=1_600_000_000_000_000_000)
                job = self.item(name, upload=upload, started=True, size=0 if case in ("empty", "legacy") else 4)
                if case != "legacy":
                    job["origin"] = saved
                jobs.append(job)
                expected[target / name] = case in ("unchanged", "legacy")
        self.save(*jobs)
        self.finish()
        result = self.saved()
        for target, copied in expected.items():
            self.assertEqual(target.exists(), copied, target.name)
            self.assertEqual(result[target.name]["outcome"], 1 if copied else 4, target.name)
            if copied:
                self.assertEqual(target.read_bytes(), b"data")
            else:
                self.assertFalse(result[target.name]["incomplete_scan"], target.name)
                self.assertIn("Recovery failed", result[target.name]["reason"], target.name)


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    unittest.main()
