#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Listen through libatspi on a disposable session bus and X display."""

import os
from pathlib import Path
import subprocess
import time
import unittest
from unittest.mock import patch

from accessibility_test import DesktopTest


class AnnouncementTest(DesktopTest):
    def launch(self):
        self.env.update(ATSPI_DBUS_IMPLEMENTATION="dbus-daemon", GSETTINGS_BACKEND="memory")
        # Allow activation of AT-SPI alone. A full session can launch portals
        # and unrelated desktop services in response to SDL's startup probes.
        services = self.home / ".services"
        services.mkdir()
        atspi = Path("/usr/share/dbus-1/services/org.a11y.Bus.service")
        (services / atspi.name).symlink_to(atspi)
        config = self.home / ".session.conf"
        config.write_text(f"""<busconfig><type>session</type><listen>unix:tmpdir=/tmp</listen>
          <servicedir>{services}</servicedir>
          <policy context="default"><allow send_destination="*"/><allow receive_sender="*"/>
          <allow own="*"/></policy></busconfig>""")
        # Keep the isolated session alive until both the app and listener exit.
        bus = subprocess.Popen(
            ["dbus-run-session", f"--config-file={config}", "--", "sh", "-c",
             'echo "$DBUS_SESSION_BUS_ADDRESS"; exec cat >/dev/null'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=self.env, text=True)
        self.addCleanup(self.stop, bus)
        self.addCleanup(bus.wait, 5)
        self.addCleanup(bus.stdout.close)
        self.addCleanup(bus.stdin.close)
        address = bus.stdout.readline().strip()
        self.assertTrue(address.startswith("unix:"))
        self.env.update(DBUS_SESSION_BUS_ADDRESS=address, MIFTP_ATSPI="1")
        self.enterContext(patch.dict(os.environ, self.env, clear=True))
        import gi
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi, GLib

        self.assertEqual(Atspi.init(), 0)
        self.addCleanup(Atspi.exit)
        self.spi = Atspi
        self.context = GLib.MainContext.default()
        self.events = []
        self.listener = Atspi.EventListener.new(lambda event, *args: self.events.append(event))
        self.assertTrue(self.listener.register("object:announcement"))
        self.addCleanup(self.listener.deregister, "object:announcement")
        (self.home / "AAA").mkdir()
        (self.home / "BBB").mkdir()
        return super().launch()

    def expect(self, label):
        until = time.monotonic() + 5
        while time.monotonic() < until:
            self.assertIsNone(self.app.poll())
            while self.context.iteration(False):
                pass
            for event in self.events:
                self.assertNotIn("NeverReadThis", event.any_data)
            for event in self.events:
                if label in event.any_data:
                    self.assertEqual(event.detail1, 1)  # polite
                    self.events.clear()
                    return event.source
            time.sleep(.02)
        self.fail(f"No AT-SPI announcement for {label!r}: {[e.any_data for e in self.events]}")

    def test_focus(self):
        self.start(1600, 1000, 1)
        source = self.expect("Host")
        source.clear_cache()
        self.assertEqual(source.get_name(), "Host")
        self.assertTrue(source.get_state_set().contains(self.spi.StateType.FOCUSED))
        self.assertEqual(source.get_role(), self.spi.Role.PANEL)
        app = source.get_application()
        self.assertEqual(app.get_name(), "MiFTP")
        self.assertEqual(app.get_process_id(), self.app.pid)
        frame = app.get_child_at_index(0)
        self.assertEqual(frame.get_role(), self.spi.Role.FRAME)
        self.assertEqual(frame.get_child_at_index(0), source)
        self.tool("key", "Tab")
        self.expect("Username")
        self.tool("type", "NeverReadThis")
        self.tool("key", "Tab")
        self.expect("Password")
        self.tool("type", "NeverReadThis")
        time.sleep(.15)
        while self.context.iteration(False):
            pass
        self.assertFalse(self.events, "Editing must not echo keystrokes or replay the label")
        source.clear_cache()
        self.assertEqual(source.get_name(), "Password")
        # Empty host validation is entirely local.
        self.tool("key", "Return")
        self.expect("Error: Host")
        self.tool("key", "F6")
        self.expect("Local site")
        self.tool("key", "Home")
        self.expect("AAA")
        self.tool("key", "Down")
        self.expect("BBB")
        # The caret can move to AAA without changing the selected folder.
        self.tool("key", "ctrl+Up")
        self.expect("AAA")
        self.tool("key", "shift+Delete")
        source = self.expect("Delete permanently?")
        source.clear_cache()
        summary = source.get_name()
        self.assertTrue(summary.startswith("Delete permanently?"), summary)
        self.assertIn("Local site: BBB", summary)
        self.assertIn("including hidden items", summary)
        self.assertNotIn(str(self.home), summary)
        self.tool("key", "Escape", "Down")
        self.expect("BBB")
        # Select Change permissions for the disposable folder. From the
        # numeric field, back-tab over Apply to the recursion checkbox.
        self.tool("key", "shift+F10", "Home", *["Down"] * 5)
        self.expect("Change permissions…")
        self.tool("key", "Return")
        self.expect("Numeric value")
        self.tool("key", "shift+Tab", "shift+Tab")
        self.expect("Recurse into subdirectories, Off")
        self.tool("key", "space")
        self.expect("Recurse into subdirectories, On")
        self.tool("key", "space")
        self.expect("Recurse into subdirectories, Off")
        self.tool("key", "Escape")
        self.expect("BBB")
        self.tool("key", "F6")
        self.expect("Queued files")
        self.tool("key", "Right")
        self.expect("Failed transfers")
        self.tool("key", "F10")
        self.expect("Site Manager")
        self.tool("key", "Down")
        self.expect("New tab")
        self.tool("key", "Escape", "shift+F6", "ctrl+shift+n")
        self.expect("Create directory")
        self.tool("key", "Tab")
        self.expect("Cancel")
        self.tool("key", "Tab")
        self.expect("Create directory. Create")
        self.tool("key", "Escape", "ctrl+shift+l")
        self.expect("Site local")
        self.tool("windowunmap", self.window)
        for _ in range(50):
            time.sleep(.02)
            source.clear_cache()
            if not source.get_name() and not source.get_state_set().contains(self.spi.StateType.SHOWING):
                break
        self.assertEqual(source.get_name(), "")
        self.assertFalse(source.get_state_set().contains(self.spi.StateType.FOCUSED))
        frame.clear_cache()
        self.assertFalse(source.get_state_set().contains(self.spi.StateType.SHOWING))
        self.assertFalse(frame.get_state_set().contains(self.spi.StateType.SHOWING))
        self.tool("windowmap", "--sync", self.window)
        # A mapped but unfocused window is visible without sharing its selection.
        for _ in range(50):
            time.sleep(.02)
            source.clear_cache()
            if source.get_state_set().contains(self.spi.StateType.SHOWING):
                break
        self.assertTrue(source.get_state_set().contains(self.spi.StateType.SHOWING))
        self.assertEqual(source.get_name(), "")
        self.tool("windowfocus", "--sync", self.window)
        self.expect("Site local")
        self.tool("key", "ctrl+q")
        self.assertEqual(self.app.wait(5), 0)

        # Normal launches stay private. A missing bus must also leave the
        # desktop usable, including graceful shutdown.
        for mode in ("disabled", "unavailable"):
            with self.subTest(mode=mode):
                if mode == "disabled":
                    del self.env["MIFTP_ATSPI"]
                else:
                    self.env.update(MIFTP_ATSPI="1", AT_SPI_BUS_ADDRESS=f"unix:path={self.home}/missing")
                super().launch()
                self.tool("key", "Tab", "F6")
                self.tool("key", "ctrl+q")
                self.assertEqual(self.app.wait(5), 0)
                while self.context.iteration(False):
                    pass
                self.assertFalse(self.events)


if __name__ == "__main__":
    unittest.main(verbosity=2)
