<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# MiFTP downloads and packaging

## Choose your download

Open [Releases](https://github.com/mihawk-99/MiFTP/releases), choose a preview and download **one file**. Each includes the app, artwork and its runtime libraries. You can keep the file anywhere you have permission to run it.

| Computer | Download |
| --- | --- |
| Windows, 64-bit Intel or AMD | `MiFTP-windows-x86_64.exe` |
| Windows on Arm | `MiFTP-windows-arm64.exe` |
| Mac with Apple silicon, macOS 15 or newer | `MiFTP-macos-arm64` |
| Mac with Intel processor, macOS 15 or newer | `MiFTP-macos-x86_64` |
| Linux, 64-bit Intel or AMD | `MiFTP-linux-x86_64` or `MiFTP-linux-x86_64.AppImage` |
| Linux, 64-bit ARM | `MiFTP-linux-arm64` or `MiFTP-linux-arm64.AppImage` |

On Windows, open the downloaded program. On Linux and macOS, mark it executable first. For example, in a terminal in the download folder, run `chmod +x MiFTP-macos-arm64` and then `./MiFTP-macos-arm64` on an Apple silicon Mac. Previews have no publisher signature or Apple notarization. Your system may block them. Check **SHA256SUMS** to confirm the download matches the release.

The plain Linux executable works without FUSE. The AppImage is an alternative for desktops that support it. Both target recent glibc-based systems. You still need the operating system, a graphical session for the desktop, system fonts and trusted certificates. The portable launcher creates a private temporary folder for the current run and removes it on normal exit. Allow space for the unpacked app and use temporary storage that permits execution. Preferences and queues stay in your user profile.

## Preview builds

[MiFTP prereleases](../.github/workflows/prerelease.yml) runs on branch pushes. Each new commit in the push gets its own [build and test jobs](../.github/workflows/build-preview.yml). Releasing a tag does not start another build. The separate Linux regression suite is manual.

The Linux jobs use the locked Blood toolchain and Debian 13. Windows and Mac builds compile the Blood modules into native objects, then link the system adapters and package the libraries on their respective operating systems. Both Mac executables are built on Apple silicon. The Intel version uses the Apple SDK and [pinned Intel libraries](../packaging/macos-x86_64.lock). It runs under Rosetta during testing. Intel Mac users receive an x86_64 executable.

Each runner copies its finished download into an empty folder, renders the desktop with the bundled artwork and tests a verified FTP upload and download. Linux also exercises the menus on a virtual display. Only the publishing job can write releases. It checks the eight filenames, executable formats and architectures, uploads a draft, verifies the assets and publishes a prerelease tagged `preview-<full commit SHA>`. Rerunning the job can finish a matching draft and leaves an existing published release alone.

To rebuild a failed preview after a packaging fix, use **Actions → MiFTP prereleases → Run workflow** and enter the full source commit SHA. The workflow checks that it belongs to the selected branch and uses that revision’s application, resources, dependency lock and tests with the current packaging tools.

To test the release gates locally, run `python3 packaging/prerelease_test.py`. To test a finished file, install pyftpdlib and run `python3 packaging/portable_test.py /path/to/MiFTP-linux-x86_64`. The test uses loopback and a disposable profile. For builds with the `check-desktop` command it also renders one frame and loads both icons and the backdrop from the standalone file. You can run `./MiFTP-linux-x86_64 check-desktop` without connecting to a server or opening your saved queue.

## Local Linux packages

These commands build and check unsigned x86-64 Linux packages. They leave the desktop, installed applications and Flatpak remotes alone. Run them from a trusted MiFTP checkout. The tools inspect and execute the local binary.

For the standard executable and AppImage in the same build, install the zlib development package and add `--standalone` to the AppImage build command. The AppImage builder also supports ARM64 on a native ARM64 Linux host with the corresponding compiler and `runtime-aarch64` from the pinned release.

## Compile once

Use [Blood 0.0.23](https://github.com/anomalyco/blood/releases/tag/v0.0.23) and the [Linux build dependencies](linux.md#libraries). Packaging also uses Python 3.11 or newer, desktop-file-utils and patchelf.

~~~bash
export BLOOD_CPU=generic BLOOD_NO_VERDICT_CACHE=1
git rev-parse HEAD
blood --version
blood pkg fetch
blood check
git diff --exit-code HEAD -- package.lock
blood --frozen build --opt 3 -o miftp
./miftp --version
sha256sum miftp package.lock
blood --frozen test
MIFTP_LARGE_TESTS=1 blood --frozen test --release --timeout 180
blood --frozen lint
~~~

With the locked dependencies already cached, set `BLOOD_OFFLINE=1` and use `blood pkg fetch --offline`. The initial check creates Blood’s workspace store. The frozen build and tests use the locked dependencies. To package a separately compiled executable, pass `--binary /path/to/miftp` to the build script.

## AppImage

Install Binutils and squashfs-tools 4.6 or newer on the build host. The builder checks the SHA-256 digest of the pinned [AppImage runtime](https://github.com/AppImage/type2-runtime/releases/tag/20251108) before using it.

On [Debian 13](#appimage-builds-on-debian-13), download the runtime below and follow the additional Wayland build instructions before packaging.

~~~bash
mkdir -p build/packaging
curl -fsSL --retry 3 https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64 \
  -o build/packaging/runtime-x86_64
python3 packaging/build.py appimage
python3 packaging/verify.py build/packaging/*.AppImage
~~~

The package includes MiFTP’s shared libraries except the system loader and glibc family. Build on the oldest distribution you plan to support. A build made on a rolling distribution can require a newer glibc than another computer provides. The CachyOS test package required glibc 2.43 and failed with 2.41. Test on every intended distribution. Packaging refuses unresolved dependencies, absolute library references and unexpected host libraries. The build checks startup using extract-and-run, so FUSE is optional for this check.

### AppImage builds on Debian 13

Recent Mesa drivers use Wayland functions that Debian 13’s default client lacks. The AppImage can pass its X11 tests and still fail to open on Wayland. The build and verification steps check for both `wl_fixes_interface` and `wl_display_dispatch_queue_timeout`. A system client with these symbols needs no extra setup.

For Debian 13, install `git meson ninja-build pkg-config libexpat1-dev libffi-dev` on the build host. Prepare the same Wayland 1.24.0 archive used in CI and pass it to the builder. Keep the AppImage runtime downloaded above.

~~~bash
mkdir -p build/packaging
wayland=736d12ac67c20c60dc406dc49bb06be878501f86
repo=build/packaging/wayland.git
git init --bare "$repo"
git -C "$repo" fetch --depth=1 https://gitlab.freedesktop.org/wayland/wayland.git "$wayland"
archive=build/packaging/wayland-1.24.0.tar
git -C "$repo" -c tar.umask=0002 archive --format=tar --prefix=wayland-1.24.0/ "$wayland" > "$archive"
python3 packaging/build.py appimage --wayland-source "$archive"
python3 packaging/verify.py --glibc build/packaging/*.AppImage
~~~

The builder verifies the archive’s SHA-256 digest before extraction and compiles the client in a temporary directory. It bundles the resulting `libwayland-client.so.0` and its license. The system installation, Flatpak runtime and other bundled dependencies stay unchanged.

### Check the packaged desktop on a second computer

Copy the AppImage to another Linux installation with a matching source checkout. Install Binutils for `readelf`, `desktop-file-utils` for `desktop-file-validate`, Xvfb, xauth, xdotool and Python 3.11 or later with Pillow. You can run each check separately.

~~~bash
python3 packaging/verify.py --glibc --desktop /path/to/MiFTP-1.0.0-x86_64.AppImage
~~~

`--glibc` reports the highest numeric glibc symbol version and named glibc requirements across the executable and all bundled libraries. Compare these with the target loader. `--desktop` runs the extracted application on a private display, opens menus with the keyboard, switches to French, selects SFTP and checks that MiFTP saved the language preference.

A Debian 13.8 build required `GLIBC_2.39` and `GLIBC_ABI_DT_RELR`. The AppImage started with the Ubuntu 24.04 loader and glibc 2.39 in an isolated filesystem. A CachyOS build of the same sources required `GLIBC_2.43` and failed on that runtime. Test the desktop and transfers on each supported distribution.

On December 28 two clean builds in separate Debian 13.8 directories produced byte-identical Linux executables and unsigned AppImages. The test AppImage had SHA-256 prefix `018c677d835f` and the same glibc requirements as the Debian build above. It passed the isolated Ubuntu loader check, command-line and desktop smoke tests, and FTPS certificate checks. This covers one host and a compatibility fixture. Native runs on other distributions are still needed.

### FTPS on other distributions

OpenSSL in a Debian-built AppImage looks for the system trust store under `/usr/lib/ssl`. If both compiled locations are absent, MiFTP tries the first available system bundle at `/etc/ssl/cert.pem`, `/etc/ssl/certs/ca-certificates.crt` or `/etc/pki/tls/certs/ca-bundle.crt`. An existing trust location, `SSL_CERT_FILE` or `SSL_CERT_DIR` keeps OpenSSL’s usual lookup rules. An explicit CA file in Site Manager or `--ca-file` takes precedence. A failed certificate check ends the connection.

On Linux with OpenSSL, Bubblewrap and user namespaces, run the following check against the Debian-built image. It mounts disposable trust stores in a private filesystem and checks that MiFTP only sends a username to a trusted loopback server with a matching name.

~~~bash
python3 packaging/ftps_test.py build/packaging/*.AppImage
~~~

## Flatpak

The build requires Flatpak, OSTree, faketime and an existing [KDE Platform](https://docs.flatpak.org/en/latest/available-runtimes.html#kde) 6.11 runtime. The verification command uses a temporary home and expects the runtime to be available system-wide. The scripts never add a remote or download a runtime. Check the runtime first.

~~~bash
flatpak info --system --show-commit org.kde.Platform//6.11
python3 packaging/build.py flatpak
python3 packaging/verify.py build/packaging/*.flatpak
~~~

For **Remember in desktop keyring**, install a C compiler (`cc`), `pkg-config` and the libsecret development files on the build machine. The runtime must include `libsecret-1.so.0`. The builder includes a small helper that uses the desktop Secret portal. It needs no direct access to the host Secret Service. If the build requirements are missing, the builder prints a warning and the package prompts for passwords instead.

To check password storage, install the Python bindings for D-Bus and GObject (`dbus-python` and PyGObject) and run `python3 packaging/portal_test.py build/packaging/*.flatpak`. This check uses a temporary home, a private session bus and a simulated portal. It leaves your desktop keyring alone.

The builder resolves dependencies against the installed runtime, includes missing libraries and checks dynamic linking. The [Flatpak exporter](https://docs.flatpak.org/en/latest/flatpak-command-reference.html) validates the icons in a sandbox. Verification imports the bundle into a temporary OSTree repository and runs MiFTP’s help command in the runtime with networking disabled.

The desktop package requests network access, Wayland, fallback X11, shared IPC, graphics acceleration, Downloads and Documents. Other local folders and SSH credentials may need individual grants. The sandbox uses its own configuration directory. Check the imported settings and confirm that the expected folders are accessible before resuming saved queues. Desktop services such as password storage, notifications and external file managers depend on the runtime and desktop integration.

## Repeat a build

First repeat [the compilation](#compile-once) in a clean directory from the same revision. Compare `package.lock` and the executable byte for byte with `cmp`. Record the compiler, Linux version, CPU target, runtime commit and executable SHA-256. A match applies to that toolchain and host.

For the packaging check, use the same executable, source assets, library versions, runtime, packaging tools and timestamps. The default timestamp is 2026-01-01 UTC. A release process can set `SOURCE_DATE_EPOCH` to a fixed Unix timestamp. Flatpak stamps the bundle separately from its contents, so the builder applies faketime only to the bundle writer. Set `MIFTP_LIBFAKETIME` to an absolute path to libfaketime.so.1 when using an unpacked local library.

On Debian 13 and other hosts missing the required Wayland symbols, prepare the [Wayland source archive](#appimage-builds-on-debian-13) first. Pass `--wayland-source "$archive"` to **both** build commands below using the same archive.

~~~bash
python3 packaging/build.py both
python3 packaging/build.py both --output build/packaging/repeat
for package in build/packaging/*.AppImage build/packaging/*.flatpak
do
  cmp "$package" "build/packaging/repeat/$(basename "$package")" || exit 1
done
~~~

Run the [Linux test matrix](linux.md#test) in a disposable profile with loopback servers. Check each package with `packaging/verify.py`, record the AppImage glibc requirement and test the Flatpak keyring helper if included. Try the desktop on the oldest distribution you intend to support. The glibc requirement depends on the build machine.

This comparison checks packaging reproducibility for fixed inputs. Compiler outputs and operating system updates can differ across build hosts.

## Verify an AppImage update

There is currently **no official signing key or update endpoint**. The updater runs only when invoked manually. Use a trusted copy of `packaging/update.py` or the identical `usr/share/miftp/update.py` in a verified AppImage. Store a separately authenticated release public key in a protected location. Never take the key or the updater from an unverified release directory.

Keep the installed image in a directory you own where other accounts cannot write. With an authenticated public key and a signed release available, check the update first. The example uses a local release directory. An HTTPS directory with a valid certificate also works. Redirects are refused.

~~~bash
python3 packaging/update.py "$HOME/Applications/MiFTP.AppImage" \
  --public-key "$HOME/.config/miftp/release.pub" --source /path/to/release
~~~

To install the verified release, close MiFTP and repeat the command with `--apply`. Only that invocation downloads the image. The updater checks the size, SHA-256 digest and AppImage header, then replaces the file in one [atomic rename](https://docs.python.org/3/library/os.html#os.replace). It leaves your settings and transfer queue alone. A modified or unrecognized build requires a separate trusted installation.

For **Flatpak**, use the operating system’s updater with a verified remote. A standalone local bundle has no configured update service.

### For release maintainers

Keep the signing key offline. Prepare an `update.json` with these fields and sign its exact bytes using [OpenSSH](https://manpages.debian.org/trixie/openssh-client/ssh-keygen.1.en.html). Use an Ed25519 key dedicated to releases.

| Field | Value |
|---|---|
| `app` and `platform` | `io.github.mihawk99.MiFTP` and `linux-x86_64` |
| `version` | Three numeric components such as `1.2.3` |
| `expires` | UTC expiry as an integer number of seconds since the Unix epoch |
| `size` and `sha256` | Exact byte count and lowercase SHA-256 of the new image, up to 512 MiB |
| `upgrades` | JSON object mapping each permitted **older** image’s lowercase SHA-256 to its version string |

~~~bash
ssh-keygen -Y sign -f /path/to/private-release-key -n miftp-appimage-v1 update.json
~~~

The release directory contains `update.json`, `update.json.sig` and `MiFTP-<version>-x86_64.AppImage`. Verify the predecessor hashes and versions against your release history before signing. A signed transition must start at the installed digest and advance the version. Expiration depends on a correct local clock. Key rotation requires independent authentication of the replacement key. Run `python3 tests/update_test.py` to exercise offline and loopback HTTPS updates with throwaway keys.

## Continuous integration and release checks

The manual [Linux regression suite](../.github/workflows/linux.yml) documents the build on Debian 13 with a checksum-pinned compiler. It checks the lockfile, runs debug and release Blood tests and lint, tests the optimized CLI and terminal, exercises desktop recovery and loopback FTP, FTPS and SFTP servers, and checks the installer and packaged desktop. It builds the AppImage twice and compares the files byte for byte. The FileZilla replay runs only when the optional source archive is present. Run the Flatpak checks on a host with the runtime and user namespaces available.

The regression suite publishes nothing. Before a stable release, review the bundled library inventory and license notices, provide corresponding sources where required, check desktop interactions and real transfers on clean target systems, sign the release and verify the published checksums. Rebuild bundles when included libraries receive security fixes.

## Windows and macOS readiness

Windows and macOS are preview targets. Windows builds use UCRT64 for x86_64 and CLANGARM64 for Arm. The Mac jobs use the Apple SDK and run the Intel executable under Rosetta. For a local compiler check after the initial Blood check, run `python3 packaging/check_targets.py` with Clang installed. It checks socket, file, libssh2 and OpenSSL declarations in the generated LLVM modules for Windows x86_64 and macOS arm64. The release workflow repeats these checks for all four targets with `packaging/cross_object.py`. The compiler checks confirm that Blood includes the portable C sources for certificates, filenames, SSH host keys and file dialogs. They stop before compiling C or linking.

With no arguments, both targets try to open the native SDL desktop without requiring a Linux display variable. The target check requires the SDL window, event loop and file dialog calls. The check rejects references to Linux’s AT-SPI bridge and outgoing X11, Wayland and KDE drag adapters. Neither target has a native accessibility or outgoing drag adapter yet.

The Windows desktop expects local drive paths in `USERPROFILE` for the initial folder and `.ssh/known_hosts`, and in `LOCALAPPDATA` for the `miftp` settings directory. It reports a startup error if either location is unavailable. Saved local folders and key paths accept drive-qualified paths with either slash direction. Drive-relative, UNC and device paths are unsupported. Remote folders retain their POSIX syntax. Run `blood --frozen test -k "Windows profile paths" -k "Windows saved sites"` to exercise these rules with a simulated environment.

The folder tree starts at the current drive root. Use the local path field to change drives with synchronized browsing off. Run `blood --frozen test -k "Windows navigation" -k "Windows folder trees" -k "Windows synchronized"` to check path selection with a simulated target.

For CLI uploads and downloads, local operands may use either slash direction. The client validates each parent from the drive root or current directory. It rejects Windows device names, alternate data streams and ambiguous drive-relative paths. Run `blood --frozen test -k "Windows CLI transfer" -k "Windows transfer walks"` to exercise those checks.

Run `blood --frozen test -k "Windows queue recovery"` to check drive-root transfers, folder inventories and saved synchronization plans with a simulated target. Local queue paths use forward slashes and a drive letter such as `C:/Data/file.txt`. The reader rejects ambiguous relative paths, device names and case-colliding inventory entries. Real transfers, recovery after interruption and filesystem-specific naming rules still need validation on Windows.

The target check also inspects the SFTP records passed to libssh2. On 64-bit Windows, C `long` is 32 bits and `LIBSSH2_SFTP_ATTRIBUTES` occupies 40 bytes. On 64-bit Linux and macOS the record occupies 56 bytes. File sizes, seek offsets and all eleven `LIBSSH2_SFTP_STATVFS` fields stay 64 bits on each target. Run `blood --frozen test -k "Windows SFTP"` to test the attribute conversions on Linux.

Run `python3 tests/platform_test.py` to exercise the native file and socket functions locally. On Linux, `python3 tests/platform_test.py --wine` also builds the Windows probe using MinGW-w64 and runs it in a temporary prefix. It requires `x86_64-w64-mingw32-gcc`, Wine, wineserver, Bubblewrap and unprivileged user namespaces. The probe has a private home and no external network. On Windows it also checks Unicode `known_hosts` filenames, binary reads and rejection of locked, oversized and non-file inputs. It checks Unicode names, exclusive rename, volume space, permission support and socket timeouts.

For a separate Windows Blood runtime check, run `python3 tests/platform_test.py --wine-paths`. This also needs Blood 0.0.23, Clang and LLD. It builds a small program with MiFTP’s [local path functions](../src/local_paths.blood) and no desktop libraries. Clang compiles Blood’s Windows LLVM modules for MinGW and LLD links the executable. In a disposable Wine profile it checks profile lookup, Unicode paths, atomic settings replacement, directory listing, bounded reads and lock contention. This checks the standalone program only.

| Target | Release checks | Remaining work |
|---|---|---|
| Windows x86_64 and ARM64 | Native Windows builds, PE architecture checks, desktop rendering and Unicode FTP transfers. Extra x86_64 checks cover FTPS, SFTP, Quickconnect and local file operations under Wine. | Interactive desktop tests, ACLs, shell integration and publisher signing |
| macOS Apple silicon and Intel | Mach-O architecture, ad hoc signing, desktop rendering and Unicode FTP transfers | Interactive desktop testing, dedicated Intel hardware, Finder integration, Developer ID signing and notarization |

The Windows adapter reports unsupported POSIX permission changes. Both ports still need native validation of the desktop libraries and file dialogs, plus secure storage, notifications and drag integration. Check replacement safety, file permissions, case sensitivity, Unicode filenames, symlinks and interrupted queues on each system. Run the secure transfer suite against loopback servers and check certificate and host key rejection before distributing a port.

### Windows cross-build for local tests

On Linux, use Blood 0.0.23 with the locked dependencies cached, Clang, LLD and a UCRT-based MinGW-w64 cross compiler and binutils named `x86_64-w64-mingw32-*`, including `windres`. Supply a trusted, signature-verified MSYS2 UCRT64 prefix containing SDL3, Cairo, Pango, GLib, Fontconfig, OpenSSL, libssh2 with `libssh2_sftp_posix_rename_ex`, libxml2, libiconv and their runtime dependencies. The prefix must contain `include/`, `lib/*.dll.a` and `bin/*.dll`. The builder does not fetch or authenticate these packages.

```sh
blood check
python3 packaging/build_windows.py --prefix /path/to/ucrt64 --output build/windows-x86_64
python3 tests/windows_client_test.py build/windows-x86_64
```

Choose a new output directory. The builder checks the Blood ABI, compiles its Windows LLVM modules and C adapters, then links with LLD. A wide-character entry point converts command-line arguments to UTF-8 before handing them to Blood. The executable embeds the original 256px `assets/sol/miftp.png` as the Windows shell icon and reads its file and product versions from `package.blood`. The Windows desktop requests that icon for the taskbar and keeps the small SDL butterfly for the title bar. The directory includes `miftp.exe`, the Sol assets and the DLLs found by following import tables. A missing import fails the build. Dynamically loaded plugins, CA bundles and optional system services need separate testing.

To inspect the icon bytes and both version fields without executing the client, install the optional Python `pefile` module and run `python3 tests/windows_resources_test.py build/windows-x86_64/miftp.exe`.

The optional runtime test requires Wine, Bubblewrap with user namespaces, Xvfb, xdotool, Fontconfig, fonts and Python with pyftpdlib. Use `--tools /path/to/prefix` for a separate Xvfb and xdotool installation with `bin/` and `lib/`. The test uses a disposable prefix, a private display with software rendering and an isolated loopback FTP server. It checks help and version output, verifies binary round trips using Unicode filenames and both Windows separators, then opens the desktop from outside the application directory to check artwork discovery. The keyboard test opens a Unicode folder, connects with Quickconnect, cycles through matching names and extends selections with Shift+Down. It checks the exact filenames and bytes after downloading, uploading, copying two files locally and moving a third into a folder.

Add `--secure` to the Wine test to include explicit FTPS and SFTP. This requires OpenSSL, `ssh-keygen`, AsyncSSH and pyOpenSSL. The fixture generates disposable keys and a self-signed loopback certificate. It checks that missing and changed SSH host keys, an untrusted certificate and a hostname mismatch stop login. It exercises password and private key authentication, then verifies nested Unicode folders and same-size file replacement in both directions.

On Windows, MiFTP opens SSH private keys and `known_hosts` using Unicode paths. Both files must be regular files of at most 16 MiB, with no final reparse point. After checking the host key, MiFTP passes the selected private key to libssh2 in memory and clears its temporary buffer when authentication ends.

This is an unsigned local test build. Before distributing it, verify the runtime dependency licenses and source obligations, test on native Windows and check the encrypted protocols and trust stores there.
