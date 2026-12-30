#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Fault-injection tests. The in-memory FTP fixture binds exclusively to loopback."""

import argparse
import json
import os
import select
import socket
import socketserver
import subprocess
import tempfile
import time
import threading
from pathlib import Path

BINARY = Path(__file__).resolve().parents[1] / "miftp"
ORIGINAL = b"previous version"
PAYLOAD = bytes(range(256)) * 512


class FTP(socketserver.StreamRequestHandler):
    def handle(self):
        s = self.server
        data = None
        scanning = False
        self.connection.settimeout(10)
        if s.fault == "silent":
            s.logins += 1
            self.connection.recv(1)
            return
        if s.fault == "turbo-fin" and s.greeting != "generic":
            self.wfile.write(b"220-Welcome to ftpsrv.elf running on pid 42\r\n")
            if s.greeting == "complete":
                self.wfile.write(b"220-Version: test (built Dec 29 2026 01:02:03)\r\n220 Service is ready\r\n")
            else:
                self.wfile.write(b"220 Ready.\r\n")
        else:
            self.wfile.write(b"220 test\r\n")
        try:
            for line in self.rfile:
                cmd, _, arg = line.decode().rstrip("\r\n").partition(" ")
                reply = "200 OK"
                if cmd == "USER":
                    reply = "230 Ready"
                elif cmd == "FEAT":
                    # Deliberately omit XSHA256. --verify must read back the file.
                    reply = "211-Features\r\n SIZE\r\n MKDP\r\n MLSD\r\n211 End"
                    if s.fault == "turbo-fin":
                        ranges = "" if s.greeting == "generic" else " PRETR\r\n"
                        reply = f"211-Features\r\n TURBO\r\n{ranges} SIZE\r\n MLSD\r\n211 End"
                    if s.fault == "times":
                        reply = "211-Features\r\n SIZE\r\n MKDP\r\n MLST type*;size*;modify*;\r\n211 End"
                    if s.fault in ("full", "quota"):
                        reply = "211-Features\r\n AVBL\r\n XQUOTA\r\n SIZE\r\n MKDP\r\n211 End"
                elif cmd == "AVBL":
                    reply = "213 0" if s.fault == "full" else "213 9999999"
                elif cmd == "XQUOTA" and s.fault in ("full", "quota"):
                    used = 9999998 if s.fault == "quota" else 1
                    reply = f"213-Quota\r\n Disk usage: {used}\r\n Disk limit: 9999999\r\n213 End"
                elif cmd == "MKDP" and arg.endswith("/slow"):
                    s.overlapped = s.first.wait(3)
                    if s.fault == "scan-reset" and not s.retried:
                        s.retried = True
                        return
                elif cmd == "PWD":
                    reply = '257 "/"'
                elif cmd == "CWD":
                    reply = "250 Changed" if s.fault in ("list-reset", "times") and arg in ("/tree", "/times", "/") else "550 Not a directory"
                elif cmd == "SIZE":
                    reply = f"213 {len(s.files[arg])}" if arg in s.files else "550 Missing"
                    if s.fault == "huge" and arg == "/target":
                        reply = f"213 {1 << 60}"
                elif cmd == "PASV":
                    if (scanning or s.fault == "port-pressure") and s.busy_ports > 0:
                        if s.fault == "port-pressure":
                            s.workers.add(self.connection)
                        s.busy_ports -= 1
                        self.wfile.write(b"550 Address already in use\r\n")
                        continue
                    data = socket.create_server(("127.0.0.1", 0))
                    data.settimeout(5)
                    port = data.getsockname()[1]
                    reply = f"227 Passive (127,0,0,1,{port // 256},{port % 256})"
                elif s.fault == "turbo-fin" and cmd in ("LIST", "MLSD", "RETR"):
                    # The data socket must stay live until its command is accepted.
                    # Once accepted, keep TIME_WAIT off the server's passive ports.
                    conn, _ = data.accept()
                    data.close()
                    with conn:
                        if select.select([conn], [], [], .01)[0]:
                            s.early_fin.append(cmd)
                        self.wfile.write(b"150 Opening\r\n")
                        conn.settimeout(2)
                        if conn.recv(1) == b"":
                            s.accepted_fin.add(cmd)
                        if cmd == "RETR":
                            conn.sendall(s.files[arg])
                        elif cmd == "MLSD":
                            conn.sendall(f"type=file;size={len(PAYLOAD)}; target\r\n".encode())
                        else:
                            conn.sendall(f"-rw-r--r-- 1 ftp ftp {len(PAYLOAD)} Jan 01 2020 target\r\n".encode())
                    reply = "226 Complete"
                elif cmd == "LIST" and arg == "/times/3" and getattr(s, "show_link", False):
                    # MLST, both readbacks and the directory listing still
                    # describe the original. Only this name exposes the link.
                    s.link_checks += 1
                    self.wfile.write(b"150 Opening\r\n")
                    conn, _ = data.accept()
                    data.close()
                    with conn:
                        conn.sendall(b"lrwxrwxrwx 1 ftp ftp 7 Jan 01 2020 3 -> renamed\r\n")
                    reply = "226 Listing complete"
                elif cmd == "LIST":
                    data.close()
                    reply = "502 LIST unsupported"
                elif cmd == "MLST":
                    if s.fault != "times":
                        reply = "502 Unsupported command"
                    elif arg in s.files:
                        s.inspected.append(arg)
                        reply = (f"250-Listing\r\n type=file;size={len(s.files[arg])};"
                                 f"modify=20210203040506; {arg}\r\n250 End")
                    else:
                        reply = "550 Missing"
                elif cmd == "MLSD":
                    if s.fault not in ("list-reset", "times", "scan", "scan-reset"):
                        self.wfile.write(b"550 Listing not available\r\n")
                        continue
                    if arg != "/":
                        s.listings.append(arg)
                    self.wfile.write(b"150 Opening\r\n")
                    conn, _ = data.accept()
                    data.close()
                    with conn:
                        if arg == "/":
                            if s.fault == "times":
                                conn.sendall(b"type=dir; times\r\n")
                            elif s.files:
                                conn.sendall(b"type=dir; tree\r\n")
                        elif s.fault in ("scan", "scan-reset"):
                            # The upload producer checks for existing destination
                            # links before queuing files. Only MKDP /tree/slow
                            # is faulted here, not the inventory itself.
                            assert arg in ("/tree", "/tree/slow")
                            files = s.files.copy()
                            if arg == "/tree" and "/tree/slow/last" in files:
                                conn.sendall(b"type=dir; slow\r\n")
                            for name, content in files.items():
                                if str(Path(name).parent) == arg:
                                    conn.sendall(f"type=file;size={len(content)}; {Path(name).name}\r\n".encode())
                        elif s.fault == "times":
                            assert arg == "/times"
                            for name, content in s.files.copy().items():
                                conn.sendall(f"type=file;size={len(content)};modify=20210203040506; {Path(name).name}\r\n".encode())
                        elif arg == "/tree":
                            scanning = True
                            conn.sendall(b"type=file;size=5; first\r\ntype=dir; slow\r\n")
                        elif not s.retried:
                            # A listing without its final 226 must be discarded.
                            conn.sendall(b"type=file;size=1; bogus\r\n")
                            s.retried = True
                            return
                        else:
                            conn.sendall(b"type=file;size=4; last\r\n")
                    reply = "226 Listing complete"
                elif cmd in ("RETR", "STOR"):
                    gate = getattr(s, "upload_gate", None) if cmd == "STOR" else None
                    if gate:
                        gate.wait(5)
                    self.wfile.write(b"150 Opening\r\n")
                    conn, _ = data.accept()
                    data.close()
                    with conn:
                        if cmd == "RETR":
                            payload = s.files[arg]
                            if s.fault == "stall" and arg == "/target":
                                conn.sendall(payload[:1])
                                conn.settimeout(5)
                                s.saw_cancel = conn.recv(1) == b""
                                return
                            if s.fault == "short":
                                payload = payload[:3]
                            conn.sendall(payload)
                        else:
                            assert arg != "/target", "STOR touched the live destination"
                            if gate:
                                time.sleep(s.read_wait)
                            s.writes += 1
                            if s.fault in ("scan", "scan-reset"):
                                s.first.set()
                            s.files[arg] = conn.makefile("rb").read()
                            if s.fault == "corrupt":
                                s.files[arg] = bytes(len(s.files[arg]))
                            if s.fault in ("reset", "no-retry") and s.writes == 1:
                                # Lose the connection after accepting all bytes.
                                return
                    reply = "226 Transfer complete"
                elif cmd == "RNFR":
                    s.rename_started = True
                    source = arg
                    reply = "350 Pending"
                elif cmd == "RNTO":
                    reply = "550 Read only"
                    if s.fault != "rename":
                        s.files[arg] = s.files.pop(source)
                        reply = "250 Renamed"
                elif cmd == "DELE":
                    assert arg != "/target"
                    s.deletes += 1
                    s.files.pop(arg, None)
                    reply = "250 Removed"
                self.wfile.write((reply + "\r\n").encode())
        finally:
            if data is not None:
                data.close()


def run(server, root, fault, direction="upload", *options):
    target = root / "target"
    uploading = direction == "upload"
    target.write_bytes(PAYLOAD if uploading else ORIGINAL)
    server.files = {"/target": ORIGINAL if uploading else PAYLOAD}
    server.fault = fault
    server.writes = 0
    server.deletes = 0
    server.rename_started = False
    server.busy_ports = 4
    server.workers = set()
    paths = [str(target), "/"] if uploading else ["/target", str(root)]
    cmd = [str(BINARY), "-q", "-H", "127.0.0.1", "-P", str(server.server_address[1]),
           "--verify", *options, direction, *paths]
    start = time.monotonic()
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
    elapsed = time.monotonic() - start
    success = fault in ("reset", "none", "port-pressure", "turbo-fin")
    assert result.returncode == (0 if success else 1), (result.stdout, result.stderr)
    assert list(root.iterdir()) == [target]
    if fault == "corrupt":
        # A changed stage can be another writer's file, even when the
        # server returns the same unapproved bytes a second time.
        stage, = set(server.files) - {"/target"}
        assert stage.startswith("/.miftp-") and stage.endswith(".part")
        assert server.files[stage] == bytes(len(PAYLOAD))
        assert server.writes == 1 and server.deletes == 0 and not server.rename_started
        assert "Left unchanged" in result.stderr and stage in result.stderr, result
    else:
        assert list(server.files) == ["/target"], server.files.keys()
    assert server.files["/target"] == (PAYLOAD if success or not uploading else ORIGINAL)
    assert target.read_bytes() == (PAYLOAD if success or uploading else ORIGINAL)
    if fault in ("full", "quota", "huge"):
        assert "Insufficient space" in result.stderr + result.stdout, result
        assert server.writes == 0 and server.deletes == 0
    if fault == "reset":
        assert server.writes == 2
    if fault == "port-pressure":
        assert server.writes == 1 and server.deletes == 0 and len(server.workers) == 1
    print(f"PASS {direction} / {fault}")
    return elapsed


def check_turbo_fin(server, root):
    for greeting in ("generic", "short", "complete"):
        server.greeting = greeting
        server.early_fin = []
        server.accepted_fin = set()
        run(server, root, "turbo-fin", "download", "--no-turbo", "--retries", "0")
        expected = {"MLSD", "LIST", "RETR"}
        if greeting == "complete":
            assert set(server.early_fin) == expected, server.early_fin
        else:
            assert not server.early_fin, (greeting, server.early_fin)
        assert server.accepted_fin == expected, server.accepted_fin
    print("PASS only the full ftpsrv greeting allows early receiver half-close")


def check_limits(server, root):
    server.fault = "silent"
    server.logins = 0
    args = [str(BINARY), "-q", "-H", "127.0.0.1", "-P", str(server.server_address[1])]
    start = time.monotonic()
    result = subprocess.run([*args, "--timeout", "1", "--retries", "1", "ls", "/"],
                            capture_output=True, text=True, timeout=7)
    elapsed = time.monotonic() - start
    assert result.returncode and "Timed out" in result.stderr, result
    assert server.logins == 2 and 2 <= elapsed < 6, (server.logins, elapsed)
    env = dict(os.environ, MIFTP_STALLED_LOGIN=str(server.server_address[1]), BLOOD_NO_VERDICT_CACHE="1")
    result = subprocess.run(["blood", "test", "--release", "-k", "Pausing or cancelling discovery"],
                            cwd=BINARY.parent, env=env, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, (result.stdout, result.stderr[-1200:])
    print("PASS pausing or cancelling discovery releases stalled upload and download logins")
    server.fault = "no-retry"
    server.writes = 0
    server.files = {"/target": ORIGINAL}
    (root / "target").write_bytes(PAYLOAD)
    result = subprocess.run([*args, "--retries", "0", "upload", str(root / "target"), "/"],
                            capture_output=True, text=True, timeout=8)
    assert result.returncode and server.writes == 1 and server.files["/target"] == ORIGINAL, result
    print("PASS stalled greeting timeout, one reconnect, and zero transfer retries")


def check_streaming(server, root):
    tree = root / "tree"
    (tree / "slow").mkdir(parents=True)
    (tree / "first").write_bytes(b"first")
    (tree / "slow/last").write_bytes(b"last")
    server.files = {}
    server.listings = []
    server.fault = "scan"
    server.overlapped = False
    server.first = threading.Event()
    cmd = [str(BINARY), "-q", "-H", "127.0.0.1", "-P", str(server.server_address[1]),
           "upload", str(tree), "/"]
    subprocess.run(cmd, capture_output=True, text=True, timeout=12, check=True)
    assert server.overlapped, "No worker started until after the directory scan"
    assert server.files == {"/tree/first": b"first", "/tree/slow/last": b"last"}
    print("PASS first file starts before the scan finishes")
    server.fault = "scan-reset"
    server.writes = 0
    server.retried = False
    server.first.clear()
    subprocess.run(cmd, capture_output=True, text=True, timeout=12, check=True)
    assert server.retried and server.writes == 2
    server.fault = "list-reset"
    server.listings = []
    server.busy_ports = 4
    server.retried = False
    dest = root / "download"
    subprocess.run(cmd[:-3] + ["download", "/tree", str(dest)],
                   capture_output=True, text=True, timeout=12, check=True)
    assert server.busy_ports == 0
    assert server.listings == ["/tree", "/tree/slow", "/tree/slow"], server.listings
    assert (dest / "tree/first").read_bytes() == b"first"
    assert (dest / "tree/slow/last").read_bytes() == b"last"
    assert not (dest / "tree/slow/bogus").exists()
    print("PASS wait for passive ports, reconnect during folder creation and discard partial listings")
    server.listings.clear()
    dest = root / "filtered"
    subprocess.run(cmd[:-3] + ["--exclude-dirs", "slow", "download", "/tree", str(dest)],
                   capture_output=True, text=True, timeout=12, check=True)
    assert server.listings == ["/tree"]
    assert list((dest / "tree").iterdir()) == [dest / "tree/first"]
    (tree / "foo.TMP").write_bytes(b"excluded")
    server.files = {}
    server.fault = "scan"
    subprocess.run(cmd[:-3] + ["--exclude-dirs", "SLOW", "--exclude", "*.tmp;file", *cmd[-3:]],
                   capture_output=True, text=True, timeout=12, check=True)
    assert server.files == {"/tree/first": b"first"}, server.files
    print("PASS upload and download exclusions prune subtrees before listing")


def check_stalled_upload(server, root, binary=BINARY, profile=False):
    # Keep nine uploads active until STOR is accepted, then stop reading
    # briefly so the large sender must resume partway through its data.
    tree = root / "stalled" / "tree"
    tree.mkdir(parents=True)
    expected = {f"/tree/{i}": bytes([i]) for i in range(8)}
    data = b"".join(bytes([i]) * len(PAYLOAD) for i in range(64))
    if profile:
        expected = {name: data + content for name, content in expected.items()}
    expected["/tree/large"] = data + b"end"
    for name, content in expected.items():
        (tree / Path(name).name).write_bytes(content)
    server.files = {}
    server.listings = []
    server.first = threading.Event()
    server.writes = 0
    server.fault = "scan"
    server.upload_gate = threading.Barrier(9)
    server.read_wait = 2 if profile else .1
    try:
        cmd = [str(binary), "-q", "-H", "127.0.0.1", "-P", str(server.server_address[1]),
               "-j", "9", "--fixed-workers", "--no-turbo", "--retries", "0", "upload", str(tree), "/"]
        if profile:
            import resource
            before = resource.getrusage(resource.RUSAGE_CHILDREN)
        started = time.monotonic()
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        elapsed = time.monotonic() - started
        assert result.returncode == 0, (result.stdout, result.stderr)
        assert server.files == expected
        if profile:
            after = resource.getrusage(resource.RUSAGE_CHILDREN)
            cpu = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
            print(json.dumps(dict(binary=binary.name, wall_ms=round(elapsed * 1000, 2),
                                  cpu_ms=round(cpu * 1000, 2), switches=after.ru_nvcsw - before.ru_nvcsw)),
                  flush=True)
        else:
            print("PASS nine parallel uploads resume after a stalled data receiver")
    finally:
        del server.upload_gate, server.read_wait


def check_newer(server, root):
    server.files = {f"/times/{i}": str(i).encode() for i in range(40)}
    server.fault = "times"
    server.inspected = []
    server.writes = 0
    server.listings = []
    args = [str(BINARY), "-q", "-H", "127.0.0.1", "-P", str(server.server_address[1]), "-j", "8"]
    subprocess.run([*args, "download", "/times", str(root)], check=True, timeout=15)
    tree = root / "times"
    assert len(list(tree.iterdir())) == 40
    assert all(f.stat().st_mtime == 1612325106 for f in tree.iterdir())
    assert server.listings == ["/times"]
    for writes in (0, 1):
        server.listings.clear()
        if writes:
            (tree / "3").write_bytes(b"updated")
        subprocess.run([*args, "--newer", "upload", str(tree), "/"], check=True, timeout=15)
        assert server.listings == ["/times"], server.listings
        assert server.writes == writes
        assert server.inspected == (["/times/3"] if writes else []), server.inspected
    assert server.files["/times/3"] == b"updated"
    print("PASS preserve 40 dates, list once per batch without MDTM, replace only the changed file")

    server.show_link = True
    server.link_checks = 0
    server.listings.clear()
    server.rename_started = False
    (tree / "3").write_bytes(b"another version")
    changed = subprocess.run([*args, "--newer", "--retries", "0", "upload", str(tree), "/"],
                             capture_output=True, timeout=15)
    assert changed.returncode == 1 and server.link_checks == 1, changed
    assert server.listings == ["/times"] and not server.rename_started
    assert server.files["/times/3"] == b"updated"
    print("PASS literal LIST blocks a late link even with matching MLST, contents and timestamp")


def check_cancel(server, root):
    server.files = {"/target": PAYLOAD, "/next": b"new"}
    server.fault = "stall"
    server.saw_cancel = False
    (root / "target").write_bytes(ORIGINAL)
    env = dict(os.environ, MIFTP_STALLED_SERVER=str(server.server_address[1]),
               MIFTP_STALLED_ROOT=str(root), BLOOD_NO_VERDICT_CACHE="1")
    result = subprocess.run(["blood", "test", "-k", "Cancel one stalled socket"],
                            cwd=BINARY.parent, env=env, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, (result.stdout, result.stderr[-1200:])
    assert server.saw_cancel and (root / "target").read_bytes() == ORIGINAL
    assert (root / "next").read_bytes() == b"new" and not list(root.glob(".miftp-*.part"))
    print("PASS cancel a stalled file and finish the next file on the same worker")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stalls", type=Path, nargs="+", metavar="BINARY",
                        help="profile nine uploads to a stalled receiver on Linux, alternating client order")
    parser.add_argument("--runs", type=int, default=6, help="repetitions per client with --stalls")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), FTP) as server, \
            tempfile.TemporaryDirectory(prefix="miftp-recovery-") as tmp:
        root = Path(tmp)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            if args.stalls:
                for n in range(args.runs):
                    for binary in (args.stalls[::-1] if n % 2 else args.stalls):
                        with tempfile.TemporaryDirectory(dir=root) as trial:
                            check_stalled_upload(server, Path(trial), binary.resolve(), profile=True)
                return
            run(server, root, "full")
            run(server, root, "quota")
            run(server, root, "huge", "download")
            run(server, root, "short", "download")
            run(server, root, "corrupt")
            run(server, root, "rename")
            run(server, root, "port-pressure")
            run(server, root, "reset")
            run(server, root, "none", "download")
            duration = run(server, root, "none", "upload", "--download-limit", "128")
            assert .95 < duration < 5, duration
            print("PASS SHA-256 readback respects the download rate limit")
            check_turbo_fin(server, root)
            check_limits(server, root)
            check_cancel(server, root)
            check_streaming(server, root)
            check_stalled_upload(server, root)
            check_newer(server, root)
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
