#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Compare desktop FTP engines or time MiFTP commands in isolation.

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
import resource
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
CASES = {"wide": (4200, 8192, 0, 0), "small": (300, 8192, 0, 0), "delay": (16, 8192, .04, 0),
         "selection": (16, 8192, .04, 0),
         "single": (1, 8192, .04, 0), "onefolder": (1, 8192, .04, 0),
         # Each large workload has a short final chunk after full buffers.
         "large": (1, 128 * MIB + 11, 0, 0), "parallel": (16, 8 * MIB + 13, 0, 0),
         "burst": (32, 4 * MIB + 17, 0, 0),
         "mixed": (12, 0, .04, 0),  # Sizes vary by file in trial().
         "ftps": (300, 8192, 0, 0),
         "listonly": (16, 8192, .04, 0),
         "partial": (16, 8192, .04, 0),
         "epsv": (16, 8192, .04, 0), "allo": (16, 8192, .04, 0), "private": (16, 8192, .04, 0),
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
def endpoint(remote, stats, delay, rate, case, wait_refresh=False, nagle=False):
    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import ThrottledDTPHandler
    from pyftpdlib.ioloop import IOLoop
    from pyftpdlib.servers import FTPServer, ThreadedFTPServer

    lock = threading.Lock()

    class Limited(ThrottledDTPHandler):
        read_limit = write_limit = rate

    if case == "ftps":
        from pyftpdlib.handlers import TLS_FTPHandler as Handler
        cert, key = remote.parent / "loopback.pem", remote.parent / "loopback.key"
        run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
            "-out", str(cert), "-subj", "/CN=loopback", "-days", "1", "-addext", "subjectAltName=IP:127.0.0.1")
    else:
        from pyftpdlib.handlers import FTPHandler as Handler

    class FTP(Handler):
        authorizer = DummyAuthorizer()
        if case == "ftps":
            certfile, keyfile = str(cert), str(key)
            tls_control_required = tls_data_required = True
        if rate:
            dtp_handler = Limited

        def on_connect(self):
            if nagle:
                # Coalesce short control replies until the previous bytes
                # are acknowledged. Leave the data sockets unchanged.
                self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 0)
            if case == "allo":
                # pyftpdlib implements ALLO with a 202 (unnecessary) reply.
                self._extra_feats = [*self._extra_feats, "ALLO"]

        def ftp_CWD(self, path):
            # pyftpdlib briefly changes the process working directory for
            # this permission check. Concurrent CWDs must restore it in order.
            with lock:
                return super().ftp_CWD(path)

        def ftp_EPSV(self, line):
            if case == "epsv":
                # Advertise EPSV in FEAT, then reject it on every session.
                self.respond("502 Extended passive mode unsupported.")
            else:
                super().ftp_EPSV(line)

        def ftp_MLST(self, path):
            if case == "partial" and path.endswith(".part"):
                return self.respond(f"250-Listing\r\n type=file; {self.fs.fs2ftp(path)}\r\n250 End")
            return super().ftp_MLST(path)

        def ftp_FEAT(self, line):
            if case == "partial":
                return self.respond("211-Features\r\n MLST type*;size*;modify*;unique*;\r\n MFMT\r\n211 End")
            if case == "listonly":
                return self.respond("211-Features\r\n MFMT\r\n211 End")
            return super().ftp_FEAT(line)

        def ftp_SIZE(self, path):
            if case == "listonly":
                return self.respond("502 SIZE unsupported.")
            return super().ftp_SIZE(path)

        def pre_process_command(self, line, cmd, arg):
            with lock:
                if wait_refresh and stats.get("renames", 0) == CASES[case][0]:
                    stats.setdefault("after_publish", []).append(cmd)
                stats["commands"][cmd] += 1
                if cmd in ("RETR", "STOR"):
                    stats.setdefault("first", time.perf_counter())
                    stats["connections"].add(self.remote_port)
            # Each delayed session runs in its own thread so another client's
            # commands can still progress and the data socket stays ordered.
            if delay:
                time.sleep(delay)
            super().pre_process_command(line, cmd, arg)
            if wait_refresh and cmd == "XQUOTA":
                # The final pane listing on this fixture ends with a free
                # space probe, even when pyftpdlib rejects the command.
                with lock:
                    if stats.get("renames", 0) == CASES[case][0]:
                        stats["refreshed"] = time.perf_counter()

        def log_cmd(self, cmd, arg, respcode, respstr):
            if cmd in ("MFMT", "RNTO") and 200 <= respcode < 300:
                # Include the last file's timestamp and publication, even
                # when one client stages uploads and the other writes directly.
                with lock:
                    stats["published"] = time.perf_counter()
                    if wait_refresh and cmd == "RNTO":
                        stats["renames"] = stats.get("renames", 0) + 1
            super().log_cmd(cmd, arg, respcode, respstr)

        def done(self, filename):
            with lock:
                stats["last"] = time.perf_counter()
                stats["finished"] += 1
                if "copies" in stats:
                    stats["copies"][filename] += 1
                    if stats["copies"][filename] == 1:
                        stats["payload_last"] = stats["last"]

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
    # The source pane contains just the test item and its parent marker.
    # End selects the last row and the configured default action starts it.
    run("xdotool", "mousemove", "180" if upload else "765", "525", "click", "1", "key", "End", "Return")


def miftp(client, home, local, port, workers, upload, cli, ftps, verify=False, selection=None):
    args = [f"/clients/{client}", "-H", "127.0.0.1", "-P", str(port), "-u", "bench", "-p", "temporary",
            "-j", str(workers), "--fixed-workers", "--no-turbo", "--retries", "0"]
    if ftps:
        args += ["--ftps", "--ca-file", str(home.parent / "loopback.pem")]
    if cli:
        if verify:
            args.append("--verify")
        return args + ["-q"] + (["upload", str(local / "payload"), "/"] if upload else
                               ["download", "/payload", str(local)])
    config = home / ".config/miftp"
    config.mkdir(parents=True)
    row = dict(host="127.0.0.1", port=port, protocol="ftps" if ftps else "ftp", user="bench", local=str(local / "payload"),
               remote="/payload", upload=upload, size=0, priority=2, started=False, outcome=0,
               paused=False, verify=verify, policy="overwrite")
    rows = [row]
    if selection:
        rows = [dict(row, local=str(local / name), remote="/" + name, size=(local / name).stat().st_size,
                     origin=dict(dir=False)) for name in selection]
    (config / "queue.json").write_text(json.dumps(dict(version=1, paused=False, rows=rows)))
    return args + ["gui", "/"]


def trial(root, client, case, workers, upload, cli, policy, wait_refresh=False, verify=False, nagle=False):
    home = root / "home"
    local, remote = home / "local", root / "ftp"
    local.mkdir(parents=True)
    remote.mkdir()
    env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"),
               XDG_CACHE_HOME=str(home / ".cache"), XDG_DATA_HOME=str(home / ".local/share"))
    count, size, delay, rate = CASES[case]
    source, target = (local, remote) if upload else (remote, local)
    if case not in ("single", "selection"):
        (source / "payload").mkdir()
    if case in ("private", "partial"):
        (target / "payload").mkdir()
    names = ["payload"] if case == "single" else [f"payload/{i:06d}.bin" for i in range(count)]
    if case == "selection":
        names = [f"{i:06d}.bin" for i in range(count)]
    sizes = [size] * count
    if case == "mixed":
        names = [f"payload/group-{i//4}/{i:06d}.bin" for i in range(count)]
        sizes = [0, 8192, 128 * 1024, 2 * MIB] * 3
        for name in names:
            (source / name).parent.mkdir(exist_ok=True)
    for i in range(count):
        filename = source / names[i]
        filename.write_bytes(hashlib.shake_256(str(i).encode()).digest(sizes[i]))
        os.utime(filename, (1600000000 + i, 1600000000 + i))
        if case in ("private", "partial"):
            existing = target / "payload" / filename.name
            existing.write_bytes(b"old")
            existing.chmod(0o600 if case == "private" else 0o644)
    stats = dict(commands=Counter(), finished=0, connections=set())
    # This endpoint has no XSHA256. Verification reads every file back
    # over FTP, including uploads before their temporary names are published.
    transfers = count * (2 if verify else 1)
    if verify:
        stats["copies"] = Counter()
    timing = {}
    if nagle:
        timing["nagle"] = True
    with endpoint(remote, stats, delay, rate, case, wait_refresh, nagle) as port:
        fz = client == "FileZilla"
        cmd = (filezilla(home, local, port, workers) if fz else
               miftp(client, home, local, port, workers, upload, cli, case == "ftps", verify,
                     names if case == "selection" else None))
        if policy != "overwrite":
            cmd.insert(1, "--" + policy)
        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        started = time.perf_counter()
        child = subprocess.Popen(cmd, env=env, cwd=local, stdout=subprocess.PIPE if cli else None)

        def complete():
            for i in range(count):
                try:
                    info = (target / names[i]).stat()
                except FileNotFoundError:
                    return False
                if info.st_size != sizes[i] or int(info.st_mtime) != 1600000000 + i:
                    return False
            return True

        try:
            if cli:
                output, _ = child.communicate(timeout=45)
                finished = time.perf_counter()
                if child.returncode or not complete() or stats["finished"] != transfers:
                    raise AssertionError(f"CLI exit {child.returncode}, incomplete transfer: {output[-1000:]!r}")
                timing["wall_s"] = round(finished - started, 6)
            else:
                if fz:
                    start_folder(child, stats, upload)
                wait(child, lambda: stats["finished"] >= transfers, 30)
                wait(child, complete, 5)
            if not cli and not fz:
                def outcome():
                    queue = json.loads((home / ".config/miftp/queue.json").read_bytes())
                    if case == "selection":
                        results = [row["outcome"] for row in queue["rows"]]
                        return max(results) if len(results) == count and all(results) else None
                    return queue["rows"][0]["outcome"] if queue["rows"] else None
                result = wait(child, outcome)
                if result != 1:
                    raise AssertionError(f"MiFTP desktop outcome {result}")
                finished = time.perf_counter()
                timing["queue_s"] = round(finished - started, 6)
                if wait_refresh:
                    refreshed = wait(child, lambda: stats.get("refreshed"), 8)
                    timing["refresh_s"] = round(refreshed - stats["published"], 6)
                    timing["refresh_commands"] = stats["after_publish"]
                    if stats["after_publish"][-5:] != ["EPSV", "MLSD", "EPSV", "LIST", "XQUOTA"]:
                        raise AssertionError(f"Unexpected final refresh commands: {stats}")
            if not fz:
                timing["before_data_s"] = round(stats["first"] - started, 6)
                timing["after_data_s"] = round(finished - stats["last"], 6)
            if not cli:
                time.sleep(.15)
        except Exception:
            print(client, case, stats, file=sys.stderr)
            if not cli and shutil.which("magick"):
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
        if not fz:
            after = resource.getrusage(resource.RUSAGE_CHILDREN)
            timing["cpu_s"] = round(after.ru_utime - usage.ru_utime + after.ru_stime - usage.ru_stime, 6)
    stores = count if upload else 0
    if (stats["finished"] != transfers or stats["commands"]["STOR"] != stores or
            stats["commands"]["RETR"] != transfers - stores):
        raise AssertionError(f"Unexpected transfer counts: {stats}")
    if verify:
        if len(stats["copies"]) != count or any(n != 2 for n in stats["copies"].values()):
            raise AssertionError(f"Expected one transfer and one verification read per file: {stats}")
        timing["verify"] = True
        timing["payload_s"] = round(stats["payload_last"] - stats["first"], 6)
    if len(stats["connections"]) > workers:
        raise AssertionError(f"Unexpected number of transfer sessions: {stats}")
    expected = set(names)
    if {p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()} != expected:
        raise AssertionError("Unexpected destination file list")
    for name in expected:
        if (source / name).read_bytes() != (target / name).read_bytes():
            raise AssertionError(f"Content mismatch: {name}")
        if case == "private" and (target / name).stat().st_mode & 0o777 != 0o600:
            raise AssertionError(f"Private permissions lost: {name}")
        if case == "partial" and (target / name).stat().st_mode & 0o777 != 0o644:
            raise AssertionError(f"Replacement permissions lost: {name}")
    seconds = stats["last"] - stats["first"]
    if upload:
        if stats.get("published", 0) < stats["last"]:
            raise AssertionError(f"Missing final upload metadata or publication: {stats}")
        timing["publish_s"] = round(stats["published"] - stats["first"], 6)
    return dict(client=client, case=case, direction="upload" if upload else "download", policy=policy,
                files=count, bytes=sum(sizes), seconds=round(seconds, 6), files_s=round(count / seconds, 2),
                mib_s=round(sum(sizes) / MIB / seconds, 2), workers=workers,
                sessions=len(stats["connections"]), commands=stats["commands"], **timing)


def inside(opts):
    if socket.if_nameindex() != [(1, "lo")] or not Path("/bench/.private").exists():
        raise RuntimeError("Requires an isolated network namespace and temporary filesystem")
    # Make the server's creation mode deterministic for replacement tests.
    os.umask(0o022)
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
                        record = trial(Path(tmp), client, case, opts["workers"], direction == "upload", opts["cli"],
                                       opts["policy"], opts["wait_refresh"], opts["verify"], opts["nagle"])
                        results.append(record)
                        print(json.dumps(record), flush=True)
    for client in opts["clients"]:
        for case in opts["case"]:
            for direction in opts["direction"]:
                samples = [r for r in results if (r["client"], r["case"], r["direction"]) ==
                           (client, case, direction)]
                medians = [f"{key}={statistics.median(r[key] for r in samples):.6f}"
                           for key in ("seconds", "payload_s", "publish_s", "wall_s", "queue_s", "refresh_s", "cpu_s") if key in samples[0]]
                print(f"{client:20} {case:10} {direction:10} median", *medians)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("binaries", type=Path, nargs="*", default=[ROOT / "miftp"])
    args.add_argument("--runs", type=int, choices=range(1, 11), default=3)
    args.add_argument("--workers", type=int, default=2, help="1–128 for MiFTP, up to 10 with FileZilla")
    args.add_argument("--verify", action="store_true",
                      help="Enable MiFTP SHA-256 verification and include readback in transfer times")
    args.add_argument("--nagle", action="store_true",
                      help="Enable Nagle's algorithm on the server's FTP control sockets")
    args.add_argument("--case", choices=CASES, action="append")
    args.add_argument("--direction", choices=("download", "upload"), action="append")
    args.add_argument("--no-filezilla", action="store_true")
    args.add_argument("--wait-refresh", action="store_true",
                      help="Time the final desktop directory refresh after upload publication")
    args.add_argument("--cli", action="store_true", help="Measure MiFTP command launch through exit (no desktop clients)")
    args.add_argument("--policy", choices=("overwrite", "skip", "resume"), default="overwrite",
                      help="MiFTP conflict policy for CLI trials")
    opts = args.parse_args()
    miftp_only = opts.cli or opts.no_filezilla
    if opts.verify and not miftp_only:
        args.error("--verify requires --cli or --no-filezilla")
    limit = 128 if miftp_only else 10
    if not 1 <= opts.workers <= limit:
        args.error(f"--workers must be between 1 and {limit}")
    if opts.wait_refresh and (opts.cli or not opts.no_filezilla or opts.direction != ["upload"] or
                              not opts.case or not set(opts.case) <= {"smoke", "small", "delay", "mixed"}):
        args.error("--wait-refresh requires --no-filezilla --direction upload and --case smoke, small, delay or mixed")
    if "selection" in (opts.case or []) and (opts.cli or not opts.no_filezilla or opts.direction != ["upload"]):
        args.error("Individual queue rows require --no-filezilla --direction upload")
    if not opts.cli and opts.policy != "overwrite":
        args.error("Alternate conflict policies require --cli")
    if not opts.cli and "private" in (opts.case or []):
        args.error("Private replacement trials require --cli to avoid desktop conflict prompts")
    if "partial" in (opts.case or []) and (not opts.cli or opts.direction != ["upload"]):
        args.error("Partial MLST trials require --cli --direction upload")
    if "listonly" in (opts.case or []) and (not opts.cli or opts.direction != ["upload"]):
        args.error("LIST-only trials require --cli --direction upload to check timestamps")
    import pyftpdlib
    tools = ["bwrap"]
    if "ftps" in (opts.case or []):
        if not opts.cli and not opts.no_filezilla:
            args.error("FTPS trials require --no-filezilla or --cli for MiFTP's private test CA")
        tools.append("openssl")
    if not opts.cli:
        tools.extend(["xvfb-run", "Xvfb", "xauth", "dbus-run-session"])
    if not opts.no_filezilla and not opts.cli:
        tools.extend(["filezilla", "xdotool"])
    for tool in tools:
        if not shutil.which(tool):
            args.error(f"Missing benchmark dependency: {tool}")
    output = ROOT / "build/measure"
    output.mkdir(parents=True, exist_ok=True)
    clients = [] if opts.no_filezilla or opts.cli else ["FileZilla"]
    binds = []
    for path in opts.binaries:
        if path.name == "FileZilla" or path.name in clients or not path.is_file() or not os.access(path, os.X_OK):
            args.error("Provide executable paths with unique basenames")
        clients.append(path.name)
        binds += ["--ro-bind", path.resolve(), "/clients/" + path.name]
    data = dict(clients=clients, workers=opts.workers, runs=opts.runs, cli=opts.cli, policy=opts.policy,
                wait_refresh=opts.wait_refresh, verify=opts.verify, nagle=opts.nagle,
                case=opts.case or ["small", "delay", "limited"], direction=opts.direction or ["download", "upload"])
    # Do not inherit any sockets, processes, saved sites, credentials, home or
    # desktop from the host. The tested binaries have only loopback networking.
    with tempfile.TemporaryDirectory(prefix="miftp-benchmark-") as tmp:
        root = Path(tmp)
        (root / ".private").touch()
        (root / "runtime").mkdir(mode=0o700)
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
                   "--ro-bind", ROOT / "assets", "/clients/assets",
                   "--ro-bind", modules, "/deps", "--bind", output, "/out", *binds]
        for key, value in env.items():
            command += ["--setenv", key, value]
        if not opts.cli:
            x11 = Path(shutil.which("Xvfb")).resolve().parent.parent
            command += ["--ro-bind", x11, "/x11", "xvfb-run", "-e", "/out/xvfb.log", "-a", "-s",
                        "-screen 0 1280x960x24 -extension GLX -nolisten tcp", "dbus-run-session", "--"]
        command += ["python3", "-c",
                    "import performance_test as p,sys,json; p.inside(json.loads(sys.argv[1]))",
                    json.dumps(data)]
        subprocess.run(command, check=True)


if __name__ == "__main__":
    main()
