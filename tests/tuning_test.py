#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Time the optimized tuner with a synthetic, read-only loopback FTP server."""

from collections import defaultdict
import os
from pathlib import Path
import re
import socket
import socketserver
import subprocess
import threading
import time


class Server(socketserver.ThreadingTCPServer):
    request_queue_size = 64


class FTP(socketserver.StreamRequestHandler):
    disable_nagle_algorithm = True

    def handle(self):
        server = self.server
        server.logins += 1
        self.connection.settimeout(8)
        data = None
        try:
            # Login cost is intentionally much higher than a data command.
            time.sleep(.120)
            self.wfile.write(b"220 Ready\r\n")
            for line in self.rfile:
                cmd, _, args = line.decode().strip().partition(" ")
                if cmd == "USER" and args == "no-session":
                    server.refused += 1
                    reply = "421 No session available"
                elif cmd == "USER":
                    reply = "230 Ready"
                elif cmd == "TYPE":
                    reply = "200 Binary"
                elif cmd == "PASV":
                    data = socket.create_server(("127.0.0.1", 0))
                    data.settimeout(5)
                    port = data.getsockname()[1]
                    reply = f"227 Passive (127,0,0,1,{port // 256},{port % 256})"
                elif cmd == "PRETR":
                    offset, count, path = args.split(" ")
                    _, kind, name = path.split("/")
                    server.reads[kind].append((name, int(offset), int(count)))
                    self.wfile.write(b"150 Start\r\n")
                    conn, _ = data.accept()
                    data.close()
                    with conn:
                        # One lane caps the serial case. Others overlap.
                        with server.gates[kind]:
                            # The first two settings can encounter a cold
                            # backend. The server still has just one lane.
                            # Leave room for scheduler jitter in the
                            # two-read warm confirmation on busy CI hosts.
                            if kind in ("cold", "capped"):
                                time.sleep(.090 if len(server.reads[kind]) <= 6 else .050)
                            else:
                                time.sleep(.018)
                            conn.sendall(bytes(int(count)))
                    reply = "226 Complete"
                else:
                    server.unexpected.append(cmd)
                    reply = "500 Unknown"
                self.wfile.write((reply + "\r\n").encode())
        finally:
            if data is not None:
                data.close()


def run():
    with Server(("127.0.0.1", 0), FTP) as server:
        server.logins = server.refused = 0
        server.reads = defaultdict(list)
        server.unexpected = []
        server.gates = {k: threading.Semaphore(1 if k in ("serial", "cold", "capped") else 8)
                        for k in ("mixed", "large", "serial", "cold", "capped")}
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = subprocess.run(
                ["blood", "test", "--release", "--show-output", "-k", "Optimizer loopback"],
                cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=120,
                env=dict(os.environ, BLOOD_NO_VERDICT_CACHE="1",
                         MIFTP_TUNING_PORT=str(server.server_address[1])))
        finally:
            server.shutdown()
            thread.join()
    text = result.stdout + result.stderr
    assert result.returncode == 0, text[-3000:]
    for line in text.splitlines():
        if "probe " in line:
            print(line)
    print("logins", server.logins, "bytes", {k: sum(n for _, _, n in v) for k, v in server.reads.items()})
    assert not server.unexpected, server.unexpected
    assert set(server.reads) == set(server.gates)
    assert server.refused == 1, f"refused connection attempted {server.refused} times"
    tested = sum(map(int, re.findall(r"tested=(\d+)", text)))
    assert server.logins - server.refused == tested, "connections must be reused across widths"
    assert len(set(name for name, _, _ in server.reads["mixed"])) > 1
    assert all(name.startswith("file-") for name, _, _ in server.reads["mixed"])
    assert len(set(offset for _, offset, _ in server.reads["large"])) > 1
    assert all(sum(n for _, _, n in v) <= 15 * 1024**2 + 512 * 1024 for v in server.reads.values())
    assert re.search(r"probe serial workers=[12] ", text), text
    assert re.search(r"probe large workers=[48] ", text), text
    assert re.search(r"probe cold workers=[12] ", text), text
    assert re.search(r"probe capped workers=[12] .*tested=3 ", text), text


if __name__ == "__main__":
    run()
