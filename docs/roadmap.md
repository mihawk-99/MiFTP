<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# MiFTP release checklist

The first checkpoint is `9567b9c`. A checked item has supporting tests or a documented manual check. Publishing a release requires separate approval.

Evidence and reproduction steps are in [compatibility checks](compatibility.md), [desktop measurements](benchmarks.md), [scale testing](scale.md) and [release packaging](packaging.md). Preview builds run on Linux, Windows and macOS. Intel Mac tests run under Rosetta. Signing rehearsals use disposable copies. Production signing and Apple notarization need publisher credentials.

## Current desktop and transfer milestones

The [desktop guide](desktop.md) covers the controls and recovery choices. Each branch push runs the [preview build checks](packaging.md#preview-builds). Run the full regression matrix separately.

- [x] **Visual design** — Distinguish uploads, downloads, file types and links in both themes. Keep per-file percentages readable when space is tight.
- [x] **Desktop controls** — Add range selection by dragging in the details columns, help for clipped names and toolbar buttons, and equal pane widths. Exercise double-click and persistence on a virtual display.
- [x] **Download speed** — Overlap hashing and writes on eligible verified downloads. Reuse the listing connection during FTP discovery.
- [x] **Upload speed** — Measure CPU cost with larger write buffers and avoid a duplicate directory listing on servers with incomplete file information.
- [x] **Long-distance transfers** — Compare [plain FTP uploads](benchmarks.md) with identical connection settings, including responsiveness during a transfer. Compare [SFTP uploads and downloads](sftp-benchmarks.md) with FileZilla under delay, bandwidth changes and packet loss.
- [x] **Simultaneous transfers** — Test connection limits during recursive discovery, including stalled greetings and refused logins.
- [x] **Massive transfers** — Load saved history two validated pages at a time and test a million-file interrupted folder in both directions.
- [x] **Final folder checks** — [Recover from a second interruption](scale.md#losing-a-connection-after-the-last-of-a-million-files) during the final directory listing without repeating an upload or rename.
- [x] **Transfer queue** — Keep selections on the correct files through conflicts and background work. Scroll to expanded folders without walking every preceding row. Reject damaged inventories before retry.
- [x] Repeat the final build, independent review, complete local test matrix and paired desktop measurements after integration.

### December 28 · Server transfers and slower connections

- [x] Keep Windows uploads, downloads and directory listings alive through 350 ms pauses. Test the configured inactivity limit and cancelling a stalled transfer. The original buffer fix is credited to [dustinlogue in PR #1](https://github.com/mihawk-99/MiFTP/pull/1).
- [x] [Copy between connected servers](desktop.md#copy-between-servers) directly or through memory. Reject existing targets, check completed files and resume a private stage after restarting the desktop. Test reordered listings, changed prefixes and servers that ignore the restart offset.
- [x] Keep browsing responsive across slow tabs and reuse eligible connections. [Measure large transfers](benchmarks.md#december-28--long-distance-transfers) with and without optional FTP compression.
- [x] [Choose rules for existing files](desktop.md#rules-for-existing-files) by filename, size and age. Import saved connections from RustFXP, Total Commander and FlashFXP without importing passwords.

### December 28 · Folder scheduling and desktop previews

Two optimized builds produced the same Linux executable (SHA-256 prefix `687d02910aa0`). Debug and release each passed 848 Blood tests, with 40 conditional skips. See [the isolated network results](benchmarks.md#december-28--scheduling-large-uploads) and [preview checks](packaging.md#preview-builds).

- [x] Let each FTP connection work on nearby files in the same folder while preserving the original queue positions. Interrupt an upload that spans the worker queue, resume it with fewer connections and verify each payload and timestamp.
- [x] [Check interrupted uploads in parallel](benchmarks.md#resuming-an-interrupted-upload) and compare recovery of 100,008 files. Recheck replaced folders, denied listings and single-login limits before resuming.
- [x] Exercise [all 88 listing examples](compatibility.md) with the necessary server replies. Require independent evidence for ambiguous names, file sizes and server-specific layouts.
- [x] Add native desktop and encrypted transfer checks to the preview jobs. Rehearse signing on separate copies with no publisher credentials.
- [ ] Repeat the network measurements on physical LAN and WAN connections when test endpoints are available. Check the desktop on physical Windows and Mac systems and complete publisher verification before stable distribution.

### December 28 · Uploads with many small files

Two optimized Linux builds with Blood 0.0.23 matched byte for byte (SHA-256 prefix `7fc73d18887a`). The local run passed 837 Blood checks with 40 conditional skips, plus 20 integration suites. Separate tests covered the large recovery cases and servers with one and four login slots.

- [x] [Publish a new folder in one rename](linux.md#uploading-large-folders-from-the-desktop) after checking the local sources and the full remote inventory. Save the queue before sending any file. Keep cancellation, pause and retry available while the folder is staged.
- [x] Recover from a forced shutdown halfway through 100,000 files and near the start of a million-file upload. Verify completed payloads before reusing them. Check every queue entry and destination after restart.
- [x] [Compare Linux desktop uploads with FileZilla 3.72.1](benchmarks.md#december-28--uploading-large-folders-of-small-files) and test a second server. Exercise replacements on servers that omit Unix permissions from machine-readable listings.
- [x] [Restore 100,000 files from 100,000 different local folders](benchmarks.md#december-28--restoring-uploads-from-many-local-folders) with ten logins and eight directory listings. Keep each source path and date on its own queue row. This follow-up build (`fbd83980392a`) passed 841 Blood checks with 40 conditional skips, the same 20 integration suites and the 128-worker test.
- [x] [Check many small folders in parallel](benchmarks.md#december-28--checking-many-folders-in-parallel) and compare the full upload time with FileZilla when the server delays each command.

### December 28 · Large listings and transfer limits

Two independent optimized Linux builds with Blood 0.0.23 produced the same executable (SHA-256 prefix `d866ae39195d`). Each of three Blood test runs passed 829 checks with 40 conditional tests skipped. Separate local suites exercised live protocol and desktop cases, including 106 publication tests, 186 queue lifecycle tests, 24 cut checks, 21 browser tests, seven Dolphin drag tests and five end-to-end scenarios. The installed executable passed 18 additional smoke checks.

- [Large folders and queues](scale.md#working-with-a-million-visible-rows) use shared listings, compact search results and faster column sorting. Dialog tests cover delayed clicks and key presses arriving across a tab change or a new confirmation.
- [Transfer measurements](benchmarks.md) now include the connected desktop command, server login limits and missing dates. FileZilla remains faster in the delayed two-worker upload test. [SFTP checks](sftp-benchmarks.md) include a verified single-file transfer using one login.
- Two Debian 13.8 builds produced identical unsigned [AppImages](packaging.md). Windows x86-64 and macOS arm64 compiled to objects. Those checks do not cover native linking or execution. Production signing and tests over real network paths remain open.

### Earlier December 28 verification

The Linux executable with SHA-256 prefix `92484f0ea069` was built at `--opt 3` with Blood 0.0.23. A clean offline build reproduced the same bytes. The checks used disposable homes, local servers and virtual displays.

- The debug, release and expanded release test runs each passed 744 checks. The 39 conditional tests used separate server and desktop fixtures. The [Linux test instructions](linux.md) and [workflow](../.github/workflows/linux.yml) describe the local suites. The full Linux workflow remains separate from the automatic previews.
- At this earlier checkpoint, the [listing suite](filezilla-review.md) replayed all 88 FileZilla examples. The client accepted 59 directly in UTF-8, verified another 18 with SIZE, handled one with Shift JIS and rejected ten cases that now require independent confirmation.
- The [transfer comparison](benchmarks.md#december-28-desktop-results) covered 220 GUI launches. The client also passed 106 publication tests, 174 queue lifecycle tests and five end-to-end scenarios. The [scale tests](scale.md#additional-recovery-runs-on-december-28) include forced interruptions in both directions.
- The browser fixture uses the test server's actual per-IP limit. All 21 browser checks passed, including a real second connection that must be rejected. A separate 16-run test delayed the disconnect callback by 50 ms and confirmed a rapid tab change still succeeded without a rejected login.
- Two builds produced identical [Linux packages](packaging.md). The test AppImage requires glibc 2.43 on this host. The Windows client ran under Wine. The macOS check compiled objects only. Older Linux targets, native Windows and macOS execution, production signing and live-server performance remain unverified for this build.

## 1. File integrity

- [x] Reproduce incomplete folder downloads and incorrect replacements on a disposable server.
- [x] Test all 88 examples from the supplied FileZilla 3.72.1 archive. Document unsupported formats.
- [x] Make listing errors visible and stop transfers and destructive operations on ambiguous names or metadata.
- [x] Support configurable legacy FTP filename encodings and reject unrepresentable names.
- [x] Revalidate recovered files and preserve changed copies.
- [x] Verify cut inventories and recheck each source and destination before removal. Review the [remaining race window](desktop.md#move-copy-and-delete).
- [x] Keep overwrite approval tied to the reviewed files. Recheck paused copies, saved sync plans, verified downloads and uploads before replacement.
- [x] Recheck temporary files after failed verification and reject parent folder changes before retry.
- [x] Preserve redirected local folders and remote edits made during recursive file operations.
- [x] Verify selection identity through a local replacement that keeps both size and modification time.
- [x] Reject partial server-side copies and check every copied file when SHA-256 is enabled.
- [x] Exercise standard and Turbo upload interruptions, including a replacement at a temporary name.
- [x] Check each restored FTP partial name and recheck local files after sequential and parallel writes.
- [x] Preserve child pause and cancel decisions across a failed folder scan and Retry all.

## 2. Scale and transfer quality

- [x] Measure queue and transfer costs, remove bottlenecks and retest.
- [x] Test flat and nested batches of 100,000 files and a million-file workload where resources permit.
- [x] Exercise latency, failures and limited bandwidth. Compare comparable workloads on the same server.
- [x] Adapt tuning to the workload and measure responsiveness during transfers.
- [x] Verify separate million-file selections and nested jobs in both directions, including recovery after an interrupted checkpoint.
- [x] Reduce saved history size and keep the window available while preparing large queues.
- [x] Move large history saves off the UI thread and time selection, progress and completion with a million rows.
- [x] Recheck million-file transfers end to end and measure upload overhead on delayed connections.
- [x] Test connection reuse during discovery with a failed server login and repeat the desktop comparison.
- [x] Recheck the memory cost of restoring one million individual transfers and report both CPU and frame times.
- [x] Exercise missing UTC timestamps, interrupted verification and servers with a single available login.
- [x] Check every row of million-entry listings in original and reverse order.
- [x] Verify that a dropped browsing session can reconnect and malformed replies remain visible.
- [x] Reopen a million-row history in paired trials and cross-check both queue readers on 131,074 records.
- [x] Share timestamp probes beyond 4,096 files and exercise backpressure with one admitted login.
- [x] Pause and resume an SFTP verification retry without uploading a second copy.
- [x] Detect same-time edits during strict replacement comparisons on FTP and SFTP. [Check originals](desktop.md) explains the extra reads and the remaining race.

## 3. Connections

- [x] Start new FTP accounts on port 21 in their login directory. Keep existing saved profiles.
- [x] Support implicit FTPS alongside explicit TLS, strict verification and certificate management.
- [x] Guide verified first contact for SSH and test changed keys, agents and encrypted keys.
- [x] Recheck active, passive, IPv6, proxy and reconnect paths.

## 4. Desktop

- [x] Load older saved sites, retain significant whitespace and preserve independent changes across eight windows.
- [x] Improve [Site Manager](site-manager.md) organization, queue controls and diagnostics.
- [x] Add [scheduled transfers and completion actions](scheduling.md) and [recurring synchronization](sync.md#repeat-a-sync) with conflict safeguards.
- [x] Review editing, two-way X11 Dolphin drags, keyboard navigation, accessibility, scaling and English and French UI.
- [x] Exercise the application in isolated desktop sessions and review rendered screens.
- [x] Verify type-to-select, menu handling and file transfers by dragging in both directions on KDE X11 and Wayland.
- [x] Test [screen reader navigation](desktop.md#screen-readers) with a live AT-SPI client, including focus changes, queue tabs and hiding private fields.
- [x] Check the Spanish and French labels and substitutions, switch languages by keyboard and reopen the desktop with the saved choice.
- [x] Paste file manager selections on a private X display and Windows Explorer file lists under Wine. Preserve originals even after an external cut.
- [ ] Check spoken feedback with readers on physical Windows and Mac desktops and exercise Finder paste and Explorer drag-and-drop.
- [x] Announce the selected deletion target and put keyboard focus on Cancel before asking to remove originals.

## 5. Distribution

- [x] Add CI, build instructions, Linux packages, verified updates and platform checks.
- [x] Exercise the optimized CLI and terminal, large-queue startup and desktop services in the Linux workflow.
- [x] Provide English, French and Spanish introductions with screenshots.
- [x] Check Win64 SSH and socket layouts, exclude Linux-only imports from other builds and exercise a Windows Blood settings program under Wine.
- [x] Record [release and reproduction steps](packaging.md#repeat-a-build), including platform limits.

## 6. Verification

- [x] Independently review critical changes and resolve confirmed high-impact findings.
- [x] Run the full available test matrix, build the optimized client and document results and remaining risks.
