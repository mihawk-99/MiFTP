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

# A historical application's native adapter set travels with its
# package.blood. Never infer optional features from missing source files.
BASE_ADAPTERS = ("certificate", "compression", "dialog", "encoding", "platform", "trust")


def native_adapters(manifest):
    desktop = ("announce", "clipboard")
    declared = {name for name in desktop if f'"native/{name}.c"' in manifest}
    if not declared and "miftp_screen_" not in manifest and "miftp_clipboard_" not in manifest:
        return BASE_ADAPTERS
    if declared != set(desktop):
        raise ValueError("Missing desktop adapter declaration")
    return tuple(sorted((*BASE_ADAPTERS, *desktop)))


ADAPTERS = native_adapters((ROOT / "package.blood").read_text(encoding="utf-8"))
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


def sftp_layouts(ir):
    # LLVM uses opaque pointers. Follow the attributes pointer to its local
    # allocation so an unrelated struct cannot satisfy a layout check.
    for call in re.finditer(rb"@libssh2_sftp_(readdir_ex|stat_ex|fstat_ex|statvfs)\(.*ptr noalias (%\w+)(?:, i32 [^)]*)?\)", ir):
        function = ir[ir.rfind(b"\ndefine ", 0, call.start()):call.start()]
        slot = re.search(rb" " + call[2] + rb" = alloca (%\w+), align 8", function)
        if slot:
            fields = re.search(rb"^" + slot[1] + rb" = type \{ (.*) \}", ir, re.M)
            if fields:
                yield call[1].decode(), fields[1].decode()


def check_imports(sources, target):
    # A Windows SOCKET is pointer-sized. C long remains 32 bits on Win64.
    windows = "windows" in target
    socket = "i64" if windows else "i32"
    c_long = "i32" if windows else "i64"
    expected = {
        "getsockname": f"i32 ({socket}, ptr, ptr)",
        "getpeername": f"i32 ({socket}, ptr, ptr)",
        "shutdown": f"i32 ({socket}, i32)",
        "setsockopt": f"i32 ({socket}, i32, i32, ptr, i32)",
        "libssh2_session_block_directions": "i32 (i64)",
        "libssh2_session_handshake": f"i32 (i64, {socket})",
        "libssh2_session_set_timeout": f"void (i64, {c_long})",
        "libssh2_sftp_last_error": f"{c_long} (i64)",
        "libssh2_sftp_open_ex": f"i64 (i64, ptr, i32, {c_long}, {c_long}, i32)",
        "libssh2_sftp_mkdir_ex": f"i32 (i64, ptr, i32, {c_long})",
        "libssh2_sftp_rename_ex": f"i32 (i64, ptr, i32, ptr, i32, {c_long})",
        "libssh2_sftp_stat_ex": "i32 (i64, ptr, i32, i32, ptr)",
        "libssh2_sftp_readdir_ex": "i32 (i64, ptr, i64, i64, i64, ptr)",
        "libssh2_sftp_statvfs": "i32 (i64, ptr, i64, ptr)",
        "libssh2_sftp_seek64": "void (i64, i64)",
        "libssh2_sftp_read": "i64 (i64, ptr, i64)",
        "libssh2_sftp_write": "i64 (i64, ptr, i64)",
        "SSL_set_fd": "i32 (i64, i32)",
        "SSL_ctrl": f"{c_long} (i64, i32, {c_long}, ptr)",
        "SSL_CTX_ctrl": f"{c_long} (i64, i32, {c_long}, i64)",
        "SSL_get_verify_result": f"{c_long} (i64)",
        "miftp_z_open": "i64 (i8)",
        "miftp_z_step": "i32 (i64, ptr, i64, ptr, i64, ptr, ptr, i8)",
        "miftp_z_close": "void (i64)",
        "miftp_rename_new": "i32 (ptr, ptr)",
        "miftp_set_mode": "i32 (ptr, i32)",
        "miftp_local_space": "i32 (ptr, ptr, ptr, ptr)",
        "SDL_CreateWindow": "i64 (ptr, i32, i32, i64)",
        "SDL_PollEvent": "i8 (ptr)",
        "miftp_dialog_start": "void (i64, ptr, i8)",
        "miftp_dialog_key": "void (i64, ptr, i8)",
        "miftp_dialog_result": "i32 (ptr, i64)",
    }
    if "announce" in ADAPTERS:
        expected.update({
            "miftp_screen_open": "i64 (i64)",
            "miftp_screen_close": "void (i64)",
            "miftp_screen_caption": "void (i64, ptr)",
            "miftp_screen_set": "void (i64, ptr)",
            "miftp_screen_check": "i8 (i64)",
            "miftp_clipboard_files": "i64 (ptr)",
        })
    attrs = ", ".join([c_long, "i64"] + [c_long] * 5)
    layouts = {"readdir_ex": attrs, "statvfs": ", ".join(["i64"] * 11)}
    # On LP64 stat_ex forwards the same SftpAttrs as readdir_ex by reference.
    has_fstat = '"libssh2_sftp_fstat_ex"' in (ROOT / "src/secure.blood").read_text(encoding="utf-8")
    if has_fstat:
        expected["libssh2_sftp_fstat_ex"] = "i32 (i64, ptr, i32)"
    if windows:
        if "clipboard" in ADAPTERS:
            expected["miftp_clipboard_check"] = "i8 ()"
        expected["miftp_win_prepare"] = "i32 (i64)"
        expected["miftp_win_tune_upload"] = "i32 (i64, i32)"
        expected["miftp_win_send"] = "i32 (i64, ptr, i32)"
        expected["miftp_win_recv"] = "i32 (i64, ptr, i32)"
        expected["miftp_win_wait"] = "i32 (i64, i8, i8)"
        expected["miftp_dialog_taskbar"] = "void (i64)"
        expected["miftp_load_windows_key"] = "i64 (ptr, ptr)"
        expected["miftp_free_windows_key"] = "void (i64, i64)"
        expected["libssh2_userauth_publickey_frommemory"] = "i32 (i64, ptr, i64, i64, i64, i64, i64, ptr)"
        layouts["stat_ex"] = attrs
        # Historical previews can use this recipe without the newer binding.
        if has_fstat:
            layouts["fstat_ex"] = attrs
    else:
        expected["miftp_data_timeout"] = "i32 (i64, i8)"
        expected["libssh2_userauth_publickey_fromfile_ex"] = "i32 (i64, ptr, i32, i64, ptr, ptr)"
    imports = {}
    records = {}
    for source in sources:
        ir = source.read_bytes()
        for result, name, args in re.findall(rb"^declare [^\n@]*?(\w+) @(\w+)\(([^)\n]*)\)", ir, re.M):
            # Ignore ABI attributes such as arm64 zeroext on byte arguments.
            types = ", ".join(arg.partition(" ")[0] for arg in args.decode().split(", "))
            imports.setdefault(name.decode(), set()).add(f"{result.decode()} ({types})")
        for name, fields in sftp_layouts(ir):
            records.setdefault(name, set()).add(fields)
    errors = []
    for name, signature in expected.items():
        if imports.get(name) != {signature}:
            errors.append(f"{name} expected {signature}, got {sorted(imports.get(name, []))}")
    for name, fields in layouts.items():
        if records.get(name) != {fields}:
            errors.append(f"{name} struct expected ({fields}), got {sorted(records.get(name, []))}")
    if not windows and "miftp_dialog_taskbar" in imports:
        errors.append("unexpected Windows taskbar binding")
    if {"miftp_ack_control", "miftp_bulk_receiver", "miftp_bulk_sender", "miftp_pace_upload"} & set(imports):
        errors.append("unexpected Linux TCP binding")
    for name in ("renameat2", "statvfs", "fchmodat"):
        if name in imports:
            errors.append(f"unexpected direct binding {name}")
    for name in sorted(imports):
        if name.startswith(("miftp_atspi_", "miftp_drag_")):
            errors.append(f"unexpected Linux desktop binding {name}")
    if errors:
        raise ValueError(f"{target}: " + ", ".join(errors))


def check_native_sources(output, target):
    expected = {name + ".c" for name in ADAPTERS}
    actual = {source.name for source in (output / "native").rglob("*.c")}
    if actual != expected:
        raise ValueError(f"{target}: expected portable adapters {sorted(expected)}, got {sorted(actual)}")


def check(target):
    with tempfile.TemporaryDirectory(prefix="miftp-codegen-") as tmp:
        output = Path(tmp) / "ir"
        subprocess.run(["blood", "--frozen", "build", "--target", target,
                        "--emit", "ir", "-o", output], cwd=ROOT, check=True)
        files = sorted(output.glob("*.ll"))
        if not any(file.name.endswith("-entry.ll") for file in files):
            raise ValueError(f"Missing entry point for {target}")
        check_native_sources(output, target)
        check_imports(files, target)
        with ThreadPoolExecutor(max_workers=2) as pool:
            for result in [pool.submit(compile_object, file, target) for file in files]:
                result.result()
        print(f"PASS {target} compiled {len(files)} objects without linking")


if __name__ == "__main__":
    for triple in TARGETS:
        check(triple)
