<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# MiFTP on Linux

[Back to MiFTP](../README.md) · [Desktop guide](desktop.md) · [Build and install](#build-and-install) · [Command line](#terminal-and-command-line) · [Tests](#test) · [Benchmarks](#historical-benchmarks-on-linux-nvme-loopback)

## Build and install

If you already have a working copy, open **MiFTP** from your applications menu or run `./miftp` from its folder. [Connect and copy your first file](../README.md#your-first-transfer).

For a ready-to-run preview, [choose the Linux download for your computer](packaging.md#choose-your-download). To build MiFTP from source, follow these steps once per version.

1. In the [MiFTP repository](https://github.com/mihawk-99/MiFTP), select **Code → Download ZIP**. Extract the ZIP into a folder you want to keep. If you already have a Git checkout, use that folder.
2. Install [Blood](https://github.com/anomalyco/blood), a C compiler and the libraries below. MiFTP has been tested on 64-bit Linux with Blood v0.0.23.
3. In your file manager, open the folder containing `package.blood` and choose **Open Terminal Here**. Run the commands under [Build and launch](#build-and-launch).

### Libraries

MiFTP uses SDL3, Cairo, Pango with PangoCairo, GLib with GObject and GIO, Fontconfig, libxml2, XCB, wayland-client, libsystemd, zlib, OpenSSL and libssh2 1.11.1. The C compiler builds the native file picker, drag adapters and optional [AT-SPI announcements](desktop.md#language-and-accessibility). The libssh2 build must export `libssh2_sftp_posix_rename_ex`.

On CachyOS or Arch Linux the packages are `sdl3 cairo pango glib2 fontconfig libxml2 libxcb wayland systemd-libs zlib openssl libssh2`. Install development packages where linker files are packaged separately.

### Build and launch

```bash
blood build --opt 3 -o miftp
bash ./install-desktop.sh
./miftp
```

Keep [assets/sol](../assets/sol) next to the executable. The installer registers the application for your user and writes `MiFTP.desktop` in the project directory. Run it again if you move the build. The launcher and taskbar use the butterfly with white diagonal FTP lettering. Small window icons use the plain butterfly. The optional Arch packages `libsecret`, `libnotify` and `ttf-fira-sans` provide the keyring helper, notifications and preview fonts.

## Terminal and command line

Run `./miftp tui` for the dual-pane terminal commander. Type a name to select, press **F2** for actions and choose a command with the arrows and Enter. **F5** refreshes and **Ctrl+Q** quits. With no display, an interactive terminal opens this interface automatically.

Replace the sample server names, ports and paths with the ones for your account.

Use a remote path starting with `/` to choose a location from the server root. A relative upload or download path starts in the server's login folder. MiFTP resolves it before the workers start. If the server cannot confirm that folder or the path contains a parent step (`..`), supply the full path without parent steps. This also avoids ambiguity for `mkdir` and `rm`.

```bash
# Open the server’s root folder in the terminal
./miftp -H ftp.example.org -P 21 tui /

# Upload a folder with 32 workers and up to 8 Turbo streams per large file
./miftp -H ftp.example.org -P 21 -j 32 -s 8 --verify upload ./my_folder /shared

# Check both the incoming data and the existing file before replacing it
./miftp --ftps -H files.example.org --verify-existing upload ./report.pdf /shared

# Ask for compression when sending text to an FTP or FTPS server that offers it
./miftp --ftps -H files.example.org --compress upload ./records.jsonl /shared

# Resume a download with a shared 20 MiB/s download cap
./miftp -H ftp.example.org -P 21 --resume --download-limit 20480 download /shared/my_folder ./local_dst

# Publish a new folder of small files in one step when supported
./miftp -H ftp.example.org -j 8 --batch-folders upload ./photos /shared

# Use standard FTP or test a writable folder with a 256 MiB round trip
./miftp -H ftp.example.org -P 21 --no-turbo -j 16 --newer upload ./file.bin /shared
./miftp -H ftp.example.org -P 21 -j 16 -s 8 bench /shared 256

# Open the desktop with explicit FTPS or list a directory with SSH key authentication
./miftp --ftps --ca-file /path/to/ca.pem gui /
./miftp --ftps-implicit -H files.example.org -v ls
./miftp --ssh-agent -H files.example.org -u alice ls /
./miftp --sftp -H files.example.org -u alice --identity "$HOME/.ssh/id_ed25519" ls /
```

By default, command-line uploads publish each file as it finishes. Use `--batch-folders` for a new folder with at least 128 files of up to 64 KiB each. On compatible FTP servers, MiFTP uploads into a temporary folder, checks the inventory, then renames the folder into place. Existing folders, filters, verification, speed limits and unsupported servers keep the usual per-file behavior.

If you interrupt a batch, a temporary folder named `miftp-….part-dir` may remain. Check the destination before retrying. The command line starts a fresh batch each time. Use the desktop queue for resumable folder uploads.

Run `./miftp --version` to check your build or `./miftp --help` to see all options. Both work offline. Put `--` before a path that starts with a dash, as in `./miftp -H ftp.example.org ls -- -archive`. MiFTP checks the command and number of paths before connecting.

The `bench` command writes a temporary file in a writable folder on the server. It downloads the file and compares its contents with the generated data. Before cleanup MiFTP checks the remote file again. Servers without XSHA256 require one more download, which uses your download limit and can increase data charges. This check runs outside the reported transfer times. If the file changed or MiFTP cannot confirm it belongs to the test, the command reports its path and leaves it for inspection.

Use `--upload-workers` and `--download-workers` to set separate limits, or `--fixed-workers` to disable adaptive backoff. When you launch the desktop, omitting a direction keeps its saved limit. Passing zero lets that direction use the overall limit for this launch. For example, `./miftp -j 8 --download-workers 0 gui` allows up to eight transfers and leaves your saved upload limit in effect. Site limits and server availability still apply. Tabbing through these settings leaves the saved limits alone. Editing a value saves your new choice. The CLI replaces existing files by default. Use `--newer` to replace only when the source is newer, `--resume` to check and reuse data, or `--skip` to skip equal sizes. Combine `--skip` with `--verify` to require matching contents. `--upload-limit` and `--download-limit` are in KiB/s. Use the desktop password field to keep secrets out of command arguments.

With `--newer`, a source in the same second as the destination or earlier is skipped, even with `--verify`. Use a checksum comparison when same-time edits matter. Missing reliable dates stop replacement. If an upload uses a directory date because `MDTM` is unavailable, MiFTP checks the old file before and after staging. Without `XSHA256`, that can require two downloads of the old file.

Use `--verify` to compare SHA-256 values for transferred files. If the server offers XSHA256, MiFTP also compares the original remote file before and after a verified replacement. Otherwise a verified upload reads the staged file back. A verified download can use a second read of the source. The first complete download pins the expected contents for automatic retries.

The desktop’s **Check originals** setting corresponds to `--verify-existing` for command-line uploads and downloads. It includes `--verify` and checks the original remote contents before replacing a file even without XSHA256. For an ordinary replacement without a server checksum command, a successful strict upload can read the **old destination three times and the new file twice**. The first read records the original contents. MiFTP then compares the new file and the original in two rounds, checking the original last. A new destination needs just one staged readback. Retries and checks before cleaning up a failed upload can add reads. A strict download reads the source before transferring the replacement. Consider the additional time and data charges on metered connections. Another client can still edit a file during the last comparison or between the final check and the server rename.

When `--resume` checks an existing shorter file on FTP or FTPS with `SITE CPFR/CPTO` and `REST STREAM`, MiFTP reads the original before copying and again just before replacement. It also verifies the temporary file and checks the final name after the rename. With no server-side checksum, a successful attempt can download **the original twice and the new file twice**, even if the prefix did not match. MiFTP reports a failed final check and leaves the published file in place. Compare it with your source before retrying.

Use `--no-preserve-time` to skip modification time updates. With FTPS, `-v` shows the verified certificate fingerprint and expiry. SFTP in the terminal requires an existing verified OpenSSH host key. If an SFTP server rejects a large read or replies with unexpectedly short chunks, a file transfer can retry with smaller requests on a new connection. This uses the configured retry budget and includes a full verification read, which adds traffic. Use `--retries 0` to stop after the first attempt.

Host accepts DNS names, IPv4 and bare or bracketed IPv6 addresses. For example, run `./miftp -H ::1 -P 2121 ls /`. IPv6 uses `EPSV` even when the server omits it from its feature list.

For legacy FTP filenames use `--encoding NAME`. Supported names include `UTF-8`, `ISO-8859-1`, `WINDOWS-1252`, `WINDOWS-1251`, `CP437`, `CP850`, `SHIFT_JIS`, `EUC-JP`, `GB18030`, `BIG5`, `EUC-KR` and `CP949`. This setting applies to paths and server replies. It leaves file contents and login credentials untouched.

FTP and both forms of FTPS use passive `EPSV` or `PASV` by default. For a server that requires active connections, switch **Data mode** in Site Manager or use `--active`. MiFTP listens on the control connection’s local interface, advertises `PORT` on IPv4 or `EPRT` on IPv6 and accepts only the server’s IP. Your firewall and router must allow that inbound connection.

FTP uses `MLSD` or `LIST` for directories and `STOR` or `RETR` for file data. On compatible servers Turbo uses `ALLOC` and `PSTOR` for uploads and `PRETR` for downloads. The default transfer buffer is 2 MiB. Use `--no-turbo` to disable ranged transfers.

Use `--transfer-type binary` (the default), `--transfer-type auto` or `--transfer-type ascii` with an FTP or FTPS upload or download. [Auto recognizes common text filenames](desktop.md#transfer-type). ASCII uses one data stream per file and restarts an interrupted file without byte offsets. SFTP always copies bytes unchanged.

## Uploading large folders from the desktop

Drag a folder from the left pane to a destination where its name is free. On compatible FTP servers, MiFTP uploads small files into a temporary sibling folder ending in `.part-dir`. The queue shows **Staged** for files that have arrived. MiFTP checks the complete list of names, sizes, types and modification dates, then gives the folder its final name with one rename. Wait for the folder to appear under **Successful transfers** before using it.

MiFTP chooses this automatically for eligible new folders with at least 128 regular files of up to 64 KiB each. It needs a saved queue, passive FTP, UTF-8, timestamp preservation and a server that reports reliable directory identities and permissions. Small or sparse selections, replacements, moves, filtered transfers, speed-limited uploads, explicit checksum verification, FTPS and SFTP keep their usual transfer paths. Leave verification enabled if you need a byte-for-byte readback of every upload.

For a tree with at least 512 files and eight subfolders, MiFTP can use this method with an average of 12 files per subfolder. Smaller trees with subfolders require an average of 16. Each connection prefers files in a folder it recently checked. The queue keeps the original file order for progress, pause and recovery. On restart, MiFTP can check multiple subfolders at once, within your transfer limits. You can reduce the limit before resuming a saved upload.

Keep other writers out of the temporary folder. FTP cannot lock a name between a check and a write or rename. If the app closes, open it again with the same account and resume the queue. MiFTP checks the saved inventory and compares the contents of previously uploaded files before sending missing ones. If a file is incomplete or has changed, MiFTP leaves it in place. Review the path in the error, move the conflicting file aside if appropriate and retry. A cancelled transfer can leave a temporary folder on the server.

When you reconnect or choose **Retry all**, separate files from different local folders can share FTP connections and directory listings if they have the same destination and compatible settings. You can still select, pause or cancel each file separately. A local file that has turned into a folder is flagged for review.

With dense folder trees the same transfer connections can create sibling folders and check their listings in parallel. MiFTP verifies parent folders before opening their children and checks the directory identities again before publication. A server that allows only one login can still complete the checks. A folder that needs ASCII conversion uses individual file transfers.

## Test

See [the listing compatibility checks](compatibility.md), [desktop transfers compared with FileZilla](benchmarks.md), [large queue measurements](scale.md) and [packaging and signature checks](packaging.md).

Run the local checks from the project folder.

```bash
blood check
blood test
blood lint
```

The integration tests use temporary files and loopback endpoints. For the FTP integration tests, point `FTPSRV_BIN` at a tuned `ftpsrv-posix.elf` build that **binds only to loopback**. These tests use absolute paths on the test host. The restart and secure suites use Python with `pyftpdlib`, `pyOpenSSL` and `asyncssh`, plus the `openssl`, `ssh-keygen`, `ssh-agent` and `ssh-add` commands. The desktop services test also needs `dbus-python`, PyGObject and `notify-send`. To exercise the desktop and accessibility bridge, install Xvfb, xauth, xdotool, `xprop`, `setxkbmap`, Pillow, D-Bus, at-spi2-core, PyGObject and the Atspi 2.0 introspection bindings.

```bash
export FTPSRV_BIN=/path/to/ftpsrv-posix.elf
python3 tests/e2e_test.py --desktop
python3 tests/terminal_test.py --loopback
python3 tests/first_launch_test.py
python3 tests/file_paste_test.py  # python-xlib, Xvfb and xdotool
python3 tests/accessibility_test.py
python3 tests/atspi_test.py
python3 tests/localization_test.py
python3 tests/recovery_test.py
python3 tests/turbo_test.py
python3 tests/restart_test.py
python3 tests/network_test.py --slow-greeting --date-controls --large-admission
# Run each wide test in its own fresh loopback namespace.
python3 tests/network_test.py --wide-dates
python3 tests/network_test.py --wide-upload
python3 tests/folder_upload_test.py
python3 tests/folder_controls_test.py
python3 tests/upload_status_test.py
# Optional crash recovery checks. Use separate disposable loopback networks.
MIFTP_LARGE_TESTS=1 python3 tests/folder_upload_test.py -k large_upload_recovery
MIFTP_MILLION_TESTS=1 python3 tests/folder_upload_test.py -k large_upload_recovery
MIFTP_MILLION_TESTS=1 MIFTP_INTERRUPT_INVENTORY=1 python3 tests/folder_upload_test.py -k large_upload_recovery
# Use a fresh loopback namespace and a private X11 display for each endurance run.
python3 tests/endurance_test.py --cycles 3 --check-reuse
python3 tests/endurance_test.py --ftps --cycles 3 --check-reuse
python3 tests/endurance_test.py --sftp --cycles 3 --check-reuse
python3 tests/endurance_test.py --cycles 10 --interrupt-every 3
python3 tests/endurance_test.py --sftp --cycles 100 --control-ms 30 --interrupt-every 23
python3 tests/endurance_test.py --seconds 21600 --control-ms 19 --interrupt-every 53
python3 tests/endurance_test.py --seconds 74400 --ftps --control-ms 8 --interrupt-every 97
python3 tests/publication_test.py
python3 tests/browsing_test.py
# Include timing and 256 MiB uploads with one, two and four accepted connections.
MIFTP_BROWSE_BENCH=1 python3 tests/browsing_test.py -k distant -k test_timing
python3 tests/proxy_test.py
python3 tests/secure_test.py
python3 tests/sftp_writers_test.py
python3 tests/implicit_test.py
python3 tests/ssh_trust_test.py
python3 tests/sync_test.py --gui
python3 tests/queue_lifecycle_test.py
python3 tests/retry_children_test.py
python3 tests/cut_review_test.py
python3 tests/volume_move_test.py
python3 tests/desktop_services_test.py
python3 tests/scale_test.py --files 5000 --workers 16

# Render the desktop previews with sample data, without a server
mkdir -p build/previews
BLOOD_NO_VERDICT_CACHE=1 MIFTP_TEST_DIR="$PWD/build/previews" blood test
```

The wide download and upload tests reach the 4,096-file handoff between discovery and transfers. The upload tests enforce a login limit of one or four with retries disabled. The single-login download test allows one retry. To repeat the 4,100-file FTPS trust-change test, use `MIFTP_LARGE_TESTS=1 python3 tests/secure_test.py --ftps`. The [desktop benchmarks](scale.md#working-with-a-million-visible-rows) have separate X11 and disk requirements.

Use `MIFTP_LARGE_TESTS=1 python3 tests/restart_test.py` to interrupt uploads and downloads during a scan of 4,200 files and one pending subfolder. It checks nine pages of saved child records, verifies the copies on disk and checks that completed files stay untouched.

The million-file test needs space for both trees and the queue journal. Allow at least 12 GiB of free space and over two million free inodes in the temporary filesystem. Set `MIFTP_INTERRUPT_INVENTORY=1` to drop the control connection during the final directory check after recovery. This variant uses the desktop's normal timeout and retry budget and checks that the upload needs only one rename and no repeated file writes.

The endurance test keeps one desktop open, uploads and downloads generated files, and checks the bytes, modification times and saved queue. A short run with `--cycles` checks the setup before a longer run with `--seconds`. For 2–10 cycles without interruptions, `--check-reuse` also requires a single login across all transfers and checks that the server sees fresh folder reads. FTP and FTPS pause every seventh round trip. With SFTP, the fixture uses a temporary host key and adds the requested round-trip delay. Every hundredth cycle sends a file just over 100 MiB. The optional interruption drops the first download on the chosen interval. The FTPS variant generates a temporary certificate for its loopback server. The test prints progress and Linux process statistics once a minute and the number of saved transfers after a clean exit.

The optional Dolphin tests run inside a private session bus and temporary home. Use `python3 tests/native_drop_test.py` for X11 with Xvfb, xauth and xdotool. Add `--wayland` for a virtual KWin with qdbus6, pkg-config, a C++20 compiler, Qt 6 and KWaylandClient. Add `--folders` to include empty and nested directories, or `--slow` to delay the file data past mouse release. Use `--portable` to exercise the local file path fallback.

For the reverse direction on X11, run `python3 tests/native_drop_test.py --upload` or add `--folders`. The test cancels a drag over MiFTP, then drops the selection from Dolphin into a remote subfolder and verifies the uploaded bytes.

For a separate 100,000-file waiting queue test, run `MIFTP_LARGE_TESTS=1 BLOOD_NO_VERDICT_CACHE=1 blood test --show-output -k 'Waiting batches'`. It times the first save and three subsequent checkpoints, changes one file’s priority and checks the restored queue. Use `-k 'Large queue searches'` to time searches as transfers finish, both inside a folder and in a flat selection.

The scale test uploads and downloads a tree, checks each file byte for byte and verifies the queue history. Add `--flat` for a separate queue row per file. Large runs such as `--files 100000` create hundreds of thousands of temporary files and TCP connections. Allow the system to release those connections before another large run. Loopback rates measure the local test setup only.

## Historical benchmarks on Linux NVMe loopback

The following results are medians of three runs from the original FTP engine benchmarks. They predate the new queue and staged replacements.

The tests compared FTP server builds from `ps5-payload-dev/ftpsrv` and `drakmor/ftpsrv` with a tuned `ftpsrv` fork using coalesced 2 MiB I/O, progressive socket buffers, UFS `sendfile`, a PFS `O_CREAT` lock and Turbo extensions.

### 1 GiB Single File (Real NVMe)

| Server Payload | Client Mode | Upload | Upload `syscw` | Download | Download `syscr` | Server DL CPU |
|---|---|---:|---:|---:|---:|---:|
| Stock `ps5-payload-dev/ftpsrv` | `curl` (1-stream) | 2,326.9 MiB/s | 1,240 | 1,300.1 MiB/s | 1,166 | 200 ms |
| Upstream `drakmor/ftpsrv` | `curl` (1-stream) | 2,334.7 MiB/s | 1,035 | 1,219.5 MiB/s | 1,035 | 220 ms |
| **Tuned `ftpsrv` Fork** | **MiFTP `--no-turbo -j1`** | 2,100.1 MiB/s | **531 (-57%)** | 2,046.9 MiB/s | **530 (-55%)** | **70 ms (-68%)** |
| **Tuned `ftpsrv` Fork** | **MiFTP Turbo `-s8`** | 2,125.1 MiB/s | **588 (-53%)** | **2,606.0 MiB/s (2.0×)** | **572 (-51%)** | **70 ms (-68%)** |

### 400-File Nested Folder Upload (20 dirs × 20 × 32 KiB = 12.5 MiB, Real NVMe)

| Server Payload | Client Mode | Wall Time | File Rate | Throughput | Speedup |
|---|---|---:|---:|---:|---:|
| Stock `ps5-payload-dev/ftpsrv` | Python `ftplib` `-j1` | 0.159 s | 2,521 files/s | 78.8 MiB/s | 1.0× |
| Stock `ps5-payload-dev/ftpsrv` | Python `ftplib` `-j10` (FileZilla cap) | 0.126 s | 3,174 files/s | 99.2 MiB/s | 1.3× |
| Stock `ps5-payload-dev/ftpsrv` | MiFTP `-j10` (Blood) | 0.031 s | 12,937 files/s | 404.3 MiB/s | 5.1× |
| **Tuned `ftpsrv` Fork** | **MiFTP `-j32 + MKDP`** | **0.022 s** | **18,568 files/s** | **580.3 MiB/s** | **7.4×** |

The [FileZilla 3.72.1 source review](filezilla-review.md) explains the queue, recovery, transfer and Site Manager changes, including how to reproduce the tests.
