<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# MiFTP release checklist

The local starting point is `9567b9c`. A checked item has supporting tests or a documented manual check. External distribution and publication require separate approval.

Evidence and reproduction steps are in [compatibility checks](compatibility.md), [desktop measurements](benchmarks.md), [scale testing](scale.md) and [Linux packages](packaging.md). GitHub's [hosted Linux job](https://github.com/mihawk-99/MiFTP/actions/runs/52054442179) passed on `36c9d9b`. Production signing and native Windows and macOS links remain unverified.

## Current desktop and transfer milestones

The checkpoint for the resumed work is `ca63909`. The [desktop guide](desktop.md) covers the new controls. All listed changes are local until approved for publication.

- [x] **Visual design** — Distinguish uploads, downloads, file types and links in both themes. Keep per-file percentages readable when space is tight.
- [x] **Desktop controls** — Add range selection by dragging in the details columns, help for clipped names and toolbar buttons, and equal pane widths. Exercise double-click and persistence on a virtual display.
- [x] **Download speed** — Overlap hashing and writes on eligible verified downloads. Reuse the listing connection during FTP discovery.
- [x] **Upload speed** — Measure CPU cost with larger write buffers and avoid a duplicate directory listing on servers with incomplete file information.
- [x] **Simultaneous transfers** — Test connection limits during recursive discovery, including stalled greetings and refused logins.
- [x] **Massive transfers** — Load saved history two validated pages at a time and test a million-file interrupted folder in both directions.
- [x] **Transfer queue** — Keep selections on the correct files through conflicts and background work. Scroll to expanded folders without walking every preceding row. Reject damaged inventories before retry.
- [ ] Repeat the final build, independent review, complete local test matrix and paired desktop measurements after integration.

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
- [x] Test the read-only AT-SPI hierarchy and focused controls with a live accessibility client in English and French.
- [x] Announce the selected deletion target and put keyboard focus on Cancel before asking to remove originals.

## 5. Distribution

- [x] Add CI, build instructions, Linux packages, verified updates and platform checks.
- [x] Exercise the optimized CLI and terminal, large-queue startup and desktop services in the Linux workflow.
- [x] Review the English and French introductions and desktop documentation.
- [x] Check Win64 SSH and socket layouts, exclude Linux-only imports from other builds and exercise a Windows Blood settings program under Wine.
- [ ] Record release and reproduction steps, including platform limits.

## 6. Verification

- [ ] Independently review critical changes and resolve confirmed high-impact findings.
- [ ] Run the full available test matrix, build the optimized client and document results and remaining risks.
