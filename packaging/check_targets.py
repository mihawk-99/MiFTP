#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Compile Blood's emitted LLVM IR for other targets without claiming a full port."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TARGETS = {
    "x86_64-pc-windows-msvc": bytes.fromhex("64 86"),  # COFF AMD64
    "aarch64-apple-darwin": bytes.fromhex("cf fa ed fe 0c 00 00 01"),  # Mach-O arm64
}


def compile_object(source, target):
    with source.open("rb") as file:
        if f'target triple = "{target}"'.encode() not in file.read(4096):
            raise ValueError(f"Unexpected target in {source.name}")
    obj = source.with_suffix(".o")
    subprocess.run(["clang", f"--target={target}", "-Wno-override-module",
                    "-c", source, "-o", obj], check=True)
    with obj.open("rb") as file:
        if not file.read(8).startswith(TARGETS[target]):
            raise ValueError(f"Unexpected object format for {source.name}")


def check(target):
    with tempfile.TemporaryDirectory(prefix="miftp-codegen-") as tmp:
        output = Path(tmp) / "ir"
        subprocess.run(["blood", "--frozen", "build", "--target", target,
                        "--emit", "ir", "-o", output], cwd=ROOT, check=True)
        files = sorted(output.glob("*.ll"))
        if not any(file.name.endswith("-entry.ll") for file in files):
            raise ValueError(f"Missing entry point for {target}")
        with ThreadPoolExecutor(max_workers=2) as pool:
            for result in [pool.submit(compile_object, file, target) for file in files]:
                result.result()
        print(f"PASS {target} compiled {len(files)} objects without linking")


if __name__ == "__main__":
    for triple in TARGETS:
        check(triple)
