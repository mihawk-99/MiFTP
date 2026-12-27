<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# MiFTP release checklist

The local starting point is `9567b9c`. A checked item has supporting tests or a documented manual check. External distribution and publication require separate approval.

Evidence and reproduction steps are in [compatibility checks](compatibility.md), [desktop measurements](benchmarks.md), [scale testing](scale.md) and [Linux packages](packaging.md). GitHub's [hosted Linux job](https://github.com/mihawk-99/MiFTP/actions/runs/52054442179) passed on `36c9d9b`. Production signing and native Windows and macOS links remain unverified.

## 1. File integrity

- [x] Reproduce incomplete folder downloads and incorrect replacements on a disposable server.
- [x] Test all 88 examples from the supplied FileZilla 3.72.1 archive. Document unsupported formats.
- [x] Make listing errors visible and stop transfers and destructive operations on ambiguous names or metadata.
- [x] Support configurable legacy FTP filename encodings and reject unrepresentable names.
- [x] Revalidate recovered files and preserve changed copies.
- [x] Verify cut inventories and recheck each source and destination before removal. Review the [remaining race window](desktop.md#move-copy-and-delete).
- [ ] Preserve the original overwrite decision across retries and concurrent edits.

## 2. Scale and transfer quality

- [x] Measure queue and transfer costs, remove bottlenecks and retest.
- [x] Test flat and nested batches of 100,000 files and a million-file workload where resources permit.
- [x] Exercise latency, failures and limited bandwidth. Compare comparable workloads on the same server.
- [x] Adapt tuning to the workload and validate responsiveness during transfers.

## 3. Connections

- [x] Start new FTP accounts on port 21 in their login directory. Keep existing saved profiles.
- [x] Support implicit FTPS alongside explicit TLS, strict verification and certificate management.
- [x] Guide verified first contact for SSH and test changed keys, agents and encrypted keys.
- [x] Recheck active, passive, IPv6, proxy and reconnect paths.

## 4. Desktop

- [x] Improve [Site Manager](site-manager.md) organization, queue controls and diagnostics.
- [x] Add [scheduled transfers and completion actions](scheduling.md) and [recurring synchronization](sync.md#repeat-a-sync) with conflict safeguards.
- [x] Review editing, two-way X11 Dolphin drags, keyboard navigation, accessibility, scaling and English and French UI.
- [x] Exercise the application in isolated desktop sessions and review rendered screens.

## 5. Distribution

- [x] Add CI, build instructions, Linux packages, verified updates and platform checks.
- [ ] Review the English and French introductions and desktop documentation.
- [ ] Record release and reproduction steps, including platform limits.

## 6. Verification

- [ ] Independently review critical changes and resolve confirmed high-impact findings.
- [ ] Run the full available test matrix, build the optimized client and document results and remaining risks.
