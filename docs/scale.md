<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# Large desktop queues

## Reproduce a run

On Linux, use the [integration test dependencies](linux.md) and a tuned FTP test server with both control and data sockets restricted to loopback. The isolated test also needs Bubblewrap with unprivileged namespaces. Its private network contains only the loopback interface. The test build of `ftpsrv-posix.elf` used here initializes `ifaddr_wait` to zero in `srv.c` so it can start without a second interface. The optional `--ui` probe requires a C compiler and SDL3 development files.

Choose a local scratch volume with enough room for **three copies** of the tree and two queue histories. Each million-file run creates over three million files. Allow at least 16 GiB free and check available inodes. The harness removes the temporary trees after verification. This can take longer than the transfer.

```sh
export FTPSRV_BIN=/path/to/loopback-only/ftpsrv-posix.elf
mkdir -p build/.blood
blood build --opt 2 -o build/scale-client
run_scale() {
    ionice -c2 -n6 nice -n 7 python3 tests/scale_test.py \
        --binary build/scale-client --scratch "$PWD/build/.blood" \
        --isolated --ui --workers 16 "$@"
}
run_scale --files 100000
run_scale --files 100000 --flat
run_scale --files 1000000 --timeout 1200
run_scale --files 100000 --crash
run_scale --files 100000 --flat --crash
run_scale --files 1000000 --crash --timeout 1200
```

The default workload restores one folder job with 500 short, unique text files per subfolder. The flat workload restores one queue row per file in a single directory. The latter stresses top-level progress tracking and uses more memory per file. A fresh network namespace per invocation keeps accumulated TCP connections from affecting later runs.

## Measurement and verification

Each direction starts a new desktop client with an empty destination, its own configuration, standard passive FTP, Turbo disabled and a limit of 16 workers. Timing runs from process launch until the harness observes a complete saved queue. It includes startup, scanning, transfers and history persistence. The harness polls about every 50 ms and reads the top-level outcomes, which adds overhead for flat selections.

After timing, the harness checks every file's path and contents, all outcomes, the complete set of history entries and the SHA-256 of each referenced page. It also checks that the page directory contains exactly the set referenced by the final manifest. A second desktop process downloads the uploaded files.

* Client peak resident memory comes from Linux `VmHWM`. CPU time sums user and system time across client threads in `/proc`. One busy logical CPU is 100%. Peak CPU is the highest sampled rolling average over at least half a second. Server and harness resource use are excluded.
* The optional test library in `tests/scale_ui.c` injects a window exposure event every 200 ms after rendering begins. It times delivery to the event loop and completion of the next software frame under SDL's dummy driver. Both intervals start at event creation. Only completed samples count. The probe exercises redraws under load and adds work of its own. The current probe also records the first successful presentation using the same monotonic clock as the launcher. Physical display latency and compositor behavior are outside this test.

## Crash recovery on December 27, 2026

The `--crash` run kills only its disposable MiFTP process with SIGKILL after observing a checkpoint with both finished and unfinished work. The timer starts again on relaunch. Time spent before the interruption, generating data, verifying results and deleting temporary files is excluded. Each resumed item must finish or pass revalidation. The harness compares the entire tree byte for byte, checks the history for missing and duplicate items and verifies the page hashes and membership.

| Nested files | Direction | Pages at stop | Restart to saved result | Peak MiB | First frame | Dispatch p95 | Frame p95 / max | Samples |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100,000 | Upload | 67 | 4.33 s | 95.5 | 99.5 ms | 5.5 ms | 20.0 / 47.6 ms | 21 |
| 100,000 | Download | 77 | 3.12 s | 98.5 | 100.1 ms | 1.0 ms | 24.9 / 24.9 ms | 15 |
| 1,000,000 | Upload | 55 | 71.32 s | 231.3 | 103.0 ms | 10.1 ms | 51.0 / 223.7 ms | 355 |
| 1,000,000 | Download | 10 | 60.85 s | 220.7 | 83.6 ms | 12.5 ms | 54.5 / 150.3 ms | 302 |

Each direction used `cf26c04` at `--opt 3` (binary SHA-256 prefix `809059f790d5`) with 16 workers. Both million-file histories contained 1,954 pages totaling 149.9 MiB each. Both 100,000-file histories contained 196 pages totaling 15.0 MiB each. The counts at interruption differ because the kill depends on observing a partial snapshot. A busy machine and different amounts of already completed work affect these timings. In particular, the longest redraw exceeded 200 ms.

With `--flat --crash`, the harness selects **Resume**. An unattended **Overwrite** trial timed out. A file published before the next progress sample can require a fresh confirmation. A separate development build with incremental restore completed 100,000 flat files after restart in 11.48 s uploading and 6.72 s downloading with Resume. That trial predated the checks for missing queue pages. Regular flat runs and nested crash tests use Overwrite.

## Reopening large histories

Run `python3 tests/queue_startup_test.py --files 1000000 --scratch "$PWD/build/.blood" ./before ./after ./after ./before` with the two built clients. This creates a synthetic history of completed transfers, without sending files over the network. The probe reports two times from process launch. The first is the initial dashboard frame, which can show a loading message. The second is the frame showing the exact number of successful transfers after reading all 1,954 pages. Peak memory is sampled at the second frame. The four runs reverse the order to reduce warm-cache bias. To test a new client alone, add `--require-loading` to check that a large history shows a loading dashboard before the restored count.

| Version at `--opt 3` | Peak resident memory at first frame | Time to first frame |
| --- | ---: | ---: |
| `4c77a6f` before incremental restore | 1,412.1 / 1,414.7 MiB | 2,638 / 2,602 ms |
| `5d46393` incremental restore | 695.4 / 696.4 MiB | 2,295 / 2,261 ms |

MiFTP converts pages into rows as it loads them. If the last page is missing or damaged, none of the earlier rows are released to the scheduler. A separate change lets ordinary rows omit the detailed synchronization plan in memory while keeping the same on-disk format.

Two earlier pairs of 100,000-file flat runs at `--opt 2` measured the plan change alone. Peak upload memory fell from 297.9–298.2 to 232.4–232.7 MiB. Peak download memory fell from 348.7–355.3 to 281.5–282.1 MiB. Uploads took 12.77 and 9.98 s before the change and 15.00 and 11.23 s afterward. Downloads took 10.26 and 7.20 s before and 7.64 s in both later runs. The memory benefit was consistent. Uploads were slower in both pairs under concurrent development load.

## Verification after the recovery and FTP changes

The optimized build for `36c9d9b` (SHA-256 prefix `d6e00d0b97bc`) ran on the same Linux machine with the UI probe enabled and 16 workers. Each row is a single run on local loopback. Startup and saved history are included. Other development work ran on the machine during these checks. Use the figures to assess scale and responsiveness, rather than to rank close results across builds.

| Files | Layout | Direction | Seconds | Files/s | Peak MiB | CPU mean / peak | Dispatch p95 | Frame p95 / max | Samples |
| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100,000 | Flat | Upload | 11.57 | 8,645 | 300.0 | 233% / 315% | 40.0 ms | 79.3 / 178.9 ms | 51 |
| 100,000 | Flat | Download | 7.90 | 12,655 | 350.5 | 470% / 713% | 25.2 ms | 111.7 / 156.8 ms | 37 |
| 100,000 | Nested | Upload | 7.10 | 14,091 | 85.2 | 300% / 391% | 1.7 ms | 24.1 / 28.2 ms | 29 |
| 100,000 | Nested | Download | 4.42 | 22,619 | 79.9 | 440% / 496% | 1.0 ms | 21.3 / 23.9 ms | 21 |
| 1,000,000 | Nested | Upload | 58.84 | 16,996 | 178.6 | 352% / 390% | 1.5 ms | 25.0 / 53.4 ms | 291 |
| 1,000,000 | Nested | Download | 50.42 | 19,834 | 172.4 | 421% / 506% | 3.0 ms | 40.4 / 174.2 ms | 251 |

Every path, byte and saved result passed verification. The 100,000-file histories used 196 pages each. The million-file histories each used 1,954 pages and 149.9 MiB. The flat selection needed more memory per file than the earlier ordered-meter measurements below. A single folder job has lower overhead than selecting each file individually. Redraws continued in every trial, with occasional noticeable pauses.

## Earlier results on December 26, 2026

These are single runs on a Ryzen 7 5700X3D with 16 logical CPUs, CachyOS Linux 7.3.8 and local F2FS storage. Binary identifiers are the first 12 characters of the executable SHA-256. Results apply to the tested loopback setup. See the [client comparison](benchmarks.md) for a separate test that times the data channel.

| Files | Layout | Direction | Seconds | Files/s | Peak MiB | CPU mean / peak | Dispatch p95 | Frame p95 | Samples |
| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100,000 | Nested | Upload | 5.93 | 16,861 | 88.6 | 339% / 382% | 1.0 ms | 20.0 ms | 27 |
| 100,000 | Nested | Download | 4.42 | 22,617 | 88.9 | 437% / 492% | 1.0 ms | 19.0 ms | 21 |
| 1,000,000 | Nested | Upload | 74.49 | 13,425 | 173.0 | 306% / 417% | 12.3 ms | 55.0 ms | 366 |
| 1,000,000 | Nested | Download | 51.71 | 19,339 | 178.8 | 408% / 523% | 2.8 ms | 47.8 ms | 257 |

The 100,000-file run used `015daad7269a` with 196 pages per direction. The million-file run used development build `d42f8d93c0a7`. Its two histories each used 149.9 MiB across 1,954 pages and the manifest. Every file passed verification. Both page directories matched their manifests.

### Flat selections of 100,000 files

The comparison used commit `f90b3d3` (binary `2c11548e862f`) and the same source with just the ordered desktop progress tracking change (`015daad7269a`). Desktop workers already carry the row number within their batch. Reserving one meter per row and omitting the redundant path index avoids duplicating every remote path. The two pairs ran in opposite orders.

| Pair | Build | Direction | Seconds | Peak MiB | CPU mean / peak | Dispatch p95 | Frame p95 | Frame max |
| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | Before | Upload | 11.27 | 290.7 | 175% / 278% | 81.9 ms | 144.2 ms | 544.7 ms |
| 1 | Before | Download | 7.03 | 326.3 | 691% / 1093% | 201.2 ms | 222.3 ms | 422.3 ms |
| 1 | Ordered | Upload | 8.28 | 268.3 | 224% / 303% | 17.3 ms | 34.1 ms | 94.4 ms |
| 1 | Ordered | Download | 6.83 | 309.0 | 668% / 980% | 31.8 ms | 49.0 ms | 114.1 ms |
| 2 | Ordered | Upload | 9.40 | 268.7 | 245% / 315% | 19.3 ms | 38.1 ms | 129.3 ms |
| 2 | Ordered | Download | 7.15 | 308.7 | 585% / 839% | 13.5 ms | 99.1 ms | 103.5 ms |
| 2 | Before | Upload | 9.21 | 288.6 | 209% / 295% | 19.0 ms | 31.4 ms | 110.4 ms |
| 2 | Before | Download | 6.58 | 325.7 | 768% / 1094% | 31.6 ms | 51.1 ms | 115.4 ms |

Peak client memory fell by 19.9–22.4 MiB on upload and 17.0–17.3 MiB on download. Each trial verified 196 history pages per direction. Transfer time and frame latency varied across pairs, with only 31–43 redraw samples per direction. These measurements support a memory reduction only. A preliminary flat upload on the shared host network took 97.68 seconds. Its cause was not established. The table uses only private network runs.
