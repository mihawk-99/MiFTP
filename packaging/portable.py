#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Link an offline MiFTP distribution into a single native executable."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zlib

from build import ROOT, sha256
from build_windows import compiler, compile_resources, copy_dependencies


def compress_block(part, zstd):
    if not zstd:
        return zlib.compress(part, level=9)
    # Keep an exact length and a checksum in each independent frame.
    return subprocess.run(["zstd", "-q", "-c", "--single-thread", "--check", "-15",
                           f"--stream-size={len(part)}"], input=part, stdout=subprocess.PIPE, check=True).stdout


def manifest(work, files, *, zstd=False):
    """Generate trusted, bounded paths, never parse paths from an external archive."""
    dirs, names = set(), set()
    items, spans = [], []
    cursor = 0
    chunk = 1 << 20
    with (work / "payload.bin").open("wb") as data:
        for name, source in sorted(files.items()):
            parts = name.split("/")
            if (len(name) > 380 or len(parts) < 2 or
                    any(not re.fullmatch(r"[A-Za-z0-9_+@.~-]+", part) or part.startswith(".")
                        or part.endswith(".") for part in parts) or
                    name.lower() in names or source.is_symlink() or not source.is_file()):
                raise ValueError(f"Invalid portable component {name!r}")
            names.add(name.lower())
            dirs.update("/".join(parts[:i]) for i in range(1, len(parts)))
            size = source.stat().st_size
            if size > 256 << 20 or cursor + size > 2 << 30:
                raise ValueError(f"Oversize portable component {name!r}")
            # Keep even the largest library parallel. Each independent
            # stream retains its checksum and an exact output length.
            items.append(f'    {{ "{name}", {len(spans)}, {cursor}, {size} }},\n')
            with source.open("rb") as src:
                for offset in range(0, max(1, size), chunk):
                    part = src.read(chunk)
                    if len(part) != min(size - offset, chunk):
                        raise ValueError(f"Size changed while packaging {name!r}")
                    block = compress_block(part, zstd)
                    spans.append(f'    {{ {data.tell()}, {len(block)}, {cursor}, {len(part)} }},\n')
                    data.write(block)
                    cursor += len(part)
                if src.read(1):
                    raise ValueError(f"Size changed while packaging {name!r}")
            if data.tell() > 512 << 20:
                raise ValueError(f"Oversize portable component {name!r}")
    text = f"#define MIFTP_CHUNK {chunk}u\n" if zstd else ""
    text += "static const char *const folders[] = {\n"
    text += "".join(f'    "{folder}",\n' for folder in sorted(dirs))
    text += "};\nstatic const struct component components[] = {\n"
    text += "".join(items) + "};\nstatic const struct block blocks[] = {\n"
    (work / "manifest.h").write_text(text + "".join(spans) + "};\n", encoding="ascii")


def components(stage, system):
    exe = "miftp.exe" if system == "windows" else "miftp"
    result = {f"bin/{exe}": stage / "bin" / exe}
    for asset in ("butterfly.png", "miftp.png", "tide.png"):
        result[f"bin/assets/sol/{asset}"] = ROOT / "assets/sol" / asset
    result["licenses/miftp/LICENSE"] = ROOT / "LICENSE"
    result["licenses/miftp/Artwork.md"] = ROOT / "assets/sol/README.md"
    pattern = {"windows": "bin/*.dll", "linux": "lib/*.so*", "macos": "lib/*.dylib"}[system]
    libs = list(stage.glob(pattern))
    if not libs:
        raise ValueError("Missing runtime libraries")
    for lib in libs:
        result[lib.relative_to(stage).as_posix()] = lib
    for item in (stage / "share/licenses").rglob("*"):
        if item.is_file() and not item.is_symlink():
            name = item.relative_to(stage / "share/licenses").as_posix()
            result["licenses/" + re.sub(r"[^A-Za-z0-9_+@.~/-]", "_", name)] = item
    if system == "linux":
        # The launcher links the decompressor statically. Include its
        # notice even on hosts where no bundled library depends on it.
        notices = ("/usr/share/doc/libzstd-dev/copyright", "/usr/share/doc/libzstd1/copyright",
                   "/usr/share/licenses/zstd/LICENSE", "/usr/share/licenses/libzstd/LICENSE")
        for name in notices:
            if Path(name).is_file():
                result.setdefault("licenses/zstd/LICENSE", Path(name).resolve())
                break
        else:
            if "licenses/zstd/LICENSE" not in result:
                raise FileNotFoundError("Install the Zstandard license or include share/licenses/zstd/LICENSE")
    return result


def package(stage, target, system, prefix=None, *, arch=None, mac_signer=None):
    files = components(stage, system)
    target = target.absolute()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="miftp-link-") as tmp:
        work = Path(tmp)
        manifest(work, files, zstd=system == "linux")
        symbol = "_miftp_payload" if system == "macos" else "miftp_payload"
        header = {"linux": '.section .rodata\n', "macos": '.const\n',
                  "windows": '.section .rdata,"dr"\n'}[system]
        (work / "payload.S").write_text(
            f'{header}.globl {symbol}\n{symbol}:\n.incbin "payload.bin"\n'
            + ('.section .note.GNU-stack,"",@progbits\n' if system == "linux" else ""))
        cc = [os.environ.get("CC", "cc")]
        flags, link = [], []
        if system == "windows":
            compile_resources(work, prefix, arch)
            cc = compiler(prefix, arch)
            flags = ["-I", prefix / "include", "-municode", "-mwindows"]
            link = ["resources.o", prefix / "lib/libz.a", "-lbcrypt", "-ladvapi32",
                        "-static", "-s", "-Wl,--no-insert-timestamp"]
            if arch == "arm64":
                link.extend(["-fuse-ld=lld", "-rtlib=compiler-rt"])
        elif system == "linux":
            flags = ["-DMIFTP_ZSTD"]
            link = ["-pthread", "-Wl,-Bstatic", "-lzstd", "-Wl,-Bdynamic", "-Wl,-z,relro,-z,now", "-s"]
        else:
            if arch:
                flags = ["-arch", arch]
            link = ["-lz"]
        exe = work / target.name
        subprocess.run([*cc, "-std=c11", "-Os", "-Wall", "-Wextra", "-Werror", "-I.", *flags,
                        ROOT / "packaging/portable.c", "payload.S", *link, "-o", exe], cwd=work, check=True)
        if system == "windows":
            if copy_dependencies(exe, prefix, arch):
                raise ValueError("Portable launcher has external DLL dependencies")
        elif system == "macos":
            (mac_signer or sign)(exe)
        with tempfile.TemporaryDirectory(dir=target.parent) as scratch:
            temp = Path(scratch) / target.name
            shutil.copy2(exe, temp)
            temp.chmod(0o755)
            temp.replace(target)
    print(f"{sha256(target)}  {target.name} ({target.stat().st_size:,} bytes, {len(files)} components)")


def sign(path):
    subprocess.run(["codesign", "--force", "--sign", "-", "--timestamp=none", path], check=True)
    subprocess.run(["codesign", "--verify", "--strict", path], check=True)


def windows(stage, prefix, target, arch="x86_64"):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "bin").mkdir()
        exe = root / "bin/miftp.exe"
        shutil.copy2(stage / "miftp.exe", exe)
        copy_dependencies(exe, prefix, arch)
        # Only include notices from the dependency packages, never other
        # executables from the compiler's installation.
        notices = root / "share/licenses"
        for notice in sorted((prefix / "share/licenses").glob("*/*")):
            if notice.is_file() and not notice.is_symlink() and notice.stat().st_size < 2 ** 20:
                out = notices / notice.parent.name / notice.name
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(notice, out)
        package(root, target, "windows", prefix, arch=arch)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("system", choices=("linux", "windows", "macos"))
    parser.add_argument("stage", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--prefix", type=Path)
    parser.add_argument("--arch", choices=("x86_64", "arm64"), default="x86_64")
    args = parser.parse_args()
    if args.system == "windows":
        if not args.prefix:
            parser.error("The Windows launcher needs a UCRT64 --prefix")
        windows(args.stage.resolve(), args.prefix.resolve(), args.target, args.arch)
    elif args.system == "linux" and sys.platform.startswith("linux") or args.system == "macos" and sys.platform == "darwin":
        package(args.stage.resolve(), args.target, args.system)
    else:
        parser.error("Build this launcher on the target OS")
