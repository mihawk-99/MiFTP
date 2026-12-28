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
from portable import package, sign

SYSTEM = ("/System/Library/", "/usr/lib/")
PACKAGES = ("sdl3", "cairo", "pangocairo", "pango", "gio-2.0", "fontconfig",
            "openssl", "libssh2", "libxml-2.0")
ADAPTERS = ("certificate", "dialog", "encoding", "platform", "trust")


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


def intel_libraries(prefix, stage):
    # Use the Apple SDK for libxml2. The other libraries are pinned Intel
    # binaries in a private prefix, independent of the host Homebrew CPU.
    for record in sorted((prefix / "conda-meta").glob("*.json")):
        info = json.loads(record.read_text())
        if info["subdir"] != "osx-64":
            raise ValueError(f"Expected an Intel library, found {record}")
        notices = Path(info["extracted_package_dir"]) / "info/licenses"
        destination = stage / "share/licenses" / info["name"]
        shutil.copytree(notices, destination)
    libs = "SDL3 pangocairo-1.0 pango-1.0 cairo gio-2.0 gobject-2.0 glib-2.0 fontconfig ssl ssh2 crypto iconv".split()
    for name in libs:
        file = prefix / "lib" / f"lib{name}.dylib"
        subprocess.run(["lipo", file, "-verify_arch", "x86_64"], check=True)
    return ["-I", prefix / "include", "-L", prefix / "lib", *("-l" + name for name in libs), "-lxml2"]


def apple_libraries():
    brew = Path(output("brew", "--prefix")).resolve()
    paths = [Path(output("brew", "--prefix", formula)) / "lib/pkgconfig"
             for formula in ("openssl@3", "libxml2")]
    paths.extend([brew / "lib/pkgconfig", brew / "share/pkgconfig"])
    os.environ["PKG_CONFIG_PATH"] = os.pathsep.join(map(str, paths))
    return brew, [*shlex.split(output("pkg-config", "--cflags", "--libs", *PACKAGES)), "-liconv"]


def build(obj, target, arch, intel_prefix=None, signing_stage=None):
    if platform.system() != "Darwin" or (not intel_prefix and arch != platform.machine()):
        raise ValueError(f"Expected a macOS {arch} toolchain")
    if intel_prefix and arch != "x86_64":
        raise ValueError("The Intel library prefix is only for x86_64")
    with tempfile.TemporaryDirectory(prefix="miftp-macos-") as tmp:
        stage = Path(tmp).resolve()
        (stage / "bin").mkdir()
        (stage / "lib").mkdir()
        exe = stage / "bin/miftp"
        if intel_prefix:
            prefix = intel_prefix.resolve(strict=True)
            flags = intel_libraries(prefix, stage)
        else:
            prefix, flags = apple_libraries()
        subprocess.run(["xcrun", "clang", "-arch", arch, "-mmacosx-version-min=15.0", "-O2",
                        "-Wl,-headerpad_max_install_names", "-Wl,-dead_strip", obj,
                        *(ROOT / "native" / (s + ".c") for s in ADAPTERS), *flags,
                        "-o", exe], check=True)
        subprocess.run(["strip", "-x", exe], check=True)
        relocate(stage, prefix)
        package(stage, target, "macos", arch=arch)
        subprocess.run(["lipo", target, "-verify_arch", arch], check=True)
        if signing_stage:
            shutil.copytree(stage, signing_stage)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("object", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--arch", required=True, choices=("x86_64", "arm64"))
    parser.add_argument("--intel-prefix", type=Path)
    parser.add_argument("--signing-stage", type=Path, help="Keep a separate copy for inside-out signing")
    args = parser.parse_args()
    build(args.object, args.target, args.arch, args.intel_prefix, args.signing_stage)
