#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Switch desktop languages and restart in an isolated home and X display."""

from collections import Counter
import json
from pathlib import Path
import re
import time
import unittest

from PIL import ImageChops

from accessibility_test import DesktopTest


class CatalogTest(unittest.TestCase):
    """Keep the Spanish and French label sets and substitutions in sync."""

    def test_labels_and_fields(self):
        root = Path(__file__).resolve().parents[1] / "src"
        pair = re.compile(r'"((?:[^"\\]|\\.)*)"\s*=>\s*"((?:[^"\\]|\\.)*)"')
        field = re.compile(r"%[0-9]+")
        catalogs = []
        for names in (("locale", "locale_queue", "locale_sites"), ("locale_es",)):
            labels = Counter()
            for name in names:
                text = (root / f"{name}.blood").read_text(encoding="utf-8")
                entries = pair.findall(text)
                self.assertTrue(entries, name)
                for label, translation in entries:
                    self.assertTrue(translation.strip(), (name, label))
                    self.assertCountEqual(field.findall(label), field.findall(translation), (name, label))
                    labels[label] += 1
            catalogs.append(labels)
        french, spanish = catalogs
        self.assertFalse(french - spanish, f"Missing Spanish labels: {french - spanish}")
        self.assertFalse(spanish - french, f"Missing French labels: {spanish - french}")


class LocalizationTest(DesktopTest):
    def launch(self):
        (self.home / "Delete").mkdir(exist_ok=True)
        return super().launch()

    def quit_and_check(self, french):
        self.tool("key", "ctrl+q")
        self.assertEqual(self.app.wait(5), 0)
        settings = json.loads((self.home / "cfg/miftp/desktop.json").read_text())
        self.assertIs(settings["layout"]["french"], french)

    def check_literal_folder(self, english, difference):
        # Locate the first real folder below ".." using its cyan icon. Check
        # that we actually sampled a name before comparing the two languages.
        icons = []
        for y in range(english.height // 3, 3 * english.height // 4):
            if english.getpixel((9, y)) == (72, 219, 255):
                if not icons or y - icons[-1][-1] > 5:
                    icons.append([])
                icons[-1].append(y)
        self.assertGreaterEqual(len(icons), 2)
        y = (icons[1][0] + icons[1][-1]) // 2
        name = (22, y - 10, 121, y + 10)
        self.assertTrue(any(min(pixel) > 150 for _, pixel in english.crop(name).getcolors(2048)))
        self.assertIsNone(difference.crop(name).getbbox())
        self.assertIsNotNone(difference.crop((216, y - 10, 354, y + 10)).getbbox())

    def test_language(self):
        self.start(1024, 640, 1)
        self.tool("key", "Escape")
        english = self.capture("en")
        self.tool("key", "ctrl+shift+l")
        french = self.capture("fr")
        menu = (0, 0, 500, 25)
        self.assertIsNotNone(ImageChops.difference(english, french).crop(menu).getbbox())
        # The name column contains the literal folder "Delete". The adjacent
        # type column changes from Directory to Dossier on this compact display.
        difference = ImageChops.difference(english, french)
        self.check_literal_folder(english, difference)
        self.tool("key", "F1")
        self.capture("fr-shortcuts")
        self.tool("key", "Escape", "Left", "ctrl+shift+n")
        dialog = self.capture("fr-create")
        self.assertIsNotNone(ImageChops.difference(french, dialog).crop((300, 185, 712, 413)).getbbox(),
                             "The French folder dialog never appeared")
        self.tool("key", "Return")
        for _ in range(60):
            if (self.home / "Nouveau dossier").is_dir():
                break
            time.sleep(.05)
        self.assertTrue((self.home / "Nouveau dossier").is_dir())
        self.quit_and_check(True)
        self.launch()
        self.tool("key", "Escape")
        restarted = self.capture("fr-restarted")
        self.assertIsNone(ImageChops.difference(french, restarted).crop(menu).getbbox())
        self.tool("mousemove", "--window", self.window, "155", "11", "click", "1")
        self.capture("fr-view")
        self.tool("key", "Down", "Return")
        self.tool("mousemove", "--window", self.window, "800", "550")
        restored = self.capture("en-restored")
        self.assertIsNone(ImageChops.difference(english, restored).crop(menu).getbbox())
        self.assertTrue((self.home / "Delete").is_dir())
        self.quit_and_check(False)

    def test_spanish(self):
        self.start(1024, 640, 1)
        self.tool("key", "Escape")
        english = self.capture("es-initial")
        self.tool("key", "F10", "Right", "Right", "Down", "Return")
        spanish = self.capture("es")
        menu = (0, 0, 500, 25)
        difference = ImageChops.difference(english, spanish)
        self.assertIsNotNone(difference.crop(menu).getbbox())
        self.check_literal_folder(english, difference)
        self.tool("key", "F1")
        self.capture("es-shortcuts")
        self.tool("key", "Escape", "Left", "ctrl+shift+n")
        self.capture("es-create")
        self.tool("key", "Return")
        for _ in range(60):
            if (self.home / "Nueva carpeta").is_dir():
                break
            time.sleep(.05)
        self.assertTrue((self.home / "Nueva carpeta").is_dir())
        self.assertTrue((self.home / "Delete").is_dir())
        self.quit_and_check(False)
        self.launch()
        self.tool("key", "Escape")
        restarted = self.capture("es-restarted")
        self.assertIsNone(ImageChops.difference(spanish, restarted).crop(menu).getbbox())
        self.tool("key", "F10", "Right", "Right")
        self.capture("es-view")
        self.tool("key", "Return")
        restored = self.capture("es-restored")
        self.assertIsNone(ImageChops.difference(english, restored).crop(menu).getbbox())
        self.quit_and_check(False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
