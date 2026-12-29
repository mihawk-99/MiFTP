#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Compare desktop SFTP transfers with fresh settings on an isolated display."""

import asyncio
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

import asyncssh

from performance_test import (MIB, filezilla, large_fixture, latency_probe, loaded_latency,
                              private_loopback, same_bytes, start_folder, start_miftp, wait)
from sftp_performance_test import delayed_port

HOST = "127.0.0.1"
STAMP = 1612325106


def command(home, local, client, key, port, workers, verify):
    if client == "FileZilla":
        cmd = filezilla(home, local, port, workers)
        blob = key.decode("ascii").split()[1]
        (home / ".config/filezilla/hostkeys.xml").write_text(
            f'<FileZilla3><Server Host="{HOST}" Port="{port}"><Hostkey>{blob}</Hostkey></Server></FileZilla3>')
        cmd[-1] = f"sftp://bench:temporary@{HOST}:{port}/"
        return cmd
    hosts = home / "known_hosts"
    hosts.write_bytes(f"[{HOST}]:{port} ".encode() + key)
    executable = home / "miftp"
    shutil.copy2(Path("/clients") / client, executable)
    (home / "assets").symlink_to("/clients/assets")
    return [str(executable), "--sftp", "-H", HOST, "-P", str(port), "-u", "bench", "-p", "temporary",
            "--known-hosts", str(hosts), "--retries", "0", "-j", str(workers), "-s", str(workers),
            *(["--verify"] if verify else []), "gui", "/"]


def desktop(home, local, target, cmd, size, upload, fz, stats):
    env = dict(os.environ, HOME=str(home if fz else local), XDG_CONFIG_HOME=str(home / ".config"),
               XDG_CACHE_HOME=str(home / ".cache"), XDG_DATA_HOME=str(home / ".local/share"))
    child = subprocess.Popen(cmd, env=env, cwd=local)

    def listed():
        if not stats["lists"]:
            return False
        # The reply still has to reach and populate the desktop.
        time.sleep(1.25)
        return True

    status = home / ".config/miftp/queue.json"

    def outcome():
        try:
            queue = json.loads(status.read_bytes())
            return queue["rows"][0]["outcome"] if len(queue["rows"]) == 1 else None
        except (OSError, KeyError, json.JSONDecodeError):
            return None

    def complete():
        try:
            st = target.stat()
            return st.st_size == size and int(st.st_mtime) == STAMP
        except FileNotFoundError:
            return False

    try:
        pressed = start_folder(child, listed, upload, True) if fz else start_miftp(child, listed, upload)
        wait(child, lambda: stats["read"] or stats["written"], 45)
        wait(child, complete, max(140, size / MIB * 2), .002)
        ready = time.perf_counter()
        timing = dict(ready_s=round(ready - pressed, 6))
        if not fz:
            result = wait(child, outcome, 10)
            if result != 1:
                raise AssertionError(f"Expected one successful queue row, got outcome {result}")
            timing["action_queue_s"] = round(time.perf_counter() - pressed, 6)
        time.sleep(.25)
        return timing
    finally:
        if child.poll() is None:
            child.terminate()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


async def trial(root, client, size, rtt, workers, verify, upload):
    stats = Counter()
    times = {}
    home, local, remote = root / "home", root / "local", root / "remote"
    for folder in (home, local, remote):
        folder.mkdir()
    source, target = (local, remote) if upload else (remote, local)
    large_fixture(source / "payload", size)
    os.utime(source / "payload", (STAMP, STAMP))

    class Server(asyncssh.SSHServer):
        def password_auth_supported(self):
            return True

        def validate_password(self, user, password):
            stats["logins"] += 1
            return user == "bench" and password == "temporary"

    class Files(asyncssh.SFTPServer):
        async def scandir(self, path):
            async for name in super().scandir(path):
                yield name
            stats["lists"] += 1

        def write(self, handle, offset, block):
            if not hasattr(self, "uploaded"):
                self.uploaded = True
                stats["writers"] += 1
            amount = super().write(handle, offset, block)
            times.setdefault("first", time.perf_counter())
            times["last"] = time.perf_counter()
            stats["written"] += amount
            return amount

        def read(self, handle, offset, size):
            block = super().read(handle, offset, size)
            if block:
                times.setdefault("first", time.perf_counter())
                times["last"] = time.perf_counter()
            stats["read"] += len(block)
            return block

    fz = client == "FileZilla"
    host = asyncssh.generate_private_key("ssh-ed25519")
    async with await asyncssh.create_server(
        Server, HOST, 0, server_host_keys=[host],
        sftp_factory=lambda ch: Files(ch, chroot=os.fsencode(remote)),
    ) as server, delayed_port(server.get_port(), rtt) as port:
        cmd = command(home, local, client, host.export_public_key(), port, workers, verify)
        timing = await asyncio.to_thread(desktop, home, local, target / "payload", cmd, size, upload, fz, stats)
    if list(target.iterdir()) != [target / "payload"] or not same_bytes(source / "payload", target / "payload"):
        raise AssertionError("Destination contents differ")
    if stats["written"] != (size if upload else 0) or stats["read"] != (size if verify or not upload else 0):
        raise AssertionError(f"Unexpected SFTP byte count {stats}")
    return dict(client=client, case="sftp-large-file", direction="upload" if upload else "download",
                size=size, relay_rtt_ms=rtt, workers=workers, verify=verify, **timing, **stats), times


def measure(root, opts, client, direction):
    private_loopback()
    size = (opts.get("large_mib") or 128) * MIB + 11
    with latency_probe(opts["probe_rtt"]) as samples:
        record, times = asyncio.run(trial(root, client, size, opts["sftp_rtt"], opts["workers"], opts["verify"],
                                         direction == "upload"))
    if opts["probe_rtt"]:
        record.update(loaded_latency(samples, times["first"], times["last"]))
    return record
