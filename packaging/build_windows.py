#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Link a Windows desktop directory with the matching MSYS2 environment."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile

from check_targets import ADAPTERS, ROOT, check_imports, check_native_sources

TARGET = "x86_64-pc-windows-msvc"
TOOLS = "" if os.name == "nt" else "x86_64-w64-mingw32-"
GCC = TOOLS + "gcc"
LIBRARIES = ("SDL3", "cairo", "pangocairo-1.0", "pango-1.0", "gobject-2.0", "gio-2.0",
             "fontconfig", "ssl", "crypto", "ssh2", "xml2", "iconv", "z")
# Fail on unresolved imports. Never substitute libraries from the host PATH.
SYSTEM_DLLS = {name + ".dll" for name in (
    "advapi32", "bcrypt", "comctl32", "uiautomationcore", "crypt32", "dnsapi", "dwrite", "gdi32", "imm32", "iphlpapi",
    "kernel32", "msimg32", "msvcrt", "ole32", "oleaut32", "rpcrt4", "setupapi", "shell32",
    "shlwapi", "ucrtbase", "user32", "usp10", "version", "winmm", "ws2_32",
)}


def compiler(prefix, arch):
    if arch == "arm64":
        return ["clang", "--target=aarch64-w64-windows-gnu", f"--sysroot={prefix}"]
    return [GCC]


def imports(file, arch):
    if arch == "arm64":
        data = subprocess.check_output(["llvm-readobj", "--coff-imports", file])
        if b"Format: COFF-ARM64" not in data:
            raise ValueError(f"Expected Windows ARM64 image in {file}")
        return re.findall(rb"^\s*Name:\s*(\S+)", data, re.MULTILINE)
    data = subprocess.check_output([TOOLS + "objdump", "-p", file], env=dict(os.environ, LC_ALL="C"))
    if b"file format pei-x86-64" not in data:
        raise ValueError(f"Expected Windows AMD64 image in {file}")
    return re.findall(rb"DLL Name:\s*(\S+)", data)


def copy_dependencies(exe, prefix, arch="x86_64"):
    libraries = {path.name.lower(): path for path in (prefix / "bin").glob("*.dll")}
    copied = set()
    pending = [exe]
    while pending:
        file = pending.pop()
        for match in imports(file, arch):
            name = match.decode("ascii").lower()
            if name in copied or name in SYSTEM_DLLS or name.startswith("api-ms-win-"):
                continue
            if name not in libraries:
                raise ValueError(f"Unresolved import {name} in {file.name}")
            path = libraries[name]
            shutil.copy2(path, exe.parent / path.name)
            copied.add(name)
            pending.append(path)
    return len(copied)


def compile_resources(work, prefix=None, arch="x86_64"):
    version = re.search(r'version: "(\d+\.\d+\.\d+)"', (ROOT / "package.blood").read_text())[1]
    fields = [int(value) for value in version.split(".")]
    if max(fields) > 65535:
        raise ValueError(f"Version exceeds PE limits: {version}")
    (work / "version.h").write_text(
        f"#define MIFTP_VERSION {fields[0]},{fields[1]},{fields[2]},0\n"
        f'#define MIFTP_VERSION_STRING "{version}"\n')
    png = (ROOT / "assets/sol/miftp.png").read_bytes()
    if png[:8] != b"\x89PNG\r\n\x1a\n" or struct.unpack_from(">IIBB", png, 16) != (256, 256, 8, 6):
        raise ValueError("Expected a 256px RGBA miftp.png")
    # ICO stores 256px dimensions as zero. The PNG payload is unchanged.
    header = struct.pack("<HHHBBBBHHII", 0, 1, 1, 0, 0, 0, 0, 1, 32, len(png), 22)
    (work / "miftp.ico").write_bytes(header + png)
    shutil.copyfile(ROOT / "packaging/windows.rc", work / "miftp.rc")
    tool = ["llvm-windres", "--target=aarch64-w64-mingw32", "--preprocessor-arg=--target=aarch64-w64-windows-gnu",
            "-I", prefix / "include"] if arch == "arm64" else [TOOLS + "windres"]
    subprocess.run([*tool, "-O", "coff", "miftp.rc", "resources.o"],
                   cwd=work, check=True)


def compile_ir(source):
    # Blood emits MSVC-flavoured IR. Select MinGW for CRT and stack probes.
    with source.open("rb") as file:
        if f'target triple = "{TARGET}"'.encode() not in file.read(4096):
            raise ValueError(f"Unexpected target in {source.name}")
    subprocess.run(["clang", "--target=x86_64-w64-windows-gnu", "-Wno-override-module",
                    "-c", source, "-o", source.with_suffix(".o")], check=True)


def build(prefix, output, blood_object=None, arch="x86_64"):
    if arch == "arm64" and not blood_object:
        raise ValueError("Supply the ARM64 object from cross_object.py")
    cc = compiler(prefix, arch)
    libraries = [prefix / "lib" / f"lib{name}.dll.a" for name in LIBRARIES]
    for library in libraries:
        if not library.is_file():
            raise FileNotFoundError(library)
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"Choose a new output directory: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".miftp-windows-") as tmp:
        ir = Path(tmp) / "ir"
        stage = Path(tmp) / "stage"
        stage.mkdir()
        exe = stage / "miftp.exe"
        if blood_object:
            ir.mkdir()
            shutil.copyfile(blood_object, ir / "blood.o")
            native = [ROOT / "native" / (name + ".c") for name in ADAPTERS]
        else:
            subprocess.run(["blood", "--frozen", "build", "--target", TARGET,
                            "--emit", "ir", "-o", ir], cwd=ROOT, check=True,
                           env=dict(os.environ, BLOOD_CPU="generic", BLOOD_OFFLINE="1"))
            files = sorted(ir.glob("*.ll"))
            check_native_sources(ir, TARGET)
            check_imports(files, TARGET)
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(compile_ir, files))
            native = sorted((ir / "native").rglob("*.c"))
        compile_resources(ir, prefix, arch)
        for source in [*native, ROOT / "packaging/windows_entry.c"]:
            subprocess.run([*cc, "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2",
                            "-I", prefix / "include", "-c", source,
                            "-o", ir / f"native-{source.stem}.o"], check=True)
        runtime = ["-rtlib=compiler-rt"] if arch == "arm64" else []
        subprocess.run([*cc, *runtime, "-municode", "-fuse-ld=lld", "-Wl,--no-insert-timestamp", "-s",
                        "-o", exe, *sorted(ir.glob("*.o")),
                        *libraries, "-lws2_32", "-lbcrypt", "-lsynchronization",
                        "-lcomctl32", "-lole32", "-loleaut32", "-luuid", "-luiautomationcore"], check=True)
        count = copy_dependencies(exe, prefix, arch)
        shutil.copytree(ROOT / "assets/sol", stage / "assets/sol")
        stage.rename(output)
    print(f"Built {output / 'miftp.exe'} with {count} runtime DLLs and Sol assets")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", type=Path, required=True, help="MSYS2 ucrt64 or clangarm64 directory")
    parser.add_argument("--arch", choices=("x86_64", "arm64"), default="x86_64")
    parser.add_argument("--blood-object", type=Path, help="Precompiled Windows object from cross_object.py")
    parser.add_argument("--output", type=Path, default=ROOT / "build/windows-x86_64",
                        help="New local directory for testing only")
    args = parser.parse_args()
    build(args.prefix.resolve(), args.output.absolute(), args.blood_object, args.arch)
