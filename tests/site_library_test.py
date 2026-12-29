#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the actual Site Manager on an authenticated, transient Xvfb display."""

import json
import time
import unittest
import xml.etree.ElementTree as ET

from PIL import ImageChops

from accessibility_test import DesktopTest


class SiteLibraryTest(DesktopTest):
    def launch(self):
        self.config = self.home / "cfg/miftp/desktop.json"
        if not self.config.exists():
            self.config.parent.mkdir(parents=True)
            sites = [dict(name="Delete", host=f"node{i}.invalid", folder="Work/Projects",
                          favorite=False, user="tester") for i in range(12)]
            sites.append(dict(name="Archive", host="archive.invalid", user="reader"))
            self.config.write_text(json.dumps(dict(layout={}, sites=sites, bookmarks=[])))
        return super().launch()

    def click(self, x, y):
        # Coordinates are relative to the centered 876 x 565 logical dialog.
        self.tool("mousemove", "--window", self.window, str(int(self.x + x)), str(int(self.y + y)),
                  "click", "1")
        time.sleep(.1)

    def key(self, *keys):
        self.tool("key", *keys)
        time.sleep(.1)

    def quit_and_read_sites(self):
        self.key("ctrl+q")
        self.assertEqual(self.app.wait(5), 0)
        return json.loads(self.config.read_text())["sites"]

    def test_compact_site_messages(self):
        w, h = self.start(800, 480, 1)
        scale = min(w / 960, h / 636)
        self.x, self.y = (w - 876 * scale) / 2, (h - 565 * scale) / 2

        def click(x, y):
            self.click(x * scale, y * scale)

        def note(name):
            frame = self.capture(name)
            return frame.crop((round(self.x + 281 * scale), round(self.y + 455 * scale),
                               round(self.x + 858 * scale), round(self.y + 495 * scale)))

        self.key("Escape", "ctrl+shift+l", "ctrl+s")
        initial = note("compact-site-list")
        click(190, 530)  # Export all from the folder preview
        self.key("Return")
        exported = note("compact-site-export")
        self.assertTrue((self.home / "miftp-sites.json").is_file())
        with self.subTest(page="folder preview"):
            self.assertIsNotNone(ImageChops.difference(initial, exported).getbbox())

        click(75, 237)  # Archive, below the Work folder
        self.key("ctrl+e")
        self.capture("compact-encoding")
        self.key("Escape")
        click(344, 530)  # Direct connection in proxy settings
        before = note("compact-site-direct")
        click(132, 478)  # First Remove must make the confirmation visible
        after = note("compact-site-confirm")
        with self.subTest(page="direct connection"):
            self.assertIsNotNone(ImageChops.difference(before, after).getbbox())
        self.key("Escape")
        self.assertEqual(len(self.quit_and_read_sites()), 13)

    def test_import_unicode_filezilla_after_preview(self):
        width, height = self.start(1600, 1000, 1)
        self.x, self.y = (width - 876) / 2, (height - 565) / 2
        # The XML encoding and the site's own filename encoding are independent.
        path = self.home / "sites.xml"
        path.write_text(
            '<?xml version="1.0" encoding="UTF-16"?>'
            '<FileZilla3><Servers><Folder>Équipe<Server><Host>files.invalid</Host>'
            '<Port>21</Port><Protocol>0</Protocol><Name>東京 🦋</Name>'
            '<EncodingType>Custom</EncodingType><CustomEncoding>CP850</CustomEncoding>'
            '<Pass>discarded-field</Pass></Server></Folder></Servers></FileZilla3>',
            encoding="utf-16")
        self.key("Escape", "ctrl+s")
        self.click(79, 527)
        self.key("ctrl+a")
        self.tool("type", str(path))
        self.key("Return")
        self.assertEqual(len(json.loads(self.config.read_text())["sites"]), 13)
        self.key("Return")
        for _ in range(100):
            sites = json.loads(self.config.read_text())["sites"]
            if len(sites) == 14:
                break
            time.sleep(.05)
        self.assertEqual(len(sites), 14)
        self.assertNotIn("discarded-field", self.config.read_text())
        [site] = [item for item in sites if item["host"] == "files.invalid"]
        self.assertEqual(site["name"], "東京 🦋")
        self.assertEqual(site["folder"], "Équipe")
        self.assertEqual(site["protocol"], "ftps")
        self.assertEqual(site["encoding"], "CP850")

    def test_choose_individual_sites_in_a_multi_page_preview(self):
        width, height = self.start(1040, 690, 1)
        self.x, self.y = (width - 876) / 2, (height - 565) / 2
        path = self.home / "choose.xml"
        servers = "".join(
            f"<Server><Host>test{i}.invalid</Host><Port>21</Port><Protocol>0</Protocol>"
            f"<Name>Site {i:02}</Name></Server>" for i in range(13))
        path.write_text(f"<FileZilla3><Servers><Folder>Équipe{servers}</Folder></Servers></FileZilla3>")
        self.key("Escape", "ctrl+shift+l", "ctrl+s")
        self.click(79, 527)
        self.key("ctrl+a")
        self.tool("type", str(path))
        self.key("Return")
        self.x, self.y = (width - 751) / 2, (height - 482) / 2
        self.capture("choose-preview")
        self.click(475, 451)  # Clear selection
        self.click(673, 451)  # Disabled until a site is checked
        self.assertEqual(len(json.loads(self.config.read_text())["sites"]), 13)
        self.click(210, 208)  # Toggle by clicking the site name
        self.key("End", "space", "Page_Up", "space")
        self.capture("choose-reduced")
        self.click(673, 451)
        sites = self.quit_and_read_sites()
        self.assertEqual(len(sites), 16)
        self.assertEqual([site["host"] for site in sites if site.get("folder") == "Équipe"],
                         ["test1.invalid", "test6.invalid", "test12.invalid"])

    def test_export_selected_xml_by_name(self):
        width, height = self.start(1600, 1000, 1)
        self.x, self.y = (width - 876) / 2, (height - 565) / 2
        self.key("Escape", "ctrl+s", "ctrl+f")
        self.tool("type", "node3")
        self.key("Return")
        self.click(189, 527)  # Export
        self.click(363, 335)  # Selected site
        self.click(275, 134)  # Filename
        path = self.home / "profiles.xml"
        self.tool("type", str(path))
        self.key("Return")
        for _ in range(100):
            if path.exists():
                break
            time.sleep(.05)
        xml = ET.parse(path)
        self.assertEqual(len(xml.findall(".//Server")), 1)
        self.assertEqual(xml.findtext(".//Server/Host"), "node3.invalid")
        self.assertEqual(len(xml.findall(".//Folder")), 2)

    def test_compression_setting_and_rustfxp_export(self):
        width, height = self.start(1152, 768, 1)
        self.x, self.y = (width - 876) / 2, (height - 565) / 2
        self.key("Escape", "ctrl+s", "ctrl+f")
        self.tool("type", "node3")
        self.key("Return")
        self.click(791, 442)
        self.capture("sites-compression")
        self.key("ctrl+s")
        self.key("ctrl+s", "ctrl+f")
        self.tool("type", "node3")
        self.key("Return")
        self.click(189, 527)
        self.click(363, 335)
        self.click(592, 221)
        self.capture("sites-rustfxp")
        self.click(703, 490)
        path = self.home / "rustfxp-sites.json"
        for _ in range(100):
            if path.exists():
                break
            time.sleep(.05)
        backup = json.loads(path.read_bytes())
        self.assertEqual((backup["format"], backup["version"]), ("rustfxp-sites-backup", 1))
        site, = backup["sites"]
        self.assertEqual(site["host"], "node3.invalid")
        self.assertTrue(site["use_mode_z"])
        self.assertFalse({"pass", "pass_protected", "keyring"} & site.keys())
        self.key("Escape")
        saved = self.quit_and_read_sites()
        self.assertEqual([s["host"] for s in saved if s.get("compress")], ["node3.invalid"])

    def test_search_and_favorites(self):
        width, height = self.start(1600, 1000, 1)
        self.x, self.y = (width - 876) / 2, (height - 565) / 2
        self.key("Escape", "ctrl+shift+l", "ctrl+s")
        root = self.capture("sites-root")
        self.click(75, 190)  # Work
        self.click(75, 190)  # Projects
        nested = self.capture("sites-nested")
        self.assertIsNotNone(ImageChops.difference(root, nested).getbbox())
        self.click(245, 478)  # Next page
        self.key("ctrl+f")
        self.tool("type", "node1")
        self.capture("sites-search")
        self.key("Down", "Down", "Return")  # node1, node10, node11
        self.capture("sites-selected")
        self.click(776, 22)  # Favorite
        self.click(479, 22)
        self.key("ctrl+a")
        self.tool("type", "Work/Design")
        self.capture("sites-edited")
        self.key("ctrl+s")
        saved = self.quit_and_read_sites()
        self.assertEqual(len(saved), 13)
        self.assertEqual([s["host"] for s in saved if s["favorite"]], ["node11.invalid"])
        self.assertEqual(saved[11]["folder"], "Work/Design")
        self.assertEqual(saved[11]["name"], "Delete")
        self.assertEqual(saved[10]["folder"], "Work/Projects")
        self.launch()
        self.key("Escape", "ctrl+s")
        self.click(199, 143)  # Favorites
        self.capture("sites-favorites")
        self.click(81, 190)
        self.click(132, 480)  # Remove twice
        self.capture("sites-removal")
        self.click(132, 480)
        self.key("Escape")
        retained = self.quit_and_read_sites()
        self.assertEqual([s["host"] for s in retained],
                         [s["host"] for s in saved if s["host"] != "node11.invalid"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
