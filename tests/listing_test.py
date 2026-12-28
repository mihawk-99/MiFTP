#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the real CLI and restored desktop queue against disposable FTP listings.

Run with pyftpdlib installed. MIFTP_BIN overrides ./miftp. The FileZilla replay
is optional when the upstream source archive is absent from the checkout.
"""

import ast
from collections import Counter
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import threading
import time
import unittest

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.ioloop import IOLoop
from pyftpdlib.log import config_logging
from pyftpdlib.servers import FTPServer

ROOT = Path(__file__).resolve().parents[1]
BINARY = Path(os.environ.get("MIFTP_BIN", ROOT / "miftp")).resolve()
ARCHIVE = ROOT / "FileZilla_3.72.1_src.tar.xz"
TREE = {"plain.txt": b"my text", "total.csv": b"123", "subfolder/letter.txt": b"hello"}
UNIX = b"-rw-r--r-- 1 test test 7 Jun 06 17:21 plain.txt\r\n"
BROKEN = b"unrecognized FTP listing row\r\n"


def filezilla_rows():
    # Read one regular member directly. Never unpack paths, follow links or
    # evaluate C++ expressions from the optional external source archive.
    with tarfile.open(ARCHIVE, "r|xz") as tar:
        for member in tar:
            if member.name == "filezilla-3.72.1/tests/dirparsertest.cpp":
                if not member.isfile() or member.size > 1_000_000:
                    raise ValueError("Unexpected directory fixture member")
                source = tar.extractfile(member).read().decode("utf-8")
                break
        else:
            raise ValueError("Missing FileZilla directory parser fixtures")
    for part in source.split("m_entries.emplace_back(t_entry({")[1:]:
        block = part.split("}));", 1)[0]
        match = re.search(r'^\s*(".*"),\s*\{\s*L(".*"),\s*([^,\n]+),', block, re.M)
        if not match:
            raise ValueError(f"Unrecognized FileZilla fixture: {block[:80]!r}")
        wire, name, size = match.groups()
        data = ast.literal_eval("b" + wire) + b"\r\n"
        name = ast.literal_eval(name)
        size = 335 * 1024 // 10 if size == "335 * 1024 / 10" else int(size)
        tag = "LNK" if "flag_link" in block else "DIR" if "flag_dir" in block else "FILE"
        command = "MLSD" if data.lower().startswith((b"type=", b"modify=", b"size=")) else "LIST"
        yield command, data, (tag, size, name)


def contents(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes()
            for p in folder.rglob("*") if p.is_file()}


class ListingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.remote, self.local = root / "ftp", root / "local"
        self.queue = root / "config/miftp/queue.json"
        for folder in (self.remote, self.local, self.queue.parent):
            folder.mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(root), XDG_CONFIG_HOME=str(root / "config"),
                        XDG_CACHE_HOME=str(root / "cache"), XDG_DATA_HOME=str(root / "data"),
                        SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software",
                        MIFTP_REDUCED_MOTION="1", DBUS_SESSION_BUS_ADDRESS="disabled:")
        self.listings = {}
        self.mlsd_rows = {}
        self.sizes = {}
        self.mlsd = False
        self.nlst = None
        self.system = "UNIX Type: L8"
        self.events = []
        test = self

        class Handler(FTPHandler):
            authorizer = DummyAuthorizer()

            def ftp_FEAT(self, line):
                if test.mlsd:
                    self.push("211-Features:\r\n MLST type*;size*;modify*;\r\n")
                self.respond("211 End")

            def ftp_SIZE(self, path):
                test.events.append(("SIZE", Path(path)))
                if Path(path) in test.sizes:
                    return self.respond(f"213 {test.sizes[Path(path)]}")
                self.respond("502 Metadata unavailable")

            def ftp_MDTM(self, path):
                self.respond("502 Metadata unavailable")

            ftp_MLST = ftp_MDTM

            def ftp_SYST(self, line):
                test.events.append(("SYST", self.fs.cwd))
                self.respond("215 " + test.system)

            def ftp_NLST(self, path):
                test.events.append(("NLST", Path(path)))
                if test.nlst is True:
                    return super().ftp_NLST(path)
                if test.nlst is None:
                    return self.respond("502 NLST unavailable")
                self.push_dtp_data(test.nlst, cmd="NLST")

            def ftp_LIST(self, path):
                folder = Path(path)
                test.events.append(("LIST", folder))
                if folder in test.listings:
                    data = test.listings[folder]
                    return self.push_dtp_data(data() if callable(data) else data, cmd="LIST")
                return super().ftp_LIST(path)

            def ftp_MLSD(self, path):
                test.events.append(("MLSD", Path(path)))
                if not test.mlsd:
                    return self.respond("502 MLSD unavailable")
                data = test.mlsd_rows.get(Path(path), test.listings[Path(path)])
                self.push_dtp_data(data, cmd="MLSD")

            def ftp_STOR(self, path, mode="w"):
                test.events.append(("STOR", Path(path)))
                return super().ftp_STOR(path, mode)

        Handler.authorizer.add_user("client", "testing", str(self.remote), perm="elradfmwMT")
        server = FTPServer(("127.0.0.1", 0), Handler, ioloop=IOLoop())
        self.port = server.socket.getsockname()[1]
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.close_all)
        self.cmd = [BINARY, "-H", "127.0.0.1", "-P", str(self.port), "-u", "client",
                    "-p", "testing", "--timeout", "3", "--port-wait", "0", "--retries", "0", "-q"]

    def cli(self, *args):
        self.events.clear()
        return subprocess.run([*self.cmd, *args], env=self.env, cwd=self.local, timeout=12,
                              capture_output=True, text=True, encoding="utf-8")

    def desktop(self, name, upload=False):
        local = self.local / name
        row = dict(host="127.0.0.1", port=self.port, user="client", protocol="ftp",
                   upload=upload, local=str(local), remote="/" + name,
                   size=local.stat().st_size if upload else 0, priority=2,
                   paused=False, started=False, outcome=0, verify=True,
                   policy="newer" if upload else "overwrite")
        self.queue.write_text(json.dumps(dict(version=1, paused=False, rows=[row])))
        self.events.clear()
        # Out-of-tree test binaries use the working directory as the fallback
        # artwork location. Keep the client's working directory disposable.
        (self.local / "assets").symlink_to(ROOT / "assets", target_is_directory=True)
        with subprocess.Popen([*self.cmd, "gui", "/"], env=self.env, cwd=self.local) as child:
            try:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline and child.poll() is None:
                    rows = json.loads(self.queue.read_text())["rows"]
                    if rows and rows[0]["outcome"]:
                        return rows[0]
                    time.sleep(.03)
                self.fail(f"Desktop did not finish: {child.poll()=}, {self.events=}")
            finally:
                child.terminate()
                try:
                    child.wait(5)
                except subprocess.TimeoutExpired:
                    child.kill()

    def newer(self, desktop):
        name = "report.txt"
        remote, local = self.remote / name, self.local / name
        remote.write_bytes(b"new server version")
        local.write_bytes(b"old local")
        os.utime(remote, (1779405420, 1779405420))  # 2026
        os.utime(local, (1577836800, 1577836800))  # 2020
        self.listings[self.remote] = b"05-21-26  03:17PM                   18 report.txt\r\n"
        result = (self.desktop(name, upload=True) if desktop else
                  self.cli("--newer", "upload", local, "/"))
        self.assertIn(("LIST", self.remote), self.events)
        self.assertEqual(contents(self.remote), {name: b"new server version"}, result)
        self.assertFalse(any(cmd == "STOR" for cmd, _ in self.events))
        if desktop:
            self.assertIn(result["outcome"], (2, 4), result)  # Skipped or failed
        elif result.returncode == 0:
            self.assertIn("skipped=1", result.stdout)
        else:
            self.assertEqual(result.returncode, 1)
            self.assertRegex(result.stderr, "(?i)modification time|unchanged|timestamp")

    def test_newer_rejects_ambiguous_time_columns(self):
        remote = self.remote / "report.txt"
        local = self.local / remote.name
        local.write_bytes(b"old local")
        os.utime(local, (1577836800, 1577836800))  # 2020
        unix = b"-rw-r--r-- 1 test test "
        connect = b"-C--E-----FTP B INBOX42 712 "
        for prefix, stamp in (
                (unix, b"2026-05-21 15:17:00.000000000 -0400"),
                (unix, b"2026-05-21 15:17  +05:30"),
                (unix, b"2026-05-21 15:17 GMT"),
                (unix, b"2026-05-21 15:17 EDT"),
                (unix, b"2026-05-21 15:17 CEST"),
                (unix, b"2026-05-21 15:17 UTC+02:00"),
                (unix, b"2026-05-21 15:17 GMT-4"),
                (unix, b"2026-05-21 15:17 Z"),
                (unix, b"2026-05-21 15:17 +02"),
                (unix, b"2026-05-21 15:17 +01:00:00"),
                (unix, b"May 21 03:17 PM"),
                (unix, b"21-May-2026 15:17"),
                (unix, b"2026.05.21 15:17"),
                (unix, b"May 21 2026 15:17"),
                (unix, b"May 21 2026 CDT"),
                (unix, b"2026-05-21 EDT"),
                (unix, b"2026.05.21 CET"),
                (unix, b"May 21 2026 +05:00"),
                (connect, b"May 21 2026 15:17"),
                (connect, b"May 21 15:17 UTC"),
                (b"", b"May-21-2026 15:17:00 -0400"),
                (b"", b"May 21, 2026 15:17 +05:30"),
                (b"", b"A 05-21-26 03:17 PM")):
            with self.subTest(prefix=prefix, stamp=stamp):
                remote.write_bytes(b"new server version")
                os.utime(remote, (1779405420, 1779405420))

                # Include any temporary upload in the server's final inventory.
                def listing():
                    return b"".join((prefix if p == remote else unix) + b"%d %s %s\r\n" %
                                    (p.stat().st_size, stamp if p == remote else b"Dec 26 15:17",
                                     p.name.encode()) for p in self.remote.iterdir())

                self.listings[self.remote] = listing
                result = self.cli("--newer", "upload", local, "/")
                self.assertIn(("LIST", self.remote), self.events)
                self.assertEqual(contents(self.remote), {remote.name: b"new server version"}, result)
                self.assertEqual(result.returncode, 1, result)
                self.assertFalse(any(cmd == "STOR" for cmd, _ in self.events))

    def test_zone_column_blocks_folder_download(self):
        folder = self.remote / "reports"
        folder.mkdir()
        (folder / "plain.txt").write_bytes(b"my text")
        (folder / "notes").write_bytes(b"")
        for zone in (b"PDT", b"-03", b"+05:30:00", b"UTC+05:30"):
            with self.subTest(zone=zone):
                self.listings[folder] = UNIX + b"-rw-r--r-- 1 test test 0 May 21 15:17 " + zone + b" notes\r\n"
                result = self.cli("--newer", "download", "/reports", self.local)
                self.assertIn(("LIST", folder), self.events)
                self.assertEqual(result.returncode, 1, result)
                self.assertRegex(result.stderr, "(?i)directory listing")
                self.assertEqual(contents(self.local), {})

    def test_rejects_signed_size(self):
        self.sizes[self.remote / "report"] = "+1024"
        result, _ = self.listing("LIST", UNIX + b"-rw-r--r-- 1 user group 1K Jan 23 2026 report\r\n")
        self.assertIn(("SIZE", self.remote / "report"), self.events)
        self.assertEqual(result.returncode, 1, result)

    def test_unix_date_like_names(self):
        for name in (" 2014 invoices ", "2026-05-21 report", " 15:17 notes ", "UTC.txt", "-0400.txt",
                     "EDT-notes.txt", "CEST.txt", "EST", "+02", "UTC+02:00.txt", "GMT-4.txt", "USB photos",
                     "West coast", "Cat pictures", "ESTimates soon", "夏休み 旅行", "Éé vacances",
                     "+aéz études", " summer PDT notes "):
            with self.subTest(name=name):
                data = UNIX.replace(b"plain.txt", name.encode())
                self.assertEqual(self.classify("LIST", data, ("FILE", 7, name)), ("matched", ""))

    def test_year_only_name(self):
        for name in ("CDT-report.txt", "EST", "EDT.txt report", "+05:00-notes", "Cat photos", "2014 Invoices"):
            with self.subTest(name=name):
                data = UNIX.replace(b"Jun 06 17:21 plain.txt", b"May 21 2026 " + name.encode())
                self.assertEqual(self.classify("LIST", data, ("FILE", 7, name)), ("matched", ""))

    def test_cli_newer(self):
        self.newer(False)

    def test_desktop_newer(self):
        self.newer(True)

    def reports(self, mode):
        folder = self.remote / "reports"
        for name, data in TREE.items():
            (folder / name).parent.mkdir(exist_ok=True, parents=True)
            (folder / name).write_bytes(data)
        plain = b"05-21-26  03:17PM                    7 plain.txt\r\n"
        rest = (b"05-21-26  03:17PM       <DIR>          subfolder\r\n"
                b"05-21-26  03:17PM                    3 total.csv\r\n")
        self.listings[folder] = {"dos": plain + rest, "mixed": UNIX + rest,
                                 "malformed": UNIX + BROKEN}[mode]
        self.listings[folder / "subfolder"] = b"05-21-26  03:17PM                    5 letter.txt\r\n"
        return folder

    def download(self, mode, desktop):
        folder = self.reports(mode)
        result = (self.desktop("reports") if desktop else
                  self.cli("--verify", "download", "/reports", self.local))
        self.assertIn(("LIST", folder), self.events)
        if mode == "malformed":
            self.assertEqual(result["outcome"] if desktop else result.returncode,
                             4 if desktop else 1, result)
            self.assertEqual(contents(self.local), {})
        else:
            self.assertEqual(result["outcome"] if desktop else result.returncode,
                             1 if desktop else 0, result)
            self.assertEqual(contents(self.local / "reports"), TREE, result)

    def test_cli_dos(self):
        self.download("dos", False)

    def test_desktop_dos(self):
        self.download("dos", True)

    def test_cli_mixed(self):
        self.download("mixed", False)

    def test_desktop_mixed(self):
        self.download("mixed", True)

    def test_cli_malformed(self):
        self.download("malformed", False)

    def test_desktop_malformed(self):
        self.download("malformed", True)

    def test_incomplete_delete(self):
        folder = self.reports("malformed")
        result = self.cli("rm", "/reports")
        self.assertIn(("LIST", folder), self.events)
        self.assertEqual(result.returncode, 1, result)
        self.assertEqual(contents(folder), TREE, result)

    def test_delete_requires_complete_and_consistent_names(self):
        folder = self.reports("mixed")
        candidate = b"-rw-r--r-- 1 owner group 7 2024.02.29   plain.txt\r\n"
        self.listings[folder] = self.listings[folder].replace(UNIX, candidate)
        self.sizes[folder / "plain.txt"] = 7
        for names in (b"plain.txt\r\n", b"plain.txt\r\nsubfolder\r\nwrong.csv\r\n",
                      b"/elsewhere/plain.txt\r\nsubfolder\r\ntotal.csv\r\n"):
            with self.subTest(names=names):
                self.nlst = names
                result = self.cli("rm", "/reports")
                self.assertIn(("NLST", folder), self.events)
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(contents(folder), TREE, result)

    def listing(self, command, data):
        self.mlsd = command == "MLSD"
        self.listings[self.remote] = data
        result = self.cli("ls", "/", "--bytes")
        self.assertIn((command, self.remote), self.events, result)
        rows = [line for line in result.stdout.split("\n")
                if line.startswith(("FILE ", "DIR ", "LNK "))]
        if result.returncode:
            self.assertEqual(result.returncode, 1, result)
            self.assertFalse(rows, result)
            self.assertRegex(result.stderr, r"(?i)Error: .*(listing|size|encoding|UTF-8)")
        return result, rows

    def classify(self, command, data, expected):
        result, rows = self.listing(command, data)
        if result.returncode:
            return "rejected", result.stderr.strip()
        if len(rows) != 1:
            return "missing" if not rows else "extra", repr(rows)
        # The fixed-width tag is followed by two spaces, size, two spaces,
        # modification time, two spaces and the verbatim name (including tabs).
        tag, size, name = expected
        fields = rows[0][6:].split("  ", 2)
        if len(fields) != 3 or fields[2] != name:
            return "wrong name", repr(rows)
        if rows[0][:6] != f"{tag:<4}  ":
            return "wrong type", repr(rows)
        if size != -1 and fields[0] != str(size):
            return "wrong size", repr(rows)
        return "matched", ""

    def test_conflicting_mlsd_modes(self):
        for facts in (b"type=file;unix.mode=120777", b"type=dir;unix.mode=0120777",
                      b"type=cdir;unix.mode=100644", b"type=file;unix.mode=040755",
                      b"type=dir;unix.mode=0o100644", b"type=file;unix.mode=060644"):
            with self.subTest(facts=facts):
                result, _ = self.listing("MLSD", b"type=file;size=7; plain.txt\r\n" +
                                         facts + b";size=4; entry\r\n")
                self.assertEqual(result.returncode, 1, result)

        for facts, tag in ((b"type=file;unix.mode=0100644", "FILE"),
                           (b"type=dir;unix.mode=40755", "DIR"),
                           (b"type=OS.unix=slink;unix.mode=120777", "LNK"),
                           (b"type=file;unix.mode=04755", "FILE")):
            with self.subTest(facts=facts):
                data = facts + b";size=4; entry\r\n"
                self.assertEqual(self.classify("MLSD", data, (tag, 4, "entry")), ("matched", ""))

    def test_eplf_mode_type(self):
        for facts in (b"r,s4,up120777", b"/,up100644"):
            with self.subTest(facts=facts):
                result, _ = self.listing("LIST", UNIX + b"+" + facts + b",\tentry\r\n")
                self.assertEqual(result.returncode, 1, result)
        data = b"+r,s4,up100644,\tentry\r\n"
        self.assertEqual(self.classify("LIST", data, ("FILE", 4, "entry")), ("matched", ""))

    def test_conflicting_mlsd_type_stops_download(self):
        self.mlsd = True
        folder = self.remote / "reports"
        folder.mkdir()
        (folder / "entry").write_bytes(b"data")
        self.listings[self.remote] = b"type=dir; reports\r\n"
        self.listings[folder] = b"type=file;size=4;unix.mode=120777; entry\r\n"
        result = self.cli("download", "/reports", self.local)
        self.assertIn(("MLSD", folder), self.events)
        self.assertEqual(result.returncode, 1, result)
        self.assertEqual(contents(self.local), {})

    def test_malformed_directory_aliases(self):
        folder = self.remote / "reports"
        folder.mkdir()
        (folder / "child").mkdir()
        (folder / "child" / "file").write_bytes(b"data")
        for row in (b"VOL100 3390 **NONE** 1 2 NONE 0 0 PO-E .",
                    b"VOL100 3390 **NONE** 1 2 NONE 0 0 PO ..",
                    b"..DIR;1 1 21-JUL-2025 13:23", b"...DIR;1 1 21-JUL-2025 13:23"):
            with self.subTest(row=row):
                self.listings[folder] = row + b"\r\n"
                result = self.cli("download", "/reports", self.local)
                self.assertIn(("LIST", folder), self.events)
                self.assertEqual(result.returncode, 1, result)
                self.assertEqual(contents(self.local), {})

    def test_french_folder(self):
        folder = self.remote / "reports"
        child = folder / "Été"
        child.mkdir(parents=True)
        self.listings[folder] = "drwxr-xr-x 2 test test 512 28 févr. 2024 Été\r\n".encode()
        self.listings[child] = b""
        for month in ("avril", "aoû", "FÉVR.", "déc.", "janvier", "février", "mars", "mai", "juin",
                      "juillet", "août", "septembre", "octobre", "novembre", "décembre"):
            name = month + " coût.txt"
            (child / name).write_bytes(b"texte")
            self.listings[child] += f"-rw-r--r-- 1 test test 5 14 {month} 15:17 {name}\r\n".encode()
        result = self.cli("--verify", "download", "/reports", self.local)
        self.assertEqual(result.returncode, 0, result)
        self.assertIn(("LIST", child), self.events)
        self.assertEqual(contents(self.local / "reports"), contents(folder))

    def test_french_dates_latin1(self):
        self.cmd += ["--encoding", "ISO-8859-1"]
        for date in ("29 févr. 2024", "avril 30 15:21", "23 aoû 15:17"):
            with self.subTest(date=date):
                raw = f"-rw-r--r-- 1 test test 5 {date} résumé.txt\r\n".encode("latin1")
                result, rows = self.listing("LIST", raw)
                self.assertEqual(result.returncode, 0, result)
                self.assertEqual(rows, [f"FILE  5  {date}  résumé.txt"])
        for date in ("29 févr. 2025", "avril 31 15:21", "23 aoûx 15:17"):
            with self.subTest(date=date):
                raw = f"-rw-r--r-- 1 test test 5 {date} résumé.txt\r\n".encode("latin1")
                result, _ = self.listing("LIST", UNIX + raw)
                self.assertEqual(result.returncode, 1, result)

    def test_formats(self):
        cases = [
            ("LIST", UNIX, ("FILE", 7, "plain.txt")),
            ("LIST", b"05/23/2025 09:31 AM  1,024 may copy \r\n", ("FILE", 1024, "may copy ")),
            ("LIST", b"+i123,r,s4097,\tnotes.txt\r\n", ("FILE", 4097, "notes.txt")),
            ("LIST", b"SAVES.DIR;1 1 21-JUL-2025 13:23\r\n", ("DIR", 512, "SAVES")),
            ("MLSD", b"type=file;size=0;  note \t\r\n", ("FILE", 0, " note \t")),
        ]
        for command, data, expected in cases:
            with self.subTest(data=data):
                self.assertEqual(self.classify(command, data, expected), ("matched", ""))

    def test_other_systems(self):
        examples = [
            (b"docs.txt 906 01/02/24 Tue. 23:10:00", ("FILE", 906, "docs.txt")),
            (b"512 Mar-27-2000 08:09:10   Work notes <DIR>", ("DIR", 512, "Work notes")),
            (b"512 Mar-27-2000 08:09:10   UTC <DIR>", ("DIR", 512, "UTC")),
            (b"456 Mar-27-2000 08:09:10   Work notes", ("FILE", 456, "Work notes")),
            (b"11.8 99/03/30 0930 d-ewrewr 998 1357 Test folder", ("DIR", 1357, "Test folder")),
            (b"5.5 14/01/02 1000 ----re-r 74 98 Data.bin", ("FILE", 98, "Data.bin")),
            (b'letter 101 528 6-Apr-07 14:21:18 255, 0 "oooo"', ("FILE", 528, "letter")),
            (b'draft 101 20 6-Apr-07 14:21:18 0,1 "oogn"', ("FILE", 20, "draft")),
            (b"VOL100 3390 2023/05/29 1 2 FB 80 800 PO ARCH.TEST", ("DIR", -1, "ARCH.TEST")),
            (b"VOL100 3390 **NONE** 1 2 NONE 0 0 PO-E ARCH.TEST", ("DIR", -1, "ARCH.TEST")),
        ]
        for line, expected in examples:
            with self.subTest(line=line):
                self.assertEqual(self.classify("LIST", line + b"\r\n", expected), ("matched", ""))
        malformed = [
            b"docs.txt 906 01/02/24 aa. 23:10:00",
            b"docs.txt 906 01/02/24 Tue. 23:10:00 extra",
            b"512 Mar-32-2000 08:09:10 Work notes <DIR>",
            b"512 Mar-27-2000 25:09:10 Work notes <DIR>",
            b"512 Mar-27-2000 08:09:10 <DIR>",
            b"11.8 99/02/30 0930 d-ewrewr 998 1357 Test folder",
            b"11.8 99/03/30 0930 z-ewrewr 998 1357 Test folder",
            b'letter 101 528 6-Apr-07 14:21:18 255, 0 "oooo" extra',
            b'letter 101 528 6-Apr-07 14:21:18 255, "oooo"',
            b"VOL100 3390 **NONE** 1 2 NONE 0 0 PO-E ARCH.TEST more",
        ]
        for line in malformed:
            with self.subTest(line=line):
                result, _ = self.listing("LIST", UNIX + line + b"\r\n")
                self.assertEqual(result.returncode, 1)

    def test_connect_enterprise(self):
        prefix = b"-C--E-----FTP B INBOX42 712 "
        for stamp in (b"Feb 29 15:30", b"Feb 29 2024"):
            with self.subTest(stamp=stamp):
                data = prefix + b"12345 " + stamp + b"  dated report \r\n"
                self.assertEqual(self.classify("LIST", data, ("FILE", 12345, " dated report ")),
                                 ("matched", ""))
        for row in (b"-C--E-----FTP B INBOX42 ??? 10 May 7 17:10 test",
                    b"-C--E-----FTP B - 123 10 May 7 17:10 test",
                    b"-C--E-----FTP X INBOX42 123 10 May 7 17:10 test",
                    b"-C--E-----ABC B INBOX42 123 10 May 7 17:10 test",
                    prefix + b"10 Feb 29 2025 report",
                    prefix + b"10 May 7 17:60 report",
                    prefix + b"10 May 7 17:10",
                    prefix + b"10 May 7 17:10 ../bad",
                    prefix + b"10K May 7 17:10 test"):
            with self.subTest(row=row):
                result, _ = self.listing("LIST", UNIX + row + b"\r\n")
                self.assertEqual(result.returncode, 1)

    def test_mvs_records_need_size(self):
        for name, row in (("DATA.PAY", b"VOL103 3390 VSAM DATA.PAY"),
                          ("PAYROLL", b"PAYROLL 02.04 2020/10/29 2024/02/29 15:07 37 43 3 JOE")):
            with self.subTest(name=name):
                data = row + b"\r\n"
                path = self.remote / name
                expected = ("FILE", 971, name)
                self.assertEqual(self.classify("LIST", data, expected)[0], "rejected")
                self.assertIn(("SIZE", path), self.events)
                self.sizes[path] = 971
                self.assertEqual(self.classify("LIST", data, expected), ("matched", ""))
                self.assertIn(("SIZE", path), self.events)

        for row in (b"VOL103 3390 VSAM DATA.PAY more", b"VOL103 3390 VSAM DATA.PAY ",
                    b"VOL103 3390 VSAM -", b"- 3390 VSAM DATA.PAY",
                    b"VOL103 3390 PS DATA.PAY", b"VOL103 339A VSAM DATA.PAY",
                    b"VOL103 3390 VSAM ../bad", b"VOL103 3390 VSAM DATA..PAY",
                    b"PAYROLL 2.04 2020/10/29 2024/02/29 15:07 37 43 3 JOE",
                    b"PAYROLL 02.04 2020/10/29 2023/02/29 15:07 37 43 3 JOE",
                    b"PAYROLL 02.04 2020/10/29 2024/02/29 15:07 37 43 3",
                    b"PAYROLL 02.04 2020/10/29 2024/02/29 15:07 ? 43 3 JOE",
                    b"PAYROLL 02.04 2020/10/29 2024/02/29 15:07 37 43 3 JOE extra"):
            with self.subTest(row=row):
                result, _ = self.listing("LIST", UNIX + row + b"\r\n")
                self.assertEqual(result.returncode, 1)
                self.assertFalse(any(cmd == "SIZE" for cmd, _ in self.events))

    def test_joined_group_size(self):
        name = " dépôt  de mars "
        path = self.remote / name
        row = f"-rw-r--r-- alice marketing123456 Feb 29 2024 {name}\r\n".encode()
        for size in (None, 3456, 123457, 123456):
            with self.subTest(size=size):
                if size is not None:
                    self.sizes[path] = size
                result, rows = self.listing("LIST", UNIX + row)
                self.assertIn(("SIZE", path), self.events)
                if size == 123456:
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(rows, ["FILE  7  Jun 06 17:21  plain.txt",
                                            f"FILE  123456  Feb 29 2024  {name}"])
                else:
                    self.assertEqual(result.returncode, 1, result)
        for invalid in (b"alice marketing", b"alice marketing0123456", b"alice 123.456",
                        b"alice -123456", b"alice marketing18446744073709551616", b"1 marketing123456"):
            with self.subTest(invalid=invalid):
                data = row.replace(b"alice marketing123456", invalid)
                result, _ = self.listing("LIST", UNIX + data)
                self.assertEqual(result.returncode, 1)
                self.assertFalse(any(cmd == "SIZE" for cmd, _ in self.events))
        for data in (row.replace(b"Feb 29 2024", b"Feb 29 2025"),
                     row.replace(b"Feb 29 2024", b"Feb 29 2024 GMT"),
                     row.replace(b"Feb 29 2024", b"Feb 29 2024 15:17"),
                     row.replace(b"Feb 29 2024", b"Feb 29 2024 2026-05-21 15:17"),
                     b"d" + row[1:], b"l" + row[1:], row + row, row + BROKEN):
            with self.subTest(data=data):
                result, _ = self.listing("LIST", UNIX + data)
                self.assertEqual(result.returncode, 1)
                self.assertFalse(any(cmd == "SIZE" for cmd, _ in self.events))

    def test_paired_epoch_dates_keep_mlsd_fractional_precision(self):
        self.mlsd = True
        facts = b"type=file;size=7;modify=20200101000000.10; plain.txt\r\n"
        self.mlsd_rows[self.remote] = facts
        for row, ok in ((b"+i100,m1577836800,r,s7,\tplain.txt\r\n", True),
                        (b"+i100,m1577836801,r,s7,\tplain.txt\r\n", False),
                        (b"0100644 501 502 7 1577836800 plain.txt\r\n", True),
                        (b"0100644 501 502 7 1577836799 plain.txt\r\n", False),
                        (facts.replace(b".10;", b".100;"), True),
                        (facts.replace(b".10;", b".1;"), True),
                        (facts.replace(b".10;", b".20;"), False),
                        (facts.replace(b".10;", b";"), False)):
            with self.subTest(row=row):
                self.listings[self.remote] = row
                result = self.cli("ls", "/")
                self.assertEqual(result.returncode, int(not ok), result)
                self.assertEqual("plain.txt" in result.stdout, ok, result)
                if ok:
                    self.assertIn("20200101000000.10", result.stdout)

    def test_joined_group_machine_listing(self):
        self.mlsd = True
        path = self.remote / "notes"
        self.listings[self.remote] = b"-rw-r--r-- alice staff123456 May 3 12:34 notes\r\n"
        for mlsd, size in ((123456, 123456), (123456, 123457), (123457, 123456)):
            with self.subTest(mlsd=mlsd, size=size):
                self.sizes[path] = size
                self.mlsd_rows[self.remote] = f"type=file;size={mlsd}; notes\r\n".encode()
                result = self.cli("ls", "/", "--bytes")
                for event in (("MLSD", self.remote), ("LIST", self.remote)):
                    self.assertIn(event, self.events)
                # Contradictory views stop before a SIZE reply could
                # obscure the conflict with an unrelated network error.
                self.assertEqual(("SIZE", path) in self.events, mlsd == 123456)
                self.assertEqual(result.returncode, int(mlsd != size), result)
                if mlsd != size:
                    self.assertNotIn("FILE ", result.stdout)

    def test_named_download_avoids_unrelated_size_checks(self):
        (self.remote / "plain.txt").write_bytes(b"my text")
        self.listings[self.remote] = UNIX + b"".join(
            f"-rw-r--r-- user group6 Jun 6 12:34 other{i}\r\n".encode() for i in range(32))
        result = self.cli("download", "/plain.txt", self.local)
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual((self.local / "plain.txt").read_bytes(), b"my text")
        self.assertFalse(any(cmd == "SIZE" and path.name.startswith("other") for cmd, path in self.events))

    def test_named_download_validates_distant_unrelated_rows(self):
        name = "plain.txt"
        (self.remote / name).write_bytes(b"my text")
        machine = b"type=file;size=7; plain.txt\r\n"
        for command in ("MLSD", "LIST", "machine LIST"):
            self.mlsd = command != "LIST"
            prefix = b"type=file; " if self.mlsd else b"-rw-r--r-- user group6 Jun 6 12:34 "
            first = prefix + "other 0000 名\r\n".encode()
            rows = b"".join(prefix + f"other {i:04d} 名\r\n".encode() for i in range(3200))
            self.assertGreater(len(rows), 65536)
            for tail in (b"", first, BROKEN, prefix + b"bad-utf8-\xff\r\n", prefix + b"unfinished"):
                with self.subTest(command=command, tail=tail):
                    self.mlsd_rows[self.remote] = machine
                    self.listings[self.remote] = UNIX
                    if command == "MLSD":
                        self.mlsd_rows[self.remote] += rows + tail
                    else:
                        self.listings[self.remote] = (machine if self.mlsd else UNIX) + rows + tail
                    result = self.cli("download", "/" + name, self.local)
                    self.assertEqual(result.returncode, int(bool(tail)), result)
                    self.assertFalse(any(cmd == "SIZE" and path.name.startswith("other") for cmd, path in self.events))
                    if tail:
                        self.assertFalse((self.local / name).exists())
                    else:
                        self.assertEqual((self.local / name).read_bytes(), b"my text")
                        (self.local / name).unlink()

    def test_joined_group_download(self):
        folder = self.remote / "reports"
        folder.mkdir()
        child = folder / "June  expenses"
        child.write_bytes(b"x" * 123456)
        self.listings[folder] = b"-rw-r--r-- alice marketing123456 Jun 6 17:21 June  expenses\r\n"
        for size in (123455, 123456):
            with self.subTest(size=size):
                self.sizes[child] = size
                result = self.cli("--verify", "download", "/reports", self.local)
                self.assertIn(("SIZE", child), self.events)
                self.assertEqual(result.returncode, int(size != 123456), result)
                self.assertEqual(contents(self.local / "reports"), contents(folder) if size == 123456 else {})

    def test_confirms_rounded_or_missing_sizes(self):
        for proto, data, name in [
            ("MLSD", b"type=file; empty.txt", "empty.txt"),
            ("LIST", b"-rwxr-xr-x 1 alex users 1.1K Mar 27 20:04 note", "note"),
            ("LIST", b"LOG.TXT;9 10/12 12-JAN-2026 10:05", "LOG.TXT;9"),
        ]:
            with self.subTest(name=name):
                self.assertEqual(self.classify(proto, data + b"\r\n", ("FILE", 1117, name))[0], "rejected")
                self.sizes[self.remote / name] = 1117
                self.assertEqual(self.classify(proto, data + b"\r\n", ("FILE", 1117, name)), ("matched", ""))

    def test_empty_vs_malformed(self):
        for command in ("LIST", "MLSD"):
            with self.subTest(command=command, empty=True):
                result, rows = self.listing(command, b"")
                self.assertEqual(result.returncode, 0, result)
                self.assertFalse(rows)
            valid = UNIX if command == "LIST" else b"type=file;size=7; plain.txt\r\n"
            for data in (BROKEN, valid + BROKEN, valid + valid, valid.rstrip(b"\r\n")):
                with self.subTest(command=command, data=data):
                    result, _ = self.listing(command, data)
                    self.assertEqual(result.returncode, 1, result)

    def test_padded_name_must_be_corroborated(self):
        row = b"-rw-r--r-- 1 owner group 7 2024.02.29   report draft\r\n"
        self.sizes[self.remote / "report draft"] = 7
        for evidence in (None, b"", b" report draft\r\n", b"report draft\r\nreport draft\r\n",
                         b"../report draft\r\n", b"report draft", b"/other/report draft\r\n",
                         b"report draft\r\nextra\r\n", b"report draft\0\r\n"):
            with self.subTest(evidence=evidence):
                self.nlst = evidence
                self.assertEqual(self.listing("LIST", row)[0].returncode, 1)
        self.nlst = b"/report draft\r\n"
        self.assertEqual(self.classify("LIST", row, ("FILE", 7, "report draft")), ("matched", ""))
        self.assertIn(("SIZE", self.remote / "report draft"), self.events)
        self.sizes[self.remote / "report draft"] = 8
        self.assertEqual(self.listing("LIST", row)[0].returncode, 1)
        self.nlst = b"report draft\r\nplain.txt\r\n"
        self.assertEqual(self.listing("LIST", UNIX + row)[0].returncode, 1)
        self.sizes[self.remote / "report draft"] = 7
        self.assertEqual(len(self.listing("LIST", UNIX + row)[1]), 2)
        self.assertEqual(self.events.count(("NLST", self.remote)), 1)
        self.assertEqual(self.listing("LIST", UNIX)[0].returncode, 0)
        self.assertNotIn(("NLST", self.remote), self.events)

    def test_obscure_rows_are_never_guessed(self):
        for wire, name, size in (
                (b"INVOICE", "INVOICE", 98),
                (b"U45678 Tape                      JOB.DATA", "JOB.DATA", 720),
                (b"Migrated\t\tABC.TEXT", "ABC.TEXT", 53),
                (b"ITEM 000A00 000200 00 FO RU ANY 24", "ITEM", 2560),
                (b"LOGS TEXT V 40 10 2 2005-10-04 15:28:42 060191", "LOGS.TEXT", 292)):
            with self.subTest(wire=wire):
                self.nlst = (name + "\r\n").encode()
                self.sizes[self.remote / name] = size
                data = wire + b"\r\n"
                if wire == b"INVOICE":
                    self.assertEqual(self.listing("LIST", data)[0].returncode, 1)
                self.system = "MVS is the operating system of this server"
                self.assertEqual(self.classify("LIST", data, ("FILE", size, name)), ("matched", ""))
                self.sizes.clear()
                self.assertEqual(self.listing("LIST", data)[0].returncode, 1)
                self.sizes[self.remote / name] = size
                self.nlst = b"different\r\n"
                self.assertEqual(self.listing("LIST", data)[0].returncode, 1)
                self.sizes.clear()
        self.nlst = b"ITEM\r\n"
        self.sizes[self.remote / "ITEM"] = 2561
        self.assertEqual(self.listing("LIST", b"ITEM 000A00 000200 00 FO RU ANY 24\r\n")[0].returncode, 1)
        for damaged in (b"ITEM 000G00 000200 00 FO RU ANY 24", b"ITEM 000A01 000200 00 FO RU ANY 24 extra",
                        b"-rw-r--r-- 1 u g 2561 2023.02.29   ITEM", b"../ITEM", b"ITEM garbage"):
            self.assertEqual(self.listing("LIST", damaged + b"\r\n")[0].returncode, 1)

    def test_ambiguous_listing_with_machine_companion(self):
        self.mlsd = True
        self.listings[self.remote] = b"-rw-r--r-- 1 u g 7 2024.12.01   entry\r\n"
        for facts, success in ((b"type=file;size=7; entry", True), (b"type=dir; entry", False),
                               (b"type=file;size=6; entry", False), (b"type=file;size=7;  entry", False)):
            self.mlsd_rows[self.remote] = facts + b"\r\n"
            result = self.cli("ls", "/", "--bytes")
            self.assertEqual(result.returncode, int(not success), result)
            self.assertNotIn(("NLST", self.remote), self.events)
            self.assertNotIn(("SIZE", self.remote / "entry"), self.events)
        self.mlsd_rows[self.remote] = b"type=file; entry\r\n"
        for size in (None, 9, 7):
            with self.subTest(size=size):
                path = self.remote / "entry"
                if size is not None:
                    self.sizes[path] = size
                result = self.cli("ls", "/", "--bytes")
                self.assertEqual(result.returncode, int(size != 7), result)
                self.assertIn(("SIZE", path), self.events)
                self.assertNotIn(("NLST", self.remote), self.events)
                if size != 7:
                    self.assertNotIn("FILE ", result.stdout)

    @unittest.skipUnless(ARCHIVE.is_file(), "Optional FileZilla 3.72.1 archive not present")
    def test_filezilla(self):
        cases = list(filezilla_rows())
        self.assertEqual(Counter(row[0] for row in cases), {"LIST": 78, "MLSD": 10})
        # Pin the outcome of every fixture. A new safe refusal is still a
        # compatibility regression. Also exercise a server with precise SIZE.
        needs_size = {8, *range(38, 45), 47, 57, 61, 65, 67, 75, 76, 80, 83, 84}
        needs_names = {34, 35, 36, 66, *range(68, 73), 74}
        counts = Counter()
        for number, (command, data, expected) in enumerate(cases, 1):
            with self.subTest(number=number, expected=expected):
                status, detail = self.classify(command, data, expected)
                counts[command, status] += 1
                print(f"{number:02} {command} {expected!r}: {status} {detail}".rstrip())
                refused = number in needs_size or number in needs_names or number == 33
                self.assertEqual(status, "rejected" if refused else "matched", detail)
                if number in needs_size:
                    tag, size, name = expected
                    path = self.remote / name
                    self.assertIn(("SIZE", path), self.events)
                    self.sizes[path] = size if size >= 0 else 417
                    verified = (tag, self.sizes[path], name)
                    self.assertEqual(self.classify(command, data, verified), ("matched", ""))
                    self.assertIn(("SIZE", path), self.events)
                    self.sizes.clear()
                    counts[command, "verified with SIZE"] += 1
        # Case 33 uses Japanese month/day/year in Shift JIS.
        self.cmd += ["--encoding", "SHIFT_JIS"]
        self.assertEqual(self.classify(*cases[32]), ("matched", ""))
        # Cases 34 and 35 use placeholders for the month suffix. Lossless
        # decoding alone cannot establish that either token is a month.
        self.cmd[-1] = "ISO-8859-1"
        for number in (34, 35):
            with self.subTest(number=number, encoding=self.cmd[-1]):
                self.assertEqual(self.classify(*cases[number - 1])[0], "rejected")
        # Re-run the remaining ten rows against real files and directories.
        # pyftpdlib obtains the independent NLST from the temporary tree.
        self.nlst = True
        for number in sorted(needs_names):
            command, data, expected = cases[number - 1]
            tag, size, name = expected
            with self.subTest(confirmed=number, expected=expected):
                self.system = "z/OS V2R5" if number == 66 else "UNIX Type: L8"
                path = self.remote / name
                if tag == "DIR":
                    path.mkdir()
                else:
                    path.write_bytes(b"x" * (size if size >= 0 else 417))
                    self.sizes[path] = path.stat().st_size
                try:
                    checked = (tag, size if tag == "DIR" else path.stat().st_size, name)
                    self.assertEqual(self.classify(command, data, checked), ("matched", ""))
                    self.assertEqual(self.events.count(("NLST", self.remote)), 1)
                    if tag == "FILE":
                        self.assertIn(("SIZE", path), self.events)
                    counts[command, "verified with NLST"] += 1
                finally:
                    self.sizes.clear()
                    if tag == "DIR":
                        path.rmdir()
                    else:
                        path.unlink()
        self.assertEqual(counts["LIST", "verified with NLST"], 10)
        print("FileZilla 3.72.1:", dict(counts))


if __name__ == "__main__":
    config_logging(level=logging.ERROR)
    unittest.main(verbosity=2)
