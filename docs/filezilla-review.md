<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# What the FileZilla 3.72.1 review changed in MiFTP

The most useful findings were how FileZilla schedules work across sites, how it separates progress for each transfer, how it handles queue access from multiple processes and how it encodes Site Manager paths. For example, checking how two processes share a queue led to a test that caught a duplicate download on startup.

This review used the supplied `FileZilla_3.72.1_src.tar.xz` with SHA-256 `e7116a7ae8f6d3e4c9e337a0b042984b7c5b57fca922666ac3d8fcafba817764`. FileZilla references below are relative to `filezilla-3.72.1/src/` in that archive. The review followed selected code paths from the interface through storage and the protocol engines. MiFTP implements the changes in its existing Blood application and Linux desktop adapters. The archive is unnecessary for building or running MiFTP.

## Keeping workers busy

In `interface/QueueView.cpp` (548–706, 2265–2308 and 2456–2487), FileZilla checks the server’s connection budget, looks for a compatible idle engine and considers priority and direction before starting a file. It also retires idle connections. The settings in `interface/settings/optionspage_transfer.cpp` (49–66 and 182–183) allow 1–10 simultaneous transfers. `interface/settings/optionspage_connection.cpp` (43–64) separates inactivity from reconnect policy.

MiFTP’s [dispatcher](../src/queue_dispatch.blood) looks beyond a blocked drop for independent work. For example, a download waiting for an upload to finish cannot read the unfinished file. An unrelated transfer to a different folder can still use a free slot. The same check covers an entire directory and its descendants. A repeated destination discovered during recovery starts a separate batch so the two requests keep their order.

- [Workers](../src/workers.blood) reuse their login and buffer while consuming a batch. Folder discovery feeds the workers as soon as files are available.
- The global limit is 1–128, with 16 as the default. Direction, site and [optimization profiles](../src/sol_profiles.blood) can lower the effective limit. [Adaptive concurrency](../src/concurrency.blood) backs off for the affected account and direction before gradually increasing again.
- A separate passive-port wait covers bursts of short-lived data connections. Connection timeout and retry count are also adjustable. A high worker limit can overwhelm a server. Use **Find optimized settings** against the intended destination.

## Recovering the right work

FileZilla’s `interface/queue_storage.cpp` (488–519, 1208–1223, 1267–1288 and 1376–1402) stores servers, files and paths in SQLite and supports transactions. `interface/QueueView.cpp` (1569–1645) coordinates queue access across processes. `commonui/xml_file.cpp` (100–137 and 315–374) handles backups when loading or replacing settings.

The multiple-process case exposed a real MiFTP bug. Opening a second window could restart the first window’s active download. The [window lock](../src/queue_session.blood) now lives beside the queue and stays valid when a checkpoint replaces the manifest. A second window takes a numbered queue and editor list. Tabs within one window still share the same queue and limits. To reopen Queue 2, open a second window while the first is running.

MiFTP’s [checkpoint writer](../src/queue_pages.blood) stores up to 512 rows or child records per checksummed page. It writes changed pages before replacing the manifest and reuses untouched pages. A damaged manifest stays available for inspection, with new saves redirected to a separate file. The [folder feed](../src/feed.blood) records discovered files, outcomes and directories still to visit. When the matching account reconnects, [recovery](../src/revalidate.blood) shares a fresh remote directory listing across siblings and checks local file types, sizes and modification times. Verified transfers compare SHA-256 digests before crediting completed copies. The client can restore missing destinations and continue unaffected files while reporting conflicting edits. Recovery follows the saved inventory and scans outstanding directories. A new comparison can find later additions to previously scanned folders.

## Dates, conflicts and safe moves

FileZilla’s `engine/ftp/filetransfer.cpp` (63, 168, 323–444) consults the directory cache, queries modification times and applies a remote timestamp through the download writer. `commonui/filter.cpp`, `commonui/local_recursive_operation.cpp` (140–183) and `commonui/remote_recursive_operation.cpp` (242–268) show where filters, links, empty directories and previously visited folders affect traversal.

| Problem reproduced or checked | MiFTP behavior |
|---|---|
| A download looks newer than its own source | [Timestamp handling](../src/timestamps.blood) applies reliable MLSD, MDTM or SFTP times to the staged download before publication. A legacy LIST date can lack a year or time zone, so MiFTP leaves it unset. |
| A server has no MDTM | Workers share a [directory index](../src/conflicts.blood) for the batch. A new batch gets a fresh view. In the 40-file test, checking unchanged files took one listing and zero uploads. Changing one file caused one upload. |
| A nested link or excluded file gets skipped during a cut | A skip blocks the removal prompt. [Cut verification](../src/cut_safety.blood) checks both copies and the original inventory again after confirmation. A new source entry or a mismatch between the copies stops removal. |
| A local rename crosses filesystems | The [move implementation](../src/volume_move.blood) stages the copy, preserves links within the tree, verifies the data and refuses a destination collision. |

## Knowing which file is transferring

`interface/statuslinectrl.cpp` (146–193 and 375–449) derives progress, elapsed time, throughput and remaining time from transfer offsets. `interface/queueview_failed.cpp` (253 and 333) has distinct paths for retrying selected and all failed entries. `interface/list_search_panel.cpp` (85–108) turns browser search text into a filter.

In MiFTP, the [per-file meter](../src/live_rates.blood) checks which file owns a worker before and after reading its counters. That matters when one small file finishes and the next one starts between screen refreshes. Previously transferred bytes count toward completion. Only new bytes count toward speed. **View → Live transfer speeds** switches between recent and average speed. The combined rate stays in the status bar.

The [queue filter](../src/queue_filter.blood) searches server, account and path, including files inside a folder. It keeps matches when other files finish. Ctrl and Shift selection follow the displayed order. [Retry all](../src/queue_retry.blood) retries the failed children of a fully scanned folder, or the folder when discovery itself failed. A disconnected account waits for its own connection.

## Site Manager compatibility

The archive resolved several details that screenshots could never show.

| FileZilla source | What MiFTP reads or writes |
|---|---|
| `include/server.h` (11–22, 235–247) | Protocol 6 is plain FTP, 4 is explicit FTPS and 1 is SFTP. Importing protocol 0, which tries TLS, requires explicit FTPS in MiFTP. Protocol 3 is implicit FTPS and is skipped. |
| `commonui/site_manager.cpp` (42–82), `engine/serverpath.cpp` (290–421) | Remote folders contain a type, prefix and length-prefixed segments. The [path reader](../src/filezilla_paths.blood) handles spaces and accepts both Unicode scalar and UTF-16 lengths, including names with emoji. |
| `commonui/xml_file.cpp` (380–556), `commonui/xmlfunctions.cpp` (5–100) | The [importer](../src/filezilla_import.blood) handles both the older `PasvMode` field and the `data_mode_override` parameter. It ignores saved passwords, commands and unrelated settings. |
| `interface/sitemanager.cpp` (618–673) | The [merge preview](../src/site_exchange.blood) preserves nested folder groups, drops exact duplicates and numbers other collisions. [Site Manager](site-manager.md) also supports favorites and search. Import requires confirmation. |

MiFTP exchanges common site fields using FileZilla XML for Unix remote paths. Use MiFTP JSON to retain MiFTP-specific proxy, SSH agent and trust settings. Both exports omit passwords. The importer rejects XML documents containing DTDs or entity declarations. The [format tests](../src/filezilla_tests.blood) cover malformed input and profile round trips.

## Directory compatibility

The [fixture runner](../tests/listing_test.py) replays all 88 examples in FileZilla’s `tests/dirparsertest.cpp` against an isolated FTP server. MiFTP can use 59 directly with UTF-8, 18 more if the server supplies the exact byte count, and one additional case with Shift JIS. The last ten need independent confirmation of directory contents and, in some cases, a matching encoding or server type. MiFTP stops if the evidence is incomplete or inconsistent. [The case breakdown](compatibility.md) describes the extra checks and the limits of these tests.

An FTP directory can change while the client requests MLSD and LIST. A whole-folder operation checks both views for agreement across the entire inventory. A single-file lookup validates both responses and compares the requested name. A second upload can then create a temporary sibling without interrupting a download of a different file.

## Network and desktop integration

- `engine/ftp/rawtransfer.cpp` (33–85 and 399–451) handles PORT, EPRT, proxy restrictions and IPv6 EPSV. MiFTP’s [active FTP](../src/active.blood) accepts the server peer on the control connection’s local interface. Proxied FTP uses passive data connections.
- `engine/proxy.cpp` (130–205 and 395–548) separates HTTP CONNECT from SOCKS negotiation. MiFTP’s [proxy support](../src/proxy.blood) sends both FTP channels through the chosen proxy, lets it resolve the target and stops if the tunnel fails. SFTP uses the same route.
- `engine/ssh/ssh_auth.cpp` (86–128 and 249–278) enumerates agent keys. MiFTP’s [SFTP client](../src/sftp.blood) checks the host against `known_hosts` before trying SSH agent identities.
- `interface/RemoteListView.cpp` (2148–2315), `interface/dropsource.cpp` and `interface/dragdropmanager.cpp` distinguish the selected remote items from the platform drop operation. MiFTP uses [KDE’s destination callback](../native/drag_kde.c) with [Wayland](../native/drag_wayland.c) and [X11](../native/drag_x11.c) to queue downloads directly into a local Dolphin folder. For other receivers [Prepare desktop copy](../src/desktop_drop.blood) offers finished local files. The drag never supplies credentials.

## Reproducing the checks

Use the [build and test instructions](linux.md#test) and temporary loopback servers. These checks measure MiFTP locally. Throughput on a remote server depends on the network and the server. These tests did not compare MiFTP’s speed with FileZilla’s.

| Check | What to look for |
|---|---|
| [Recovery and connection failures](../tests/recovery_test.py) | Preserve 40 modification dates, check the remote directory once without MDTM and transfer only changed contents. |
| [Desktop restart](../tests/restart_test.py) with `MIFTP_LARGE_TESTS=1` | Interrupt uploads and downloads during discovery. Recover nine pages of child records, preserve completed files and visit the outstanding subfolder. Check two-window queue ownership after a crash. |
| [Scale](../tests/scale_test.py) with `--files 100000 --workers 16`, then repeat with `--flat` | Verify each file and saved history in both directions. Allow the OS to release sockets between runs. |
| [Network](../tests/network_test.py), [proxy](../tests/proxy_test.py) and [encrypted transports](../tests/secure_test.py) | Exercise IPv4 and IPv6, active and passive data paths, proxy-only DNS, rejected credentials and certificate or host-key mismatches. |
| [Real Dolphin drops](../tests/native_drop_test.py) | Run on private X11 and Wayland displays with delayed transfers. Check both direct folder drops and the portable file path fallback. |
