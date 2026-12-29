<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# SFTP transfer measurements

## December 29 · Desktop transfers with FileZilla

On a simulated 1 Gbit/s connection with a 100 ms round trip, MiFTP uploaded a **1 GiB file in 25.15 seconds**. FileZilla 3.72.1 took **103.02 seconds**. MiFTP finished first in **21 of the 22 paired transfers** below. Each app started in a connected window with space for up to eight transfers. MiFTP held the temporary file open on the first connection and let six other connections pick up blocks as they became free. FileZilla used one writer for this file.

| Simulated connection | SFTP transfer | MiFTP | FileZilla | MiFTP finished first | Loaded p95 in ms, MiFTP / FileZilla |
| --- | --- | ---: | ---: | ---: | ---: |
| Uncapped, 100 ms | 128 MiB upload | 6.428 s | 13.876 s | 3/3 | — |
| Uncapped, 100 ms | 128 MiB download | 3.325 s | 10.335 s | 3/3 | — |
| 1 Gbit/s, 100 ms | 1 GiB upload | 25.150 s | 103.019 s | 3/3 | 154 / 101 |
| 500 → 80 → 500 Mbit/s, 80 ms | 256 MiB upload | 12.641 s | 23.033 s | 3/3 | 564 / 163 |
| 1 Gbit/s, 100 ms | 256 MiB download | 5.812 s | 13.806 s | 3/3 | 108 / 102 |
| 250 Mbit/s, 80 ms, 0.02% loss | 128 MiB upload | 9.362 s | 11.790 s | 2/2 | 220 / 111 |
| 100 Mbit/s, 40 ms | 128 MiB upload | 13.601 s | 14.405 s | 3/3 | 155 / 122 |
| 80 Mbit/s, 30 ms, 0.1% loss | 128 MiB upload | 16.516 s | 25.766 s | 1/2 | 201 / 81 |

Times are medians. The final column shows the median of each run’s 95th percentile round trip on a separate connection during file data transfer. Smaller numbers mean less delay for someone sharing the network. MiFTP left less room for other traffic on several routes. In the two runs with 0.1% loss, FileZilla finished in 15.07 and 36.46 seconds. MiFTP took 16.28 and 16.76 seconds. Each client won once.

All tests ran on Linux in private loopback networks with disposable homes, fresh trusted test keys and AsyncSSH. The capped tests use a 1,500-byte MTU. On the changing link, capacity fell for three seconds after the first 32 MiB. The uncapped tests delayed the SSH stream directly. These controlled measurements cannot predict a particular Wi-Fi network or public server.

The comparisons used the same optimized build for all eight scenarios. A later change added a check after a failed upload to make sure the server actually shortened the partial file.

The clients alternated order. Timing started with the keyboard command and ended when the destination had the final name, size and modification date. Each file had 11 extra bytes. We compared every byte after timing, checked the server's byte counts and confirmed MiFTP's saved queue outcome. Neither client requested a second copy of the file for verification. MiFTP's tested executable had SHA-256 prefix `34ce9166b638`.

### Repeating the desktop tests

Use the [Linux benchmark setup](benchmarks.md) with AsyncSSH installed. The first command tests both directions. The remaining commands select a direction on a shaped link.

```sh
desktop_sftp() {
    python3 tests/performance_test.py ./miftp --case sftp-large-file \
        --action --workers 8 "$@"
}
desktop_sftp --sftp-rtt 100 --large-mib 128 --runs 3
shaped_sftp() {
    desktop_sftp --probe-rtt --link "$1" --direction "$2" --large-mib "$3" --runs "$4"
}
shaped_sftp routed upload 1024 3
shaped_sftp shifting upload 256 3
shaped_sftp routed download 256 3
shaped_sftp variable upload 128 2
shaped_sftp broadband upload 128 3
shaped_sftp lossy upload 128 2
```

## December 29 · Verified SFTP uploads

Uploading and checking a **256 MiB file took 13.87 seconds** on a simulated 100 ms connection, down from 34.52 seconds in [preview 497](https://github.com/mihawk-99/MiFTP/commit/31e01d29f42dae62167b1827764fa0bd4300c284). Every delayed trial finished sooner. With no added delay the two versions finished within 7 ms of each other at the median.

| Server and round trip | File size | Preview 497 | Updated MiFTP | Trials per version |
| --- | ---: | ---: | ---: | ---: |
| AsyncSSH, 100 ms | 256 MiB | 34.521 s | **13.870 s** | 3 |
| OpenSSH subsystem, 100 ms | 128 MiB | 18.923 s | **9.675 s** | 3 |
| AsyncSSH, 150 ms | 128 MiB | 26.968 s | **12.949 s** | 3 |
| AsyncSSH, 40 ms | 32 MiB | 2.881 s | **2.547 s** | 3 |
| AsyncSSH, no added delay | 64 MiB | 0.944 s | **0.937 s** | 4 |

These are medians for full Linux command-line runs, including login, the upload, an independent SHA-256 readback and exit. Each file had 11 extra bytes beyond the stated size. Both builds had a limit of eight connections and used the same disposable server setup. The order alternated. Tests checked every byte, modification time, owner-only permissions and the destination contents. The executable SHA-256 prefixes were `20d5847621fd` and `34ce9166b638`. All links ran on private loopback with added delay and no imposed bandwidth limit. The OpenSSH check replaced the file handler with a separate local `sftp-server` process while keeping the AsyncSSH transport.

To repeat the AsyncSSH tests, supply the before and after executables on Linux.

```sh
compare_verified_uploads() {
    python3 tests/sftp_performance_test.py ./before ./after --direction upload \
        --files 1 --workers 8 --streams 8 --private --verify "$@"
}
compare_verified_uploads --size 268435467 --rtt 100 --runs 3
compare_verified_uploads --size 134217739 --rtt 150 --runs 3
compare_verified_uploads --size 33554443 --rtt 40 --runs 3
compare_verified_uploads --size 67108875 --rtt 0 --runs 4
```

For eligible direct uploads, MiFTP keeps the original file handle and shares distinct ranges between additional authenticated connections. After all writers close, the lead connection sends the last bytes. The usual full readback and publication checks still apply. See [Transfer settings](desktop.md#faster-verified-uploads-over-sftp) for the requirements and fallback behavior.

## December 29 · Copying between two servers

A 64 MiB file crossed from FTP to SFTP in **8.77 seconds** and went the other way in **2.52 seconds**. MiFTP groups small reads before it waits for SFTP write acknowledgments. On the return trip it requests more data in advance. Time spent waiting for a server also counts toward the user's speed limit.

| Direction | Workload | [Preview 495](https://github.com/mihawk-99/MiFTP/commit/f9f3e4a12172ae139cbbf2331f78d874a2cd18a8) | Updated MiFTP | Pairs |
| --- | --- | ---: | ---: | ---: |
| FTP → SFTP | 64 MiB, 100 ms | 28.744 s | **8.769 s** | 3 |
| SFTP → FTP | 64 MiB, 100 ms | 8.168 s | **2.524 s** | 3 |
| FTP → SFTP | 16 MiB, 80 ms, verify | 7.568 s | 3.511 s | 3 |
| SFTP → FTP | 16 MiB, 80 ms, verify | 2.360 s | 1.357 s | 3 |
| FTP → SFTP | 2 MiB, 80 ms, 512 KiB/s | 15.986 s | 5.598 s | 2 |
| SFTP → FTP | 2 MiB, 80 ms, 512 KiB/s | 9.017 s | 4.950 s | 2 |
| FTP → SFTP | 16 MiB, no delay | 0.205 s | 0.173 s | 3 |
| SFTP → FTP | 16 MiB, no delay | 0.189 s | 0.182 s | 3 |

These are median times for a **desktop relay** between two connected tabs in MiFTP on Linux. Both servers ran on isolated loopback. Only the AsyncSSH side had added round-trip delay. The pyftpdlib side stayed local. The timer started with the confirmation key and stopped when the final name appeared, sampled every 5 ms. Each run added 11 random bytes beyond the stated size to exercise the last block. Client order rotated. Every run checked the bytes at both ends, modification time, file mode and absence of extra target files. The two capped rows set the same limit in both directions. All other rows had no line speed limit. These results measure a different workload from a PC uploading directly to a single server.

The measured Linux executable SHA-256 prefixes were `90e2af4fbd62` and `c6ffb3d0ca14`. To repeat the comparison on an isolated test display with the desktop test dependencies installed, run the following commands.

```sh
python3 tests/server_copy_bench.py ./before ./after --rtt 100 --size 67108875
python3 tests/server_copy_bench.py ./before ./after --rtt 80 --size 16777227 --verify
python3 tests/server_copy_bench.py ./before ./after --rtt 80 --size 2097163 --limit 512 --runs 2
python3 tests/server_copy_bench.py ./before ./after --rtt 0 --size 16777227
```

## December 29 · Large downloads on delayed connections

A 128 MiB file took **4.64 seconds instead of 10.05** on a simulated 100 ms connection. MiFTP kept more reads in flight over the same SSH session. With an OpenSSH SFTP subsystem in place of AsyncSSH's file handler, the same test took **4.54 seconds instead of 10.07**. Both comparisons rotated the clients for five rounds.

These Linux measurements compare [preview 493](https://github.com/mihawk-99/MiFTP/commit/196060e5bd9eb2b77a7a620d494858801b6e4d3a) and the revised client (executable SHA-256 prefix `5ae5a572751d`). The clock includes login, folder creation, transfer, any requested verification and exit. All runs used an isolated loopback server and checked the downloaded bytes and modification times. The relay adds delay without imposing a fixed line speed. The OpenSSH cross-check used the same AsyncSSH transport and a separate local `sftp-server` process. These are comparisons between MiFTP builds.

| Added round trip and workload | Preview 493 | Revised MiFTP | Pairs |
| --- | ---: | ---: | ---: |
| 100 ms, 128 MiB, AsyncSSH | 10.053 s | **4.644 s** | 5 |
| 100 ms, 128 MiB, OpenSSH subsystem | 10.074 s | **4.535 s** | 5 |
| 150 ms, 128 MiB | 14.739 s | **6.645 s** | 3 |
| 100 ms, 64 MiB, verify with readback | 10.478 s | **5.095 s** | 3 |
| 100 ms, 16 MiB, capped at 8 MiB/s | 4.076 s | 4.072 s | 2 |
| 100 ms, four workers, four 32 MiB files | 5.014 s | 4.951 s | 2 |
| No added delay, 64 MiB | 0.427 s | 0.424 s | 8 |
| No added delay, 64 MiB, verify with readback | 0.883 s | 0.869 s | 8 |

The first two rows used a repeating pattern. The following rows used distinct data at different offsets to detect misplaced blocks. The local figures come from an eight-pair repeat after builds finished. During compilation an earlier three-pair test with verification took 0.885 s and 0.967 s respectively. Differences on these short transfers are sensitive to other work on the machine.

On the delayed 128 MiB AsyncSSH run the peak rose from 62 to 278 read requests in a 100 ms window. MiFTP uses the wider window only when SFTP startup takes at least 60 ms, at most two transfers are active at the start of the read, the remaining file is at least 8 MiB and no download limit is set. It reduces the request size near the end of the file. The smaller retry mode for servers with limited reads still takes precedence.

To repeat the AsyncSSH cases, supply two optimized builds and allow 11 extra bytes per file to exercise a partial final block.

```sh
compare_sftp_downloads() {
    python3 tests/sftp_performance_test.py ./miftp ./previous --direction download "$@"
}
compare_sftp_downloads --workers 1 --files 1 --size 134217739 --rtt 100 --runs 5
compare_sftp_downloads --workers 1 --files 1 --size 134217739 --rtt 150 --runs 3
compare_sftp_downloads --workers 1 --files 1 --size 67108875 --rtt 100 --verify --runs 3
compare_sftp_downloads --workers 1 --files 1 --size 16777227 --rtt 100 --download-limit 8192 --runs 2
compare_sftp_downloads --workers 4 --files 4 --size 33554443 --rtt 100 --runs 2
compare_sftp_downloads --workers 1 --files 1 --size 67108875 --runs 8
compare_sftp_downloads --workers 1 --files 1 --size 67108875 --verify --runs 8
```

## December 28 · Reusing the connection for one file

A verified transfer of one 16 MiB file plus 11 bytes took **one SSH login** in the revised Linux build (`d866ae39195d`) and two in `2b10f7a`. With one worker and 30 ms of added round-trip delay, median command time fell from 1.729 s to 1.539 s for downloads and from 2.077 s to 1.888 s for uploads. Each direction ran four times per build on private loopback. The test checked file content, modification time and handle counts. These measurements include login and verification.

```sh
python3 tests/sftp_performance_test.py "$before" ./miftp --files 1 --size 16777227 --workers 1 --verify --rtt 30 --runs 4
```

An earlier desktop test isolated the refresh after a verified upload. Reusing the worker for the listing reduced authenticated sessions from three to two. Across six pairs with 30 ms of added round-trip delay, the median time from publication to the final queue save and disconnect fell from 519 ms to 260 ms. This measures the transfer and listing work. It excludes the final screen repaint.

## December 27 · Reading and waiting for data

On December 27, 2026, three optimized Linux builds transferred 5,634 files in 90 trials. The [test harness](../tests/sftp_performance_test.py) used AsyncSSH 2.25.0 on private loopback, libssh2 1.11.1 and a fresh server key and destination for every trial. The client verified the host key. All trials passed checks for filenames, bytes, modification times, file opens and closes, and session limits.

Each cell gives the median **seconds from command launch to exit** for three trials, including authentication, discovery, transfer, publication and any requested verification. Client order rotated. The final build includes both changes.

| Workload | Direction | Baseline | Bounded reads | Bounded reads and readiness waits |
| --- | --- | ---: | ---: | ---: |
| 100 files | Download | 0.362 | 0.239 | 0.110 |
| 100 files | Upload | 0.428 | 0.420 | 0.169 |
| 100 files with verification | Download | 0.688 | 0.462 | 0.201 |
| 100 files with verification | Upload | 0.848 | 0.665 | 0.291 |
| 12 files in 4 folders, verification and delay | Download | 0.400 | 0.349 | 0.317 |
| 12 files in 4 folders, verification and delay | Upload | 0.462 | 0.445 | 0.392 |
| 100 files in 4 folders, 8 workers | Download | 0.319 | 0.168 | 0.158 |
| 100 files in 4 folders, 8 workers | Upload | 0.177 | 0.181 | 0.156 |
| One 9 MiB file with verification | Download | 0.142 | 0.140 | 0.113 |
| One 9 MiB file with verification | Upload | 0.144 | 0.143 | 0.118 |

Each small file was 8 KiB. Workers were fixed at two unless indicated. The delay added 10 ms to each LSTAT and OPEN. The results reflect one machine and server implementation. They do not establish performance on a WAN or against FileZilla.

For 100 verified downloads, the median number of READ requests fell from 3,610 to 400. All three builds still opened and closed the files 200 times and made 104 LSTAT requests. The client bounds libssh2 read-ahead near EOF while still checking for extra data. On Linux it wakes when the socket is ready in the direction libssh2 requested.

## Reproduce the comparison

Build each revision with `blood build --opt 3 -o miftp` and keep each executable at a separate path. The measured executables had SHA-256 prefixes `4bde34e5198d` (baseline `dd65ed3`), `4664ca2658c5` (bounded reads) and `550e588f34fd` (both changes). Use Python 3 with AsyncSSH. Pass one or more binaries and choose the workload.

```sh
python3 tests/sftp_performance_test.py build/before build/after
python3 tests/sftp_performance_test.py build/before build/after --verify
python3 tests/sftp_performance_test.py build/before build/after --verify --folders 4 --files 12 --delay 10
python3 tests/sftp_performance_test.py build/before build/after --workers 8 --folders 4
python3 tests/sftp_performance_test.py build/before build/after --verify --files 1 --size 9437184
```

## Creating private upload files

For a fresh SFTP staging file, MiFTP can ask the server to limit group and other access in OPEN. It still inspects the result and corrects unexpected permissions before publishing. A replacement keeps the original destination permissions. A new file respects both a restrictive source mode and a stricter server creation mask.

The table gives median seconds from CLI launch to exit across six alternating trials per build. Binary `9abe770f5e7a` requested mode 0644 at creation. Binary `406dee944c9c` requested 0600 for the private files. Both used two fixed workers, 8 KiB files, libssh2 1.11.1 and an AsyncSSH 2.20.0 loopback server with umask 0022. The delayed runs added 10 ms per OPEN and LSTAT.

| Upload workload | Before | After |
| --- | ---: | ---: |
| 16 private files with delay | 0.443 | 0.346 |
| 16 private files with delay and verification | 0.645 | 0.550 |
| 16 mode 0644 files with delay | 0.335 | 0.333 |
| 100 private files without delay | 0.278 | 0.219 |

For each private file the server accepted mode 0600 at creation, saving a permission SETSTAT and the LSTAT to confirm that change. The verified batches still made 32 OPEN, 32 CLOSE and 32 READ requests. All 48 trials passed the fixture checks, including final permissions for private files.

```sh
python3 tests/sftp_performance_test.py build/before build/after --direction upload --runs 6 --files 16 --delay 10 --private
python3 tests/sftp_performance_test.py build/before build/after --direction upload --runs 6 --files 16 --delay 10 --private --verify
python3 tests/sftp_performance_test.py build/before build/after --direction upload --runs 6 --files 16 --delay 10
python3 tests/sftp_performance_test.py build/before build/after --direction upload --runs 6 --private
```

## SFTP read window and network latency

A 32 MiB download with 40 ms of simulated round-trip delay finished in 2.128 seconds, down from 4.072 seconds. The larger read window kept more requests in flight while the server responded. Verified uploads also benefited during readback.

The table gives median seconds from CLI launch to exit. The two optimized Linux binaries used libssh2 1.11.1 and the same AsyncSSH 2.20.0 server fixture. Their SHA-256 prefixes were `5c1af7fd753f` and `b46e46f06cb2`. Each pair ran against fresh destinations in alternating order. The client, relay and server shared three logical CPUs. Each large file had 11 extra bytes to exercise a partial final block.

| Workload | Added round trip | Pairs | Before | After |
| --- | ---: | ---: | ---: | ---: |
| Download 32 MiB | 40 ms | 3 | 4.072 | 2.128 |
| Download and verify 16 MiB | 30 ms | 3 | 3.165 | 1.763 |
| Upload and verify 16 MiB | 30 ms | 3 | 2.816 | 2.086 |
| Download 4 MiB at 2 MiB/s | 20 ms | 2 | 2.624 | 2.611 |
| Download 32 MiB | None | 11 | 0.364 | 0.367 |
| Download 100 small files | None | 4 | 0.209 | 0.207 |
| Upload 100 small files | None | 4 | 0.275 | 0.278 |

For the 40 ms trials, the server recorded up to 62 READ requests per session in one round trip, up from 18. Both builds issued about 1,130 requests per file. Each buffer starts at 128 KiB. After a successful read, the cap rises to 448 KiB and shrinks near EOF. A separate server fixture rejected requests larger than 8 KiB. Both builds needed one retry to transfer 3 MiB plus 11 bytes and both issued 18 refused requests before retrying. The rate-limited trials made 148 READ requests each. The small files were 8 KiB each, spread over four folders with eight workers. Their timings differed by at most 1.1%. The 11 local download pairs combine two runs of three and eight pairs.

A December 28 repeat compared `48b0d29` (binary `c2a69e0f8919`) with an integrated build (`649c4a8b6646`). The same delayed workloads and pair counts gave 3.915 → 1.961 s for the 32 MiB download, 3.095 → 1.698 s for the verified download and 2.727 → 2.024 s for the verified upload. The capped download took 2.582 and 2.580 s. Two pairs of 100 small files took 127 and 124 ms to download and 181 ms to upload in both builds.

The `--rtt` relay delays both directions of the SSH stream by half the requested interval. It lets multiple messages travel concurrently, including during authentication. The results describe this loopback simulation. Real links can also have packet loss, jitter and bandwidth limits.

```sh
python3 tests/sftp_performance_test.py build/before build/after --direction download --files 1 --size 33554443 --workers 1 --runs 3 --rtt 40
python3 tests/sftp_performance_test.py build/before build/after --files 1 --size 16777227 --workers 1 --runs 3 --rtt 30 --verify
python3 tests/sftp_performance_test.py build/before build/after --direction download --files 1 --size 4194315 --workers 1 --runs 2 --rtt 20 --download-limit 2048
python3 tests/sftp_performance_test.py build/before build/after --direction download --files 1 --size 33554443 --workers 1 --runs 3
python3 tests/sftp_performance_test.py build/before build/after --direction download --files 1 --size 33554443 --workers 1 --runs 8
python3 tests/sftp_performance_test.py build/before build/after --files 100 --folders 4 --workers 8 --runs 4
```
