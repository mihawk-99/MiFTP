#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Time complete SFTP CLI transfers against a private loopback AsyncSSH server."""

import argparse
import asyncio
from collections import Counter
import json
import os
from pathlib import Path
import statistics
import tempfile
import time

import asyncssh

HOST = "127.0.0.1"
USER = "loopback"
PASSWORD = "loopback-only"
STAMP = 1612325106


async def trial(opts, root, binary, direction):
    source, target = root / "source", root / "target"
    server_root = source if direction == "download" else target
    target.mkdir()
    folder = source / "data"
    folder.mkdir(parents=True)
    files = {}
    seed = bytes(range(256)) * ((opts.size + 255) // 256)

    def payload(index):
        return (str(index).encode() + seed)[:opts.size]

    for i in range(opts.files):
        name = f"{i % opts.folders}/file-{i}" if opts.folders else f"file-{i}"
        files[name] = i
        path = folder / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(payload(i))
        if opts.private:
            path.chmod(0o600)
        os.utime(path, (STAMP, STAMP))
    stats = Counter(chmods=0)

    class Server(asyncssh.SSHServer):
        def password_auth_supported(self):
            return True

        def validate_password(self, username, password):
            stats["sessions"] += 1
            return username == USER and password == PASSWORD

    class Files(asyncssh.SFTPServer):
        def read(self, file_obj, offset, size):
            stats["reads"] += 1
            stats["requested"] += size
            return super().read(file_obj, offset, size)

        def write(self, file_obj, offset, data):
            stats["writes"] += 1
            return super().write(file_obj, offset, data)

        def close(self, file_obj):
            stats["closes"] += 1
            return super().close(file_obj)

        async def lstat(self, path):
            stats["lookups"] += 1
            if opts.delay:
                await asyncio.sleep(opts.delay / 1000)
            return super().lstat(path)

        def setstat(self, path, attrs):
            if attrs.permissions is not None:
                stats["chmods"] += 1
            return super().setstat(path, attrs)

        async def open(self, path, pflags, attrs):
            stats["opens"] += 1
            if opts.delay:
                await asyncio.sleep(opts.delay / 1000)
            return super().open(path, pflags, attrs)

    host_key = asyncssh.generate_private_key("ssh-ed25519")
    async with await asyncssh.create_server(
        Server, HOST, 0, server_host_keys=[host_key],
        sftp_factory=lambda ch: Files(ch, chroot=os.fsencode(server_root)),
    ) as server:
        port = server.get_port()
        hosts = root / "known_hosts"
        hosts.write_bytes(f"[{HOST}]:{port} ".encode() + host_key.export_public_key())
        paths = ["/data", target] if direction == "download" else [folder, "/"]
        args = [binary.resolve(), "--sftp", "--known-hosts", hosts, "-H", HOST, "-P", str(port), "-u", USER,
                "-p", PASSWORD, "-j", str(opts.workers), "-q", "--fixed-workers", "--no-turbo", "--retries", "0",
                *(["--verify"] if opts.verify else []), direction, *paths]
        start_cpu = time.process_time()
        start = time.monotonic()
        p = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(p.communicate(), 120)
        finally:
            if p.returncode is None:
                p.kill()
                await p.wait()
        wall = time.monotonic() - start
        server_cpu = time.process_time() - start_cpu
        assert not p.returncode, (p.returncode, out[-1000:], err[-1000:])
    dest = target / "data"
    assert list(target.iterdir()) == [dest]
    assert {str(x.relative_to(dest)) for x in dest.rglob("*") if x.is_file()} == set(files)
    for name, index in files.items():
        path = dest / name
        assert not path.is_symlink() and path.read_bytes() == payload(index), path
        assert int(path.stat().st_mtime) == STAMP, path
        if opts.private:
            assert path.stat().st_mode & 0o777 == 0o600, path
    streams = opts.files * (2 if opts.verify else 1)
    assert stats["opens"] == stats["closes"] == streams, stats
    assert 1 <= stats["sessions"] <= opts.workers + 1, stats
    return dict(binary=str(binary), direction=direction, files=opts.files, size=opts.size, workers=opts.workers,
                folders=opts.folders, delay=opts.delay, verify=opts.verify, private=opts.private,
                wall=round(wall, 6), server_cpu=round(server_cpu, 6), **stats)


async def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("binaries", nargs="+", type=Path)
    ap.add_argument("--direction", choices=["download", "upload"])
    ap.add_argument("--files", type=int, default=100)
    ap.add_argument("--size", type=int, default=8192)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--folders", type=int, default=0)
    ap.add_argument("--delay", type=float, default=0, help="Milliseconds added to each LSTAT and OPEN")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--private", action="store_true", help="Upload mode 0600 files and check destination modes")
    opts = ap.parse_args()
    if opts.private and opts.direction != "upload":
        ap.error("--private requires --direction upload")
    if opts.files < 1 or min(opts.size, opts.folders, opts.delay) < 0 or opts.runs < 1 or not 1 <= opts.workers <= 128:
        ap.error("Check file count, size, folder count, delay, runs and worker limit")
    for direction in ([opts.direction] if opts.direction else ["download", "upload"]):
        times = {b: [] for b in opts.binaries}
        for run in range(opts.runs):
            i = run % len(opts.binaries)
            for binary in opts.binaries[i:] + opts.binaries[:i]:
                with tempfile.TemporaryDirectory(prefix="miftp-sftp-") as directory:
                    result = await trial(opts, Path(directory), binary, direction)
                    times[binary].append(result["wall"])
                    print(json.dumps(result), flush=True)
        for binary, results in times.items():
            median = statistics.median(results)
            print(json.dumps(dict(binary=str(binary), direction=direction, median=median)), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
