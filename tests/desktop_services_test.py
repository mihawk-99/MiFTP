#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Test desktop notifications and missing-keyring behavior on a private test bus."""

import json
import logging
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time

import dbus
import dbus.service
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import Gio, GLib
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

BINARY = Path(__file__).resolve().parents[1] / "miftp"
INTERFACE = "org.freedesktop.Notifications"
SECRET = "isolated-test-only"


class Desktop(dbus.service.Object):
    def __init__(self, bus):
        self.events = []
        name = dbus.service.BusName(INTERFACE, bus=bus, do_not_queue=True)
        super().__init__(name, "/org/freedesktop/Notifications")

    @dbus.service.method(INTERFACE, out_signature="as")
    def GetCapabilities(self):
        return ["body"]

    @dbus.service.method(INTERFACE, out_signature="ssss")
    def GetServerInformation(self):
        return "Test", "MiFTP", "1.0", "1.2"

    @dbus.service.method(INTERFACE, in_signature="susssasa{sv}i", out_signature="u")
    def Notify(self, name, replaces, icon, title, message, actions, hints, timeout):
        self.events.append((name, icon or hints.get('image-path'), title, message))
        return len(self.events)


def test_desktop(root, bus_address, desktop):
    server_root = root / "server"
    server_root.mkdir()
    config = root / "config/miftp"
    config.mkdir(parents=True)
    (root / "runtime").mkdir(mode=0o700)
    env = dict(os.environ, HOME=str(root), XDG_CONFIG_HOME=str(root / "config"),
               XDG_DATA_HOME=str(root / "data"), XDG_CACHE_HOME=str(root / "cache"),
               XDG_RUNTIME_DIR=str(root / "runtime"), SDL_VIDEO_DRIVER="dummy",
               SDL_RENDER_DRIVER="software", MIFTP_REDUCED_MOTION="1",
               DBUS_SESSION_BUS_ADDRESS=bus_address)
    authorizer = DummyAuthorizer()
    authorizer.add_user("fixture", SECRET, str(server_root), perm="elradfmwMT")
    FTPHandler.authorizer = authorizer
    server = FTPServer(("127.0.0.1", 0), FTPHandler)
    port = server.socket.getsockname()[1]
    thread = threading.Thread(target=server.serve_forever, args=(.05,), daemon=True)
    thread.start()
    context = GLib.MainContext.default()
    try:
        for enabled in (False, True):
            desktop.events.clear()
            local = root / f"file-{enabled}"
            local.write_text("example")
            row = dict(protocol="ftp", host="127.0.0.1", port=port, user="fixture",
                       upload=True, local=str(local), remote="/" + local.name,
                       size=7, priority=2, paused=False, started=False, outcome=0)
            queue = config / "queue.json"
            queue.write_text(json.dumps({"rows": [row]}))
            settings = dict(layout=dict(notify=enabled), sites=[], bookmarks=[])
            (config / "desktop.json").write_text(json.dumps(settings))
            child = subprocess.Popen([BINARY, "-H", "127.0.0.1", "-P", str(port),
                                      "-u", "fixture", "-p", SECRET, "gui", "/"], env=env)
            try:
                end = time.monotonic() + 12
                finished = None
                while time.monotonic() < end:
                    while context.pending():
                        context.iteration(False)
                    assert child.poll() is None
                    if json.loads(queue.read_text())["rows"][0]["outcome"] == 1:
                        finished = finished or time.monotonic()
                        if desktop.events or (not enabled and time.monotonic() - finished > .5):
                            break
                    time.sleep(.01)
                else:
                    raise AssertionError((finished, desktop.events))
            finally:
                if child.poll() is None:
                    child.terminate()
                try:
                    child.wait(4)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                    raise
            assert (server_root / local.name).read_text() == "example"
            assert not json.loads((config / "quickconnect.json").read_text())["keyring"]
            assert all(SECRET not in p.read_text() for p in config.glob("*.json"))
            assert len(desktop.events) == int(enabled)
            if enabled:
                app, icon, title, body = desktop.events[0]
                assert app == title == "MiFTP" and icon == "io.github.mihawk99.MiFTP", desktop.events
                assert body.startswith("Uploaded 1 file") and SECRET not in body
        print("PASS private D-Bus notifications on/off and missing-keyring fallback")
    finally:
        server.close_all()
        thread.join(2)


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    DBusGMainLoop(set_as_default=True)
    private = Gio.TestDBus.new(Gio.TestDBusFlags.NONE)
    private.up()
    try:
        address = private.get_bus_address()
        bus = dbus.bus.BusConnection(address)
        try:
            with tempfile.TemporaryDirectory(prefix="miftp-services-") as folder:
                test_desktop(Path(folder), address, Desktop(bus))
        finally:
            bus.close()
    finally:
        private.down()
