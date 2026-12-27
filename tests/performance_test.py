#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Compare desktop FTP engines with a private network, filesystem, D-Bus and X11.

Run with --help for available workloads. See docs/benchmarks.md for methodology.
"""

import argparse
from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024 * 1024
# Number of files, bytes each, delay for each control command, per-connection bytes/s.
CASES = {"small": (300, 8192, 0, 0), "delay": (16, 8192, .04, 0),
         "limited": (1, 9 * MIB, 0, 4 * MIB), "smoke": (8, 4096, 0, 0)}


def run(*command, check=True):
    return subprocess.run(command, check=check, capture_output=True, text=True, timeout=8).stdout.strip()


def wait(child, predicate, timeout=20):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if child.poll() is not None:
            raise RuntimeError(f"Premature client exit {child.returncode}")
        value = predicate()
        if value:
            return value
        time.sleep(.02)
    raise TimeoutError(f"Client stalled after {timeout}s")


@contextmanager
def endpoint(remote, stats, delay, rate):
    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import FTPHandler, ThrottledDTPHandler
    from pyftpdlib.ioloop import IOLoop
    from pyftpdlib.servers import FTPServer, ThreadedFTPServer

    lock = threading.Lock()

    class Limited(ThrottledDTPHandler):
        read_limit = write_limit = rate

    class FTP(FTPHandler):
        authorizer = DummyAuthorizer()
        if rate:
            dtp_handler = Limited

        def ftp_CWD(self, path):
            # pyftpdlib briefly changes the process working directory for
            # this permission check. Concurrent CWDs must restore it in order.
            with lock:
                return super().ftp_CWD(path)

        def pre_process_command(self, line, cmd, arg):
            with lock:
                stats["commands"][cmd] += 1
                if cmd in ("RETR", "STOR"):
                    stats.setdefault("first", time.perf_counter())
                    stats["connections"].add(self.remote_port)
            # Each delayed session runs in its own thread so another client's
            # commands can still progress and the data socket stays ordered.
            if delay:
                time.sleep(delay)
            super().pre_process_command(line, cmd, arg)

        def done(self, filename):
            with lock:
                stats["last"] = time.perf_counter()
                stats["finished"] += 1

        on_file_received = on_file_sent = done

    FTP.authorizer.add_user("bench", "temporary", str(remote), perm="elradfmwMT")
    server_type = ThreadedFTPServer if delay else FTPServer
    server = server_type(("127.0.0.1", 0), FTP, ioloop=IOLoop())
    thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
    thread.start()
    try:
        yield server.socket.getsockname()[1]
    finally:
        server.close_all()
        thread.join(timeout=2)
        if thread.is_alive():
            raise RuntimeError("Private FTP server did not exit")


def filezilla(home, local, port, workers):
    config = home / ".config/filezilla"
    config.mkdir(parents=True)
    (config / "filezilla.xml").write_text(f"""<FileZilla3><Settings>
<Setting name="Greeting version">3.72.1</Setting>
<Setting name="Update Check">0</Setting>
<Setting name="Number of Transfers">{workers}</Setting>
<Setting name="Preserve timestamps">1</Setting>
<Setting name="Dir doubleclick action">1</Setting>
</Settings></FileZilla3>""")
    (config / "trustedcerts.xml").write_text(
        f'<FileZilla3><InsecureHosts><Host Port="{port}">127.0.0.1</Host></InsecureHosts></FileZilla3>')
    return ["filezilla", "-a", str(local), f"ftp://bench:temporary@127.0.0.1:{port}/"]


def start_folder(child, stats, upload):
    window = wait(child, lambda: run("xdotool", "search", "--onlyvisible", "--name",
                                     "FileZilla$", check=False)).splitlines()[-1]
    run("xdotool", "windowmove", window, "0", "0", "windowsize", window, "1250", "900",
        "windowfocus", window)
    wait(child, lambda: stats["commands"]["MLSD"] or stats["commands"]["LIST"])
    time.sleep(.35)
    # The source pane contains just the test folder and its parent marker.
    # End selects the last row and the configured default action starts it.
    run("xdotool", "mousemove", "180" if upload else "765", "525", "click", "1", "key", "End", "Return")


def miftp(client, home, local, port, workers, upload):
    config = home / ".config/miftp"
    config.mkdir(parents=True)
    row = dict(host="127.0.0.1", port=port, protocol="ftp", user="bench", local=str(local / "payload"),
               remote="/payload", upload=upload, size=0, priority=2, started=False, outcome=0,
               paused=False, verify=False, policy="overwrite")
    (config / "queue.json").write_text(json.dumps(dict(version=1, paused=False, rows=[row])))
    return [f"/clients/{client}", "-H", "127.0.0.1", "-P", str(port), "-u", "bench", "-p", "temporary",
            "-j", str(workers), "--fixed-workers", "--no-turbo", "--retries", "0", "gui", "/"]


def trial(root, client, case, workers, upload):
    home = root / "home"
    local, remote = home / "local", root / "ftp"
    local.mkdir(parents=True)
    remote.mkdir()
    env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"),
               XDG_CACHE_HOME=str(home / ".cache"), XDG_DATA_HOME=str(home / ".local/share"))
    count, size, delay, rate = CASES[case]
    source, target = (local, remote) if upload else (remote, local)
    (source / "payload").mkdir()
    for i in range(count):
        filename = source / f"payload/{i:06d}.bin"
        filename.write_bytes(hashlib.shake_256(str(i).encode()).digest(size))
        os.utime(filename, (1600000000 + i, 1600000000 + i))
    stats = dict(commands=Counter(), finished=0, connections=set())
    with endpoint(remote, stats, delay, rate) as port:
        fz = client == "FileZilla"
        cmd = filezilla(home, local, port, workers) if fz else miftp(client, home, local, port, workers, upload)
        child = subprocess.Popen(cmd, env=env, cwd=local)

        def complete():
            for i in range(count):
                try:
                    info = (target / f"payload/{i:06d}.bin").stat()
                except FileNotFoundError:
                    return False
                if info.st_size != size or int(info.st_mtime) != 1600000000 + i:
                    return False
            return True

        try:
            if fz:
                start_folder(child, stats, upload)
            wait(child, lambda: stats["finished"] >= count, 30)
            wait(child, complete, 5)
            if not fz:
                def outcome():
                    queue = json.loads((home / ".config/miftp/queue.json").read_bytes())
                    return queue["rows"][0]["outcome"] if queue["rows"] else None
                result = wait(child, outcome)
                if result != 1:
                    raise AssertionError(f"MiFTP desktop outcome {result}")
            time.sleep(.15)
        except Exception:
            print(client, case, stats, file=sys.stderr)
            if shutil.which("magick"):
                run("magick", "import", "-window", "root", "/out/failure.png", check=False)
            raise
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
    if stats["finished"] != count or stats["commands"]["RETR"] + stats["commands"]["STOR"] != count:
        raise AssertionError(f"Expected exactly one data transfer per file: {stats}")
    if len(stats["connections"]) > workers:
        raise AssertionError(f"Unexpected number of transfer sessions: {stats}")
    expected = {f"payload/{i:06d}.bin" for i in range(count)}
    if {p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()} != expected:
        raise AssertionError("Unexpected destination file list")
    for name in expected:
        if (source / name).read_bytes() != (target / name).read_bytes():
            raise AssertionError(f"Content mismatch: {name}")
    seconds = stats["last"] - stats["first"]
    return dict(client=client, case=case, direction="upload" if upload else "download",
                files=count, bytes=count * size, seconds=round(seconds, 6), files_s=round(count / seconds, 2),
                mib_s=round(count * size / MIB / seconds, 2), workers=workers,
                sessions=len(stats["connections"]), commands=stats["commands"])


def inside(opts):
    if socket.if_nameindex() != [(1, "lo")] or not Path("/bench/.private").exists():
        raise RuntimeError("Requires an isolated network namespace and temporary filesystem")
    from pyftpdlib.log import config_logging
    config_logging(level=logging.ERROR)
    results = []
    for case in opts["case"]:
        for direction in opts["direction"]:
            for n in range(opts["runs"]):
                clients = opts["clients"]
                offset = n % len(clients)
                for client in clients[offset:] + clients[:offset]:
                    with tempfile.TemporaryDirectory(dir="/bench") as tmp:
                        record = trial(Path(tmp), client, case, opts["workers"], direction == "upload")
                        results.append(record)
                        print(json.dumps(record), flush=True)
    for client in opts["clients"]:
        for case in opts["case"]:
            for direction in opts["direction"]:
                times = [r["seconds"] for r in results if (r["client"], r["case"], r["direction"]) ==
                         (client, case, direction)]
                print(f"{client:20} {case:10} {direction:10} median {statistics.median(times):.6f} s")


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("binaries", type=Path, nargs="*", default=[ROOT / "miftp"])
    args.add_argument("--runs", type=int, choices=range(1, 11), default=3)
    args.add_argument("--workers", type=int, choices=range(1, 11), default=2)
    args.add_argument("--case", choices=CASES, action="append")
    args.add_argument("--direction", choices=("download", "upload"), action="append")
    args.add_argument("--no-filezilla", action="store_true")
    opts = args.parse_args()
    import pyftpdlib
    tools = ["bwrap", "xvfb-run", "Xvfb", "xauth", "dbus-run-session"]
    if not opts.no_filezilla:
        tools.extend(["filezilla", "xdotool"])
    for tool in tools:
        if not shutil.which(tool):
            args.error(f"Missing desktop benchmark dependency: {tool}")
    output = ROOT / "build/measure"
    output.mkdir(parents=True, exist_ok=True)
    clients = [] if opts.no_filezilla else ["FileZilla"]
    binds = []
    for path in opts.binaries:
        if path.name in clients or not path.is_file() or not os.access(path, os.X_OK):
            args.error("Provide executable paths with unique basenames")
        clients.append(path.name)
        binds += ["--ro-bind", path.resolve(), "/clients/" + path.name]
    data = dict(clients=clients, workers=opts.workers, runs=opts.runs,
                case=opts.case or ["small", "delay", "limited"], direction=opts.direction or ["download", "upload"])
    # Do not inherit any sockets, processes, saved sites, credentials, home or
    # desktop from the host. The tested binaries have only loopback networking.
    with tempfile.TemporaryDirectory(prefix="miftp-benchmark-") as tmp:
        root = Path(tmp)
        (root / ".private").touch()
        (root / "runtime").mkdir(mode=0o700)
        x11 = Path(shutil.which("Xvfb")).resolve().parent.parent
        modules = Path(pyftpdlib.__file__).resolve().parents[1]
        env = dict(PATH="/x11/bin:/usr/bin", LD_LIBRARY_PATH="/x11/lib", LANG="C.UTF-8",
                   HOME="/bench", XDG_RUNTIME_DIR="/bench/runtime", XDG_SESSION_TYPE="x11", NO_AT_BRIDGE="1",
                   PYTHONPATH="/deps:/scripts", PYTHONDONTWRITEBYTECODE="1", SDL_VIDEO_DRIVER="x11",
                   SDL_RENDER_DRIVER="software", MIFTP_REDUCED_MOTION="1", GDK_BACKEND="x11", LIBGL_ALWAYS_SOFTWARE="1")
        command = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
                   "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc", "--proc", "/proc", "--dev", "/dev",
                   "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64",
                   "--tmpfs", "/tmp", "--dir", "/tmp/.X11-unix", "--dir", "/var/lib/xkb",
                   "--bind", root, "/bench", "--chdir", "/bench",
                   "--ro-bind", Path(__file__).resolve(), "/scripts/performance_test.py",
                   "--ro-bind", ROOT / "assets", "/clients/assets", "--ro-bind", x11, "/x11",
                   "--ro-bind", modules, "/deps", "--bind", output, "/out", *binds]
        for key, value in env.items():
            command += ["--setenv", key, value]
        command += ["xvfb-run", "-e", "/out/xvfb.log", "-a", "-s",
                    "-screen 0 1280x960x24 -extension GLX -nolisten tcp",
                    "dbus-run-session", "--", "python3", "-c",
                    "import performance_test as p,sys,json; p.inside(json.loads(sys.argv[1]))",
                    json.dumps(data)]
        subprocess.run(command, check=True)


if __name__ == "__main__":
    main()
