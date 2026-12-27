#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Compile Blood's emitted LLVM IR for other targets without claiming a full port."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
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


def check_imports(sources, target):
    # Clang accepts differing declarations in separate modules. A Windows
    # SOCKET is pointer-sized, including the parameter passed to libssh2.
    socket = "i64" if "windows" in target else "i32"
    expected = {
        "getsockname": f"{socket}, ptr, ptr",
        "getpeername": f"{socket}, ptr, ptr",
        "shutdown": f"{socket}, i32",
        "libssh2_session_block_directions": "i64",
        "setsockopt": f"{socket}, i32, i32, ptr, i32",
        "libssh2_session_handshake": f"i64, {socket}",
        "SSL_set_fd": "i64, i32",
        "miftp_data_timeout": "i64, i8",
        "miftp_rename_new": "ptr, ptr",
        "miftp_set_mode": "ptr, i32",
        "miftp_local_space": "ptr, ptr, ptr, ptr",
    }
    imports = {}
    for source in sources:
        for name, args in re.findall(rb"^declare [^\n@]+@(\w+)\(([^)\n]*)\)",
                                     source.read_bytes(), re.M):
            # Ignore ABI attributes such as arm64 zeroext on byte arguments.
            types = ", ".join(arg.partition(" ")[0] for arg in args.decode().split(", "))
            imports.setdefault(name.decode(), set()).add(types)
    errors = []
    for name, args in expected.items():
        if imports.get(name) != {args}:
            errors.append(f"{name} expected ({args}), got {sorted(imports.get(name, []))}")
    for name in ("renameat2", "statvfs", "fchmodat"):
        if name in imports:
            errors.append(f"unexpected direct binding {name}")
    if errors:
        raise ValueError(f"{target}: " + ", ".join(errors))


def check(target):
    with tempfile.TemporaryDirectory(prefix="miftp-codegen-") as tmp:
        output = Path(tmp) / "ir"
        subprocess.run(["blood", "--frozen", "build", "--target", target,
                        "--emit", "ir", "-o", output], cwd=ROOT, check=True)
        files = sorted(output.glob("*.ll"))
        if not any(file.name.endswith("-entry.ll") for file in files):
            raise ValueError(f"Missing entry point for {target}")
        check_imports(files, target)
        with ThreadPoolExecutor(max_workers=2) as pool:
            for result in [pool.submit(compile_object, file, target) for file in files]:
                result.result()
        print(f"PASS {target} compiled {len(files)} objects without linking")


if __name__ == "__main__":
    for triple in TARGETS:
        check(triple)
