<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# MiFTP desktop guide

[Back to MiFTP](../README.md) · [Linux setup](linux.md) · [Command line](linux.md#terminal-and-command-line)

- [Connect](#connect) · [Site Manager](#site-manager) · [Import and export sites](#import-and-export-sites) · [Proxies and passwords](#proxies-and-passwords)
- [Files and shortcuts](#work-with-files) · [Language and accessibility](#language-and-accessibility) · [Move, copy and delete](#move-copy-and-delete) · [Permissions](#permissions) · [Find, compare and edit](#find-compare-and-edit)
- [Transfer settings](#transfer-settings) · [Disk space](#disk-space) · [Exclusion filters](#exclusion-filters) · [Find optimized settings](#find-optimized-settings)
- [The queue](#queue-conflicts-and-recovery) · [Manage transfers](#find-and-manage-transfers) · [Existing files](#when-a-file-already-exists) · [Recovery](#recover-unfinished-transfers)

## Connect

Open **MiFTP** from your applications menu or run `./miftp`.

1. Choose **FTP**, **FTPS (explicit TLS)**, **FTPS (implicit TLS)** or **SFTP (SSH)** from the protocol menu to the right of **Quickconnect**. The small arrow attached to Quickconnect opens your saved sites.
2. Enter **Host**, **Username**, **Password** and **Port**. A blank port uses `21` for FTP. Enter your server’s port if it differs.
3. Click **Quickconnect**. A new account opens in its login folder. To specify a different starting folder, save its path in **Site Manager**. Existing profiles keep their ports and paths.

MiFTP remembers the last successful connection. The next launch fills in the protocol, host, port, username and starting folder and waits for **Quickconnect**. To connect on launch, use `./miftp -H ftp.example.org -P 21 gui /`.

MiFTP can keep a connection ready in the same tab for up to eight seconds after browsing or transferring a single file in Binary mode. This saves time when you send several files one after another. It works with direct passive FTP and FTPS connections and with eligible password-based SFTP connections. **F5** still fetches a fresh listing.

Each tab has its own login. Disconnecting or closing the tab releases its connection. If the server signs you out, MiFTP can reconnect to read the folder without sending the file again.

### Site Manager

Open [Site Manager](manager.png) with **Ctrl+S** to create, duplicate, edit or remove profiles. Each site can have its own local and remote folders, authentication settings and simultaneous transfer limit. A limit of `0` inherits the global setting. Use **Ctrl+T** for a [second connection tab](tabs.png). Each tab keeps its own folders, selection and log. All tabs share the transfer queue. When you open a new tab, it starts with the local folder you were viewing. You can sort one tab or expand its folders without changing the others. Use **F5** to fetch a fresh listing in the current tab.

| Protocol | MiFTP default port | What to configure |
|---|---:|---|
| FTP | 21 | Plain FTP for compatible servers on a trusted network. |
| FTPS | 21 | Explicit TLS for the control and data connections. Use the system trust store or supply a CA bundle. The certificate must match the hostname or IP address. |
| Implicit FTPS | 990 | TLS begins before the server greeting. Choose **Browse** to select a trusted CA bundle if your administrator supplied one. |
| SFTP | 22 | Supply a username and choose a password, a private key or [Use SSH agent](agent.png). Agent mode uses keys loaded via `SSH_AUTH_SOCK` after host verification. For an encrypted key, enter its passphrase in the password field. Use a verified OpenSSH entry or confirm the server’s fingerprint when prompted. |

Use absolute paths for custom trust and key files. SFTP defaults to `~/.ssh/known_hosts`. Nonstandard ports use an entry for `[host]:port`. For a new host with the default key file, obtain the SHA-256 fingerprint independently from the administrator. Paste it into the prompt to confirm a match. MiFTP saves that fingerprint in its private configuration folder and leaves `known_hosts` alone. Changed keys, revoked entries and invalid TLS certificates stop the connection. A custom key file must already contain the verified key. The message log shows the verified TLS certificate fingerprint and expiry. MiFTP never retries an encrypted connection over plain FTP.

If a server changes its certificate or SSH key, verify the change independently before updating your trust files. MiFTP uses the configured file again on the next connection. For an older or imported profile with relative certificate or key paths, open **Site Manager** and choose each file by its full path before connecting. The original profile remains editable.

Each tab can connect or read a folder while another tab is waiting for a server. Press **Esc** in a busy tab to cancel that read. You can switch to another tab and continue working.

### Compression

For a large text export, log or data file, open **Site Manager**, select the site and enable **Compression** before saving. **Ctrl+Shift+Z** toggles this setting in the site editor. The command-line equivalent is `--compress`. Compression is off by default. Files such as JPEGs, videos and ZIP archives usually gain little from it.

MiFTP requests MODE Z for whole transfers when an FTP or FTPS server offers it. If the server declines, MiFTP continues with normal transfers. Restarts and byte ranges use the original byte positions. If a compressed stream is incomplete, MiFTP stops before publishing the file. SFTP uses its own protocol.

### Filename encoding

Leave **Encoding** on **UTF-8** for modern servers. If an older FTP or FTPS server uses a different character set, select it in Site Manager with **Ctrl+E**, the arrow keys and **Enter**. Choose the value your server administrator recommends. MiFTP checks that names convert in both directions without losing characters. Changing the setting also changes which queued files can resume. Reconnect with the original encoding before retrying those files. SFTP uses UTF-8.

### Import and export sites

In Site Manager, [Import](import-sites.png) reads MiFTP JSON, FileZilla’s `sitemanager.xml`, or an exported FileZilla XML file. Browse, paste a path or drop the file in the dialog. Review the preview before importing. MiFTP keeps your profiles, skips exact duplicates and numbers name conflicts. It preserves [nested site folders](site-manager.md). If a FileZilla group name contains a slash or cannot form a valid folder path, MiFTP includes the group in the site name instead. Plain FTP, explicit or implicit FTPS and SFTP sites with Unix remote paths are supported. Optional TLS becomes required FTPS. Unsupported entries are counted as skipped. Check key paths, proxy and trust settings before connecting.

The preview starts with every new site checked. Click a row to toggle it or choose **Clear selection** to pick just a few. The Import button shows how many sites will be added. With a row focused, use the arrow keys, Page Up, Page Down, Home or End to move. Press Space to toggle that row, Ctrl+A to select all or Ctrl+Shift+A to clear the selection. Choices stay checked across pages. Selecting a different import file starts a fresh preview.

FileZilla XML can be UTF-8, UTF-16 with a byte order mark, or a supported encoding named in its XML declaration. For UTF-16 without a byte order mark, specify UTF-16LE or UTF-16BE. The file’s text encoding is independent of the encoding used for names on a server. MiFTP rejects conflicting declarations.

You can also open a RustFXP version 1 site backup, a Total Commander `wcx_ftp.ini` file or a plain-text FlashFXP `Sites.dat` file. Encrypted FlashFXP files are unsupported. MiFTP ignores stored passwords and startup commands. Review the protocol, server address and folders before connecting.

[Export](export-sites.png) writes one selected saved site or all saved sites to a new file. Choose **MiFTP JSON** for the fullest backup, **FileZilla XML** for common connection fields or **RustFXP JSON** for paths, data mode, compression and proxy settings. Select the intended JSON format in the dialog. All formats leave out passwords and keyring access. Existing files are never replaced.

### Proxies and passwords

Under [Proxy settings](proxy.png) in Site Manager, choose Direct, SOCKS5 or HTTP CONNECT. The proxy resolves server names and carries FTP control and data, explicit FTPS or SFTP. Proxied FTP uses passive mode. If a proxy fails, the connection stops. Use a trusted network to reach the proxy since the proxy login itself is unencrypted. The CLI accepts `--proxy socks5://host:1080` or `--proxy http://host:8080`, plus `--proxy-user USER` and the `MIFTP_PROXY_PASSWORD` environment variable for authentication.

**Remember in desktop keyring** covers the server and proxy logins separately. On a native installation or in an AppImage, MiFTP uses `/usr/bin/secret-tool`. A [Flatpak with password storage](packaging.md#flatpak) uses the desktop’s Secret portal and keeps its own credentials. If the keyring or portal is unavailable, enter the password again. Anonymous FTP and SSH keys without a passphrase work without a keyring. MiFTP keeps passwords and key passphrases out of the settings and queue files.

## Work with files

The message log sits above the two file lists. The transfer queue runs along the bottom. The blue butterflies stay in the log. Use **View** to hide panels, switch to [Classic light](classic.png) or turn on **Reduce motion**.

- Drag a divider to resize a panel. Double-click the center divider or choose **View → Equal pane widths** to split the space evenly. Double-click a horizontal divider to restore just that panel’s height.
- Drag a column edge to adjust its width. Double-click the edge to reset it. Rest the pointer over a shortened name or path to read it in full.
- To select a block without holding a key, drag up or down in the **Filesize** column. Drag one of the selected names to the other side to copy them.
- Click **Last modified** in either list to sort by date. Local timestamps and remote MLSD dates use the desktop time zone. Downloads preserve modification times when the server supplies a reliable UTC timestamp through MLSD, MDTM or SFTP.

| Action | Desktop controls |
|---|---|
| Select an item, toggle individual items or extend a range | Click, Ctrl+click, Shift+click |
| Select by name | Type a prefix. Repeat a letter to cycle through matches. |
| Navigate the list | Arrows, Page Up, Page Down, Home, End |
| Select all or copy the selected paths | Ctrl+A, Ctrl+Shift+C |
| Cut, copy or paste files | Ctrl+X, Ctrl+C, Ctrl+V |
| Open a folder or transfer a file | Double-click or Enter |
| Go up one folder, edit a path or switch panes | Backspace, Ctrl+L, Tab |
| Move between Quickconnect, file lists and the queue | F6, Shift+F6 |
| Open the menu bar or the focused list’s context menu | F10, Shift+F10 |
| Open folder history while editing a path, choose a Quickconnect protocol or filter the queue | Alt+Down |
| Create a folder or rename an item | Ctrl+Shift+N, F2 |
| Trash local items or permanently delete | Delete, Shift+Delete |
| View or edit a file | Ctrl+E |
| Find files or toggle hidden files | Ctrl+F, Ctrl+H |
| Open Site Manager or synchronize folders | Ctrl+S, Ctrl+Shift+S |
| [Schedule the selection](scheduling.md) | Ctrl+J |
| Switch English to French, or return to English from French or Spanish | Ctrl+Shift+L |
| New connection or disconnect | Ctrl+N, Ctrl+D |
| Open or close a connection tab | Ctrl+T, Ctrl+W |
| Switch connection tabs | Ctrl+Tab, Ctrl+Shift+Tab |
| Refresh, show help, cancel or quit | F5, F1, Esc, Ctrl+Q |

With a file list focused, pressing **D** selects the first name starting with D in the current sort order. Press D again for the next match. The selection wraps around. Typing alone never starts a transfer. Include leading punctuation such as `_` in `_meta` or a full stop in `.env`. To find hidden names, first turn on hidden files with **Ctrl+H**.

Use **Ctrl+L** to select the current path. Drag across the text or Shift-click to adjust the selection. If a folder can’t open, correct the text and press **Enter** again. **Esc** returns to the current folder.

On short windows, MiFTP makes the log and queue shorter to give the file lists more room. Drag the separators to adjust them. Your saved left and right pane split still takes precedence.

### Language and accessibility

Open **View**, **Affichage** or **Ver**. The first two entries offer the other languages. Pick **English**, **Français** or **Español**. MiFTP remembers your choice. **Ctrl+Shift+L** switches from English to French and from French or Spanish back to English. Changing language keeps file names, saved site names, server replies and the text you’re editing intact.

To work without a mouse, use **F6** to change panels, **Tab** to move between controls, **Space** to toggle a checkbox and **Enter** to activate a button. **Esc** dismisses a menu or dialog. The arrow keys follow visible results even when you expand a folder or filter the queue. Press **F1** for the list of shortcuts.

#### Screen readers

Choose **View → Screen reader** to turn on support for your assistive tools. The setting is saved. To reach it from a file pane with the keyboard, press **F10**, **Right** twice, **End**, **Up** three times, then **Enter**. You can also launch MiFTP with the environment variable `MIFTP_ACCESSIBILITY=1`. On Linux the earlier `MIFTP_ATSPI=1` option still works.

- **Linux** exposes the focused panel, current row, queue tabs, menu and dialog controls through AT-SPI. A reader can move focus between available controls or select a queue tab while MiFTP is in front. Use the keyboard to move between rows or start a transfer.
- **Windows** sends focus and selection updates through UI Automation. **macOS** sends announcements through the system accessibility service. These adapters provide spoken updates for compatible tools. Full navigation through a native accessibility tree is still under development on these platforms.

When enabled, assistive tools may read the selected file name. MiFTP leaves credentials, typed field contents and raw server replies out of announcements. The adapters have automated checks. Speech and interaction with individual reader versions still need hands-on testing.

### Move, copy and delete

- Drag onto **`..`** in the same pane to move items up one level. Drop onto another folder in that pane or in its directory tree to move them there. Across local filesystems MiFTP stages a copy, verifies file data with SHA-256 and checks both trees before removing originals. It preserves ordinary permission bits, modification times, hidden files, symbolic links and hard links within the tree. An existing destination, unsupported file type or nested mount stops the move. Remote moves require server support for renaming.
- Drag to the opposite pane to upload or download. You can also drop local files from the desktop onto the remote pane. Right-click for transfer, rename, permission and delete actions.
- On KDE, drag a remote selection into a local Dolphin folder on Wayland or X11. KDE sends the destination back to MiFTP, which downloads directly into that folder. The normal queue, conflict prompts, filters, verification and disk-space checks apply. Remote originals stay in place.
- For other applications or a desktop that accepts local file drops, right-click the selection and choose **Prepare desktop copy**. Wait for **Desktop copy ready**, then drag the same selection within ten minutes. Choose **Copy Here** if asked. Outside KDE, MiFTP uses this approach automatically. If the receiver times out, drag again once the download finishes. Only the completed local paths are shared. Allow space for the temporary copy plus the final copy. MiFTP removes finished batches in `$XDG_CACHE_HOME/miftp/drops` or `~/.cache/miftp/drops` on launch after 24 hours.
- **Ctrl+C** copies and **Ctrl+X** cuts the selected files. Go to the destination folder and press **Ctrl+V**. Large selections keep their full list of names. For lists of file links copied from another application, paste in batches of up to 64 MiB of text. This limit applies to the list of paths, regardless of how large the files are.
- **Paste from your file manager**. Copy files or folders from one local folder in Windows File Explorer, Finder or a Linux file manager. Click the destination pane in MiFTP and press **Ctrl+V**. MiFTP copies the files even if you chose Cut in the other application. To move the originals, start the cut in MiFTP. On Windows, select files on a local drive. A list containing a network share or an unsupported path is rejected as a whole.
- A local paste checks the complete copy in a temporary location before showing it under the final name. Pasting a copy in the same folder gives it a numbered name. Cutting across panes first transfers and verifies the files. MiFTP requests separate confirmation before removing the originals. Failed, skipped, interrupted or split selections keep the originals. Skipped links count as skips.
- When both folders are on the same server, MiFTP can ask the server to copy the selection. It checks the resulting file sizes and folder contents, including empty folders. With SHA-256 enabled, it also compares the contents of every copied file. A server without a checksum command may send both copies to MiFTP. If a check fails, inspect the partial destination before you retry.
- MiFTP waits for you to finish any open dialog. It returns to the tab where you started the cut and asks whether to remove the originals. **Cancel** is selected by default. After confirmation MiFTP checks the entire selection, then compares contents again before each remote deletion or local move to Trash. A change stops removal. Items already removed stay removed. Before sending a whole local folder to Trash, MiFTP checks the destination listings and local file identities once more. It uses the server’s unique identifiers where available to detect replacements with the same size and date. Checking and deleting are separate operations, so avoid editing either copy until the cut finishes. A server without a checksum command may need to send each file again during verification.
- Local **Delete** uses the desktop Trash. If the selection changes while you’re reviewing it, refresh the folder and select the intended items again. **Shift+Delete** requests permanent deletion. Remote deletion is always permanent. Check the path before confirming. Deleting a folder includes its contents.

### Permissions

Right-click a selection and choose [Change permissions](permissions.png), or choose **Edit → Current folder permissions**. Use the checkboxes or type an octal mode such as `755`. Enable **Recurse into subdirectories** to include children. Apply **Folders only** with `755` and **Files only** with `644` to give the two groups different modes.

MiFTP checks the selection and finishes reading the requested folders before starting a recursive change. It checks each item again before acting. A server that needs fresh listings can take longer on large folders. FTP and FTPS require server support for `SITE CHMOD`. SFTP uses file attributes. MiFTP skips symbolic links for permission changes and deletes the link itself when removing a link. Cancelling a batch keeps changes already applied.

### Find, compare and edit

- [Find files](search.png) searches the local or remote folder. Enter part of a name, or use `*` for any text and `?` for one character. Filter by type and size in KiB. Toggle subfolders and hidden items independently. Choose a result to reveal it in its parent folder.
- [Synchronize folders](synchronize.png) compares the current trees by relative path, size and modification date. Enable SHA-256 to compare contents. Review the suggestions, click rows to change direction or skip, then choose **Queue selected**. A selected folder creates the directory. Its children have independent choices. MiFTP rechecks the plan before copying and never schedules deletions through sync.
- **View/Edit** uses the system text editor. Local files open directly. Remote files get private working copies. In **Edit → [Files being edited](edited.png)**, reopen the copy, upload manually or enable automatic uploads on save. MiFTP checks for remote changes before replacing the original. A conflict keeps the local copy. Automatic uploads turn off on restart. **Stop watching** keeps the working copy.

## Copy between servers

1. Connect to the source, press **Ctrl+T**, then connect to the destination. Open the folder where the copies should go.
2. Return to the source tab and select remote files or folders. Drag the selection onto the destination tab, or choose **Transfer → [Server transfers…](server-transfers.png)** (**Ctrl+Shift+B**).
3. Check the destination and choose **Copy**. If you have several tabs, use the arrows to change the destination.

| Route | When to use it |
|---|---|
| **Automatic** | Try direct transfer between compatible plain FTP servers. If the route is unavailable before the destination accepts the transfer, MiFTP can send the data through your computer. |
| **Direct FXP** | Require the two servers to transfer data directly. Both servers must allow this. The status shows the current step because MiFTP cannot see the intervening bytes. |
| **Through this computer** | Stream data through memory. Use this for SFTP, FTPS, proxies, active mode, compression, line ending conversion or a speed limit. Each connection keeps its own protocol. |

By default, MiFTP stops when a name is already taken. Select **Keep both** before clicking **Copy** to give the incoming file or folder a number, like `Photo (1).jpg`. MiFTP reserves names for the whole selection and remembers them for **Retry** and **Resume**. If another file appears with a reserved name before the final check, the copy stops. Your originals stay on the source server.

MiFTP checks for symbolic links in each selected tree before copying it. For two folders on one server, use **Copy** and **Paste** instead.

Open **Server transfers** to stop or retry a job. **Retry** checks previously completed files before reusing them. **Resume** is available for an interrupted binary transfer with a recorded temporary file. It compares the saved prefix with the source and verifies the completed file before renaming it. That extra reading can take time. If either server cannot resume, use **Retry** to start the unfinished file again.

After a restart, unfinished jobs stay stopped. Reconnect both sites in separate tabs with the same account, protocol, port and filename encoding. Select the job and choose **Resume** or **Retry**. MiFTP saves the paths and progress separately from your passwords. Keep MiFTP open if it warns that it could not save the job.

## Transfer type

Choose **Transfer → Transfer type** before adding files to the queue. MiFTP remembers your choice the next time it opens. Files already in the queue keep their original setting, even after a restart.

| Setting | When to use it |
| --- | --- |
| **Binary** (default) | Keep the file exactly as it is. Use this for backups, pictures, archives, programs and any file you need to match byte for byte. |
| **Auto** | Copy a mix of files. MiFTP recognizes text by its original filename, including `.txt`, `.html`, `.csv`, `.json`, `README` and `.htaccess`. Other files use Binary. |
| **ASCII** | Adapt line endings for every selected file. Use this only when all the files are text. |

ASCII changes line endings on FTP and FTPS. It keeps the text encoding. Downloads use the line endings of your computer, so file sizes and checksums can change. An interrupted text file restarts from the beginning. Completed files remain in the queue history.

SFTP, moves, synchronized copies and remote editing always preserve the original bytes.

## Transfer settings

**Preserve file modification times** starts on. MiFTP uses reliable server dates for downloads and sets dates on staged uploads when supported. If a server advertises timestamp updates and then refuses them, MiFTP leaves the existing file in place. Check permissions or turn the setting off before starting a new transfer.

Open **Transfer → [Transfer settings](settings.png)** or use the sliders on the toolbar.

| Setting | Behavior |
|---|---|
| Maximum simultaneous transfers | Type a number from 1 to 128. The default is 16. Uploads, downloads, separate drops and files inside folders share this limit. Raising it can start waiting files. Lowering it lets active files finish. |
| [Connection](connection.png) | Set the connection and inactivity timeout (1–600 seconds), retries after the first attempt (0–20) and a separate wait when passive FTP ports are busy (0–600 seconds). Defaults are 30, 2 and 135. The CLI options are `--timeout`, `--retries` and `--port-wait`. |
| Adaptive concurrency | Enabled by default. Temporarily reduces starts for the affected server and direction after connection failures. Successful transfers gradually restore capacity. |
| Upload and download workers | The [Concurrency tab](concurrency.png) sets separate caps across all sites and for the connected account. Zero inherits the overall limit. The lowest applicable limit wins. |
| Turbo transfers | Set a maximum of 1–32 streams per file. The default threshold is 8 MiB. On a slow-to-respond ftpsrv connection, adaptive mode usually uses up to two upload streams. For a single file of 256 MiB or more, MiFTP can use up to four when the server takes at least 150 ms to respond. The limits you set still apply. MiFTP divides the work among the connections the server accepts. |
| Verify SHA-256 | Check file contents before publishing. Uses `XSHA256` when supported. Otherwise MiFTP reads the remote file back, which adds download traffic. |
| Check originals | Turn this on before a regular upload or download if someone else might edit the file. For synchronization, use [Compare SHA-256](sync.md) when creating the preview. This setting enables **Verify SHA-256** too. On servers without a checksum command, a replacement can read the old file three times and the new file twice. Downloading can require an extra read of the source. This option starts off. |
| Preserve file modification times | Keep the source date when the server reports it or lets MiFTP set it. This is on by default and helps **Overwrite if newer** skip unchanged files. |
| Upload and Download | Shared rate limits in KiB/s. Set either to `0` for unlimited throughput in that direction. |
| Desktop notifications | Opt in to notifications when the queue finishes. Requires `notify-send`. |

### Faster SFTP uploads

When a distant server takes time to respond, MiFTP can send different parts of a large file at the same time. In **Transfer settings**, turn on **Turbo transfers**. Set both **Maximum simultaneous transfers** and **Maximum streams per Turbo file** to at least three. One connection keeps the temporary file open while the others send separate parts. As each finishes a block, it takes the next one. Faster connections can do more of the work.

| File size | When MiFTP can split one upload |
| --- | --- |
| Below 32 MiB | Uses one connection. |
| 32 to under 64 MiB | With **Verify SHA-256** on, up to four extra connections. |
| 64 to under 128 MiB | Up to four extra connections. |
| 128 MiB or larger | Up to six extra connections. |

For important files, turn on **Verify SHA-256**. MiFTP downloads the temporary file to check it against your original before replacing anything. This adds download traffic. With verification off, MiFTP checks write acknowledgements and file sizes across connections without reading back the file contents.

This applies to a new transfer of one file using **Replace**. Your Turbo size threshold still applies. MiFTP uses a single writer for resumes, nearby servers, upload speed limits, proxies and SSH agent logins. Servers that refuse extra connections or shared access can still accept the file over one connection.

If a connection drops, MiFTP tries to save the first part of the file without any gaps. It checks those saved bytes before resuming. If it cannot confirm the partial file, MiFTP leaves it for inspection.

[See SFTP transfer times and test conditions](sftp-benchmarks.md).

### Disk space

MiFTP checks local storage and queries FTP `AVBL` or `XQUOTA` and SFTP filesystem statistics where supported. It checks the known selection before transferring, then checks each new folder listing as the scan progresses. Unfiltered folder downloads can also use the server’s `DSIZ` total. Large resumes account for a saved partial file. MiFTP stages replacements alongside the original, so both copies must fit until publication. If a server reports no space information, the transfer proceeds. Other applications and concurrent batches can still use space after a check.

### Exclusion filters

[View the Filters tab](filters.png)

Use **Transfer settings → Filters** to skip files and entire folders during uploads, downloads and synchronization. Separate names or patterns with semicolons. For example, use `*.tmp; .DS_Store; logs/*.txt` for files and `.git; node_modules` for folders. A pattern matches the entire name at any depth. A slash makes it relative to the selected folder. Use `*` for any number of characters and `?` for one. Matching ignores case unless **Match case** is on.

The queue keeps the filters that applied when each job was added. If a cut skips anything, MiFTP keeps the original. For the CLI use `--exclude '*.tmp;*.bak' --exclude-dirs '.git;cache'` and optionally `--match-case`.

### Find optimized settings

Connect to the destination and open the folder you expect to use. To test a particular workload, select representative remote files first. Wait for active transfers to finish and click **Find optimized settings**. MiFTP reuses connections and excludes login time from the measurement. It chooses the smallest worker count within 10% of the best rate it measured. If faster reads after the first request could skew the result, MiFTP can check one of the open connections again. The simultaneous transfer limits for the app, direction and site cap each trial. Speed limits apply to queued transfers. The short speed tests can use the full connection.

On a connected site, **Find optimized settings** saves a separate upload or download profile for the protocol, host, port and username. Review or clear it under **Concurrency**. Profiles apply to new batches. Your global maximum, Site Manager limit, verification and speed caps still apply to those transfers. Offline estimates change the global defaults.

To tune downloads for both small and large files, select a few small files and run the test. Repeat with large files. **Concurrency** shows both recommendations. MiFTP samples up to 64 entries per batch, including saved folder contents during recovery. If most of the nonempty files with a known size are 64 KiB or smaller, it uses the small-file limit. Otherwise it uses the large-file limit.

The account’s **Download** field shows the higher of the two limits. MiFTP uses it when file sizes are unavailable, such as before a folder scan. Editing the field sets one limit for both sizes.

- The read-only test samples up to 15.5 MiB with up to 16 workers. It measures files per second when most eligible files are 64 KiB or smaller. Otherwise it measures bytes per second. Only a large-file test on a server that supports parallel reads changes the Turbo stream setting. If no file can be sampled, MiFTP tests server responses and leaves the profile unchanged. Offline, MiFTP uses a local CPU estimate.
- For a folder with thousands of small files, enable **Test small uploads in this folder** before running the optimizer. It creates a temporary directory on the server and uploads two 4 KiB files per worker per trial. It increases the worker count until gains level off or the limit is reached. It adjusts only simultaneous transfers and cleans up its test files.
- **Stop test** or Esc cancels the test without applying the results. Neither mode changes verification or bandwidth limits. If cleanup fails, the previous settings stay in place. The message log shows the test folder to check.

## Queue, conflicts and recovery

![Three simultaneous uploads showing different progress and speeds, and the aggregate queue status](progress.png)

A transfer can start while MiFTP is still finding files in a folder. If a site is busy or at its connection limit, an independent transfer can use the next free slot. Transfers that depend on a pending write wait for it.

Each active row shows its own progress and average speed. **View → Live transfer speeds** shows the recent rate. Widen the Status column for an estimate of the remaining time. Resumed bytes count toward completion and are excluded from transfer rates.

The bottom bar combines all active transfers. It shows the rate, file count, files per second, bytes remaining and estimated time when space allows. The total can grow during a folder scan.

### Find and manage transfers

Press **F6** until the active queue tab has a focus outline. Use **Left** and **Right** to switch between queued, failed and successful transfers. **Alt+Down** opens the filter menu. Select transfers with the arrow keys, then press **Shift+F10** for actions on that selection. **Shift+F6** moves back to the previous panel.

Open [**Search transfers**](queue-filter.png) or press **Ctrl+F** with the queue focused. Search by path, account or server, including filenames inside folders. Use `*` to match any number of characters and `?` for one character.

- Use the adjacent menu to filter by direction, status or priority. **Offline** shows transfers waiting for their site to reconnect.
- In history, **Show failed files** and **Show skipped files** reveal matching files inside folders.
- A match can appear inside a collapsed folder. Use **×** to clear both filters and restore the previous view.

**Selecting a folder applies commands to the entire folder, including files hidden by the filter.**

| Queue action | Control |
|---|---|
| Select several transfers | Ctrl+click toggles a row. Shift+click or Shift+arrows extends the selection. |
| Toggle the focused transfer | Ctrl+Space |
| Select all matching rows | Ctrl+A |
| Set high, normal or low priority | Ctrl+1, Ctrl+2, Ctrl+3 |
| Move a transfer to the top or bottom | Right-click the row and choose a position. |
| Cancel selected transfers or remove history entries | Delete |
| Retry selected failures | Enter |
| Copy a short report | Ctrl+C or **Copy transfer details** |

The report includes filenames, protocol, port, direction, size, priority, status and short failure categories. It omits full paths, account details and raw server messages. It stops at 200 lines or 64 KiB. Check the filenames before sharing.

### Pause, resume and retry

- **One transfer** — Click pause or resume at the end of the row, or right-click the transfer for more actions. A paused item frees its slot after any final check of the temporary file.
- **One file inside a folder** — Expand [the transferring folder](child-controls.png). Use its file’s pause, resume or × control. The other files can keep going.
- **All transfers** — Choose **Transfer → Process queue** to pause or resume the queue.

Paused files stay paused after a restart. A standard transfer can reuse a checked partial copy. A Turbo file may start again from the beginning.

Under **Failed transfers**, click the circular arrow to retry one item or **Retry all** for every failure. Open sites use their own connections. Other sites wait until the matching account reconnects.

If the folder scan finished, MiFTP retries failed files and unfinished siblings. Completed files stay out of that retry. If discovery was interrupted, MiFTP continues from its saved list of folders. Paused children stay paused. MiFTP leaves individually cancelled children out of the retry. Older history entries without a saved scan require a fresh scan. Retrying a cut always keeps the originals.

When an FTP server drops a working connection and repeatedly refuses new logins with code 421, MiFTP can stop the affected batch instead of waiting through the same delay for each file. Once the server is available, choose **Retry all**. Paused items stay paused and future transfers keep their scheduled start times.

MiFTP opens valid version 1 and version 2 queues directly. If you reopen a queue in build `48b0d29`, failed items remain failed, but you may see a generic message for newer warnings about an unconfirmed rename or publication. Saving in that build replaces the detailed warning. Check the destination before retrying those files.

### Rules for existing files

Open **Transfer → Transfer settings → [Rules](file-rules.png)**. Leave the default on **Ask** to review conflicts that do not match an enabled rule.

For example, choose **Add rule**, enter `*.jpg` under **Filename pattern**, choose **Keep both** and turn on **Enabled**. Move it above broader rules. MiFTP uses the first matching rule and ignores capitalization. You can narrow the match by the size in bytes or the age in days of the file already at the destination.

Rules apply to new uploads and downloads, including files inside merged folders. A queued transfer keeps its original choices. Explicit decisions, moves, edited files, sync plans and server-to-server copies keep their own behavior.

### When a file already exists

When a name already exists, choose **Replace**, **Resume**, **Overwrite if newer**, **Rename / keep both** or **Skip existing**. Apply the decision to one conflict or all. **Rename / keep both** uses a numbered name. If the new name is taken while you decide, MiFTP checks the conflict again and remembers the names it already set aside for other files. A folder decision applies to its contents.

**Overwrite if newer** compares whole seconds. MiFTP skips a file if its source date is the same or earlier, even with verification enabled. A skip based on dates does not prove that the contents match. If MiFTP cannot establish a reliable date, it leaves the destination alone. An FTP server that supplies dates only in directory listings may need to send the old file twice before an upload can replace it.

MiFTP writes a sibling `.miftp-…part` file, checks the transfer and then renames the completed file. This needs space for the new copy and server permission to rename. If the server rejects the rename, MiFTP does not delete the original to force a replacement. Automatic retries check for changes to the original source and destination. If a new file appears after the directory was scanned, MiFTP stops before replacing it. Check **Failed transfers** and compare the two versions before retrying. Resumed transfers always check SHA-256. A bad download prefix triggers a fresh transfer. If an upload checkpoint does not match the local file, MiFTP leaves both the destination and the checkpoint intact. Inspect the hidden `.miftp-…part` file on the server. Move it to a safe name before retrying if you want to start over. Reusing a pre-existing partial destination on an upload requires server-side copy support. Without it, MiFTP can upload a fresh copy.

Some SFTP servers return unusually short blocks during verification. If the first read closes cleanly and the temporary file can be identified, MiFTP can use one remaining retry to check it again with smaller requests. You don’t have to send the file again. If verification is paused during the read, resuming checks the saved file details and reads the staged bytes again before replacement.

If a server refuses the final rename of a verified SFTP upload, MiFTP can retry without sending the file again. It checks the original source, the destination and the saved copy again within your retry limit. If you see **Rename not confirmed**, the server might already have finished. Compare the destination with your source before retrying.

Cancelling a paused upload can leave its private file on the server. If a partial file changes while a transfer is paused or reconnecting, MiFTP can leave the partial file in place and report a failure. Keep the original and any private partial files until you have checked both copies. This can also happen if a server can’t confirm which file an interrupted upload belongs to. For a standard upload, MiFTP limits the extra check before automatic cleanup to 2 MiB. A larger partial file can remain on the server. Turbo uploads can instead use a unique file identifier supplied by the server.

When you cancel a verified Turbo download, MiFTP stops reading at the next chunk. If it can no longer establish that it alone changed the temporary file, it leaves that copy in place and reports its name. Check both files before you remove the partial copy.

When resuming an FTP upload, MiFTP checks the temporary filename for links. It leaves the file alone if the listing suggests it has another name. Some servers omit hard link counts, so keep backup copies separate from the temporary files. If the server can only list folders, it checks the parent folder. If the server cannot provide a usable listing, MiFTP can refuse the resume. Check the source and the temporary file before starting a fresh transfer.

**If MiFTP asks you to check a published file**, the server already renamed the upload. Keep your local copy and compare it to the remote file before retrying. MiFTP leaves that remote file in place. When a server can copy a shorter file to resume an FTP upload, MiFTP checks the original and the finished upload again. This can [use extra data](linux.md) on servers without a checksum command.

For ordinary transfers with **Check originals** on, MiFTP checks the contents of the remote file involved in a replacement even if size and date alone would miss a change. MiFTP compares both files again because checking one can take long enough for the other to change. It checks the original last. Neither FTP nor SFTP can guarantee both files will stay unchanged during the final read and rename. Wait for the transfer to finish before editing the file from another computer. If you pause or lose the connection while MiFTP is first reading an original for comparison, it may stop that transfer to protect the original. Compare both copies before retrying.

### Recover unfinished transfers

MiFTP saves unfinished work, pauses, priorities and transfer history. If another program changes a temporary copy while a transfer is paused or interrupted, MiFTP can stop and show its `.miftp-…part` name. Keep the file until you have checked its contents against the source. Large saved queues show **Restoring the transfer queue…** while MiFTP checks the saved files. You can resize or close the window while MiFTP checks, matches, prepares or finishes saving a large batch. It waits for all pages to pass before starting a saved transfer. To continue, reopen MiFTP and connect with the same protocol, host, port, username and filename encoding. Restored work stays offline until the matching site connects. Leave private partial files in place so MiFTP can resume interrupted transfers. Queued files keep their verification settings. You can strengthen verification for an ordinary transfer before it starts. Turning verification off does not remove a check saved with the transfer.

For [synchronization](sync.md), **Compare SHA-256** saves the evidence needed to detect same-size edits with unchanged dates. Enable it before comparing folders or in the recurring rule. If you already created a preview using only names, sizes and dates, compare the folders again.

You can expand a saved folder and search its contents before reconnecting. **Copied · awaiting verification** and **Skipped · awaiting verification** describe the last run. MiFTP checks those entries when the transfer resumes.

If you see **Queue not saved**, keep MiFTP open. Check free space and write access to the configuration folder. MiFTP retries the save. If it paused the queue, wait for **Queue saved** and turn **Process queue** back on. Closing before a successful save can lose changes made since the last checkpoint.

For selections made in a file pane, MiFTP remembers which items were files and which were folders. A file replaced by a folder will fail instead of copying everything inside it. Recovery also checks the original file size and modification time when available. Older queues and items dropped from another application may lack this information. If a source changed, review it and make a fresh selection.

When a folder resumes, MiFTP checks the saved files on both sides and continues scanning unfinished subfolders. It can copy a missing file again. If a source has changed or MiFTP cannot safely replace a destination, check **Failed transfers** before retrying. Other files can still finish. For files that need verification, MiFTP compares SHA-256 checksums. This can require reading the remote file again. **Overwrite if newer** still skips files by date. Without verification, changes that preserve both size and modification time can go undetected. Run a fresh comparison to find files added to folders that were already scanned.

If a queue, desktop settings file or list of edited files is unreadable, MiFTP preserves it, logs the replacement path ending in `.new` and reopens that replacement on subsequent launches. Large queues use checksummed pages of up to 512 rows in `queue.json.parts/`. MiFTP writes changed pages before atomically replacing `queue.json`. Keep the manifest and its pages together when backing up the queue. A missing or damaged page prevents a partial restore. If the original is unreadable, keep a copy of it and its pages for recovery.

Connection tabs in one window share the same queue and transfer limits. Each additional window uses its own numbered queue and editor list, such as `queue-2.json` and `edited-files-2.json`. The status bar identifies the queue. MiFTP takes the lowest available number on launch. To recover Queue 2, open a second window while the first is running. Lock files can remain on disk after exit. The operating system releases ownership when a process ends. Use tabs to coordinate work on the same destinations.

When two windows save settings, MiFTP combines changes to separate preferences and saved sites. An open window keeps its own view until you reopen it. If another window changed a site you were editing, check the saved version before trying again.

Settings live in `$XDG_CONFIG_HOME/miftp` or `~/.config/miftp`. The files are `desktop.json`, `quickconnect.json`, `queue.json`, `sync.json` and `edited-files.json`. Remote working copies live under `$XDG_CACHE_HOME/miftp/edits` or `~/.cache/miftp/edits`. Save important edits outside the cache before clearing it.
