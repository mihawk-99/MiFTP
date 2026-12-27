#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Inspect a local build's Windows shell icon and version resources without executing the PE."""

import argparse
from pathlib import Path
import re
import struct

import pefile

ROOT = Path(__file__).resolve().parents[1]


def check(path):
    version = re.search(r'version: "([0-9.]+)"', (ROOT / "package.blood").read_text())[1]
    png = (ROOT / "assets/sol/miftp.png").read_bytes()
    with pefile.PE(str(path)) as pe:
        if not hasattr(pe, "DIRECTORY_ENTRY_RESOURCE"):
            raise ValueError("Missing PE resource directory")
        resources = {item.id: item.directory.entries for item in pe.DIRECTORY_ENTRY_RESOURCE.entries}

        def resource(kind):
            entry, = resources[kind]
            data, = entry.directory.entries
            location = data.data.struct
            return entry.id, pe.get_data(location.OffsetToData, location.Size)

        icon_id, icon = resource(3)  # RT_ICON
        _, group = resource(14)  # RT_GROUP_ICON
        if icon != png or struct.unpack("<HHHBBBBHHIH", group) != (0, 1, 1, 0, 0, 0, 0, 1, 32, len(png), icon_id):
            raise ValueError("Expected the original 256px MiFTP taskbar artwork")
        major, minor, patch = map(int, version.split("."))
        fixed, = pe.VS_FIXEDFILEINFO
        expected = (major << 16 | minor, patch << 16)
        if (fixed.FileVersionMS, fixed.FileVersionLS) != expected or \
                (fixed.ProductVersionMS, fixed.ProductVersionLS) != expected:
            raise ValueError("Incorrect PE file or product version")
        fields = {key: value for block in pe.FileInfo for entry in block if entry.Key == b"StringFileInfo"
                  for table in entry.StringTable for key, value in table.entries.items()}
        for key, value in {b"FileVersion": version.encode(), b"ProductVersion": version.encode(),
                           b"ProductName": b"MiFTP", b"OriginalFilename": b"miftp.exe"}.items():
            if fields.get(key) != value:
                raise ValueError(f"Unexpected PE version field {key!r}")
    print(f"PASS Windows shell icon matches miftp.png, file and product version {version}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    check(parser.parse_args().exe)
