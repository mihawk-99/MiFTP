# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Run a release fixture without closing a live kqueue from another thread."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import threading


@contextmanager
def serving(server):
    port = server.socket.getsockname()[1]
    stop = threading.Event()

    def poll():
        try:
            while not stop.is_set():
                server.ioloop.loop(timeout=.05, blocking=False)
        finally:
            server.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(poll)
        try:
            yield port
        finally:
            stop.set()
            # The polling thread owns cleanup. Report any thread failure to CI.
            task.result()
