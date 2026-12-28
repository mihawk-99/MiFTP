<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# Large desktop queues

## Reproduce a run

On Linux, use the [integration test dependencies](linux.md) and a tuned FTP test server with both control and data sockets restricted to loopback. The isolated test also needs Bubblewrap with unprivileged namespaces. Its private network contains only the loopback interface. The test build of `ftpsrv-posix.elf` used here initializes `ifaddr_wait` to zero in `srv.c` so it can start without a second interface. The optional `--ui` probe requires a C compiler and SDL3 development files.

Choose a local scratch volume with enough room for **three copies** of the tree and two queue histories. Each million-file run creates over three million files. Allow at least 16 GiB free and check available inodes. The harness removes the temporary trees after verification. This can take longer than the transfer.

```sh
export FTPSRV_BIN=/path/to/loopback-only/ftpsrv-posix.elf
mkdir -p build/.blood
blood --frozen build --opt 3 -o build/scale-client
run_scale() {
    ionice -c2 -n6 nice -n 7 python3 tests/scale_test.py \
        --binary build/scale-client --scratch "$PWD/build/.blood" \
        --isolated --ui --workers 16 "$@"
}
run_scale --files 100000
run_scale --files 100000 --flat
run_scale --files 1000000 --timeout 1200
run_scale --files 1000000 --flat --timeout 1200
run_scale --files 100000 --crash
run_scale --files 100000 --flat --crash
run_scale --files 1000000 --crash --timeout 1200
run_scale --files 1000000 --flat --crash --timeout 1200
run_scale --files 100000 --flat --direction download --crash
```

The default workload restores one folder job with 500 short, unique text files per subfolder. The flat workload restores one queue row per file in a single directory. The latter stresses top-level progress tracking and uses more memory per file. A fresh network namespace per invocation keeps accumulated TCP connections from affecting later runs.

Use `--direction upload` or `--direction download` to test one direction with two copies of the tree and a single history. A download-only run creates the source files directly in the temporary server directory. The default run still uploads and then downloads the same tree.

## Measurement and verification

With `--ui`, each maximum includes the time when SDL received the redraw request, in seconds since SDL initialization. The slowest dispatch and the slowest completed frame can come from different requests. The count over 100 ms measures delayed requests, so one long pause can affect several samples.

Each direction starts a new desktop client with an empty destination, its own configuration, standard passive FTP, Turbo disabled and a limit of 16 workers. Timing runs from process launch until the harness observes a complete saved queue. It includes startup, scanning, transfers and history persistence. The harness polls about every 50 ms and reads the top-level outcomes, which adds overhead for flat selections.

After timing, the harness checks every file's path and contents, all outcomes, the complete set of history entries and the SHA-256 of each referenced page. It also checks that the page directory contains exactly the set referenced by the final manifest. A second desktop process downloads the uploaded files.

* Client peak resident memory comes from Linux `VmHWM`. CPU time sums user and system time across client threads in `/proc`. One busy logical CPU is 100%. Peak CPU is the highest sampled rolling average over at least half a second. Server and harness resource use are excluded.
* The optional test library in `tests/scale_ui.c` injects a window exposure event every 200 ms after rendering begins. It times delivery to the event loop and completion of the next software frame under SDL's dummy driver. Both intervals start at event creation. Only completed samples count. The probe exercises redraws under load and adds work of its own. The current probe also records the first successful presentation using the same monotonic clock as the launcher. Physical display latency and compositor behavior are outside this test.

## One million individual queue entries

On December 27, 2026, `ec76da8` at `--opt 3` (executable SHA-256 prefix `7685e02b6eb6`) ran with `--files 1000000 --flat --workers 16 --ui`. Each file had its own queue row and all one million files shared a single folder. Both directions passed every byte, path, outcome and saved page check. The transfers used a private network on one Linux machine. Other development work ran concurrently.

| Direction | Launch to saved result | Files/s | Peak client memory | History | First frame | Frame p50 / p95 / worst |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Upload | 102.65 s | 9,741 | 1,552.7 MiB | 493.2 MiB | 2,105 ms | 28.2 / 111.6 / 2,328.5 ms |
| Download | 138.13 s | 7,240 | 1,667.1 MiB | 497.0 MiB | 2,238 ms | 39.9 / 228.3 / 2,780.7 ms |

Each history had 1,954 pages. In the 502 upload samples and 678 download samples, the median event dispatch delay was 0.7 ms. At the 95th percentile it was 42.8 ms uploading and 94.4 ms downloading. Queuing a million paths exposed multi-second pauses around reconnect and the first checkpoint. A [folder job](#crash-recovery-on-december-27-2026) is a lighter way to move a whole tree.

The compact writer and background startup in `5c60058` (binary `18a59e1c10d5`) reduced these histories to 260.5 and 264.3 MiB. The first frames took 1,108 and 103 ms. In this second single run uploads took 152.22 s (1,277 MiB peak) and downloads took 133.36 s (1,459 MiB peak). Frame times at the 95th percentile were 99.1 and 123.6 ms, with worst cases of 2,181 and 2,871 ms. This prompted further work on preparing large transfers after login.

### Retest with background queue processing

The same command at `8fc2c46` (binary `7c799dd95dee`) checked all 2,000,000 results, including file contents and 1,954 saved pages for each direction. This build prepares and finishes large batches on a worker. Other development and tests ran at the same time. Each row is a single run.

| Direction | Launch to saved result | Files/s | Peak client memory | History | First frame | Frame p50 / p95 / worst |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Upload | 123.90 s | 8,071 | 1,468.4 MiB | 260.5 MiB | 847.2 ms | 12.5 / 30.7 / 78.5 ms |
| Download | 125.72 s | 7,954 | 1,608.4 MiB | 264.3 MiB | 98.2 ms | 10.9 / 58.8 / 204.2 ms |

Event dispatch at the 95th percentile took 6.4 ms during upload and 8.8 ms during download. The probe recorded 613 and 624 redraws respectively. Neither run repeated the earlier multi-second pauses after startup. The upload was slower than `ec76da8` and the download faster. These trials measure a busy machine and do not establish a general throughput improvement.

### Two pairs of 100,000 individual files

The same test with `--files 100000` compared `ec76da8` with `14893e4` (binary `c920c7f8bbfb`). The order reversed in the second pair. Both versions passed all checks on 196 pages per direction in both trials.

| Build | Direction | Total seconds | Peak MiB | History MiB | Frame p95 in ms |
| --- | --- | ---: | ---: | ---: | ---: |
| Earlier | Upload | 8.38 / 8.84 | 240.6 / 233.5 | 49.3 | 36.9 / 48.0 |
| Later | Upload | 9.09 / 8.63 | 224.4 / 227.2 | 26.0 | 13.4 / 12.2 |
| Earlier | Download | 7.40 / 7.07 | 287.8 / 291.5 | 49.7 | 101.6 / 72.3 |
| Later | Download | 6.66 / 7.48 | 267.8 / 264.5 | 26.4 | 28.1 / 241.2 |

Memory and history size fell in both pairs. Throughput varied. The second download with the later build had a 441 ms worst frame in a sample of 36 frames. This short run does not demonstrate a consistent latency improvement.

## Crash recovery on December 27, 2026

The `--crash` run kills only its disposable MiFTP process with SIGKILL after observing a checkpoint with both finished and unfinished work. The timer starts again on relaunch. Time spent before the interruption, generating data, verifying results and deleting temporary files is excluded. Each resumed item must finish or pass revalidation. The harness compares the entire tree byte for byte, checks the history for missing and duplicate items and verifies the page hashes and membership.

| Nested files | Direction | Pages at stop | Restart to saved result | Peak MiB | First frame | Dispatch p95 | Frame p95 / max | Samples |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100,000 | Upload | 67 | 4.33 s | 95.5 | 99.5 ms | 5.5 ms | 20.0 / 47.6 ms | 21 |
| 100,000 | Download | 77 | 3.12 s | 98.5 | 100.1 ms | 1.0 ms | 24.9 / 24.9 ms | 15 |
| 1,000,000 | Upload | 55 | 71.32 s | 231.3 | 103.0 ms | 10.1 ms | 51.0 / 223.7 ms | 355 |
| 1,000,000 | Download | 10 | 60.85 s | 220.7 | 83.6 ms | 12.5 ms | 54.5 / 150.3 ms | 302 |

Each direction used `cf26c04` at `--opt 3` (binary SHA-256 prefix `809059f790d5`) with 16 workers. Both million-file histories contained 1,954 pages totaling 149.9 MiB each. Both 100,000-file histories contained 196 pages totaling 15.0 MiB each. The counts at interruption differ because the kill depends on observing a partial snapshot. A busy machine and different amounts of already completed work affect these timings. In particular, the longest redraw exceeded 200 ms.

### Interrupted flat queues

With `--flat --crash`, the harness selects **Resume**. An unattended **Overwrite** trial timed out. A file published before the next progress sample can require a fresh confirmation. Regular flat runs and nested crash tests use Overwrite.

| Files | Direction | Pages at stop | Restart to saved result | Peak MiB | First frame | Dispatch p95 | Frame p95 / max | Samples |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100,000 | Upload | 197 | 9.47 s | 224.7 | 314.7 ms | 8.5 ms | 43.3 / 62.3 ms | 45 |
| 100,000 | Download | 197 | 13.00 s | 261.4 | 281.9 ms | 29.5 ms | 84.7 / 119.6 ms | 63 |
| 1,000,000 | Upload | 1,955 | 127.00 s | 1,473.8 | 106.4 ms | 38.4 ms | 88.4 / 369.7 ms | 632 |
| 1,000,000 | Download | 1,956 | 142.85 s | 1,461.5 | 88.8 ms | 24.7 ms | 73.6 / 242.3 ms | 711 |

The million-file run used `1a4d618` at `--opt 3` (binary `44603e232c4e`). Both directions verified every path and byte and exactly 1,954 final history pages. The upload history used 277.6 MiB, the download history 281.5 MiB. A flat checkpoint records both unfinished and finished rows. Its page count at interruption does **not** tell you how many files were finished. The client used an average of 235% and 236% CPU respectively. Kernel TCP TIME_WAIT counts reached 262,144 in the private network. These trials demonstrate recovery under load. They cannot isolate the overhead of revalidating previously completed files.

## Adjusting a selection with Shift

In a million-entry file pane, extending or shrinking a contiguous selection now updates only the names at its edges. Sorting or toggling individual rows invalidates the saved range. MiFTP also rebuilds the selection in display order if a duplicate name makes the size ambiguous.

Six alternating pairs compared `2dd4b72` with this change alone on one Linux CPU core using Blood 0.0.23 release tests. Each run selected one million synthetic filenames with **Shift+End**, then held Shift through **Up**, **Page Up**, **Page Down** and **Down**. With 30 rows per page these four adjustments remove 31 names and add them back. The table gives median times and cumulative bytes allocated by the test thread. Directory reads, event delivery and drawing are outside the timers.

| Operation | Previous median | New median | Previous allocation | New allocation |
| --- | ---: | ---: | ---: | ---: |
| Shift+End | 132.6 ms | 112.8 ms | 184.5 MB | 102.5 MB |
| Four adjustments | 537.3 ms | 0.004 ms | 256.0 MB | 1,984 bytes |

The initial selection still visits every file and varied with load, including one 414 ms run after the change. The four adjustments together took 3–7 microseconds in the updated build. To repeat the check after `blood check`, run the following command.

```sh
BLOOD_NO_VERDICT_CACHE=1 MIFTP_MILLION_TESTS=1 blood --frozen test --release --show-output -k "Shift navigation"
```

## Typing a filename prefix

The desktop and terminal search in display order. They compare matching bytes directly and use Unicode case folding when a non-ASCII character differs. This preserves matches such as `K` and `k` even though they occupy different numbers of bytes.

Six alternating pairs on one Linux CPU core compared `2dd4b72` with this change alone in Blood 0.0.23 release tests. Extending `archive-session-` with `z` to reach the last of a million synthetic filenames took a median 119.1 ms before and 13.5 ms after. Under varying load, the runs ranged from 79.2 to 263.6 ms before and 9.5 to 19.8 ms after. An absent single letter took 26.1 and 24.8 ms respectively. These checks measure name matching without rendering, I/O or an auxiliary index.

```sh
BLOOD_NO_VERDICT_CACHE=1 MIFTP_MILLION_TESTS=1 blood --frozen test --release --show-output -k "Type to select searches"
```

## Preparing large selections

A selection records each file's size and modification time so MiFTP can spot changes before it starts a job. In a large folder, building an index of every name used to delay even a single selection. MiFTP now follows the order in the pane and builds an index only if the order of dropped files requires it.

| Metadata captured in a million-entry pane | Previous median | Ordered lookup median |
| --- | ---: | ---: |
| First focused item | 71.43 ms | 0.004 ms |
| Last item, focus still at the top | 53.21 ms | 4.66 ms |
| Every 50th item | 53.88 ms | 5.75 ms |
| All items in pane order | 171.84 ms | 37.48 ms |
| All items in reverse order | 172.75 ms | 128.31 ms |

The test in `7e00a9e` ran six times per implementation in alternating pairs on one CPU core, with the same synthetic names, mixed types and empty dates. The timed section includes name matching and metadata collection. It excludes mouse input, building the path list, reading the directory, date parsing for nonempty dates, drawing and network activity. The first-item result is close to timer resolution. To repeat the check, run the following command after `blood check`. For the earlier implementation, copy the test file alone to a clean checkout of `6783db7`.

```sh
BLOOD_NO_VERDICT_CACHE=1 MIFTP_MILLION_TESTS=1 blood --frozen test --release --show-output --timeout 180 -k "Capture selection metadata"
```

For a complete **Upload** action on the local pane, `a5a9e39` collects the selected paths and file details together. Six more pairs measured a million selected items with short synthetic names and the queue paused. The median time to enqueue the selection went from 109 to 82 ms. Capturing the same selection for a delete dialog took 142 and 108 ms. These timings exclude network, rendering and deletion. The measurements varied with machine load, including one earlier upload sample at 511 ms. To check all paths, sizes, folder flags and local identities, run `MIFTP_MILLION_TESTS=1 BLOOD_NO_VERDICT_CACHE=1 blood --frozen test --release --show-output -k "File actions preserve selection"`.

### Sorting by file type

A pane sorted by type needs its custom order restored after a transfer refresh. MiFTP first orders filenames, then computes a type key once per entry. A stable sort preserves filename order within each type. Directories stay at the top in both directions.

Six alternating pairs on Linux compared `b03cbb4` against the type sort change alone using Blood 0.0.23 release tests and 100,000 synthetic entries. Times are medians for the sort only. A refreshed list starts in ascending name order. Every run checked each adjacent pair against the original comparison, including links, directories and mixed-case extensions.

| Initial order | Type ascending | Type descending |
| --- | ---: | ---: |
| Shuffled | 88.2 → 40.4 ms | 88.7 → 38.6 ms |
| After refresh | 79.7 → 19.7 ms | 81.4 → 32.6 ms |

The temporary keys increase allocation. Blood counted 0.8 MB allocated on the sorting thread before and 4.0–4.8 MB after for this fixture. This measures cumulative allocations. Listing, network time and rendering were outside the timer.

To compare the earlier version, copy the new test in `src/sol_compare_tests.blood` to that checkout and run the following in both versions.

~~~sh
blood check
BLOOD_NO_VERDICT_CACHE=1 MIFTP_LARGE_TESTS=1 blood --frozen test --release --show-output -k "File type sorting"
~~~

### Checking the transfer path

An unchanged folder identifier does not prove that the folders above it are still ordinary directories. Each worker rechecks the full local path before publication. On Linux, `eb5f236` uses `openat2` with `RESOLVE_NO_SYMLINKS` and checks the identity of the directory it opened. Systems without that operation check the path one component at a time. In five warm release runs pinned to one core, 100,000 checks of a six-level path took a median 252 ms, down from 872 ms with the component walk in `6783db7`. This measures a local operation on a warm filesystem. A rename can still race the final operation.

```sh
BLOOD_NO_VERDICT_CACHE=1 MIFTP_LARGE_TESTS=1 blood --frozen test --release --show-output -k "Transfer folder checks"
```

## Finishing a large batch

On the last reply for a large selection, MiFTP can finish archiving and saving on a worker while the desktop processes resize, redraw and close events. To test this without sending files, use the following from `4648ce3` or later.

```sh
BLOOD_NO_VERDICT_CACHE=1 MIFTP_MILLION_TESTS=1 blood --frozen test --release --show-output --timeout 240 -k "Flat batch completion" -k "History checkpoints" -k "A queued close" -k "Final sampling"
```

In three runs of the synthetic million-row fixture, the median time for local completion and saving fell from 1,054 to 603 ms when all outcomes arrived together, and from 129 to 98 ms when 1,023 were outstanding. The fixture includes a new destination listing with as many rows as the source. It counts each terminal byte once and checks that all successful files reach the history. A separate SDL dummy-window test at 1280 × 720 delivered redraw events every 25 ms during completion. With a million simultaneous results, the two maximum redraw delays were 965 and 1,098 ms before the change and 21 and 21 ms afterwards. This exercise isolates the final batch. Periodic saves, cancellation, drawing a real desktop and processing parallel replies have different costs.

## Saving checkpoints

`MIFTP_TEST_DIR="$PWD/build/.blood" MIFTP_MILLION_TESTS=1 BLOOD_NO_VERDICT_CACHE=1 blood --frozen test --release --show-output --timeout 180 -k "Flat running"` measures synthetic transfer rows. Its output separates page creation, sparse updates and loading. This test creates a private temporary directory. The results below compare the earlier writer with the compact writer in `67186ef` using the same fields, fixed logical CPU 13 and interleaved runs. No files crossed a network.

| Rows | Trials per writer | Page bytes before → after | Median initial save | Median restore |
| ---: | ---: | ---: | ---: | ---: |
| 100,000 | 6 | 56,077,976 → 35,677,976 | 128.5 → 65.1 ms | 267.6 → 192.3 ms |
| 1,000,000 | 5 | 562,779,734 → 358,779,734 | 1,315.4 → 748.2 ms | 3,494.2 → 2,497.4 ms |

The compact writer omits fields whose defaults the reader can reconstruct. Unchanged and single-row saves still inspect the rows. Trials for those operations conflicted, so there is no clear speed improvement for sparse updates.

## Reopening large histories

Run `python3 tests/queue_startup_test.py --files 1000000 --scratch "$PWD/build/.blood" ./before ./after ./after ./before` with the two built clients. This creates a synthetic history of completed transfers, without sending files over the network. The probe reports two times from process launch. The first is the initial dashboard frame, which can show a loading message. The second is the frame showing the exact number of successful transfers after reading all 1,954 pages. Peak memory is sampled at the second frame. The four runs reverse the order to reduce warm-cache bias. To test a new client alone, add `--require-loading` to check that a large history shows a loading dashboard before the restored count.

| Version at `--opt 3` | Peak resident memory at first frame | Time to first frame |
| --- | ---: | ---: |
| `4c77a6f` before incremental restore | 1,412.1 / 1,414.7 MiB | 2,638 / 2,602 ms |
| `5d46393` incremental restore | 695.4 / 696.4 MiB | 2,295 / 2,261 ms |

Starting at `5c60058`, a loading frame appears while a cancellable worker reads a large queue. In a separate pair of warm-cache runs against one million completed rows, the initial frame appeared after 84.2 and 85.9 ms. The complete count appeared after 2,881.4 and 2,249.6 ms. The synchronous baseline showed its first frame and full count together at 3,033.7 and 2,505.0 ms. A cold font cache can still delay the first frame. Closing during loading leaves the previous queue intact.

MiFTP converts pages into rows as it loads them. If the last page is missing or damaged, none of the earlier rows are released to the scheduler. A separate change lets ordinary rows omit the detailed synchronization plan in memory while keeping the same on-disk format.

Two earlier pairs of 100,000-file flat runs at `--opt 2` measured the plan change alone. Peak upload memory fell from 297.9–298.2 to 232.4–232.7 MiB. Peak download memory fell from 348.7–355.3 to 281.5–282.1 MiB. Uploads took 12.77 and 9.98 s before the change and 15.00 and 11.23 s afterward. Downloads took 10.26 and 7.20 s before and 7.64 s in both later runs. The memory benefit was consistent. Uploads were slower in both pairs under concurrent development load.

### First paint and restored counts

MiFTP can initialize its fonts and restore the queue while decoding the background for the message log. The light theme and a hidden log defer the image until it is needed. The measurements below compare `e8290f9` and `2eb37bc` on the same Linux system. The probe required the queue labels to appear on the first frame. The second timer stopped when the correct number of completed transfers was visible. Each pair reversed the launch order. Times are medians in milliseconds.

| Display and queue | Pairs | First frame before → after | Restored count before → after |
| --- | ---: | ---: | ---: |
| SDL dummy, cold font cache, 50,000 rows | 8 | 460 → 432 | 464 → 436 |
| SDL dummy, reused font cache, 50,000 rows | 8 | 78 → 79 | 156 → 136 |
| SDL dummy, light theme, 10 rows | 6 | 79 → 44 | 79 → 44 |
| Xvfb, reused font cache, 50,000 rows | 6 | 252 → 260 | 339 → 315 |

The first two rows used a private font cache without access to the system cache. The last two used the system cache. A warm start with the dark theme showed no consistent improvement in time to first paint. The figures exclude compositor latency.

### Searching the transfer history

The client reuses the set of matching rows when you extend a literal search. In a synthetic history of one million transfers, extending `777` to `7777` took 301–368 ms in the earlier build and about 1 ms with `476d2bf`. This measures filtering after the previous results were available. An unrelated query still requires a fresh search.

Six navigation events with a `*.txt` filter over 100,000 history entries took 5.57 ms at the median before `476d2bf` and 3.69 ms after. The 95th percentile fell from 21.47 to 11.39 ms. Each build ran 400 trials, alternating on a single CPU. This includes keyboard handling, list painting and the queue bar.

Four paired runs with one million entries compared fresh searches before and after `96df006`. The median elapsed time went from 191 to 96 ms for `*.zip`, 208 to 90 ms for `1???.txt` and 215 to 128 ms for `*9999*.txt`. A broad `*.txt` search changed little at 129 versus 128 ms. These tests used synthetic ASCII filenames. A large folder, non-ASCII names and the number of matches can all affect search time.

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
