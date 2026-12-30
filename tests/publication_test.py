#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Check publication and removal when metadata or command replies change."""

import hashlib
import logging
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from integrity_test import EARLY, FTPHandler, LATE, MIDDLE, StrictUploadRace, config_logging, server, write


def incomplete_reply(command, code, commands):
    class Handler(FTPHandler):
        def process_command(self, cmd, *args, **kwargs):
            commands.append(cmd)
            if cmd == command:
                self.respond(f"{code} Still waiting.")
                return
            return super().process_command(cmd, *args, **kwargs)

    return Handler


class ChecksumHandler(FTPHandler):
    proto_cmds = {**FTPHandler.proto_cmds, "XSHA256": FTPHandler.proto_cmds["SIZE"]}

    def on_connect(self):
        self._extra_feats = [*self._extra_feats, "XSHA256"]

    def ftp_XSHA256(self, path):
        self.respond("213 " + hashlib.sha256(Path(path).read_bytes()).hexdigest())


def record_stage_changes(changes):
    class Tracked(FTPHandler):
        def process_command(self, cmd, *args, **kwargs):
            if cmd in ("DELE", "RNFR", "RNTO"):
                changes.append((cmd, Path(args[0])))
            return super().process_command(cmd, *args, **kwargs)

    return Tracked


class PublicationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="miftp-audit-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.local, self.remote = self.root / "local", self.root / "remote"
        self.local.mkdir()
        self.remote.mkdir()
        self.client = self.local / "report"
        self.target = self.remote / "report"
        home = patch.dict(os.environ, HOME=str(self.root))
        home.start()
        self.addCleanup(home.stop)

    def distant(self, change=None):
        """Exercise the first-login path deterministically without a network shaper."""
        commands = self.commands = []

        class Distant(FTPHandler):
            def pre_process_command(self, line, cmd, arg):
                commands.append(cmd)
                if cmd in ("USER", "FEAT"):
                    time.sleep(.025)
                if change and change(self, cmd, arg):
                    return
                return super().pre_process_command(line, cmd, arg)

        return server(self.remote, Distant)

    def test_distant_binary_transfer_preserves_bytes_and_time(self):
        data = bytes(range(256)) * 8193 + b"\r\n\x00"
        write(self.client, data, MIDDLE)

        def grouped(handler, cmd, arg):
            # Withhold TYPE's reply until its companion has arrived.
            if cmd == "TYPE":
                handler.waiting = arg
                return True
            if cmd == "OPTS" and getattr(handler, "waiting", None):
                handler.ftp_TYPE(handler.waiting)
                handler.waiting = None

        with self.distant(grouped) as run:
            result = run("upload", self.client, "/")
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(self.commands.count("STOR"), 1)
        self.assertEqual(self.commands.count("RNTO"), 1)
        self.assertIn("LIST", self.commands)
        self.assertEqual(self.commands.count("MLSD"), 1)
        self.assertEqual(self.target.read_bytes(), data)
        self.assertEqual(self.target.stat().st_mtime, MIDDLE)
        self.client.unlink()
        with self.distant(grouped) as run:
            result = run("download", "/report", self.local)
        self.assertEqual(result.returncode, 0, result)
        self.assertIn("STAT", self.commands)
        self.assertEqual(self.commands.count("MLSD"), 1)
        self.assertEqual(self.commands.count("LIST"), 1)
        self.assertEqual(self.commands.count("RETR"), 1)
        self.assertEqual(self.client.read_bytes(), data)
        self.assertEqual(self.client.stat().st_mtime, MIDDLE)

    def test_distant_incomplete_setup_stops_before_writing(self):
        write(self.client, b"new", MIDDLE)
        for verb in ("FEAT", "TYPE", "OPTS", "XQUOTA", "MLST", "EPSV"):
            for code in (150, 350):
                def incomplete(handler, cmd, arg):
                    if cmd == verb:
                        handler.respond(f"{code} Pending.")
                        return True

                with self.subTest(verb=verb, code=code), self.distant(incomplete) as run:
                    result = run("upload", self.client, "/")
                    self.assertNotEqual(result.returncode, 0, result)
                    self.assertIn(verb, self.commands)
                    self.assertNotIn("STOR", self.commands)
                    self.assertFalse(list(self.remote.iterdir()))

    def test_distant_upload_checks_quota_again_after_login(self):
        def limit(handler, cmd, arg):
            if cmd == "XQUOTA":
                total = 999999 if self.commands.count("XQUOTA") == 1 else 2
                handler.respond(f"213-Quota\r\nDisk usage: 1\r\nDisk limit: {total}\r\n213 End.")
                return True

        write(self.client, b"new report", MIDDLE)
        with self.distant(limit) as run:
            result = run("upload", self.client, "/")
        self.assertNotEqual(result.returncode, 0, result)
        self.assertGreaterEqual(self.commands.count("XQUOTA"), 2)
        self.assertNotIn("STOR", self.commands)
        self.assertFalse(list(self.remote.iterdir()))

    def test_distant_refusal_replays_only_a_listing(self):
        write(self.client, b"upload", MIDDLE)
        for verb in ("LIST", "STOR"):
            for code in (425, 503):
                def reject(handler, cmd, arg):
                    if cmd == verb and self.commands.count(cmd) == 1:
                        handler.respond(f"{code} Connect first.")
                        return True

                self.target.unlink(missing_ok=True)
                with self.subTest(verb=verb, code=code), self.distant(reject) as run:
                    result = run("upload", self.client, "/")
                    self.assertEqual(self.commands.count("STOR"), 1, result)
                    if verb == "LIST":
                        self.assertEqual(self.commands.count("LIST"), 2)
                        self.assertEqual(result.returncode, 0, result)
                        self.assertEqual(self.target.read_bytes(), b"upload")
                    else:
                        self.assertNotEqual(result.returncode, 0, result)
                        self.assertNotIn("RNTO", self.commands)
                        self.assertFalse(self.target.exists())

    def test_distant_upload_requires_two_consistent_views(self):
        write(self.client, b"new report", MIDDLE)
        for fault in ("appeared", "link", "name", "changed_mode", "wrong_size"):
            def inconsistent(handler, cmd, arg):
                if cmd == "MLST" and arg == "/report" and fault in ("name", "changed_mode", "wrong_size"):
                    name = "other" if fault == "name" else "report"
                    mode = "600" if fault == "changed_mode" else "644"
                    size = 6 if fault == "wrong_size" else 5
                    handler.respond(f"250-Listing\r\n type=file;size={size};modify=20200101000000;"
                                    f"unique=123;unix.mode={mode}; /{name}\r\n250 End.")
                    return True
                if cmd == "LIST" and fault in ("appeared", "link"):
                    if fault == "link":
                        self.target.symlink_to("absent")
                    else:
                        write(self.target, b"other", MIDDLE)

            self.target.unlink(missing_ok=True)
            if fault not in ("appeared", "link"):
                write(self.target, b"other", MIDDLE)
                self.target.chmod(0o644)
            with self.subTest(fault=fault), self.distant(inconsistent) as run:
                result = run("upload", self.client, "/")
                self.assertNotEqual(result.returncode, 0, result)
                self.assertNotIn("STOR", self.commands)
                if fault == "link":
                    self.assertTrue(self.target.is_symlink())
                else:
                    self.assertEqual(self.target.read_bytes(), b"other")

    def test_distant_download_requires_consistent_parent_facts(self):
        write(self.target, b"server", MIDDLE)
        self.target.chmod(0o644)
        for fault in ("link", "duplicate", "size", "mode", "empty", "partial", "directory", "pending", "refused"):
            def status(handler, cmd, arg):
                if cmd != "STAT" or arg != "/":
                    return
                row = "-rw-r--r-- 1 owner group 6 Jan 01 2020 report\r\n"
                variants = {
                    "link": "lrwxrwxrwx 1 owner group 6 Jan 01 2020 report -> other\r\n",
                    "duplicate": row * 2, "size": row.replace(" 6 ", " 7 "),
                    "mode": row.replace("rw-r--r--", "rw-------"),
                    "empty": "", "partial": "-rw-r--r-- incomplete\r\n", "directory": "d" + row[1:],
                }
                if fault == "pending":
                    handler.respond("350 Waiting.")
                elif fault == "refused":
                    handler.respond("502 Unsupported.")
                else:
                    handler.respond(f'213-Status of "/":\r\n{variants[fault]}213 End of status.')
                return True

            with self.subTest(fault=fault), self.distant(status) as run:
                result = run("download", "/report", self.local)
                self.assertIn("STAT", self.commands)
                if fault == "refused":
                    self.assertEqual(result.returncode, 0, result)
                    self.assertIn("LIST", self.commands)
                    self.assertEqual(self.client.read_bytes(), b"server")
                else:
                    self.assertNotEqual(result.returncode, 0, result)
                    self.assertNotIn("RETR", self.commands)
                    self.assertFalse(self.client.exists())

    def test_distant_folder_still_checks_the_contents(self):
        source = self.remote / "folder"
        source.mkdir()
        write(source / "report", b"inside", MIDDLE)
        with self.distant() as run:
            result = run("download", "/folder", self.local)
        self.assertEqual(result.returncode, 0, result)
        self.assertIn("STAT", self.commands)
        # Check both views of the parent and both views of the children.
        self.assertEqual(self.commands.count("MLSD"), 2)
        self.assertEqual(self.commands.count("LIST"), 2)
        dest = self.local / "folder" / "report"
        self.assertEqual(dest.read_bytes(), b"inside")
        self.assertEqual(dest.stat().st_mtime, MIDDLE)

    def test_distant_unfinished_publication_does_not_rename_or_delete_other_data(self):
        write(self.client, b"upload", MIDDLE)
        for verb in ("MFMT", "SIZE", "MLST"):
            def unfinished(handler, cmd, arg):
                if cmd == verb and "STOR" in self.commands and "USER" not in self.commands[self.commands.index("STOR"):]:
                    stage, = self.remote.iterdir()
                    write(stage, b"edited", MIDDLE)
                    handler.respond("350 Not finished.")
                    return True

            with self.subTest(verb=verb), self.distant(unfinished) as run:
                result = run("upload", self.client, "/")
                self.assertNotEqual(result.returncode, 0, result)
                self.assertEqual(self.commands.count("STOR"), 1)
                self.assertNotIn("RNFR", self.commands)
                self.assertNotIn("RNTO", self.commands)
                self.assertNotIn("DELE", self.commands)
                self.assertFalse(self.target.exists())
                draft, = self.remote.iterdir()
                self.assertEqual(draft.read_bytes(), b"edited")
                draft.unlink()

    def test_distant_upload_ambiguous_absence_uses_both_listings(self):
        def denied(handler, cmd, arg):
            if cmd == "MLST" and arg == "/report" and "STOR" not in self.commands:
                handler.respond("550 Permission denied.")
                return True

        write(self.client, b"upload", MIDDLE)
        with self.distant(denied) as run:
            result = run("upload", self.client, "/")
        self.assertEqual(result.returncode, 0, result)
        self.assertIn("MLSD", self.commands)
        self.assertIn("LIST", self.commands)
        self.assertEqual(self.target.read_bytes(), b"upload")

    def test_distant_upload_requires_agreement_with_machine_listing(self):
        # A server may return an incomplete LIST and omit a name from
        # MLST. A complete MLSD can still refute apparent absence.
        def incomplete(handler, cmd, arg):
            if cmd == "MLST" and arg == "/report":
                handler.respond("550 No such file or directory.")
                return True
            if cmd == "LIST":
                handler.push_dtp_data(b"", cmd=cmd)
                return True

        write(self.client, b"client", MIDDLE)
        for flags in ([], ["--skip"], ["--newer"], ["--resume"], ["--verify"],
                      ["--verify-existing"], ["--transfer-type", "ascii"]):
            with self.subTest(flags=flags):
                write(self.target, b"server", LATE)
                with self.distant(incomplete) as run:
                    result = run(*flags, "upload", self.client, "/")
                self.assertEqual(self.target.read_bytes(), b"server", (self.commands, result))
                self.assertEqual(self.target.stat().st_mtime, LATE)
                self.assertNotEqual(result.returncode, 0, result)
                self.assertNotIn("STOR", self.commands)
                self.assertNotIn("RNTO", self.commands)

    def test_distant_replacement_requires_consistent_machine_facts(self):
        # LIST and MLST see the current file, but MLSD disagrees.
        write(self.client, b"client", MIDDLE)
        for change in ("absent", "size", "mode", "link", "identity", "date"):
            def disagree(handler, cmd, arg):
                if cmd != "MLSD":
                    return
                row = "type=file;size=6;modify=20260101000000;unix.mode=644; report\r\n"
                rows = {
                    "absent": "",
                    "size": row.replace("size=6", "size=7"),
                    "mode": row.replace("mode=644", "mode=600"),
                    "link": row.replace("type=file", "type=OS.unix=slink"),
                    "identity": "unique=previous;" + row,
                    "date": row.replace("2026", "2022"),
                }
                handler.push_dtp_data(rows[change].encode(), cmd=cmd)
                return True

            with self.subTest(change=change):
                write(self.target, b"server", LATE)
                self.target.chmod(0o644)
                with self.distant(disagree) as run:
                    result = run("upload", self.client, "/")
                self.assertEqual(self.target.read_bytes(), b"server", (self.commands, result))
                self.assertEqual(self.target.stat().st_mtime, LATE)
                self.assertNotEqual(result.returncode, 0, result)
                self.assertNotIn("RNTO", self.commands)

    def test_distant_incomplete_facts_cannot_erase_a_conflict(self):
        # A precise size or mode is evidence even if Unique and Modify
        # are missing. Neither a listing nor an OPTS refusal cancels it.
        for direction in ("download", "upload"):
            for refused in (False, True):
                def partial(handler, cmd, arg):
                    if refused and cmd == "OPTS" and arg.startswith("MLST"):
                        handler.respond("501 Unsupported MLST options.")
                        return True
                    if cmd == "MLST" and arg == "/report":
                        handler.respond("250-Listing follows\r\n type=file;size=31; /report\r\n250 End.")
                        return True

                with self.subTest(direction=direction, refused=refused):
                    write(self.client, b"client", LATE)
                    write(self.target, b"server", MIDDLE)
                    with self.distant(partial) as run:
                        if direction == "download":
                            result = run("download", "/report", self.local)
                        else:
                            result = run("upload", self.client, "/")
                    self.assertIn("MLST", self.commands)
                    self.assertNotIn("STOR", self.commands)
                    self.assertNotIn("RETR", self.commands)
                    self.assertNotEqual(result.returncode, 0, result)
                    self.assertEqual(self.client.read_bytes(), b"client")
                    self.assertEqual(self.target.read_bytes(), b"server")

    def test_distant_positive_status_vetoes_ambiguous_machine_reply(self):
        # A positive literal status must not be lost when MLST is
        # ambiguous and the subsequent parent views omit the name.
        def conflict(handler, cmd, arg):
            if "STOR" in self.commands and arg == "/report":
                if cmd == "MLST":
                    handler.respond("550 Permission denied.")
                    return True
                if cmd == "STAT":
                    handler.respond('213-Status of "/report":\r\n-rw-r--r-- 1 0 0 6 Dec 28 20:19 report\r\n213 End of status.')
                    return True

        write(self.client, b"client", MIDDLE)
        with self.distant(conflict) as run:
            result = run("upload", self.client, "/")
        self.assertIn("STOR", self.commands)
        self.assertIn("STAT", self.commands[self.commands.index("STOR"):])
        self.assertNotIn("RNFR", self.commands)
        self.assertNotIn("RNTO", self.commands)
        self.assertNotEqual(result.returncode, 0, result)
        self.assertFalse(self.target.exists())

    def test_distant_upload_refuses_late_destination_when_mlst_reports_absence(self):
        # The destination was absent from every initial view. A second
        # writer creates it while our private stage is being uploaded.
        # MLST on a dangling link reports genuine ENOENT on pyftpdlib.
        write(self.client, b"client", MIDDLE)
        for change in ("file", "dangling", "visible"):
            def appear(handler, cmd, arg):
                if cmd == "STOR":
                    if change == "dangling":
                        self.target.symlink_to("missing")
                    else:
                        write(self.target, b"arrived", LATE)
                if change == "file" and cmd == "MLST" and arg == "/report" and "STOR" in self.commands:
                    handler.respond("550 No such file or directory.")
                    return True

            with self.subTest(change=change):
                self.target.unlink(missing_ok=True)
                with self.distant(appear) as run:
                    result = run("upload", self.client, "/")
                self.assertEqual(self.commands.count("STOR"), 1, result)
                if change == "dangling":
                    self.assertTrue(self.target.is_symlink(), (self.commands, result))
                    self.assertEqual(str(self.target.readlink()), "missing")
                else:
                    self.assertEqual(self.target.read_bytes(), b"arrived", (self.commands, result))
                    self.assertEqual(self.target.stat().st_mtime, LATE)
                self.assertNotEqual(result.returncode, 0, result)
                self.assertNotIn("RNFR", self.commands)
                self.assertNotIn("RNTO", self.commands)

    def test_distant_download_requires_consistent_source_views(self):
        # MLST may follow a link. Some servers also follow links in STAT
        # but correctly identify them in LIST, or only in MLSD.
        real = self.remote / "real"
        write(real, b"server", MIDDLE)
        real.chmod(0o644)
        for view in ("LIST", "MLSD"):
            def inconsistent(handler, cmd, arg):
                if view == "LIST" and cmd == "STAT" and arg == "/":
                    row = "-rw-r--r-- 1 owner group 6 Jan 01 2020 {}\r\n"
                    rows = row.format("real") + row.format("report")
                    handler.respond(f'213-Status of "/":\r\n{rows}213 End of status.')
                    return True
                if view == "MLSD" and cmd == "MLSD":
                    row = b"type=OS.unix=slink;size=6;modify=20200101000000; report\r\n"
                    handler.push_dtp_data(row, cmd=cmd)
                    return True

            with self.subTest(view=view):
                self.target.unlink(missing_ok=True)
                if view == "LIST":
                    self.target.symlink_to("real")
                else:
                    write(self.target, b"server", MIDDLE)
                    self.target.chmod(0o644)
                write(self.client, b"client", LATE)
                with self.distant(inconsistent) as run:
                    result = run("download", "/report", self.local)
                self.assertEqual(self.client.read_bytes(), b"client", (self.commands, result))
                self.assertEqual(self.client.stat().st_mtime, LATE)
                self.assertNotEqual(result.returncode, 0, result)
                self.assertNotIn("RETR", self.commands)

    def publication_race(self, change, status, flags=(), name="report"):
        # An ordinary LAN login uses the same final publication checks
        # without grouping. Keep each temporary name in its own directory.
        folder = self.remote / str(len(list(self.remote.iterdir())))
        folder.mkdir()
        target = folder / name
        source = self.local / name
        write(source, b"client", MIDDLE)
        requests = []
        stored = []
        statuses = {
            "unsupported": "502 Unsupported command.",
            "session": "211-FTP server status\r\n Logged in\r\n211 End of status.",
            "denied": "550 Permission denied.",
            "pending": "350 Still waiting.",
            "preliminary": "150 Opening data connection.",
        }

        class Handler(FTPHandler):
            def pre_process_command(self, line, cmd, arg):
                requests.append((cmd, arg) if cmd in ("MLST", "STAT", "MLSD", "LIST") else (cmd, ""))
                return super().pre_process_command(line, cmd, arg)

            def ftp_STOR(self, path, mode="w"):
                stored.append(Path(path))
                if change == "link":
                    target.symlink_to("missing")
                elif change == "file":
                    write(target, b"arrived", LATE)
                elif change == "directory":
                    target.mkdir()
                return super().ftp_STOR(path, mode)

            def ftp_MLST(self, path):
                if stored and Path(path) == target:
                    if change == "after":
                        write(target, b"arrived", LATE)
                    if change in ("file", "directory", "after"):
                        return self.respond("550 No such file or directory.")
                return super().ftp_MLST(path)

            def ftp_STAT(self, path):
                if stored and Path(path) == target and status in statuses:
                    return self.respond(statuses[status])
                return super().ftp_STAT(path)

        with server(folder, Handler) as run:
            result = run(*flags, "upload", source, "/")
        commands = [verb for verb, _ in requests]
        self.assertEqual(len(stored), 1, (requests, result))
        if "[" in name:
            self.assertNotIn(("STAT", "/" + name), requests)
        if change == "absent" and status not in ("pending", "preliminary"):
            self.assertEqual(result.returncode, 0, (requests, result))
            self.assertEqual(target.read_bytes(), b"client")
            self.assertEqual(target.stat().st_mtime, MIDDLE)
            self.assertEqual(list(folder.iterdir()), [target])
            return
        self.assertNotIn("RNFR", commands, (requests, result))
        self.assertNotIn("RNTO", commands)
        self.assertNotEqual(result.returncode, 0, result)
        if change == "link":
            self.assertTrue(target.is_symlink(), requests)
            self.assertEqual(str(target.readlink()), "missing")
        elif change == "directory":
            self.assertTrue(target.is_dir())
        elif change == "absent":
            self.assertFalse(target.exists())
        else:
            self.assertEqual(target.read_bytes(), b"arrived")
            self.assertEqual(target.stat().st_mtime, LATE)

    def test_publication_requires_fresh_literal_absence(self):
        for change in ("link", "file", "after", "directory", "absent"):
            for status in ("normal", "unsupported", "session", "denied"):
                with self.subTest(change=change, status=status):
                    self.publication_race(change, status)

    def test_publication_keeps_incomplete_status_off_the_rename_path(self):
        for status in ("pending", "preliminary"):
            with self.subTest(status=status):
                self.publication_race("absent", status)

    def test_publication_preserves_late_link_under_other_policies(self):
        for flag in ("--skip", "--newer", "--resume", "--verify", "--verify-existing"):
            with self.subTest(flag=flag):
                self.publication_race("link", "normal", [flag])

    def test_publication_rechecks_glob_name_without_literal_stat(self):
        for change in ("link", "file", "absent"):
            with self.subTest(change=change):
                self.publication_race(change, "normal", name="report[1].txt")

    def test_turbo_advertisement_alone_cannot_authorize_missing_file(self):
        write(self.client, b"client", MIDDLE)
        target = self.target
        requests = []

        class Handler(FTPHandler):
            def on_connect(self):
                self._extra_feats = [*self._extra_feats, "TURBO"]

            def pre_process_command(self, line, cmd, arg):
                requests.append(cmd)
                if cmd == "STOR":
                    target.symlink_to("missing")
                return super().pre_process_command(line, cmd, arg)

        with server(self.remote, Handler) as run:
            result = run("upload", self.client, "/")
        self.assertIn("STOR", requests, result)
        self.assertTrue(target.is_symlink(), (requests, result))
        self.assertEqual(str(target.readlink()), "missing")
        self.assertNotIn("RNFR", requests)
        self.assertNotIn("RNTO", requests)
        self.assertNotEqual(result.returncode, 0, result)

    def test_distant_replacement_keeps_link_to_same_original(self):
        write(self.client, b"client", MIDDLE)
        for status in ("normal", "unsupported"):
            def change(handler, cmd, arg):
                if cmd == "STOR":
                    self.target.rename(original)
                    self.target.symlink_to(original.name)
                if status == "unsupported" and cmd == "STAT":
                    handler.respond("502 Unsupported command.")
                    return True

            with self.subTest(status=status):
                original = self.remote / ("original-" + status)
                self.target.unlink(missing_ok=True)
                write(self.target, b"server", LATE)
                with self.distant(change) as run:
                    result = run("upload", self.client, "/")
                self.assertIn("STOR", self.commands, result)
                self.assertTrue(self.target.is_symlink(), (self.commands, result))
                self.assertEqual(str(self.target.readlink()), original.name)
                self.assertEqual(original.read_bytes(), b"server")
                self.assertNotIn("RNFR", self.commands)
                self.assertNotIn("RNTO", self.commands)
                self.assertNotEqual(result.returncode, 0, result)

    def test_retry_keeps_first_local_destination(self):
        write(self.target, b"server", MIDDLE)
        client = self.client
        for policy, existed, interrupt in (([], False, False), ([], True, True),
                                           (["--resume"], True, False), (["--newer"], True, False)):
            with self.subTest(policy=policy, existed=existed, interrupt=interrupt):
                client.unlink(missing_ok=True)
                if existed:
                    write(client, b"old", EARLY)
                reads = []

                class Handler(FTPHandler):
                    def ftp_RETR(self, path):
                        reads.append(path)
                        if len(reads) == 1:
                            # Preserve the date for --newer so an approved
                            # replacement cannot be inferred from ordering.
                            write(client, b"my edit", EARLY if policy == ["--newer"] else LATE)
                            if interrupt:
                                return self.respond("451 Please retry.")
                        return super().ftp_RETR(path)

                with server(self.remote, Handler) as run:
                    result = run("--retries", "1", *policy, "download", "/report", self.local)
                self.assertTrue(reads, result)
                self.assertEqual(client.read_bytes(), b"my edit", result)
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(list(self.local.iterdir()), [client])

    def test_retry_keeps_first_upload_source(self):
        client = self.client
        for edit in (True, False):
            with self.subTest(edit=edit):
                write(client, b"client", MIDDLE)
                write(self.target, b"server", EARLY)
                stores = []

                class Handler(FTPHandler):
                    def ftp_STOR(self, path, mode="w"):
                        stores.append(path)
                        if len(stores) == 1:
                            if edit:
                                write(client, b"edited", LATE)
                            return self.respond("451 Please retry.")
                        return super().ftp_STOR(path, mode)

                with server(self.remote, Handler) as run:
                    result = run("--retries", "1", "--newer", "upload", client, "/")
                self.assertEqual(self.target.read_bytes(), b"server" if edit else b"client", result)
                self.assertEqual(result.returncode, int(edit), result)
                self.assertEqual(len(stores), 1 if edit else 2)
                self.assertEqual(list(self.remote.iterdir()), [self.target])

    def test_upload_changed_while_waiting_for_worker(self):
        files = [self.local / name for name in ("first", "second")]
        for path in files:
            write(path, b"client", MIDDLE)
        stores = []

        class Handler(FTPHandler):
            def ftp_STOR(self, path, mode="w"):
                stores.append(path)
                if len(stores) == 1:
                    # Both sizes and times were collected during the scan.
                    for source in files:
                        write(source, b"edited", LATE)
                return super().ftp_STOR(path, mode)

        with server(self.remote, Handler) as run:
            result = run("-j", "1", "upload", self.local, "/")
        self.assertEqual(result.returncode, 1, result)
        self.assertEqual(len(stores), 1, result)
        self.assertFalse(list((self.remote / self.local.name).iterdir()), result)

    def test_download_keeps_local_edits_while_waiting_for_a_reply(self):
        write(self.target, b"server", MIDDLE)
        local = self.local
        for reply in (451, 426, 226):
            with self.subTest(reply=reply):
                write(self.client, b"original", EARLY)
                reads = []
                edits = []

                class Handler(FTPHandler):
                    waiting = False

                    def ftp_RETR(self, path):
                        reads.append(path)
                        if len(reads) == 1:
                            if reply == 451:
                                stage, = local.glob(".miftp-*.part")
                                edits.append(stage)
                                write(stage, b"edited", LATE)
                                return self.respond("451 Retry later.")
                            self.waiting = True
                        return super().ftp_RETR(path)

                    def respond(self, message, *args, **kwargs):
                        if self.waiting and message.startswith("226"):
                            self.waiting = False
                            stage, = local.glob(".miftp-*.part")
                            deadline = time.monotonic() + 1
                            while stage.read_bytes() != b"server" and time.monotonic() < deadline:
                                time.sleep(0.001)
                            if stage.read_bytes() == b"server":
                                # All data arrived. The client is waiting for
                                # the server to report success or interruption.
                                time.sleep(0.01)
                                edits.append(stage)
                                write(stage, b"edited", LATE)
                            if reply == 426:
                                message = "426 Transfer aborted."
                        return super().respond(message, *args, **kwargs)

                with server(self.remote, Handler) as run:
                    result = run("--retries", "1", "download", "/report", local)
                self.assertEqual(len(edits), 1, result)
                self.assertEqual(len(reads), 1, result)
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(self.client.read_bytes(), b"original")
                self.assertEqual(edits[0].read_bytes(), b"edited")
                self.assertIn(edits[0].name, result.stderr)
                edits[0].unlink()

    def test_queued_download_keeps_local_changes_before_worker_starts(self):
        folder = self.remote / "tree"
        local = self.local / folder.name
        folder.mkdir()
        local.mkdir()
        names = ("one", "two")
        for name in names:
            write(folder / name, b"server", MIDDLE)
        for existed in (False, True):
            with self.subTest(existed=existed):
                for name in names:
                    (local / name).unlink(missing_ok=True)
                    if existed:
                        write(local / name, b"before", EARLY)
                reads, edits = [], []

                class Handler(FTPHandler):
                    def ftp_RETR(self, path):
                        reads.append(Path(path).name)
                        if len(reads) == 1:
                            # Both files have been scanned. Edit only the
                            # sibling waiting for the single worker.
                            edits.append(next(name for name in names if name != reads[0]))
                            write(local / edits[0], b"edited", EARLY)
                        return super().ftp_RETR(path)

                with server(self.remote, Handler) as run:
                    result = run("-j", "1", "download", "/tree", self.local)
                self.assertTrue(edits, result)
                self.assertEqual((local / edits[0]).read_bytes(), b"edited", result)
                self.assertEqual((local / reads[0]).read_bytes(), b"server", result)
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(len(reads), 1, result)
                self.assertFalse(list(local.glob("*.part")))

    def test_fresh_upload_does_not_skip_or_resume_a_late_file(self):
        write(self.client, b"client", MIDDLE)
        target = self.target
        for policy in ("--resume", "--skip"):
            for late in (False, True):
                with self.subTest(policy=policy, late=late):
                    target.unlink(missing_ok=True)
                    probes = []

                    class Handler(FTPHandler):
                        def ftp_LIST(self, path):
                            result = super().ftp_LIST(path)
                            if late:
                                # Both directory views have captured the empty folder.
                                write(target, b"client" if policy == "--resume" else b"server", LATE)
                            return result

                        def ftp_SIZE(self, path):
                            if Path(path) == target:
                                probes.append("SIZE")
                            return super().ftp_SIZE(path)

                        def ftp_MLST(self, path):
                            if Path(path) == target:
                                probes.append("MLST")
                            return super().ftp_MLST(path)

                    with server(self.remote, Handler) as run:
                        result = run(policy, "upload", self.client, "/")
                    self.assertEqual(result.returncode, int(late), result)
                    self.assertEqual(probes, ["MLST"])
                    self.assertEqual(target.read_bytes(), b"server" if late and policy == "--skip" else b"client")
                    self.assertEqual(target.stat().st_mtime, LATE if late else MIDDLE)
                    self.assertEqual(list(self.remote.iterdir()), [target])

    def test_remote_changes_after_scan(self):
        target = self.target
        write(self.client, b"client", MIDDLE)
        for policy in ([], ["--newer"], ["--resume"], ["--skip"]):
            for case in ("appeared", "same-second", "timestamp", "interrupted"):
                with self.subTest(policy=policy, case=case):
                    target.unlink(missing_ok=True)
                    if case != "appeared":
                        write(target, b"old", EARLY)
                    stores = []
                    renames = []

                    class Handler(FTPHandler):
                        def ftp_STOR(self, path, mode="w"):
                            stores.append(path)
                            if len(stores) == 1:
                                if case == "timestamp":
                                    os.utime(target, (LATE, LATE))
                                else:
                                    write(target, b"another edit", EARLY)
                                if case == "interrupted":
                                    return self.respond("451 Please retry.")
                            return super().ftp_STOR(path, mode)

                        def ftp_RNTO(self, path):
                            renames.append(path)
                            return super().ftp_RNTO(path)

                    with server(self.remote, Handler) as run:
                        retries = "1" if case == "interrupted" else "0"
                        result = run("--retries", retries, *policy, "upload", self.client, "/")
                    self.assertTrue(stores, result)
                    self.assertFalse(renames, result)
                    self.assertEqual(target.read_bytes(), b"old" if case == "timestamp" else b"another edit", result)
                    self.assertEqual(result.returncode, 1, result)
                    self.assertEqual(list(self.remote.iterdir()), [target])

    def test_replacement_rechecks_destination_unique_after_readback(self):
        target = self.target
        write(self.client, b"client", MIDDLE)
        for case in ("clean", "swap", "omitted", "omitted-swap", "lost", "contradiction"):
            with self.subTest(case=case):
                write(target, b"original", EARLY)
                reads, lists, probes, renames = [], [], [], []

                class Handler(FTPHandler):
                    def ftp_RETR(self, path):
                        reads.append(Path(path))
                        return super().ftp_RETR(path)

                    def ftp_MLST(self, path):
                        # Inject at the final metadata check after both
                        # content comparisons, independent of any retries.
                        if Path(path) == target and reads.count(target) >= 2:
                            probes.append(path)
                            if case in ("swap", "omitted-swap"):
                                # The handle read earlier still named the approved
                                # bytes. Keep its time, mode and length on a new inode.
                                other = target.with_name("replacement")
                                write(other, b"exchange", EARLY)
                                other.chmod(target.stat().st_mode & 0o777)
                                other.replace(target)
                            if case == "contradiction":
                                return self.respond("250-Listing\r\n type=file;size=9; /report\r\n250 End")
                            if case in ("omitted", "omitted-swap", "lost"):
                                self._current_facts = [f for f in self._current_facts if f != "unique"]
                        return super().ftp_MLST(path)

                    def ftp_MLSD(self, path):
                        if probes:
                            lists.append(path)
                            if case != "lost":
                                self._current_facts = [*self._current_facts, "unique"]
                        return super().ftp_MLSD(path)

                    def ftp_RNTO(self, path):
                        renames.append(path)
                        return super().ftp_RNTO(path)

                with server(self.remote, Handler) as run:
                    result = run("--verify-existing", "upload", self.client, "/")
                ok = case in ("clean", "omitted")
                self.assertEqual(probes, [str(target)], result)
                self.assertEqual(len(lists), int(case in ("omitted", "omitted-swap", "lost")), result)
                self.assertEqual(renames, [str(target)] if ok else [], result)
                self.assertEqual(result.returncode, int(not ok), result)
                current = b"exchange" if case in ("swap", "omitted-swap") else b"original"
                self.assertEqual(target.read_bytes(), b"client" if ok else current, result)

    def test_upload_tree_keeps_one_inventory_and_rechecks_new_names(self):
        target = self.remote / self.local.name
        for i in range(32):
            write(self.local / str(i), b"upload", MIDDLE)
        commands = []

        class Handler(FTPHandler):
            def process_command(self, cmd, *args, **kwargs):
                commands.append(cmd)
                return super().process_command(cmd, *args, **kwargs)

            def ftp_STOR(self, path, mode="w"):
                if commands.count("STOR") == 1:
                    for i in range(32):
                        write(target / str(i), b"other writer", LATE)
                return super().ftp_STOR(path, mode)

        with server(self.remote, Handler) as run:
            result = run("-j", "1", "upload", self.local, "/")
        self.assertEqual(commands.count("STOR"), 1)
        self.assertNotIn("RNTO", commands)
        self.assertEqual(result.returncode, 1, result)
        self.assertEqual(len(list(target.iterdir())), 32)
        for entry in target.iterdir():
            self.assertEqual(entry.read_bytes(), b"other writer")
        # Only a single readback and final parent check are needed to
        # prove ownership of the one rejected upload before deletion.
        self.assertEqual(commands.count("RETR"), 1, commands)
        self.assertEqual(commands.count("DELE"), 1, commands)
        readback = commands.index("RETR")
        for listing in ("MLSD", "LIST"):
            self.assertLessEqual(commands[:readback].count(listing), 2, commands)
            self.assertLessEqual(commands[readback:].count(listing), 1, commands)

    def test_newer_upload_rejects_malformed_mdtm_separator(self):
        write(self.client, b"client", MIDDLE)
        write(self.target, b"server", EARLY)

        class Handler(FTPHandler):
            def ftp_MDTM(self, path):
                self.respond("213X20150101000000")

        with server(self.remote, Handler) as run:
            result = run("--newer", "upload", self.client, "/")
        self.assertEqual(self.target.read_bytes(), b"server", result)
        self.assertEqual(result.returncode, 1, result)

    def test_newer_does_not_trust_stale_mlst_over_mdtm(self):
        write(self.client, b"client", MIDDLE)
        write(self.target, b"old", EARLY)
        target = self.target

        class Handler(FTPHandler):
            def ftp_STOR(self, path, mode="w"):
                write(target, b"new", LATE)
                return super().ftp_STOR(path, mode)

            def ftp_MLST(self, path):
                if Path(path) == target:
                    self.push("250-Listing\r\n type=file;size=3;modify=20150101000000;unix.mode=0644; /report\r\n")
                    return self.respond("250 End.")
                return super().ftp_MLST(path)

        with server(self.remote, Handler) as run:
            result = run("--newer", "upload", self.client, "/")
        self.assertEqual(target.read_bytes(), b"new", result)
        self.assertEqual(result.returncode, 1, result)

    def test_changed_permissions_block_publication(self):
        write(self.client, b"client", MIDDLE)
        write(self.target, b"private", EARLY)
        self.target.chmod(0o644)
        target = self.target

        class Handler(FTPHandler):
            def ftp_MFMT(self, path, timeval):
                target.chmod(0o600)
                return super().ftp_MFMT(path, timeval)

        with server(self.remote, Handler) as run:
            result = run("upload", self.client, "/")
        self.assertEqual(target.stat().st_mode & 0o777, 0o600, result)
        self.assertEqual(target.read_bytes(), b"private", result)
        self.assertEqual(result.returncode, 1, result)

    def test_download_rejects_changed_source_before_replacing_local_files(self):
        target = self.target
        for policy in ([], ["--resume"], ["--skip"]):
            with self.subTest(policy=policy):
                write(self.client, b"home", MIDDLE)
                write(target, b"server", LATE)
                reads = []

                class Handler(FTPHandler):
                    def ftp_RETR(self, path):
                        reads.append(path)
                        if len(reads) == 1:
                            write(target, b"oldest", EARLY)
                        return super().ftp_RETR(path)

                with server(self.remote, Handler) as run:
                    result = run("--retries", "1", *policy, "download", "/report", self.local)
                self.assertTrue(reads, result)
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(self.client.read_bytes(), b"home", result)
                self.assertEqual(list(self.local.iterdir()), [self.client])

    def test_download_rejects_partial_facts_at_timestamp_fallback(self):
        # An MLST reply can omit size or Modify. Conflicting facts from
        # that reply must survive a complete but older directory listing.
        for first, second in (("modify=20261030123000;", ""),
                              ("size=6;", "modify=20261030123000;"),
                              ("size=6;unique=A;", "size=6;unique=B;modify=20260101000000;")):
            with self.subTest(first=first, second=second):
                client, target = self.local / "report", self.remote / "report"
                write(client, b"local", MIDDLE)
                write(target, b"server", LATE)
                checks = []

                class Handler(FTPHandler):
                    def ftp_FEAT(self, line):
                        self.respond("211-Features\r\n MLST type*;size*;modify*;unique*;\r\n SIZE\r\n EPSV\r\n211 End")

                    def ftp_MLSD(self, path):
                        return self.push_dtp_data(b"type=file;size=6;modify=20260101000000; report\r\n", cmd="MLSD")

                    def ftp_MLST(self, path):
                        checks.append(path)
                        facts = first if len(checks) == 1 else second
                        self.respond(f"250-File\r\n type=file;{facts} /report\r\n250 End")

                with server(self.remote, Handler) as run:
                    result = run("download", "/report", self.local)
                self.assertEqual(len(checks), 2 if second else 1, result)
                self.assertEqual(client.read_bytes(), b"local", result)
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(list(self.local.iterdir()), [client])

    def test_download_rechecks_identity_in_timestamp_fallback(self):
        for change in (False, True):
            with self.subTest(changed=change):
                client, target = self.local / "report", self.remote / "report"
                write(client, b"local", MIDDLE)
                write(target, b"server", LATE)
                checks = []

                class Handler(FTPHandler):
                    def ftp_FEAT(self, line):
                        self.respond("211-Features\r\n MLST type*;size*;modify*;unique*;\r\n SIZE\r\n EPSV\r\n211 End")

                    def ftp_MLST(self, path):
                        checks.append(path)
                        if change and len(checks) == 2:
                            other = target.with_suffix(".new")
                            write(other, b"edited", LATE)
                            other.replace(target)
                        facts = self._current_facts
                        try:
                            if len(checks) == 1:
                                self._current_facts = [key for key in facts if key != "modify"]
                            return super().ftp_MLST(path)
                        finally:
                            self._current_facts = facts

                with server(self.remote, Handler) as run:
                    result = run("download", "/report", self.local)
                self.assertEqual(len(checks), 2, result)
                self.assertEqual(client.read_bytes(), b"local" if change else b"server", result)
                self.assertEqual(result.returncode, 1 if change else 0, result)
                self.assertEqual(list(self.local.iterdir()), [client])

    def test_download_preserves_local_file_if_remote_identity_changes(self):
        for folder in (False, True):
            for policy in ([], ["--resume"], ["--newer"], ["--skip"], ["--verify"], ["--verify-existing"]):
                with self.subTest(folder=folder, policy=policy):
                    base = self.remote / "reports" if folder else self.remote
                    dest = self.local / "reports" if folder else self.local
                    base.mkdir(exist_ok=True)
                    dest.mkdir(exist_ok=True)
                    target = base / "report"
                    client = dest / "report"
                    original = b"se" if policy == ["--resume"] else b"home"
                    write(client, original, MIDDLE)
                    write(target, b"server", LATE)
                    first = target.stat()
                    reads = []

                    class Handler(FTPHandler):
                        def ftp_RETR(self, path):
                            reads.append(path)
                            if len(reads) == 1:
                                changed = target.with_suffix(".new")
                                write(changed, b"secret", LATE)
                                changed.replace(target)
                            return super().ftp_RETR(path)

                    with server(self.remote, Handler) as run:
                        result = run(*policy, "download", "/reports" if folder else "/report", self.local)
                    self.assertTrue(reads, result)
                    last = target.stat()
                    self.assertNotEqual(first.st_ino, last.st_ino)
                    self.assertEqual((first.st_size, first.st_mtime_ns, first.st_mode),
                                     (last.st_size, last.st_mtime_ns, last.st_mode))
                    self.assertEqual(target.read_bytes(), b"secret")
                    self.assertEqual(client.read_bytes(), original, result)
                    self.assertEqual(result.returncode, 1, result)
                    self.assertFalse(any(p.name.endswith(".part") for p in dest.iterdir()))

    def test_newer_download_mdtm_changed_despite_stale_mlst(self):
        write(self.client, b"client", MIDDLE)
        write(self.target, b"server", LATE)
        target = self.target

        class Handler(FTPHandler):
            def ftp_RETR(self, path):
                write(target, b"oldest", EARLY)
                return super().ftp_RETR(path)

            def ftp_MLST(self, path):
                self.push("250-Listing\r\n type=file;size=6;modify=20260101000000; /report\r\n")
                return self.respond("250 End.")

        with server(self.remote, Handler) as run:
            result = run("--newer", "download", "/report", self.local)
        self.assertEqual(self.client.read_bytes(), b"client", result)
        self.assertEqual(result.returncode, 1, result)

    def test_xsha256_requires_a_valid_digest(self):
        write(self.target, b"server", MIDDLE)
        digest = hashlib.sha256(b"server").hexdigest()
        for value in (digest.upper(), "z" * 64, digest[:60]):
            class Handler(ChecksumHandler):
                def ftp_XSHA256(self, path):
                    self.respond("213 " + value)

            with self.subTest(value=value), server(self.remote, Handler) as run:
                result = run("sha256", "/report")
                if value == digest.upper():
                    self.assertEqual(result.returncode, 0, result)
                    self.assertIn(digest, result.stdout)
                else:
                    self.assertEqual(result.returncode, 1, result)

    def test_cli_checksum_requires_the_entire_file(self):
        write(self.target, b"full file", EARLY)

        class Handler(FTPHandler):
            def ftp_RETR(self, path):
                self.push_dtp_data(b"full", cmd="RETR")

        with server(self.remote, Handler) as run:
            result = run("sha256", "/report")
        self.assertNotEqual(result.returncode, 0, result)
        self.assertNotIn(hashlib.sha256(b"full").hexdigest(), result.stdout)
        self.assertIn("Incomplete verification read", result.stderr)

    def test_verification_blocks_require_ordered_complete_bytes(self):
        # Distinct blocks detect stale buffers, swaps and misplaced tails.
        full = b"".join(bytes([i]) * (512 * 1024) for i in range(16))
        for data in (full, full + b"uneven tail"):
            with self.subTest(length=len(data)):
                write(self.target, data, EARLY)
                with server(self.remote, FTPHandler) as run:
                    result = run("sha256", "/report")
                self.assertEqual(result.returncode, 0, result)
                self.assertIn(hashlib.sha256(data).hexdigest(), result.stdout)

        for readback, reason in ((full, "Incomplete verification read"),
                                 (full + b"xy", "Verification size changed")):
            with self.subTest(length=len(readback)):
                write(self.target, full + b"x", EARLY)

                class Handler(FTPHandler):
                    def ftp_RETR(self, path):
                        self.push_dtp_data(readback, cmd="RETR")

                with server(self.remote, Handler) as run:
                    result = run("sha256", "/report")
                self.assertEqual(result.returncode, 1, result)
                self.assertIn(reason, result.stderr)
                self.assertNotIn(hashlib.sha256(readback).hexdigest(), result.stdout)

    def test_wrong_block_in_large_readback_cannot_publish(self):
        data = b"".join(bytes([i]) * (512 * 1024) for i in range(17)) + b"tail"
        write(self.client, data, MIDDLE)
        write(self.target, b"previous", EARLY)
        target = self.target
        reads = []

        class Handler(FTPHandler):
            def ftp_RETR(self, path):
                if Path(path) != target:
                    reads.append(Path(path))
                    where = 6 * 1024 * 1024 - 1
                    response = data[:where] + b"!" + data[where + 1:]
                    return self.push_dtp_data(response, cmd="RETR")
                return super().ftp_RETR(path)

        with server(self.remote, Handler) as run:
            result = run("--verify", "--retries", "0", "upload", self.client, "/")
        self.assertEqual(result.returncode, 1, result)
        self.assertIn("SHA-256 mismatch", result.stderr)
        self.assertTrue(reads)
        self.assertEqual(self.target.read_bytes(), b"previous")
        self.assertEqual(self.client.read_bytes(), data)

    def test_short_verification_read_cannot_authorize_replacement(self):
        write(self.client, b"client", MIDDLE)
        write(self.target, b"server", EARLY)
        target = self.target
        stores = []

        class Handler(FTPHandler):
            def ftp_MDTM(self, path):
                self.respond("502 Unsupported command.")

            def ftp_RETR(self, path):
                if Path(path) == target:
                    return self.push_dtp_data(b"s", isproducer=False, cmd="RETR")
                return super().ftp_RETR(path)

            def ftp_STOR(self, path, mode="w"):
                stores.append(path)
                return super().ftp_STOR(path, mode)

        with server(self.remote, Handler) as run:
            result = run("--newer", "upload", self.client, "/")
        self.assertFalse(stores, result)
        self.assertEqual(target.read_bytes(), b"server", result)
        self.assertEqual(result.returncode, 1, result)

    def test_newer_interrupted_original_read_cannot_approve_a_later_edit(self):
        target = self.target
        write(self.client, b"client", MIDDLE)
        for strict in (False, True):
            with self.subTest(strict=strict):
                write(target, b"server", EARLY)
                reads, stores = [], []

                class Handler(FTPHandler):
                    def ftp_MDTM(self, path):
                        self.respond("502 Unsupported command.")

                    def ftp_RETR(self, path):
                        if Path(path) == target and not reads:
                            reads.append(path)
                            write(target, b"edited", EARLY)
                            return self.respond("451 Original read interrupted.")
                        return super().ftp_RETR(path)

                    def ftp_STOR(self, path, mode="w"):
                        stores.append(path)
                        return super().ftp_STOR(path, mode)

                with server(self.remote, Handler) as run:
                    flags = ["--verify-existing"] if strict else []
                    result = run("--newer", *flags, "--retries", "1", "upload", self.client, "/")
                self.assertTrue(reads, result)
                self.assertEqual(target.read_bytes(), b"edited", result)
                self.assertFalse(stores, result)
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(list(self.remote.iterdir()), [target])

    def test_strict_upload_keeps_same_time_edits_during_comparison(self):
        for edit_stage in (True, False):
            with self.subTest(edit_stage=edit_stage):
                folder = self.remote / ("stage" if edit_stage else "original")
                folder.mkdir()
                race = StrictUploadRace(self.client, folder, edit_stage)

                class Handler(FTPHandler):
                    def ftp_STOR(self, path, mode="w"):
                        race.stores.append(Path(path))
                        return super().ftp_STOR(path, mode)

                    def ftp_RETR(self, path):
                        race.reading(Path(path))
                        return super().ftp_RETR(path)

                    def on_file_sent(self, path):
                        race.sent(Path(path))

                with server(folder, Handler) as run:
                    result = run("--verify-existing", "--retries", "1", "upload", self.client, "/")
                race.check()
                self.assertEqual(result.returncode, 1, result)
                self.assertIn("Partial upload changed" if edit_stage else "Remote contents changed", result.stderr)

    def test_verification_read_budget(self):
        target = self.target
        reads = []

        class Handler(FTPHandler):
            def ftp_RETR(self, path):
                reads.append(Path(path))
                return super().ftp_RETR(path)

        with server(self.remote, Handler) as run:
            for direction, flags, previous, old_reads, stage_reads in (
                ("upload", ["--verify"], b"server", 0, 1),
                ("upload", ["--verify-existing"], b"server", 3, 2),
                ("upload", ["--verify-existing"], None, 0, 1),
                ("upload", ["--verify-existing", "--newer"], b"server", 0, 0),
                ("upload", ["--verify-existing", "--skip"], b"client", 1, 0),
                ("upload", ["--verify-existing", "--resume"], b"server", 3, 2),
                ("download", ["--verify"], b"server", 2, 0),
                ("download", ["--verify-existing"], b"server", 2, 0),
                ("download", ["--verify-existing", "--newer"], b"server", 0, 0),
                ("download", ["--verify-existing", "--skip"], b"client", 1, 0),
            ):
                with self.subTest(direction=direction, flags=flags, previous=previous):
                    reads.clear()
                    write(self.client, b"client", MIDDLE)
                    if previous:
                        write(target, previous, LATE if direction == "upload" else EARLY)
                    else:
                        target.unlink(missing_ok=True)
                    args = [self.client, "/"] if direction == "upload" else ["/report", self.local]
                    result = run(*flags, direction, *args)
                    self.assertEqual(result.returncode, 0, result)
                    if direction == "upload" and "--verify-existing" in flags:
                        self.assertIn("twice", result.stderr)
                    self.assertEqual(reads.count(target), old_reads, result)
                    self.assertEqual(len(reads), old_reads + stage_reads, result)
                    if "--newer" in flags:
                        self.assertEqual(target.read_bytes(), previous)
                        self.assertEqual(self.client.read_bytes(), b"client")
                    else:
                        self.assertEqual(target.read_bytes(), self.client.read_bytes())

    def test_new_verified_download_rechecks_source_after_readback(self):
        target = self.target
        for flags, replacement in (([], b"server grew"), (["--resume"], b"short"),
                                   (["--resume"], b"edited"), ([], None)):
            with self.subTest(flags=flags, replacement=replacement):
                self.client.unlink(missing_ok=True)
                write(target, b"server", MIDDLE)
                reads = []

                class Handler(FTPHandler):
                    def on_file_sent(self, path):
                        reads.append(path)
                        if len(reads) == 2 and replacement:
                            # Both complete reads agreed. The file changed
                            # before publication of the fresh local copy.
                            write(target, replacement, LATE)

                with server(self.remote, Handler) as run:
                    result = run(*flags, "--verify", "--retries", "1", "download", "/report", self.local)
                self.assertGreaterEqual(len(reads), 2, result)
                self.assertEqual(result.returncode, int(replacement is not None), result)
                self.assertEqual(list(self.local.iterdir()), [] if replacement else [self.client], result)
                if replacement is None:
                    self.assertEqual(len(reads), 2, result)
                    self.assertEqual(self.client.read_bytes(), b"server")

    def test_verified_new_download_retries_keep_the_first_complete_stream(self):
        target = self.target
        for interrupt, changed in ((True, True), (False, True), (True, False)):
            with self.subTest(interrupt=interrupt, changed=changed):
                self.client.unlink(missing_ok=True)
                write(target, b"server", MIDDLE)
                reads = []

                class Handler(FTPHandler):
                    def ftp_RETR(self, path):
                        reads.append(path)
                        if len(reads) == 2:
                            # Preserve every metadata field the original listing supplied.
                            if changed:
                                write(target, b"edited", MIDDLE)
                            if interrupt:
                                return self.respond("451 Verification interrupted.")
                        return super().ftp_RETR(path)

                with server(self.remote, Handler) as run:
                    result = run("--verify", "--retries", "1", "download", "/report", self.local)
                self.assertGreaterEqual(len(reads), 3, result)
                self.assertEqual(result.returncode, int(changed), result)
                self.assertEqual(target.read_bytes(), b"edited" if changed else b"server")
                self.assertEqual(list(self.local.iterdir()), [] if changed else [self.client], result)
                if not changed:
                    self.assertEqual(self.client.read_bytes(), b"server")

    def test_bad_resume_prefix_retries_keep_the_first_complete_read(self):
        target = self.target
        for verify, changed in ((False, True), (True, True), (False, False)):
            with self.subTest(verify=verify, changed=changed):
                write(self.client, b"bad", EARLY)
                write(target, b"server", MIDDLE)
                reads = []

                class Handler(FTPHandler):
                    def ftp_RETR(self, path):
                        reads.append(self._restart_position)
                        # The first complete verification read exposed a
                        # damaged local prefix. Change the source on retry.
                        if changed and len(reads) == 3:
                            write(target, b"edited", MIDDLE)
                        return super().ftp_RETR(path)

                with server(self.remote, Handler) as run:
                    flags = ["--verify"] if verify else []
                    result = run("--resume", *flags, "--retries", "1", "download", "/report", self.local)
                self.assertEqual(reads[:3], [3, 0, 0], result)
                self.assertEqual(self.client.read_bytes(), b"bad" if changed else b"server", result)
                self.assertEqual(result.returncode, int(changed), result)
                self.assertEqual(list(self.local.iterdir()), [self.client])

    def test_verified_replacements_keep_the_first_remote_version(self):
        target = self.target
        for case in ("upload", "retry", "download", "checksum", "bad-checksum", "checksummed-download"):
            with self.subTest(case=case):
                upload = not case.endswith("download")
                hashes = "checksum" in case
                stamp = EARLY if upload else LATE
                write(self.client, b"client", MIDDLE)
                write(target, b"server", stamp)
                reads, stores, checked = [], [], []

                class Handler(ChecksumHandler if hashes else FTPHandler):
                    def ftp_XSHA256(self, path):
                        checked.append(path)
                        if Path(path) == target and case == "bad-checksum":
                            return self.respond("213 No digest")
                        return super().ftp_XSHA256(path)

                    def ftp_RETR(self, path):
                        if Path(path) == target:
                            reads.append(path)
                            if not upload and len(reads) == (1 if hashes else 2):
                                write(target, b"edited", stamp)
                        return super().ftp_RETR(path)

                    def ftp_STOR(self, path, mode="w"):
                        stores.append(path)
                        if len(stores) == 1:
                            write(target, b"edited", stamp)
                            if case == "retry":
                                return self.respond("451 Please retry.")
                        return super().ftp_STOR(path, mode)

                args = ["upload", self.client, "/"] if upload else ["download", "/report", self.local]
                with server(self.remote, Handler) as run:
                    verify = "--verify-existing" if upload and not hashes else "--verify"
                    result = run(verify, "--retries", "1", *args)
                if hashes:
                    self.assertTrue(checked, result)
                if case == "bad-checksum":
                    self.assertFalse(stores, result)
                self.assertEqual(target.read_bytes(), b"server" if case == "bad-checksum" else b"edited", result)
                self.assertEqual(self.client.read_bytes(), b"client", result)
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(list(self.remote.iterdir()), [target])
                self.assertEqual(list(self.local.iterdir()), [self.client])

    def test_newer_download_source_replaced(self):
        write(self.client, b"client", MIDDLE)
        write(self.target, b"server", LATE)
        target = self.target

        class Handler(FTPHandler):
            def ftp_RETR(self, path):
                if Path(path) == target:
                    write(target, b"oldest", EARLY)
                return super().ftp_RETR(path)

        with server(self.remote, Handler) as run:
            result = run("--newer", "download", "/report", self.local)
        self.assertEqual(target.read_bytes(), b"oldest", result)
        self.assertEqual(self.client.read_bytes(), b"client", result)
        self.assertEqual(list(self.local.iterdir()), [self.client])
        self.assertEqual(result.returncode, 1, result)

    def test_newer_upload_mlst_timestamp_changed(self):
        self.check_touch(mlst=True)

    def test_newer_upload_mlsd_only_timestamp_changed(self):
        self.check_touch(mlst=False)

    def test_staged_size_without_size_command(self):
        write(self.client, b"client", MIDDLE)
        write(self.target, b"original", EARLY)
        for short in (True, False):
            with self.subTest(short=short):
                commands = []

                class Handler(FTPHandler):
                    def ftp_FEAT(self, line):
                        self.respond("211-Features\r\n MLST type*;size*;modify*;\r\n211 End")

                    def ftp_SIZE(self, path):
                        self.respond("502 SIZE unavailable.")

                    def on_file_received(self, path):
                        if short:
                            Path(path).write_bytes(b"cli")

                    def ftp_MLST(self, path):
                        commands.append(Path(path).name)
                        return super().ftp_MLST(path)

                with server(self.remote, Handler) as run:
                    result = run("upload", self.client, "/")
                self.assertEqual(result.returncode, int(short), result)
                self.assertEqual(self.target.read_bytes(), b"original" if short else b"client")
                self.assertTrue(any(path.endswith(".part") for path in commands), commands)
                self.assertEqual(list(self.remote.iterdir()), [self.target])

    def test_verified_skip_rechecks_both_paths_after_comparison(self):
        target, client = self.target, self.client
        reads = []

        class Handler(FTPHandler):
            def ftp_RETR(self, path):
                result = super().ftp_RETR(path)
                reads.append(Path(path))
                if len(reads) == 1:
                    # RETR keeps the old inode and serves matching bytes.
                    if change == "mode":
                        target.chmod(0o600)
                    else:
                        replacement = target.with_name("replacement")
                        payload = {"size": b"longer", "time": b"edit", "local": b"same"}[change]
                        write(replacement, payload, LATE if change == "time" else MIDDLE)
                        replacement.chmod(0o640)
                        replacement.replace(client if change == "local" else target)
                return result

        with server(self.remote, Handler) as run:
            for direction in ("upload", "download"):
                args = [self.client, "/"] if direction == "upload" else ["/report", self.local]
                for flags in (["--skip", "--verify"], ["--resume"]):
                    for change in ("size", "time", "mode", "local"):
                        with self.subTest(direction=direction, flags=flags, change=change):
                            reads.clear()
                            for path in (target, client):
                                write(path, b"same", MIDDLE)
                                path.chmod(0o640)
                            result = run(*flags, "--retries", "1", direction, *args)
                            self.assertEqual(reads, [target], result)
                            self.assertEqual(result.returncode, 1, result)
                            self.assertIn("skipped=0", result.stdout)
                            self.assertEqual(client.read_bytes(), b"same")
                            self.assertEqual(target.read_bytes(), {"size": b"longer", "time": b"edit"}.get(change, b"same"))

    def test_matching_uploads_without_size_leave_existing_files_alone(self):
        write(self.client, b"client", MIDDLE)
        for profile in ("list", "mlst", "mlsd", "mlst-mode"):
            for flags in (["--skip"], ["--skip", "--verify"], ["--resume"]):
                with self.subTest(profile=profile, flags=flags):
                    original = b"server" if flags == ["--skip"] else b"client"
                    write(self.target, original, EARLY)
                    commands = []

                    class Handler(FTPHandler):
                        def ftp_FEAT(self, line):
                            fact = {"list": "", "mlst": " MLST type*;size*;modify*;\r\n",
                                    "mlsd": " MLSD\r\n", "mlst-mode": " MLST type*;size*;modify*;unix.mode;\r\n"}[profile]
                            self.respond(f"211-Features\r\n{fact}211 End")

                        def ftp_SIZE(self, path):
                            self.respond("502 SIZE unsupported.")

                        def process_command(self, cmd, *args, **kwargs):
                            commands.append(cmd)
                            return super().process_command(cmd, *args, **kwargs)

                    with server(self.remote, Handler) as run:
                        result = run(*flags, "upload", self.client, "/")
                    self.assertEqual(self.target.read_bytes(), original, result)
                    self.assertEqual(self.target.stat().st_mtime, EARLY, result)
                    self.assertEqual(result.returncode, 0, result)
                    self.assertIn("skipped=1", result.stdout)
                    self.assertNotIn("STOR", commands)
                    self.assertNotIn("RNTO", commands)
                    self.assertEqual(commands.count("RETR"), int(flags != ["--skip"]), commands)
                    # Verified equality requires a fresh stat after RETR.
                    # If only LIST supplies the mode, recheck the listing.
                    verified = flags != ["--skip"]
                    limit = 1 + int(verified and profile != "mlst-mode")
                    self.assertLessEqual(commands.count("LIST"), limit, commands)
                    self.assertLessEqual(commands.count("MLSD"), limit, commands)
                    if verified and profile == "mlst-mode":
                        self.assertEqual(commands.count("MLST"), 1, commands)

    def test_skip_never_overwrites_after_an_inconclusive_size_reply(self):
        write(self.client, b"client", MIDDLE)
        for reply in ("450 Busy", "350 Pending", "213 ???", "213 3"):
            with self.subTest(reply=reply):
                write(self.target, b"server", EARLY)
                stores = []

                class Handler(FTPHandler):
                    def ftp_SIZE(self, path):
                        if Path(path).name == "report":
                            return self.respond(reply)
                        return super().ftp_SIZE(path)

                    def ftp_STOR(self, path, mode="w"):
                        stores.append(path)
                        return super().ftp_STOR(path, mode)

                with server(self.remote, Handler) as run:
                    result = run("--skip", "upload", self.client, "/")
                self.assertEqual(self.target.read_bytes(), b"server", result)
                self.assertFalse(stores)
                self.assertEqual(result.returncode, 1, result)

    def test_skip_rechecks_a_name_after_size_550(self):
        write(self.client, b"client", MIDDLE)
        target = self.target
        for advertised in (False, True):
            for case in ("removed", "hidden", "changed", "unsupported"):
                with self.subTest(advertised=advertised, case=case):
                    write(target, b"server", EARLY)
                    commands = []

                    class Handler(FTPHandler):
                        def ftp_FEAT(self, line):
                            if advertised:
                                return self.respond("211-Features\r\n SIZE\r\n211 End")
                            self.respond("211 End")

                        def ftp_SIZE(self, path):
                            commands.append("SIZE")
                            if case == "removed":
                                target.unlink()
                            if case == "changed":
                                write(target, b"server edit", LATE)
                            self.respond("550 SIZE unavailable.")

                        def ftp_LIST(self, path):
                            commands.append("LIST")
                            if case == "hidden" and "SIZE" in commands:
                                return self.push_dtp_data(b"", cmd="LIST")
                            return super().ftp_LIST(path)

                        def ftp_STOR(self, path, mode="w"):
                            commands.append("STOR")
                            return super().ftp_STOR(path, mode)

                    with server(self.remote, Handler) as run:
                        result = run("--skip", "upload", self.client, "/")
                    self.assertEqual(commands, ["LIST", "SIZE", "LIST"], result)
                    self.assertEqual(result.returncode, int(case != "unsupported"), result)
                    self.assertIn("skipped=" + str(int(case == "unsupported")), result.stdout)
                    if case == "removed":
                        self.assertFalse(target.exists())
                    else:
                        self.assertEqual(target.read_bytes(), b"server edit" if case == "changed" else b"server")

    def test_mlst_errors_cannot_authorize_skips_or_publication(self):
        write(self.client, b"client", MIDDLE)
        for flags in ([], ["--skip"]):
            for code in (150, 200, 250, 350, 450, 530, 550, 502):
                with self.subTest(flags=flags, code=code):
                    write(self.target, b"server", EARLY)
                    commands = []

                    class Handler(FTPHandler):
                        def ftp_FEAT(self, line):
                            self.respond("211-Features\r\n MLST type*;size*;modify*;\r\n211 End")

                        def ftp_MLST(self, path):
                            commands.append(Path(path).name)
                            self.respond(f"{code} No file facts.")

                    with server(self.remote, Handler) as run:
                        result = run(*flags, "upload", self.client, "/")
                    ok = code in (502, 550)
                    self.assertTrue(commands, result)
                    self.assertEqual(self.target.read_bytes(), b"client" if ok and not flags else b"server", result)
                    self.assertEqual(result.returncode, int(not ok), result)
                    self.assertEqual(list(self.remote.iterdir()), [self.target])

    def test_upload_keeps_replaced_stage_when_final_destination_check_fails(self):
        write(self.client, b"client", MIDDLE)
        target = self.target
        copies = []
        deletes = []

        class Handler(FTPHandler):
            def ftp_STOR(self, path, mode="w"):
                copies.append(Path(path))
                return super().ftp_STOR(path, mode)

            def ftp_SIZE(self, path):
                result = super().ftp_SIZE(path)
                if copies and Path(path) == copies[0]:
                    write(target, b"other file", LATE)
                    write(copies[0], b"edited", LATE)
                return result

            def ftp_DELE(self, path):
                deletes.append(Path(path))
                return super().ftp_DELE(path)

        with server(self.remote, Handler) as run:
            result = run("upload", self.client, "/")
        self.assertEqual(len(copies), 1, result)
        self.assertEqual(result.returncode, 1, result)
        self.assertEqual(target.read_bytes(), b"other file", result)
        self.assertEqual(deletes, [], result)
        self.assertEqual(copies[0].read_bytes(), b"edited", result)

    def test_resume_keeps_a_replacement_when_the_server_copy_is_short(self):
        write(self.client, b"client", MIDDLE)
        write(self.target, b"cli", EARLY)
        for replace_at in ("copy", "delete", "same prefix", "shorter prefix"):
            with self.subTest(replace_at=replace_at):
                copies = []
                deletes = []
                observations = []
                replacement = {"same prefix": b"cl", "shorter prefix": b"c"}.get(replace_at, b"xx")

                class Handler(FTPHandler):
                    proto_cmds = {**FTPHandler.proto_cmds,
                                  "SITE CPFR": FTPHandler.proto_cmds["RETR"],
                                  "SITE CPTO": FTPHandler.proto_cmds["STOR"]}

                    def ftp_FEAT(self, line):
                        self.respond("211-Features\r\n REST STREAM\r\n SITE CPTO\r\n MLST type*;size*;modify*;\r\n211 End")

                    def ftp_SITE_CPFR(self, path):
                        self.respond("350 Ready to copy.")

                    def ftp_SITE_CPTO(self, path):
                        copies.append(Path(path))
                        write(Path(path), b"xx" if replace_at == "copy" else b"cl", EARLY)
                        self.respond("250 Copied.")

                    def ftp_MLST(self, path):
                        if copies and Path(path) == copies[0]:
                            if len(observations) == 1 and replace_at.endswith("prefix"):
                                other = copies[0].with_name("replacement")
                                write(other, replacement, LATE)
                                other.replace(copies[0])
                            observations.append(path)
                        return super().ftp_MLST(path)

                    def ftp_DELE(self, path):
                        deletes.append(Path(path))
                        if replace_at == "delete" and len(deletes) == 1:
                            Path(path).write_bytes(b"xx")
                            self.respond("550 Cannot delete.")
                            return
                        return super().ftp_DELE(path)

                with server(self.remote, Handler) as run:
                    result = run("--resume", "upload", self.client, "/")
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(self.target.read_bytes(), b"cli")
                self.assertEqual(len(copies), 1, result)
                self.assertEqual(len(deletes), int(replace_at == "delete"), result)
                self.assertEqual(copies[0].read_bytes(), replacement, result)
                copies[0].unlink()

    def test_rename_refusal_keeps_a_replacement_that_matches_a_short_prefix(self):
        write(self.client, b"client", MIDDLE)
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                stores, deletes, changes = [], [], []

                class Handler(FTPHandler):
                    def ftp_FEAT(self, line):
                        if legacy:
                            return self.respond("211 End")
                        return super().ftp_FEAT(line)

                    def ftp_SIZE(self, path):
                        if legacy:
                            return self.respond("502 SIZE unsupported.")
                        return super().ftp_SIZE(path)

                    def ftp_STOR(self, path, mode="w"):
                        stores.append(Path(path))
                        return super().ftp_STOR(path, mode)

                    def ftp_RNTO(self, path):
                        if not changes:
                            changes.append(stores[0])
                            other = stores[0].with_name("replacement")
                            write(other, b"cl", LATE)
                            other.replace(stores[0])
                            return self.respond("550 Rename denied.")
                        return super().ftp_RNTO(path)

                    def ftp_DELE(self, path):
                        deletes.append(path)
                        return super().ftp_DELE(path)

                with server(self.remote, Handler) as run:
                    result = run("--retries", "1", "upload", self.client, "/")
                self.assertEqual(len(changes), 1, result)
                self.assertEqual(deletes, [], result)
                self.assertEqual(len(stores), 1, result)
                self.assertEqual(result.returncode, 1, result)
                self.assertFalse(self.target.exists(), result)
                self.assertEqual(stores[0].read_bytes(), b"cl")
                stores[0].unlink()

    def test_matching_prefix_keeps_the_upload_through_a_temporary_readback_refusal(self):
        for retries, edit in ((0, None), (1, None), (1, "stage"), (1, "destination")):
            with self.subTest(retries=retries, edit=edit):
                self.check_matching_prefix(retries, edit)

    def test_short_resume_keeps_the_upload_through_a_temporary_readback_refusal(self):
        self.check_matching_prefix(1, None, b"report01")

    def check_matching_prefix(self, retries, edit, prefix=None):
        prefix = prefix or b"report01" * (1024 * 1024)
        payload = prefix + b"tail"
        write(self.client, payload, MIDDLE)
        target = self.target
        write(target, prefix, EARLY)
        stores, offsets, reads, probes = [], [], [], []

        class Handler(FTPHandler):
            proto_cmds = {**FTPHandler.proto_cmds,
                          "SITE CPFR": FTPHandler.proto_cmds["RETR"],
                          "SITE CPTO": FTPHandler.proto_cmds["STOR"]}

            def ftp_FEAT(self, line):
                self._extra_feats = [*self._extra_feats, "SITE CPTO"]
                return super().ftp_FEAT(line)

            def ftp_SITE_CPFR(self, path):
                self.source = Path(path)
                self.respond("350 Ready.")

            def ftp_SITE_CPTO(self, path):
                Path(path).write_bytes(self.source.read_bytes())
                self.respond("250 Copied.")

            def ftp_STOR(self, path, mode="w"):
                stores.append(Path(path))
                return super().ftp_STOR(path, mode)

            def ftp_REST(self, arg):
                offsets.append(int(arg))
                return super().ftp_REST(arg)

            def ftp_RETR(self, path):
                if Path(path) == target:
                    probes.append(Path(path))
                else:
                    reads.append(Path(path))
                    if len(reads) == 1:
                        if edit == "stage":
                            write(Path(path), prefix + b"edit", MIDDLE)
                        if edit == "destination":
                            write(target, b"!" + prefix[1:], EARLY)
                        return self.respond("451 Retry later.")
                return super().ftp_RETR(path)

        with server(self.remote, Handler) as run:
            result = run("--no-turbo", "--resume", "--retries", str(retries), "upload", self.client, "/")
        self.assertEqual(offsets, [len(prefix)], result)
        self.assertEqual(len(stores), 1)
        self.assertEqual(reads, stores * (1 + retries + int(edit == "destination")), result)
        self.assertEqual(self.client.read_bytes(), payload)
        if retries and not edit:
            self.assertEqual(result.returncode, 0, result)
            self.assertIn("4 B |", result.stdout)
            self.assertEqual(probes, [target, target, target])
            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual(target.stat().st_mtime, MIDDLE)
        else:
            self.assertEqual(result.returncode, 1, result)
            self.assertIn("failed=1", result.stdout)
            self.assertEqual(target.read_bytes(), b"!" + prefix[1:] if edit == "destination" else prefix)
            self.assertEqual(target.stat().st_mtime, EARLY)
            if edit != "destination":
                self.assertIn(stores[0].name, result.stderr)
                self.assertEqual(stores[0].read_bytes(), prefix + b"edit" if edit else payload)
                self.assertEqual(stores[0].stat().st_mtime, MIDDLE)
                stores[0].unlink()
        self.assertEqual(list(self.remote.iterdir()), [target])

    def test_resume_checks_a_wrong_prefix_before_copying_it(self):
        write(self.client, b"client", MIDDLE)
        target = self.target
        for checksums in (False, True):
            for edit in (None, "target", "stage"):
                with self.subTest(checksums=checksums, edit=edit):
                    write(target, b"old", EARLY)
                    commands, probes, changed = [], [], []

                    class Handler(ChecksumHandler):
                        proto_cmds = {**ChecksumHandler.proto_cmds,
                                      "SITE CPFR": FTPHandler.proto_cmds["RETR"],
                                      "SITE CPTO": FTPHandler.proto_cmds["STOR"]}

                        def ftp_FEAT(self, line):
                            extra = " XSHA256\r\n" if checksums else ""
                            self.respond("211-Features\r\n REST STREAM\r\n SITE CPTO\r\n SIZE\r\n"
                                         f" MLST type*;size*;modify*;unique*;\r\n{extra}211 End")

                        def process_command(self, cmd, *args, **kwargs):
                            if cmd in ("SITE CPTO", "REST", "STOR", "DELE", "RNFR"):
                                commands.append(cmd)
                            if cmd in ("RETR", "XSHA256") and Path(args[0]) == target:
                                probes.append(cmd)
                            return super().process_command(cmd, *args, **kwargs)

                        def ftp_SITE_CPFR(self, path):
                            self.respond("350 Ready.")

                        def ftp_SITE_CPTO(self, path):
                            Path(path).write_bytes(target.read_bytes())
                            self.respond("250 Copied.")

                        def ftp_STOR(self, path, mode="w"):
                            if edit == "target":
                                write(target, b"new", EARLY)
                            return super().ftp_STOR(path, mode)

                        def on_file_received(self, path):
                            if edit == "stage":
                                changed.append(Path(path))
                                write(Path(path), b"edited", MIDDLE)

                    with server(self.remote, Handler) as run:
                        result = run("--resume", "--retries", "1", "upload", self.client, "/")
                    self.assertEqual(result.returncode, int(edit is not None), result)
                    self.assertEqual(self.client.read_bytes(), b"client")
                    if edit == "stage":
                        self.assertEqual(target.read_bytes(), b"old")
                        self.assertEqual(commands, ["STOR"])
                        self.assertEqual(changed[0].read_bytes(), b"edited")
                        self.assertIn(changed[0].name, result.stderr)
                        changed[0].unlink()
                    else:
                        self.assertEqual(target.read_bytes(), b"new" if edit else b"client", result)
                        self.assertEqual(commands, ["STOR", "DELE" if edit else "RNFR"], result)
                        self.assertEqual(probes, ["XSHA256" if checksums else "RETR"] * (2 if edit else 3))
                    self.assertEqual(list(self.remote.iterdir()), [target])

    def test_resume_requires_the_published_bytes_before_reporting_success(self):
        write(self.client, b"client", MIDDLE)
        target = self.target
        dates = ("legacy", "missing-modify", "fractional")
        for prefix in (b"cli", b"old"):
            for checksums in (False, True):
                faults = ["stage", "refusal", "destination", None]
                if prefix == b"cli" and not checksums:
                    faults += [*dates, "cleanup", "retry-date", "CPFR", "CPTO"]
                for fault in faults:
                    with self.subTest(prefix=prefix, checksums=checksums, fault=fault):
                        write(target, prefix, EARLY)
                        commands, reads = [], []

                        class Handler(ChecksumHandler):
                            proto_cmds = {**ChecksumHandler.proto_cmds,
                                          "SITE CPFR": FTPHandler.proto_cmds["RETR"],
                                          "SITE CPTO": FTPHandler.proto_cmds["STOR"]}

                            def ftp_FEAT(self, line):
                                if fault == "legacy":
                                    return self.respond("211-Features\r\n REST STREAM\r\n SITE CPTO\r\n"
                                                        " SIZE\r\n MFMT\r\n MDTM\r\n211 End")
                                self._extra_feats = ["SITE CPTO"] + (["XSHA256"] if checksums else [])
                                return super().ftp_FEAT(line)

                            def ftp_SITE_CPFR(self, path):
                                if fault == "CPFR":
                                    return self.respond("450 Busy.")
                                self.respond("350 Ready.")

                            def ftp_SITE_CPTO(self, path):
                                if fault == "CPTO":
                                    return self.respond("502 Unsupported.")
                                Path(path).write_bytes(target.read_bytes())
                                self.respond("250 Copied.")

                            def ftp_MLST(self, path):
                                previous = self._current_facts
                                if fault == "missing-modify" and Path(path) != target:
                                    self._current_facts = [fact for fact in previous if fact != "modify"]
                                try:
                                    return super().ftp_MLST(path)
                                finally:
                                    self._current_facts = previous

                            def ftp_MDTM(self, path):
                                # The listing reports whole seconds. A direct
                                # MDTM can distinguish a half-second difference.
                                if fault in ("fractional", "cleanup", "retry-date") and Path(path) != target:
                                    fraction = ".5" if Path(path).stat().st_mtime_ns % 1000000000 else ".0"
                                    return self.respond("213 20200101000000" + fraction)
                                return super().ftp_MDTM(path)

                            def process_command(self, cmd, *args, **kwargs):
                                if cmd in ("STOR", "RNTO", "DELE"):
                                    commands.append(cmd)
                                if cmd in ("RETR", "XSHA256"):
                                    path = Path(args[0])
                                    reads.append(path)
                                    # The old destination is checked again after
                                    # reading the stage. Edit that stage in place.
                                    if path == target and len(reads) == 3 and fault in ("stage", *dates):
                                        delay = 0.5 if fault == "fractional" else int(fault in dates)
                                        write(reads[1], b"edited", MIDDLE + delay)
                                    # Even unchanged bytes must survive cleanup
                                    # when only the fractional timestamp changed.
                                    if len(reads) == 2 and fault in ("cleanup", "retry-date"):
                                        os.utime(path, (MIDDLE + .5,) * 2)
                                        if fault == "retry-date":
                                            return self.respond("451 Retry later.")
                                    if path != target and fault in ("destination", "cleanup"):
                                        write(target, b"new", EARLY)
                                    if path == target and "RNTO" in commands and fault == "refusal":
                                        return self.respond("451 Retry later.")
                                return super().process_command(cmd, *args, **kwargs)

                        with server(self.remote, Handler) as run:
                            result = run("--resume", "--retries", "2", "upload", self.client, "/")
                        restarted = fault in ("CPFR", "CPTO")
                        self.assertEqual(result.returncode, int(fault is not None and not restarted), result)
                        if fault in (*dates, "cleanup", "retry-date"):
                            self.assertEqual(commands, ["STOR"], result)
                            self.assertEqual(target.read_bytes(), b"new" if fault == "cleanup" else prefix)
                            self.assertEqual(reads[1].read_bytes(), b"edited" if fault in dates else b"client")
                            if fault == "retry-date":
                                self.assertEqual(len(reads), 2)
                            reads[1].unlink()
                            continue
                        if fault == "destination":
                            self.assertEqual(target.read_bytes(), b"new", result)
                            self.assertNotIn("RNTO", commands)
                            continue
                        self.assertEqual(commands, ["STOR", "RNTO"], result)
                        self.assertEqual(target.read_bytes(), b"edited" if fault == "stage" else b"client")
                        # A refused copy rechecks the original on a fresh
                        # login and sends the complete file at offset zero.
                        self.assertEqual(reads.count(target), 3 + int(restarted), result)
                        self.assertEqual(len(reads), 4 + int(restarted), result)
                        if fault in ("stage", "refusal"):
                            self.assertIn("Published", result.stderr)
                            self.assertIn("failed=1", result.stdout)

    def test_resume_checks_the_copied_prefix_without_size(self):
        write(self.client, b"client", MIDDLE)
        for profile in ("list", "mlst"):
            for short in (False, True):
                with self.subTest(profile=profile, short=short):
                    write(self.target, b"cli", EARLY)
                    offsets = []
                    copies = []

                    class Handler(FTPHandler):
                        proto_cmds = {**FTPHandler.proto_cmds,
                                      "SITE CPFR": FTPHandler.proto_cmds["RETR"],
                                      "SITE CPTO": FTPHandler.proto_cmds["STOR"]}

                        def ftp_FEAT(self, line):
                            extra = " MLST type*;size*;modify*;\r\n" if profile == "mlst" else ""
                            self.respond(f"211-Features\r\n REST STREAM\r\n SITE CPTO\r\n{extra}211 End")

                        def ftp_SIZE(self, path):
                            self.respond("502 SIZE unsupported.")

                        def ftp_SITE_CPFR(self, path):
                            self.source = Path(path)
                            self.respond("350 Ready to copy.")

                        def ftp_SITE_CPTO(self, path):
                            copies.append(Path(path))
                            data = self.source.read_bytes()
                            Path(path).write_bytes(data[:2] if short else data)
                            self.respond("250 Copied.")

                        def ftp_REST(self, arg):
                            offsets.append(int(arg))
                            return super().ftp_REST(arg)

                    with server(self.remote, Handler) as run:
                        result = run("--resume", "upload", self.client, "/")
                    self.assertEqual(len(copies), 1, result)
                    self.assertEqual(result.returncode, int(short), result)
                    self.assertEqual(offsets, [] if short else [3])
                    self.assertEqual(self.target.read_bytes(), b"cli" if short else b"client")
                    self.assertEqual(list(self.remote.iterdir()), [self.target])

    def test_upload_without_advertised_size_or_mlst(self):
        write(self.client, b"client", MIDDLE)
        target = self.target
        for reply in (213, 502, 550, 450, 350, "malformed", "hidden"):
            for short in (False, True):
                with self.subTest(reply=reply, short=short):
                    write(target, b"original", EARLY)
                    commands = []

                    class Handler(FTPHandler):
                        def ftp_FEAT(self, line):
                            self.respond("211 End")

                        def ftp_SIZE(self, path):
                            commands.append("SIZE")
                            if reply == 213:
                                return super().ftp_SIZE(path)
                            if reply == "malformed":
                                return self.respond("213 incomplete")
                            self.respond(f"{502 if reply == 'hidden' else reply} Unavailable.")

                        def ftp_LIST(self, path):
                            commands.append("LIST")
                            if reply == "hidden":
                                line = b"-rw-r--r-- 1 owner group 8 Jun 06 17:21 report\r\n"
                                return self.push_dtp_data(line, cmd="LIST")
                            return super().ftp_LIST(path)

                        def on_file_received(self, path):
                            if short:
                                Path(path).write_bytes(b"cli")

                    with server(self.remote, Handler) as run:
                        result = run("upload", self.client, "/")
                    ok = not short and reply in (213, 502, 550)
                    self.assertEqual(result.returncode, int(not ok), result)
                    self.assertEqual(target.read_bytes(), b"client" if ok else b"original")
                    self.assertIn("SIZE", commands)
                    if reply == "hidden":
                        # An omitted name cannot be confirmed for cleanup.
                        partial, = self.remote.glob(".miftp-*.part")
                        self.assertIn(partial.name, result.stderr)
                        self.assertEqual(partial.read_bytes(), b"cli" if short else b"client")
                        # Never reclaim a name omitted by the final listing.
                        self.assertEqual(commands.count("LIST"), 2, commands)
                        partial.unlink()
                    elif reply == 502:
                        # Only a rejected copy gets pre/post readback checks.
                        self.assertEqual(commands.count("LIST"), 4 if short else 2, commands)
                    self.assertEqual(list(self.remote.iterdir()), [target])

    def test_compared_uploads_keep_an_original_edited_during_retries(self):
        target = self.target
        cases = [(["--verify"], "stage", False), (["--verify-existing"], "original", False),
                 (["--resume"], "original", False), (["--resume"], "stage", False),
                 (["--resume"], "stage", True), (["--resume", "--verify"], "stage", True),
                 (["--skip", "--verify"], "stage", True), (["--verify-existing"], "original", True)]
        for flags, step, timed in cases:
            with self.subTest(flags=flags, step=step, timed=timed):
                write(self.client, b"client", MIDDLE)
                write(target, b"server", EARLY)
                changes = []

                class Handler(FTPHandler):
                    def ftp_FEAT(self, line):
                        if timed:
                            return super().ftp_FEAT(line)
                        self.respond("211-Features\r\n MLST type*;size*;\r\n SIZE\r\n211 End")

                    def ftp_MLSD(self, path):
                        if not timed:
                            self._current_facts = ["type", "size"]
                        return super().ftp_MLSD(path)

                    def ftp_MLST(self, path):
                        if not timed:
                            self._current_facts = ["type", "size"]
                        return super().ftp_MLST(path)

                    def ftp_RETR(self, path):
                        if step == "original" and Path(path) == target and not changes:
                            changes.append(path)
                            write(target, b"edited", EARLY)
                            return self.respond("451 Interrupted verification.")
                        return super().ftp_RETR(path)

                    def ftp_STOR(self, path, mode="w"):
                        if step == "stage" and not changes:
                            changes.append(path)
                            write(target, b"edited", EARLY)
                            return self.respond("451 Interrupted stage.")
                        return super().ftp_STOR(path, mode)

                with server(self.remote, Handler) as run:
                    result = run(*flags, "--retries", "1", "upload", self.client, "/")
                self.assertTrue(changes, result)
                self.assertEqual(target.read_bytes(), b"edited", result)
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(list(self.remote.iterdir()), [target])

    def test_size_only_upload_checks_the_final_listing_before_rename(self):
        write(self.client, b"client", MIDDLE)
        target = self.target
        for replacement, mlst in ((b"cl", False), (b"longer than the original", False), (None, False),
                                  (b"cl", True), (None, True)):
            with self.subTest(replacement=replacement, mlst=mlst):
                target.unlink(missing_ok=True)
                copies, listings, probes, removed = [], [], [], []

                class Handler(FTPHandler):
                    def ftp_FEAT(self, line):
                        optional = " MLST type*;size*;modify*;\r\n" if mlst else ""
                        self.respond(f"211-Features\r\n SIZE\r\n{optional}211 End")

                    def ftp_MLST(self, path):
                        return self.respond("550 Cannot inspect file.")

                    def ftp_STOR(self, path, mode="w"):
                        copies.append(Path(path))
                        return super().ftp_STOR(path, mode)

                    def ftp_SIZE(self, path):
                        probes.append(Path(path))
                        if Path(path) == target and copies and replacement is not None:
                            # A previous SIZE already proved the entire stage
                            # was there, even if the new file shares a prefix.
                            write(copies[-1], replacement, LATE)
                        return super().ftp_SIZE(path)

                    def ftp_LIST(self, path):
                        listings.append(path)
                        return super().ftp_LIST(path)

                    def ftp_DELE(self, path):
                        removed.append(path)
                        return super().ftp_DELE(path)

                with server(self.remote, Handler) as run:
                    result = run("--retries", "1", "upload", self.client, "/")
                self.assertEqual(len(copies), 1, result)
                self.assertEqual(probes[:2], [copies[0], target])
                self.assertEqual(removed, [], result)
                self.assertEqual(result.returncode, int(replacement is not None), result)
                if replacement is None:
                    self.assertEqual(len(listings), 2, listings)
                    self.assertEqual(target.read_bytes(), b"client")
                    target.unlink()
                else:
                    self.assertFalse(target.exists())
                    self.assertEqual(copies[0].read_bytes(), replacement)
                    copies[0].unlink()

    def test_legacy_upload_checks_temporary_and_final_name_together(self):
        for i in range(3):
            write(self.local / str(i), b"client", MIDDLE)
        for code in (500, 502, 504, 550):
            with self.subTest(code=code):
                commands = []

                class Handler(FTPHandler):
                    def ftp_FEAT(self, line):
                        self.respond("211 End")

                    def ftp_SIZE(self, path):
                        commands.append(Path(path))
                        self.respond(f"{code} Unavailable.")

                    def ftp_LIST(self, path):
                        commands.append("LIST")
                        return super().ftp_LIST(path)

                with server(self.remote, Handler) as run:
                    result = run("-j", "1", "upload", self.local, "/")
                self.assertEqual(result.returncode, 0, result)
                self.assertEqual(commands.count("LIST"), 4, commands)
                probes = [p for p in commands if p != "LIST"]
                self.assertEqual(len(probes), 6 if code == 550 else 1, probes)
                self.assertEqual(sum(p.name.endswith(".part") for p in probes), 3 if code == 550 else 1)
                for file in self.local.iterdir():
                    copy = self.remote / self.local.name / file.name
                    self.assertEqual(copy.read_bytes(), b"client")
                    copy.unlink()
                (self.remote / self.local.name).rmdir()

    def test_upload_rechecks_staged_size_after_timestamp_change(self):
        write(self.client, b"client", MIDDLE)
        for profile in ("size", "mlst", "mode"):
            for replace in (False, True):
                with self.subTest(profile=profile, replace=replace):
                    self.target.unlink(missing_ok=True)
                    if replace:
                        write(self.target, b"original", EARLY)
                    commands = []

                    class Handler(FTPHandler):
                        def ftp_FEAT(self, line):
                            if profile == "mode":
                                return super().ftp_FEAT(line)
                            fact = "SIZE" if profile == "size" else "MLST type*;size*;modify*;"
                            self.respond(f"211-Features\r\n MFMT\r\n {fact}\r\n211 End")

                        def ftp_MFMT(self, path, timeval):
                            commands.append(Path(path))
                            Path(path).write_bytes(b"cli")
                            return super().ftp_MFMT(path, timeval)

                    with server(self.remote, Handler) as run:
                        result = run("upload", self.client, "/")
                    self.assertTrue(commands)
                    self.assertTrue(all(path.name.endswith(".part") for path in commands))
                    if replace:
                        self.assertEqual(self.target.read_bytes(), b"original", result)
                        self.assertEqual(self.target.stat().st_mtime, EARLY)
                    self.assertEqual(list(self.remote.iterdir()), [self.target] if replace else [], result)
                    self.assertEqual(result.returncode, 1, result)

    def test_verified_download_full_chunks_and_tail(self):
        data = bytes(range(256)) * 16384 + b"tail"
        write(self.target, data, MIDDLE)
        reads = []

        class Handler(FTPHandler):
            def ftp_RETR(self, path):
                reads.append(Path(path))
                return super().ftp_RETR(path)

        with server(self.remote, Handler) as run:
            result = run("--verify", "download", "/report", self.local)
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(reads, [self.target, self.target])
        self.assertEqual(self.client.read_bytes(), data)
        self.assertEqual(list(self.local.iterdir()), [self.client])

    def test_verified_download_keeps_a_stage_edited_during_readback(self):
        for change in ("replace", "edit", "edit-and-interrupt", "open", "large-interrupt"):
            with self.subTest(change=change):
                write(self.client, b"original", EARLY)
                # A save after concurrent hashing and writing can also
                # preserve size and timestamp while changing only the tail.
                prefix = b"a" * (2 * 1024 * 1024) if change == "large-interrupt" else b""
                write(self.target, prefix + b"server", MIDDLE)
                local = self.local
                reads = []

                class Handler(FTPHandler):
                    def ftp_RETR(self, path):
                        reads.append(path)
                        if len(reads) == (1 if change == "open" else 2):
                            # A save can replace the name while its descriptor
                            # is open or after the local checksum has finished.
                            stage, = local.glob(".miftp-*.part")
                            stamp = stage.stat().st_mtime_ns
                            if change in ("replace", "open"):
                                replacement = local / "next"
                                replacement.write_bytes(b"edited")
                                replacement.replace(stage)
                            else:
                                stage.write_bytes(prefix + b"edited")
                            os.utime(stage, ns=(stamp, stamp))
                            if change in ("edit-and-interrupt", "large-interrupt"):
                                return self.respond("451 Verification interrupted.")
                        return super().ftp_RETR(path)

                with server(self.remote, Handler) as run:
                    result = run("--verify", "--retries", "1", "download", "/report", self.local)
                self.assertGreaterEqual(len(reads), 1 if change == "open" else 2, result)
                self.assertEqual(self.client.read_bytes(), b"original", result)
                self.assertEqual(result.returncode, 1, result)
                stage, = self.local.glob(".miftp-*.part")
                self.assertEqual(stage.read_bytes(), prefix + b"edited")
                stage.unlink()

    def test_verified_upload_rechecks_stage_after_readback(self):
        for change in ("length", "mode", "mtime", "unreadable"):
            with self.subTest(change=change):
                write(self.client, b"client", MIDDLE)
                write(self.target, b"original", EARLY)
                self.target.chmod(0o600)
                reads = []

                class Handler(FTPHandler):
                    def ftp_RETR(self, path):
                        stage = Path(path)
                        reads.append(stage)
                        # Complete a read from the old inode after another writer
                        # has changed the name MiFTP is about to publish.
                        data = stage.read_bytes()
                        if change == "mode":
                            stage.chmod(0o644)
                        elif change == "mtime":
                            write(stage, b"edited", LATE)
                        else:
                            write(stage, b"longer edit", MIDDLE)
                        return self.push_dtp_data(data, isproducer=False, cmd="RETR")

                    def ftp_MLST(self, path):
                        if change == "unreadable" and reads and Path(path) == reads[-1]:
                            return self.respond("450 Temporary file unavailable")
                        return super().ftp_MLST(path)

                with server(self.remote, Handler) as run:
                    result = run("--verify", "--retries", "1", "upload", self.client, "/")
                self.assertEqual(len(reads), 1, result)
                self.assertTrue(reads[0].name.endswith(".part"))
                self.assertEqual(self.target.read_bytes(), b"original", result)
                self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
                self.assertEqual(result.returncode, 1, result)
                self.assertTrue(reads[0].exists(), result)
                reads[0].unlink()

    def test_retry_after_failed_verification_of_an_unchanged_stage(self):
        for direction in ("upload", "download"):
            with self.subTest(direction=direction):
                write(self.target, b"original", EARLY)
                write(self.client, b"client", MIDDLE)
                reads = []

                class Handler(FTPHandler):
                    def ftp_RETR(self, path):
                        reads.append(path)
                        if len(reads) == (1 if direction == "upload" else 2):
                            return self.respond("451 Retry later.")
                        return super().ftp_RETR(path)

                with server(self.remote, Handler) as run:
                    args = ("/report", self.local) if direction == "download" else (self.client, "/")
                    result = run("--verify", "--retries", "1", direction, *args)
                self.assertEqual(result.returncode, 0, result)
                self.assertEqual(self.target.read_bytes(), self.client.read_bytes(), result)
                self.assertEqual(list(self.local.iterdir()), [self.client])
                self.assertEqual(list(self.remote.iterdir()), [self.target])

    def test_failed_verification_keeps_changed_upload(self):
        write(self.client, b"client", MIDDLE)
        for reply in ("failed", "short", "mismatch", "target"):
            with self.subTest(reply=reply):
                target = self.target
                write(target, b"original", EARLY)
                stores = []
                changed = []

                class Handler(FTPHandler):
                    def ftp_STOR(self, path, mode="w"):
                        stores.append(Path(path))
                        return super().ftp_STOR(path, mode)

                    def ftp_RETR(self, path):
                        if not stores or changed or (reply == "target") != (Path(path) == target):
                            return super().ftp_RETR(path)
                        # A save changes the temporary name during a failed
                        # read of either the upload or the old destination.
                        changed.append(stores[0])
                        write(stores[0], b"other writer", LATE)
                        if reply in ("failed", "target"):
                            return self.respond("451 Retry later.")
                        data = b"cli" if reply == "short" else b"edited"
                        return self.push_dtp_data(data, isproducer=False, cmd="RETR")

                with server(self.remote, Handler) as run:
                    flag = "--verify-existing" if reply == "target" else "--verify"
                    result = run(flag, "--retries", "1", "upload", self.client, "/")
                self.assertTrue(changed, result)
                self.assertTrue(changed[0].exists(), result)
                self.assertEqual(changed[0].read_bytes(), b"other writer", result)
                self.assertEqual(target.read_bytes(), b"original", result)
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(len(stores), 1)
                changed[0].unlink()

    def test_verification_mismatch_keeps_an_in_place_edit_with_unchanged_facts(self):
        for size in (6, 8 * 1024 * 1024 + 1):
            with self.subTest(size=size):
                write(self.client, b"A" * size, MIDDLE)
                edits, changes = [], []

                class Handler(record_stage_changes(changes)):
                    def ftp_RETR(self, path):
                        if not edits:
                            stage = Path(path)
                            stamp = stage.stat().st_mtime_ns
                            with stage.open("r+b") as file:
                                file.write(b"B")
                            os.utime(stage, ns=(stamp, stamp))
                            edits.append(stage)
                        return super().ftp_RETR(path)

                with server(self.remote, Handler) as run:
                    result = run("--no-turbo", "--verify", "upload", self.client, "/")
                self.assertEqual(result.returncode, 1, result)
                self.assertFalse(self.target.exists())
                self.assertEqual(changes, [], result)
                self.assertEqual(self.client.read_bytes(), b"A" * size)
                self.assertIn("Left unchanged", result.stderr)
                self.assertIn(edits[0].name, result.stderr)
                self.assertEqual(edits[0].read_bytes(), b"B" + b"A" * (size - 1))
                edits[0].unlink()

    def test_verification_mismatch_can_remove_a_confirmed_upload(self):
        write(self.client, b"client", MIDDLE)
        reads, changes = [], []

        class Handler(record_stage_changes(changes)):
            def ftp_RETR(self, path):
                reads.append(Path(path))
                if len(reads) == 1:
                    return self.push_dtp_data(b"broken", isproducer=False, cmd="RETR")
                return super().ftp_RETR(path)

        with server(self.remote, Handler) as run:
            result = run("--verify", "upload", self.client, "/")
        self.assertEqual(result.returncode, 1, result)
        self.assertEqual(len(reads), 2, result)
        self.assertEqual(reads[0], reads[1])
        self.assertEqual(changes, [("DELE", reads[0])])
        self.assertEqual(self.client.read_bytes(), b"client")
        self.assertIn("SHA-256 mismatch", result.stderr)
        self.assertEqual(list(self.remote.iterdir()), [], result)

    def test_failed_verification_keeps_changed_download(self):
        write(self.target, b"server", MIDDLE)
        write(self.client, b"original", EARLY)
        local = self.local
        reads = []
        changed = []

        class Handler(FTPHandler):
            def ftp_RETR(self, path):
                reads.append(path)
                if len(reads) == 2:
                    stage, = local.glob(".miftp-*.part")
                    changed.append(stage)
                    write(stage, b"other writer", LATE)
                    return self.respond("451 Retry later.")
                return super().ftp_RETR(path)

        with server(self.remote, Handler) as run:
            result = run("--verify", "--retries", "1", "download", "/report", self.local)
        self.assertTrue(changed, result)
        self.assertEqual(changed[0].read_bytes(), b"other writer", result)
        self.assertEqual(self.client.read_bytes(), b"original", result)
        self.assertEqual(result.returncode, 1, result)
        self.assertEqual(len(reads), 2)

    def test_failed_readback_preserves_same_size_replacement(self):
        write(self.client, b"client", MIDDLE)
        for profile in ("unique", "mtime", "restored-time", "no-id", "untimed", "size", "list", "unavailable"):
            with self.subTest(profile=profile):
                stages = []
                self.target.unlink(missing_ok=True)

                class Handler(FTPHandler):
                    def ftp_FEAT(self, line):
                        if profile == "no-id":
                            return self.respond("211-Features\r\n SIZE\r\n MLST type*;size*;modify*;\r\n211 End")
                        if profile == "untimed":
                            return self.respond("211-Features\r\n MLST type*;size*;\r\n211 End")
                        if profile == "size":
                            return self.respond("211-Features\r\n SIZE\r\n211 End")
                        if profile == "list":
                            return self.respond("211 End")
                        return super().ftp_FEAT(line)

                    def ftp_SIZE(self, path):
                        if profile == "list":
                            return self.respond("502 SIZE unavailable.")
                        return super().ftp_SIZE(path)

                    def ftp_MLST(self, path):
                        if profile == "untimed":
                            self._current_facts = ["type", "size"]
                        elif profile == "no-id":
                            self._current_facts = ["type", "size", "modify"]
                        if profile == "unavailable" and stages and Path(path) == stages[0]:
                            return self.respond("450 File busy.")
                        return super().ftp_MLST(path)

                    def ftp_RETR(self, path):
                        if stages:
                            return super().ftp_RETR(path)
                        stage = Path(path)
                        stages.append(stage)
                        stamp = stage.stat().st_mtime
                        if profile == "restored-time":
                            write(stage, b"edited", stamp)
                        else:
                            replacement = stage.with_name("replacement")
                            write(replacement, b"edited", LATE if profile == "mtime" else stamp)
                            replacement.replace(stage)
                        return self.respond("451 Retry later.")

                with server(self.remote, Handler) as run:
                    result = run("--verify", "--retries", "1", "upload", self.client, "/")
                self.assertTrue(stages, result)
                self.assertTrue(stages[0].exists(), result)
                self.assertEqual(stages[0].read_bytes(), b"edited", result)
                self.assertFalse(self.target.exists(), result)
                self.assertEqual(result.returncode, 1, result)
                stages[0].unlink()

    def test_verified_upload_preserves_an_in_place_edit_during_publication_failure(self):
        data = b"a" * (3 * 1024 * 1024)
        write(self.client, data, MIDDLE)
        target = self.target
        for failure in ("read", "facts", "rename", "checksum"):
            with self.subTest(failure=failure):
                write(target, b"original", EARLY)
                stores, edits, deletes = [], [], []

                class Handler(ChecksumHandler if failure == "checksum" else FTPHandler):
                    def ftp_STOR(self, path, mode="w"):
                        stores.append(Path(path))
                        return super().ftp_STOR(path, mode)

                    def interrupt(self):
                        # In-place saves can retain all MLST facts including
                        # the upload's Unique, size, mode and exact timestamp.
                        stage = stores[0]
                        edits.append(stage)
                        write(stage, b"b" * len(data), stage.stat().st_mtime)
                        return self.respond("451 Verification interrupted.")

                    def ftp_RETR(self, path):
                        if failure == "read" and stores and not edits and Path(path) == target:
                            return self.interrupt()
                        return super().ftp_RETR(path)

                    def ftp_XSHA256(self, path):
                        if stores and not edits and Path(path) == target:
                            return self.interrupt()
                        return super().ftp_XSHA256(path)

                    def ftp_MLST(self, path):
                        if failure == "facts" and stores and not edits and Path(path) == target:
                            return self.interrupt()
                        return super().ftp_MLST(path)

                    def ftp_RNTO(self, path):
                        if failure == "rename" and not edits:
                            self._rnfr = None
                            return self.interrupt()
                        return super().ftp_RNTO(path)

                    def ftp_DELE(self, path):
                        deletes.append(Path(path))
                        return super().ftp_DELE(path)

                with server(self.remote, Handler) as run:
                    flag = "--verify-existing" if failure == "read" else "--verify"
                    result = run(flag, "--retries", "1", "upload", self.client, "/")
                self.assertTrue(edits, result)
                self.assertEqual(deletes, [], result)
                self.assertEqual(stores, edits, result)
                self.assertEqual(edits[0].read_bytes(), b"b" * len(data))
                self.assertEqual(target.read_bytes(), b"original")
                self.assertEqual(result.returncode, 1, result)
                edits[0].unlink()

    def test_upload_preserves_a_replacement_during_permission_confirmation(self):
        write(self.client, b"client", MIDDLE)
        for flags in ([], ["--verify"], ["--verify-existing"]):
            with self.subTest(flags=flags):
                write(self.target, b"original", EARLY)
                self.target.chmod(0o600)
                changed = []

                class Handler(FTPHandler):
                    def on_file_received(self, path):
                        Path(path).chmod(0o644)

                    def ftp_SITE_CHMOD(self, path, mode):
                        stage = Path(path)
                        changed.append(stage)
                        copy = stage.with_name("replacement")
                        write(copy, b"edited", stage.stat().st_mtime)
                        copy.replace(stage)
                        return super().ftp_SITE_CHMOD(path, mode)

                with server(self.remote, Handler) as run:
                    result = run(*flags, "--retries", "1", "upload", self.client, "/")
                self.assertTrue(changed, result)
                self.assertEqual(len(changed), 1, result)
                self.assertEqual(self.target.read_bytes(), b"original", result)
                self.assertTrue(changed[0].exists(), result)
                self.assertEqual(changed[0].read_bytes(), b"edited", result)
                self.assertEqual(result.returncode, 1, result)
                changed[0].unlink()

    def test_permission_confirmation_keeps_a_changed_stage_on_the_same_inode(self):
        write(self.client, b"client", MIDDLE)
        for case in ("edit", "verify-edit", "strict-edit", "touch", "fraction",
                     "equal", "omitted", "omitted-edit", "listed", "lost"):
            with self.subTest(case=case):
                write(self.target, b"original", EARLY)
                self.target.chmod(0o600)
                stages, commands = [], []

                class Handler(FTPHandler):
                    def process_command(self, cmd, *args, **kwargs):
                        commands.append(cmd)
                        return super().process_command(cmd, *args, **kwargs)

                    def on_file_received(self, path):
                        Path(path).chmod(0o644)

                    def ftp_SITE_CHMOD(self, path, mode):
                        stages.append(Path(path))
                        if case.endswith("edit"):
                            write(stages[-1], b"edited", LATE)
                        if case == "touch":
                            os.utime(path, (LATE, LATE))
                        return super().ftp_SITE_CHMOD(path, mode)

                    def ftp_MLST(self, path):
                        if not path.endswith(".part"):
                            return super().ftp_MLST(path)
                        if case in ("equal", "fraction"):
                            fraction = "10" if not stages else "1" if case == "equal" else "2"
                            mode = Path(path).stat().st_mode & 0o777
                            facts = f"type=file;size=6;modify=20200101000000.{fraction};unique=x;unix.mode={mode:o};"
                            return self.respond(f"250-Listing\r\n {facts} {self.fs.fs2ftp(path)}\r\n250 End")
                        facts = self._current_facts
                        if stages and case in ("omitted", "omitted-edit", "listed", "lost"):
                            self._current_facts = [f for f in facts if f != "modify"]
                        result = super().ftp_MLST(path)
                        if case != "lost":
                            self._current_facts = facts
                        return result

                    def ftp_MDTM(self, path):
                        if case in ("lost", "listed") and stages:
                            return self.respond("550 Permission denied.")
                        return super().ftp_MDTM(path)

                flags = {"verify-edit": ["--verify"], "strict-edit": ["--verify-existing"]}.get(case, [])
                with server(self.remote, Handler) as run:
                    result = run(*flags, "--retries", "1", "upload", self.client, "/")
                self.assertEqual(len(stages), 1, result)
                ok = case in ("equal", "omitted", "listed")
                self.assertEqual(result.returncode, int(not ok), result)
                self.assertEqual(self.target.read_bytes(), b"client" if ok else b"original")
                self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
                self.assertEqual(commands.count("RNTO"), int(ok), commands)
                self.assertNotIn("DELE", commands)
                if not ok:
                    self.assertEqual(stages[0].read_bytes(), b"edited" if case.endswith("edit") else b"client")
                    self.assertIn(stages[0].name, result.stderr)
                    stages[0].unlink()

    def test_stage_rechecks_accept_only_equivalent_modify_padding(self):
        write(self.client, b"client", MIDDLE)
        target = self.target
        for profile in ("checked", "listed", "denied"):
            denied = profile == "denied"
            for before, after, same in ((".10", ".1", True), ("", ".000", True),
                                        (".1234567891", ".12345678910", True), (".1234567891", ".1234567892", False),
                                        (".1", ".100000001", False), (".1", "", False)):
                with self.subTest(profile=profile, before=before, after=after):
                    write(target, b"original", EARLY)
                    target.chmod(0o600)
                    stages, probes, commands = [], [], []

                    class Handler(FTPHandler):
                        def ftp_FEAT(self, line):
                            if profile == "listed":
                                return self.respond("211-Features\r\n MLST type*;size*;modify*;unique*;\r\n MFMT\r\n211 End")
                            return super().ftp_FEAT(line)

                        def process_command(self, cmd, *args, **kwargs):
                            commands.append(cmd)
                            return super().process_command(cmd, *args, **kwargs)

                        def on_file_received(self, path):
                            stages.append(Path(path))
                            stages[-1].chmod(0o644)

                        def stage_facts(self):
                            probes.append(stages[-1])
                            # The post-CHMOD observation precedes readback.
                            fraction = before if len(probes) <= 2 else after
                            mode = stages[-1].stat().st_mode & 0o777
                            return f"type=file;size=6;modify=20200101000000{fraction};unique=x;unix.mode={mode:o};"

                        def ftp_MLST(self, path):
                            if stages and denied and Path(path) == target:
                                return self.respond("550 Permission denied.")
                            if not stages or Path(path) != stages[-1]:
                                return super().ftp_MLST(path)
                            self.respond(f"250-Listing\r\n {self.stage_facts()} {self.fs.fs2ftp(path)}\r\n250 End")

                        def ftp_MLSD(self, path):
                            if stages and denied:
                                return self.respond("550 Permission denied.")
                            if profile == "listed":
                                rows = "type=file;size=8;modify=20150101000000; report\r\n"
                                if stages:
                                    rows += f"{self.stage_facts()} {stages[-1].name}\r\n"
                                return self.push_dtp_data(rows.encode(), cmd="MLSD")
                            return super().ftp_MLSD(path)

                    with server(self.remote, Handler) as run:
                        flags = [] if denied else ["--verify"]
                        result = run(*flags, "upload", self.client, "/")
                    self.assertGreaterEqual(len(probes), 3, result)
                    self.assertEqual(result.returncode, int(denied or not same), result)
                    self.assertEqual(target.read_bytes(), b"client" if same and not denied else b"original")
                    self.assertEqual(commands.count("DELE"), int(denied and same), commands)
                    self.assertEqual(stages[0].exists(), not same, result)
                    if not same:
                        self.assertIn(stages[0].name, result.stderr)
                        stages[0].unlink()

    def test_verified_upload_rechecks_mlst_unique(self):
        write(self.client, b"client", MIDDLE)
        write(self.target, b"original", EARLY)
        reads = []

        class Handler(FTPHandler):
            def ftp_RETR(self, path):
                stage = Path(path)
                reads.append(stage)
                original = stage.read_bytes()
                replacement = stage.with_name("replacement")
                write(replacement, b"edited", MIDDLE)
                replacement.chmod(stage.stat().st_mode & 0o777)
                replacement.replace(stage)
                return self.push_dtp_data(original, isproducer=False, cmd="RETR")

        with server(self.remote, Handler) as run:
            result = run("--verify", "--retries", "1", "upload", self.client, "/")
        self.assertEqual(len(reads), 1, result)
        self.assertEqual(self.target.read_bytes(), b"original", result)
        self.assertEqual(result.returncode, 1, result)
        self.assertEqual(reads[0].read_bytes(), b"edited")

    def test_local_parent_changed_between_scan_and_worker(self):
        for direction in ("download", "upload"):
            with self.subTest(direction=direction):
                folder = self.local / direction
                folder.mkdir()
                changed = self.local / (direction + "-other")
                changed.mkdir()
                original = self.local / (direction + "-original")
                self.target.unlink(missing_ok=True)
                if direction == "download":
                    write(self.target, b"server", EARLY)
                else:
                    write(folder / "report", b"client", MIDDLE)
                    write(changed / "report", b"edited", MIDDLE)

                class Handler(FTPHandler):
                    def ftp_MLSD(self, path):
                        if not original.exists():
                            folder.rename(original)
                            folder.symlink_to(changed, target_is_directory=True)
                        return super().ftp_MLSD(path)

                with server(self.remote, Handler) as run:
                    args = ("/report", folder) if direction == "download" else (folder / "report", "/")
                    result = run("--verify", direction, *args)
                self.assertTrue(folder.is_symlink(), result)
                actual = changed / "report" if direction == "download" else self.target
                self.assertFalse(actual.exists(), result)
                self.assertEqual(result.returncode, 1, result)

    def test_remote_parent_changed_before_worker(self):
        for direction in ("upload", "download"):
            with self.subTest(direction=direction):
                folder = self.remote / direction
                folder.mkdir()
                other = self.remote / (direction + "-other")
                other.mkdir()
                original = self.remote / (direction + "-original")
                self.client.unlink(missing_ok=True)
                if direction == "upload":
                    write(self.client, b"client", MIDDLE)
                else:
                    write(folder / "report", b"server", EARLY)
                    write(other / "report", b"edited", EARLY)
                payloads = []

                class Handler(FTPHandler):
                    def ftp_MLSD(self, path):
                        if Path(path) == folder and not original.exists():
                            folder.rename(original)
                            folder.symlink_to(other.name, target_is_directory=True)
                        return super().ftp_MLSD(path)

                    def ftp_STOR(self, path, mode="w"):
                        payloads.append(path)
                        return super().ftp_STOR(path, mode)

                    def ftp_RETR(self, path):
                        payloads.append(path)
                        return super().ftp_RETR(path)

                with server(self.remote, Handler) as run:
                    args = (self.client, "/upload") if direction == "upload" else ("/download/report", self.local)
                    result = run(direction, *args)
                self.assertTrue(folder.is_symlink(), result)
                self.assertFalse(payloads, result)
                self.assertEqual(result.returncode, 1, result)

    def test_parent_replaced_during_transfer(self):
        for side in ("local", "remote"):
            for direction in ("upload", "download"):
                with self.subTest(side=side, direction=direction):
                    name = f"{side}-{direction}"
                    local = self.local / name
                    remote = self.remote / name
                    local.mkdir()
                    remote.mkdir()
                    folder = local if side == "local" else remote
                    moved = folder.with_name(name + "-moved")
                    source, dest = (local, remote) if direction == "upload" else (remote, local)
                    write(source / "report", b"client", MIDDLE)

                    class Handler(FTPHandler):
                        def ftp_RETR(self, path):
                            if not moved.exists():
                                folder.rename(moved)
                                folder.symlink_to(moved.name, target_is_directory=True)
                            return super().ftp_RETR(path)

                    with server(self.remote, Handler) as run:
                        args = (local / "report", "/" + name) if direction == "upload" else (f"/{name}/report", local)
                        result = run("--verify", direction, *args)
                    self.assertTrue(folder.is_symlink(), result)
                    self.assertEqual((source / "report").read_bytes(), b"client")
                    self.assertFalse((dest / "report").exists(), result)
                    self.assertEqual(result.returncode, 1, result)

    def test_cleanup_rechecks_the_destination_directory(self):
        for direction in ("upload", "download"):
            with self.subTest(direction=direction):
                local = self.local / direction
                remote = self.remote / direction
                local.mkdir()
                remote.mkdir()
                source, dest = (local, remote) if direction == "upload" else (remote, local)
                write(source / "report", b"client", MIDDLE)
                moved = dest.with_name(direction + "-moved")

                class Handler(FTPHandler):
                    def ftp_RETR(self, path):
                        dest.rename(moved)
                        dest.symlink_to(moved.name, target_is_directory=True)
                        return self.respond("451 Retry later.")

                with server(self.remote, Handler) as run:
                    args = (local / "report", "/upload") if direction == "upload" else ("/download/report", local)
                    result = run("--verify", direction, *args)
                self.assertTrue(dest.is_symlink(), result)
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(len(list(moved.glob(".miftp-*.part"))), 1, result)
                self.assertFalse((dest / "report").exists())

    def test_queued_download_rechecks_the_directory_identity(self):
        folder = self.remote / "tree"
        folder.mkdir()
        for name in ("one", "two"):
            write(folder / name, b"server", MIDDLE)
        local = self.local / "tree"
        local.mkdir()
        moved = self.local / "moved"
        reads = []

        class Handler(FTPHandler):
            def ftp_RETR(self, path):
                reads.append(path)
                if len(reads) == 1:
                    local.rename(moved)
                    local.mkdir()
                return super().ftp_RETR(path)

        with server(self.remote, Handler) as run:
            result = run("-j", "1", "download", "/tree", self.local)
        self.assertTrue(moved.is_dir(), result)
        self.assertEqual(list(local.iterdir()), [], result)
        self.assertEqual(len(reads), 1, result)
        self.assertEqual(result.returncode, 1, result)

    def test_substituted_local_ancestor_preserves_the_child_inode(self):
        for direction in ("upload", "download"):
            with self.subTest(direction=direction):
                folder = self.local / direction
                sub = folder / "sub"
                sub.mkdir(parents=True)
                moved = folder.with_name(direction + "-moved")
                before = sub.stat().st_ino
                self.target.unlink(missing_ok=True)
                if direction == "upload":
                    write(sub / "report", b"client", MIDDLE)
                else:
                    write(self.target, b"server", MIDDLE)

                class Handler(FTPHandler):
                    def ftp_RETR(self, path):
                        if not moved.exists():
                            folder.rename(moved)
                            folder.symlink_to(moved.name, target_is_directory=True)
                        return super().ftp_RETR(path)

                with server(self.remote, Handler) as run:
                    args = (sub / "report", "/") if direction == "upload" else ("/report", sub)
                    result = run("--verify", direction, *args)
                self.assertTrue(folder.is_symlink(), result)
                self.assertEqual(before, sub.stat().st_ino)
                dest = self.target if direction == "upload" else sub / "report"
                self.assertFalse(dest.exists(), result)
                self.assertEqual(result.returncode, 1, result)

    def test_no_listings_on_empty_root(self):
        write(self.client, b"client", MIDDLE)

        class Handler(FTPHandler):
            def ftp_MLSD(self, path):
                return self.respond("502 MLSD unavailable.")

            def ftp_LIST(self, path):
                return self.respond("502 LIST unavailable.")

        with server(self.remote, Handler) as run:
            result = run("upload", self.client, "/")
            self.assertEqual(result.returncode, 0, result)
            self.assertEqual(self.target.read_bytes(), b"client")
            self.client.unlink()
            result = run("download", "/report", self.local)
            self.assertEqual(result.returncode, 0, result)
            self.assertEqual(self.client.read_bytes(), b"client")

    def test_remote_parent_changed_during_retry(self):
        for direction in ("upload", "download"):
            with self.subTest(direction=direction):
                folder = self.remote / direction
                folder.mkdir()
                other = self.remote / (direction + "-other")
                other.mkdir()
                original = self.remote / (direction + "-original")
                self.client.unlink(missing_ok=True)
                if direction == "upload":
                    write(self.client, b"client", MIDDLE)
                else:
                    write(folder / "report", b"server", EARLY)
                    write(other / "report", b"edited", EARLY)

                class Handler(FTPHandler):
                    def interrupt(self):
                        folder.rename(original)
                        folder.symlink_to(other.name, target_is_directory=True)
                        return self.respond("451 Retry later.")

                    def ftp_STOR(self, path, mode="w"):
                        if not original.exists():
                            return self.interrupt()
                        return super().ftp_STOR(path, mode)

                    def ftp_RETR(self, path):
                        if not original.exists():
                            return self.interrupt()
                        return super().ftp_RETR(path)

                with server(self.remote, Handler) as run:
                    args = (self.client, "/upload") if direction == "upload" else ("/download/report", self.local)
                    result = run("--verify", "--retries", "1", direction, *args)
                self.assertTrue(folder.is_symlink(), result)
                actual = other / "report" if direction == "upload" else self.client
                self.assertFalse(actual.exists(), result)
                self.assertEqual(result.returncode, 1, result)

    def test_large_verified_upload_recovers_after_failed_readback(self):
        payload = b"report01" * (1024 * 1024) + b"tail"
        write(self.client, payload, MIDDLE)
        reads = []

        class Handler(FTPHandler):
            def ftp_RETR(self, path):
                reads.append(Path(path))
                if len(reads) == 1:
                    return self.respond("451 Retry later.")
                return super().ftp_RETR(path)

        with server(self.remote, Handler) as run:
            result = run("--no-turbo", "--verify", "--retries", "1", "upload", self.client, "/")
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(len(reads), 2)
        self.assertTrue(all(p.name.endswith(".part") for p in reads))
        self.assertEqual(reads[0], reads[1])
        self.assertEqual(self.target.read_bytes(), payload)
        self.assertEqual(list(self.remote.iterdir()), [self.target])

    def test_large_verified_upload_bounds_retries_and_keeps_concurrent_changes(self):
        payload = b"report01" * (1024 * 1024) + b"tail"
        write(self.client, payload, MIDDLE)
        for retries, change in [(0, None), (1, None), (1, "replace"), (1, "edit"), (1, "denied")]:
            with self.subTest(retries=retries, change=change):
                stores, reads = [], []

                class Handler(FTPHandler):
                    def ftp_STOR(self, path, mode="w"):
                        stores.append(Path(path))
                        return super().ftp_STOR(path, mode)

                    def ftp_RETR(self, path):
                        reads.append(Path(path))
                        if change == "denied":
                            return self.respond("550 Permission denied.")
                        if len(reads) == 1:
                            if change in ("replace", "edit"):
                                stamp = Path(path).stat().st_mtime
                                copy = Path(path).with_name("draft") if change == "replace" else Path(path)
                                write(copy, b"X" + payload[1:], stamp)
                                if change == "replace":
                                    copy.replace(path)
                            return self.respond("451 Retry later.")
                        if change:
                            return super().ftp_RETR(path)
                        return self.respond("450 File busy.")

                with server(self.remote, Handler) as run:
                    result = run("--no-turbo", "--verify", "--retries", str(retries), "upload", self.client, "/")
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(len(stores), 1)
                expected = 1 if change in ("replace", "denied") else 1 + retries
                self.assertEqual(reads, stores * expected, result)
                self.assertFalse(self.target.exists())
                self.assertEqual(stores[0].read_bytes(), b"X" + payload[1:] if change in ("replace", "edit") else payload)
                stores[0].unlink()

    def test_large_upload_requires_unchanged_source_stage_and_destination(self):
        # Cross several complete 2 MiB blocks and a short final block.
        size = 8 * 1024 * 1024 + 17
        for change in ("shrink", "grow", "stage", "destination"):
            with self.subTest(change=change):
                source = self.local / change
                target = self.remote / change
                write(source, b"A" * size, MIDDLE)
                write(target, b"original", EARLY)
                events = []

                class Handler(FTPHandler):
                    def ftp_STOR(self, path, mode="w"):
                        events.append("store")
                        if change in ("shrink", "grow"):
                            with source.open("r+b") as file:
                                file.truncate(size - 18 if change == "shrink" else size + 1)
                        return super().ftp_STOR(path, mode)

                    def ftp_RETR(self, path):
                        events.append("readback")
                        if change == "stage":
                            # Leave the advertised size and timestamp intact.
                            write(Path(path), b"A" * (size - 1) + b"B", Path(path).stat().st_mtime)
                        elif change == "destination":
                            write(target, b"concurrent edit", LATE)
                        return super().ftp_RETR(path)

                    def ftp_RNFR(self, path):
                        events.append("rename")
                        return super().ftp_RNFR(path)

                with server(self.remote, Handler) as run:
                    options = ["--verify"] if change in ("stage", "destination") else []
                    result = run("--no-turbo", *options, "upload", source, "/")
                self.assertIn("store", events)
                if options:
                    self.assertIn("readback", events)
                self.assertNotIn("rename", events)
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(target.read_bytes(), b"concurrent edit" if change == "destination" else b"original")

    def test_verified_upload_checks_content_after_metadata_changes(self):
        write(self.client, b"client", MIDDLE)
        for change in ("MFMT", "CHMOD", "CHMOD-preserved"):
            with self.subTest(change=change):
                write(self.target, b"original", EARLY)
                self.target.chmod(0o600)
                commands, stages, changes = [], [], []

                class Handler(record_stage_changes(changes)):
                    def on_file_received(self, path):
                        Path(path).chmod(0o644)

                    def ftp_MFMT(self, path, timeval):
                        commands.append("MFMT")
                        if change == "MFMT":
                            Path(path).write_bytes(b"edited")
                        return super().ftp_MFMT(path, timeval)

                    def ftp_SITE_CHMOD(self, path, mode):
                        commands.append("CHMOD")
                        stages.append(Path(path))
                        if change == "CHMOD":
                            Path(path).write_bytes(b"edited")
                        if change == "CHMOD-preserved":
                            # Exercise the readback even when Modify is unchanged.
                            write(Path(path), b"edited", Path(path).stat().st_mtime)
                        return super().ftp_SITE_CHMOD(path, mode)

                    def ftp_RETR(self, path):
                        commands.append("RETR")
                        return super().ftp_RETR(path)

                with server(self.remote, Handler) as run:
                    result = run("--verify", "upload", self.client, "/")
                # CHMOD can expose a changed timestamp immediately. For
                # identical facts, cleanup must check the bytes again.
                self.assertEqual(commands.count("RETR"), 0 if change == "CHMOD" else 2, commands)
                self.assertIn(change.split("-")[0], commands)
                self.assertEqual(stages[0].read_bytes(), b"edited", result)
                self.assertEqual(changes, [], result)
                self.assertEqual(self.client.read_bytes(), b"client")
                self.assertIn(stages[0].name, result.stderr)
                stages[0].unlink()
                self.assertEqual(self.target.read_bytes(), b"original", result)
                self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
                self.assertEqual(self.target.stat().st_mtime, EARLY)
                self.assertEqual(list(self.remote.iterdir()), [self.target])
                self.assertEqual(result.returncode, 1, result)

    def test_interrupted_upload_completion_retains_other_writers(self):
        write(self.client, b"client", MIDDLE)
        for close in (False, True):
            for changed in (True, False):
                with self.subTest(close=close, changed=changed):
                    write(self.target, b"before", EARLY)
                    stores = []

                    class Handler(FTPHandler):
                        waiting = False

                        def ftp_STOR(self, path, mode="w"):
                            stores.append(Path(path))
                            self.waiting = len(stores) == 1
                            return super().ftp_STOR(path, mode)

                        def respond(self, resp, *args, **kwargs):
                            if self.waiting and resp.startswith("226"):
                                self.waiting = False
                                if changed:
                                    stage = stores[0]
                                    replacement = stage.with_name("replacement")
                                    write(replacement, b"edited", stage.stat().st_mtime)
                                    replacement.replace(stage)
                                if close:
                                    return self.close()
                                resp = "426 Transfer aborted."
                            return super().respond(resp, *args, **kwargs)

                    with server(self.remote, Handler) as run:
                        result = run("--verify", "--retries", "1", "upload", self.client, "/")
                    self.assertTrue(stores, result)
                    if changed:
                        self.assertTrue(stores[0].exists(), result)
                        self.assertEqual(stores[0].read_bytes(), b"edited")
                        self.assertEqual(self.target.read_bytes(), b"before")
                        self.assertEqual(len(stores), 1)
                        self.assertEqual(result.returncode, 1, result)
                        stores[0].unlink()
                    else:
                        self.assertEqual(result.returncode, 0, result)
                        self.assertEqual(self.target.read_bytes(), b"client")
                        self.assertEqual(len(stores), 2)
                        self.assertEqual(list(self.remote.iterdir()), [self.target])

    def test_turbo_download_keeps_edits_before_completion_reply(self):
        data = b"a" * (3 * 1024 * 1024)
        write(self.target, data, MIDDLE)
        local = self.local
        for case in ("before", "after", "verify", "abort", "retry", "intact"):
            with self.subTest(case=case):
                write(self.client, b"original", EARLY)
                started, finished, edits = [], [], []

                def edit(stage):
                    with stage.open("r+b") as out:
                        out.write(b"edited")
                    os.utime(stage, (LATE, LATE))
                    edits.append(stage)

                class Handler(FTPHandler):
                    waiting = False

                    def on_connect(self):
                        self._extra_feats = [*self._extra_feats, "PRETR"]

                    def pre_process_command(self, line, cmd, arg):
                        if self.authenticated and cmd == "PRETR":
                            start, length, _ = arg.split(" ", 2)
                            started.append(start)
                            if case == "before" and not edits:
                                edit(next(local.glob(".miftp-*.part")))
                            self.waiting = True
                            return self.push_dtp_data(data[int(start):int(start) + int(length)], cmd="RETR")
                        return super().pre_process_command(line, cmd, arg)

                    def respond(self, message, *args, **kwargs):
                        if self.waiting and message.startswith("226"):
                            self.waiting = False
                            finished.append(True)
                            if len(finished) == 2 and case != "before":
                                if case != "intact":
                                    # The last slice is waiting for its completion
                                    # reply. Save in place on the open descriptor.
                                    stage, = local.glob(".miftp-*.part")
                                    deadline = time.monotonic() + 1
                                    while stage.read_bytes() != data and time.monotonic() < deadline:
                                        time.sleep(0.001)
                                    if stage.read_bytes() == data:
                                        time.sleep(0.01)
                                        edit(stage)
                                if case in ("abort", "retry", "intact"):
                                    message = "426 Transfer aborted."
                        return super().respond(message, *args, **kwargs)

                with server(self.remote, Handler) as run:
                    flags = ["--verify"] if case == "verify" else []
                    if case in ("retry", "intact"):
                        flags.extend(("--retries", "1"))
                    result = run(*flags, "-j", "2", "-s", "2", "-c", "1", "download", "/report", local)
                if case == "intact":
                    self.assertEqual(len(started), 3, result)
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(self.client.read_bytes(), data)
                    self.assertEqual(list(local.iterdir()), [self.client])
                    continue
                self.assertEqual(len(edits), 1, result)
                self.assertLessEqual(len(started), 2, result)
                self.assertEqual(result.returncode, 1, result)
                self.assertTrue(edits[0].exists(), result)
                self.assertEqual(edits[0].read_bytes()[:6], b"edited")
                self.assertEqual(self.client.read_bytes(), b"original")
                self.assertIn(edits[0].name, result.stderr)
                edits[0].unlink()

    def test_turbo_verification_disconnect_keeps_only_edited_downloads(self):
        data = b"a" * (3 * 1024 * 1024)
        write(self.target, data, MIDDLE)
        for checksum in (False, True):
            for preserve, edit in ((True, False), (False, False), (True, True)):
                with self.subTest(checksum=checksum, preserve=preserve, edit=edit):
                    local = self.local / f"{checksum}-{preserve}-{edit}"
                    local.mkdir()
                    ranges, checks = [], []

                    class Handler(ChecksumHandler if checksum else FTPHandler):
                        def on_connect(self):
                            super().on_connect()
                            self._extra_feats = [*self._extra_feats, "PRETR"]

                        def pre_process_command(self, line, cmd, arg):
                            if self.authenticated and cmd == "PRETR":
                                start, length, _ = arg.split(" ", 2)
                                ranges.append(start)
                                return self.push_dtp_data(data[int(start):int(start) + int(length)], cmd="RETR")
                            if self.authenticated and cmd in ("RETR", "XSHA256"):
                                checks.append(cmd)
                                if edit:
                                    stage, = local.glob(".miftp-*.part")
                                    write(stage, b"edited", EARLY)
                                return self.close()
                            return super().pre_process_command(line, cmd, arg)

                    with server(self.remote, Handler) as run:
                        flags = [] if preserve else ["--no-preserve-time"]
                        result = run("--verify", *flags, "-j", "2", "-s", "2", "-c", "1", "download", "/report", local)
                    self.assertEqual(len(ranges), 2, result)
                    self.assertEqual(checks, ["XSHA256" if checksum else "RETR"], result)
                    self.assertEqual(result.returncode, 1, result)
                    if edit:
                        stage, = local.glob(".miftp-*.part")
                        self.assertEqual(stage.read_bytes(), b"edited", result)
                        stage.unlink()
                    self.assertEqual(list(local.iterdir()), [], result)

    def test_turbo_failed_slice_retains_changed_stage(self):
        self.check_failed_slice(2, 1)
        self.check_failed_slice(3, 2)

    def check_failed_slice(self, mib, slices):
        data = b"a" * (mib * 1024 * 1024)
        write(self.client, data, MIDDLE)
        for metadata in (True, False):
            cases = [(0, "changed"), (1, "changed"), (1, "intact")]
            if metadata:
                cases.extend(((0, "identical"), (1, "identical"), (0, "completed")))
            for retries, case in cases:
                # Without a stable identifier, a failed upload beyond the
                # bounded comparison limit must be left for review.
                unconfirmed = not metadata and mib > 2 and case == "intact"
                changed = case != "intact"
                other = data if case == "identical" else b"z" * len(data)
                with self.subTest(mib=mib, metadata=metadata, retries=retries, case=case):
                    write(self.target, b"before", EARLY)
                    stores, finished = [], []

                    class Handler(FTPHandler):
                        waiting = False

                        def ftp_FEAT(self, line):
                            facts = " MLST type*;size*;modify*;unique*;\r\n" if metadata else ""
                            self.respond(f"211-Features\r\n SIZE\r\n ALLOC\r\n PSTOR\r\n{facts}211 End")

                        def pre_process_command(self, line, cmd, arg):
                            if self.authenticated and cmd == "ALLOC":
                                size, path = arg.split(" ", 1)
                                with self.fs.open(self.fs.ftp2fs(path), "wb") as out:
                                    out.truncate(int(size))
                                return self.respond("200 Allocated.")
                            if self.authenticated and cmd == "PSTOR":
                                start, length, path = arg.split(" ", 2)
                                stores.append(Path(self.fs.ftp2fs(path)))
                                self.waiting = True
                                self._restart_position = int(start)
                                return self.ftp_STOR(str(stores[-1]), mode="r+")
                            return super().pre_process_command(line, cmd, arg)

                        def respond(self, resp, *args, **kwargs):
                            if self.waiting and resp.startswith("226"):
                                self.waiting = False
                                finished.append(True)
                                if len(finished) != slices:
                                    return super().respond(resp, *args, **kwargs)
                                if changed:
                                    stage = stores[0]
                                    replacement = stage.with_name("replacement")
                                    write(replacement, other, stage.stat().st_mtime)
                                    replacement.replace(stage)
                                if case != "completed":
                                    resp = "426 Transfer aborted."
                            return super().respond(resp, *args, **kwargs)

                    with server(self.remote, Handler) as run:
                        result = run("--verify", "--retries", str(retries), "-j", "2", "-s", "2", "-c", "1",
                                     "upload", self.client, "/")
                    self.assertTrue(stores, result)
                    if changed or unconfirmed:
                        self.assertTrue(stores[0].exists(), result)
                        self.assertEqual(stores[0].read_bytes(), data if unconfirmed else other)
                        self.assertEqual(self.target.read_bytes(), b"before")
                        self.assertEqual(len(stores), slices)
                        self.assertEqual(result.returncode, 1, result)
                        stores[0].unlink()
                    else:
                        self.assertEqual(result.returncode, 0, result)
                        self.assertEqual(self.target.read_bytes(), data)
                        self.assertEqual(len(stores), slices + 1)
                        self.assertEqual(list(self.remote.iterdir()), [self.target])

    def test_legacy_upload_keeps_file_changed_during_timestamp_update(self):
        write(self.client, b"client", MIDDLE)
        target = self.target

        class Handler(FTPHandler):
            def ftp_FEAT(self, line):
                self.respond("211-Features\r\n MFMT\r\n211 End")

            def ftp_SIZE(self, path):
                self.respond("502 Unsupported.")

            def ftp_MFMT(self, path, timeval):
                write(target, b"concurrent", LATE)
                return super().ftp_MFMT(path, timeval)

        for existing in (False, True):
            with self.subTest(existing=existing):
                if existing:
                    write(target, b"original", EARLY)
                with server(self.remote, Handler) as run:
                    result = run("upload", self.client, "/")
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(target.read_bytes(), b"concurrent")
                self.assertEqual(list(self.remote.iterdir()), [target])

    def test_incomplete_upload_replies_keep_destination(self):
        write(self.client, b"client", MIDDLE)
        for command, code in (("TYPE", 350), ("SIZE", 350), ("MFMT", 150),
                              ("MFMT", 350), ("RNTO", 350)):
            with self.subTest(command=command, code=code):
                self.target.unlink(missing_ok=True)
                # An existing target may use MLST instead of SIZE.
                if command != "SIZE":
                    write(self.target, b"original", EARLY)
                commands = []
                with server(self.remote, incomplete_reply(command, code, commands)) as run:
                    result = run("upload", self.client, "/")
                self.assertIn(command, commands)
                self.assertEqual(result.returncode, 1, result)
                if command != "RNTO":
                    self.assertNotIn("RNTO", commands)
                if command != "SIZE":
                    self.assertEqual(self.target.read_bytes(), b"original")
                    self.assertEqual(self.target.stat().st_mtime, EARLY)
                self.assertEqual(list(self.remote.iterdir()), [] if command == "SIZE" else [self.target])

    def test_incomplete_removal_replies_are_failures(self):
        for command in ("DELE", "RMD"):
            with self.subTest(command=command):
                target = self.remote / command
                if command == "DELE":
                    target.touch()
                else:
                    target.mkdir()
                commands = []
                with server(self.remote, incomplete_reply(command, 350, commands)) as run:
                    result = run("rm", "/" + command)
                self.assertIn(command, commands)
                self.assertTrue(target.exists())
                self.assertEqual(result.returncode, 1, result)

    def test_turbo_missing_target_does_not_reread_siblings(self):
        write(self.client, b"client", MIDDLE)
        target = self.target
        commands = []

        class Handler(FTPHandler):
            def on_connect(self):
                self._extra_feats = [*self._extra_feats, "TURBO"]

            def process_command(self, cmd, *args, **kwargs):
                commands.append(cmd)
                return super().process_command(cmd, *args, **kwargs)

            def ftp_MLST(self, path):
                if Path(path) == target and not target.exists():
                    # ftpsrv prints strerror(ENOENT) without a final period.
                    self.respond("550 No such file or directory")
                    return
                return super().ftp_MLST(path)

        for options in ([], ["--newer"]):
            with self.subTest(options=options), server(self.remote, Handler) as run:
                target.unlink(missing_ok=True)
                commands.clear()
                result = run(*options, "upload", self.client, "/")
                self.assertEqual(result.returncode, 0, result)
                self.assertEqual(target.read_bytes(), b"client")
                after_store = commands[commands.index("STOR") + 1:]
                self.assertIn("MLST", after_store)
                self.assertNotIn("MLSD", after_store)
                self.assertNotIn("LIST", after_store)

    def check_touch(self, *, mlst):
        write(self.client, b"client", MIDDLE)
        write(self.target, b"server", EARLY)
        target = self.target
        touched = []

        class Handler(FTPHandler):
            def ftp_MDTM(self, path):
                self.respond("502 Not supported.")

            def ftp_MLST(self, path):
                if not mlst:
                    self.respond("502 Unsupported command.")
                    return
                return super().ftp_MLST(path)

            def ftp_STOR(self, path, mode="w"):
                touched.append(path)
                os.utime(target, (LATE, LATE))
                return super().ftp_STOR(path, mode)

        with server(self.remote, Handler) as run:
            result = run("--newer", "upload", self.client, "/")
        self.assertTrue(touched, result)
        self.assertEqual(target.read_bytes(), b"server", result)
        self.assertEqual(target.stat().st_mtime, LATE)
        self.assertEqual(list(self.remote.iterdir()), [target])
        self.assertEqual(result.returncode, 1, result)


    def test_late_conflict_checks_only_the_next_upload_name(self):
        # The first file gets a real conflict. That makes its worker
        # recheck the next name before opening another upload.
        for change in ("sibling", "target", "malformed"):
            with self.subTest(change=change):
                source = self.local / change
                source.mkdir()
                for name in ("a", "b"):
                    write(source / name, b"new", MIDDLE)
                folder = self.remote / change
                peer = folder / "in-progress"
                first = []
                second = []
                checked = []

                class Handler(FTPHandler):
                    def ftp_MLST(self, path):
                        target = Path(path)
                        if target.name in ("a", "b"):
                            if not first:
                                first.append(target)
                                write(target, b"appeared", LATE)
                                write(peer, b"copy", EARLY)
                            elif target != first[0] and not second:
                                second.append(target)
                                return self.respond("550 Cannot determine file status.")
                        return super().ftp_MLST(path)

                    def ftp_LIST(self, path):
                        if second and not checked and Path(path) == folder:
                            checked.append(path)
                            if change == "malformed":
                                return self.push_dtp_data(b"invalid listing\r\n", cmd="LIST")
                            if change == "target":
                                write(second[0], b"other", LATE)
                            else:
                                peer.rename(folder / "finished")
                        return super().ftp_LIST(path)

                with server(self.remote, Handler) as run:
                    result = run("-j", "1", "--fixed-workers", "--no-turbo", "upload", source, "/")
                self.assertEqual(result.returncode, 1, result)
                self.assertTrue(checked, result)
                self.assertEqual(first[0].read_bytes(), b"appeared")
                if change == "sibling":
                    self.assertEqual((folder / "finished").read_bytes(), b"copy")
                    self.assertIn("ok=1/2", result.stdout)
                    self.assertEqual(second[0].read_bytes(), b"new", result)
                elif change == "target":
                    self.assertEqual(second[0].read_bytes(), b"other", result)
                else:
                    self.assertFalse(second[0].exists(), result)

    def test_publication_checks_agreement_for_both_names_during_other_writes(self):
        target = self.target
        sibling = self.remote / "other"
        write(self.client, b"client", MIDDLE)
        for changed in ("sibling", "stage", "target"):
            with self.subTest(changed=changed):
                write(target, b"original", EARLY)
                write(sibling, b"other", EARLY)
                staged = []
                touched = []

                class Handler(FTPHandler):
                    def ftp_FEAT(self, line):
                        self.respond("211-Features\r\n MLSD\r\n211 End")

                    def ftp_SIZE(self, path):
                        self.respond("502 SIZE unavailable.")

                    def on_file_received(self, path):
                        staged.append(Path(path))

                    def ftp_LIST(self, path):
                        if staged and not touched:
                            current = {"sibling": sibling, "stage": staged[0], "target": target}[changed]
                            write(current, b"concurrent", LATE)
                            touched.append(current)
                        return super().ftp_LIST(path)

                with server(self.remote, Handler) as run:
                    result = run("upload", self.client, "/")
                self.assertTrue(touched, result)
                self.assertEqual(result.returncode, int(changed != "sibling"), result)
                expected = {"sibling": b"client", "stage": b"original", "target": b"concurrent"}
                self.assertEqual(target.read_bytes(), expected[changed], result)
                if changed == "stage":
                    self.assertIn(staged[0].name, result.stderr)
                    self.assertEqual(staged[0].read_bytes(), b"concurrent")
                    staged[0].unlink()
                else:
                    self.assertFalse(staged[0].exists())

    def test_verified_replacement_checks_stage_in_fallback_destination_listing(self):
        target = self.target
        write(self.client, b"client", MIDDLE)
        for case in ("clean", "replace", "new", "mode", "short", "target", "time", "legacy", "list", "fallback"):
            with self.subTest(case=case):
                write(target, b"original", EARLY)
                target.chmod(0o600)
                if case == "new":
                    target.unlink()
                stages, reads, probes, lists = [], [], [], []

                class Handler(FTPHandler):
                    def ftp_FEAT(self, line):
                        if case == "legacy":
                            return self.respond("211-Features\r\n MLST type*;size*;modify*;unique*;\r\n211 End")
                        if case == "list":
                            return self.respond("211 End")
                        return super().ftp_FEAT(line)

                    def on_file_received(self, path):
                        stages.append(Path(path))
                        Path(path).chmod(0o644)

                    def ftp_RETR(self, path):
                        reads.append(Path(path))
                        return super().ftp_RETR(path)

                    def ftp_MLST(self, path):
                        if stages and not probes and Path(path) == target:
                            probes.append(path)
                            stage = stages[0]
                            if case in ("replace", "new"):
                                copy = stage.with_name("replacement")
                                write(copy, b"edited", stage.stat().st_mtime)
                                copy.chmod(stage.stat().st_mode & 0o777)
                                copy.replace(stage)
                            elif case == "mode":
                                stage.chmod(0o644)
                            elif case == "short":
                                stage.write_bytes(b"cli")
                            elif case == "time":
                                write(stage, b"edited", LATE)
                            elif case == "target":
                                target.write_bytes(b"other")
                            return self.respond("550 Permission denied.")
                        return super().ftp_MLST(path)

                    def ftp_MLSD(self, path):
                        if case == "fallback" and probes:
                            return self.respond("502 MLSD unavailable.")
                        return super().ftp_MLSD(path)

                    def ftp_LIST(self, path):
                        if len(reads) >= 3 or probes:
                            lists.append(path)
                        return super().ftp_LIST(path)

                with server(self.remote, Handler) as run:
                    result = run("--verify-existing", "upload", self.client, "/")
                self.assertEqual(len(stages), 1, result)
                self.assertTrue(lists, result)
                self.assertEqual(bool(probes), case not in ("legacy", "list"), result)
                ok = case in ("clean", "legacy", "list", "fallback")
                self.assertEqual(result.returncode, int(not ok), result)
                expected = b"client" if ok else b"other" if case == "target" else b"original"
                if case == "new":
                    self.assertFalse(target.exists(), result)
                else:
                    self.assertEqual(target.read_bytes(), expected, result)
                if ok:
                    self.assertEqual(len(lists), 1, result)
                    self.assertEqual(reads, [target, stages[0], target, stages[0], target], result)
                    self.assertEqual(target.stat().st_mode & 0o777, 0o600)
                elif case != "target":
                    self.assertTrue(stages[0].exists(), result)
                    stages[0].unlink()

    def test_verified_pair_requires_missing_stage_facts_before_publication(self):
        write(self.client, b"client", MIDDLE)
        target = self.target
        for case in ("clean", "new", "same-bytes", "modified", "omit-id", "lost", "checksum"):
            with self.subTest(case=case):
                write(target, b"original", EARLY)
                target.chmod(0o600)
                if case == "new":
                    target.unlink()
                stages, probes, commands = [], [], []

                class Handler(ChecksumHandler if case == "checksum" else FTPHandler):
                    def process_command(self, cmd, *args, **kwargs):
                        commands.append(cmd)
                        return super().process_command(cmd, *args, **kwargs)

                    def on_file_received(self, path):
                        stages.append(Path(path))

                    def ftp_MLST(self, path):
                        if stages and not probes and Path(path) == target:
                            probes.append(path)
                            stage = stages[0]
                            if case == "modified":
                                write(stage, b"edited", LATE)
                            elif case not in ("clean", "lost"):
                                copy = stage.with_name("replacement")
                                write(copy, b"client" if case == "same-bytes" else b"edited", stage.stat().st_mtime)
                                copy.chmod(stage.stat().st_mode & 0o777)
                                copy.replace(stage)
                            return self.respond("550 Permission denied.")
                        if probes and case == "lost" and Path(path) == stages[0] and len(probes) == 1:
                            probes.append(path)
                            return self.respond("550 Permission denied.")
                        return super().ftp_MLST(path)

                    def ftp_MLSD(self, path):
                        if not probes:
                            return super().ftp_MLSD(path)
                        if case != "omit-id":
                            return self.respond("502 MLSD unavailable.")
                        facts = self._current_facts
                        self._current_facts = [f for f in facts if f != "unique"]
                        result = super().ftp_MLSD(path)
                        self._current_facts = facts
                        return result

                with server(self.remote, Handler) as run:
                    result = run("--verify-existing", "--retries", "1", "upload", self.client, "/")
                self.assertTrue(probes, result)
                self.assertEqual(len(stages), 1, result)
                self.assertNotIn("DELE", commands)
                if case == "clean":
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(target.read_bytes(), b"client")
                    self.assertEqual(commands.count("RETR"), 5, commands)
                    continue
                self.assertEqual(result.returncode, 1, (result, commands))
                self.assertNotIn("RNTO", commands)
                if case == "checksum":
                    self.assertEqual(commands.count("XSHA256"), 5, commands)
                    self.assertNotIn("RETR", commands)
                if case == "new":
                    self.assertFalse(target.exists())
                else:
                    self.assertEqual(target.read_bytes(), b"original")
                self.assertIn(stages[0].name, result.stderr)
                self.assertEqual(stages[0].read_bytes(), b"client" if case in ("same-bytes", "lost") else b"edited")
                stages[0].unlink()

    def test_incomplete_mlst_uses_one_live_pair_for_replacement(self):
        write(self.client, b"client", MIDDLE)
        target = self.target
        for case in ("no-size", "denied", "changed", "short", "link", "missing"):
            with self.subTest(case=case):
                write(target, b"original", EARLY)
                target.chmod(0o644)
                commands = []

                class Handler(FTPHandler):
                    def ftp_FEAT(self, line):
                        self.respond("211-Features\r\n MLST type*;size*;modify*;unique*;\r\n MFMT\r\n211 End")

                    def process_command(self, cmd, *args, **kwargs):
                        commands.append(cmd)
                        return super().process_command(cmd, *args, **kwargs)

                    def on_file_received(self, path):
                        Path(path).chmod(0o644)

                    def ftp_MLST(self, path):
                        if not path.endswith(".part"):
                            return super().ftp_MLST(path)
                        if case == "denied":
                            return self.respond("550 Permission denied.")
                        if case == "missing":
                            return self.respond("550 No such file or directory.")
                        if case == "changed":
                            write(target, b"edited", LATE)
                        facts = {"short": "type=file;size=1;", "link": "type=slink;"}.get(case, "type=file;")
                        self.respond(f"250-Listing\r\n {facts} {self.fs.fs2ftp(path)}\r\n250 End")

                with server(self.remote, Handler) as run:
                    result = run("upload", self.client, "/")
                ok = case in ("no-size", "denied")
                self.assertEqual(result.returncode, int(not ok), result)
                self.assertEqual(target.read_bytes(), b"client" if ok else b"edited" if case == "changed" else b"original")
                after = commands[commands.index("STOR") + 1:]
                self.assertEqual(after.count("RNTO"), int(ok), after)
                self.assertIn("MLST", after)
                if ok:
                    self.assertEqual(after.count("MLSD"), 1, after)
                    self.assertEqual(after.count("LIST"), 1, after)
                    self.assertEqual(target.stat().st_mode & 0o777, 0o644)
                    self.assertEqual(target.stat().st_mtime, MIDDLE)
                for path in self.remote.glob("*.part"):
                    path.unlink()

    def test_listed_upload_keeps_stage_evidence_across_fallback_and_chmod(self):
        write(self.client, b"client", MIDDLE)
        for case in ("partial", "complete", "modified", "same-bytes", "same-mode", "chmod",
                     "denied", "size", "omitted-swap", "lost", "omitted"):
            chmod = case in ("chmod", "denied", "size")
            with self.subTest(case=case):
                write(self.target, b"original", EARLY)
                self.target.chmod(0o644 if case == "same-mode" else 0o600)
                changes = []
                commands, probes = [], []

                def replace(stage):
                    changes.append(stage)
                    if case == "modified":
                        write(stage, b"edited", LATE)
                    else:
                        copy = stage.with_name("replacement")
                        write(copy, b"client" if case == "same-bytes" else b"edited", stage.stat().st_mtime)
                        copy.chmod(stage.stat().st_mode & 0o777)
                        copy.replace(stage)

                class Handler(FTPHandler):
                    def ftp_FEAT(self, line):
                        if case == "size":
                            return self.respond("211-Features\r\n SIZE\r\n MLST type*;size*;modify*;unique*;\r\n211 End")
                        self.respond("211-Features\r\n MLST type*;size*;modify*;unique*;\r\n MFMT\r\n211 End")

                    def process_command(self, cmd, *args, **kwargs):
                        commands.append(cmd)
                        return super().process_command(cmd, *args, **kwargs)

                    def on_file_received(self, path):
                        Path(path).chmod(0o644)

                    def ftp_MLST(self, path):
                        if not path.endswith(".part"):
                            return super().ftp_MLST(path)
                        probes.append(path)
                        if len(probes) > 1:
                            if case == "lost":
                                return self.respond("550 Permission denied.")
                            return super().ftp_MLST(path)
                        if case == "denied":
                            return self.respond("550 Permission denied.")
                        facts = self._current_facts
                        if case != "complete":
                            self._current_facts = [f for f in facts if f != "size"]
                        result = super().ftp_MLST(path)
                        self._current_facts = facts
                        if not chmod and case not in ("omitted", "lost"):
                            replace(Path(path))
                        return result

                    def ftp_MLSD(self, path):
                        if case not in ("omitted", "omitted-swap", "lost"):
                            return super().ftp_MLSD(path)
                        facts = self._current_facts
                        self._current_facts = [f for f in facts if f != "unique"]
                        result = super().ftp_MLSD(path)
                        self._current_facts = facts
                        return result

                    def ftp_SITE_CHMOD(self, path, mode):
                        if chmod and not changes:
                            replace(Path(path))
                        return super().ftp_SITE_CHMOD(path, mode)

                with server(self.remote, Handler) as run:
                    result = run("--retries", "1", "upload", self.client, "/")
                if case == "omitted":
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(self.target.read_bytes(), b"client")
                    self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
                    continue
                self.assertEqual(len(changes), int(case != "lost"), result)
                self.assertEqual(result.returncode, 1, (result, commands))
                self.assertEqual(self.target.read_bytes(), b"original")
                self.assertEqual(self.target.stat().st_mode & 0o777, 0o644 if case == "same-mode" else 0o600)
                self.assertEqual(commands.count("STOR"), 1, commands)
                self.assertNotIn("RNTO", commands)
                self.assertNotIn("DELE", commands)
                if case == "lost":
                    changes.append(Path(probes[0]))
                if not chmod:
                    self.assertNotIn("SITE CHMOD", commands)
                    self.assertEqual(changes[0].stat().st_mode & 0o777, 0o644)
                self.assertEqual(changes[0].read_bytes(), b"client" if case in ("same-bytes", "lost") else b"edited")
                self.assertIn(changes[0].name, result.stderr)
                changes[0].unlink()

    def test_disallowed_publication_listing_cleans_only_the_identified_upload(self):
        write(self.client, b"client", MIDDLE)
        self.client.chmod(0o600)
        target = self.target
        for profile in ("listed", "direct", "verified"):
            disputes = {"absent": "", "short": "type=file;size=1;", "directory": "type=dir;",
                        "different-id": "type=file;unique=other;", "different-time": "type=file;modify=20250101000000;",
                        "after-chmod": "type=file;unix.mode=0644;"}
            for case in ("mlsd", "list", "no-id", "replaced", "edited", "missing", *disputes):
                with self.subTest(profile=profile, case=case):
                    write(target, b"original", EARLY)
                    target.chmod(0o600)
                    stages, refusals, commands = [], [], []

                    class Handler(FTPHandler):
                        def ftp_FEAT(self, line):
                            if profile != "listed":
                                return super().ftp_FEAT(line)
                            self.respond("211-Features\r\n MLST type*;size*;modify*;unique*;\r\n MFMT\r\n211 End")

                        def process_command(self, cmd, *args, **kwargs):
                            commands.append(cmd)
                            return super().process_command(cmd, *args, **kwargs)

                        def on_file_received(self, path):
                            stages.append(Path(path))
                            stages[-1].chmod(0o644)

                        def ftp_MLST(self, path):
                            if stages and Path(path) == target:
                                return self.respond("550 Permission denied.")
                            if stages and (case == "no-id" or case == "missing" and refusals):
                                self._current_facts = [f for f in self._current_facts if f != "unique"]
                            return super().ftp_MLST(path)

                        def ftp_MLSD(self, path):
                            if not stages or case == "list" or case == "after-chmod" and "SITE CHMOD" not in commands:
                                return super().ftp_MLSD(path)
                            if case in disputes:
                                rows = f"type=file;size=8; {target.name}\r\n"
                                if disputes[case]:
                                    rows += f"{disputes[case]} {stages[-1].name}\r\n"
                                return self.push_dtp_data(rows.encode(), cmd="MLSD")
                            if not refusals and case in ("replaced", "edited"):
                                stage = stages[0]
                                copy = stage if case == "edited" else stage.with_name("replacement")
                                write(copy, b"edited" if case == "edited" else b"client", stage.stat().st_mtime)
                                copy.chmod(stage.stat().st_mode & 0o777)
                                if copy != stage:
                                    copy.replace(stage)
                            refusals.append(path)
                            return self.respond("550 Permission denied.")

                        def ftp_LIST(self, path):
                            if (not stages or (case != "list" and case not in disputes)
                                    or case == "after-chmod" and "SITE CHMOD" not in commands):
                                return super().ftp_LIST(path)
                            refusals.append(path)
                            return self.respond("550 Permission denied.")

                    keep = case not in ("mlsd", "list")
                    with server(self.remote, Handler) as run:
                        flags = ["--verify-existing"] if profile == "verified" else []
                        result = run(*flags, "--retries", "1" if keep else "0", "upload", self.client, "/")
                    self.assertEqual(result.returncode, 1, result)
                    self.assertEqual(target.read_bytes(), b"original", result)
                    self.assertEqual(target.stat().st_mode & 0o777, 0o600)
                    self.assertTrue(refusals, result)
                    self.assertNotIn("RNTO", commands)
                    self.assertEqual(len(stages), 1, result)
                    self.assertEqual(commands.count("DELE"), int(not keep), commands)
                    self.assertEqual(stages[0].exists(), keep, result)
                    if keep:
                        self.assertEqual(stages[0].read_bytes(), b"edited" if case == "edited" else b"client")
                        self.assertIn(stages[0].name, result.stderr)
                        stages[0].unlink()

    def test_new_upload_retries_after_denied_publication_listing(self):
        write(self.client, b"client", MIDDLE)
        target = self.target
        for profile in ("chmod", "mlst"):
            self.client.chmod(0o600 if profile == "chmod" else 0o644)
            for case in ("mlsd", "list", "changed"):
                with self.subTest(profile=profile, case=case):
                    stages, commands, refused = [], [], []

                    class Handler(FTPHandler):
                        def ftp_FEAT(self, line):
                            if profile == "chmod":
                                return super().ftp_FEAT(line)
                            self.respond("211-Features\r\n MLST type*;size*;modify*;unique*;\r\n MFMT\r\n211 End")

                        def process_command(self, cmd, *args, **kwargs):
                            commands.append(cmd)
                            if stages and cmd == "MLST" and Path(args[0]) == target:
                                return self.respond("550 Permission denied.")
                            if stages and not refused and cmd == ("MLSD" if case == "mlsd" else "LIST"):
                                if case == "changed":
                                    write(stages[0], b"edited", MIDDLE)
                                refused.append(cmd)
                                return self.respond("550 Permission denied.")
                            return super().process_command(cmd, *args, **kwargs)

                        def on_file_received(self, path):
                            stages.append(Path(path))
                            stages[-1].chmod(0o644)

                    with server(self.remote, Handler) as run:
                        result = run("--retries", "1", "upload", self.client, "/")
                    retry = case != "changed"
                    self.assertTrue(refused, result)
                    self.assertEqual(result.returncode, int(not retry), (result, commands))
                    self.assertEqual(len(stages), 1 + int(retry), commands)
                    self.assertEqual(commands.count("SITE CHMOD"), len(stages) if profile == "chmod" else 0)
                    self.assertEqual(commands.count("DELE"), int(retry), commands)
                    self.assertEqual(commands.count("RNTO"), int(retry), commands)
                    if retry:
                        self.assertEqual(list(self.remote.iterdir()), [target])
                        self.assertEqual(target.read_bytes(), b"client")
                        self.assertEqual(target.stat().st_mode & 0o777, self.client.stat().st_mode & 0o777)
                        target.unlink()
                    else:
                        self.assertFalse(target.exists())
                        self.assertEqual(stages[0].read_bytes(), b"edited")
                        self.assertIn(stages[0].name, result.stderr)
                        stages[0].unlink()

    def test_legacy_list_replacement_preserves_modes(self):
        write(self.client, b"client", MIDDLE)
        target = self.target
        for profile in ("list", "size", "mlst"):
            for case in ("private", "executable", "ignored", "changed", "verified"):
                with self.subTest(profile=profile, case=case):
                    write(target, b"server", EARLY)
                    initial = {"executable": 0o755, "changed": 0o644}.get(case, 0o600)
                    target.chmod(initial)
                    commands, changes = [], []

                    class Handler(record_stage_changes(changes)):
                        def ftp_FEAT(self, line):
                            extra = {"list": "", "size": " SIZE\r\n",
                                     "mlst": " MLST type*;size*;modify*;\r\n"}[profile]
                            self.respond(f"211-Features\r\n{extra}211 End")

                        def ftp_SIZE(self, path):
                            if profile == "size":
                                return super().ftp_SIZE(path)
                            self.respond("502 SIZE unsupported.")

                        def on_file_received(self, path):
                            Path(path).chmod(0o644)
                            if case == "changed":
                                target.chmod(0o600)

                        def ftp_SITE_CHMOD(self, path, mode):
                            commands.append(Path(path))
                            if case == "ignored":
                                return self.respond("200 Command acknowledged.")
                            if case == "verified":
                                # Exercise the readback even when Modify is unchanged.
                                write(Path(path), b"edited", Path(path).stat().st_mtime)
                            return super().ftp_SITE_CHMOD(path, mode)

                    with server(self.remote, Handler) as run:
                        flags = ["--verify"] if case == "verified" else []
                        result = run(*flags, "upload", self.client, "/")
                    ok = case in ("private", "executable")
                    self.assertEqual(self.target.stat().st_mode & 0o777, 0o600 if case == "changed" else initial, result)
                    self.assertEqual(target.read_bytes(), b"client" if ok else b"server", result)
                    self.assertEqual(result.returncode, int(not ok), result)
                    self.assertNotIn(target, commands)
                    if case == "verified":
                        self.assertEqual(changes, [], result)
                        self.assertEqual(self.client.read_bytes(), b"client")
                        self.assertIn(commands[0].name, result.stderr)
                        self.assertEqual(commands[0].read_bytes(), b"edited", result)
                        commands[0].unlink()
                    self.assertEqual(list(self.remote.iterdir()), [target])

    def test_interrupted_upload_cleanup_with_limited_metadata(self):
        # Exercise the same error handling for sequential STOR and parallel
        # PSTOR. Only a complete, repeatable observation permits cleanup.
        data = b"a" * (3 * 1024 * 1024)
        write(self.client, data, MIDDLE)
        for turbo in (False, True):
            for change in ("short", "swapped", "corrupt", "timed"):
                with self.subTest(turbo=turbo, change=change):
                    reads, ranges, changes = [], [], []

                    class Handler(record_stage_changes(changes)):
                        def ftp_FEAT(self, line):
                            extra = " ALLOC\r\n PSTOR\r\n" if turbo else ""
                            facts = " MLST type*;size*;modify*;unique*;\r\n" if change == "timed" else ""
                            self.respond(f"211-Features\r\n SIZE\r\n{facts}{extra}211 End")

                        def pre_process_command(self, line, cmd, arg):
                            if self.authenticated and cmd == "ALLOC":
                                size, path = arg.split(" ", 1)
                                with self.fs.open(self.fs.ftp2fs(path), "wb") as out:
                                    out.truncate(int(size))
                                return self.respond("200 Allocated.")
                            if self.authenticated and cmd == "PSTOR":
                                start, length, path = arg.split(" ", 2)
                                ranges.append((int(start), int(length)))
                                self._restart_position = int(start)
                                return self.ftp_STOR(self.fs.ftp2fs(path), mode="r+")
                            return super().pre_process_command(line, cmd, arg)

                        def ftp_RETR(self, path):
                            stage = Path(path)
                            reads.append(stage)
                            if len(reads) == 1:
                                if change == "corrupt":
                                    stage.write_bytes(b"x" * len(data))
                                else:
                                    write(stage, b"z" * len(data), LATE)
                                    if change == "timed":
                                        return self.respond("451 Retry later.")
                                    old = b"x" * (5 if change == "short" else len(data))
                                    return self.push_dtp_data(old, isproducer=False, cmd="RETR")
                            return super().ftp_RETR(path)

                    with server(self.remote, Handler) as run:
                        result = run("--verify", "-j", "2", "-s", "2", "-c", "1", "upload", self.client, "/")
                    self.assertEqual(len(ranges), 2 if turbo else 0, result)
                    self.assertTrue(reads, result)
                    self.assertEqual(result.returncode, 1, result)
                    self.assertFalse(self.target.exists())
                    # Even a repeatable mismatching read can belong to
                    # another writer. Neither STOR nor PSTOR owns it.
                    self.assertEqual(changes, [], result)
                    self.assertEqual(self.client.read_bytes(), data)
                    self.assertIn("Left unchanged", result.stderr)
                    self.assertIn(reads[0].name, result.stderr)
                    self.assertTrue(reads[0].exists(), result)
                    expected = b"x" if change == "corrupt" else b"z"
                    self.assertEqual(reads[0].read_bytes(), expected * len(data))
                    reads[0].unlink()

    def test_new_upload_restricts_only_known_wider_creation_modes(self):
        write(self.client, b"private", MIDDLE)
        for profile in ("direct", "list", "listed", "incomplete", "missing", "no-list", "unsupported",
                        "ignored", "stricter", "generic", "incomplete-lost", "mlsd-mode", "stat-mode"):
            for verify in (False, True):
                with self.subTest(profile=profile, verify=verify):
                    self.target.unlink(missing_ok=True)
                    self.client.chmod(0o644 if profile == "generic" else 0o600)
                    created = 0o400 if profile == "stricter" else 0o644
                    commands, stages = [], []

                    class Handler(FTPHandler):
                        def ftp_FEAT(self, line):
                            if profile in ("direct", "incomplete", "incomplete-lost"):
                                return super().ftp_FEAT(line)
                            if profile == "list":
                                return self.respond("211 End")
                            self.respond("211-Features\r\n SIZE\r\n MLST type*;size*;modify*;unique*;\r\n211 End")

                        def process_command(self, cmd, *args, **kwargs):
                            commands.append(cmd)
                            return super().process_command(cmd, *args, **kwargs)

                        def on_file_received(self, path):
                            stages.append(Path(path))
                            stages[-1].chmod(created)

                        def ftp_MLST(self, path):
                            saved = self._current_facts
                            if profile == "stat-mode":
                                self._current_facts = [*saved, "unix.mode"]
                            if profile.startswith("incomplete"):
                                self._current_facts = [f for f in saved if f != "unix.mode"]
                            try:
                                return super().ftp_MLST(path)
                            finally:
                                self._current_facts = saved

                        def ftp_MLSD(self, path):
                            if profile in ("no-list", "stat-mode"):
                                return self.respond("502 Not implemented.")
                            saved = self._current_facts
                            if profile == "mlsd-mode":
                                self._current_facts = [*saved, "unix.mode"]
                            if profile.startswith("incomplete"):
                                self._current_facts = [f for f in saved if f != "unix.mode"]
                            try:
                                return super().ftp_MLSD(path)
                            finally:
                                self._current_facts = saved

                        def ftp_LIST(self, path):
                            if (profile in ("missing", "no-list", "stat-mode", "mlsd-mode") or
                                    profile == "incomplete-lost" and "SITE CHMOD" in commands):
                                return self.respond("502 Not implemented.")
                            return super().ftp_LIST(path)

                        def ftp_SITE_CHMOD(self, path, mode):
                            if profile == "unsupported":
                                return self.respond("502 Not implemented.")
                            if profile == "ignored":
                                return self.respond("200 OK.")
                            return super().ftp_SITE_CHMOD(path, mode)

                    flags = ["--verify"] if verify else []
                    with server(self.remote, Handler) as run:
                        result = run(*flags, "upload", self.client, "/")
                    after = commands[commands.index("STOR")+1:]
                    reject = profile in ("ignored", "unsupported", "incomplete-lost")
                    change = profile not in ("missing", "no-list", "stricter", "generic")
                    self.assertEqual(result.returncode, int(reject), (result, after))
                    self.assertEqual(after.count("SITE CHMOD"), int(change), after)
                    self.assertEqual(after.count("RNTO"), int(not reject), after)
                    if profile in ("direct", "generic"):
                        self.assertNotIn("LIST", after)
                        self.assertNotIn("MLSD", after)
                    if reject:
                        self.assertFalse(self.target.exists(), result)
                        self.assertIn("permissions", result.stderr)
                    else:
                        self.assertEqual(self.target.read_bytes(), b"private")
                        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600 if change else created)
                        self.target.unlink()
                    for stage in stages:
                        if stage.exists():
                            self.assertIn(stage.name, result.stderr)
                            stage.unlink()

    def test_new_private_upload_rechecks_equivalent_stage_views(self):
        write(self.client, b"client", MIDDLE)
        self.client.chmod(0o600)
        for missing in ("unix.mode", "size"):
            for partial_before in (True, False):
                for change in ("none", "mode", "identity"):
                    with self.subTest(missing=missing, partial_before=partial_before, change=change):
                        self.target.unlink(missing_ok=True)
                        reads = []

                        class Handler(FTPHandler):
                            def on_file_received(self, path):
                                Path(path).chmod(0o644)

                            def ftp_MLST(self, path):
                                saved = self._current_facts
                                if partial_before != bool(reads):
                                    self._current_facts = [f for f in saved if f != missing]
                                try:
                                    return super().ftp_MLST(path)
                                finally:
                                    self._current_facts = saved

                            def ftp_MLSD(self, path):
                                # Only LIST supplies a symbolic mode.
                                saved = self._current_facts
                                self._current_facts = [f for f in saved if f != "unix.mode"]
                                try:
                                    return super().ftp_MLSD(path)
                                finally:
                                    self._current_facts = saved

                            def ftp_RETR(self, path):
                                stage = Path(path)
                                reads.append(stage)
                                data = stage.read_bytes()
                                if change == "mode":
                                    stage.chmod(0o644)
                                elif change == "identity":
                                    copy = stage.with_name("replacement")
                                    write(copy, b"edited", stage.stat().st_mtime)
                                    copy.chmod(0o600)
                                    copy.replace(stage)
                                return self.push_dtp_data(data, cmd="RETR")

                        with server(self.remote, Handler) as run:
                            result = run("--verify", "--retries", "1", "upload", self.client, "/")
                        self.assertEqual(len(reads), 1, result)
                        self.assertEqual(result.returncode, int(change != "none"), result)
                        if change == "none":
                            self.assertEqual(self.target.read_bytes(), b"client")
                            self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
                        else:
                            self.assertFalse(self.target.exists())
                            self.assertIn(reads[0].name, result.stderr)
                            self.assertEqual(reads[0].read_bytes(), b"edited" if change == "identity" else b"client")
                            reads[0].unlink()

    def test_new_private_upload_keeps_permissions_across_partial_facts(self):
        write(self.client, b"client", MIDDLE)
        self.client.chmod(0o600)
        for profile in ("list", "no-mlsd", "no-size", "mlsd-no-size", "advertised"):
            for verify in (False, True):
                with self.subTest(profile=profile, verify=verify):
                    self.target.unlink(missing_ok=True)
                    commands = []

                    class Handler(FTPHandler):
                        def ftp_FEAT(self, line):
                            if profile == "list":
                                return self.respond("211 End")
                            if profile == "mlsd-no-size":
                                return self.respond("211-Features\r\n MLST type*;size*;modify*;unique*;\r\n211 End")
                            if profile == "no-size":
                                return self.respond("211-Features\r\n SIZE\r\n MLST type*;size*;modify*;unique*;\r\n211 End")
                            return super().ftp_FEAT(line)

                        def process_command(self, cmd, *args, **kwargs):
                            commands.append(cmd)
                            return super().process_command(cmd, *args, **kwargs)

                        def on_file_received(self, path):
                            Path(path).chmod(0o644)

                        def ftp_MLST(self, path):
                            saved = self._current_facts
                            self._current_facts = [f for f in saved if f != "unix.mode"]
                            if profile == "no-size":
                                self._current_facts = [f for f in self._current_facts if f != "size"] + ["unix.mode"]
                            try:
                                return super().ftp_MLST(path)
                            finally:
                                self._current_facts = saved

                        def ftp_MLSD(self, path):
                            if profile == "no-mlsd":
                                return self.respond("502 Not implemented.")
                            if profile not in ("mlsd-no-size", "advertised"):
                                return super().ftp_MLSD(path)
                            saved = self._current_facts
                            self._current_facts = [f for f in saved if f not in ("unix.mode", "size")] + ["unix.mode"]
                            try:
                                return super().ftp_MLSD(path)
                            finally:
                                self._current_facts = saved

                        def ftp_SIZE(self, path):
                            if profile in ("mlsd-no-size", "advertised"):
                                return self.respond("502 Not implemented.")
                            return super().ftp_SIZE(path)

                        def ftp_LIST(self, path):
                            if profile in ("no-size", "mlsd-no-size", "advertised"):
                                return self.respond("502 Not implemented.")
                            return super().ftp_LIST(path)

                    flags = ["--verify"] if verify else []
                    with server(self.remote, Handler) as run:
                        result = run(*flags, "upload", self.client, "/")
                    after = commands[commands.index("STOR") + 1:]
                    self.assertEqual(result.returncode, 0, (result, after))
                    self.assertEqual(after.count("SITE CHMOD"), 1, after)
                    self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
                    self.assertEqual(self.target.read_bytes(), b"client")
                    if profile == "list":
                        self.assertEqual(after.count("LIST"), 2 + int(verify), after)

    def test_new_private_upload_checks_deferred_list_permissions(self):
        write(self.client, b"client", MIDDLE)
        self.client.chmod(0o600)
        for created in (0o600, 0o644):
            for verify in (False, True):
                with self.subTest(created=created, verify=verify):
                    self.target.unlink(missing_ok=True)
                    stages, lists = [], []

                    class Handler(FTPHandler):
                        def ftp_FEAT(self, line):
                            self.respond("211 End")

                        def ftp_SIZE(self, path):
                            self.respond("502 Not implemented.")

                        def on_file_received(self, path):
                            stages.append(Path(path))
                            stages[-1].chmod(created)

                        def ftp_LIST(self, path):
                            if stages:
                                lists.append(path)
                                if len(lists) == 1:
                                    return self.respond("550 Permission denied.")
                            return super().ftp_LIST(path)

                    flags = ["--verify"] if verify else []
                    with server(self.remote, Handler) as run:
                        result = run(*flags, "--retries", "1", "upload", self.client, "/")
                    self.assertEqual(len(stages), 1, result)
                    self.assertEqual(len(lists), 2, result)
                    self.assertEqual(result.returncode, int(created != 0o600), result)
                    if created == 0o600:
                        self.assertEqual(self.target.read_bytes(), b"client")
                        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
                    else:
                        self.assertFalse(self.target.exists())
                        self.assertIn(stages[0].name, result.stderr)
                        self.assertEqual(stages[0].read_bytes(), b"client")
                        stages[0].unlink()

    def test_new_private_upload_checks_first_mode_at_publication(self):
        write(self.client, b"client", MIDDLE)
        self.client.chmod(0o600)
        target = self.target
        for created, late_stat in ((0o600, False), (0o644, False), (0o600, True), (0o644, True)):
            for verify in (False, True):
                with self.subTest(created=created, late_stat=late_stat, verify=verify):
                    target.unlink(missing_ok=True)
                    stages, fallback, commands = [], [], []

                    class Handler(FTPHandler):
                        def ftp_FEAT(self, line):
                            self.respond("211-Features\r\n MLST type*;size*;modify*;unique*;\r\n211 End")

                        def process_command(self, cmd, *args, **kwargs):
                            commands.append(cmd)
                            return super().process_command(cmd, *args, **kwargs)

                        def on_file_received(self, path):
                            stages.append(Path(path))
                            stages[-1].chmod(created)

                        def ftp_LIST(self, path):
                            return self.respond("502 Not implemented.")

                        def ftp_MLST(self, path):
                            if stages and Path(path) == target:
                                fallback.append(path)
                                return self.respond("550 Permission denied.")
                            if not fallback or not late_stat:
                                return super().ftp_MLST(path)
                            saved = self._current_facts
                            self._current_facts = [*saved, "unix.mode"]
                            try:
                                return super().ftp_MLST(path)
                            finally:
                                self._current_facts = saved

                        def ftp_MLSD(self, path):
                            if not fallback:
                                return super().ftp_MLSD(path)
                            saved = self._current_facts
                            # If the listing omits Unique, its confirmation
                            # can be the first MLST to disclose the mode.
                            self._current_facts = ([f for f in saved if f != "unique"] if late_stat
                                                   else [*saved, "unix.mode"])
                            try:
                                return super().ftp_MLSD(path)
                            finally:
                                self._current_facts = saved

                    flags = ["--verify"] if verify else []
                    with server(self.remote, Handler) as run:
                        result = run(*flags, "--retries", "1", "upload", self.client, "/")
                    allowed = created == 0o600
                    self.assertTrue(fallback, commands)
                    self.assertEqual(result.returncode, int(not allowed), (result, commands))
                    self.assertEqual(len(stages), 1, commands)
                    self.assertEqual(commands.count("RNTO"), int(allowed), commands)
                    self.assertNotIn("SITE CHMOD", commands)
                    if allowed:
                        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
                    else:
                        self.assertFalse(target.exists())
                        self.assertEqual(stages[0].read_bytes(), b"client")
                        self.assertIn(stages[0].name, result.stderr)
                        stages[0].unlink()

    def test_new_private_upload_stops_on_conflicting_stage_views(self):
        write(self.client, b"client", MIDDLE)
        self.client.chmod(0o600)
        target = self.target
        for case in ("identity", "mode", "list-mode", "partial", "disagree"):
            for verify in (False, True):
                with self.subTest(case=case, verify=verify):
                    target.unlink(missing_ok=True)
                    stages, changed, commands = [], [], []

                    def replace(stage):
                        changed.append(stage)
                        if case in ("mode", "list-mode"):
                            stage.chmod(0o644)
                            return
                        copy = stage.with_name("replacement")
                        write(copy, b"client", stage.stat().st_mtime)
                        copy.chmod(0o644 if case == "partial" else 0o600)
                        copy.replace(stage)

                    class Handler(FTPHandler):
                        def ftp_FEAT(self, line):
                            if case == "partial":
                                return super().ftp_FEAT(line)
                            if case == "list-mode":
                                return self.respond("211 End")
                            self.respond("211-Features\r\n SIZE\r\n MLST type*;size*;modify*;unique*;\r\n211 End")

                        def process_command(self, cmd, *args, **kwargs):
                            commands.append(cmd)
                            return super().process_command(cmd, *args, **kwargs)

                        def on_file_received(self, path):
                            stages.append(Path(path))
                            stages[-1].chmod(0o644)

                        def ftp_SIZE(self, path):
                            if case == "list-mode" and stages and not changed and Path(path) == target:
                                replace(stages[0])
                            return super().ftp_SIZE(path)

                        def ftp_MLST(self, path):
                            if stages and not changed and case in ("identity", "mode") and Path(path) == target:
                                replace(stages[0])
                                return self.respond("550 Permission denied.")
                            if not stages or changed or case != "partial" or Path(path) != stages[0]:
                                return super().ftp_MLST(path)
                            saved = self._current_facts
                            self._current_facts = [f for f in saved if f != "size"]
                            result = super().ftp_MLST(path)
                            self._current_facts = saved
                            replace(stages[0])
                            return result

                        def ftp_MLSD(self, path):
                            saved = self._current_facts
                            if case == "disagree":
                                self._current_facts = [*saved, "unix.mode"]
                            try:
                                return super().ftp_MLSD(path)
                            finally:
                                self._current_facts = saved

                        def ftp_LIST(self, path):
                            if case == "disagree" and stages and not changed:
                                replace(stages[0])
                            return super().ftp_LIST(path)

                    flags = ["--verify"] if verify else []
                    with server(self.remote, Handler) as run:
                        result = run(*flags, "--retries", "1", "upload", self.client, "/")
                    self.assertEqual(result.returncode, 1, (result, commands))
                    self.assertEqual(stages, changed, commands)
                    self.assertEqual(len(changed), 1, commands)
                    self.assertEqual(commands.count("SITE CHMOD"), int(case in ("identity", "mode", "list-mode")), commands)
                    self.assertNotIn("DELE", commands)
                    self.assertNotIn("RNTO", commands)
                    self.assertFalse(target.exists())
                    self.assertEqual(changed[0].read_bytes(), b"client")
                    self.assertIn(changed[0].name, result.stderr)
                    changed[0].unlink()

    def test_new_private_upload_rechecks_mlst_identity_when_listings_lack_it(self):
        write(self.client, b"client", MIDDLE)
        self.client.chmod(0o600)
        target = self.target
        for machine in (False, True):
            for change in ("none", "read", "publish", "chmod"):
                with self.subTest(machine=machine, change=change):
                    target.unlink(missing_ok=True)
                    stages, swaps, commands = [], [], []

                    def replace(stage):
                        swaps.append(stage)
                        copy = stage.with_name("replacement")
                        write(copy, b"edited", stage.stat().st_mtime)
                        copy.chmod(stage.stat().st_mode & 0o777)
                        copy.replace(stage)

                    class Handler(FTPHandler):
                        def ftp_FEAT(self, line):
                            self.respond("211-Features\r\n SIZE\r\n MLST type*;size*;modify*;unique*;\r\n211 End")

                        def process_command(self, cmd, *args, **kwargs):
                            commands.append(cmd)
                            return super().process_command(cmd, *args, **kwargs)

                        def on_file_received(self, path):
                            stages.append(Path(path))
                            stages[-1].chmod(0o644)

                        def ftp_MLSD(self, path):
                            if not machine:
                                return self.respond("502 Not implemented.")
                            saved = self._current_facts
                            self._current_facts = [f for f in saved if f != "unique"]
                            try:
                                return super().ftp_MLSD(path)
                            finally:
                                self._current_facts = saved

                        def ftp_MLST(self, path):
                            if stages and not swaps and change == "publish" and Path(path) == target:
                                replace(stages[0])
                                return self.respond("550 File unavailable.")
                            return super().ftp_MLST(path)

                        def ftp_SITE_CHMOD(self, path, mode):
                            if change == "chmod" and not swaps:
                                replace(Path(path))
                            return super().ftp_SITE_CHMOD(path, mode)

                        def ftp_RETR(self, path):
                            if change == "read" and not swaps:
                                data = Path(path).read_bytes()
                                replace(Path(path))
                                return self.push_dtp_data(data, cmd="RETR")
                            return super().ftp_RETR(path)

                    with server(self.remote, Handler) as run:
                        result = run("--verify", "--retries", "1", "upload", self.client, "/")
                    changed = change != "none"
                    self.assertEqual(len(stages), 1, commands)
                    self.assertEqual(bool(swaps), changed, (result, commands))
                    self.assertEqual(result.returncode, int(changed), (result, commands))
                    self.assertNotIn("DELE", commands)
                    if changed:
                        self.assertFalse(target.exists())
                        self.assertIn(stages[0].name, result.stderr)
                        self.assertEqual(stages[0].read_bytes(), b"edited")
                        stages[0].unlink()
                    else:
                        self.assertEqual(target.read_bytes(), b"client")
                        self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_upload_private_permissions(self):
        for options in ([], ["--newer"], ["--resume"]):
            with self.subTest(options=options):
                self.check_permissions(options, deny=False)

    def test_new_private_upload_rechecks_list_date_after_readback(self):
        write(self.client, b"client", MIDDLE)
        self.client.chmod(0o600)
        for change in (False, True):
            with self.subTest(change=change):
                self.target.unlink(missing_ok=True)
                reads, commands = [], []

                class Handler(FTPHandler):
                    def ftp_FEAT(self, line):
                        self.respond("211 End")

                    def process_command(self, cmd, *args, **kwargs):
                        commands.append(cmd)
                        return super().process_command(cmd, *args, **kwargs)

                    def on_file_received(self, path):
                        stage = Path(path)
                        os.utime(stage, (MIDDLE, MIDDLE))
                        stage.chmod(0o644)

                    def ftp_RETR(self, path):
                        stage = Path(path)
                        reads.append(stage)
                        data = stage.read_bytes()
                        if change:
                            write(stage, b"edited", EARLY)
                        return self.push_dtp_data(data, cmd="RETR")

                with server(self.remote, Handler) as run:
                    result = run("--verify", "--retries", "1", "upload", self.client, "/")
                self.assertEqual(len(reads), 1, commands)
                self.assertEqual(result.returncode, int(change), (result, commands))
                self.assertNotIn("DELE", commands)
                self.assertEqual(commands[commands.index("STOR") + 1:].count("LIST"), 3, commands)
                if change:
                    self.assertFalse(self.target.exists())
                    self.assertIn(reads[0].name, result.stderr)
                    self.assertEqual(reads[0].read_bytes(), b"edited")
                    reads[0].unlink()
                else:
                    self.assertEqual(self.target.read_bytes(), b"client")

    def test_upload_permission_refusal(self):
        self.check_permissions([], deny=True)

    def test_permission_confirmation_rejects_short_stage(self):
        write(self.client, b"client", MIDDLE)
        write(self.target, b"server", EARLY)
        self.target.chmod(0o600)
        changes = []

        class Handler(FTPHandler):
            def ftp_SITE_CHMOD(self, path, mode):
                changes.append(Path(path))
                Path(path).write_bytes(b"cli")
                return super().ftp_SITE_CHMOD(path, mode)

        with server(self.remote, Handler) as run:
            result = run("upload", self.client, "/")
        self.assertTrue(changes)
        self.assertEqual(self.target.read_bytes(), b"server", result)
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(result.returncode, 1, result)
        self.assertEqual(list(self.remote.iterdir()), [self.target])

    def check_permissions(self, options, *, deny):
        write(self.client, b"client", MIDDLE)
        write(self.target, b"server", EARLY)
        self.target.chmod(0o600)
        changes = []

        class Handler(FTPHandler):
            def ftp_SITE_CHMOD(self, path, mode):
                changes.append((Path(path), mode))
                if deny:
                    self.respond("550 Permission denied.")
                    return
                return super().ftp_SITE_CHMOD(path, mode)

        with server(self.remote, Handler) as run:
            result = run(*options, "upload", self.client, "/")
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600, result)
        self.assertEqual(self.target.read_bytes(), b"server" if deny else b"client", result)
        self.assertEqual(list(self.remote.iterdir()), [self.target])
        self.assertEqual(result.returncode, 1 if deny else 0, result)
        self.assertTrue(changes)
        self.assertTrue(all(path != self.target for path, _ in changes))


if __name__ == "__main__":
    config_logging(level=logging.ERROR)
    unittest.main(verbosity=2)
