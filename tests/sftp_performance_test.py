#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Time complete SFTP CLI transfers against a private loopback AsyncSSH server."""

import argparse
import asyncio
from collections import Counter, deque
from contextlib import asynccontextmanager
import errno
import hashlib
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


async def together(*coroutines):
    tasks = [asyncio.create_task(coro) for coro in coroutines]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def pipe(reader, writer, latency):
    # Schedule each chunk on arrival. Sleeping once per write would
    # serialize traffic and hide the benefit of concurrent SFTP requests.
    pending = asyncio.Queue(64)
    loop = asyncio.get_running_loop()

    async def receive():
        while True:
            data = await reader.read(65536)
            await pending.put((loop.time() + latency, data))
            if not data:
                return

    async def send():
        while True:
            due, data = await pending.get()
            if due > loop.time():
                await asyncio.sleep(due - loop.time())
            if not data:
                try:
                    writer.write_eof()
                except OSError as error:
                    # The SSH server may have closed both halves already.
                    if error.errno != errno.ENOTCONN:
                        raise
                break
            writer.write(data)
            await writer.drain()

    await together(receive(), send())


@asynccontextmanager
async def delayed_port(port, rtt):
    if not rtt:
        yield port
        return

    tasks = set()

    async def relay(reader, writer):
        tasks.add(asyncio.current_task())
        peer = None
        try:
            source, peer = await asyncio.open_connection(HOST, port)
            await together(pipe(reader, peer, rtt / 2000), pipe(source, writer, rtt / 2000))
        except ConnectionError:
            pass
        finally:
            writer.close()
            if peer is not None:
                peer.close()
            tasks.discard(asyncio.current_task())

    try:
        async with await asyncio.start_server(relay, HOST, 0) as proxy:
            yield proxy.sockets[0].getsockname()[1]
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def trial(opts, root, binary, direction):
    source, target = root / "source", root / "target"
    server_root = source if direction == "download" else target
    target.mkdir()
    folder = source / "data"
    folder.mkdir(parents=True)
    files = {}

    def payload(index):
        # Use distinct bytes at different offsets. A repeated 256-byte
        # sequence can miss reordered blocks in a pipelined large read.
        return hashlib.shake_256(str(index).encode()).digest(opts.size)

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
            # Count arrivals on this session within one added round trip.
            if opts.rtt:
                if not hasattr(self, "recent_reads"):
                    self.recent_reads = deque()
                now = time.monotonic()
                while self.recent_reads and self.recent_reads[0] <= now - opts.rtt / 1000:
                    self.recent_reads.popleft()
                self.recent_reads.append(now)
                stats["peak_reads_per_rtt"] = max(stats["peak_reads_per_rtt"], len(self.recent_reads))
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
    ) as server, delayed_port(server.get_port(), opts.rtt) as port:
        hosts = root / "known_hosts"
        hosts.write_bytes(f"[{HOST}]:{port} ".encode() + host_key.export_public_key())
        if opts.streams:
            paths = [folder / "file-0", "/"]
        else:
            paths = ["/data", target] if direction == "download" else [folder, "/"]
        settings = ["-s", str(opts.streams)] if opts.streams else ["--no-turbo"]
        args = [binary.resolve(), "--sftp", "--known-hosts", hosts, "-H", HOST, "-P", str(port), "-u", USER,
                "-p", PASSWORD, "-j", str(opts.workers), "-q", "--fixed-workers", *settings, "--retries", "0",
                *(["--verify"] if opts.verify else []),
                *(["--download-limit", str(opts.download_limit)] if opts.download_limit else []), direction, *paths]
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
    dest = target if opts.streams else target / "data"
    assert list(target.iterdir()) == [dest / "file-0" if opts.streams else dest]
    assert {str(x.relative_to(dest)) for x in dest.rglob("*") if x.is_file()} == set(files)
    for name, index in files.items():
        path = dest / name
        assert not path.is_symlink() and path.read_bytes() == payload(index), path
        assert int(path.stat().st_mtime) == STAMP, path
        if opts.private:
            assert path.stat().st_mode & 0o777 == 0o600, path
    streams = opts.files * (2 if opts.verify else 1)
    if opts.streams:
        assert streams <= stats["opens"] == stats["closes"] <= streams + opts.streams - 1, stats
        assert 1 <= stats["sessions"] <= min(opts.workers, opts.streams), stats
    else:
        assert stats["opens"] == stats["closes"] == streams, stats
        assert 1 <= stats["sessions"] <= opts.workers + 1, stats
    return dict(binary=str(binary), direction=direction, files=opts.files, size=opts.size, workers=opts.workers,
                folders=opts.folders, streams=opts.streams, delay=opts.delay, rtt=opts.rtt, verify=opts.verify, private=opts.private,
                download_limit=opts.download_limit,
                wall=round(wall, 6), server_cpu=round(server_cpu, 6), **stats)


async def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("binaries", nargs="+", type=Path)
    ap.add_argument("--direction", choices=["download", "upload"])
    ap.add_argument("--files", type=int, default=100)
    ap.add_argument("--size", type=int, default=8192)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--streams", type=int, choices=range(1, 33), metavar="N",
                    help="Upload one file directly with up to N streams (1–32). The default tests folders.")
    ap.add_argument("--folders", type=int, default=0)
    ap.add_argument("--delay", type=float, default=0, help="Milliseconds added to each LSTAT and OPEN")
    ap.add_argument("--rtt", type=float, default=0, help="Round-trip milliseconds added to the SSH stream")
    ap.add_argument("--download-limit", type=int, default=0, help="MiFTP download limit in KiB/s")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--private", action="store_true", help="Upload mode 0600 files and check destination modes")
    opts = ap.parse_args()
    if opts.download_limit < 0:
        ap.error("--download-limit cannot be negative")
    if opts.streams and (opts.direction != "upload" or opts.files != 1 or opts.folders):
        ap.error("--streams requires --direction upload --files 1 without subfolders")
    if opts.private and opts.direction != "upload":
        ap.error("--private requires --direction upload")
    if opts.files < 1 or min(opts.size, opts.folders, opts.delay, opts.rtt) < 0 or opts.runs < 1 or not 1 <= opts.workers <= 128:
        ap.error("Check file count, size, folder count, delay, RTT, runs and worker limit")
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
