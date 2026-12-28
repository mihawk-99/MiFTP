<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# SFTP transfer measurements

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
