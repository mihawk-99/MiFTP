#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Listen through libatspi on a disposable session bus and X display."""

import json
import os
from pathlib import Path
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

from accessibility_test import DesktopTest


class AnnouncementTest(DesktopTest):
    navigation = {"host", "user", "port", "local_path", "remote_path", "local_files",
                  "remote_files", "queue_files", "queue_search", "waiting", "failed", "successful"}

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
        self.changes = []
        watch = Atspi.EventListener.new(lambda event, *args: self.changes.append(event))
        for kind in ("object:active-descendant-changed", "object:property-change", "object:state-changed"):
            self.assertTrue(watch.register(kind))
            self.addCleanup(watch.deregister, kind)
        config = self.home / "cfg/miftp"
        config.mkdir(parents=True, exist_ok=True)
        row = dict(host="NeverReadThis.invalid", port=21, user="NeverReadThis", protocol="ftp",
                   upload=False, local=str(self.home / "private"), remote="/NeverReadThis/report.txt",
                   size=0, priority=2, paused=True, started=False, outcome=0, verify=True, policy="resume")
        failed = dict(row, remote="/NeverReadThis/draft.txt", paused=False, started=True, outcome=4,
                      reason="Published file could not be verified. Check it before retrying. NeverReadThis")
        (config / "queue.json").write_text(json.dumps(dict(version=1, rows=[row, failed])))
        (self.home / "AAA").mkdir()
        (self.home / "BBB").mkdir()
        for name in ("_meta", "meta", "2clair", "éclair"):
            (self.home / name).touch()
        return super().launch()

    def check_prefixes(self):
        # SDL can normalize the AZERTY key for é to 2 in shortcut events.
        # Switch only the isolated Xvfb keyboard, and query the real caret.
        for layout, cases in (("us", (("underscore", "_meta"),)),
                              ("fr", (("eacute", "éclair"), ("2", "2clair")))):
            subprocess.run(["setxkbmap", "-layout", layout], check=True, env=self.env, timeout=5)
            for key, filename in cases:
                self.tool("key", "Home")
                self.expect("AAA")
                self.tool("key", key)
                self.expect(filename)
                self.assertEqual(self.active("local_item").get_name(), filename)
        subprocess.run(["setxkbmap", "-layout", "us"], check=True, env=self.env, timeout=5)

    def check_private(self, text):
        for forbidden in ("NeverReadThis", "127.0.0.1", str(self.home)):
            self.assertNotIn(forbidden, text)

    def collect(self, parent, nodes):
        for index in range(parent.get_child_count()):
            child = parent.get_child_at_index(index)
            self.assertEqual(child.get_parent(), parent)
            self.assertEqual(child.get_index_in_parent(), index)
            self.assertEqual(child.get_application(), parent.get_application())
            self.assertFalse(child.is_text() or child.is_editable_text())
            key = child.get_accessible_id()
            self.assertEqual(child.is_action(), key in self.navigation, key)
            self.assertTrue(key)
            self.assertNotIn(key, nodes)
            nodes[key] = child
            self.assertLess(len(nodes), 50)
            self.collect(child, nodes)

    def active(self, key):
        # Use the listener's cache before explicitly fetching fresh values.
        node = self.nodes[key]
        changes = [e for e in self.changes if e.type == "object:active-descendant-changed"]
        self.assertTrue(changes, key)
        self.assertEqual(changes[-1].source, self.panel)
        self.assertEqual(changes[-1].any_data, node)
        self.assertTrue(node.get_state_set().contains(self.spi.StateType.SHOWING))
        for child in self.nodes.values():
            self.check_private(child.get_name())
            self.check_private(child.get_description())
            self.assertFalse(child.get_state_set().contains(self.spi.StateType.FOCUSED))
        self.changes.clear()
        return node

    def expect(self, label):
        until = time.monotonic() + 5
        while time.monotonic() < until:
            self.assertIsNone(self.app.poll())
            while self.context.iteration(False):
                pass
            for event in self.events + self.changes:
                if isinstance(event.any_data, str):
                    self.check_private(event.any_data)
            for event in self.events:
                self.assertEqual(event.source.get_role(), self.spi.Role.PANEL)
            for first, second in zip(self.events, self.events[1:]):
                self.assertNotEqual(first.any_data, second.any_data, "Repeated announcement")
            for event in self.events:
                if label in event.any_data:
                    self.assertEqual(event.detail1, 1)  # polite
                    self.events.clear()
                    return event.source
            time.sleep(.02)
        self.fail(f"No AT-SPI announcement for {label!r}: {[e.any_data for e in self.events]}")

    def check_cache(self, *, spanish=False):
        # Cross-check libatspi's live cache against GetItems (as a reader
        # attaching now would see it) and GetChildren from the same snapshot.
        from gi.repository import Gio, GLib
        flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
        session = Gio.DBusConnection.new_for_address_sync(self.env["DBUS_SESSION_BUS_ADDRESS"], flags)
        address, = session.call_sync("org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus",
                                     "GetAddress", None, None, 0, 2000).unpack()
        session.close_sync()
        bus = Gio.DBusConnection.new_for_address_sync(address, flags)
        try:
            app = self.panel.app.bus_name
            if spanish:
                # Some libatspi versions translate familiar role names in
                # the reader's locale. Also check the app's on-wire labels.
                path = self.nodes["host"].path
                role, = bus.call_sync(app, path, "org.a11y.atspi.Accessible", "GetLocalizedRoleName",
                                      None, None, 0, 2000).unpack()
                self.assertEqual(role, "campo de texto")
                locale, = bus.call_sync(app, path, "org.freedesktop.DBus.Properties", "Get",
                                        GLib.Variant("(ss)", ("org.a11y.atspi.Accessible", "Locale")),
                                        None, 0, 2000).unpack()
                self.assertEqual(locale, "es")
                actions, = bus.call_sync(app, path, "org.a11y.atspi.Action", "GetActions",
                                         None, None, 0, 2000).unpack()
                self.assertEqual(actions, [("enfocar", "Mover aquí el foco del teclado", "")])
            items, = bus.call_sync(app, "/org/a11y/atspi/cache", "org.a11y.atspi.Cache",
                                   "GetItems", None, None, 0, 2000).unpack()
            self.assertEqual(len(items), len(self.nodes) + 3)
            by_ref = {item[0]: item for item in items}
            for child in [self.panel, *self.nodes.values()]:
                ref = (app, child.path)
                _, _, parent, index, count, interfaces, name, role, description, states = by_ref[ref]
                self.assertEqual(parent, (app, child.get_parent().path))
                self.assertEqual(index, child.get_index_in_parent())
                self.assertEqual(count, child.get_child_count())
                expected = ["org.a11y.atspi.Accessible"]
                if child.get_accessible_id() in self.navigation:
                    expected.append("org.a11y.atspi.Action")
                self.assertEqual(interfaces, expected)
                self.assertEqual(name, child.get_name())
                self.assertEqual(role, child.get_role())
                self.assertEqual(description, child.get_description())
                self.assertEqual(states, [sum(1 << i for i in child.get_state_set().get_states()), 0])
                if count:
                    children, = bus.call_sync(app, child.path, interfaces[0], "GetChildren",
                                              None, None, 0, 2000).unpack()
                    self.assertEqual(children, [(app, child.get_child_at_index(i).path) for i in range(count)])
            null = ("", "/org/a11y/atspi/null")
            for index in (-1, self.panel.get_child_count()):
                child, = bus.call_sync(app, self.panel.path, "org.a11y.atspi.Accessible",
                                       "GetChildAtIndex", GLib.Variant("(i)", (index,)), None, 0, 2000).unpack()
                self.assertEqual(child, null)
        finally:
            bus.close_sync()

    def check_manager(self, french):
        labels = ("Nom du site", "Hôte", "Port", "Identifiant", "Mot de passe") if french else (
            "Site name", "Host", "Port", "Username", "Password")
        title = "Gestionnaire de sites" if french else "Site Manager"
        for index, label in enumerate(labels):
            self.tool("key", "Tab" if index else "ctrl+s")
            self.expect(f"{title}. {label}")
            secret = index == len(labels) - 1
            field = self.active("dialog_password" if secret else "dialog_input")
            self.assertEqual(field.get_name(), label)
            self.assertEqual(field.get_parent().get_name(), title)
            self.assertEqual(field.get_role(), self.spi.Role.PASSWORD_TEXT if secret else self.spi.Role.ENTRY)
            if not index or secret:
                self.tool("type", "NeverReadThis")
        self.check_cache()
        self.tool("key", "ctrl+s")
        self.expect("Vérifiez l’hôte" if french else "Check the host, username")
        self.assertFalse(field.get_name())
        # Back-tab past Connect, Save and Cancel to the proxy settings.
        # Choose HTTP CONNECT in the disposable draft, then discard it.
        self.tool("key", *["shift+Tab"] * 4)
        self.expect("Réglages du proxy" if french else "Proxy settings")
        self.tool("key", "Return", *["shift+Tab"] * 3)
        self.expect("HTTP CONNECT")
        self.tool("key", "Return")
        self.expect("Hôte du proxy" if french else "Proxy host")
        self.tool("type", "NeverReadThis")
        self.tool("key", "Tab", "Tab", "Tab")
        name = "Mot de passe du proxy" if french else "Proxy password"
        self.expect(name)
        self.assertEqual(self.active("dialog_password").get_name(), name)
        self.tool("type", "NeverReadThis")
        self.check_cache()
        self.tool("key", "Escape")
        self.expect("Site local" if french else "Local site")
        self.assertFalse(self.nodes["dialog"].get_name())

    def check_connection(self):
        from pyftpdlib.authorizers import DummyAuthorizer
        from pyftpdlib.handlers import FTPHandler
        from pyftpdlib.ioloop import IOLoop
        from pyftpdlib.servers import FTPServer

        class Handler(FTPHandler):
            banner = "NeverReadThisGreeting"
            authorizer = DummyAuthorizer()

        remote = self.home / ".NeverReadThisRemote"
        remote.mkdir()
        (remote / "résumé.txt").touch()
        Handler.authorizer.add_user("NeverReadThisUser", "NeverReadThisPass", str(remote))
        server = FTPServer(("127.0.0.1", 0), Handler, ioloop=IOLoop())
        thread = threading.Thread(target=server.serve_forever, args=(.025,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.close_all)
        self.tool("key", "ctrl+shift+l")
        self.expect("Local site")
        # Hide Quickconnect via View, then Ctrl+N restores the bar and
        # focuses Host without re-creating any accessible object.
        self.tool("key", "F10", "Right", "Right", "Home", "Down", "Down", "Down")
        self.expect("Quickconnect bar")
        self.tool("key", "Return")
        self.expect("Local site")
        self.assertFalse(self.nodes["host"].get_name())
        self.assertFalse(self.nodes["host"].do_action(0))
        self.assertFalse(self.nodes["quick"].get_state_set().contains(self.spi.StateType.SHOWING))
        self.tool("key", "ctrl+n")
        self.expect("Host")
        self.assertEqual(self.active("host").get_name(), "Host")
        for value, next_field in (("127.0.0.1", "Username"), ("NeverReadThisUser", "Password"),
                                  ("NeverReadThisPass", "Port")):
            self.tool("type", value)
            self.tool("key", "Tab")
            self.expect(next_field)
        self.tool("type", str(server.socket.getsockname()[1]))
        self.tool("key", "Return")
        self.expect("résumé.txt")
        self.assertEqual(self.active("remote_item").get_name(), "résumé.txt")
        state = self.spi.StateType
        self.assertTrue(self.nodes["remote_files"].get_state_set().contains(state.ENABLED))
        self.assertFalse(self.nodes["host"].do_action(0))
        self.assertEqual(self.nodes["connect"].get_name(), "Disconnect")
        for key in ("host", "user", "password", "port", "protocol"):
            self.assertFalse(self.nodes[key].get_state_set().contains(state.ENABLED))
        self.check_cache()
        self.tool("key", "ctrl+l")
        self.expect("Remote site:")
        self.active("remote_path")
        self.assertFalse(self.nodes["remote_item"].get_name())
        self.tool("type", "NeverReadThisPath")
        self.tool("key", "Escape", "ctrl+d")
        self.expect("Host")
        self.assertTrue(self.nodes["host"].get_state_set().contains(state.ENABLED))
        self.assertFalse(self.nodes["remote_files"].get_state_set().contains(state.ENABLED))

    def check_navigation(self):
        host, failed = self.nodes["host"], self.nodes["failed"]
        self.assertEqual(host.get_n_actions(), 1)
        self.assertEqual(host.get_action_name(0), "focus")
        self.assertEqual(host.get_action_description(0), "Move keyboard focus here")
        self.assertEqual(failed.get_action_name(0), "select")
        self.assertFalse(host.do_action(-1))
        self.assertFalse(failed.do_action(1))
        self.assertFalse(self.nodes["remote_files"].do_action(0))
        for key, label in [("port", "Port"), ("local_path", "Local site:"),
                           ("failed", "Failed transfers"), ("successful", "Successful transfers"),
                           ("waiting", "Queued files"), ("queue_search", "Search transfers"),
                           ("host", "Host")]:
            self.assertTrue(self.nodes[key].do_action(0), key)
            self.expect(label)
            self.active(key)
        self.tool("key", "F10", "Right", "Right", "Down", "Return")
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and host.get_localized_name(0) != "enfocar":
            time.sleep(.02)
        self.assertTrue(host.do_action(0))
        self.expect("Servidor")
        self.check_cache(spanish=True)
        self.assertEqual(host.get_localized_name(0), "enfocar")
        self.assertEqual(failed.get_localized_name(0), "seleccionar")
        self.assertTrue(failed.do_action(0))
        self.expect("Transferencias fallidas")
        self.active("failed")
        self.assertTrue(self.nodes["waiting"].do_action(0))
        self.expect("Archivos en cola")
        self.assertTrue(host.do_action(0))
        self.expect("Servidor")
        self.tool("key", "ctrl+shift+l")
        self.expect("Host")
        self.active("host")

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
        self.panel = source
        self.nodes = {}
        self.collect(source, self.nodes)
        self.assertIn("host", self.nodes)
        roles, state = self.spi.Role, self.spi.StateType
        host = self.nodes["host"]
        self.assertEqual(host.get_parent().get_role(), roles.TOOL_BAR)
        self.assertEqual(host.get_role(), roles.ENTRY)
        self.assertEqual(host.get_name(), "Host")
        self.assertTrue(host.get_state_set().contains(state.ACTIVE))
        self.assertEqual(self.nodes["password"].get_role(), roles.PASSWORD_TEXT)
        self.assertEqual(self.nodes["port"].get_name(), "Port")
        self.assertIn(self.nodes["connect"].get_role_name(), ("button", "push button"))
        self.assertEqual(self.nodes["protocol"].get_name(), "Connection protocol")
        self.assertEqual(self.nodes["local"].get_role(), roles.DIRECTORY_PANE)
        self.assertEqual(self.nodes["remote"].get_role(), roles.DIRECTORY_PANE)
        self.assertFalse(self.nodes["remote_files"].get_state_set().contains(state.ENABLED))
        self.assertEqual(self.nodes["waiting"].get_role(), roles.PAGE_TAB)
        self.assertEqual(self.nodes["waiting"].get_parent().get_role(), roles.PAGE_TAB_LIST)
        self.assertEqual(self.nodes["queue_search"].get_name(), "Search transfers")
        self.assertFalse(self.nodes["local_item"].get_name())
        self.check_cache()
        self.check_navigation()
        self.tool("key", "Tab")
        self.expect("Username")
        self.assertEqual(self.active("user").get_name(), "Username")
        self.assertFalse(host.get_state_set().contains(state.ACTIVE))
        self.tool("type", "NeverReadThis")
        self.tool("key", "Tab")
        self.expect("Password")
        self.active("password")
        self.assertFalse(host.do_action(0))
        self.tool("type", "NeverReadThis")
        time.sleep(.15)
        while self.context.iteration(False):
            pass
        self.assertFalse(self.changes, "Typing must not republish the tree")
        self.assertFalse(self.events, "Editing must not echo keystrokes or replay the label")
        source.clear_cache()
        self.assertEqual(source.get_name(), "Password")
        for label in ("Mot de passe", "Password"):
            self.tool("key", "ctrl+shift+l")
            self.expect(label)
            self.assertEqual(self.active("password").get_name(), label)
        # Empty host validation is entirely local.
        self.tool("key", "Return")
        self.expect("Error: Host")
        self.tool("key", "F6")
        self.expect("Local site")
        self.tool("key", "Home")
        self.expect("AAA")
        self.tool("key", "Down")
        self.expect("BBB")
        item = self.active("local_item")
        self.assertEqual(item.get_role(), roles.LIST_ITEM)
        self.assertEqual(item.get_parent().get_role(), roles.LIST)
        self.assertIn("BBB", item.get_name())
        self.assertTrue(item.get_state_set().contains(state.SELECTED))
        self.check_prefixes()
        self.tool("key", "Home", "Down")
        self.expect("BBB")
        self.assertTrue(self.active("local_item").get_state_set().contains(state.SELECTED))
        # The caret can move to AAA without changing the selected folder.
        self.tool("key", "ctrl+Up")
        self.expect("AAA")
        self.assertIn("AAA", self.active("local_item").get_name())
        self.assertFalse(item.get_state_set().contains(state.SELECTED))
        self.assertTrue(item.get_parent().get_state_set().contains(state.ACTIVE))
        self.tool("key", "shift+Delete")
        source = self.expect("Delete permanently?")
        dialog = self.active("dialog")
        self.assertEqual(dialog.get_role(), roles.DIALOG)
        self.assertTrue(dialog.get_state_set().contains(state.MODAL))
        self.assertFalse(self.nodes["waiting"].do_action(0))
        self.assertFalse(item.get_name())
        source.clear_cache()
        summary = source.get_name()
        self.assertTrue(summary.startswith("Delete permanently?"), summary)
        self.assertIn("Local site: BBB", summary)
        self.assertIn("including hidden items", summary)
        self.assertNotIn(str(self.home), summary)
        self.tool("key", "Tab")
        self.expect("Cancel")
        self.assertEqual(self.active("dialog_button").get_name(), "Cancel")
        self.tool("key", "Tab")
        self.expect("Delete permanently? Delete")
        self.assertEqual(self.active("dialog_button").get_name(), "Delete")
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
        check = self.active("dialog_check")
        self.assertEqual(check.get_role(), roles.CHECK_BOX)
        self.assertFalse(check.get_state_set().contains(state.CHECKED))
        self.tool("key", "space")
        self.expect("Recurse into subdirectories, On")
        self.assertTrue(check.get_state_set().contains(state.CHECKED))
        self.tool("key", "space")
        self.expect("Recurse into subdirectories, Off")
        self.tool("key", "shift+Tab")
        self.expect("Others, Execute")
        bit = self.active("dialog_check")
        self.assertEqual(bit.get_name(), "Others, Execute")
        enabled = bool((self.home / "BBB").stat().st_mode & 1)
        self.assertEqual(bit.get_state_set().contains(state.CHECKED), enabled)
        self.tool("key", "space")
        self.expect("Others, Execute, Off" if enabled else "Others, Execute, On")
        self.assertNotEqual(bit.get_state_set().contains(state.CHECKED), enabled)
        self.tool("key", "Escape")
        self.expect("BBB")
        self.tool("key", "F6")
        self.expect("Queued files")
        self.assertTrue(self.active("waiting").get_state_set().contains(state.SELECTED))
        self.tool("key", "Down")
        self.expect("report.txt, Selected")
        row = self.active("queue_item")
        self.assertTrue(row.get_state_set().contains(state.SELECTED))
        self.assertTrue(row.get_parent().get_state_set().contains(state.ACTIVE))
        self.check_cache()
        # Block only the disposable manifest. A persistent save warning must
        # leave both the focused field and the modal dialog audible.
        queue = self.home / "cfg/miftp/queue.json"
        queue.rename(queue.with_suffix(".prev"))
        queue.mkdir()
        self.tool("key", "ctrl+1")
        self.expect("Queue not saved.")
        self.tool("key", "ctrl+f")
        self.expect("Search transfers")
        self.active("queue_search")
        self.tool("key", "ctrl+s")
        self.expect("Site Manager")
        self.tool("key", "Escape")
        self.expect("Queued files")
        queue.rmdir()
        self.tool("key", "ctrl+space")
        self.expect("report.txt, Not selected")
        self.assertFalse(row.get_state_set().contains(state.SELECTED))
        self.tool("key", "Right")
        self.expect("Failed transfers")
        self.assertTrue(self.active("failed").get_state_set().contains(state.SELECTED))
        self.assertFalse(row.get_name())
        self.assertFalse(row.get_parent().get_state_set().contains(state.ACTIVE))
        self.assertTrue(self.nodes["queue_tabs"].get_state_set().contains(state.ACTIVE))
        self.assertFalse(self.nodes["waiting"].get_state_set().contains(state.SELECTED))
        self.tool("key", "Down")
        self.expect("draft.txt, Selected")
        self.assertIn("Published file could not be verified", self.active("queue_item").get_name())
        self.tool("key", "ctrl+f")
        self.expect("Search transfers")
        self.active("queue_search")
        self.tool("type", "NeverReadThisFilter")
        self.tool("key", "Escape")
        self.expect("Failed transfers")
        self.tool("key", "F10")
        self.expect("Site Manager")
        item = self.active("menu_item")
        self.assertEqual(item.get_role(), roles.MENU_ITEM)
        self.assertEqual(item.get_parent().get_role(), roles.MENU)
        self.tool("key", "Down")
        self.expect("New tab")
        self.assertIn("New tab", self.active("menu_item").get_name())
        self.tool("key", "Escape", "shift+F6", "ctrl+shift+n")
        self.expect("Create directory")
        self.assertFalse(item.get_name())
        self.assertEqual(self.active("dialog_input").get_name(), "Name")
        self.tool("type", "NeverReadThis")
        self.tool("key", "Tab")
        self.expect("Cancel")
        cancel = self.active("dialog_button")
        self.assertEqual(cancel.get_name(), "Cancel")
        self.assertEqual(cancel.get_role(), self.nodes["connect"].get_role())
        self.assertFalse(self.nodes["dialog_input"].get_name())
        self.tool("key", "Tab")
        self.expect("Create directory. Create")
        self.assertEqual(self.active("dialog_button").get_name(), "Create")
        self.tool("key", "shift+Tab")
        self.expect("Cancel")
        self.tool("key", "Return")
        self.expect("Local site")
        self.assertFalse((self.home / "NeverReadThis").exists())
        self.assertFalse(cancel.get_name())
        self.check_manager(False)
        self.tool("key", "ctrl+shift+l")
        self.expect("Site local")
        self.check_manager(True)
        self.assertEqual(host.get_name(), "Hôte")
        self.assertEqual(self.nodes["password"].get_name(), "Mot de passe")
        self.assertEqual(self.nodes["connect"].get_name(), "Connexion")
        self.assertEqual(self.nodes["queue"].get_name(), "File d’attente")
        self.assertEqual(self.nodes["failed"].get_name(), "Échecs")
        self.check_cache()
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
        while self.context.iteration(False):
            pass
        for child in self.nodes.values():
            self.assertFalse(child.get_name())
            for key in (state.SHOWING, state.ACTIVE, state.SELECTED):
                self.assertFalse(child.get_state_set().contains(key))
        self.check_cache()
        # SDL 3.2 can reclaim focus on remap under Xvfb. Establish both
        # focus transitions explicitly, including the restore announcement.
        self.tool("windowmap", "--sync", self.window)
        self.tool("windowfocus", "--sync", self.window)
        self.expect("Site local")
        self.assertTrue(source.get_state_set().contains(state.SHOWING))
        self.assertTrue(source.get_state_set().contains(state.FOCUSED))
        self.assertEqual(self.active("local_item").get_name(), "BBB")

        # A mapped but unfocused window is visible without sharing its selection.
        root = self.tool("search", "--maxdepth", "0", "--name", "^$")
        self.tool("windowfocus", "--sync", root)
        for _ in range(50):
            time.sleep(.02)
            source.clear_cache()
            if not source.get_state_set().contains(state.FOCUSED):
                break
        self.assertFalse(source.get_state_set().contains(state.FOCUSED))
        self.assertTrue(source.get_state_set().contains(state.SHOWING))
        self.assertEqual(source.get_name(), "")
        for child in self.nodes.values():
            child.clear_cache()
            self.assertFalse(child.get_name())
        self.tool("windowfocus", "--sync", self.window)
        self.expect("Site local")
        self.check_connection()
        self.tool("key", "ctrl+q")
        self.assertEqual(self.app.wait(5), 0)

        # The View option works without an environment variable. Relaunch
        # twice to check that either choice survives a normal exit.
        del self.env["MIFTP_ATSPI"]
        settings = self.home / "cfg/miftp/desktop.json"
        for enabling in (True, False):
            super().launch()
            if not enabling:
                self.expect("Host")
            self.tool("key", "F10", "Right", "Right", "End", "Up", "Up", "Up")
            if not enabling:
                self.expect("Screen reader")
            self.tool("key", "Return")
            if enabling:
                self.expect("Remote site: Disconnected")
            else:
                time.sleep(.25)
                while self.context.iteration(False):
                    pass
                self.events.clear()
                self.tool("key", "Tab", "F6")
                time.sleep(.2)
                while self.context.iteration(False):
                    pass
                self.assertFalse(self.events)
            self.tool("key", "ctrl+q")
            self.assertEqual(self.app.wait(5), 0)
            self.assertIs(json.loads(settings.read_text())["layout"]["screen_reader"], enabling)
            while self.context.iteration(False):
                pass
            self.events.clear()

        # Normal launches stay private. A missing bus must also leave the
        # desktop usable, including graceful shutdown.
        for mode in ("disabled", "unavailable"):
            with self.subTest(mode=mode):
                if mode == "unavailable":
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
