#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Check a local Flatpak's libsecret helper against an isolated dummy Secret portal."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile
import threading

import dbus
import dbus.lowlevel
import dbus.service
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib

from verify import APP, verify


class Portal(dbus.service.Object):
    def __init__(self, bus):
        self.bus = bus
        self.calls = 0
        self.fixture = os.urandom(64)
        name = dbus.service.BusName("org.freedesktop.portal.Desktop", bus=bus, do_not_queue=True)
        super().__init__(name, "/org/freedesktop/portal/desktop")

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="ss", out_signature="v")
    def Get(self, interface, prop):
        assert interface == "org.freedesktop.portal.Secret" and prop == "version"
        return dbus.UInt32(1)

    @dbus.service.method("org.freedesktop.portal.Secret", in_signature="ha{sv}", out_signature="o",
                         sender_keyword="sender")
    def RetrieveSecret(self, fd, options, sender):
        self.calls += 1
        client = sender[1:].replace(".", "_")
        path = f"/org/freedesktop/portal/desktop/request/{client}/{options['handle_token']}"
        with os.fdopen(fd.take(), "wb") as pipe:
            pipe.write(self.fixture)

        def reply():
            signal = dbus.lowlevel.SignalMessage(path, "org.freedesktop.portal.Request", "Response")
            signal.set_destination(sender)
            signal.append(0, {}, signature="ua{sv}")
            self.bus.send_message(signal)

        GLib.idle_add(reply)
        return path


def exercise(app, home, env, portal):
    # Expose only the fake session and the disposable home to each helper.
    command = ["flatpak", "build", "--runtime", "--readonly", "--unshare=network",
               "--nofilesystem=host:reset", f"--bind-mount=/fixture={home}",
               "--env=DBUS_SESSION_BUS_ADDRESS=unix:path=/fixture/bus",
               "--env=HOME=/fixture", "--env=XDG_DATA_HOME=/fixture/data",
               app, "/app/libexec/miftp-keyring"]
    attrs = ["--", "application", APP, "host", "fixture.invalid", "port", "21", "user", "sample"]
    sample = b"temporary sample"
    kwargs = dict(env=env, cwd=home, timeout=30, stdout=subprocess.PIPE)
    subprocess.run([*command, "store", "--label=MiFTP test", *attrs], input=sample, check=True, **kwargs)
    result = subprocess.run([*command, "lookup", *attrs], check=True, **kwargs)
    assert result.stdout == sample and portal.calls >= 2
    attrs[2] += ".ftps"
    other = subprocess.run([*command, "lookup", *attrs], **kwargs)
    assert other.returncode == 1 and not other.stdout
    attrs[2] = APP + ".sftp"
    attrs.extend(["identity", "password"])
    subprocess.run([*command, "store", "--label=MiFTP test", *attrs], input=sample, check=True, **kwargs)
    assert subprocess.run([*command, "lookup", *attrs], check=True, **kwargs).stdout == sample
    print("PASS Flatpak store, lookup and protocol separation on the private Secret portal")


def test_portal(package):
    DBusGMainLoop(set_as_default=True)
    with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryDirectory(dir="/tmp") as fixture:
        root, home = Path(temp), Path(fixture)
        verify(package, root)
        app = root / "extracted"
        if not (app / "files/libexec/miftp-keyring").is_file():
            raise SystemExit("Rebuild this Flatpak with the libsecret development files installed")
        # No service directories and no activation of system or user services.
        env = dict(PATH="/usr/bin", HOME=fixture, XDG_RUNTIME_DIR=fixture)
        config = home / "session.conf"
        config.write_text(f"""<busconfig><type>session</type><listen>unix:path={home}/bus</listen>
          <policy context="default"><allow send_destination="*"/><allow receive_sender="*"/>
          <allow own="*"/></policy></busconfig>""")
        with subprocess.Popen(["dbus-daemon", f"--config-file={config}", "--nofork", "--print-address"],
                              stdout=subprocess.PIPE, env=env, text=True) as daemon:
            loop = GLib.MainLoop()
            thread = threading.Thread(target=loop.run, daemon=True)
            thread.start()
            try:
                address = daemon.stdout.readline().strip()
                assert address.startswith(f"unix:path={home}/bus")
                exercise(app, home, env, Portal(dbus.bus.BusConnection(address)))
            finally:
                loop.quit()
                thread.join(5)
                daemon.terminate()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("flatpak", type=Path)
    test_portal(parser.parse_args().flatpak.resolve(strict=True))
