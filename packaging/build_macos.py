#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Link MiFTP against the Apple SDK and relocate its non-system dylibs."""

import argparse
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
    raise ValueError(f"Cannot locate Homebrew runtime {name!r} from {owner}")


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


def build(obj, target, arch):
    if platform.system() != "Darwin" or arch != platform.machine():
        raise ValueError(f"Expected a native macOS {arch} runner")
    brew = Path(output("brew", "--prefix")).resolve()
    paths = [Path(output("brew", "--prefix", formula)) / "lib/pkgconfig"
             for formula in ("openssl@3", "libxml2")]
    paths.extend([brew / "lib/pkgconfig", brew / "share/pkgconfig"])
    os.environ["PKG_CONFIG_PATH"] = os.pathsep.join(map(str, paths))
    flags = shlex.split(output("pkg-config", "--cflags", "--libs", *PACKAGES))
    with tempfile.TemporaryDirectory(prefix="miftp-macos-") as tmp:
        stage = Path(tmp).resolve()
        (stage / "bin").mkdir()
        (stage / "lib").mkdir()
        exe = stage / "bin/miftp"
        subprocess.run(["xcrun", "clang", "-arch", arch, "-mmacosx-version-min=15.0", "-O2",
                        "-Wl,-headerpad_max_install_names", "-Wl,-dead_strip", obj,
                        *(ROOT / "native" / (s + ".c") for s in ADAPTERS), *flags, "-liconv",
                        "-o", exe], check=True)
        subprocess.run(["strip", "-x", exe], check=True)
        relocate(stage, brew)
        package(stage, target, "macos")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("object", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--arch", required=True, choices=("x86_64", "arm64"))
    args = parser.parse_args()
    build(args.object, args.target, args.arch)
