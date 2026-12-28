#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Build local Linux packages without modifying the desktop or installing runtimes."""

import argparse
from datetime import datetime, timezone
import hashlib
import io
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
APP = "io.github.mihawk99.MiFTP"
PLATFORM = "org.kde.Platform"
BRANCH = "6.11"
ARCH = platform.machine()
RUNTIME = f"https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-{ARCH}"
RUNTIMES = {
    "x86_64": "2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d",
    "aarch64": "00cbdfcf917cc6c0ff6d3347d59e0ca1f7f45a6df1a428a0d6d8a78664d87444",
}
RUNTIME_SHA256 = RUNTIMES.get(ARCH)
WAYLAND_CLIENT = "libwayland-client.so.0"
WAYLAND_SHA256 = "18d739c70810b52abc38e98f1820348d6649c108d037775c2a80da268b58a2c2"
FONTCONFIG = "libfontconfig.so.1"
FONTCONFIG_SHA256 = "95013637eff5f81d4871dd16cd098c273264c16d0f9f0b27cc43b81b2794bee3"
VERSION = re.search(r'version: "([0-9.]+)"', (ROOT / "package.blood").read_text())[1]
NAME = f"MiFTP-{VERSION}-{ARCH}"


def copy(source, target, mode=0o644):
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    target.chmod(mode)


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def check_help(text):
    words = text.split()
    if words[:2] != ["MiFTP", f"v{VERSION}"]:
        raise RuntimeError(f"Expected MiFTP version {VERSION} from package.blood")
    if "--ftps" not in words or "--sftp" not in words:
        raise RuntimeError("The packaged command did not return MiFTP protocol options")


def stage(prefix, binary):
    copy(binary, prefix / "bin/miftp", 0o755)
    for asset in ("butterfly.png", "miftp.png", "tide.png", "README.md"):
        copy(ROOT / "assets/sol" / asset, prefix / "bin/assets/sol" / asset)
    copy(ROOT / "LICENSE", prefix / "share/licenses/miftp/LICENSE")
    entry = prefix / "share/applications" / f"{APP}.desktop"
    copy(ROOT / "packaging" / entry.name, entry)
    subprocess.run(["desktop-file-validate", entry], check=True)
    for size, ext in (("256x256", "png"), ("scalable", "svg")):
        copy(ROOT / f"assets/sol/miftp.{ext}",
             prefix / f"share/icons/hicolor/{size}/apps/{APP}.{ext}")


def libraries(binary, env=None):
    # Inspect a trusted local build. Keep the loader and its glibc family on
    # the target system, where they match the host's DNS and account modules.
    listing = subprocess.check_output(["ldd", binary], text=True, env=env, timeout=60)
    for line in listing.splitlines():
        # A DT_NEEDED pathname bypasses RPATH and ldd can show it without
        # "=>". Never silently skip a dependency the build host supplied.
        entry = re.fullmatch(r"(.+) \(0x[0-9a-fA-F]+\)", line.strip())
        if not entry:
            raise RuntimeError(f"Unresolved library: {line.strip()}")
        name, _, path = entry[1].partition(" => ")
        if name == "linux-vdso.so.1" or re.fullmatch(
                r"(?:/usr)?/lib(?:64|/(?:x86_64|aarch64)-linux-gnu)?/ld-linux-(?:x86-64\.so\.2|aarch64\.so\.1)", name):
            continue
        if not re.fullmatch(r"[\w.+-]+", name) or name in (".", "..") or not path.startswith("/"):
            raise RuntimeError(f"Cannot relocate dependency: {entry[1]}")
        if not re.fullmatch(r"lib(c|dl|m|mvec|pthread|resolv|rt|util|anl)\.so\.\d+", name):
            yield name, Path(path)


def include_libs(prefix, libs, wayland_license=None, fontconfig_license=None):
    manifest = []
    for name, source in sorted(libs.items()):
        lib = prefix / "lib" / name
        copy(source, lib)
        # A library can have its own RUNPATH (e.g. Debian libpulse).
        # That overrides the main executable's RPATH for its dependencies.
        # Relocate only the staged copy, before taking the inventory hash.
        search = subprocess.check_output(["patchelf", "--print-rpath", lib], text=True)
        if search.strip():
            subprocess.run(["patchelf", "--force-rpath", "--set-rpath", "$ORIGIN", lib],
                           check=True)
        manifest.append(f"{sha256(lib)}  {name}\n")
        if name == WAYLAND_CLIENT and wayland_license is not None:
            copy(wayland_license, prefix / "share/licenses/wayland/COPYING")
        elif name == FONTCONFIG and fontconfig_license is not None:
            copy(fontconfig_license, prefix / "share/licenses/fontconfig/COPYING")
        elif shutil.which("dpkg-query"):
            info = subprocess.run(["dpkg-query", "-S", source.resolve()],
                                  text=True, capture_output=True)
            package = info.stdout.partition(":")[0]
            notice = Path("/usr/share/doc") / package / "copyright"
            if package and notice.is_file():
                copy(notice, prefix / "share/licenses" / package / "copyright")
        elif shutil.which("pacman"):
            package = subprocess.check_output(["pacman", "-Qqo", source], text=True).strip()
            for notice in (Path("/usr/share/licenses") / package).glob("*"):
                if notice.is_file():
                    copy(notice, prefix / "share/licenses" / package / notice.name)
    (prefix / "share/licenses/miftp/libraries.sha256").write_text("".join(manifest))


def check_wayland_client(client):
    # The host's EGL and Vulkan drivers load into MiFTP's process. They
    # resolve Wayland calls against the client already loaded by SDL.
    symbols = subprocess.check_output(
        ["nm", "-D", "--defined-only", "--format=posix", client], text=True, timeout=30)
    names = {line.split()[0].split("@")[0] for line in symbols.splitlines() if line.strip()}
    missing = {"wl_fixes_interface", "wl_display_dispatch_queue_timeout"} - names
    if missing:
        raise RuntimeError(f"{client.name} lacks {', '.join(sorted(missing))}. "
                           "Build the AppImage with --wayland-source (see docs/packaging.md).")


def build_wayland_client(work, archive):
    # Verify the exact git archive before extracting or compiling it. Only
    # the client library and its license go into the image.
    data = archive.read_bytes()
    if hashlib.sha256(data).hexdigest() != WAYLAND_SHA256:
        raise RuntimeError("Expected the pinned Wayland 1.24.0 source archive (see docs/packaging.md)")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as source:
        source.extractall(work, filter="data")
    tree = work / "wayland-1.24.0"
    output = work / "wayland-build"
    subprocess.run(["meson", "setup", output, tree, "--buildtype=release",
                    "--wrap-mode=nodownload", "-Ddocumentation=false", "-Dtests=false",
                    "-Ddtd_validation=false"], check=True)
    subprocess.run(["meson", "compile", "-C", output, "wayland-client"], check=True)
    return output / "src" / WAYLAND_CLIENT, tree / "COPYING"


def build_fontconfig(work, archive):
    # New desktop rules use genericfamily and xsi:nil. Keep reading the
    # user's system and per-user rules with a parser that understands both.
    if sha256(archive) != FONTCONFIG_SHA256:
        raise RuntimeError("Expected the pinned Fontconfig 2.18.4 source archive (see docs/packaging.md)")
    with tarfile.open(archive, mode="r:xz") as source:
        source.extractall(work, filter="data")
    tree = work / "fontconfig-2.18.4"
    env = dict(os.environ, CFLAGS=f"-O2 -ffile-prefix-map={tree}=.")
    subprocess.run(["./configure", "--prefix=/usr", "--sysconfdir=/etc", "--localstatedir=/var",
                    "--disable-static", "--disable-docs", "--disable-cache-build",
                    "--disable-dependency-tracking", "--disable-nls"], cwd=tree, env=env, check=True)
    # Generate the tables first. Skip tools, installation, and cache updates.
    subprocess.run(["make", "-j4", "SUBDIRS=fontconfig fc-case fc-lang fc-const fc-genericfamily src"],
                   cwd=tree, env=env, check=True)
    library = tree / "src/.libs" / FONTCONFIG
    subprocess.run(["strip", "--strip-unneeded", library.resolve(strict=True)], check=True)
    return library, tree / "COPYING"


def appimage(work, binary, epoch, runtime, wayland_source=None, standalone=None, fontconfig_source=None):
    if not runtime.is_file() or sha256(runtime) != RUNTIME_SHA256:
        raise SystemExit(f"Expected {runtime} with SHA-256 {RUNTIME_SHA256}\nDownload from {RUNTIME}")
    app = work / "MiFTP.AppDir"
    prefix = app / "usr"
    stage(prefix, binary)
    copy(ROOT / "packaging/update.py", prefix / "share/miftp/update.py")
    libs = dict(libraries(binary))
    wayland_license = None
    if wayland_source is not None:
        libs[WAYLAND_CLIENT], wayland_license = build_wayland_client(work, wayland_source)
    fontconfig_license = None
    if fontconfig_source is not None:
        libs[FONTCONFIG], fontconfig_license = build_fontconfig(work, fontconfig_source)
        for name, dependency in libraries(libs[FONTCONFIG]):
            libs.setdefault(name, dependency)
    check_wayland_client(libs[WAYLAND_CLIENT])
    include_libs(prefix, libs, wayland_license, fontconfig_license)
    # The RPATH applies only to this executable and its dependencies. Helper
    # applications launched by MiFTP keep their original library search path.
    subprocess.run(["patchelf", "--force-rpath", "--set-rpath", "$ORIGIN/../lib",
                    prefix / "bin/miftp"], check=True)
    if standalone:
        from portable import package
        package(prefix, standalone, "linux")
        check_help(subprocess.check_output([standalone, "--help"], cwd=work, text=True, timeout=60,
                                           env=dict(os.environ, TMPDIR=str(work), LD_BIND_NOW="1")))
    (app / "AppRun").symlink_to("usr/bin/miftp")
    (app / f"{APP}.desktop").symlink_to(f"usr/share/applications/{APP}.desktop")
    (app / f"{APP}.png").symlink_to(f"usr/share/icons/hicolor/256x256/apps/{APP}.png")
    (app / ".DirIcon").symlink_to(f"{APP}.png")
    image = work / f"{NAME}.AppImage"
    squash = work / "app.squashfs"
    # Older squashfs-tools rejects explicit times together with SOURCE_DATE_EPOCH.
    env = os.environ.copy()
    env.pop("SOURCE_DATE_EPOCH", None)
    subprocess.run(["mksquashfs", app, squash, "-noappend", "-all-root", "-no-xattrs",
                    "-mkfs-time", epoch, "-all-time", epoch, "-comp", "zstd",
                    "-processors", "2", "-no-progress", "-quiet"], check=True, env=env)
    with image.open("wb") as output:
        for source in (runtime, squash):
            with source.open("rb") as file:
                shutil.copyfileobj(file, output)
    image.chmod(0o755)
    # The runtime caches a full extracted tree in TMPDIR. Clean it up with the build.
    help_text = subprocess.check_output([image, "--appimage-extract-and-run", "--help"],
                                        cwd=work, text=True, timeout=60,
                                        env=dict(os.environ, TMPDIR=str(work), LD_BIND_NOW="1"))
    check_help(help_text)
    return image


def flatpak_keyring(prefix, runtime):
    # Use runtime libsecret. Do not bundle a host keyring client or grant
    # access to the host Secret Service. Password prompts still work without it.
    if (not (runtime / "libsecret-1.so.0").is_file() or not shutil.which("pkg-config")
            or not shutil.which("cc")
            or subprocess.run(["pkg-config", "--exists", "libsecret-1"]).returncode):
        print("Flatpak will prompt for passwords (no libsecret build support)")
        return
    flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "libsecret-1"], text=True)
    helper = prefix / "libexec/miftp-keyring"
    helper.parent.mkdir()
    source = ROOT / "packaging/keyring.c"
    subprocess.run(["cc", "-O2", "-fPIE", "-pie", source, "-o", helper, *shlex.split(flags)],
                   check=True)
    subprocess.run([runtime / "ld-linux-x86-64.so.2", "--inhibit-cache", "--library-path",
                    runtime, helper, "--help"], env=dict(os.environ, LD_BIND_NOW="1"), check=True)
    copy(source, prefix / "share/licenses/miftp/keyring.c")


def flatpak(work, binary, epoch):
    # Use a read-only installed runtime. Add only libraries absent from it,
    # then resolve all symbols under its loader before exporting anything.
    location = subprocess.check_output(
        ["flatpak", "info", "--show-location", f"{PLATFORM}//{BRANCH}"], text=True).strip()
    runtime = Path(location) / "files/lib/x86_64-linux-gnu"
    app = work / "flatpak"
    prefix = app / "files"
    stage(prefix, binary)
    host = dict(libraries(binary))
    needed = {}
    pending = [binary]
    while pending:
        dependencies = subprocess.check_output(["patchelf", "--print-needed", pending.pop()],
                                               text=True)
        for name in dependencies.splitlines():
            if name not in needed and not (runtime / name).exists():
                if name not in host:
                    raise SystemExit(f"Unresolved library: {name}")
                needed[name] = host[name]
                pending.append(host[name])
    include_libs(prefix, needed)
    flatpak_keyring(prefix, runtime)
    help_text = subprocess.check_output(
        [runtime / "ld-linux-x86-64.so.2", "--inhibit-cache", "--library-path",
         f"{prefix}/lib:{runtime}", prefix / "bin/miftp", "--help"],
        cwd=work, text=True, timeout=60, env=dict(os.environ, LD_BIND_NOW="1"))
    check_help(help_text)
    (app / "metadata").write_text(f"[Application]\nname={APP}\nruntime={PLATFORM}/{ARCH}/{BRANCH}\n"
                                  f"sdk=org.kde.Sdk/{ARCH}/{BRANCH}\n")
    repo = work / "repo"
    bundle = work / f"{NAME}.flatpak"
    subprocess.run(["flatpak", "build-finish", "--command=miftp", "--no-inherit-permissions",
                    "--share=network", "--share=ipc",
                    "--socket=wayland", "--socket=fallback-x11", "--device=dri",
                    "--filesystem=xdg-download", "--filesystem=xdg-documents", app], check=True)
    subprocess.run(["flatpak", "build-export", f"--timestamp=@{epoch}", repo, app, "stable"], check=True)
    # OSTree stamps the delta header independently of build-export's timestamp.
    # Set the clock only for this local bundle writer, never for MiFTP or TLS.
    stamp = datetime.fromtimestamp(int(epoch), timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    env = dict(os.environ, TZ="UTC", FAKETIME_DONT_FAKE_MONOTONIC="1")
    if lib := os.getenv("MIFTP_LIBFAKETIME"):
        command = []
        env.update(LD_PRELOAD=str(Path(lib).resolve(strict=True)), FAKETIME=stamp)
    else:
        command = ["faketime", "-f", stamp]
    subprocess.run([*command, "flatpak", "build-bundle", repo, bundle, APP, "stable"],
                   env=env, check=True)
    return bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("format", choices=("appimage", "flatpak", "both"))
    parser.add_argument("--binary", type=Path, default=ROOT / "miftp")
    parser.add_argument("--output", type=Path, default=ROOT / "build/packaging")
    parser.add_argument("--runtime", type=Path, default=ROOT / f"build/packaging/runtime-{ARCH}")
    parser.add_argument("--standalone", action="store_true", help="Also link a one-file Linux executable without FUSE")
    parser.add_argument("--wayland-source", type=Path,
                        help="Build the AppImage client from the pinned Wayland 1.24.0 git archive")
    parser.add_argument("--fontconfig-source", type=Path,
                        help="Build the Linux font parser from the pinned Fontconfig 2.18.4 tar.xz")
    args = parser.parse_args()
    if platform.system() != "Linux" or ARCH not in RUNTIMES:
        parser.error("Packaging requires x86-64 or ARM64 Linux")
    if args.format != "appimage" and ARCH != "x86_64":
        parser.error("The Flatpak build requires x86-64")
    if args.format == "flatpak" and args.standalone:
        parser.error("--standalone requires the AppImage runtime tree")
    epoch = os.getenv("SOURCE_DATE_EPOCH", "1767225600")
    if not epoch.isdecimal() or int(epoch) > 0xffffffff:
        parser.error("SOURCE_DATE_EPOCH must be an unsigned 32-bit Unix timestamp")
    os.umask(0o022)
    for key in ("LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT"):
        os.environ.pop(key, None)
    os.environ["LC_ALL"] = "C.UTF-8"
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    binary = args.binary.resolve(strict=True)
    # Blood scans the workspace for symlinks, including ignored build outputs.
    # Keep the AppDir, OSTree repository and other intermediates outside it.
    with tempfile.TemporaryDirectory(prefix="miftp-package-") as tmp:
        work = Path(tmp)
        artifacts = []
        if args.format in ("appimage", "both"):
            standalone = work / NAME if args.standalone else None
            artifacts.append(appimage(work, binary, epoch, args.runtime, args.wayland_source,
                                      standalone, args.fontconfig_source))
            if standalone:
                artifacts.append(standalone)
        if args.format in ("flatpak", "both"):
            artifacts.append(flatpak(work, binary, epoch))
        for artifact in artifacts:
            with tempfile.TemporaryDirectory(dir=output) as staging:
                staged = Path(staging) / artifact.name
                shutil.copy2(artifact, staged)
                staged.replace(output / artifact.name)
            print(f"{sha256(output / artifact.name)}  {artifact.name}")


if __name__ == "__main__":
    main()
