#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the real desktop queue on a large tree, including history on disk.

Use a loopback-only build of ftpsrv-posix.elf as in e2e_test.py. All user
settings, files, transfer history and server paths use the temporary tree.
"""

import argparse
from collections import deque
import hashlib
from itertools import islice
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

from e2e_test import FTPSRV_BIN, MIFTP_BIN, free_port, wait_port


def stop(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
            raise


def name(i, flat):
    if flat:
        return f"{i:07d}.txt"
    return f"{i // 500:04d}/{i:07d}.txt"


def content(i):
    return f"MiFTP small-file test {i}\n".encode()


def check_tree(tree, count, flat):
    def failed(error):
        raise error

    seen = 0
    assert tree.is_dir() and not tree.is_symlink()
    for parent, directories, files in os.walk(tree, onerror=failed):
        assert not any((Path(parent) / name).is_symlink() for name in directories)
        for leaf in files:
            item = Path(parent) / leaf
            i = int(item.stem)
            assert 0 <= i < count and item == tree / name(i, flat)
            assert not item.is_symlink() and item.read_bytes() == content(i), item
            seen += 1
    assert seen == count, (seen, count)


MANIFEST_LIMIT = 268_435_456
PAGE_ROWS = 512


def write_paged_queue(journal, rows):
    parts = journal.with_suffix(".json.parts")
    parts.mkdir(parents=True)
    pages = []
    total_bytes = 0
    source = iter(rows)
    while batch := list(islice(source, PAGE_ROWS)):
        data = json.dumps(batch, separators=(",", ":")).encode()
        key = hashlib.sha256(data).hexdigest()
        (parts / key).write_bytes(data)
        pages.append(key)
        total_bytes += len(data)
    manifest = json.dumps(dict(pages=pages, version=2, paused=False, rows=[]))
    journal.write_text(manifest)
    return len(pages), total_bytes + len(manifest)


def write_fixture(journal, row, count, flat):
    def item(i):
        return dict(row, local=row["local"] + "/" + name(i, True),
                    remote=row["remote"] + "/" + name(i, True), size=len(content(i)))

    if flat:
        # Keep the v1 workload where it fits. The last index has the
        # longest name and size. Include the default JSON separators.
        header = len(json.dumps(dict(version=1, paused=False, rows=[])))
        if header + count * (len(json.dumps(item(count - 1))) + 2) > MANIFEST_LIMIT:
            write_paged_queue(journal, (item(i) for i in range(count)))
            return
        items = [item(i) for i in range(count)]
    else:
        items = [row]
    journal.write_text(json.dumps(dict(version=1, paused=False, rows=items)))


def page(path, key):
    data = (path.with_suffix(".json.parts") / key).read_bytes()
    assert hashlib.sha256(data).hexdigest() == key
    return json.loads(data)


def read_queue(path, children=False):
    manifest = json.loads(path.read_text())
    rows = manifest["rows"]
    for key in manifest.get("pages", []):
        rows.extend(page(path, key))
    if children:
        for row in rows:
            for key in row.get("parts", []):
                row["children"].extend(page(path, key))
    return rows


def finished(journal, expected):
    # Do not repeatedly deserialize the whole history while timing a transfer.
    # Rows in the first unfinished page are enough to keep waiting.
    manifest = json.loads(journal.read_bytes())
    if any(not row["outcome"] for row in manifest["rows"]):
        return False
    count = len(manifest["rows"])
    for key in manifest.get("pages", []):
        batch = page(journal, key)
        if any(not r["outcome"] for r in batch):
            return False
        count += len(batch)
    return count == expected


def check_pages(journal, rows):
    manifest = json.loads(journal.read_bytes())
    active = set(manifest.get("pages", []))
    for row in rows:
        active.update(row.get("parts", []))
    folder = journal.with_suffix(".json.parts")
    actual = {item.name for item in folder.iterdir()} if folder.exists() else set()
    assert actual == active, ("orphaned or missing queue pages", len(actual - active), len(active - actual))
    return len(active), journal.stat().st_size + sum((folder / key).stat().st_size for key in active)


def history_entries(journal, inline, keys):
    # The desktop accepts either inline entries or nonempty bounded pages.
    # Stream the latter without retaining a million dictionaries at once.
    assert isinstance(inline, list) and isinstance(keys, list) and not (inline and keys)
    yield from inline
    for key in keys:
        batch = page(journal, key)
        assert isinstance(batch, list) and 1 <= len(batch) <= PAGE_ROWS, key
        yield from batch
        del batch


def check_history(journal, count, flat, recovery=False, *, fixture=None):
    def check_endpoints(row, suffix):
        if fixture is not None:
            for field in ("host", "port", "user", "protocol", "upload"):
                assert row[field] == fixture[field], (field, row[field], fixture[field])
            for field in ("local", "remote"):
                assert row[field] == fixture[field] + suffix, (field, row[field], fixture[field] + suffix)

    manifest = json.loads(journal.read_bytes())
    keys = manifest.get("pages", [])
    files = history_entries(journal, manifest["rows"], keys)
    folders, parts = [], []
    if not flat:
        folders = list(islice(files, 2))
        assert len(folders) == 1
        folder = folders[0]
        assert folder["outcome"] == 1 and not folder.get("incomplete_scan"), folder.get("reason")
        assert not folder.get("remaining_dirs")
        check_endpoints(folder, "")
        parts = folder.get("parts", [])
        files = history_entries(journal, folder.get("children", []), parts)
    assert manifest["version"] == (2 if keys or parts else 1)
    seen = bytearray(count)
    for file in files:
        leaf = file["remote"].rsplit("/", 1)[-1] if flat else file["name"]
        assert file["outcome"] == 1 or (recovery and file["outcome"] == 2), (leaf, file.get("reason") or file.get("error"))
        i = int(leaf.rsplit("/", 1)[-1].split(".", 1)[0])
        assert 0 <= i < count and leaf == name(i, flat) and not seen[i], leaf
        assert file["size"] == len(content(i)), (leaf, file["size"])
        if flat:
            assert not file.get("parts") and not file.get("children") and not file.get("remaining_dirs"), leaf
            check_endpoints(file, "/" + leaf)
        seen[i] = 1
    assert all(seen), seen.count(0)
    return check_pages(journal, folders)


def ui_metrics(path, launch_ns):
    result = []
    first = None
    for line in path.read_text().splitlines():
        if line.startswith("first "):
            assert first is None
            first = (int(line.split()[1]) - launch_ns) / 1e6
            continue
        queued, dispatched, drawn = map(int, line.split())
        assert queued <= dispatched <= drawn
        result.append(((dispatched - queued) / 1e6, (drawn - queued) / 1e6, queued / 1e9))
    assert result, "No completed UI samples. Try a longer run."
    assert first is not None and first >= 0, "No first frame"
    pairs = [f"first frame {first:.1f} ms"]
    for i, title in enumerate(("dispatch", "frame")):
        values = sorted(x[i] for x in result)
        median, tail = [values[math.ceil(len(values) * p) - 1] for p in (.5, .95)]
        peak = max(result, key=lambda sample: sample[i])
        pairs.append(f"{title} p50/p95/max {median:.1f}/{tail:.1f}/{peak[i]:.1f} ms at {peak[2]:.3f} s")
    pairs.append(f"{sum(frame > 100 for _, frame, _ in result)}/{len(result)} frames over 100 ms")
    return f"UI ({len(result)} samples) " + ", ".join(pairs)


class Usage:
    def __init__(self, pid, start):
        self.proc = Path(f"/proc/{pid}")
        self.ticks = os.sysconf("SC_CLK_TCK")
        self.peak = self.peak_cpu = self.cpu = 0
        self.samples = deque([(start, 0)])

    def sample(self):
        for line in (self.proc / "status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                self.peak = max(self.peak, int(line.split()[1]))
        fields = (self.proc / "stat").read_text().rsplit(")", 1)[1].split()
        self.cpu = (int(fields[11]) + int(fields[12])) / self.ticks
        now = time.monotonic()
        self.samples.append((now, self.cpu))
        while len(self.samples) > 1 and now - self.samples[1][0] >= .5:
            self.samples.popleft()
        last, previous = self.samples[0]
        if now - last >= .5:
            self.peak_cpu = max(self.peak_cpu, (self.cpu - previous) * 100 / (now - last))

    def metrics(self, elapsed):
        peak = f"{self.peak_cpu:.0f}%" if elapsed >= .5 else "n/a"
        return (f"peak RSS {self.peak / 1024:.1f} MiB, CPU {self.cpu:.2f} s, "
                f"mean {100 * self.cpu / elapsed:.0f}%, peak {peak}")


def partial_checkpoint(journal, metadata, flat):
    # Avoid another full history scan on every progress update. The desktop
    # normally puts live rows first and finished rows last. Small queues may
    # span just one page or still use inline rows.
    completed = "Transfer completed before a partial checkpoint was observed. Try a larger workload."
    sample, keys = metadata["rows"], metadata.get("pages", [])
    undiscovered = False
    if not flat:
        folder, = history_entries(journal, sample, keys)
        if folder["outcome"]:
            raise AssertionError(completed)
        sample, keys = folder.get("children", []), folder.get("parts", [])
        undiscovered = bool(folder.get("remaining_dirs"))
    if keys:
        sample = sample + page(journal, keys[0])
    if len(keys) > 1:
        sample.extend(page(journal, keys[-1]))
    success = any(item["outcome"] == 1 for item in sample)
    if undiscovered or any(item["outcome"] == 0 for item in sample):
        return success
    for key in keys[1:-1]:
        batch = page(journal, key)
        success = success or any(item["outcome"] == 1 for item in batch)
        if any(item["outcome"] == 0 for item in batch):
            return success
    if flat:
        raise AssertionError(completed)
    return False


def interrupt_transfer(command, env, journal, flat, timeout):
    # Kill only this disposable client, after a checkpoint has real results
    # while other files remain pending. The timed run starts on relaunch.
    original = dict(env)
    original.pop("MIFTP_SCALE_FD", None)
    last = journal.stat().st_mtime_ns
    child = subprocess.Popen(command, env=original)
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            assert child.poll() is None, child.returncode
            time.sleep(.05)
            stamp = journal.stat().st_mtime_ns
            if stamp == last:
                continue
            last = stamp
            metadata = json.loads(journal.read_bytes())
            try:
                if not partial_checkpoint(journal, metadata, flat):
                    continue
            except FileNotFoundError:
                continue
            keys = metadata.get("pages", [])
            if not flat and metadata["rows"]:
                keys = metadata["rows"][0].get("parts", [])
            child.kill()
            assert child.wait(10) == -signal.SIGKILL
            print(f"Interrupted transfer after {len(keys):,} checkpoint pages")
            return
        raise AssertionError("No partial checkpoint observed. Try a larger workload.")
    finally:
        stop(child)


def seed_tree(local, remote, count, flat, direction):
    source = remote if direction == "download" else local
    for i in range(count):
        p = source / "tree" / name(i, flat)
        if i == 0 or (i % 500 == 0 and not flat):
            p.parent.mkdir(parents=True)
        p.write_bytes(content(i))


def run(root, port, count, workers, flat, binary=MIFTP_BIN, ui=False, timeout=600, crash=False, direction="both"):
    env = dict(os.environ, HOME=str(root),
               XDG_CACHE_HOME=str(root / "cache"), XDG_DATA_HOME=str(root / "data"),
               SDL_VIDEO_DRIVER="dummy", SDL_RENDER_DRIVER="software",
               MIFTP_REDUCED_MOTION="1", DBUS_SESSION_BUS_ADDRESS="disabled:",
               XDG_RUNTIME_DIR=str(root))
    if ui:
        env["MIFTP_SCALE_INTERVAL_MS"] = str(ui)
        helper = Path(__file__).with_name("scale_ui.c")
        library = root / "scale-ui.so"
        subprocess.run(["cc", "-O2", "-fPIC", "-shared", helper, "-o", library, "-ldl", "-lSDL3"], check=True)
        env["LD_PRELOAD"] = str(library)
    source, remote, dest = root / "local", root / "server", root / "download"
    for directory in source, remote, dest:
        directory.mkdir()
    print(f"Generating {count:,} files for {workers} simultaneous transfers")
    seed_tree(source, remote, count, flat, direction)
    directions = ("upload", "download") if direction == "both" else (direction,)
    for direction in directions:
        upload = direction == "upload"
        env.pop("MIFTP_SCALE_FD", None)
        # Each job has its own history. Replacing an earlier manifest by
        # hand would itself strand pages and mask the client's behavior.
        config = root / f"config-{direction}" / "miftp"
        config.mkdir(parents=True)
        journal = config / "queue.json"
        env["XDG_CONFIG_HOME"] = str(config.parent)
        target = (remote if upload else dest) / "tree"
        # Before a flat selection's next progress sample, Overwrite may
        # legitimately ask about a destination published just before SIGKILL.
        # Resume revalidates each such file without an interactive prompt.
        policy = "resume" if crash and flat else "overwrite"
        row = dict(host="127.0.0.1", port=port, user="anonymous", protocol="ftp",
                   upload=upload, local=str((source if upload else dest) / "tree"),
                   remote=str(remote / "tree"), size=0, priority=2, paused=False,
                   started=False, outcome=0, policy=policy)
        expected = count if flat else 1
        if flat:
            target.mkdir()
        write_fixture(journal, row, count, flat)
        verbose = os.environ.get("MIFTP_TEST_TRACE") == "1"
        command = [binary, "-H", "127.0.0.1", "-P", str(port), "-j", str(workers),
                   *(["-v"] if verbose else []), "--no-turbo", "gui", remote]
        if crash:
            print(f"Starting {direction} with {policy} policy")
            interrupt_transfer(command, env, journal, flat, timeout)
        modified = journal.stat().st_mtime_ns
        start = time.monotonic()
        trace = root / "protocol.log"
        samples = root / "ui.log"
        with trace.open("w") as log, samples.open("w") as events:
            if ui:
                env["MIFTP_SCALE_FD"] = str(events.fileno())
            launch_ns = time.monotonic_ns()
            child = subprocess.Popen(command, env=env, stderr=log,
                                     pass_fds=(events.fileno(),) if ui else ())
        usage = Usage(child.pid, start)
        report = start + 15
        try:
            while time.monotonic() - start < timeout:
                assert child.poll() is None, (direction, child.returncode)
                usage.sample()
                stamp = journal.stat().st_mtime_ns
                if stamp != modified:
                    modified = stamp
                    try:
                        done = finished(journal, expected)
                    except FileNotFoundError:
                        # A newer manifest superseded this one during the read.
                        modified = None
                        continue
                    if done:
                        usage.sample()
                        elapsed = time.monotonic() - start
                        break
                if time.monotonic() >= report:
                    tcp = next(line for line in Path("/proc/net/sockstat").read_text().splitlines() if line.startswith("TCP:")).split()
                    waiting = tcp[tcp.index("tw") + 1]
                    print(f"{direction} in progress, {int(report - start)} s, " +
                          usage.metrics(time.monotonic() - start) + f", network TIME_WAIT {waiting}")
                    report += 15
                time.sleep(.05)
            else:
                raise AssertionError(f"Timeout in desktop {direction}")
        finally:
            stop(child)
        try:
            pages, storage = check_history(journal, count, flat, crash, fixture=row)
        except AssertionError:
            if verbose:
                with trace.open() as log:
                    print([line.strip() for line in log if "Transfer failed:" in line][:5])
            raise
        check_tree(target, count, flat)
        speed = "since restart" if crash else f"including startup and history, {count / elapsed:,.0f} files/s"
        print(f"PASS {direction} {count:,} files, {elapsed:.2f} s {speed}, " + usage.metrics(elapsed) +
              f", history {storage / 1024**2:.1f} MiB in {pages} pages")
        if ui:
            print(direction, ui_metrics(samples, launch_ns))


def isolated(options):
    # A fresh user/network namespace gives each run its own loopback ports,
    # TIME_WAIT queue and filesystem view. Only the disposable tree is writable.
    repo = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="miftp-private-", dir=options.scratch) as folder:
        command = [
            "bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
            "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc", "--proc", "/proc", "--dev", "/dev",
            "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64",
            "--tmpfs", "/tmp", "--bind", Path(folder).resolve(), "/bench", "--chdir", "/bench",
            "--ro-bind", repo / "tests", "/tests", "--ro-bind", repo / "assets", "/clients/assets",
            "--ro-bind", options.binary.resolve(), "/clients/miftp",
            "--ro-bind", FTPSRV_BIN.resolve(), "/clients/ftpsrv-posix.elf",
            "--setenv", "PATH", "/usr/bin:/clients", "--setenv", "HOME", "/bench",
            "--setenv", "LANG", "C.UTF-8", "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
            "python3", "-u", "/tests/scale_test.py", "--binary", "/clients/miftp",
            "--files", str(options.files), "--workers", str(options.workers), "--direction", options.direction,
            "--timeout", str(options.timeout), "--scratch", "/bench",
            *(["--flat"] if options.flat else []), *(["--ui", str(options.ui)] if options.ui else []),
            *(["--crash"] if options.crash else []),
        ]
        subprocess.run(command, check=True)


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--files", type=int, default=5000)
    args.add_argument("--workers", type=int, default=16)
    args.add_argument("--direction", choices=("both", "upload", "download"), default="both",
                      help="Test one direction in isolation, or upload then download the same tree (default)")
    args.add_argument("--flat", action="store_true", help="One queue row for every selected file")
    args.add_argument("--crash", action="store_true", help="Kill the desktop at a partial checkpoint and verify recovery")
    args.add_argument("--isolated", action="store_true", help="Run in a private bubblewrap network and filesystem")
    args.add_argument("--binary", type=Path, default=MIFTP_BIN)
    args.add_argument("--scratch", type=Path, help="Parent of the private temporary tree")
    args.add_argument("--ui", nargs="?", const=200, type=int, choices=(50, 200),
                      help="Measure SDL redraw latency every 200 ms, or 50 ms for stress tests (Linux with cc and SDL3 headers)")
    args.add_argument("--timeout", type=int, default=600, help="Timeout per direction in seconds")
    options = args.parse_args()
    assert 1 <= options.files <= 1000000 and 1 <= options.workers <= 128 and options.timeout > 0
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    if options.isolated:
        isolated(options)
        raise SystemExit(0)
    with tempfile.TemporaryDirectory(prefix="miftp-scale-", dir=options.scratch) as folder:
        port = free_port()
        server = subprocess.Popen([FTPSRV_BIN, "-p", str(port)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            wait_port(port)
            run(Path(folder).resolve(), port, options.files, options.workers, options.flat,
                options.binary.resolve(), options.ui, options.timeout, options.crash, options.direction)
        finally:
            stop(server)
