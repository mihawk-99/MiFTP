#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Compile the Blood half of each desktop port with a single locked toolchain."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from check_targets import ROOT, check_imports, check_native_sources

# The runtime uses the macOS 15 os_sync APIs. MinGW supplies UCRT startup
# and stack probes for the MSVC-flavoured Blood IR on Windows.
TARGETS = {
    "macos-arm64": ("aarch64-apple-darwin", "arm64-apple-macos15.0", "cffaedfe0c000001"),
    "macos-x86_64": ("x86_64-apple-darwin", "x86_64-apple-macos15.0", "cffaedfe07000001"),
    "windows-x86_64": ("x86_64-pc-windows-msvc", "x86_64-w64-windows-gnu", "6486"),
    "windows-arm64": ("aarch64-pc-windows-msvc", "aarch64-w64-windows-gnu", "64aa"),
}


def compile_port(name, output):
    target, triple, magic = TARGETS[name]
    output = output.absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="miftp-cross-") as tmp:
        work = Path(tmp)
        ir = work / "ir"
        subprocess.run(["blood", "--frozen", "build", "--target", target, "--emit", "ir", "-o", ir],
                       cwd=ROOT, env=dict(os.environ, BLOOD_CPU="generic", BLOOD_OFFLINE="1"), check=True)
        files = sorted(ir.glob("*.ll"))
        if not any(p.name.endswith("-entry.ll") for p in files):
            raise ValueError(f"No entry point for {target}")
        for file in files:
            with file.open("rb") as source:
                if f'target triple = "{target}"'.encode() not in source.read(4096):
                    raise ValueError(f"Unexpected target in {file.name}")
        check_native_sources(ir, target)
        check_imports(files, target)
        # Blood's relative diagnostic references can cross shard boundaries.
        # Mach-O x86-64 cannot subtract two symbols from different objects.
        linked = work / "miftp.bc"
        subprocess.run(["llvm-link", *files, "-o", linked], check=True)
        subprocess.run(["clang", "-target", triple, "-Wno-override-module", "-O2", "-c", linked,
                        "-o", output], check=True)
    with output.open("rb") as binary:
        if not binary.read(8).startswith(bytes.fromhex(magic)):
            raise ValueError(f"Unexpected object format for {target}")
    print(f"Compiled {len(files)} Blood modules into {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=TARGETS)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    compile_port(options.name, options.output)
