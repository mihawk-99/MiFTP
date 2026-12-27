<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# Local Linux packages

These commands build and check unsigned x86-64 Linux packages. They leave the desktop, installed applications and Flatpak remotes alone. Run them from a trusted MiFTP checkout. The tools inspect and execute the local binary.

## Compile once

Use [Blood 0.0.23](https://github.com/anomalyco/blood/releases/tag/v0.0.23) and the [Linux build dependencies](linux.md#libraries). Packaging also uses Python 3.11 or newer, desktop-file-utils and patchelf.

~~~bash
export BLOOD_CPU=generic
blood pkg fetch
blood check
git diff --exit-code -- package.lock
blood --frozen build --opt 3 -o miftp
blood --frozen test
~~~

The initial check creates Blood’s workspace store. The frozen build and tests use the locked dependencies. To package a separately compiled executable, pass `--binary /path/to/miftp` to the build script.

## AppImage

Install squashfs-tools 4.6 or newer on the build host. The builder checks the SHA-256 digest of the pinned [AppImage runtime](https://github.com/AppImage/type2-runtime/releases/tag/20251108) before using it.

~~~bash
mkdir -p build/packaging
curl -fsSL --retry 3 https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64 \
  -o build/packaging/runtime-x86_64
python3 packaging/build.py appimage
python3 packaging/verify.py build/packaging/*.AppImage
~~~

The package includes MiFTP’s shared libraries except the system loader and glibc family. Build on the oldest distribution you plan to support. A build made on a rolling distribution can require a newer glibc than another computer provides. Test on every intended distribution. The build checks startup using extract-and-run, so FUSE is optional for this check.

## Flatpak

The build requires Flatpak, OSTree, faketime and an existing [KDE Platform](https://docs.flatpak.org/en/latest/available-runtimes.html#kde) 6.11 runtime. The verification command uses a temporary home and expects the runtime to be available system-wide. The scripts never add a remote or download a runtime. Check the runtime first.

~~~bash
flatpak info org.kde.Platform//6.11
python3 packaging/build.py flatpak
python3 packaging/verify.py build/packaging/*.flatpak
~~~

The builder resolves dependencies against the installed runtime, includes missing libraries and checks dynamic linking. The [Flatpak exporter](https://docs.flatpak.org/en/latest/flatpak-command-reference.html) validates the icons in a sandbox. Verification imports the bundle into a temporary OSTree repository and runs MiFTP’s help command in the runtime with networking disabled.

The desktop package requests network access, Wayland, fallback X11, shared IPC, graphics acceleration, Downloads and Documents. Other local folders and SSH credentials may need individual grants. The sandbox uses its own configuration directory. Check the imported settings and confirm that the expected folders are accessible before resuming saved queues. Desktop services such as password storage, notifications and external file managers depend on the runtime and desktop integration.

## Repeat a build

Use the same executable, source assets, library versions, runtime, packaging tools and timestamps. The default timestamp is 2026-01-01 UTC. A release process can set `SOURCE_DATE_EPOCH` to a fixed Unix timestamp. Flatpak stamps the bundle separately from its contents, so the builder applies faketime only to the bundle writer. Set `MIFTP_LIBFAKETIME` to an absolute path to libfaketime.so.1 when using an unpacked local library.

~~~bash
python3 packaging/build.py both
python3 packaging/build.py both --output build/packaging/repeat
for package in build/packaging/*.AppImage build/packaging/*.flatpak
do
  cmp "$package" "build/packaging/repeat/$(basename "$package")" || exit 1
done
~~~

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

The [Linux workflow](../.github/workflows/linux.yml) builds on Debian 13 with a checksum-pinned compiler. It checks the lockfile, runs Blood tests and lint, exercises the installer, desktop recovery and loopback FTP, FTPS and SFTP servers, and checks the AppImage. The FileZilla replay runs only when the optional source archive is present. Run the Flatpak checks on a host with the runtime and user namespaces available.

The workflow publishes nothing. Before distribution, review the bundled library inventory and license notices, provide corresponding sources where required, check desktop interactions and real transfers on clean target systems, sign the release and verify the published checksums. Rebuild bundles when included libraries receive security fixes.

## Windows and macOS readiness

After the initial Blood check, run `python3 packaging/check_targets.py` with Clang installed. It compiles every generated LLVM module for both target triples and checks the resulting object headers. Linking the native adapters, installing and running on those systems remain unverified. Linux is the only supported desktop target.

| Target | Verified on the Linux build host | Remaining work |
|---|---|---|
| Windows x86-64 | Blood code generation and AMD64 COFF objects | Windows SDK and MSVC libraries, native file replacement and volume checks, Winsock handles, platform paths, shell integration, signing and installer |
| macOS Apple silicon | Blood code generation and arm64 Mach-O objects | Apple SDK and linker, native file replacement and volume checks, socket settings, Finder integration, app bundle, signing and notarization |

The package currently declares a Linux link configuration. Both ports need the native libraries, SDL file dialogs, secure storage, notifications and drag adapters for the target desktop. Check replacement safety, file permissions, case sensitivity, Unicode filenames, symlinks and interrupted queues on each system. Run the secure transfer suite against loopback servers and check certificate and host key rejection before distributing a port.
