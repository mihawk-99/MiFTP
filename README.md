<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# MiFTP

**MiFTP** is a desktop FTP client written in [Blood](https://github.com/anomalyco/blood). Its graphical interface, terminal commander, and command line share the same multi-stream transfer engine for standard FTP servers and the tuned PS5 `ftpsrv` payload.

![MiFTP Sol desktop with sample local and remote folders and blue butterflies](docs/sol.png)

## Sol desktop

Run `./miftp` on Linux. Enter a host in the Quickconnect bar and click **Quickconnect**. The defaults are anonymous FTP on port `2121` and the PS5 folder `/data`. Use `/` for the server root. To connect on startup, run `./miftp -H 192.168.1.100 -P 2121 gui /data`.

MiFTP remembers the host, port, username and starting directory after a successful connection. The next launch fills the bar and waits for you to click **Quickconnect**. Anonymous FTP needs no stored password. For other passwords MiFTP uses the desktop Secret Service through `/usr/bin/secret-tool` when available. If the keyring is unavailable, enter the password again. The desktop stores connection details in `quickconnect.json` and preferences in `desktop.json` under `$XDG_CONFIG_HOME/miftp` or `~/.config/miftp`. Both files exclude passwords.

The FileZilla-style layout places the message log above the two directory trees and file lists, with the transfer queue below. Drag the dividers and column edges to adjust them. Click **Last modified** on either side to sort. Local timestamps and remote MLSD dates use the desktop time zone. **View** controls the panels, [Classic light](docs/classic.png) and **Reduce motion**. The blue butterflies stay in the message log.

### Transfer settings

Open **Transfer → Transfer settings…** or click the sliders on the toolbar.

- **Maximum simultaneous transfers** accepts 1–128 files, with a default of 16. The limit covers uploads and downloads together, including separate drops and files inside folders. Increasing it can start waiting files immediately. Decreasing it lets active files finish. Standard FTP workers reuse their connections.
- **Turbo FTP** splits large files on compatible servers. **Maximum streams per Turbo file** sets an upper limit of 1–32. MiFTP gives files priority and uses spare capacity for additional streams.
- **Find optimized settings** adjusts those three fields. When connected and idle, MiFTP tries 1, 2, 4, 8 and 16 parallel connections. It chooses the smallest count within 10% of the best successful rate. The read-only test samples up to 15.5 MiB from one file in the current remote folder, using ranged reads or resume for large files. It writes no files. If no suitable file is available, it times FTP responses. Offline, it uses a local CPU estimate. **Stop test** or Esc cancels without applying changes.
- **Verify SHA-256** checks file contents on servers that support `XSHA256`. The optimizer leaves this setting alone. MiFTP saves transfer preferences when the window closes.

[View the Transfer settings dialog](docs/settings.png)

### Selecting and moving files

With a file list focused, press any letter to select the first name starting with that letter in the current sort order. Repeat the letter to cycle through matches, wrapping at the end. Type several letters quickly to narrow the match. Typing selects an item without opening or transferring it. Use **Ctrl+F** to find text anywhere in a name.

Drag selected items onto **`..`** in the same pane to move them up one folder. You can also drop on another folder in that list or its directory tree. Local moves work offline within one filesystem. Remote moves use the FTP server's rename commands (`RNFR` and `RNTO`). MiFTP checks for existing names before moving a group and blocks moves that conflict with active or queued transfers.

### Deleting files and changing permissions

Right-click a selection in either list and choose **Delete…**, or press **Delete**. Check the path and confirm to permanently remove the selected items. Deleting a folder includes its contents. Press **Esc** to cancel the prompt.

Choose **Change permissions…** for a selection or **Edit → Current folder permissions…** for the open folder. Use the owner, group and others checkboxes or enter an octal mode such as `755`. By default, only the selection or current folder changes. Check **Recurse into subdirectories** and choose **Files and folders**, **Files only** or **Folders only**. To set folders to `755` and files to `644`, apply each scope separately.

Remote permission changes require `SITE CHMOD` support. MiFTP skips symbolic links when changing permissions and removes the link itself when deleting one. It blocks changes to items in active or queued transfers and protects the local filesystem root. Cancelling during a batch leaves completed changes in place.

### Transferring files

Drag to the opposite pane to copy files or folders. You can also drop local files from your desktop onto the remote pane, choose **Upload** or **Download** from the context menu, or use **Transfer**. Each selected item has its own progress and speed. A folder row combines its contents. The status bar shows overall progress. **Transfer → Process queue** pauses or resumes new starts.

For uploads and downloads, MiFTP asks before replacing existing items. The `--skip` and `--resume` flags select size-based conflict policies. Cancelling an active transfer can leave partial files.

| Action | Desktop control |
|---|---|
| Select individual items or a range | Ctrl+click or Shift+click |
| Select all or copy paths | Ctrl+A or Ctrl+C |
| Switch panes or step through fields | Tab or Shift+Tab |
| Navigate the file list | ↑ / ↓, Page Up / Page Down, Home / End |
| Select the first match or cycle through matches | Type a prefix or repeat a letter |
| Open a folder or transfer a file | Double-click or Enter |
| Go up a folder or edit the path | Backspace or Ctrl+L |
| Create a directory or rename an item | Ctrl+Shift+N or F2 |
| Confirm permanent deletion of selected items | Delete, then confirm |
| Change permissions | Right-click a selection or use Edit |
| Find a file or toggle local hidden files | Ctrl+F or Ctrl+H |
| New connection or disconnect | Ctrl+N or Ctrl+D |
| Refresh both panes | F5 |
| Show keyboard help | F1 |
| Cancel an edit, prompt or active transfer | Esc |
| Quit | Ctrl+Q |

Use `./miftp tui` for the terminal commander. Typing selects matching names here too. Press **F2** for the actions menu, use the arrows and Enter to choose a transfer or change settings, and press Esc to close the menu. F5 refreshes and Ctrl+Q quits. Without a display, `./miftp` in an interactive terminal opens the commander automatically.

## Transfer engine

- The same Blood workers serve the desktop, terminal and command line. Use `-j` for simultaneous files and `-s` for Turbo streams per file.
- Standard FTP supports `EPSV`/`PASV`, `STOR`/`RETR`, `MLSD`/`LIST` and `REST`. Use `--no-turbo` to force this mode.
- Turbo uses `ALLOC` and `PSTOR` for uploads and `PRETR` for downloads. Files of at least 8 MiB are eligible by default. Streams share a file descriptor, with disjoint ranges and reusable 2 MiB I/O buffers.
- `FtpClient` is a Blood linear type. Structured tasks close their FTP connections on exit.

## Building & Testing

The desktop build targets 64-bit Linux and was tested with [Blood](https://github.com/anomalyco/blood) v0.0.23. It links SDL3, Cairo, Pango with PangoCairo, GLib/GObject, and Fontconfig. On CachyOS or Arch Linux the packages are `sdl3 cairo pango glib2 fontconfig`. Install development packages on distributions that package the linker files separately.

```bash
blood check
blood test
blood lint
blood build --opt 3 -o miftp
./miftp
```

Keep [assets/sol](assets/sol) next to the executable. Run `./install-desktop.sh` to register this build in your application menu and create `MiFTP.desktop` in the project directory. Run it again if you move the build. The launcher and taskbar use the butterfly with white FTP lettering. Small window icons use the plain blue butterfly. On Arch, `libsecret` provides the optional keyring helper and `ttf-fira-sans` provides the preview fonts. All three interfaces use the same binary and shared libraries.

Run the end-to-end integration suite with a local test build of `ftpsrv-posix.elf` bound to loopback. Add `--desktop` to drive the SDL window headlessly and verify transfers, moves, deletion and recursive permissions on temporary files. The optional preview command renders sample data without connecting to a server.

```bash
FTPSRV_BIN=/path/to/ftpsrv-posix.elf python3 tests/e2e_test.py --desktop
mkdir -p build/previews
BLOOD_NO_VERDICT_CACHE=1 MIFTP_TEST_DIR="$PWD/build/previews" blood test -k "Sol loads"
```

## Quick Usage

```bash
# Launch interactive dual-pane TUI commander
./miftp -H 192.168.1.100 -P 2121 tui /data

# Upload a large file or nested folder with 32 workers + 8 Turbo streams + SHA-256 verify
./miftp -H 192.168.1.100 -P 2121 -j 32 -s 8 --verify upload ./my_folder /data

# Download a remote folder or file
./miftp -H 192.168.1.100 -P 2121 -j 32 -s 8 download /data/my_folder ./local_dst

# Built-in upload + download + bit-exact SHA-256 benchmark (default 64 MiB)
./miftp -H 192.168.1.100 -P 2121 -j 16 -s 8 bench /data 256

# Standard RFC 959 mode against stock FTP servers
./miftp -H 192.168.1.100 -P 2121 --no-turbo -j 16 --resume upload ./file.bin /data
```

## Measured Benchmarks (Linux NVMe Loopback, Median of 3 Runs)

Comparing traditional PS5 FTP server builds (`ps5-payload-dev/ftpsrv`, upstream `drakmor/ftpsrv`) vs our tuned `ftpsrv` fork (`2 MiB` coalesced I/O, pre-`listen()` progressive socket buffers, UFS-safe `sendfile`, PFS-only `O_CREAT` lock, Turbo `ALLOC`/`PSTOR`/`PRETR`/`MKDP`/`XSHA256`):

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

## License

Copyright © 2026 Mihawk (<https://github.com/mihawk-99>).
Licensed under the **GNU General Public License v3.0 only (`GPL-3.0-only`)**. See [LICENSE](LICENSE).
See [Sol artwork and font credits](assets/sol/README.md) for asset sources.
