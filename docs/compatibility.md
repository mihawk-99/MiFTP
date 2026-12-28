<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# FileZilla compatibility checks

MiFTP uses the supplied FileZilla 3.72.1 source archive as a local engineering reference. The archive stays outside version control. To reproduce the listing checks, place the original archive beside the optimized `miftp` executable and run `python3 tests/listing_test.py` with pyftpdlib installed. The other listing checks also run without the optional archive.

## Directory listings

The test reads the 88 cases in `tests/dirparsertest.cpp`, sends each over a fresh loopback FTP connection and checks the resulting name, item type and exact size when specified. It checks for omissions, duplicate rows and wrong names. These are transfer-oriented checks. They do not establish a match for every optional field, permission or date in FileZilla's tests.

| Test conditions | LIST accepted | MLSD accepted | Total accepted | Explicit refusals |
| --- | ---: | ---: | ---: | ---: |
| UTF-8, no exact size lookup | 52 | 7 | 59 | 29 |
| UTF-8, server provides exact sizes | 67 | 10 | 77 | 11 |
| Same, plus Shift JIS for the Japanese case | 68 | 10 | 78 | 10 |
| Matching encoding and independently confirmed legacy listings | 78 | 10 | **88** | **0** |

The test pins each case individually. The first pass disables the server’s `SIZE` command. The second repeats the 18 size-dependent cases with exact byte counts and checks the precise filename used for each request. After the Japanese case, the test creates the ten remaining files and folders in a temporary server tree and asks the server for a second listing of their names. These are controlled fixtures. Real servers may lack the commands or metadata needed for confirmation. Case numbers start at 1 in archive order.

- **18 require an exact size.** Cases 8, 38–44, 47, 57, 61, 65, 67, 75, 76, 80, 83 and 84 include rounded sizes, VMS allocation units, MVS record counts, a joined group and size field and missing facts. MiFTP asks for the file’s size in bytes, including when names begin or end with whitespace.
- **3 have invalid UTF-8.** Cases 33–35 fail in the default mode. Case 33 works after selecting [Shift JIS](desktop.md#filename-encoding). Cases 34–35 use placeholders for localized date suffixes. The test selects ISO-8859-1 for lossless decoding and requires independent confirmation of the names and sizes. MiFTP leaves those dates blank.
- **8 have ambiguous fields or host-specific layouts.** Case 36 has padding after a dotted date. Case 72 has a Unix directory mode and no date. Cases 66, 68–71 and 74 cover mainframe members, load modules, migrated data, z/VM records and tape entries. A bare member name in a names-only listing also requires a mainframe `SYST` response. Record counts and maximum record lengths cannot establish a transfer size.

MiFTP checks the complete set of names against a matching machine listing (`MLSD`) or, for a legacy server, one additional `NLST`. It requires exact byte counts for files. A duplicate, missing, extra or differently spaced name, an invalid date or a contradictory size stops the operation. Ordinary listings use the original fast path. These fixtures cover directory parsing, with no claim about connecting to a physical mainframe or recalling archived data.

In case 47, a Unix server joins the group name and byte count. MiFTP only accepts this layout for regular files with alphabetic owner and group names, a three-letter month and an unambiguous date boundary. The server must confirm the entire decimal suffix with `SIZE` for the exact filename. A missing reply, a different size or a second possible filename boundary rejects the listing.

Recognized formats include Unix and DOS/IIS variants, EPLF, VMS, OS/2, IBM i, Connect:Enterprise binary files, selected MVS datasets and members, Nortel WfFTP and VxWorks, OS-9 and HP NonStop. A matched row confirms listing behavior. The tests do not exercise host-specific navigation or mutation commands on those operating systems.

MiFTP rejects MLSD or EPLF rows when a full Unix mode contradicts the advertised file type. It also rejects a VMS or MVS directory name that would collapse to `.` or `..`. A second clock, a recognized time zone or a separate AM/PM marker can make the start of a filename uncertain on a legacy server. MiFTP refuses the listing before a folder download or replacement. This includes common zone abbreviations such as `EDT` and `CEST` and numeric offsets such as `-04`, `+05:30` and `UTC+02:00`. The loopback tests cover 23 cases where **Overwrite if newer** could otherwise replace a newer file. A filename like `EDT-notes.txt` remains intact. A separate `EDT` before `notes.txt` is ambiguous.

Unix listings accept French month names and the abbreviations used in France and Canada, including `févr.`, `avril` and `aoû`. Tests check the displayed dates with ISO-8859-1 and download a UTF-8 folder with accented names. The client preserves the date as the server wrote it. Without a reliable time zone, it cannot use that date to decide which file is newer.

A valid empty data stream followed by a positive completion is allowed. An incomplete last record, an unrecognized line mixed with valid rows, a duplicate name, a failed final reply or an invalid encoding fails the whole listing. A server that deliberately omits complete rows and reports an otherwise valid success cannot be detected from a single listing.

## Connection and queue behavior

The review included FileZilla's directory parser, FTP login and transfer handlers, Site Manager XML and folder handling, queue scheduling, queue storage and failed-transfer controls. The comparison exposed important differences.

- The import path recognizes FileZilla protocol values for FTP, explicit and implicit FTPS, and SFTP. An optional TLS profile becomes **required** explicit FTPS in MiFTP. Review skipped entries and imported paths before connecting.
- MiFTP stores recoverable file records in incremental pages. [Large queue checks](scale.md) include byte comparisons and history validation.
- Uploads use a temporary sibling before replacing the destination. This costs additional FTP commands on high-latency servers. See the [paired desktop results](benchmarks.md) for both the advantage and the cost at different worker counts.
- FTP cannot guarantee a conditional rename across independent writers. MiFTP rechecks guarded changes, but a different client could still change a file between the final check and the rename. Coordinate writes to shared destinations.

For high-value transfers, turn on checksum verification. Exact size and modification time can match even if two files contain different data.
