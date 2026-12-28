#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the release checks without downloading a runtime or running a desktop."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import build
import verify


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="MiFTP test ")
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.image = self.work / "MiFTP.AppImage"
        self.image.touch()
        self.prefix = self.work / "squashfs-root/usr"
        build.stage(self.prefix, self.image)
        build.copy(build.ROOT / "packaging/update.py", self.prefix / "share/miftp/update.py")
        self.launcher = self.prefix.parent / "AppRun"
        self.launcher.symlink_to("usr/bin/miftp")
        self.entry = self.prefix / f"share/applications/{build.APP}.desktop"
        self.icon = self.prefix / f"share/icons/hicolor/256x256/apps/{build.APP}.png"
        for source in (self.entry, self.icon):
            (self.prefix.parent / source.name).symlink_to(source.relative_to(self.prefix.parent))
        (self.prefix.parent / ".DirIcon").symlink_to(self.icon.name)
        self.library = self.prefix / "lib/libexample.so.1"
        build.copy(self.image, self.library)
        manifest = self.prefix / "share/licenses/miftp/libraries.sha256"
        manifest.write_text(f"{build.sha256(self.library)}  {self.library.name}\n")
        self.help = f"MiFTP v{build.VERSION} — FTP\n  --ftps\n  --sftp\n"
        self.loader = (f"libexample.so.1 => {self.library} (0x0123)\n"
                       "libc.so.6 => /usr/lib/libc.so.6 (0x0456)\n")

    def output(self, args, **kwargs):
        if args[0] == "ldd":
            self.assertEqual(args[1], (self.prefix / "bin/miftp").resolve())
            return self.loader
        if args[-1] == "--help":
            return self.help
        if args[-1] == "--appimage-extract" or args[0] in ("ostree", "flatpak"):
            return ""  # Already staged in setUp.
        return self.check_output(args, **kwargs)

    def check(self):
        self.check_output = verify.subprocess.check_output
        with patch.object(verify.subprocess, "check_output", self.output), patch("builtins.print"):
            verify.verify(self.image, self.work)

    def test_bundle_in_directory_with_spaces(self):
        self.check()

    def test_refuse_dependency_with_absolute_filename(self):
        # A local shared object with no SONAME records its full path in the
        # executable. Both --help and ldd succeed until the build tree moves.
        helper = self.work / "local.so"
        binary = self.work / "consumer"
        subprocess.run(["cc", "-o", helper, "-shared", "-fPIC", "-x", "c", "-"],
                       input="int value(void) {return 1;}", text=True, check=True)
        subprocess.run(["cc", "-o", binary, "-x", "c", "-", "-x", "none", helper],
                       input="int value(void); int main(void) {return value() != 1;}",
                       text=True, check=True)
        subprocess.run([binary], check=True)
        with self.assertRaisesRegex(RuntimeError, "local.so"):
            dict(build.libraries(binary))

    def test_refuse_unbundled_library_without_lib_prefix(self):
        self.loader += "codec.so.1 => /usr/lib/codec.so.1 (0x0789)\n"
        with self.assertRaisesRegex(RuntimeError, "host library: codec"):
            self.check()

    def test_dependencies_with_private_search_paths_stay_inside_appimage(self):
        # Reproduce Debian's libpulse -> private libpulsecommon lookup. The
        # system libraries remain available, so checking --help alone passes.
        system = self.work / "host"
        system.mkdir()
        helper, driver = "libhelper.so.1", "libdriver.so.1"

        def compile_source(output, code, *args):
            subprocess.run(["cc", "-o", output, "-x", "c", "-", *args],
                           input=code, text=True, check=True)

        compile_source(system / helper, "int value(void) {return 1;}", "-shared",
                       "-fPIC", f"-Wl,-soname,{helper}")
        compile_source(system / driver, "int value(void); int run(void) {return value();}",
                       "-shared", "-fPIC", f"-Wl,-soname,{driver}", f"-L{system}",
                       f"-l:{helper}", "-Wl,--enable-new-dtags", f"-Wl,-rpath,{system}")
        binary = self.prefix / "bin/miftp"
        compile_source(binary, "int run(void); int main(void) {return run() != 1;}",
                       f"-L{system}", f"-l:{driver}", "-Wl,--disable-new-dtags",
                       "-Wl,-rpath,$ORIGIN/../lib")
        before = build.sha256(system / driver)
        with patch("build.shutil.which", return_value=None):
            build.include_libs(self.prefix, {name: system / name for name in (helper, driver)})
        self.assertEqual(before, build.sha256(system / driver))
        dependencies = dict(build.libraries(binary))
        for name in (helper, driver):
            self.assertEqual(dependencies[name].resolve(), self.prefix / "lib" / name)
        # Check that the private path is not needed at run time.
        system.rename(self.work / "off-line")
        subprocess.run([binary], check=True)

    def test_refuse_unverified_fontconfig_source(self):
        archive = self.work / "fontconfig-2.18.4.tar.xz"
        archive.write_bytes(b"unexpected source")
        with self.assertRaisesRegex(RuntimeError, "Fontconfig 2.18.4"):
            build.build_fontconfig(self.work, archive)
        self.assertFalse((self.work / "fontconfig-2.18.4").exists())

    def test_refuse_unverified_wayland_source(self):
        archive = self.work / "wayland-1.24.0.tar"
        archive.write_bytes(b"unexpected contents")
        with self.assertRaisesRegex(RuntimeError, "pinned Wayland"):
            build.build_wayland_client(self.work, archive)

    def test_require_wayland_client_for_desktop_drivers(self):
        # --help and Xvfb work even when Mesa on Wayland needs symbols
        # missing from the bundled client. Keep this check independent of
        # the build machine's compositor and graphics stack.
        client = self.prefix / "lib/libwayland-client.so.0"
        self.loader += f"{client.name} => {client} (0x0789)\n"
        manifest = self.prefix / "share/licenses/miftp/libraries.sha256"
        other = manifest.read_text()

        def publish(code):
            subprocess.run(["cc", "-shared", "-fPIC", "-x", "c", "-", "-o", client],
                           input=code, text=True, check=True)
            manifest.write_text(other + f"{build.sha256(client)}  {client.name}\n")

        publish("int wl_display_roundtrip(void) {return 0;}")
        with self.assertRaisesRegex(RuntimeError, "wl_fixes_interface"):
            self.check()
        publish("int wl_fixes_interface;")
        with self.assertRaisesRegex(RuntimeError, "wl_display_dispatch_queue_timeout"):
            build.check_wayland_client(client)
        publish("int wl_fixes_interface; int wl_display_dispatch_queue_timeout(void) {return 0;}")
        build.check_wayland_client(client)

    def test_refuse_unexpected_launcher(self):
        self.launcher.unlink()
        self.launcher.symlink_to(self.image)
        with self.assertRaisesRegex(RuntimeError, "AppRun"):
            self.check()

    def test_refuse_stale_desktop_command(self):
        self.entry.write_text(self.entry.read_text().replace("Exec=miftp gui", "Exec=obsolete gui"))
        subprocess.run(["desktop-file-validate", self.entry], check=True)
        with self.assertRaisesRegex(RuntimeError, "desktop"):
            self.check()

    def test_require_appimage_icon(self):
        (self.prefix.parent / ".DirIcon").unlink()
        with self.assertRaisesRegex(RuntimeError, "DirIcon"):
            self.check()

    def flatpak(self):
        self.image = self.image.rename(self.image.with_suffix(".flatpak"))
        app = self.work / "extracted"
        app.mkdir()
        (app / "files").symlink_to(self.prefix)
        shutil.copytree(self.prefix / "share", app / "export/share")

    def test_flatpak(self):
        self.flatpak()
        self.check()

    def test_flatpak_without_optional_build_tools(self):
        runtime = self.work / "platform"
        runtime.mkdir()
        (runtime / "libsecret-1.so.0").touch()
        with patch("build.shutil.which", return_value=None), patch("builtins.print"):
            build.flatpak_keyring(self.prefix, runtime)
        self.assertFalse((self.prefix / "libexec/miftp-keyring").exists())
        self.flatpak()
        self.check()

    def test_require_flatpak_helper_source(self):
        self.flatpak()
        build.copy(self.image, self.prefix / "libexec/miftp-keyring", 0o755)
        with self.assertRaisesRegex(RuntimeError, "keyring helper source"):
            self.check()

    def test_require_flatpak_export(self):
        self.flatpak()
        (self.work / "extracted/export/share/applications" / self.entry.name).unlink()
        with self.assertRaisesRegex(RuntimeError, "desktop"):
            self.check()

    def test_require_flatpak_inventory(self):
        self.flatpak()
        (self.prefix / "share/licenses/miftp/libraries.sha256").write_text("")
        with self.assertRaisesRegex(RuntimeError, "inventory"):
            self.check()

    def test_require_project_license(self):
        (self.prefix / "share/licenses/miftp/LICENSE").unlink()
        with self.assertRaisesRegex(RuntimeError, "LICENSE"):
            self.check()

    def test_require_artwork_credits(self):
        self.flatpak()
        (self.prefix / "bin/assets/sol/README.md").write_text("obsolete")
        with self.assertRaisesRegex(RuntimeError, "README.md"):
            self.check()

    def test_report_numeric_and_named_glibc_requirements(self):
        info = "Name: GLIBC_2.9\nName: GLIBC_2.39\nName: GLIBC_ABI_DT_RELR\n"
        with patch("subprocess.check_output", return_value=info) as readelf, \
                patch("builtins.print") as output:
            verify.report_glibc(self.prefix.parent)
        self.assertIn(self.library, readelf.call_args.args[0])
        self.assertIn(self.prefix / "bin/miftp", readelf.call_args.args[0])
        self.assertIn("GLIBC_2.39", str(output.call_args_list))
        self.assertIn("GLIBC_ABI_DT_RELR", str(output.call_args_list))

    def test_refuse_stale_binary(self):
        self.help = self.help.replace(f"v{build.VERSION}", "v0.0.0")
        with self.assertRaisesRegex(RuntimeError, "version"):
            self.check()

    def test_require_explicit_ftps_option(self):
        self.help = self.help.replace("--ftps", "--ftps-implicit")
        with self.assertRaisesRegex(RuntimeError, "protocol"):
            self.check()

    def test_refuse_partial_bundle(self):
        self.loader += "libssh2.so.1 => /usr/lib/libssh2.so.1 (0x0789)\n"
        with self.assertRaisesRegex(RuntimeError, "libssh2"):
            self.check()

    def test_require_complete_inventory(self):
        self.loader += f"libextra.so.1 => {self.prefix}/lib/libextra.so.1 (0x0789)\n"
        with self.assertRaisesRegex(RuntimeError, "inventory"):
            self.check()


if __name__ == "__main__":
    unittest.main()
