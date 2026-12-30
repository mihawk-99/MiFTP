#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Compare desktop FTP engines or time MiFTP commands in isolation.

Use --case wide --wide-count 100000 --direction upload --action for an
unbroken folder trial. Beyond 14,000 data connections per run, both clients
use a dedicated passive port pool. For STOR the server half-closes its
unused send direction. JSON records include cumulative data completion
deciles and the largest gap in seconds, measured from the first data request.
Run with --help for available workloads. See docs/benchmarks.md for methodology.
Use --link lan or --link wan for packet-level simulation in the private
network. These measure real TCP transfers, not a physical LAN or ISP.
"""

import argparse
import base64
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
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024 * 1024
SOCKET_BUDGET = 14000
# One-way latency in microseconds and aggregate link capacity in Mbit/s.
LINKS = {"lan": (500, 1000), "wan": (20000, 100), "longhaul": (50000, 1000), "routed": (50000, 1000),
         "ethernet": (500, 1000), "broadband": (20000, 100), "distant": (100000, 1000), "distant-100": (100000, 100),
         "shifting": (40000, 500),
         "variable": (40000, 250), "lossy": (15000, 80)}
LOSS_PERCENT = {"variable": .02, "lossy": .1}
ISOLATED_TRIAL = {"shifting", *LOSS_PERCENT}
ETHERNET = {"ethernet", "routed", "distant", "distant-100", "broadband", *ISOLATED_TRIAL}
LARGE_CASES = {"large", "large-file", "ftps-large", "ftps-large-file", "sftp-large-file"}
TLS_CASES = {"ftps", "ftps-large", "ftps-large-file", "ftpsdelay", "ftpssingle"}
RECOVERED = {"recovered", "recovered-delay"}
SELECTED_DATES = {"selection-dates", "selection-dates-medium", "selection-dates-wide"}
# Files per leaf. The scanner uses two extra data channels per folder.
LEAF_WIDTH = {"sparse": 1, "sparse-2": 2, "sparse-3": 3, "sparse-4": 4, "sparse-fast": 1}

# Number of files, bytes each, delay for each control command, per-connection bytes/s.
CASES = {"wide": (4200, 8192, 0, 0), "small": (300, 8192, 0, 0), "delay": (16, 8192, .04, 0),
         "missingdates": (16, 8192, .04, 0), "wide-dates": (4200, 8192, .001, 0),
         "selection": (16, 8192, .04, 0), "selection-dates": (16, 8192, .04, 0),
         "selection-dates-wide": (4200, 8192, .001, 0), "selection-dates-medium": (256, 8192, .01, 0), "nested": (2, 8192, .04, 0),
         "recovered": (256, 8192, 0, 0), "recovered-delay": (16, 8192, .04, 0),
         "single": (1, 8192, .04, 0), "onefolder": (1, 8192, .04, 0),
         # Each large workload has a short final chunk after full buffers.
         "large": (1, 128 * MIB + 11, 0, 0), "parallel": (16, 8 * MIB + 13, 0, 0),
         "large-file": (1, 128 * MIB + 11, 0, 0),
         "structured": (1, 128 * MIB + 11, 0, 0),
         "burst": (32, 4 * MIB + 17, 0, 0),
         "sparse-2": (80, 8192, .01, 0), "sparse-3": (120, 8192, .01, 0),
         "sparse": (40, 8192, .01, 0), "sparse-4": (160, 8192, .01, 0),
         "sparse-fast": (400, 8192, 0, 0),
         "mixed": (12, 0, .04, 0),  # Sizes vary by file in trial().
         "ftps": (300, 8192, 0, 0), "ftps-large": (1, 128 * MIB + 11, 0, 0),
         "ftps-large-file": (1, 128 * MIB + 11, 0, 0),
         "sftp-large-file": (1, 128 * MIB + 11, 0, 0),
         "ftpsdelay": (16, 8192, .04, 0), "ftpssingle": (1, 8192, .04, 0),
         "listonly": (16, 8192, .04, 0),
         "partial": (16, 8192, .04, 0), "replace": (512, 8192, 0, 0),
         "epsv": (16, 8192, .04, 0), "allo": (16, 8192, .04, 0), "private": (16, 8192, .04, 0),
         "limited": (1, 9 * MIB, 0, 4 * MIB), "smoke": (8, 4096, 0, 0)}

# CLI downloads with adaptive workers and two retries. Each server
# counts the listing session against its simultaneous login limit.
# Case: files, command delay in seconds, accepted logins.
ADMISSION = {"admit-two": (4000, .0005, 2), "admit-four": (4000, .0005, 4),
             "admit-dates": (4210, .0003, 4), "admit-wide-dates": (8400, 0, 4)}
CASES.update({case: (count, 1024, delay, 0) for case, (count, delay, _) in ADMISSION.items()})


def run(*command, check=True):
    return subprocess.run(command, check=check, capture_output=True, text=True, timeout=8).stdout.strip()


def wait(child, predicate, timeout=20, interval=.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if child.poll() is not None:
            raise RuntimeError(f"Premature client exit {child.returncode}")
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise TimeoutError(f"Client stalled after {timeout}s")


def scaled_progress(stats, folders):
    # A large, high-latency tree can take longer than the stall timeout
    # to prepare before the first file. Count bounded directory work too.
    # Retrying logins or polling one folder indefinitely cannot hide a stall.
    commands = stats["commands"]
    return (stats["finished"], min(folders + 1, commands["MKD"]),
            min(2 * (folders + 1), commands["MLSD"] + commands["LIST"]))


def scale_server(handler):
    """Keep large, unbroken plain FTP trials within the private TCP port pool."""
    # Give the listener reusable ports outside the usual ephemeral range.
    # FileZilla binds a source port before connecting. On uploads client
    # TIME_WAIT can otherwise consume the whole pool in under a minute.
    # Half-close only the server's unused send direction. It still reads
    # through EOF and pyftpdlib still reports the final transfer result.
    class Receiver(handler.dtp_handler):
        def enable_receiving(self, transfer_type, cmd):
            if cmd == "STOR":
                self.socket.shutdown(socket.SHUT_WR)
            super().enable_receiving(transfer_type, cmd)

    handler.passive_ports = range(20000, 20256)
    handler.dtp_handler = Receiver


def private_loopback():
    if socket.if_nameindex() != [(1, "lo")] or not Path("/bench/.private").is_file():
        raise RuntimeError("Requires an isolated network namespace and temporary filesystem")


def shape_link(name, parent_net, command, fixed_cc=None, downlink=0):
    """Run only in the new user and network namespaces created by bwrap."""
    private_loopback()
    if os.readlink("/proc/self/ns/net") == parent_net or os.getuid() != 0:
        raise RuntimeError("Refusing to configure the caller's network")
    if downlink and (name not in ETHERNET or name == "shifting" or not 1 <= downlink <= 10000):
        raise ValueError("Invalid split link")
    latency, rate = LINKS[name]
    # 'add' deliberately fails if anything has configured lo already.
    tc = shutil.which("tc", path="/usr/sbin:/usr/bin")
    if not tc:
        raise RuntimeError("Missing iproute2 tc in the sandbox")
    limit = "4096"
    if name in ETHERNET or fixed_cc:
        ip = shutil.which("ip", path="/usr/sbin:/usr/bin")
        if not ip:
            raise RuntimeError("Missing iproute2 ip in the sandbox")
    lock = []
    if fixed_cc:
        # Some kernels vary congestion control across fresh connections.
        # Use one algorithm for all clients in this disposable
        # namespace for comparisons that exclude per-client selection.
        allowed = Path("/proc/sys/net/ipv4/tcp_allowed_congestion_control").read_text().split()
        if fixed_cc not in ("cubic", "bbr") or fixed_cc not in allowed:
            raise RuntimeError(f"Unavailable fixed TCP algorithm: {fixed_cc}")
        lock = ["congctl", "lock", fixed_cc]
    if downlink:
        # All servers (including the FTPS certificate) still use .1.
        # Give the client a separate source address for return traffic.
        subprocess.run([ip, "address", "add", "127.0.0.2/32", "dev", "lo"], check=True)
        subprocess.run([ip, "route", "replace", "table", "local", "local", "127.0.0.2/32",
                        "dev", "lo", "src", "127.0.0.1", *lock], check=True)
    if fixed_cc or downlink:
        subprocess.run([ip, "route", "replace", "table", "local", "local", "127.0.0.1/32",
                        "dev", "lo", "src", "127.0.0.2" if downlink else "127.0.0.1", *lock], check=True)
    if name in ETHERNET:
        # Compare jumbo loopback segments with conventional Ethernet MTU.
        # Allow a full bandwidth-delay product in both directions.
        subprocess.run([ip, "link", "set", "dev", "lo", "mtu", "1500"], check=True)
        limit = "512" if name == "lossy" else "20000"
    add = [tc, "qdisc", "add", "dev", "lo"]

    def shape(parent, handle, mbps, seed):
        # Keep the loss seed stable per direction. The FIFO child prevents
        # the jitter on this path from reordering adjacent segments.
        loss = name in LOSS_PERCENT
        label = ["handle", f"{handle}:"] if loss or downlink else []
        extra = ["2ms", "60%", "loss", "random", f"{LOSS_PERCENT[name]}%", "seed", str(seed)] if loss else []
        subprocess.run([*add, *parent, *label, "netem", "delay", f"{latency}us", *extra,
                        "rate", f"{mbps}mbit", "limit", limit], check=True)
        if loss:
            subprocess.run([*add, "parent", f"{handle}:1", "pfifo", "limit", limit], check=True)

    if downlink:
        subprocess.run([*add, "root", "handle", "1:", "prio", "bands", "2", "priomap", *(["1"] * 16)], check=True)
        shape(["parent", "1:1"], 10, rate, 2026)
        shape(["parent", "1:2"], 20, downlink, 2027)
        subprocess.run([tc, "filter", "add", "dev", "lo", "protocol", "ip", "parent", "1:", "prio", "1",
                        "u32", "match", "ip", "dst", "127.0.0.1/32", "flowid", "1:1"], check=True)
    else:
        shape(["root"], 1, rate, 2026)
    # Run the desktop as an ordinary user in a child user namespace. Its
    # processes cannot alter the link in the outer sandbox. Drop even the
    # capability bounding set before starting any client or test driver.
    child = ["bwrap", "--unshare-user", "--uid", "1000", "--gid", "1000",
             "--bind", "/", "/", "--dev", "/dev", "--chdir", "/bench", "--die-with-parent",
             "--cap-add", "CAP_SETPCAP", "setpriv", "--bounding-set=-all",
             "--inh-caps=-all", "--ambient-caps=-all", "--no-new-privs", "--", *command]
    if name != "shifting":
        return os.execvp("bwrap", child)

    # Only the outer namespace owner changes the link. Count aggregate
    # loopback traffic here so startup time never determines the change.
    def sent():
        for line in Path("/proc/net/dev").read_text().splitlines():
            if line.strip().startswith("lo:"):
                return int(line.split(":")[1].split()[8])
        raise RuntimeError("Missing loopback traffic count")

    def change(mbps):
        subprocess.run([tc, "qdisc", "change", "dev", "lo", "root", "netem", "delay", f"{latency}us",
                        "rate", f"{mbps}mbit", "limit", limit], check=True)

    with subprocess.Popen(child) as client:
        try:
            while (first := sent()) < 32 * 2**20:
                if client.poll() is not None:
                    raise RuntimeError("Transfer ended before the bandwidth change")
                time.sleep(.01)
            change(80)
            start = time.monotonic()
            time.sleep(3)
            change(rate)
            elapsed = time.monotonic() - start
            last = sent()
            print(json.dumps(dict(change_start=first, change_end=last, elapsed_s=round(elapsed, 3))), flush=True)
            if last <= first or client.wait() or sent() < last + 32 * 2**20:
                raise RuntimeError("Incomplete transfer through bandwidth change")
        finally:
            if client.poll() is None:
                client.kill()


@contextmanager
def echo_pair():
    """A separate one-byte exchange on the same shaped loopback path."""
    private_loopback()
    with socket.socket() as listener, socket.socket() as client:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        client.settimeout(5)
        client.connect(listener.getsockname())
        with listener.accept()[0] as peer:
            peer.settimeout(5)
            for sock in (client, peer):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            yield client, peer


def echo(client, peer):
    start = time.perf_counter()
    client.sendall(b"t")
    peer.sendall(peer.recv(1))
    if client.recv(1) != b"t":
        raise RuntimeError("Bad link calibration echo")
    return start, (time.perf_counter() - start) * 1000


@contextmanager
def latency_probe(enabled):
    if not enabled:
        yield None
        return
    stopped = threading.Event()
    samples, errors = [], []
    with echo_pair() as sockets:
        def measure():
            try:
                while not stopped.is_set():
                    samples.append(echo(*sockets))
                    stopped.wait(.1)
            except Exception as e:
                errors.append(e)

        thread = threading.Thread(target=measure, daemon=True)
        thread.start()
        try:
            yield samples
        finally:
            stopped.set()
            thread.join()
    if errors:
        raise errors[0]


def loaded_latency(samples, first, last):
    # Include a probe that began during the payload and completed afterwards.
    # Discard idle, startup and finalization samples.
    values = sorted(ms for when, ms in samples if first <= when < last)
    if not values:
        raise RuntimeError("No loaded latency samples. Choose a larger file.")
    return dict(loaded_probes=len(values), loaded_median_ms=round(statistics.median(values), 3),
                loaded_p95_ms=round(values[(95 * len(values) - 1) // 100], 3))


def calibrate_link(name, fixed_cc=None, downlink=0):
    private_loopback()
    if os.getuid() == 0:
        raise RuntimeError("Benchmark still running as namespace root")
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith(("CapEff:", "CapBnd:", "CapInh:", "CapPrm:", "CapAmb:")) and int(line.split()[1], 16):
            raise RuntimeError(f"Benchmark retained setup capabilities ({line})")
    latency, rate = LINKS[name]
    with echo_pair() as sockets:
        if downlink and (sockets[0].getsockname()[0], sockets[1].getsockname()[0]) != ("127.0.0.2", "127.0.0.1"):
            raise RuntimeError("Split link did not use distinct loopback addresses")
        if fixed_cc:
            actual = sockets[0].getsockopt(socket.IPPROTO_TCP, socket.TCP_CONGESTION, 32)
            if actual.split(b"\0")[0] != fixed_cc.encode("ascii"):
                raise RuntimeError(f"Fixed TCP algorithm was not {fixed_cc}")
        samples = [echo(*sockets)[1] for _ in range(7)]
    rtt = statistics.median(samples)
    target = latency / 500
    if not target - max(target * .1, 4 if name in LOSS_PERCENT else 0) <= rtt <= target * 1.5 + 1:
        raise RuntimeError(f"Unexpected link timing: {rtt:.3f} ms, requested {target} ms")
    profile = {"link": name, "link_mbps": rate, "target_rtt_ms": target, "measured_rtt_ms": round(rtt, 3)}
    if downlink:
        profile.update(downlink_mbps=downlink)
        if name in LOSS_PERCENT:
            profile.update(downlink_seed=2027)
    if name == "shifting":
        profile.update(after_mib=32, temporary_mbps=80, duration_s=3)
    if fixed_cc:
        profile["fixed_tcp"] = fixed_cc
    if name in ETHERNET:
        profile["mtu"] = 1500
    if name in LOSS_PERCENT:
        profile.update(jitter_ms=2, correlation_pct=60, loss_pct=LOSS_PERCENT[name], seed=2026,
                       queue_limit=512 if name == "lossy" else 20000)
    return profile


def data_finished(stats, now):
    stats["finished"] += 1
    if "expected" in stats:
        # Detect port-pool stalls and distinguish them from a gradual fall
        # in throughput. Measure at the server, independent of UI polling.
        previous = stats.get("last", stats["first"])
        stats["max_gap"] = max(stats["max_gap"], now - previous)
        if stats["finished"] * 10 // stats["expected"] > len(stats["deciles"]):
            stats["deciles"].append(round(now - stats["first"], 6))
            print(f"{stats['finished']:,}/{stats['expected']:,} data transfers in "
                  f"{stats['deciles'][-1]:.2f} s", file=sys.stderr, flush=True)
    stats["last"] = now


def track_connection(stats, active, port, cmd, stamp):
    """Bound simultaneous transfers even when the queue replaces idle sessions."""
    if cmd == "data_closed":
        if port not in active:
            raise AssertionError("Closing an idle transfer session")
        active.remove(port)
    else:
        if port in active:
            raise AssertionError("Overlapping transfers on one control session")
        active.add(port)
        stats.setdefault("first", stamp)
        stats["connections"].setdefault(port, stamp)
    stats["inflight"] = len(active)
    stats["peak"] = max(stats.get("peak", 0), len(active))


@contextmanager
def process_endpoint(remote, stats, count, nagle, scaled, delay, folders):
    """Evaluate plain FTP on a server that can use several processor cores."""
    import multiprocessing as mp
    import struct

    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import FTPHandler
    from pyftpdlib.ioloop import IOLoop
    from pyftpdlib.servers import MultiprocessFTPServer

    # A private capture buffer avoids a message, socket call or manager
    # round trip per FTP command. Record events in timestamp order. Fail
    # explicitly on overflow instead of reporting an incomplete trial.
    event = struct.Struct("dH32s")
    # Creating, visiting and checking a directory produces additional
    # commands even if it contains only one file.
    capacity = 1024 + 17 * count + 24 * folders
    events = mp.RawArray("B", capacity * event.size)
    written = mp.RawValue("I")
    pools = mp.RawValue("I")
    lock = mp.Lock()

    def record(cmd, port=0):
        with lock:
            index = written.value
            if index < capacity and len(cmd) <= 32:
                event.pack_into(events, index * event.size, time.perf_counter(), port, cmd)
                written.value = index + 1
            else:
                written.value = capacity + 1

    cursor = 0
    active = set()

    def collect():
        nonlocal cursor
        if not lock.acquire(timeout=2):
            raise RuntimeError("Private process server stopped recording events")
        try:
            end = written.value
        finally:
            lock.release()
        if end > capacity:
            raise AssertionError("Process server event buffer exceeded")
        while cursor < end:
            stamp, port, verb = event.unpack_from(events, cursor * event.size)
            cursor += 1
            cmd = verb.rstrip(b"\0").decode()
            if port:
                if cmd != "data_closed":
                    stats["commands"][cmd] += 1
                if cmd in ("RETR", "STOR", "data_closed"):
                    track_connection(stats, active, port, cmd, stamp)
            elif cmd == "finished":
                data_finished(stats, stamp)
            else:
                stats["published"] = stamp
                stats["completed"][cmd] += 1
        return stats

    class FTP(FTPHandler):
        authorizer = DummyAuthorizer()
        transferring = False

        def on_connect(self):
            if scaled:
                # Separate simultaneous bind/listen calls in different
                # processes. With SO_REUSEADDR two binds can both succeed
                # before one of the listeners reports EADDRINUSE.
                with lock:
                    group = pools.value
                    pools.value += 1
                if group >= 224:
                    raise RuntimeError("Private passive port budget exceeded")
                start = 2048 + group * 128
                self.passive_ports = range(start, start + 128)
            if nagle:
                self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 0)

        def pre_process_command(self, line, cmd, arg):
            record(cmd.encode(), self.remote_port)
            if cmd in ("RETR", "STOR"):
                self.transferring = True
            # Each login has its own process. Keep other sessions and
            # data sockets running while this command awaits a reply.
            if delay:
                time.sleep(delay)
            super().pre_process_command(line, cmd, arg)

        def respond(self, resp, *args, **kwargs):
            # pyftpdlib closes the data socket before sending 226. A
            # different login can start as soon as the client receives it,
            # even before the original process runs its completion callback.
            if self.transferring and resp.startswith("226 "):
                self.transferring = False
                record(b"data_closed", self.remote_port)
            return super().respond(resp, *args, **kwargs)

        def log_cmd(self, cmd, arg, respcode, respstr):
            if cmd in ("MFMT", "RNTO") and 200 <= respcode < 300:
                record(cmd.encode())
            super().log_cmd(cmd, arg, respcode, respstr)

        def done(self, filename):
            record(b"finished")

        on_file_received = on_file_sent = done

    if scaled:
        scale_server(FTP)
    FTP.authorizer.add_user("bench", "temporary", str(remote), perm="elradfmwMT")
    server = MultiprocessFTPServer(("127.0.0.1", 0), FTP, ioloop=IOLoop())
    stop = mp.Event()

    # A dedicated, single-threaded parent forks the connection handlers.
    # It reaps their CPU time separately from the measured client.
    def serve():
        try:
            while not stop.is_set():
                server.serve_forever(timeout=.02, blocking=False, handle_exit=False)
        finally:
            server.close_all()

    worker = mp.Process(target=serve)
    worker.start()
    try:
        yield server.socket.getsockname()[1], collect
    finally:
        stop.set()
        worker.join(timeout=3)
        if worker.is_alive():
            worker.terminate()
            worker.join(timeout=2)
            raise RuntimeError("Private process server did not exit")
        server.ioloop.close()
        if worker.exitcode:
            raise RuntimeError(f"Private process server exited with {worker.exitcode}")
        collect()


@contextmanager
def endpoint(remote, stats, delay, rate, case, wait_refresh=False, nagle=False, scaled=False, mode_z=False,
             anonymous=False):
    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import ThrottledDTPHandler
    from pyftpdlib.ioloop import IOLoop
    from pyftpdlib.servers import FTPServer, ThreadedFTPServer

    lock = threading.Lock()

    active = set()
    measure_peak = case in {"wide", "parallel", "burst"} or case in LEAF_WIDTH or case in SELECTED_DATES
    if measure_peak:
        stats.update(inflight=0, peak=0)
    limit = ADMISSION[case][2] if case in ADMISSION else 0
    if limit:
        stats.update(accepted=0, refused=0, late_refusals=0, scanner_reads=0)

    class Limited(ThrottledDTPHandler):
        read_limit = write_limit = rate

    if case in TLS_CASES:
        from pyftpdlib.handlers import TLS_FTPHandler as Handler
        from smoke_server import loopback_certificate
        cert, key = loopback_certificate(remote.parent)
    else:
        from pyftpdlib.handlers import FTPHandler as Handler

    if mode_z:
        from compression_test import compressed_handler
        Handler = compressed_handler(Handler)

    class FTP(Handler):
        authorizer = DummyAuthorizer()
        if case in TLS_CASES:
            certfile, keyfile = str(cert), str(key)
            tls_control_required = tls_data_required = True
        if rate:
            dtp_handler = Limited
        if limit:
            scanner = False

            def on_disconnect(self):
                with lock:
                    active.discard(self)
                super().on_disconnect()

        def on_connect(self):
            super().on_connect()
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

        def ftp_MLSD(self, path):
            if case in SELECTED_DATES or case in ("missingdates", "wide-dates", "admit-dates", "admit-wide-dates"):
                self._current_facts = [fact for fact in self._current_facts if fact != "modify"]
            return super().ftp_MLSD(path)

        def ftp_MLST(self, path):
            if case == "partial" and path.endswith(".part"):
                return self.respond(f"250-Listing\r\n type=file; {self.fs.fs2ftp(path)}\r\n250 End")
            return super().ftp_MLST(path)

        def ftp_FEAT(self, line):
            if case == "replace":
                self._available_facts = [fact for fact in self._available_facts if fact != "unix.mode"]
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
                if wait_refresh and "after_publish" in stats:
                    stats["after_publish"].append(cmd)
                stats["commands"][cmd] += 1
                if cmd in ("RETR", "STOR"):
                    if measure_peak:
                        stats["inflight"] += 1
                        stats["peak"] = max(stats["peak"], stats["inflight"])
                    now = time.perf_counter()
                    stats.setdefault("first", now)
                    stats["connections"].setdefault(self.remote_port, now)
                    if limit and self.scanner:
                        stats["scanner_reads"] += 1
            # Each delayed session runs in its own thread so another client's
            # commands can still progress and the data socket stays ordered.
            if delay:
                time.sleep(delay)
            if limit and cmd == "USER":
                with lock:
                    full = len(active) >= limit
                    if full:
                        stats["refused"] += 1
                        stats["late_refusals"] += int("first" in stats)
                    else:
                        self.scanner = stats["accepted"] == 0
                        stats["accepted"] += 1
                        active.add(self)
                if full:
                    self.respond("421 No session available")
                    self.close_when_done()
                    return
            super().pre_process_command(line, cmd, arg)
            if wait_refresh and cmd == "XQUOTA":
                # The final pane listing on this fixture ends with a free
                # space probe, even when pyftpdlib rejects the command.
                with lock:
                    if "after_publish" in stats:
                        stats["refreshed"] = time.perf_counter()

        def log_cmd(self, cmd, arg, respcode, respstr):
            if cmd in ("MFMT", "RNTO") and 200 <= respcode < 300:
                # Include the last file's timestamp and publication, even
                # when one client stages uploads and the other writes directly.
                with lock:
                    stats["published"] = time.perf_counter()
                    stats["completed"][cmd] += 1
                    if wait_refresh and cmd == "RNTO":
                        # A folder can be published by a single final rename.
                        # Observe the refresh after the last successful rename.
                        stats["after_publish"] = []
                        stats.pop("refreshed", None)
            super().log_cmd(cmd, arg, respcode, respstr)

        def done(self, filename):
            with lock:
                data_finished(stats, time.perf_counter())
                if measure_peak:
                    stats["inflight"] -= 1
                if "copies" in stats:
                    stats["copies"][filename] += 1
                    if stats["copies"][filename] == 1:
                        stats["payload_last"] = stats["last"]

        on_file_received = on_file_sent = done

    if scaled:
        scale_server(FTP)
    # RustFXP's quick profile can connect unattended as a guest. Its
    # private test server has the same root and permissions as the rest.
    FTP.authorizer.add_user("anonymous" if anonymous else "bench", "temporary", str(remote), perm="elradfmwMT")
    server_type = ThreadedFTPServer if delay else FTPServer
    from smoke_server import serving
    server = server_type(("127.0.0.1", 0), FTP, ioloop=IOLoop())
    with serving(server) as port:
        yield port, lambda: stats
    if mode_z:
        stats["compressed_bytes"] = sum(FTP.wire)


@contextmanager
def ftpsrv_endpoint(remote, link):
    """Run the native server only on the private benchmark network."""
    private_loopback()
    import ctypes
    import select
    libc = ctypes.CDLL(None, use_errno=True)
    # A server outside Python cannot supply command counters. Wait until
    # the remote directory has actually been read, even on noatime mounts.
    watch = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
    if watch < 0:
        raise OSError(ctypes.get_errno(), "inotify_init1")
    try:
        if libc.inotify_add_watch(watch, os.fsencode(remote), 1) < 0:  # IN_ACCESS
            raise OSError(ctypes.get_errno(), "inotify_add_watch")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]

        def opened():
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=2) as sock:
                    return sock.recv(4).startswith(b"220")
            except OSError:
                return False

        def listed():
            if not select.select([watch], [], [], 0)[0]:
                return False
            # Both clients finish the listing and quota checks before
            # selection. This delay is outside the transfer timer.
            time.sleep(1.5 + .000024 * LINKS.get(link, (0,))[0])
            return True

        server = subprocess.Popen(["/ftpsrv", "-p", str(port)], cwd=remote.parent,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            wait(server, opened)
            yield port, listed
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
    finally:
        os.close(watch)


def rustfxp(home, local, port):
    profile = home / "RustFXP"
    profile.mkdir()
    site = dict(host="127.0.0.1", port=port, anonymous=True, user="anonymous",
                name="local", remote_path="/", preserve_times=True)
    prefs = dict(preserve_times=True, transfer_mode="Binary")
    config = dict(version=3, last_local=str(local), history=[site], prefs=prefs)
    (profile / "config.json").write_text(json.dumps(config))
    return ["/clients/rustFXP", "--show", "quick"]


def start_rustfxp(child, listed, upload):
    window = wait(child, lambda: run("xdotool", "search", "--onlyvisible", "--name",
                                      "[Rr]ust[Ff][Xx][Pp]", check=False), 15).splitlines()[-1]
    run("xdotool", "windowfocus", window)
    time.sleep(.9)
    run("xdotool", "key", "Return")
    wait(child, listed)
    time.sleep(.85)
    if not upload:
        run("xdotool", "key", "Tab")
        time.sleep(.18)
    run("xdotool", "key", "ctrl+a")
    time.sleep(.28)
    return trigger("ctrl+Return")


def filezilla(home, local, port, workers, ftps=False, plain=False, remote=Path("/")):
    if ftps and plain:
        raise ValueError("A plain FTP site cannot represent FTPS")
    config = home / ".config/filezilla"
    config.mkdir(parents=True)
    # Match MiFTP's binary default even for the extensionless single
    # file. FileZilla Auto would convert its random bytes as text.
    (config / "filezilla.xml").write_text(f"""<FileZilla3><Settings>
<Setting name="Greeting version">3.72.1</Setting>
<Setting name="Update Check">0</Setting>
<Setting name="Ascii Binary mode">2</Setting>
<Setting name="Number of Transfers">{workers}</Setting>
<Setting name="Preserve timestamps">1</Setting>
<Setting name="Dir doubleclick action">1</Setting>
</Settings></FileZilla3>""")
    if ftps:
        # Trust only this fixture's freshly generated certificate for
        # this exact loopback endpoint, in the disposable client home.
        import ssl
        cert = home.parent / "loopback.pem"
        der = ssl.PEM_cert_to_DER_cert(cert.read_text())
        dates = run("openssl", "x509", "-in", str(cert), "-noout", "-dates")
        first, last = (ssl.cert_time_to_seconds(line.split("=", 1)[1]) for line in dates.splitlines())
        trust = (f"<TrustedCerts><Certificate><Data>{der.hex()}</Data><Host>127.0.0.1</Host><Port>{port}</Port>"
                 f"<ActivationTime>{first}</ActivationTime><ExpirationTime>{last}</ExpirationTime>"
                 "<TrustSANs>0</TrustSANs></Certificate></TrustedCerts>")
    else:
        trust = f'<InsecureHosts><Host Port="{port}">127.0.0.1</Host></InsecureHosts>'
    (config / "trustedcerts.xml").write_text(f"<FileZilla3>{trust}</FileZilla3>")
    if plain:
        # FileZilla's ftp:// URL still attempts AUTH TLS on each login.
        # Protocol 6 selects an explicitly plain site in this private home.
        password = base64.b64encode(b"temporary").decode("ascii")
        encoded = "1 0" + "".join(f" {len(part)} {part}" for part in remote.parts[1:])
        (config / "sitemanager.xml").write_text(f"""<FileZilla3><Servers><Server>
<Host>127.0.0.1</Host><Port>{port}</Port><Protocol>6</Protocol><Type>0</Type>
<User>bench</User><Pass encoding="base64">{password}</Pass><Logontype>1</Logontype>
<PasvMode>MODE_PASSIVE</PasvMode><EncodingType>Auto</EncodingType><Name>Loopback</Name>
<LocalDir>{escape(str(local))}</LocalDir><RemoteDir>{escape(encoded)}</RemoteDir></Server></Servers></FileZilla3>""")
        return ["filezilla", "-a", str(local), "-c", "0/Loopback"]
    scheme = "ftpes" if ftps else "ftp"
    return ["filezilla", "-a", str(local), f"{scheme}://bench:temporary@127.0.0.1:{port}/"]


def trigger(key):
    # Exclude folder selection, preparation and observer polling from
    # both clients. Include dispatch, login and inventory work following
    # the final keyboard command.
    time.sleep(.12)
    start = time.perf_counter()
    run("xdotool", "key", "--delay", "0", key)
    return start


def start_miftp(child, listed, upload):
    window = wait(child, lambda: run("xdotool", "search", "--onlyvisible", "--name",
                                     "MiFTP$", check=False)).splitlines()[-1]
    run("xdotool", "windowfocus", window)
    wait(child, listed)
    time.sleep(.35)
    source, target = ("Left", "Right") if upload else ("Right", "Left")
    run("xdotool", "key", "--delay", "60", source, "End", "ctrl+c", target)
    return trigger("ctrl+v")


def start_folder(child, listed, upload, action):
    window = wait(child, lambda: run("xdotool", "search", "--onlyvisible", "--name",
                                     "FileZilla$", check=False)).splitlines()[-1]
    run("xdotool", "windowmove", window, "0", "0", "windowsize", window, "1250", "900",
        "windowfocus", window)
    wait(child, listed)
    time.sleep(.35)
    # The source pane contains just the test item and its parent marker.
    # End selects the last row and the configured default action starts it.
    select = ("xdotool", "mousemove", "180" if upload else "765", "525", "click", "1", "key", "End")
    if action:
        run(*select)
        return trigger("Return")
    run(*select, "Return")


def finish_sequence(child, pressed, count, fz, link, complete, timeout, interval):
    # Measure successive manual uploads on the same tab. Both clients
    # get the same pause for their automatic refresh after publication.
    gap = .8 + 12 * LINKS.get(link, (0,))[0] / 1_000_000
    times = []
    for index in range(count):
        if index:
            time.sleep(gap)
            # Filenames sort in reverse test order. Keep all originals
            # in place and walk up from End to select the next file.
            moves = ["Up"] * index
            if fz:
                run("xdotool", "mousemove", "180", "525", "click", "1",
                    "key", "--delay", "40", "End", *moves)
                pressed = trigger("Return")
            else:
                run("xdotool", "key", "--delay", "40", "Left", "End", *moves, "ctrl+c", "Right")
                pressed = trigger("ctrl+v")
        wait(child, lambda: complete(index + 1), timeout, interval)
        times.append(round(time.perf_counter() - pressed, 6))
    return dict(sequence_s=times, warm_s=round(statistics.median(times[1:]), 6),
                active_s=round(sum(times), 6), gap_s=gap)


def miftp(client, home, local, port, workers, upload, cli, ftps, verify=False, selection=None, recovered=False, adaptive=False, action=False):
    args = [f"/clients/{client}", "-H", "127.0.0.1", "-P", str(port), "-u", "bench", "-p", "temporary",
            "-j", str(workers), "--no-turbo", "--retries", "2" if adaptive else "0"]
    if not adaptive:
        args.append("--fixed-workers")
    if ftps:
        args += ["--ftps", "--ca-file", str(home.parent / "loopback.pem")]
    if cli:
        if verify:
            args.append("--verify")
        return args + ["-q"] + (["upload", str(local / "payload"), "/"] if upload else
                               ["download", "/payload", str(local)])
    if action:
        return args + ["gui", "/"]
    config = home / ".config/miftp"
    config.mkdir(parents=True)
    row = dict(host="127.0.0.1", port=port, protocol="ftps" if ftps else "ftp", user="bench", local=str(local / "payload"),
               remote="/payload", upload=upload, size=0, priority=2, started=False, outcome=0,
               paused=False, verify=verify, policy="overwrite")
    rows = [row]
    if selection:
        rows = [dict(row, local=str(local / name), remote="/" + name, size=size,
                     origin=dict(dir=False)) for name, size in selection]
    if recovered:
        # The journal knows the temporary name, but the desktop stopped
        # before any of these rows received a progress sample.
        for i, item in enumerate(rows):
            item.update(policy="newer", stage_id="126-452")
            item["origin"]["modified"] = (1600000000 + i) * 1_000_000_000
    (config / "queue.json").write_text(json.dumps(dict(version=1, paused=False, rows=rows)))
    return args + ["gui", "/"]


def large_fixture(path, size, index=0):
    """Make identical, incompressible input for each client without allocating a GiB."""
    prefix = f"payload-{index}-" if index else "payload-"
    with path.open("wb") as out:
        for offset in range(0, size, 4 * MIB):
            chunk = hashlib.shake_256(f"{prefix}{offset}".encode())
            out.write(chunk.digest(min(4 * MIB, size - offset)))


def original_digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").digest()


def verify_transfer(source, target, original, stamp):
    # The server and the client can both touch the inputs. Compare
    # each side with the original measured before either one starts.
    for path in (source, target):
        if (path.is_symlink() or not path.is_file() or int(path.stat().st_mtime) != stamp
                or original_digest(path) != original):
            raise AssertionError(f"Content, timestamp or type mismatch at {path}")


def same_bytes(source, target):
    with source.open("rb") as left, target.open("rb") as right:
        size = os.fstat(left.fileno()).st_size
        if size <= 4 * MIB:
            return left.read() == right.read(size + 1)
        while block := left.read(4 * MIB):
            if right.read(len(block)) != block:
                return False
        return not right.read(1)


def trial(root, client, case, workers, upload, cli, policy, wait_refresh=False, verify=False, nagle=False,
          process_server=False, action=False, wide=CASES["wide"], subfolders=0, link=None, compression=(),
          large_mib=None, probe_rtt=False, downlink=0, filezilla_plain=False, ftpsrv=None, fixed_streams=None,
          sequence=1, populated=False):
    home = root / "home"
    local, remote = home / "local", root / "ftp"
    local.mkdir(parents=True)
    remote.mkdir()
    env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"),
               XDG_CACHE_HOME=str(home / ".cache"), XDG_DATA_HOME=str(home / ".local/share"))
    count, size, delay, rate = wide if case == "wide" else CASES[case]
    if sequence > 1:
        count = sequence
    if large_mib is not None:
        size = large_mib * MIB + 11
        if 2 * count * size + 128 * MIB > shutil.disk_usage(root).free:
            raise RuntimeError("Insufficient space for both copies. Use a larger TMPDIR or fewer MiB.")
    if case == "wide" and ((count, size) != CASES["wide"][:2] or subfolders):
        # Both copies coexist until validation. Include a block per file for
        # rounding and metadata, and leave room for the queue and desktop.
        if 2 * (count * (size + 4096) + subfolders * 4096) + 128 * MIB > shutil.disk_usage(root).free:
            raise RuntimeError("Insufficient benchmark space. Use a larger TMPDIR or fewer files.")
    source, target = (local, remote) if upload else (remote, local)
    if populated:
        existing = target / "existing.bin"
        existing.write_bytes(b"Keep this unrelated file")
        original = existing.stat()
    recovered = case in RECOVERED
    selection = recovered or case == "selection" or case in SELECTED_DATES
    single = case in ("single", "large-file", "ftps-large-file")
    if not selection and not single:
        (source / "payload").mkdir()
    if case in ("private", "partial", "replace"):
        (target / "payload").mkdir()
    names = ["payload"] if single else [f"payload/{i:06d}.bin" for i in range(count)]
    if sequence > 1:
        names = [f"sample-{count - i:02d}.bin" for i in range(count)]
    if selection:
        names = [f"{i:06d}.bin" for i in range(count)]
    if case == "nested":
        (source / "payload/2026/invoices").mkdir(parents=True)
        names = [f"payload/2026/invoices/{i:06d}.bin" for i in range(count)]
    if case == "wide" and subfolders:
        for i in range(subfolders):
            (source / f"payload/group-{i:06d}").mkdir()
        names = [f"payload/group-{i * subfolders // count:06d}/{i:06d}.bin" for i in range(count)]
    sizes = [size] * count
    if case in LEAF_WIDTH:
        width = LEAF_WIDTH[case]
        names = [f"payload/group-{i//width:05d}/{i:06d}.bin" for i in range(count)]
        for name in names:
            (source / name).parent.mkdir(exist_ok=True)
    if case == "mixed":
        names = [f"payload/group-{i//4}/{i:06d}.bin" for i in range(count)]
        sizes = [0, 8192, 128 * 1024, 2 * MIB] * 3
        for name in names:
            (source / name).parent.mkdir(exist_ok=True)
    previous = {}
    originals = []
    for i in range(count):
        filename = source / names[i]
        if case == "structured":
            # Each JSON line mixes unique random identifiers and recurring
            # field names. Keep the generated file identical across clients.
            with filename.open("wb") as f:
                for row in range((sizes[i] + 63) // 64):
                    ident = hashlib.blake2s(str(row).encode(), digest_size=12).hexdigest()
                    f.write(('{"category":"orders","id":"' + ident + '","value":1}\n').encode())
                f.truncate(sizes[i])
        elif large_mib is not None:
            large_fixture(filename, sizes[i], i)
        else:
            filename.write_bytes(hashlib.shake_256(str(i).encode()).digest(sizes[i]))
        os.utime(filename, (1600000000 + i, 1600000000 + i))
        if not recovered:
            originals.append(original_digest(filename))
        if recovered:
            existing = target / names[i]
            existing.write_bytes(filename.read_bytes()[::-1])
            os.utime(existing, (1700000000 + i, 1700000000 + i))
            previous[names[i]] = existing.stat()
        if case in ("private", "partial", "replace"):
            existing = target / "payload" / filename.name
            existing.write_bytes(b"old")
            existing.chmod(0o600 if case == "private" else 0o644)
    stats = dict(commands=Counter(), completed=Counter(), finished=0, connections={})
    # This endpoint has no XSHA256. Verification reads every file back
    # over FTP, including uploads before their temporary names are published.
    transfers = 0 if recovered else count * (2 if verify else 1)
    scaled = case == "wide" and transfers + 2 * subfolders > SOCKET_BUDGET
    rust = client == "rustFXP"
    timeout = max(30, transfers // 200) if scaled else 30
    if rust:
        # The Quick profile uses a single data connection per site.
        timeout = max(timeout, 90)
        workers = 1
    if link:
        latency, mbps = LINKS[link]
        if downlink:
            mbps = min(mbps, downlink)
        timeout += int((transfers + 2 * subfolders + 16) * 24 * latency / 1e6 + 16 * sum(sizes) / (mbps * 1e6))
        # High-latency ftpsrv baselines can need more than twice the wire time.
        if ftpsrv and link.startswith("distant"):
            timeout += int(32 * sum(sizes) / (mbps * 1e6))
        # An older FTPS receiver can still be advancing one small TCP
        # window per round trip. Measure its full time, including tails.
        if link in ("longhaul", "routed", "distant", "distant-100", "variable") and case in TLS_CASES & LARGE_CASES:
            timeout = max(timeout, 420 if link.startswith("distant") else 210)
        if link in LOSS_PERCENT:
            timeout *= 3
    if case == "wide" and delay:
        timeout += int(delay * (12 * count + 24 * subfolders))
    if verify:
        stats["copies"] = Counter()
    timing = {}
    if case == "wide" and subfolders:
        timing["subfolders"] = subfolders
    if scaled:
        stats.update(expected=transfers, max_gap=0, deciles=[])
        timing["scaled_server"] = True
    if nagle:
        timing["nagle"] = True
    if ftpsrv:
        server = ftpsrv_endpoint(remote, link)
    elif process_server:
        timing["process_server"] = True
        if delay:
            timing["command_delay_ms"] = delay * 1000
        server = process_endpoint(remote, stats, count, nagle, scaled, delay, subfolders)
    else:
        server = endpoint(remote, stats, delay, rate, case, wait_refresh, nagle, scaled, bool(compression), anonymous=rust)
    with server as (port, collect), latency_probe(probe_rtt) as samples:
        external = client == "FileZilla" or rust
        if rust:
            env.update(APPDATA=str(home), GPUI_X11_SCALE_FACTOR="1", LP_NUM_THREADS="4")
            cmd = rustfxp(home, local, port)
        elif external:
            cmd = filezilla(home, local, port, workers, case in TLS_CASES, filezilla_plain, remote if ftpsrv else Path("/"))
        else:
            cmd = miftp(client, home, local, port, workers, upload, cli, case in TLS_CASES, verify,
                        list(zip(names, sizes)) if selection else None, recovered, case in ADMISSION, action)
        if ftpsrv and not external:
            cmd.remove("--no-turbo")
            if fixed_streams is None:
                cmd.remove("--fixed-workers")
            else:
                cmd[1:1] = ["-s", str(fixed_streams)]
            cmd[-1] = str(remote)
        if action and not external:
            # The initial local pane follows HOME. Keep XDG state outside it.
            env["HOME"] = str(local)
        if policy != "overwrite":
            cmd.insert(1, "--" + policy)
        if client in compression:
            cmd.insert(1, "--compress")
        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        started = time.perf_counter()
        child = subprocess.Popen(cmd, env=env, cwd=local, stdout=subprocess.PIPE if cli else None)

        def complete(length=count):
            for i in range(length):
                try:
                    info = (target / names[i]).stat()
                except FileNotFoundError:
                    return False
                if info.st_size != sizes[i] or int(info.st_mtime) != (1700000000 if recovered else 1600000000) + i:
                    return False
            return True

        try:
            if cli:
                output, _ = child.communicate(timeout=timeout + 15)
                finished = time.perf_counter()
                if child.returncode or not complete() or collect()["finished"] != transfers:
                    raise AssertionError(f"CLI exit {child.returncode}, incomplete transfer: {output[-1000:]!r}")
                timing["wall_s"] = round(finished - started, 6)
            else:
                def listed():
                    if ftpsrv:
                        return collect()
                    commands = collect()["commands"]
                    return (commands["MLSD"] or commands["LIST"]) if external else commands["XQUOTA"]

                if rust:
                    pressed = start_rustfxp(child, listed, upload)
                elif external:
                    pressed = start_folder(child, listed, upload, action)
                elif action:
                    pressed = start_miftp(child, listed, upload)
                # Resolve short setup differences on the LAN. Checking one
                # final path is cheap. Preserve the low polling rate on trees.
                interval = .002 if action and case in LARGE_CASES else .02
                if ftpsrv:
                    # Record when the first allocated block is visible,
                    # even if the server initially creates a sparse file.
                    def started_writing():
                        try:
                            return any(path.stat().st_blocks for path in target.iterdir() if path.is_file())
                        except FileNotFoundError:
                            return False  # Renamed during iteration

                    wait(child, started_writing, timeout, interval)
                    first_block = time.perf_counter()
                if sequence > 1:
                    timing.update(finish_sequence(child, pressed, count, external, link, complete, timeout, interval))
                # The native server has no callback. Observe both filesystems below.
                if scaled:
                    while (done := scaled_progress(collect(), subfolders))[0] < transfers:
                        wait(child, lambda: scaled_progress(collect(), subfolders) != done, 60)
                elif not ftpsrv:
                    wait(child, lambda: collect()["finished"] >= transfers, timeout, interval)
                wait(child, complete, timeout if ftpsrv else timeout // 6, interval)
                if action:
                    # Both desktops must expose every final name, byte count
                    # and timestamp. The server can finish a RETR while the
                    # final bytes are still in its TCP send buffer.
                    timing["ready_s"] = round(time.perf_counter() - pressed, 6)
                    timing["poll_ms"] = int(interval * 1000)
            if not cli and not external:
                def outcome():
                    queue = json.loads((home / ".config/miftp/queue.json").read_bytes())
                    if selection or sequence > 1:
                        rows = list(queue["rows"])
                        for key in queue.get("pages", []):
                            try:
                                data = (home / ".config/miftp/queue.json.parts" / key).read_bytes()
                            except FileNotFoundError:
                                # A new checkpoint may have retired an older page.
                                return None
                            if hashlib.sha256(data).hexdigest() != key:
                                raise AssertionError("Saved queue page digest mismatch")
                            rows.extend(json.loads(data))
                        results = [row["outcome"] for row in rows]
                        if len(results) != count or not all(results):
                            return None
                        if len(set(results)) != 1:
                            raise AssertionError(f"Inconsistent outcomes: {Counter(results)}")
                        if sequence > 1:
                            root_path = remote if ftpsrv else Path("/")
                            expected = {(str(local / n), str(root_path / n), True) for n in names}
                            saved = {(r["local"], r["remote"], r["upload"]) for r in rows}
                            if saved != expected:
                                raise AssertionError("Saved queue does not match the individual uploads")
                        return results[0]
                    return queue["rows"][0]["outcome"] if queue["rows"] else None
                result = wait(child, outcome, max(20, timeout // 6))
                if result != (2 if recovered else 1):
                    raise AssertionError(f"MiFTP desktop outcome {result}")
                finished = time.perf_counter()
                if action:
                    timing["action_queue_s"] = round(finished - pressed, 6)
                else:
                    timing["queue_s"] = round(finished - started, 6)
                if wait_refresh:
                    refreshed = wait(child, lambda: stats.get("refreshed"), 8)
                    timing["refresh_s"] = round(refreshed - stats["published"], 6)
                    timing["refresh_commands"] = stats["after_publish"]
                    if stats["after_publish"][-5:] != ["EPSV", "MLSD", "EPSV", "LIST", "XQUOTA"]:
                        raise AssertionError(f"Unexpected final refresh commands: {stats}")
            if not external and not recovered and not action:
                timing["before_data_s"] = round(stats["first"] - started, 6)
                timing["after_data_s"] = round(finished - stats["last"], 6)
            if not cli:
                if scaled or populated:
                    # Only the client process in this private namespace.
                    # Sample after publication and MiFTP's queue write,
                    # outside both clients' transfer timers.
                    status = Path(f"/proc/{child.pid}/status").read_text().splitlines()
                    high = next(int(row.split()[1]) for row in status if row.startswith("VmHWM:"))
                    timing["peak_rss_mib"] = round(high / 1024, 2)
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
        # A command-driven trial also launches xdotool after startup.
        # Avoid reporting observer CPU and launch delays as transfer costs.
        if not external and not action:
            after = resource.getrusage(resource.RUSAGE_CHILDREN)
            timing["cpu_s"] = round(after.ru_utime - usage.ru_utime + after.ru_stime - usage.ru_stime, 6)
    if not recovered:
        for i, name in enumerate(names):
            verify_transfer(source / name, target / name, originals[i], 1600000000 + i)
        timing.update(verified=count, mtime=count)
    if ftpsrv:
        if set(target.iterdir()) != {target / name for name in names} or not complete():
            raise AssertionError("Native server left a wrong file, timestamp or extra target")
        if probe_rtt:
            timing.update(loaded_latency(samples, first_block, pressed + timing["ready_s"]))
        return dict(client=client, case=case, direction="upload" if upload else "download",
                    files=count, bytes=sum(sizes), workers=workers, server="ftpsrv", server_sha256=ftpsrv,
                    fixed_streams=None if external else fixed_streams,
                    first_block_s=round(first_block - pressed, 6), filezilla_plain=filezilla_plain, **timing)
    stores = count if upload and not recovered else 0
    if case in TLS_CASES and not (stats["commands"]["AUTH"] and stats["commands"]["PROT"]):
        raise AssertionError("Missing FTPS control or data negotiation")
    if (stats["finished"] != transfers or stats["commands"]["STOR"] != stores or
            stats["commands"]["RETR"] != transfers - stores):
        raise AssertionError(f"Unexpected transfer counts: {stats}")
    if case in SELECTED_DATES and stats["commands"]["MDTM"] != count:
        raise AssertionError(f"Expected one date request per selected file: {stats}")
    if verify:
        if len(stats["copies"]) != count or any(n != 2 for n in stats["copies"].values()):
            raise AssertionError(f"Expected one transfer and one verification read per file: {stats}")
        timing["verify"] = True
        timing["payload_s"] = round(stats["payload_last"] - stats["first"], 6)
    if case in ADMISSION:
        timing["login_limit"] = ADMISSION[case][2]
        for key in ("accepted", "refused", "late_refusals", "scanner_reads"):
            timing[key] = stats[key]
    # Idle logins can retire between folders or date probes. Count live
    # transfers here and keep the distinct session count in the report.
    if "peak" in stats:
        if stats["inflight"] or not 0 < stats["peak"] <= workers:
            raise AssertionError(f"Unexpected concurrent transfers: {stats}")
        timing["peak"] = stats["peak"]
    elif len(stats["connections"]) > workers:
        raise AssertionError(f"Unexpected number of transfer sessions: {stats}")
    # Account for directories too. Even an empty abandoned staging folder
    # must fail the trial. Discard entries as we go to keep one large set.
    remaining = set(names)
    if populated:
        current = existing.lstat()
        if (current.st_ino != original.st_ino or current.st_ctime_ns != original.st_ctime_ns or
                existing.read_bytes() != b"Keep this unrelated file"):
            raise AssertionError("The preexisting file changed")
        timing["populated"] = True
        remaining.add(existing.name)
    for name in names:
        parent = os.path.dirname(name)
        while parent and parent not in remaining:
            remaining.add(parent)
            parent = os.path.dirname(parent)
    for path in target.rglob("*"):
        name = path.relative_to(target).as_posix()
        if path.is_symlink() or name not in remaining:
            raise AssertionError(f"Unexpected destination entry: {name}")
        remaining.remove(name)
    if remaining:
        raise AssertionError(f"Missing destination entry: {next(iter(remaining))}")
    for name in names:
        if recovered:
            info, old = (target / name).stat(), previous[name]
            if (info.st_ino, info.st_mtime_ns, info.st_ctime_ns) != (old.st_ino, old.st_mtime_ns, old.st_ctime_ns):
                raise AssertionError(f"Unnecessary modification: {name}")
            if (target / name).read_bytes() != (source / name).read_bytes()[::-1]:
                raise AssertionError(f"Unexpected replacement: {name}")
            continue
        if upload and case in ("wide", "replace") and (source / name).stat().st_mtime_ns != (target / name).stat().st_mtime_ns:
            raise AssertionError(f"Timestamp mismatch: {name}")
        if case == "private" and (target / name).stat().st_mode & 0o777 != 0o600:
            raise AssertionError(f"Private permissions lost: {name}")
        if case in ("partial", "replace") and (target / name).stat().st_mode & 0o777 != 0o644:
            raise AssertionError(f"Replacement permissions lost: {name}")
    if recovered:
        changes = {"DELE", "RNFR", "RNTO", "MFMT", "APPE", "STOR", "SITE"}
        if changes.intersection(stats["commands"]):
            raise AssertionError(f"Unexpected mutation: {stats}")
        return dict(client=client, case=case, direction="upload", policy="newer", files=count, bytes=0,
                    workers=workers, commands=stats["commands"], **timing)
    seconds = stats["last"] - stats["first"]
    if probe_rtt:
        timing["probe_rtt"] = True
        timing.update(loaded_latency(samples, stats["first"], stats["last"]))
    if scaled:
        timing["max_data_gap_s"] = round(stats["max_gap"], 6)
        timing["data_deciles_s"] = stats["deciles"]
    if filezilla_plain:
        if stats["commands"]["AUTH"]:
            raise AssertionError("A plain FTP trial attempted an AUTH negotiation")
        timing["filezilla_plain"] = True
    timing["session_spread_s"] = round(max(stats["connections"].values()) - stats["first"], 6)
    if upload:
        if process_server or case in ("wide", "replace"):
            completed = Counter(MFMT=count)
            if not external:
                renames = stats["commands"]["RNTO"]
                if renames not in (1, count) or stats["commands"]["RNFR"] != renames:
                    raise AssertionError(f"Unexpected publication strategy: {stats}")
                completed["RNTO"] = renames
            if stats["completed"] != completed:
                raise AssertionError(f"Unexpected successful publication counts: {stats}")
        if stats.get("published", 0) < stats["last"]:
            raise AssertionError(f"Missing final upload metadata or publication: {stats}")
        timing["publish_s"] = round(stats["published"] - stats["first"], 6)
    if action:
        if stats["first"] < pressed:
            raise AssertionError("Transfer started before desktop input")
        end = stats["published"] if upload else stats["last"]
        timing["action_s"] = round(end - pressed, 6)
        timing["setup_s"] = round(stats["first"] - pressed, 6)
    if compression:
        if bool(stats["compressed_bytes"]) != (client in compression):
            raise AssertionError("Unexpected compression negotiation")
        timing["compressed_bytes"] = stats["compressed_bytes"]
    return dict(client=client, case=case, direction="upload" if upload else "download", policy=policy,
                files=count, bytes=sum(sizes), seconds=round(seconds, 6), files_s=round(count / seconds, 2),
                mib_s=round(sum(sizes) / MIB / seconds, 2), workers=workers,
                sessions=len(stats["connections"]), commands=stats["commands"], **timing)


def restart_trial(opts, client):
    from folder_upload_test import FolderUpload
    count, folders = opts["wide"][0], opts["wide_folders"]
    workers = opts["workers"]
    cutoff = opts["restart_after"]
    fixture = FolderUpload()
    try:
        fixture.setUp()
        fixture.command[0] = "/clients/" + client
        fixture.env["SDL_VIDEO_DRIVER"] = "dummy"
        if count + 4 * folders > SOCKET_BUDGET:
            scale_server(fixture.handler)
        timing = fixture.restart_trial(count, count // folders, cutoff, workers, workers, max(180, count // 90))
        return dict(client=client, case="wide", direction="upload", workers=workers,
                    files=count, subfolders=folders, restart_after=cutoff, **timing)
    finally:
        fixture.doCleanups()


def inside(opts):
    private_loopback()
    link = opts.get("link")
    profile = calibrate_link(link, opts.get("fixed_cc"), opts.get("downlink")) if link else {}
    # Make the server's creation mode deterministic for replacement tests.
    os.umask(0o022)
    if opts["process_server"]:
        # pyftpdlib forks a handler with its live control socket on Linux.
        import multiprocessing as mp
        mp.set_start_method("fork")
    from pyftpdlib.log import config_logging
    config_logging(level=logging.ERROR)
    for case, direction, client, run in opts["jobs"]:
        with tempfile.TemporaryDirectory(dir="/bench") as tmp:
            if case == "sftp-large-file":
                from sftp_desktop_bench import measure
                record = measure(Path(tmp), opts, client, direction)
            elif opts.get("restart_after"):
                record = restart_trial(opts, client)
            else:
                record = trial(Path(tmp), client, case, opts["workers"], direction == "upload", opts["cli"],
                               opts["policy"], opts["wait_refresh"], opts["verify"], opts["nagle"],
                               opts["process_server"], opts["action"], opts["wide"], opts["wide_folders"], link,
                               opts.get("compression", ()), opts.get("large_mib"), opts.get("probe_rtt"),
                               opts.get("downlink"), opts.get("filezilla_plain", False), opts.get("ftpsrv"),
                               opts.get("fixed_streams"), opts.get("sequence", 1), opts.get("populated", False))
            record.update(profile, run=run, planned_runs=opts["runs"], wine=False)
            print(json.dumps(record), flush=True)


def batches(opts):
    # A 4,200-file run per client can consume the entire passive port
    # range before TIME_WAIT expires. Preserve the client rotation across
    # fresh private networks, without restarting any measured trial.
    jobs = []
    sockets = 0
    for case in opts["case"]:
        count = opts["wide"][0] if case == "wide" else CASES[case][0]
        cost = count * (2 if opts["verify"] else 1)
        if case in LEAF_WIDTH:
            cost += 2 * (CASES[case][0] // LEAF_WIDTH[case] + 4)
        if case == "wide":
            cost += 2 * opts["wide_folders"]
        for direction in opts["direction"]:
            for n in range(opts["runs"]):
                clients = opts["clients"]
                offset = n % len(clients)
                for client in clients[offset:] + clients[:offset]:
                    # Reset the loss seed or bandwidth schedule on every new client.
                    if jobs and (sockets + cost > SOCKET_BUDGET or opts.get("link") in ISOLATED_TRIAL):
                        yield jobs
                        jobs, sockets = [], 0
                    jobs.append((case, direction, client, n + 1))
                    sockets += cost
    if jobs:
        yield jobs


def summarize(opts, results):
    for client in opts["clients"]:
        for case in opts["case"]:
            for direction in opts["direction"]:
                samples = [r for r in results if (r["client"], r["case"], r["direction"]) ==
                           (client, case, direction)]
                medians = [f"{key}={statistics.median(r[key] for r in samples):.6f}"
                           for key in ("active_s", "warm_s", "action_s", "ready_s", "setup_s", "action_queue_s", "seconds", "payload_s", "publish_s", "session_spread_s",
                                       "wall_s", "queue_s", "refresh_s", "cpu_s", "peak",
                                       "loaded_median_ms", "loaded_p95_ms") if key in samples[0]]
                print(f"{client:20} {case:10} {direction:10} median", *medians)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("binaries", type=Path, nargs="*", default=[ROOT / "miftp"])
    args.add_argument("--runs", type=int, choices=range(1, 11), default=3)
    args.add_argument("--restart-after", type=int, metavar="FILES",
                      help="Interrupt a staged folder after FILES completed writes and time recovery")
    args.add_argument("--rustfxp", type=Path, help="Also time RustFXP 0.1.4 Quick transfers using this Linux executable")
    args.add_argument("--workers", type=int, default=2, help="1–128 for MiFTP, up to 10 with FileZilla")
    args.add_argument("--verify", action="store_true",
                      help="Enable MiFTP SHA-256 verification and include readback in transfer times")
    args.add_argument("--process-server", action="store_true",
                      help="Give each plain FTP session its own server process in smoke, small or wide")
    args.add_argument("--fixed-cc", choices=("cubic", "bbr"),
                      help="Lock all clients to the specified TCP algorithm on the isolated --link route")
    args.add_argument("--fixed-streams", type=int, metavar="N",
                      help="Disable automatic concurrency for a native server comparison and request 1–32 streams")
    args.add_argument("--populated", action="store_true",
                      help="Upload --case large-file into a directory with one unrelated file and verify it is untouched")
    args.add_argument("--sequence", type=int, default=1, metavar="N",
                      help="Submit 2–8 separate large uploads from one connected desktop with --large-mib per file")
    args.add_argument("--ftpsrv", type=Path, metavar="EXECUTABLE",
                      help="Measure --case large-file --action with a native ftpsrv-posix server and Turbo enabled")
    args.add_argument("--filezilla-plain", action="store_true",
                      help="Use a plain FTP Site Manager profile and check that neither client sends AUTH")
    args.add_argument("--downlink-mbps", type=int, metavar="RATE",
                      help="Give server replies and downloads an independent link at 1–10000 Mbit/s")
    args.add_argument("--link", choices=LINKS, help="Isolated netem round trip and rate: lan and ethernet 1 ms/1 Gbit, "
                      "wan and broadband 40 ms/100 Mbit, longhaul and routed 100 ms/1 Gbit, distant 200 ms/1 Gbit, distant-100 200 ms/100 Mbit, "
                      "shifting 80 ms/500 Mbit falling to 80 Mbit for 3 s after 32 MiB, "
                      "variable 80 ms/250 Mbit and lossy 30 ms/80 Mbit with jitter and loss. Ethernet, broadband, "
                      "routed, distant, distant-100, shifting, variable and lossy use MTU 1500.")
    args.add_argument("--large-mib", type=int, help="MiB per file plus 11 bytes, up to 4096 MiB per workload")
    args.add_argument("--compress-client", metavar="BASENAME", action="append", default=[],
                      help="Enable MODE Z for this MiFTP binary, advertising it to all clients")
    args.add_argument("--nagle", action="store_true",
                      help="Enable Nagle's algorithm on the server's FTP control sockets")
    args.add_argument("--case", choices=CASES, action="append")
    args.add_argument("--wide-count", type=int, help="Files per --case wide folder (default 4200, maximum 1000000)")
    args.add_argument("--wide-bytes", type=int, help="Bytes per file for --case wide (default 8192)")
    args.add_argument("--wide-folders", type=int, default=0,
                      help="Distribute --case wide files across this many subfolders (default flat)")
    args.add_argument("--wide-command-ms", type=float, default=0,
                      help="Delay each FTP command in its own login's process (0–100 ms, requires --process-server --case wide)")
    args.add_argument("--direction", choices=("download", "upload"), action="append")
    args.add_argument("--no-filezilla", action="store_true")
    args.add_argument("--action", action="store_true",
                      help="Measure a connected desktop's transfer command through final data or publication")
    args.add_argument("--sftp-rtt", type=int, default=0, metavar="MS",
                      help="Add an uncapped relay delay to --action --case sftp-large-file instead of --link")
    args.add_argument("--probe-rtt", action="store_true",
                      help="Measure round-trip delay under load on a separate loopback socket")
    args.add_argument("--wait-refresh", action="store_true",
                      help="Time the final desktop directory refresh after upload publication")
    args.add_argument("--cli", action="store_true", help="Measure MiFTP command launch through exit (no desktop clients)")
    args.add_argument("--policy", choices=("overwrite", "skip", "resume"), default="overwrite",
                      help="MiFTP conflict policy for CLI trials")
    opts = args.parse_args()
    if opts.populated and (opts.case != ["large-file"] or not opts.action or opts.direction != ["upload"] or
                           opts.cli or opts.ftpsrv):
        args.error("--populated requires --action --case large-file --direction upload on the plain FTP fixture")
    if opts.rustfxp and (not opts.action or opts.cli or not opts.case or opts.sequence != 1 or
                         not set(opts.case) <= {"small", "large", "large-file"} or opts.ftpsrv or
                         opts.process_server or opts.verify or opts.compress_client or opts.wait_refresh or
                         not opts.rustfxp.is_file() or not os.access(opts.rustfxp, os.X_OK)):
        args.error("--rustfxp requires an executable and --action with plain FTP small, large or large-file")
    sftp = "sftp-large-file" in (opts.case or [])
    if sftp and (opts.case != ["sftp-large-file"] or not opts.action or opts.filezilla_plain or
                 opts.process_server or opts.nagle or opts.wait_refresh or opts.workers > 32):
        args.error("Use --case sftp-large-file --action with up to 32 workers and no FTP-specific options")
    if opts.sftp_rtt and (not sftp or opts.link or not 1 <= opts.sftp_rtt <= 500):
        args.error("--sftp-rtt needs --case sftp-large-file without --link and 1–500 ms")
    if opts.sequence != 1 and (not 2 <= opts.sequence <= 8 or not opts.action or opts.direction != ["upload"] or
                               opts.case not in (["large-file"], ["ftps-large-file"]) or not opts.large_mib or
                               opts.link == "shifting" or opts.verify or opts.wait_refresh or opts.probe_rtt or
                               opts.cli or opts.process_server or opts.nagle or opts.compress_client):
        args.error("--sequence needs 2–8 uploads, --action --direction upload --large-mib N, "
                   "--case large-file or ftps-large-file, without network changes or probes")
    if opts.fixed_streams is not None and (not opts.ftpsrv or not 1 <= opts.fixed_streams <= 32):
        args.error("--fixed-streams requires --ftpsrv and a value between 1 and 32")
    if opts.ftpsrv:
        if (opts.case != ["large-file"] or not opts.action or opts.cli or opts.verify or opts.nagle or
                opts.process_server or opts.wait_refresh or opts.compress_client or
                not (opts.filezilla_plain or opts.no_filezilla)):
            args.error("--ftpsrv needs --case large-file --action with --filezilla-plain or --no-filezilla")
        if not opts.ftpsrv.is_file() or not os.access(opts.ftpsrv, os.X_OK):
            args.error("--ftpsrv needs an executable file")
    if opts.filezilla_plain and (opts.cli or opts.no_filezilla or set(opts.case or []) & TLS_CASES):
        args.error("--filezilla-plain requires FileZilla and plain FTP cases only")
    if opts.fixed_cc and not opts.link:
        args.error("--fixed-cc requires --link")
    if opts.downlink_mbps is not None and (opts.link not in ETHERNET or opts.link == "shifting" or
                                           not 1 <= opts.downlink_mbps <= 10000):
        args.error("--downlink-mbps requires 1–10000 Mbit/s and ethernet, routed, broadband, distant, distant-100, variable or lossy")
    if opts.probe_rtt and (not opts.link or not opts.action or not opts.case or
                           not set(opts.case) <= LARGE_CASES | {"parallel", "burst", "structured"}):
        args.error("--probe-rtt requires --link, --action and a large file, parallel, burst or structured case")
    if opts.link == "shifting" and (opts.large_mib is None or opts.large_mib < 128 or not opts.action):
        args.error("--link shifting requires --action and --large-mib of at least 128")
    if opts.large_mib is not None and (not opts.case or not set(opts.case) <= LARGE_CASES | {"parallel", "burst"} or
                                       any(not 1 <= opts.large_mib * CASES[c][0] <= 4096 for c in opts.case)):
        args.error("--large-mib requires 1–4096 MiB in total per large, large-file, ftps-large, ftps-large-file, sftp-large-file, "
                   "parallel or burst trial")
    count, size, delay, rate = CASES["wide"]
    if opts.wide_command_ms:
        if not opts.process_server or "wide" not in (opts.case or []) or not 0 <= opts.wide_command_ms <= 100:
            args.error("--wide-command-ms requires --process-server --case wide and 0–100 ms")
        delay = opts.wide_command_ms / 1000
    if opts.wide_count is not None or opts.wide_bytes is not None or opts.wide_folders:
        if "wide" not in (opts.case or []):
            args.error("--wide-count, --wide-bytes and --wide-folders require --case wide")
        if opts.wide_count is not None:
            count = opts.wide_count
        if opts.wide_bytes is not None:
            size = opts.wide_bytes
        if not 1 <= count <= 1_000_000 or not 0 <= size <= 128 * MIB:
            args.error("--wide-count must be 1–1000000 and --wide-bytes must be 0–134217728")
        if not 0 <= opts.wide_folders <= count:
            args.error("--wide-folders must be between zero and the number of files")
    if opts.process_server and (not opts.case or not set(opts.case) <= {"smoke", "small", "wide"} or
                                opts.verify or opts.wait_refresh):
        args.error("--process-server requires --case smoke, small or wide without --verify or --wait-refresh")
    folders = {"smoke", "delay", "small", "wide", "parallel", "burst", "limited", "nested", "mixed",
               "onefolder", "structured", *LARGE_CASES, *LEAF_WIDTH}
    if opts.action and (opts.cli or (opts.verify and not sftp) or not set(opts.case or []) <= folders):
        args.error("--action requires a supported desktop trial. Only sftp-large-file accepts --verify")
    if opts.restart_after is not None:
        if (opts.case != ["wide"] or opts.direction != ["upload"] or not opts.no_filezilla or opts.cli or
                opts.action or opts.verify or opts.process_server or opts.nagle or opts.wide_bytes is not None):
            args.error("--restart-after needs --case wide --direction upload --no-filezilla and its own file sizes")
        if (count < 512 or opts.wide_folders < 8 or count % opts.wide_folders or
                count // opts.wide_folders < 12 or not 0 < opts.restart_after < count):
            args.error("Recovery needs 512+ files evenly split across 8+ folders of 12+ files, interrupted before the end")
    miftp_only = opts.cli or opts.no_filezilla
    if opts.verify and not miftp_only:
        args.error("--verify requires --cli or --no-filezilla")
    limit = 128 if miftp_only else 10
    if not 1 <= opts.workers <= limit:
        args.error(f"--workers must be between 1 and {limit}")
    if opts.wait_refresh and (opts.cli or not opts.no_filezilla or opts.direction != ["upload"] or
                              not opts.case or not set(opts.case) <= {"smoke", "small", "delay", "mixed", "ftpsdelay", "ftpssingle"}):
        args.error("--wait-refresh requires --no-filezilla --direction upload and --case smoke, small, delay, mixed, ftpsdelay or ftpssingle")
    if RECOVERED.intersection(opts.case or []) and (opts.cli or not opts.no_filezilla or opts.verify or
                                                   opts.direction != ["upload"]):
        args.error("Recovery tests require --no-filezilla --direction upload without --cli or --verify")
    selected_dates = SELECTED_DATES.intersection(opts.case or [])
    if (selected_dates or "selection" in (opts.case or [])) and (opts.cli or not opts.no_filezilla):
        args.error("Individual queue rows require --no-filezilla")
    if not opts.cli and opts.policy != "overwrite":
        args.error("Alternate conflict policies require --cli")
    if not opts.cli and "private" in (opts.case or []):
        args.error("Private replacement trials require --cli to avoid desktop conflict prompts")
    if (selected_dates or {"missingdates", "wide-dates"}.intersection(opts.case or [])) and (not miftp_only or opts.direction != ["download"]):
        args.error("Missing date trials require --cli or --no-filezilla and --direction download")
    if set(ADMISSION).intersection(opts.case or []) and (not opts.cli or opts.direction != ["download"]):
        args.error("Login limit trials require --cli --direction download")
    if "partial" in (opts.case or []) and (not opts.cli or opts.direction != ["upload"]):
        args.error("Partial MLST trials require --cli --direction upload")
    if "replace" in (opts.case or []) and (not opts.cli or opts.direction != ["upload"] or opts.policy != "overwrite"):
        args.error("Replacement trials require --cli --direction upload --policy overwrite")
    if "listonly" in (opts.case or []) and (not opts.cli or opts.direction != ["upload"]):
        args.error("LIST-only trials require --cli --direction upload to check timestamps")
    import pyftpdlib
    tools = ["bwrap"]
    if opts.link:
        tools.append("setpriv")
    if TLS_CASES.intersection(opts.case or []):
        tools.append("openssl")
    if not opts.cli:
        tools.extend(["xvfb-run", "Xvfb", "xauth", "dbus-run-session"])
    if not opts.no_filezilla and not opts.cli:
        tools.extend(["filezilla", "xdotool"])
    elif opts.action:
        tools.append("xdotool")
    for tool in tools:
        if not shutil.which(tool):
            args.error(f"Missing benchmark dependency: {tool}")
    output = ROOT / "build/measure"
    output.mkdir(parents=True, exist_ok=True)
    clients = [] if opts.no_filezilla or opts.cli else ["FileZilla"]
    binds = []
    if opts.ftpsrv:
        binds += ["--ro-bind", opts.ftpsrv.resolve(), "/ftpsrv"]
    if opts.rustfxp:
        clients.append("rustFXP")
        binds += ["--ro-bind", opts.rustfxp.resolve(), "/clients/rustFXP"]
    for path in opts.binaries:
        if path.name in {"FileZilla", "rustFXP"} or path.name in clients or not path.is_file() or not os.access(path, os.X_OK):
            args.error("Provide executable paths with unique basenames")
        clients.append(path.name)
        binds += ["--ro-bind", path.resolve(), "/clients/" + path.name]
    if opts.compress_client and (not opts.case or not set(opts.case) <= {"structured", "large", "parallel", "ftps-large"}
                                 or not (opts.action or opts.cli) or not opts.no_filezilla
                                 or not set(opts.compress_client) <= set(clients)):
        args.error("--compress-client needs a named MiFTP binary, --no-filezilla, --action or --cli, and a large-file case")
    data = dict(clients=clients, action=opts.action, workers=opts.workers, runs=opts.runs, cli=opts.cli, policy=opts.policy,
                compression=opts.compress_client, fixed_cc=opts.fixed_cc, downlink=opts.downlink_mbps or 0,
                filezilla_plain=opts.filezilla_plain, sftp_rtt=opts.sftp_rtt,
                ftpsrv=hashlib.sha256(opts.ftpsrv.read_bytes()).hexdigest() if opts.ftpsrv else None,
                fixed_streams=opts.fixed_streams, sequence=opts.sequence, populated=opts.populated,
                process_server=opts.process_server, link=opts.link, wide=(count, size, delay, rate), wide_folders=opts.wide_folders,
                restart_after=opts.restart_after, large_mib=opts.large_mib, probe_rtt=opts.probe_rtt,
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
                   "--ro-bind", ROOT / "packaging/smoke_server.py", "/scripts/smoke_server.py",
                   "--ro-bind", ROOT / "assets", "/clients/assets",
                   "--ro-bind", modules, "/deps", "--bind", output, "/out", *binds]
        if sftp:
            import asyncssh
            for module in ("sftp_desktop_bench.py", "sftp_performance_test.py"):
                command += ["--ro-bind", Path(__file__).with_name(module).resolve(), "/scripts/" + module]
            ssh_modules = Path(asyncssh.__file__).resolve().parents[1]
            if ssh_modules != modules:
                command += ["--ro-bind", ssh_modules, "/sshdeps"]
                env["PYTHONPATH"] += ":/sshdeps"
        if opts.process_server:
            command += ["--tmpfs", "/dev/shm"]
        if opts.compress_client:
            for module in ("compression_test.py", "integrity_test.py"):
                command += ["--ro-bind", Path(__file__).with_name(module).resolve(), "/scripts/" + module]
        if opts.restart_after:
            for name in ("folder_upload", "restart", "scale", "e2e"):
                module = f"{name}_test.py"
                command += ["--ro-bind", Path(__file__).with_name(module).resolve(), "/scripts/" + module]
        for key, value in env.items():
            command += ["--setenv", key, value]
        if not opts.cli:
            x11 = Path(shutil.which("Xvfb")).resolve().parent.parent
            command += ["--ro-bind", x11, "/x11"]
        if opts.link:
            # SETFCAP is required to remap sandbox UID 0 into the child user namespace.
            command += ["--uid", "0", "--gid", "0", "--cap-add", "CAP_NET_ADMIN", "--cap-add", "CAP_SETFCAP",
                        "python3", "-c", "import performance_test as p,sys; "
                        "p.shape_link(sys.argv[1], sys.argv[2], sys.argv[5:], sys.argv[3], int(sys.argv[4]))",
                        opts.link, os.readlink("/proc/self/ns/net"), opts.fixed_cc or "", str(data["downlink"])]
        if not opts.cli:
            command += ["xvfb-run", "-e", "/out/xvfb.log", "-a", "-s",
                        "-screen 0 1280x960x24 -extension GLX -nolisten tcp", "dbus-run-session", "--"]
        command += ["python3", "-c",
                    "import performance_test as p,sys,json; p.inside(json.loads(sys.argv[1]))"]
        results = []
        for jobs in batches(data):
            with subprocess.Popen([*command, json.dumps(dict(data, jobs=jobs))],
                                  stdout=subprocess.PIPE, text=True) as child:
                start = len(results)
                for line in child.stdout:
                    print(line, end="", flush=True)
                    if line.startswith('{"client":'):
                        results.append(json.loads(line))
                if child.wait():
                    raise subprocess.CalledProcessError(child.returncode, child.args)
                if len(results) - start != len(jobs):
                    raise AssertionError("Benchmark did not return all planned measurements")
        summarize(data, results)


if __name__ == "__main__":
    main()
