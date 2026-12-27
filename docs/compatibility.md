<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# FileZilla compatibility checks

MiFTP uses the supplied FileZilla 3.72.1 source archive as a local engineering reference. The archive stays outside version control. To reproduce the listing checks, place the original archive beside the optimized `miftp` executable and run `python3 tests/listing_test.py` with pyftpdlib installed. The other listing checks also run without the optional archive.

## Directory listings

The test reads the 88 cases in `tests/dirparsertest.cpp`, sends each over a fresh loopback FTP connection and checks the resulting name, item type and exact size when specified. It checks for omissions, duplicate rows and wrong names. These are transfer-oriented checks. They do not establish a match for every optional field, permission or date in FileZilla's tests.

| Test conditions | LIST accepted | MLSD accepted | Total accepted | Explicit refusals |
| --- | ---: | ---: | ---: | ---: |
| UTF-8, no exact size lookup | 51 | 7 | 58 | 30 |
| UTF-8, server provides exact sizes | 63 | 10 | 73 | 15 |
| Same, plus Shift JIS for the Japanese case | 64 | 10 | **74** | **14** |

The test pins each case individually. The first pass disables the server’s `SIZE` command. The second repeats the 15 size-dependent cases with exact byte counts and checks the precise filename used for each request. A final pass retries the Japanese row with its matching encoding. These are controlled replies from the fixture server. A real server must supply a reliable byte count. Case numbers start at 1 in archive order.

- **15 require an exact size.** Cases 8, 38–44, 57, 61, 75, 76, 80, 83 and 84 include rounded sizes, VMS allocation units, MVS record counts and missing facts. MiFTP asks for the file’s size in bytes, including when names begin or end with whitespace.
- **3 have invalid UTF-8.** Cases 33–35 fail in the default mode. Case 33 works after selecting [Shift JIS](desktop.md#filename-encoding). The date formats in 34–35 remain unsupported.
- **12 have unsupported or ambiguous fields.** Cases 36, 47, 51, 65–72 and 74 include indistinguishable time-column padding, joined columns, specialty host formats and incomplete dates. MiFTP refuses the directory when it cannot identify the name and type reliably.

Recognized formats include Unix and DOS/IIS variants, EPLF, VMS, OS/2, IBM i, selected MVS datasets, Nortel WfFTP and VxWorks, OS-9 and HP NonStop. A matched row confirms listing behavior. The tests do not exercise host-specific navigation or mutation commands on those operating systems.

A valid empty data stream followed by a positive completion is allowed. An incomplete last record, an unrecognized line mixed with valid rows, a duplicate name, a failed final reply or an invalid encoding fails the whole listing. A server that deliberately omits complete rows and reports an otherwise valid success cannot be detected from a single listing.

## Connection and queue behavior

The review included FileZilla's directory parser, FTP login and transfer handlers, Site Manager XML and folder handling, queue scheduling, queue storage and failed-transfer controls. The comparison exposed important differences.

- The import path recognizes FileZilla protocol values for FTP, explicit and implicit FTPS, and SFTP. An optional TLS profile becomes **required** explicit FTPS in MiFTP. Review skipped entries and imported paths before connecting.
- MiFTP stores recoverable file records in incremental pages. [Large queue checks](scale.md) include byte comparisons and history validation.
- Uploads use a temporary sibling before replacing the destination. This costs additional FTP commands on high-latency servers. See the [paired desktop results](benchmarks.md) for both the advantage and the cost at different worker counts.
- FTP cannot guarantee a conditional rename across independent writers. MiFTP rechecks guarded changes, but a different client could still change a file between the final check and the rename. Coordinate writes to shared destinations.

For high-value transfers, turn on checksum verification. Exact size and modification time can match even if two files contain different data.
