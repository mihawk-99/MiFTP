<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# MiFTP release checklist

The local starting point is `9567b9c`. A checked item has supporting tests or a documented manual check. External distribution and publication require separate approval.

## 1. File integrity

- [ ] Reproduce incomplete folder downloads and incorrect replacements on a disposable server.
- [ ] Test all 88 examples from the supplied FileZilla 3.72.1 archive. Document unsupported formats.
- [ ] Make listing errors visible and stop transfers and destructive operations on ambiguous names or metadata.
- [ ] Support configurable legacy FTP filename encodings and reject unrepresentable names.
- [ ] Revalidate recovered files and preserve changed copies.

## 2. Scale and transfer quality

- [ ] Measure queue and transfer costs, remove bottlenecks and retest.
- [ ] Test flat and nested batches of 100,000 files and a million-file workload where resources permit.
- [ ] Exercise latency, failures and limited bandwidth. Compare comparable workloads on the same server.
- [ ] Adapt tuning to the workload and validate responsiveness during transfers.

## 3. Connections

- [ ] Start new FTP accounts on port 21 in their login directory. Keep existing saved profiles.
- [ ] Support implicit FTPS alongside explicit TLS, strict verification and certificate management.
- [ ] Guide verified first contact for SSH and test changed keys, agents and encrypted keys.
- [ ] Recheck active, passive, IPv6, proxy and reconnect paths.

## 4. Desktop

- [ ] Improve Site Manager organization, queue controls and diagnostics.
- [ ] Schedule transfers, completion actions and repeatable synchronization with conflict safeguards.
- [ ] Review editing, drag and drop, keyboard navigation, accessibility, scaling and English and French UI.
- [ ] Exercise the application in isolated desktop sessions and review rendered screens.

## 5. Distribution

- [ ] Add CI, build instructions, Linux packages, verified updates and platform checks.
- [ ] Review the English and French introductions and desktop documentation.
- [ ] Record release and reproduction steps, including platform limits.

## 6. Verification

- [ ] Independently review critical changes and resolve confirmed high-impact findings.
- [ ] Run the full available test matrix, build the optimized client and document results and remaining risks.
