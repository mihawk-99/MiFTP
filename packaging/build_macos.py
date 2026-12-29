#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Link MiFTP against the Apple SDK and relocate its non-system dylibs."""

import argparse
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import tempfile

from build import ROOT
from check_targets import ADAPTERS
from portable import package, sign

SYSTEM = ("/System/Library/", "/usr/lib/")
PACKAGES = ("sdl3", "cairo", "pangocairo", "pango", "gio-2.0", "fontconfig",
            "openssl", "libssh2", "libxml-2.0")


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def imports(path):
    lines = output("otool", "-L", path).splitlines()[1:]
    # A dylib's first entry is its own LC_ID_DYLIB.
    for line in lines[1 if path.suffix == ".dylib" else 0:]:
        name, sep, _ = line.strip().partition(" (compatibility version ")
        if not sep:
            raise ValueError(f"Unknown dependency record in {path}: {line!r}")
        if not name.startswith(SYSTEM):
            yield name


def check_deployment(path):
    # The host SDK can change on a runner retry. Check the actual Mach-O
    # minimum, including all bundled dylibs, before offering a macOS 15 file.
    versions = re.findall(r"^\s*minos\s+(\d+(?:\.\d+)*)\s*$", output("otool", "-l", path), re.M)
    if len(versions) != 1 or tuple(map(int, versions[0].split("."))) > (15, 0, 0):
        raise ValueError(f"Cannot confirm macOS 15 support for {path.name}: {versions}")


def find_dependency(name, owner, brew):
    if name.startswith("@loader_path/"):
        options = [owner.parent / name[13:]]
    elif name.startswith("@rpath/"):
        lib = name[7:]
        rpaths = re.findall(r"cmd LC_RPATH\s+cmdsize \d+\s+path (.+?) \(offset ",
                            output("otool", "-l", owner))
        options = [Path(p.replace("@loader_path", str(owner.parent))) / lib for p in rpaths]
        options.extend([owner.parent / lib, brew / "lib" / lib])
    else:
        options = [Path(name)]
    for path in options:
        if path.is_absolute() and path.is_file() and path.resolve().is_relative_to(brew):
            return path.resolve()
    raise ValueError(f"Cannot locate runtime {name!r} from {owner}")


def relocate(stage, brew):
    binary = stage / "bin/miftp"
    pending = [(binary, binary)]
    copies = {}
    while pending:
        original, path = pending.pop()
        path.chmod(0o755)
        args = []
        if path != binary:
            args = ["-id", "@loader_path/" + path.name]
        for name in sorted(set(imports(path))):
            source = find_dependency(name, original, brew)
            file = source.name
            if source.suffix != ".dylib" or copies.setdefault(file, source) != source:
                raise ValueError(f"Conflicting or invalid dylib {source}")
            target = stage / "lib" / file
            if not target.exists():
                shutil.copyfile(source, target)
                pending.append((source, target))
                # Preserve the distribution's notices alongside the libraries.
                for root in source.parents:
                    if root == brew:
                        break
                    if (root / "INSTALL_RECEIPT.json").is_file():
                        for pattern in ("LICENSE*", "COPYING*", "NOTICE*"):
                            for notice in root.glob(pattern):
                                if notice.is_file() and not notice.is_symlink():
                                    folder = stage / "share/licenses" / root.parent.name
                                    folder.mkdir(parents=True, exist_ok=True)
                                    shutil.copyfile(notice, folder / notice.name)
                        break
            relative = ("../lib/" if path == binary else "") + file
            args.extend(["-change", name, "@loader_path/" + relative])
        if args:
            subprocess.run(["install_name_tool", *args, path], check=True)
        sign(path)

    for file in [binary, *(stage / "lib").glob("*.dylib")]:
        for name in imports(file):
            if not name.startswith("@loader_path/"):
                raise ValueError(f"{file} still depends on {name}")
            resolved = (file.parent / name[13:]).resolve(strict=True)
            if resolved.parent != stage / "lib":
                raise ValueError(f"Unexpected dependency path {resolved}")


def pinned_libraries(prefix, stage, arch):
    # Use the Apple SDK for libxml2 and a separate, locked prefix for
    # everything else. Runner OS updates must not raise our deployment target.
    subdir = {"x86_64": "osx-64", "arm64": "osx-arm64"}[arch]
    for record in sorted((prefix / "conda-meta").glob("*.json")):
        info = json.loads(record.read_text())
        if info["subdir"] != subdir:
            raise ValueError(f"Expected a {subdir} library, found {record}")
        notices = Path(info["extracted_package_dir"]) / "info/licenses"
        destination = stage / "share/licenses" / info["name"]
        shutil.copytree(notices, destination)
    libs = "SDL3 pangocairo-1.0 pango-1.0 cairo gio-2.0 gobject-2.0 glib-2.0 fontconfig ssl ssh2 crypto iconv".split()
    for name in libs:
        file = prefix / "lib" / f"lib{name}.dylib"
        subprocess.run(["lipo", file, "-verify_arch", arch], check=True)
    return ["-I", prefix / "include", "-L", prefix / "lib", *("-l" + name for name in libs), "-lxml2", "-lz"]


def apple_libraries():
    brew = Path(output("brew", "--prefix")).resolve()
    paths = [Path(output("brew", "--prefix", formula)) / "lib/pkgconfig"
             for formula in ("openssl@3", "libxml2")]
    paths.extend([brew / "lib/pkgconfig", brew / "share/pkgconfig"])
    os.environ["PKG_CONFIG_PATH"] = os.pathsep.join(map(str, paths))
    return brew, [*shlex.split(output("pkg-config", "--cflags", "--libs", *PACKAGES)), "-liconv", "-lz"]


def build(obj, target, arch, library_prefix=None, signing_stage=None):
    if platform.system() != "Darwin" or (not library_prefix and arch != platform.machine()):
        raise ValueError(f"Expected a macOS {arch} toolchain")
    with tempfile.TemporaryDirectory(prefix="miftp-macos-") as tmp:
        stage = Path(tmp).resolve()
        (stage / "bin").mkdir()
        (stage / "lib").mkdir()
        exe = stage / "bin/miftp"
        if library_prefix:
            prefix = library_prefix.resolve(strict=True)
            flags = pinned_libraries(prefix, stage, arch)
        else:
            prefix, flags = apple_libraries()
        subprocess.run(["xcrun", "clang", "-arch", arch, "-mmacosx-version-min=15.0", "-O2",
                        "-Wl,-headerpad_max_install_names", "-Wl,-dead_strip", obj,
                        *(ROOT / "native" / (s + ".c") for s in ADAPTERS), *flags,
                        "-framework", "AppKit", "-framework", "CoreFoundation",
                        "-o", exe], check=True)
        subprocess.run(["strip", "-x", exe], check=True)
        relocate(stage, prefix)
        package(stage, target, "macos", arch=arch)
        subprocess.run(["lipo", target, "-verify_arch", arch], check=True)
        if library_prefix:
            for file in [target, exe, *(stage / "lib").glob("*.dylib")]:
                check_deployment(file)
        if signing_stage:
            shutil.copytree(stage, signing_stage)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("object", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--arch", required=True, choices=("x86_64", "arm64"))
    parser.add_argument("--library-prefix", "--intel-prefix", type=Path)
    parser.add_argument("--signing-stage", type=Path, help="Keep a separate copy for inside-out signing")
    args = parser.parse_args()
    build(args.object, args.target, args.arch, args.library_prefix, args.signing_stage)
