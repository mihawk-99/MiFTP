<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# FileZilla compatibility checks

MiFTP uses the supplied FileZilla 3.72.1 source archive as a local engineering reference. The archive stays outside version control. To reproduce the listing checks, place the original archive beside the optimized `miftp` executable and run `python3 tests/listing_test.py` with pyftpdlib installed. The other listing checks also run without the optional archive.

## Directory listings

The test reads the 88 cases in `tests/dirparsertest.cpp`, sends each over a fresh loopback FTP connection and checks the resulting name, item type and exact size when specified. It checks for omissions, duplicate rows and wrong names. These are transfer-oriented checks. They do not establish a match for every optional field, permission or date in FileZilla's tests.

| Protocol | Exact matches | Explicit refusals |
| --- | ---: | ---: |
| LIST | 42 | 36 |
| MLSD | 7 | 3 |
| Total | **49** | **39** |

Results use UTF-8 by default and a server that cannot supply a missing size. Fixture numbers below are one-based in archive order.

- **12 need a more precise size.** Cases 8, 38–44, 57, 75, 76 and 80 include rounded sizes, VMS allocation units or missing facts. MiFTP requests an exact `SIZE` before accepting a file. Guessing can truncate the transfer or create a false empty file.
- **3 contain non-UTF-8 bytes.** Cases 33–35 fail in the default mode. Select a [matching character set](desktop.md#filename-encoding) for legacy FTP servers. Choosing an encoding does not add support for a particular server's date syntax.
- **24 have unsupported or ambiguous fields.** Cases 36, 47, 49–52, 58–59, 61–72, 74 and 83–85 include concatenated columns, unusual separators and specialized host formats such as MVS, z/VM and HP NonStop. MiFTP refuses the directory instead of guessing a path from those columns.

Supported cases include Unix and DOS/Windows variants, EPLF, some OS/2 and IBM i records and VMS directories. A valid empty data stream followed by a positive completion is allowed. An incomplete last record, an unrecognized line mixed with valid rows, a duplicate name, a failed final reply or an invalid encoding fails the whole listing. A server that deliberately omits complete rows and reports an otherwise valid success cannot be detected from a single listing.

## Connection and queue behavior

The review included FileZilla's directory parser, FTP login and transfer handlers, Site Manager XML and folder handling, queue scheduling, queue storage and failed-transfer controls. The comparison exposed important differences.

- The import path recognizes FileZilla protocol values for FTP, explicit and implicit FTPS, and SFTP. An optional TLS profile becomes **required** explicit FTPS in MiFTP. Review skipped entries and imported paths before connecting.
- MiFTP stores recoverable file records in incremental pages. [Large queue checks](scale.md) include byte comparisons and history validation.
- Uploads use a temporary sibling before replacing the destination. This costs additional FTP commands on high-latency servers. See the [paired desktop results](benchmarks.md) for both the advantage and the cost at different worker counts.
- FTP cannot guarantee a conditional rename across independent writers. MiFTP rechecks guarded changes, but a different client could still change a file between the final check and the rename. Coordinate writes to shared destinations.

For high-value transfers, turn on checksum verification. Exact size and modification time can match even if two files contain different data.
