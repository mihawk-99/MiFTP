<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# MiFTP

**MiFTP** is a Linux desktop client for FTP, explicit FTPS and SFTP, written in [Blood](https://github.com/anomalyco/blood). The Sol desktop, terminal commander and command line share a parallel transfer engine. Compatible PS5 `ftpsrv` servers also support Turbo transfers.

![MiFTP with local and remote directory trees, sortable file lists and the blue butterflies in the message log](docs/sol.png)

The [FileZilla 3.72.1 source review](docs/filezilla-review.md) explains the queue, recovery, transfer and Site Manager changes, including how to reproduce the tests.

## Connect

Run `./miftp`, enter a host and click **Quickconnect**. For a PS5 running `ftpsrv`, start with anonymous FTP on port `2121` and the folder `/data`. Use `/` for the server root.

MiFTP remembers the last successful connection. The next launch fills in the protocol, host, port, username and starting folder and waits for **Quickconnect**. To connect on launch, use `./miftp -H 192.168.1.100 -P 2121 gui /data`.

Open [Site Manager](docs/manager.png) with **Ctrl+S** to create, duplicate, edit or remove profiles. Each site can have its own local and remote folders, authentication settings and simultaneous transfer limit. A limit of `0` inherits the global setting. Use **Ctrl+T** for a [second connection tab](docs/tabs.png). Each tab keeps its own folders, selection and log. All tabs share the transfer queue.

| Protocol | Default port | What to configure |
|---|---:|---|
| FTP | 2121 | Plain FTP for compatible servers on a trusted network. Use port 21 for a server listening there. |
| FTPS | 21 | Explicit TLS for the control and data connections. Use the system trust store or supply a CA bundle. The certificate must match the hostname or IP address. |
| SFTP | 22 | Supply a username and choose a password, a private key or [Use SSH agent](docs/agent.png). Agent mode uses keys loaded via `SSH_AUTH_SOCK` after host verification. For an encrypted key, enter its passphrase in the password field. The host key must match a verified OpenSSH `known_hosts` entry. |

Use absolute paths for custom trust and key files. SFTP defaults to `~/.ssh/known_hosts`. Nonstandard ports use an entry for `[host]:port`. Unknown or changed keys and invalid TLS certificates stop the connection. MiFTP never retries an encrypted connection over plain FTP.

In Site Manager, [Import](docs/import-sites.png) reads MiFTP JSON, FileZilla’s `sitemanager.xml`, or an exported FileZilla XML file. Browse, paste a path or drop the file in the dialog. Review the preview before importing. MiFTP keeps your profiles, skips exact duplicates and numbers name conflicts. FileZilla folder groups are folded into names. Plain FTP, explicit FTPS and SFTP sites with Unix remote paths are supported. Optional TLS becomes required FTPS. Implicit FTPS and unsupported entries are counted as skipped. Check key paths, proxy and trust settings before connecting.

[Export](docs/export-sites.png) writes one selected saved site or all saved sites to a new file. Choose MiFTP JSON to retain route, agent and certificate settings, or FileZilla XML to exchange common fields. Neither format includes passwords or grants keyring access. Existing files are never replaced.

Under [Proxy settings](docs/proxy.png) in Site Manager, choose Direct, SOCKS5 or HTTP CONNECT. The proxy resolves server names and carries FTP control and data, explicit FTPS or SFTP. Proxied FTP uses passive mode. If a proxy fails, the connection stops. Use a trusted network to reach the proxy since the proxy login itself is unencrypted. The CLI accepts `--proxy socks5://host:1080` or `--proxy http://host:8080`, plus `--proxy-user USER` and the `MIFTP_PROXY_PASSWORD` environment variable for authentication.

**Remember in desktop keyring** covers the server and proxy logins separately. It uses the Secret Service through `/usr/bin/secret-tool`. If the keyring is unavailable, enter the password again. Anonymous FTP and SSH keys without a passphrase work without a keyring. MiFTP keeps passwords and key passphrases out of the settings and queue files.

## Work with files

The FileZilla-style layout puts the message log above the local and remote file browsers and the queue below. Drag splitters or column edges to resize them. Click **Last modified** in either list to sort by date. Local timestamps and remote MLSD dates use the desktop time zone. Downloads preserve the modification time when the server provides a reliable UTC timestamp through MLSD, MDTM or SFTP. The blue butterflies stay in the log. **View** offers panel toggles, [Classic light](docs/classic.png) and **Reduce motion**.

| Action | Desktop controls |
|---|---|
| Select an item, toggle individual items or extend a range | Click, Ctrl+click, Shift+click |
| Select by name | Type a prefix. Repeat a letter to cycle through matches. |
| Navigate the list | Arrows, Page Up, Page Down, Home, End |
| Select all or copy the selected paths | Ctrl+A, Ctrl+Shift+C |
| Cut, copy or paste files | Ctrl+X, Ctrl+C, Ctrl+V |
| Open a folder or transfer a file | Double-click or Enter |
| Go up one folder, edit a path or switch panes | Backspace, Ctrl+L, Tab |
| Create a folder or rename an item | Ctrl+Shift+N, F2 |
| Trash local items or permanently delete | Delete, Shift+Delete |
| View or edit a file | Ctrl+E |
| Find files or toggle hidden files | Ctrl+F, Ctrl+H |
| Open Site Manager or synchronize folders | Ctrl+S, Ctrl+Shift+S |
| New connection or disconnect | Ctrl+N, Ctrl+D |
| Open or close a connection tab | Ctrl+T, Ctrl+W |
| Switch connection tabs | Ctrl+Tab, Ctrl+Shift+Tab |
| Refresh, show help, cancel or quit | F5, F1, Esc, Ctrl+Q |

With a file list focused, pressing **D** selects the first name starting with D in the current sort order. Press D again for the next match. The selection wraps around. Typing alone never starts a transfer.

### Move, copy and delete

- Drag onto **`..`** in the same pane to move items up one level. Drop onto another folder in that pane or in its directory tree to move them there. Across local filesystems MiFTP stages a copy, verifies file data with SHA-256 and checks both trees before removing originals. It preserves ordinary permission bits, modification times, hidden files, symbolic links and hard links within the tree. An existing destination, unsupported file type or nested mount stops the move. Remote moves require server support for renaming.
- Drag to the opposite pane to upload or download. You can also drop local files from the desktop onto the remote pane. Right-click for transfer, rename, permission and delete actions.
- On KDE, drag a remote selection into a local Dolphin folder on Wayland or X11. KDE sends the destination back to MiFTP, which downloads directly into that folder. The normal queue, conflict prompts, filters, verification and disk-space checks apply. Remote originals stay in place.
- For other applications or a desktop that accepts local file drops, right-click the selection and choose **Prepare desktop copy**. Wait for **Desktop copy ready**, then drag the same selection within ten minutes. Choose **Copy Here** if asked. Outside KDE, MiFTP uses this approach automatically. If the receiver times out, drag again once the download finishes. Only the completed local paths are shared. Allow space for the temporary copy plus the final copy. MiFTP removes finished batches in `$XDG_CACHE_HOME/miftp/drops` or `~/.cache/miftp/drops` on launch after 24 hours.
- Pasting a copy in the same folder gives it a numbered name. Cutting across panes first transfers and verifies the files. MiFTP requests separate confirmation before removing the originals. Failed, skipped or interrupted copies leave the sources in place. Skipped links count as skips. After confirmation MiFTP checks the folder contents and hashes both copies again. A changed file or a new source entry stops removal.
- Local **Delete** uses the desktop Trash. **Shift+Delete** requests permanent deletion. Remote deletion is always permanent. Check the path before confirming. Deleting a folder includes its contents.

### Permissions

Right-click a selection and choose [Change permissions](docs/permissions.png), or choose **Edit → Current folder permissions**. Use the checkboxes or type an octal mode such as `755`. Enable **Recurse into subdirectories** to include children. Apply **Folders only** with `755` and **Files only** with `644` to give the two groups different modes.

FTP and FTPS require server support for `SITE CHMOD`. SFTP uses file attributes. MiFTP skips symbolic links for permission changes and deletes the link itself when removing a link. Cancelling a batch keeps changes already applied.

### Find, compare and edit

- [Find files](docs/search.png) searches the local or remote folder. Enter part of a name, or use `*` for any text and `?` for one character. Filter by type and size in KiB. Toggle subfolders and hidden items independently. Choose a result to reveal it in its parent folder.
- [Synchronize folders](docs/synchronize.png) compares the current trees by relative path, size and modification date. Enable SHA-256 to compare contents. Review the suggestions, click rows to change direction or skip, then choose **Queue selected**. A selected folder creates the directory. Its children have independent choices. MiFTP rechecks the plan before copying and never schedules deletions through sync.
- **View/Edit** uses the system text editor. Local files open directly. Remote files get private working copies. In **Edit → [Files being edited](docs/edited.png)**, reopen the copy, upload manually or enable automatic uploads on save. MiFTP checks for remote changes before replacing the original. A conflict keeps the local copy. Automatic uploads turn off on restart. **Stop watching** keeps the working copy.

## Transfer settings

Open **Transfer → [Transfer settings](docs/settings.png)** or use the sliders on the toolbar.

| Setting | Behavior |
|---|---|
| Maximum simultaneous transfers | Type a number from 1 to 128. The default is 16. Uploads, downloads, separate drops and files inside folders share this limit. Raising it can start waiting files. Lowering it lets active files finish. |
| [Connection](docs/connection.png) | Set the connection and inactivity timeout (1–600 seconds), retries after the first attempt (0–20) and a separate wait when passive FTP ports are busy (0–600 seconds). Defaults are 30, 2 and 135. The CLI options are `--timeout`, `--retries` and `--port-wait`. |
| Adaptive concurrency | Enabled by default. Temporarily reduces starts for the affected server and direction after connection failures. Successful transfers gradually restore capacity. |
| Upload and download workers | The [Concurrency tab](docs/concurrency.png) sets separate caps across all sites and for the connected account. Zero inherits the overall limit. The lowest applicable limit wins. |
| Turbo FTP | Compatible servers can split a large file across multiple streams. The default threshold is 8 MiB. Set 1–32 streams per Turbo file. Multiple files have priority over extra streams. |
| Verify SHA-256 | Check file contents before publishing. Uses `XSHA256` when supported. Otherwise MiFTP reads the remote file back, which adds download traffic. |
| Upload and Download | Shared rate limits in KiB/s. Set either to `0` for unlimited throughput in that direction. |
| Desktop notifications | Opt in to notifications when the queue finishes. Requires `notify-send`. |

### Disk space

MiFTP checks local storage and queries FTP `AVBL` or `XQUOTA` and SFTP filesystem statistics where supported. It checks the known selection before transferring, then checks each new folder listing as the scan progresses. Unfiltered folder downloads can also use the server’s `DSIZ` total. Large resumes account for a saved partial file. MiFTP stages replacements alongside the original, so both copies must fit until publication. If a server reports no space information, the transfer proceeds. Other applications and concurrent batches can still use space after a check.

### [Exclusion filters](docs/filters.png)

Use **Transfer settings → Filters** to skip files and entire folders during uploads, downloads and synchronization. Separate names or patterns with semicolons. For example, use `*.tmp; .DS_Store; logs/*.txt` for files and `.git; node_modules` for folders. A pattern matches the entire name at any depth. A slash makes it relative to the selected folder. Use `*` for any number of characters and `?` for one. Matching ignores case unless **Match case** is on.

The queue keeps the filters that applied when each job was added. If a cut skips anything, MiFTP keeps the original. For the CLI use `--exclude '*.tmp;*.bak' --exclude-dirs '.git;cache'` and optionally `--match-case`.

### Find optimized settings

Connect to the destination, open the folder you expect to use and wait for any current transfers to finish. Click **Find optimized settings**. MiFTP applies the smallest worker count within 10% of the best rate in the test. A site limit also caps every trial.

On a connected site, **Find optimized settings** saves a separate upload or download profile for the protocol, host, port and username. Review or clear it under **Concurrency**. Profiles apply to new batches. The global maximum, Site Manager limit, verification and speed caps remain in force. Offline estimates change the global defaults.

- The default read-only test tries up to 16 workers. It samples up to 15.5 MiB from a suitable file, or times server responses if none is available. It adjusts simultaneous transfers, Turbo and streams. Offline, MiFTP uses a local CPU estimate.
- For a folder with thousands of small files, enable **Test small uploads in this folder** before running the optimizer. It creates a temporary directory on the server and uploads two 4 KiB files per worker per trial. It increases the worker count until gains level off or the limit is reached. It adjusts only simultaneous transfers and cleans up its test files.
- **Stop test** or Esc cancels the test without applying the results. Neither mode changes verification or bandwidth limits. If cleanup fails, the message log records the temporary directory.

### Queue, conflicts and recovery

![Three simultaneous uploads showing different progress and speeds, and the aggregate queue status](docs/progress.png)

The desktop starts transfers while it scans a tree. A bounded work queue feeds reusable connections. If a path is busy or a site or direction reaches its limit, an independent transfer can use the next free slot. Transfers that depend on a pending write wait for it. Each row shows its own progress and average speed. Expand a folder to see its files. Enable **View → Live transfer speeds** to display the recent rate instead. The status column shows a time estimate where it fits. Widen it by dragging the divider if needed. Resumed bytes count towards completion and are excluded from transfer rates. The status bar reports the combined rate, active transfers, file count, files per second, bytes remaining and estimated time. While scanning, more files can still join the total.

Use [**Search transfers**](docs/queue-filter.png) or Ctrl+F with the queue focused. Search by path, account or server, including filenames inside a folder. Use `*` and `?` for glob patterns. The adjacent menu filters uploads, downloads, active, waiting or paused rows. Clear both with **×**. Ctrl+A selects the visible matches.

Click a queue row, Ctrl-click to toggle other rows, Shift-click for a range or Ctrl+A to select all. Use the arrow keys with Shift to extend a range. Delete cancels selected transfers or removes history entries. Enter retries selected failures. Right-click a queued item to pause, resume, cancel, change priority or move it to the top or bottom. A paused item frees its slot. Expand [a transferring folder](docs/child-controls.png) and use the pause, resume and × controls at the end of each file row to manage it independently. Paused files retain their staged data and remain paused on restart. **Transfer → Process queue** pauses and resumes the whole queue. Under **Failed transfers**, use the circular arrow to retry one item or **Retry all** for every failure. Open sites use their own connections. Other sites wait until the matching account reconnects. A completed folder scan lets MiFTP retry just the failed children.

When a name already exists, choose **Replace**, **Resume**, **Overwrite if newer**, **Rename / keep both** or **Skip existing**. Apply the decision to one conflict or all. **Rename / keep both** uses a numbered name. A folder decision applies to its contents.

MiFTP writes a sibling `.miftp-…part` file, checks the transfer and then renames the completed file. This needs space for the new copy and server permission to rename. If the server refuses replacement, the original stays in place. Transient connection failures trigger retries. Resumed transfers always check SHA-256. A bad prefix triggers a fresh transfer. Reusing a pre-existing partial destination on an upload requires server-side copy support. Without it, MiFTP can upload a fresh copy.

MiFTP checkpoints each folder’s file list, finished files and remaining subfolders during transfers. After a restart it resumes the unfinished files and lists only subfolders it had yet to scan. Completed files are trusted as recorded. Run a fresh comparison to detect changes made while MiFTP was closed. Closing MiFTP saves unfinished work, pauses, priorities, failures and success history. Reopen it and connect with the same protocol, host, port and username to continue. Restored work stays offline until the matching site connects. Interrupted transfers can leave private partial files needed for recovery. If the queue or desktop settings file is unreadable, MiFTP preserves it, logs the replacement path ending in `.new` and reopens that replacement on subsequent launches. Large queues use checksummed pages of up to 512 rows in `queue.json.parts/`. MiFTP writes changed pages before atomically replacing `queue.json`. Keep the manifest and its pages together when backing up the queue.

Connection tabs in one window share the same queue and transfer limits. Each additional window uses its own numbered queue and editor list, such as `queue-2.json` and `edited-files-2.json`. The status bar identifies the queue. MiFTP takes the lowest available number on launch. To recover Queue 2, open a second window while the first is running. Lock files can remain on disk after exit. The operating system releases ownership when a process ends. Use tabs to coordinate work on the same destinations.

Settings live in `$XDG_CONFIG_HOME/miftp` or `~/.config/miftp`. The files are `desktop.json`, `quickconnect.json`, `queue.json` and `edited-files.json`. Remote working copies live under `$XDG_CACHE_HOME/miftp/edits` or `~/.cache/miftp/edits`. Save important edits outside the cache before clearing it.

## Terminal and command line

Run `./miftp tui` for the dual-pane terminal commander. Type a name to select, press **F2** for actions and choose a command with the arrows and Enter. **F5** refreshes and **Ctrl+Q** quits. With no display, an interactive terminal opens this interface automatically.

```bash
# Connect to a PS5 in the terminal
./miftp -H 192.168.1.100 -P 2121 tui /data

# Upload a folder with 32 workers and up to 8 Turbo streams per large file
./miftp -H 192.168.1.100 -j 32 -s 8 --verify upload ./my_folder /data

# Resume a download with a shared 20 MiB/s download cap
./miftp -H 192.168.1.100 --resume --download-limit 20480 download /data/my_folder ./local_dst

# Use standard FTP or test a writable folder with a 256 MiB round trip
./miftp -H 192.168.1.100 --no-turbo -j 16 --newer upload ./file.bin /data
./miftp -H 192.168.1.100 -j 16 -s 8 bench /data 256

# Open the desktop with explicit FTPS or list a directory with SSH key authentication
./miftp --ftps --ca-file /path/to/ca.pem gui /
./miftp --ssh-agent -H files.example.org -u alice ls /
./miftp --sftp -H files.example.org -u alice --identity "$HOME/.ssh/id_ed25519" ls /
```

Run `./miftp --help` for all options. Use `--upload-workers` and `--download-workers` for direction caps or `--fixed-workers` to disable adaptive backoff. The CLI replaces existing files by default. Use `--newer` to replace only when the source is newer, `--resume` to check and reuse data, or `--skip` to skip equal sizes. Combine `--skip` with `--verify` to require matching contents. `--upload-limit` and `--download-limit` are in KiB/s. Use the desktop password field to keep secrets out of command arguments.

Host accepts DNS names, IPv4 and bare or bracketed IPv6 addresses. For example, run `./miftp -H ::1 -P 2121 ls /`. IPv6 uses `EPSV` even when the server omits it from its feature list.

FTP and explicit FTPS use passive `EPSV` or `PASV` by default. For a server that requires active connections, switch **Data mode** in Site Manager or use `--active`. MiFTP listens on the control connection’s local interface, advertises `PORT` on IPv4 or `EPRT` on IPv6 and accepts only the server’s IP. Your firewall and router must allow that inbound connection.

FTP uses `MLSD` or `LIST` for directories and `STOR` or `RETR` for file data. On compatible servers Turbo uses `ALLOC` and `PSTOR` for uploads and `PRETR` for downloads. The default transfer buffer is 2 MiB. Use `--no-turbo` to disable ranged transfers.

## Build and install

Tested on 64-bit Linux with [Blood](https://github.com/anomalyco/blood) v0.0.23, SDL3, Cairo, Pango with PangoCairo, GLib with GObject and GIO, Fontconfig, libxml2, XCB, wayland-client, libsystemd, OpenSSL and libssh2 1.11.1. A C compiler builds the native file picker and drag adapters. The libssh2 build must export `libssh2_sftp_posix_rename_ex`. On CachyOS or Arch Linux the packages are `sdl3 cairo pango glib2 fontconfig libxml2 libxcb wayland systemd-libs openssl libssh2`. Install development packages where linker files are packaged separately.

```bash
blood check
blood test
blood lint
blood build --opt 3 -o miftp
./install-desktop.sh
./miftp
```

Keep [assets/sol](assets/sol) next to the executable. The installer registers the application for your user and writes `MiFTP.desktop` in the project directory. Run it again if you move the build. The launcher and taskbar use the butterfly with white diagonal FTP lettering. Small window icons use the plain butterfly. The optional Arch packages `libsecret`, `libnotify` and `ttf-fira-sans` provide the keyring helper, notifications and preview fonts.

## Test

The integration tests use temporary files and loopback endpoints. For the PS5-compatible tests, point `FTPSRV_BIN` at a tuned `ftpsrv-posix.elf` build that **binds only to loopback**. These tests use absolute paths on the test host. The restart and secure suites use Python with `pyftpdlib`, `pyOpenSSL` and `asyncssh`, plus the `openssl`, `ssh-keygen`, `ssh-agent` and `ssh-add` commands. The desktop services test also needs `dbus-python`, PyGObject and `notify-send`.

```bash
export FTPSRV_BIN=/path/to/ftpsrv-posix.elf
python3 tests/e2e_test.py --desktop
python3 tests/terminal_test.py
python3 tests/recovery_test.py
python3 tests/restart_test.py
python3 tests/network_test.py --slow-greeting
python3 tests/proxy_test.py
python3 tests/secure_test.py
python3 tests/volume_move_test.py
python3 tests/desktop_services_test.py
python3 tests/scale_test.py --files 5000 --workers 16

# Render the desktop previews with sample data, without a server
mkdir -p build/previews
BLOOD_NO_VERDICT_CACHE=1 MIFTP_TEST_DIR="$PWD/build/previews" blood test
```

Use `MIFTP_LARGE_TESTS=1 python3 tests/restart_test.py` to interrupt uploads and downloads during a scan of 4,200 files and one pending subfolder. It checks nine pages of saved child records, verifies the copies on disk and checks that completed files stay untouched.

The optional Dolphin tests run inside a private session bus and temporary home. Use `python3 tests/native_drop_test.py` for X11 with Xvfb, xauth and xdotool. Add `--wayland` for a virtual KWin with qdbus6, pkg-config, a C++20 compiler, Qt 6 and KWaylandClient. Add `--folders` to include empty and nested directories, or `--slow` to delay the file data past mouse release. Use `--portable` to exercise the local file path fallback.

For a separate 100,000-file waiting queue test, run `MIFTP_LARGE_TESTS=1 BLOOD_NO_VERDICT_CACHE=1 blood test --show-output -k 'Waiting batches'`. It times the first save and three subsequent checkpoints, changes one file’s priority and checks the restored queue. Use `-k 'Large queue searches'` to time searches as transfers finish, both inside a folder and in a flat selection.

The scale test uploads and downloads a tree, checks each file byte for byte and verifies the queue history. Add `--flat` for a separate queue row per file. Large runs such as `--files 100000` create hundreds of thousands of temporary files and TCP connections. Allow the system to release those connections before another large run. Loopback rates measure the local test setup only.

## Historical benchmarks on Linux NVMe loopback

The following results are medians of three runs from the original FTP engine benchmarks. They predate the new queue and staged replacements.

The tests compared PS5 FTP server builds from `ps5-payload-dev/ftpsrv` and `drakmor/ftpsrv` with a tuned `ftpsrv` fork using coalesced 2 MiB I/O, progressive socket buffers, UFS `sendfile`, a PFS `O_CREAT` lock and Turbo extensions.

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
