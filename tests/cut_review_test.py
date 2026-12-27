#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise desktop cut guards against generated data on a loopback site."""

import logging
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import warnings

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer


def run(root):
    local = root / "local"
    remote = root / "remote"
    for directory in ("files", "info"):
        (root / "xdg/Trash" / directory).mkdir(mode=0o700, parents=True)
    for base in (local, remote):
        for name in ("local-edit", "remote-edit"):
            (base / name).mkdir(parents=True)
            (base / name / "first").write_bytes(b"data")
            (base / name / "second").write_bytes(b"more")
        for name in ("last-check", "short-read", "remote-final", "late-link", "late-destination", "late-local",
                     "late-destination-same", "late-remote-same"):
            (base / name).mkdir()
            (base / name / "file").write_bytes(b"data")
        (base / "cancel").mkdir()
        (base / "chain/dir").mkdir(parents=True)
        (base / "chain/dir/first").write_bytes(b"first")
        (base / "chain/second").write_bytes(b"second")
    copy_changes = set()
    group_reads = {name: 0 for name in (
        "group-late", "group-missing", "group-local", "group-same", "group-link", "group-clean", "group-extra")}
    for name in group_reads:
        for base in (local, remote):
            folder = base / name / "tree/sub"
            folder.mkdir(parents=True)
            (folder / "one").write_bytes(b"one")
            (folder / "two").write_bytes(b"two")
            os.utime(folder / "two", (1600000000, 1600000000))
            if name == "group-same":
                os.utime(folder, (1600000000, 1600000000))
        if name == "group-extra":
            (remote / name / "tree/previous").write_bytes(b"existing")

    def change_sibling(path):
        for name in group_reads:
            if path != remote / name / "tree/sub/one":
                continue
            group_reads[name] += 1
            # Removal verifies two first. Change it while checking one.
            if group_reads[name] != 2:
                return
            sibling = remote / name / "tree/sub/two"
            if name == "group-late":
                sibling.write_bytes(b"new")
                os.utime(sibling, (1700000000, 1700000000))
            elif name == "group-same":
                replacement = sibling.with_suffix(".new")
                replacement.write_bytes(b"new")
                os.utime(replacement, (1600000000, 1600000000))
                replacement.replace(sibling)
                # Preserve the old parent time too.
                os.utime(sibling.parent, (1600000000, 1600000000))
            elif name == "group-missing":
                sibling.unlink()
            elif name == "group-local":
                source = local / name / "tree/sub/two"
                copy = source.with_suffix(".new")
                copy.write_bytes(source.read_bytes())
                os.utime(copy, (1600000000, 1600000000))
                copy.replace(source)
            elif name == "group-link":
                sibling.rename(sibling.with_suffix(".saved"))
                sibling.symlink_to("two.saved")
            return

    ack_files = ("ack-short", "ack-verify-file", "ack-verify-clean-file", "ack-verify-late", "ack-verify-same")
    acknowledged = (*ack_files, "ack-child", "ack-empty", "ack-clean", "ack-verify-tree", "ack-verify-clean-tree",
                    "ack-redirect", "ack-verify-empty-link")
    for name in acknowledged:
        folder = remote / name
        (folder / "src").mkdir(parents=True)
        (folder / "dst").mkdir()
        item = folder / "src/item"
        if name in ack_files:
            item.write_bytes(b"keep")
        else:
            (item / "nested/empty").mkdir(parents=True)
            (item / "nested/.hidden").write_bytes(b"keep")
            (item / "nested/水").touch()
    relay_changes = ("relay-leaf", "relay-folder", "relay-save", "relay-target", "relay-same",
                     "relay-late", "relay-upload", "relay-empty")
    relayed = set()
    for name in (*relay_changes, "relay-clean", "relay-zero", "relay-mixed"):
        case = remote / name
        (case / "src/item/nested").mkdir(parents=True)
        (case / "dst").mkdir()
        (case / "other").mkdir()
        if name == "relay-target":
            (case / "other/nested").mkdir()
        else:
            (case / "other/.data").write_bytes(b"else")
        if name == "relay-empty":
            continue
        leaf = case / "src/item/nested/.data"
        leaf.write_bytes(b"" if name == "relay-zero" else b"keep")
        os.utime(leaf, (1600000000,) * 2)
        if name == "relay-clean":
            (leaf.parent / "empty").mkdir()
    changed_sources = ("save-move", "save-copy", "save-relay")
    for name in ("paste-copy", "paste-move", "clean-copy", *changed_sources):
        folder = remote / name
        (folder / "src").mkdir(parents=True)
        (folder / "dst").mkdir()
        for leaf in ("first", "second"):
            (folder / "src" / leaf).write_text(leaf)
    (remote / "replacement").mkdir()
    (remote / "replacement/first").write_bytes(b"first")
    (remote / "cancel/stop").write_bytes(b"stop")
    (remote / "cancel/ready").write_bytes(b"ready")
    for name in ("blocked", "link-up", "link-down", "clean-up", "clean-down"):
        source, target = (local, remote) if name.endswith("-up") else (remote, local)
        (target / name).mkdir()
        inner = source / name / "folder/inner"
        inner.mkdir(parents=True)
        (inner / "data").write_bytes(b"data")
        (inner / "empty").mkdir()
        if name.startswith("link-"):
            (inner / "link").symlink_to("data")
    redirected = ("redirect-delete", "redirect-mode", "redirect-cli")
    for name in (*redirected, "redirect-leaf", "clean-delete", "clean-mode", "clean-cli"):
        for child in ("tree", "unrelated"):
            folder = remote / name / child
            folder.mkdir(parents=True)
            (folder / ".hidden").write_bytes(b"keep")
            (folder / ".hidden").chmod(0o640)
    swapped = ("swapped-delete", "swapped-mode", "swapped-cli")
    for name in swapped:
        folder = remote / name / "tree"
        folder.mkdir(parents=True)
        (folder / "old").write_bytes(b"old")
        os.utime(folder, (1600000000,) * 2)
    saved = ("late-delete", "late-mode", "late-cli")
    def saved_file(name):
        return remote / name / "tree" / (".work" if name == "late-mode" else "work")

    for name in saved:
        folder = remote / name / "tree"
        folder.mkdir(parents=True)
        saved_file(name).write_bytes(b"data")
        saved_file(name).chmod(0o640)
        os.utime(saved_file(name), (1600000000,) * 2)
    machine_views = ("mixed-view", "incomplete-view")
    targeted = set()
    contradiction = remote / "contradiction/file"
    contradiction.parent.mkdir()
    contradiction.write_bytes(b"keep")
    contradiction.chmod(0o640)
    os.utime(contradiction, (1600000000,) * 2)
    for name in ("dos-view", "legacy-view", *machine_views):
        (remote / name).mkdir()
        (remote / name / ".work").write_bytes(b"keep")
        (remote / name / ".work").chmod(0o640)
    facts = ("plain-facts", "machine-facts")
    files = ("one", "two", "three", "four")
    for name in facts:
        (local / name).mkdir()
        (remote / name).mkdir()
        for leaf in files:
            file = remote / name / leaf
            file.write_text(leaf)
            file.chmod(0o640)
            os.utime(file, (1600000000, 1600000000))
    trash = local / "trash"
    trash.mkdir()
    (trash / ".target").write_bytes(b"stay")
    (trash / "link").symlink_to(".target")
    (trash / "file").write_bytes(b"discard")
    os.utime(trash / "file", ns=(1600000000123456789, 1600000000123456789))
    (remote / "rename").mkdir()
    (remote / "rename/changed").write_bytes(b"replacement")
    (remote / "rename/clean").write_bytes(b"data")
    consent = remote / "consent"
    consent.mkdir()
    stale = ("link-delete", "link-mode", "edit-delete", "edit-mode")
    for leaf in (*stale, "clean"):
        file = consent / leaf
        file.write_bytes(b"keep")
        file.chmod(0o640)
        os.utime(file, (1600000000, 1600000000))
    auth = DummyAuthorizer()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        auth.add_anonymous(str(remote), perm="elradfmwMT")
    edited = set()

    class Handler(FTPHandler):
        authorizer = auth
        proto_cmds = FTPHandler.proto_cmds.copy()
        proto_cmds["SITE CPFR"] = dict(perm="r", auth=True, arg=True, help="SITE CPFR source")
        proto_cmds["SITE CPTO"] = dict(perm="w", auth=True, arg=True, help="SITE CPTO target")
        readbacks = 0
        remote_reads = 0
        link_reads = 0
        cut_reads = 0

        def ftp_MLST(self, path):
            file = Path(path)
            if file == remote / "relay-mixed/src/item/nested/.data":
                # A targeted lookup can omit Unique even if MLSD has it.
                line = self.fs.fs2ftp(path)
                self.push(f'250-Listing "{line}":\r\n')
                self.push(f" type=file;size=4;modify=20200913122640; {line}\r\n")
                self.respond("250 End MLST.")
                return path
            if self.link_reads == 2 and "late-link" not in edited:
                leaf = remote / "late-link/file"
                leaf.rename(leaf.with_name("original"))
                leaf.symlink_to("original")
                edited.add("late-link")
            if file == contradiction:
                reply = super().ftp_MLST(path)
                file.chmod(0o600)
                return reply
            if file.parent.name in machine_views and file.name == ".work":
                # A single-file lookup may omit mode, time or both.
                targeted.add(file.parent.name)
                line = self.fs.fs2ftp(path)
                stamp = "modify=20200913122640.000;" if file.parent.name == "mixed-view" else ""
                self.push(f'250-Listing "{line}":\r\n')
                self.push(f" type=file;size=4;{stamp} {line}\r\n")
                self.respond("250 End MLST.")
                return path
            if file.parent == remote / "machine-facts" and file.is_file():
                # A direct lookup can omit UNIX.mode and use a full path.
                line = self.fs.fs2ftp(path)
                self.push(f'250-Listing "{line}":\r\n')
                self.push(f" type=file;size={file.stat().st_size};modify=20200913122640.000; {line}\r\n")
                self.respond("250 End MLST.")
                return path
            return super().ftp_MLST(path)

        def ftp_MLSD(self, path):
            for name, child, changed in (("ack-redirect", "nested", "dst"),
                                         ("ack-verify-empty-link", "nested/empty", "dst/item/nested/empty")):
                case = remote / name
                if Path(path) == case / "dst/item" / child and name not in copy_changes:
                    # The pending child is now reached through a link.
                    # The listing still reports all the expected contents.
                    (case / changed).rename(case / "saved")
                    (case / changed).symlink_to(case / "saved", target_is_directory=True)
                    copy_changes.add(name)
            for name in swapped:
                if Path(path) == remote / name / "tree" and name not in edited:
                    # A complete, ordinary replacement subtree is present
                    # when the server starts assembling its first listing.
                    Path(path).rename(remote / name / "archive")
                    Path(path).mkdir()
                    child = Path(path) / ".new"
                    child.write_bytes(b"keep")
                    child.chmod(0o640)
                    edited.add(name)
            if Path(path).name in machine_views:
                stamp = "20200913122640.000;" if getattr(self, "checked", False) else "20200913122640;unix.mode=0640;"
                self.checked = True
                row = f"type=file;size=4;modify={stamp} .work\r\n"
                return self.push_dtp_data(row.encode(), cmd="MLSD")
            if Path(path).parent == remote and Path(path).name in facts:
                rows = []
                for file in Path(path).iterdir():
                    # Raw formatting changes while the instant and mode
                    # reported by the two views stay the same.
                    extra = ".000;" if getattr(self, "last_file", None) == file else ";unix.mode=0640;"
                    rows.append(f"type=file;size={file.stat().st_size};modify=20200913122640{extra} {file.name}\r\n")
                return self.push_dtp_data("".join(rows).encode(), cmd="MLSD")
            if Path(path) == remote / "blocked/folder/inner":
                self.respond("550 Folder unavailable.")
                return
            return super().ftp_MLSD(path)

        def ftp_LIST(self, path):
            if Path(path) == remote / "dos-view":
                return self.push_dtp_data(b"09-13-20  12:26PM  4 .work\r\n", cmd="LIST")
            if Path(path) == remote / "legacy-view" or Path(path).name in machine_views:
                return self.push_dtp_data(b"-rw-r----- 1 user group 4 Sep 13 2020 .work\r\n", cmd="LIST")
            for name in saved:
                if Path(path) == remote / name / "tree":
                    self.discovered = name
                if (getattr(self, "discovered", None) == name and Path(path) == remote / name
                        and name not in edited):
                    # A server-side save lands between recursive inventory
                    # and the last parent lookup before DELE or SITE CHMOD.
                    if name == "late-mode":
                        saved_file(name).write_bytes(b"edit")
                    elif name == "late-cli":
                        saved_file(name).chmod(0o600)
                    else:
                        saved_file(name).write_bytes(b"late save")
                    edited.add(name)
            if Path(path) == remote / "redirect-leaf/tree" and "redirect-leaf" not in edited:
                # Simulate a snapshot already assembled by the server
                # when a save replaces the file with a symbolic link.
                leaf = Path(path) / ".hidden"
                leaf.rename(leaf.with_name("original"))
                leaf.symlink_to("../unrelated/.hidden")
                edited.add("redirect-leaf")
                return self.push_dtp_data(b"-rw-r----- 1 user group 4 Jan  1 2026 .hidden\r\n", cmd="LIST")
            for name in redirected:
                if Path(path) == remote / name / "tree" and name not in edited:
                    # The child listing still has the expected names and
                    # sizes, but later operations would hit another folder.
                    Path(path).rename(remote / name / "original")
                    Path(path).symlink_to("unrelated", target_is_directory=True)
                    edited.add(name)
            if self.remote_reads == 2 and "remote-final" not in edited:
                # A same-length save while checking the source's ancestors
                # must survive the cut's final DELE.
                item = remote / "remote-final/file"
                stamp = item.stat().st_mtime + 120
                item.write_bytes(b"edit")
                os.utime(item, (stamp, stamp))
                edited.add("remote-final")
            if self.readbacks == 2 and "last-check" not in edited:
                item = local / "last-check/file"
                stamp = item.stat().st_mtime_ns
                item.write_bytes(b"edit")
                os.utime(item, ns=(stamp, stamp))
                edited.add("last-check")
            if Path(path) == remote / "blocked/folder/inner":
                self.respond("550 Folder unavailable.")
                return
            return super().ftp_LIST(path)

        def saved_during_paste(self, path):
            for name in changed_sources:
                if Path(path) == remote / name / "dst/first":
                    file = remote / name / "src/second"
                    stamp = file.stat().st_mtime + 120
                    file.write_bytes(b"edited")
                    os.utime(file, (stamp, stamp))
                    edited.add(name)

        def ftp_SITE_CPFR(self, path):
            self.source = Path(path)
            self.respond("350 Ready to copy.")

        def ftp_SITE_CPTO(self, path):
            target = Path(path)
            name = target.parent.parent.name
            if name in ack_files:
                content = {"ack-short": b"ke", "ack-verify-file": b"bad!"}
                target.write_bytes(content.get(name, b"keep"))
            elif name in acknowledged:
                (target / "nested").mkdir(parents=True)
                (target / "nested/水").touch()
                if name != "ack-empty":
                    (target / "nested/empty").mkdir()
                if name != "ack-child":
                    (target / "nested/.hidden").write_bytes(b"bad!" if name == "ack-verify-tree" else b"keep")
            else:
                target.write_bytes(self.source.read_bytes())
                self.saved_during_paste(path)
            self.respond("250 Copied.")

        def ftp_RNTO(self, path):
            self.saved_during_paste(path)
            if Path(path) == remote / "paste-move/dst/first":
                (remote / "paste-move/dst/second").write_text("late")
                edited.add("paste-move")
            return super().ftp_RNTO(path)

        def ftp_MKD(self, path):
            if Path(path) == remote / "relay-empty/dst/item/nested":
                relayed.add("relay-empty")
                self.respond('257 "nested" created.')
                return
            result = super().ftp_MKD(path)
            for name in relay_changes:
                case = remote / name
                folder = case / "src/item/nested"
                if name == "relay-folder" and Path(path) == case / "dst/item":
                    folder.rename(case / "saved")
                    folder.symlink_to(case / "other", target_is_directory=True)
                    relayed.add(name)
                if name in ("relay-leaf", "relay-save", "relay-same") and Path(path) == case / "dst/item/nested":
                    leaf = folder / ".data"
                    if name == "relay-save":
                        leaf.write_bytes(b"edit")
                        os.utime(leaf, (1600000120,) * 2)
                    elif name == "relay-same":
                        leaf.rename(case / "saved")
                        leaf.write_bytes(b"edit")
                        os.utime(leaf, (1600000000,) * 2)
                    else:
                        leaf.rename(case / "saved")
                        leaf.symlink_to(case / "other/.data")
                    relayed.add(name)
            return result

        def ftp_STOR(self, path, mode="w"):
            result = super().ftp_STOR(path, mode)
            case = remote / "relay-upload"
            folder = case / "dst/item/nested"
            if Path(path).parent == folder and case.name not in relayed:
                folder.rename(case / "saved")
                folder.symlink_to(case / "saved", target_is_directory=True)
                relayed.add(case.name)
            return result

        def ftp_RETR(self, path):
            change_sibling(Path(path))
            source = Path(path)
            cut = source.parent.name in ("late-destination", "late-local", "late-destination-same", "late-remote-same")
            if cut:
                self.cut_reads += 1
            case = source.parent.name if cut else source.parent.parent.name
            if (case in ("ack-verify-late", "ack-verify-same") and source.parent.name == "dst") or (cut and self.cut_reads == 2):
                # A save by rename leaves the transfer's open handle
                # streaming the previous bytes to the client.
                result = super().ftp_RETR(path)
                file = local / "late-local/file" if source.parent.name == "late-local" else source
                saved = file.with_name("edited")
                saved.write_bytes(b"edit")
                if file == source and not case.endswith("-same"):
                    os.utime(saved, (1600000000,) * 2)
                else:
                    os.utime(saved, ns=(file.stat().st_mtime_ns,) * 2)
                saved.replace(file)
                copy_changes.add(case)
                return result
            case = remote / "relay-target"
            if Path(path) == case / "src/item/nested/.data" and case.name not in relayed:
                folder = case / "dst/item"
                folder.rename(case / "saved")
                folder.symlink_to(case / "other", target_is_directory=True)
                relayed.add(case.name)
            if Path(path) == remote / "relay-late/src/item/nested/.data" and "relay-late" not in relayed:
                Path(path).write_bytes(b"edit")
                os.utime(path, (1600000120,) * 2)
                relayed.add("relay-late")
            if Path(path).parent.name in facts:
                self.last_file = Path(path)
            if Path(path) == remote / "short-read/file":
                # The source grew after the initial inventory. The server
                # still ends each short read with a positive completion.
                if "short-read" not in edited:
                    Path(path).write_bytes(b"data and more")
                    edited.add("short-read")
                return self.push_dtp_data(b"data", isproducer=False, cmd="RETR")
            if Path(path) == remote / "late-link/file":
                self.link_reads += 1
            if Path(path) == remote / "remote-final/file":
                self.remote_reads += 1
            if Path(path) == remote / "last-check/file":
                self.readbacks += 1
            if Path(path) == remote / "paste-copy/src/second":
                (remote / "paste-copy/dst/second").write_text("late")
                edited.add("paste-copy")
            if Path(path) == remote / "chain/second" and "chain" not in edited:
                (remote / "chain/dir").rename(remote / "original")
                (remote / "chain/dir").symlink_to(remote / "replacement", target_is_directory=True)
                edited.add("chain")
            for base, name in ((local, "local-edit"), (remote, "remote-edit")):
                if Path(path) == remote / name / "second" and name not in edited:
                    first = base / name / "first"
                    stamp = first.stat().st_mtime_ns
                    first.write_bytes(b"edit")
                    os.utime(first, ns=(stamp, stamp))
                    edited.add(name)
            return super().ftp_RETR(path)

    server = FTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
    thread.start()
    try:
        # GIO requires HOME and its Trash directory on the same mount.
        # Keep the compiler's package store available in the private home.
        cache = os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache"))
        env = dict(os.environ, HOME=str(root), XDG_CACHE_HOME=cache,
                   MIFTP_CUT_REVIEW_PORT=str(server.socket.getsockname()[1]),
                   MIFTP_CUT_REVIEW_ROOT=str(local), BLOOD_NO_VERDICT_CACHE="1",
                   XDG_DATA_HOME=str(root / "xdg"), GIO_USE_VFS="local",
                   DBUS_SESSION_BUS_ADDRESS="disabled:")
        result = subprocess.run(["blood", "test", "-k", "Cut review"], env=env,
                                cwd=Path(__file__).resolve().parents[1], timeout=120)
        assert edited == {"local-edit", "remote-edit", "chain", "paste-copy", "paste-move",
                          "last-check", "short-read", "remote-final", "redirect-leaf", "late-link", *redirected, *saved, *changed_sources, *swapped}, edited
        damaged = []
        for name in swapped:
            file = remote / name / "tree/.new"
            if not file.exists() or file.read_bytes() != b"keep" or file.stat().st_mode & 0o777 != 0o640:
                damaged.append(file.relative_to(remote))
            assert (remote / name / "archive/old").read_bytes() == b"old"
        for name in saved:
            file = saved_file(name)
            content = {"late-mode": b"edit", "late-cli": b"data"}.get(name, b"late save")
            mode = 0o600 if name == "late-cli" else 0o640
            if not file.exists() or file.read_bytes() != content or file.stat().st_mode & 0o777 != mode:
                damaged.append(file.relative_to(remote))
        for name in (*redirected, "redirect-leaf"):
            for child in ("original", "unrelated"):
                file = remote / name / child / ".hidden"
                if name == "redirect-leaf" and child == "original":
                    file = remote / name / "tree/original"
                if not file.exists() or file.read_bytes() != b"keep" or file.stat().st_mode & 0o777 != 0o640:
                    damaged.append(file.relative_to(remote))
        for name, read_count in group_reads.items():
            assert read_count == 2, (name, read_count)
            original = local / name / "tree/sub/two"
            if name in ("group-clean", "group-extra"):
                assert not original.exists() and (remote / name / "tree/sub/two").read_bytes() == b"two"
            else:
                assert original.is_file() and original.read_bytes() == b"two", name
        assert (remote / "group-extra/tree/previous").read_bytes() == b"existing"
        assert (remote / "group-late/tree/sub/two").read_bytes() == b"new"
        assert (remote / "group-same/tree/sub/two").read_bytes() == b"new"
        assert (remote / "group-link/tree/sub/two").is_symlink()
        assert (remote / "late-link/file").is_symlink()
        assert (remote / "late-link/original").read_bytes() == b"data"
        for name in facts:
            for leaf in files:
                assert (local / name / leaf).read_text() == leaf
                assert not (remote / name / leaf).exists(), (name, leaf)
        for leaf in stale:
            file = consent / leaf
            if not file.exists() or file.read_bytes() != b"keep" or file.stat().st_mode & 0o777 != 0o640:
                damaged.append(file.relative_to(remote))
        assert not (consent / "clean").exists()
        assert (trash / ".target").read_bytes() == b"stay"
        assert not (trash / "link").is_symlink() and not (trash / "file").exists()
        assert (root / "xdg/Trash/files/link").is_symlink()
        assert (root / "xdg/Trash/files/file").read_bytes() == b"discard"
        for name in changed_sources:
            folder = remote / name
            assert (folder / "dst/first").read_text() == "first", name
            if (folder / "dst/second").exists():
                damaged.append((folder / "dst/second").relative_to(remote))
            else:
                assert (folder / "src/second").read_text() == "edited"
        assert (remote / "clean-copy/dst/second").read_text() == "second"
        for name in acknowledged:
            item = remote / name / "src/item"
            if name in ack_files:
                assert item.read_bytes() == b"keep"
            else:
                assert (item / "nested/.hidden").read_bytes() == b"keep"
                assert (item / "nested/empty").is_dir()
        assert (remote / "ack-clean/dst/item/nested/.hidden").read_bytes() == b"keep"
        assert (remote / "ack-clean/dst/item/nested/empty").is_dir()
        assert (remote / "ack-clean/dst/item/nested/水").read_bytes() == b""
        assert (remote / "ack-verify-file/dst/item").read_bytes() == b"bad!"
        assert (remote / "ack-verify-tree/dst/item/nested/.hidden").read_bytes() == b"bad!"
        assert copy_changes == {"ack-redirect", "ack-verify-empty-link", "ack-verify-late", "ack-verify-same",
                                "late-destination", "late-local", "late-destination-same", "late-remote-same"}, copy_changes
        assert (remote / "ack-redirect/saved/item/nested/.hidden").read_bytes() == b"keep"
        assert (remote / "ack-verify-empty-link/saved").is_dir()
        assert (remote / "ack-verify-late/dst/item").read_bytes() == b"edit"
        assert (remote / "late-destination/file").read_bytes() == b"edit"
        assert (local / "late-destination/file").read_bytes() == b"data"
        assert (local / "late-local/file").read_bytes() == b"edit"
        assert (remote / "late-local/file").read_bytes() == b"data"
        assert (remote / "ack-verify-same/dst/item").read_bytes() == b"edit"
        assert (remote / "relay-same/saved").read_bytes() == b"keep"
        for name in ("late-destination-same", "late-remote-same"):
            assert (local / name / "file").read_bytes() == b"data"
            assert (remote / name / "file").read_bytes() == b"edit"
        assert relayed == set(relay_changes), relayed
        for name in relay_changes:
            file = remote / name / "dst/item/nested/.data"
            if file.exists():
                damaged.append((file.relative_to(remote), file.read_bytes()))
        assert (remote / "relay-folder/saved/.data").read_bytes() == b"keep"
        assert (remote / "relay-leaf/saved").read_bytes() == b"keep"
        for name in ("relay-late", "relay-save"):
            assert (remote / name / "src/item/nested/.data").read_bytes() == b"edit"
        for name in ("relay-target", "relay-upload"):
            assert (remote / name / "src/item/nested/.data").read_bytes() == b"keep"
        assert (remote / "relay-clean/dst/item/nested/.data").read_bytes() == b"keep"
        assert (remote / "relay-mixed/dst/item/nested/.data").read_bytes() == b"keep"
        assert (remote / "relay-clean/dst/item/nested/.data").stat().st_mtime == 1600000000
        assert (remote / "relay-clean/dst/item/nested/empty").is_dir()
        assert (remote / "relay-zero/dst/item/nested/.data").read_bytes() == b""
        assert not damaged, damaged
        assert (remote / "rename/changed").read_bytes() == b"replacement"
        assert not (remote / "rename/result").exists()
        assert (remote / "rename/renamed").read_bytes() == b"data"
        assert contradiction.read_bytes() == b"keep"
        assert contradiction.stat().st_mode & 0o777 == 0o600
        assert targeted == set(machine_views), targeted
        for name in ("dos-view", "legacy-view", *machine_views):
            assert (remote / name / ".work").stat().st_mode & 0o777 == 0o600, name
        for name in ("clean-delete", "clean-cli"):
            assert not (remote / name / "tree").exists()
        assert (remote / "clean-mode/tree/.hidden").stat().st_mode & 0o777 == 0o700
        assert (local / "remote-final/file").read_bytes() == b"data"
        assert (remote / "remote-final/file").read_bytes() == b"edit"
        assert (local / "last-check/file").read_bytes() == b"edit"
        assert (remote / "last-check/file").read_bytes() == b"data"
        assert (local / "short-read/file").read_bytes() == b"data"
        assert (remote / "short-read/file").read_bytes() == b"data and more"
        pasted = {name: (remote / name / "dst/second").read_text()
                  for name in ("paste-copy", "paste-move")}
        assert pasted == {"paste-copy": "late", "paste-move": "late"}, pasted
        for name in pasted:
            folder = remote / name
            assert (folder / "dst/first").read_text() == "first", name
            assert (folder / "src/second").read_text() == "second", name
            assert not any(p.name.startswith(".miftp-") for p in (folder / "dst").iterdir())
        assert (remote / "original/first").read_bytes() == b"first"
        assert (remote / "replacement/first").read_bytes() == b"first"
        for base, name in ((local, "local-edit"), (remote, "remote-edit")):
            assert (base / name / "first").read_bytes() == b"edit"
        assert (remote / "cancel/stop").read_bytes() == b"stop"
        assert (remote / "cancel/ready").read_bytes() == b"ready"
        for name in ("blocked", "link-up", "link-down", "clean-up", "clean-down"):
            source, target = (local, remote) if name.endswith("-up") else (remote, local)
            original = source / name / "folder"
            if name.startswith("clean-"):
                assert not original.exists(), name
                assert (target / name / "folder/inner/data").read_bytes() == b"data"
                assert (target / name / "folder/inner/empty").is_dir()
            else:
                assert (original / "inner/data").read_bytes() == b"data"
        result.check_returncode()
    finally:
        server.close_all()
        thread.join(2)


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    scratchdir = Path(__file__).resolve().parents[1] / "build/.blood"
    scratchdir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="miftp-cut-review-", dir=scratchdir) as scratch:
        run(Path(scratch))
