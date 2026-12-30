#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Compare cold FTP invocations, including login and final publication.

Run on Linux with the same private network setup as performance_test.py.
No saved sites, external hosts or production credentials are accepted.
Standard output is one JSON record per attempt. An incomplete comparison
exits with a failure after reporting the remaining clients.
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
import socket
import subprocess
import sys
import tempfile
import time

import performance_test as bench


ADDRESS = "127.0.0.1"
DOWNLOAD_ONLY = {"aria2c", "axel", "wget", "lftp-pget"}
SINGLE_ONLY = DOWNLOAD_ONLY | {"ftplib", "kio", "busybox"}
TOOLS = SINGLE_ONLY | {"winscp", "curl", "rclone", "lftp", "ncftp", "ftp", "tnftp"}
FTPLIB = """
import ftplib
import sys

client = ftplib.FTP()
client.connect("127.0.0.1", int(sys.argv[1]), timeout=30)
client.login("bench", "temporary")
if sys.argv[2] == "upload":
    with open("payload", "rb") as fd:
        client.storbinary("STOR payload", fd, blocksize=262144)
else:
    with open("payload", "xb") as fd:
        client.retrbinary("RETR payload", fd.write, blocksize=262144)
client.quit()
"""


def entries(count):
    if count == 1:
        yield "payload"
    else:
        for i in range(count):
            yield f"payload/{i:06}.dat"


def curl_command(address, count, put, workers):
    cmd = ["curl", "-q", "-fsS", "--user", "bench:temporary"]
    if count == 1:
        return [*cmd, "-T" if put else "-o", "payload", address + "/payload"], b""
    # Keep the argument vector independent of the number of files.
    config = []
    for i, name in enumerate(entries(count)):
        if i:
            config.append("next")
        config += ["fail", "silent", "show-error", 'user = "bench:temporary"']
        config += ["ftp-create-dirs", f'upload-file = "{name}"'] if put else [
            "create-dirs", f'output = "{name}"']
        config.append(f'url = "{address}/{name}"')
    cmd += ["--parallel", "--parallel-max", str(workers), "--config", "-"]
    return cmd, ("\n".join(config) + "\n").encode()


def invocation(o, port, local, env):
    """Use one invocation per workload. No command interpreter sees user input."""
    client = o.client
    address = f"ftp://{ADDRESS}:{port}"
    url = address + "/payload"
    authenticated = f"ftp://bench:temporary@{ADDRESS}:{port}/payload"
    workers = str(o.workers)
    streams = min(16, o.workers)
    put = o.direction == "upload"
    folder = o.files > 1
    if o.wine:
        # The trial directory is generated directly inside Wine's C: drive.
        # Host installation paths never appear in a client script.
        work = f"C:/{local.parent.name}"
    if client == "winscp":
        # /ini=nul disables saved sites, configuration and history. Use
        # only generated names, outside the tree checked after the transfer.
        op = "put" if put else "get"
        script = local.parent / "transfers.txt"
        script.write_bytes((
            "option batch abort\r\noption confirm off\r\n"
            f"open ftp://bench:temporary@{ADDRESS}:{port}/ -passive=on\r\n"
            f"lcd {work}/local\r\n"
            f"{op} -transfer=binary -preservetime payload\r\nexit\r\n").encode("ascii"))
        return ["wine", "/winscp/WinSCP.com", "/ini=nul", "/nointeractiveinput",
                f"/script={work}/transfers.txt"], b""
    if client == "curl":
        return curl_command(address, o.files, put, o.workers)
    if client == "rclone":
        # Prepare the disposable profile outside the transfer timer.
        password = subprocess.check_output(["rclone", "obscure", "temporary"], env=env, text=True).strip()
        env.update(RCLONE_CONFIG_FIX_TYPE="ftp", RCLONE_CONFIG_FIX_HOST=ADDRESS,
                   RCLONE_CONFIG_FIX_PORT=str(port), RCLONE_CONFIG_FIX_USER="bench",
                   RCLONE_CONFIG_FIX_PASS=password)
        ends = ["payload", "fix:payload"]
        cmd = ["rclone", "copy" if folder else "copyto", "--config=/dev/null", "--log-level=ERROR",
               "--transfers", workers, "--low-level-retries", "1", "--retries", "1"]
        if put and folder:
            cmd.append("--no-traverse")
        return cmd + (ends if put else ends[::-1]), b""
    if client in ("lftp", "lftp-pget"):
        operation = "put payload" if put else "get payload"
        if folder:
            reverse = "-R " if put else ""
            operation = f"mirror --no-perms {reverse}--parallel={workers} payload payload"
        elif client == "lftp-pget":
            operation = f"pget -n {streams} payload"
        script = ("set cmd:fail-exit true; set ftp:ssl-allow false; set net:max-retries 1; "
                  f"open -u bench,temporary {address}; {operation}; bye")
        return ["lftp", "--norc", "-c", script], b""
    if client == "ncftp":
        cmd = ["ncftpput" if put else "ncftpget", "-V", "-u", "bench", "-p", "temporary",
               "-P", str(port), "-r", "0"]
        if folder:
            cmd.append("-R")
        return [*cmd, ADDRESS, "/" if put else ".", "payload"], b""
    if client == "busybox":
        return ["busybox", "ftpput" if put else "ftpget", "-u", "bench", "-p", "temporary",
                "-P", str(port), ADDRESS, "payload", "payload"], b""
    if client == "kio":
        env.update(QT_QPA_PLATFORM="offscreen", KDE_FORK_SLAVES="1", XDG_RUNTIME_DIR=env["HOME"])
        pair = [(local / "payload").as_uri(), authenticated]
        return ["dbus-run-session", "--", "kioclient", "copy", *(pair if put else pair[::-1])], b""
    if client in ("tnftp", "ftp"):
        lines = ["user bench temporary", "binary"]
        if folder:
            if put:
                lines.append("mkdir payload")
            else:
                (local / "payload").mkdir()
        op = "put" if put else "get"
        lines.extend(f"{op} {name} {name}" for name in entries(o.files))
        return [client, "-inp", ADDRESS, str(port)], ("\n".join(lines + ["quit", ""])).encode()
    if client == "aria2c":
        return ["aria2c", "--no-conf=true", "--quiet", "-x", str(streams), "-s", str(streams), "-k", "1M",
                "-R", "--ftp-user=bench", "--ftp-passwd=temporary", url], b""
    if client == "axel":
        return ["axel", "-q", "-n", str(streams), authenticated], b""
    if client == "wget":
        return ["wget", "-q", "--no-config", "-t", "1", "--ftp-user=bench",
                "--ftp-password=temporary", url], b""
    if client == "ftplib":
        return ["python3", "-I", "-c", FTPLIB, str(port), o.direction], b""

    cmd = ["/client", "-H", ADDRESS, "-P", str(port), "-u", "bench", "-p", "temporary",
           "-q", "-j", workers, "--retries", "0"]
    if o.trace:
        cmd.append("-v")
    if o.batch_folders:
        cmd.append("--batch-folders")
    paths = [str(local / "payload"), "/"] if put else ["/payload", str(local)]
    if o.wine:
        cmd[:1] = ["wine", "/client/miftp.exe"]
        paths[0 if put else 1] = f"{work}/local" + ("/payload" if put else "")
    return [*cmd, o.direction, *paths], b""


@contextmanager
def server(o, remote, stats):
    bench.private_loopback()
    if o.server == "pyftpdlib":
        with bench.endpoint(remote, stats, 0, 0, "wide", scaled=o.files > 8000) as (port, _):
            yield port
        return

    # Give BusyBox its own user and mount namespaces. Only the throwaway
    # fixture is writable. ftpd must see it as its root for absolute paths.
    with socket.socket() as probe:
        probe.bind((ADDRESS, 0))
        port = probe.getsockname()[1]
    cmd = ["bwrap", "--die-with-parent", "--unshare-user", "--unshare-pid", "--uid", "0", "--gid", "0",
           "--cap-add", "CAP_SYS_CHROOT", "--dev", "/dev", "--proc", "/proc", "--ro-bind", "/usr", "/usr",
           "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64",
           "--ro-bind", "/server-tool", "/busybox", "--bind", remote, "/files", "--chdir", "/files",
           "/busybox", "tcpsvd", "-c", "144", ADDRESS, str(port), "/busybox", "ftpd", "-w", "-A", "/files"]
    child = subprocess.Popen(cmd, stdout=subprocess.DEVNULL)
    try:
        def opened():
            try:
                with socket.create_connection((ADDRESS, port), timeout=2) as con:
                    return con.recv(256).startswith(b"220")
            except OSError:
                return False

        bench.wait(child, opened, 6)
        yield port
    finally:
        child.terminate()
        try:
            child.wait(timeout=4)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def tree(root):
    paths = set()
    for path in root.rglob("*"):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise RuntimeError("Unexpected output type")
        name = path.relative_to(root).as_posix()
        paths.add(name + ("/" if path.is_dir() else ""))
    return paths


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").digest()


def verify(source, target, files, size):
    # Compare both sides to the original inputs. Two changed copies of the
    # same size must never earn a successful time.
    expected = set(files)
    if len(files) > 1:
        expected.add("payload/")
    for side in (source, target):
        actual = tree(side)
        if actual != expected:
            raise RuntimeError(f"Unexpected file tree, differences include {sorted(actual ^ expected)[:4]}")
    preserved = 0
    for name, (checksum, stamp) in files.items():
        for side in (source, target):
            path = side / name
            if path.stat().st_size != size or digest(path) != checksum:
                raise RuntimeError(f"File mismatch at {path}")
        if int((source / name).stat().st_mtime) != stamp:
            raise RuntimeError(f"Source timestamp changed for {name}")
        preserved += int((target / name).stat().st_mtime) == stamp
    return preserved


def timings(stats, start, end, samples=None):
    if "first" not in stats or not start <= stats["first"] <= end:
        raise RuntimeError("No timed transfer request recorded")
    info = dict(commands=stats["commands"], sessions=len(stats["connections"]),
                setup_s=round(stats["first"] - start, 6))
    # A segmented downloader can intentionally close partial RETR streams.
    # Their missing completion callbacks make data-phase and peak figures
    # ambiguous. Keep the verified end-to-end result in that case.
    if not stats["inflight"] and stats["first"] <= stats.get("last", 0) <= end:
        info.update(peak=stats["peak"], data_s=round(stats["last"] - stats["first"], 6),
                    tail_s=round(end - stats["last"], 6))
        if samples is not None:
            # A tiny transfer can finish before a single echo begins.
            if any(stats["first"] <= when < stats["last"] for when, _ in samples):
                info.update(bench.loaded_latency(samples, stats["first"], stats["last"]))
            else:
                info["loaded_probes"] = 0
    return info


@contextmanager
def private_wine():
    """Start the Wine runtime outside the clock. Never import a host prefix or display."""
    bench.private_loopback()
    home = Path("/tmp/home")
    home.mkdir(mode=0o700)
    prefix = home / "prefix"
    prefix.mkdir(mode=0o700)
    os.environ.update(HOME=str(home), WINEPREFIX=str(prefix), DISPLAY=":87", USER="fixture",
                      WINEDLLOVERRIDES="mscoree,mshtml=", WINEDEBUG="-all", XDG_RUNTIME_DIR=str(home))
    xvfb = subprocess.Popen(["Xvfb", ":87", "-screen", "0", "1280x960x24", "-nolisten", "tcp",
                             "-noreset", "-ac", "-extension", "GLX"], stdout=subprocess.DEVNULL)
    try:
        bench.wait(xvfb, lambda: subprocess.run(["xdotool", "getdisplaygeometry"],
                                                capture_output=True).returncode == 0, 8)
        subprocess.run(["wineserver", "-p90"], check=True, stdout=subprocess.DEVNULL, timeout=10)
        try:
            subprocess.run(["wine", "cmd.exe", "/c", "ver"], check=True, stdout=subprocess.DEVNULL, timeout=45)
            yield prefix / "drive_c"
        finally:
            subprocess.run(["wineserver", "-k"], timeout=10, stdout=subprocess.DEVNULL)
    finally:
        xvfb.terminate()
        xvfb.wait(timeout=10)


def trial(o):
    if o.wine:
        with private_wine() as drive:
            measure(o, drive)
    else:
        measure(o, "/tmp")


def measure(o, storage):
    logging.basicConfig(level=logging.ERROR)
    bench.private_loopback()
    info = bench.calibrate_link(o.link, o.cc)
    root = Path(tempfile.mkdtemp(dir=storage))
    home, remote, local = root / "home", root / "server", root / "local"
    for path in (home, remote, local):
        path.mkdir(mode=0o700)
    source, target = (local, remote) if o.direction == "upload" else (remote, local)
    if o.files > 1:
        (source / "payload").mkdir()
    originals = {}
    for i, name in enumerate(entries(o.files)):
        path = source / name
        bench.large_fixture(path, o.size, i)
        stamp = 1_600_000_000 + i
        os.utime(path, (stamp, stamp))
        originals[name] = (digest(path), stamp)
    env = dict(os.environ, HOME=os.environ["HOME"] if o.wine else str(home), XDG_CONFIG_HOME=str(home / "cfg"),
               XDG_CACHE_HOME=str(home / "cache"))
    stats = dict(commands=Counter(), completed=Counter(), finished=0, connections={})
    with server(o, remote, stats) as port:
        cmd, stdin = invocation(o, port, local, env)
        # Wine services can keep a pipe open past the lifetime of the
        # transfer process. Capture output to a file and time just the client.
        with tempfile.TemporaryFile() as log, bench.latency_probe(o.probe_rtt) as samples:
            before = resource.getrusage(resource.RUSAGE_CHILDREN)
            start = time.perf_counter()
            child = subprocess.run(cmd, cwd=local, env=env, input=stdin, stdout=log, stderr=log, timeout=o.timeout)
            end = time.perf_counter()
            after = resource.getrusage(resource.RUSAGE_CHILDREN)
            if o.trace or child.returncode:
                log.seek(max(0, log.tell() - 4500))
                print(log.read().decode(errors="replace").replace("temporary", "***"), file=sys.stderr)
        if child.returncode:
            raise RuntimeError(f"Exit status {child.returncode}, commands {dict(stats['commands'])}")
        if o.server == "pyftpdlib":
            info.update(timings(stats, start, end, samples))
        preserved = verify(source, target, originals, o.size)
        # BusyBox ftpd does not implement MFMT for uploads.
        can_date = o.server != "busybox" or o.direction == "download"
        if o.client not in TOOLS and can_date and preserved != o.files:
            raise RuntimeError("MiFTP lost a modification time")
        info.update(elapsed_s=round(end - start, 6), mtime=preserved, verified=o.files,
                    cpu_s=round(after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, 6),
                    mib_s=round(o.size * o.files / bench.MIB / (end - start), 3))
    print(json.dumps(info), flush=True)


def isolated_command(root, spec, client, tools, modules, busybox, winscp=None):
    """Only the outside of shape_link may configure the private loopback."""
    (root / ".private").touch()
    binds = [(Path(__file__).resolve(), "/scripts/ftp_clients_test.py"),
             (Path(bench.__file__).resolve(), "/scripts/performance_test.py"),
             (bench.ROOT / "packaging/smoke_server.py", "/scripts/smoke_server.py"),
             (modules, "/deps")]
    if tools:
        binds.append((tools, "/tools"))
    if client not in TOOLS:
        binds.append((Path(client).resolve(strict=True), "/client"))
    if busybox:
        binds.append((busybox, "/server-tool"))
    env = {"PYTHONPATH": "/scripts:/deps", "PYTHONDONTWRITEBYTECODE": "1", "PATH": "/tools/bin:/usr/bin",
           "HOME": "/tmp", "LANG": "C.UTF-8", "LD_LIBRARY_PATH": "/tools/lib", "TZ": "UTC"}
    etc = Path("/etc")
    if spec.get("wine"):
        if client == "winscp":
            binds += [(winscp / f"WinSCP.{ext}", f"/winscp/WinSCP.{ext}") for ext in ("com", "exe")]
        # Match the private uid and gid assigned by shape_link().
        etc = root / "etc"
        etc.mkdir()
        (etc / "fonts").mkdir()
        (etc / "passwd").write_text("fixture:x:1000:1000:Test:/tmp/home:/bin/sh\n")
        (etc / "group").write_text("fixture:x:1000:\n")
        (etc / "nsswitch.conf").write_text("passwd: files\ngroup: files\nhosts: files\n")
        (etc / "hosts").write_text("127.0.0.1 localhost\n")
        binds.append((Path("/etc/fonts"), "/etc/fonts"))
    cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
           "--ro-bind", "/usr", "/usr", "--ro-bind", etc, "/etc", "--proc", "/proc", "--dev", "/dev",
           "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64",
           "--tmpfs", "/tmp", "--bind", root, "/bench", "--chdir", "/bench"]
    if spec.get("wine"):
        cmd += ["--dir", "/tmp/.X11-unix", "--dir", "/var/lib/xkb", "--tmpfs", "/run"]
    for src, dest in binds:
        cmd += ["--ro-bind", src, dest]
    for key, value in env.items():
        cmd += ["--setenv", key, value]
    cmd += ["--uid", "0", "--gid", "0", "--cap-add", "CAP_NET_ADMIN", "--cap-add", "CAP_SETFCAP",
            "python3", "-c", "import performance_test as p, sys; "
            "p.shape_link(sys.argv[1], sys.argv[2], sys.argv[4:], sys.argv[3])",
            spec["link"], os.readlink("/proc/self/ns/net"), spec["cc"] or "",
            "python3", "-c", "import ftp_clients_test as c, sys; "
            "c.trial(c.argparse.Namespace(**c.json.loads(sys.argv[1])))", json.dumps(spec)]
    return cmd


def schedule(clients, direction, files, runs):
    selected = [name for name in clients if not (name in DOWNLOAD_ONLY and direction == "upload")
                and not (name in SINGLE_ONLY and files > 1)]
    if not selected:
        return
    for run in range(runs):
        # Rotate positions without selecting a fastest run after the fact.
        first = run % len(selected)
        for name in selected[first:] + selected[:first]:
            yield run + 1, name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clients", nargs="+", help="Path to MiFTP or one of " + ", ".join(sorted(TOOLS)))
    parser.add_argument("--tools", type=Path, help="Optional directory containing bin/ and lib/ for local clients")
    parser.add_argument("--server", choices=("pyftpdlib", "busybox"), default="pyftpdlib")
    parser.add_argument("--link", choices=sorted(set(bench.LINKS) - {"shifting"}), default="ethernet")
    parser.add_argument("--wine", action="store_true", help="Use Windows MiFTP directories with miftp.exe in private Wine")
    parser.add_argument("--winscp", type=Path, help="Portable WinSCP directory for the winscp client with --wine")
    parser.add_argument("--cc", choices=("bbr", "cubic"))
    parser.add_argument("--direction", choices=("upload", "download"), action="append")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--files", type=int, default=1)
    parser.add_argument("--size", type=int, default=32 * bench.MIB + 11, help="Bytes per file")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--probe-rtt", action="store_true",
                        help="Measure competing TCP round trips during transfers with pyftpdlib")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--batch-folders", action="store_true",
                       help="Use MiFTP's opt-in folder publication mode for multi-file uploads")
    group.add_argument("--batch-client", action="append", metavar="NAME",
                       help="Use --batch-folders only with this MiFTP executable basename (repeatable)")
    o = parser.parse_args()
    if not (1 <= o.workers <= 128 and 1 <= o.runs <= 50 and 1 <= o.files <= 100000 and o.size >= 1
            and 1 <= o.timeout <= 7200 and o.files * o.size <= 5 * 1024 ** 3):
        parser.error("Invalid workload")
    if o.probe_rtt and o.server != "pyftpdlib":
        parser.error("--probe-rtt needs pyftpdlib data timings")
    if o.wine:
        if set(o.clients) & (TOOLS - {"winscp"}):
            parser.error("Keep native and Wine comparisons separate")
        if any(not (Path(s) / "miftp.exe").is_file() for s in o.clients if s != "winscp"):
            parser.error("--wine needs a directory containing miftp.exe for each MiFTP build")
        if "winscp" in o.clients and (not o.winscp or not all(
                (o.winscp / f"WinSCP.{ext}").is_file() for ext in ("com", "exe"))):
            parser.error("Use --winscp with the directory containing WinSCP.com and WinSCP.exe")
    elif "winscp" in o.clients or o.winscp:
        parser.error("WinSCP requires --wine")
    names = [Path(s).name for s in o.clients]
    if len(set(names)) != len(names) or any(Path(s).name in TOOLS and s not in TOOLS for s in o.clients):
        parser.error("Choose a distinct name for each executable")
    selected = set(names) - TOOLS
    if o.batch_client and not set(o.batch_client) <= selected:
        parser.error("--batch-client expects a selected MiFTP executable basename")
    batch_names = selected if o.batch_folders else set(o.batch_client or [])
    tools = o.tools.resolve(strict=True) if o.tools else None
    busybox = None
    if o.server == "busybox":
        path = tools / "bin/busybox" if tools else Path("/usr/bin/busybox")
        busybox = path.resolve(strict=True)

    import pyftpdlib
    modules = Path(pyftpdlib.__file__).resolve().parents[1]
    failure = False
    attempts = 0
    for direction in o.direction or ("upload", "download"):
        for run, client in schedule(o.clients, direction, o.files, o.runs):
            batch = Path(client).name in batch_names and direction == "upload" and o.files > 1
            spec = dict(client=Path(client).name, server=o.server, files=o.files, size=o.size, workers=o.workers,
                        link=o.link, direction=direction, cc=o.cc, batch_folders=batch, trace=o.trace,
                        timeout=o.timeout, run=run, planned_runs=o.runs, wine=o.wine, probe_rtt=o.probe_rtt)
            with tempfile.TemporaryDirectory(prefix="miftp-compare-") as directory:
                cmd = isolated_command(Path(directory), spec, client, tools, modules, busybox,
                                       o.winscp.resolve() if o.winscp else None)
                result = subprocess.run(cmd, stdout=subprocess.PIPE, text=True)
            if result.returncode:
                spec["failed"] = result.returncode
                failure = True
            else:
                spec.update(json.loads(result.stdout))
            print(json.dumps(spec), flush=True)
            attempts += 1
    if not attempts:
        parser.error("No selected client supports this workload")
    return int(failure)


if __name__ == "__main__":
    sys.exit(main())
