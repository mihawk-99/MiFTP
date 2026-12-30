<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# Large desktop queues

## Editing and monitoring a million transfers

On December 29, 2026, we removed three rows from a saved queue of one million files on Linux. Every save reused 1,953 of 1,954 pages. Only one page changed each time, even after reopening the queue. The changed pages were 119,533–120,158 bytes. The release test reloaded the journal and checked the order, paths, file sizes and verification settings of the surviving rows.

An independent comparison measured the time spent sampling progress, updating filters and painting the queue with 16 active transfers and a full backlog. Each build ran twice in alternating order, with 32 samples per case. These are component timings on a busy computer. They exclude display presentation and input delivery.

| Queue view | Earlier 95th percentile | Updated 95th percentile |
| --- | ---: | ---: |
| No filter, steady rows | 43.7–44.2 ms | 10.4–11.2 ms |
| Queued files matching `*.txt` as transfers complete | 63.2–72.6 ms | 21.1–21.3 ms |

The filtered case can still exceed a 16.7 ms frame budget. A separate admission check for 100,000 waiting paths avoided allocating a path index when every eligible transfer was blocked by the same direction limit. The release test also checked that a scheduled transfer in the other direction could start when its timer expired.

Use a disposable directory and enough memory for a million generated rows. The test does not contact a server.

```sh
MIFTP_TEST_DIR="$(mktemp -d)" MIFTP_MILLION_TESTS=1 MIFTP_LARGE_TESTS=1 \
MIFTP_FRAME_TESTS=1 BLOOD_NO_VERDICT_CACHE=1 blood test --release --show-output --timeout 240 \
  -k 'Offline deletion rewrites' -k 'Offline page reuse distinguishes' -k 'Measure search cancellation' \
  -k 'A saturated queue rechecks' -k 'A held first batch' -k 'Measure filtered samples'
```

## Losing a connection after the last of a million files

On December 29 we stopped the Linux desktop after 64 uploads, reopened its saved queue with eight workers, then cut the FTP control connection during the last directory check. At that point the server had already received all 1,000,000 files. The desktop checked the source and the private upload again, then renamed the completed folder once. **It sent each file exactly once across both sessions.** Only the original 64 files needed a readback on restart.

The final folder appeared **961.5 seconds** after restart on F2FS. The full test took 1,439.5 seconds including file creation, the first interruption, verification and cleanup. A separate run on a RAM filesystem with only the first interruption took 686.2 seconds in total. These runs used an isolated local pyftpdlib server. The times include different work and shouldn't be compared as disk speeds.

The test checks every file's contents and modification time, every saved result, the number of uploads and renames, and whether the final folder became visible too soon. A separate run with 100,000 files restarted halfway through. The [Linux test guide](linux.md) lists the dependencies and space requirements.

```sh
MIFTP_MILLION_TESTS=1 MIFTP_INTERRUPT_INVENTORY=1 python3 tests/folder_upload_test.py FolderUpload.test_large_upload_recovery
```

## Working with a million visible rows

We compared `2b10f7a` with the desktop changes during development on December 28. All the X11 measurements below used an optimized generic Linux build, Xvfb and software rendering. The tests wait for the screen to change, including the time needed to deliver input. These are medians on one machine. The programs ran in alternating order and shared the machine with other work.

### File panes and tabs

| Interaction with 1,000,000 files | Before | After | Observations per build |
| --- | ---: | ---: | ---: |
| Point at a file until its name appears in the status bar | 99.1 ms | 11.8 ms | 96 |
| Open the context menu on the last page | 125.7 ms | 11.6 ms | 32 |
| Sort by size | 966 ms | 121 ms | 6 |
| Sort by last modified | 1,353 ms | 149 ms | 6 |
| Sort by type | 410 ms | 136 ms | 6 |
| Return to filename order from last modified | 1,106 ms | 67 ms | 6 |
| Refresh a folder sorted by size | 1,526 ms | 1,067 ms | 6 |
| Longest gap between visible responses during refresh | 552 ms | 27 ms | 6 |
| Open another tab on the same listing | 73.5 ms | 3.8 ms | 16 |
| Close one of those tabs | 19.6 ms | 3.7 ms | 16 |

The sort test selected three files and compared the visible names, selection summary and column header to a smaller reference listing. It opened the File menu 25 ms after each header click. The refresh test added or removed a file, pressed F5 and moved the pointer back and forth over Cancel. The interval between inputs was at least 25 ms. The gap includes the time to render the refreshed rows.

For large lists with distinct names, MiFTP can sort row numbers by size or compact text keys and move each complete entry into place. It retains up to four bytes per row to find a file in filename order after a sort. Repeated names and unsupported key formats have comparison-based fallbacks. Sorting can still occupy the event loop. The quicker refresh uses a background listing and sort.

Four additional tabs on the same flat listing took a median **457.8 MiB** of extra resident memory before the change and **0.08 MiB** after it. This compares the first four opens in each of two fresh launches per build. Tabs share unchanged local listings and expanded folder trees. Each keeps its own selection and scroll position. Sorting a shared listing can still require a separate copy. A separate in-memory test with a million subdirectories measured 416,028,336 bytes allocated for opening, switching and closing tabs before sharing the tree and 28,016 after. Those totals measure allocations, distinct from resident memory.

### The waiting queue

On an offline queue of 1,000,000 files, entering `z` matched 666,666 items. The median time until the matching names and direction icons appeared fell from **181 ms to 140 ms**. The corresponding increase in resident memory fell from **42.6 MiB to 6.7 MiB**. Each build ran twice. The test checked the file names copied from both ends of the results and a sample of the Select All result. It also checked the display after clearing the filter.

In five pairs of in-memory searches, the longest processing step for 900,000 offline matches fell from a median 61.3 ms to 3.8 ms. With a single batch of a million pending files, matching `report-?.txt` took 5 allocations instead of 909,023. The search retains row numbers and membership bits in these large queues. Timing for one processing step excludes input and painting.

### Repeat the desktop measurements

Use the [Linux test dependencies](linux.md), python-xlib, Pillow with XCB and enough free inodes in a private temporary directory. The listing tests create a million sparse files. The queue test writes a separate synthetic history. Set `before` and `after` to matching optimized executables with their adjacent assets. The programs print JSON and run under private displays.

```sh
before=/path/to/previous/miftp
after=./miftp
for mode in headers refresh tabs
do
    rounds=3
    if [ "$mode" = tabs ]; then rounds=2; fi
    python3 tests/desktop_listing_bench.py "$mode" \
        "$before" "$after" "$after" "$before" --files 1000000 --rounds "$rounds"
done
python3 tests/desktop_queue_bench.py "$before" "$after" "$after" "$before" --files 1000000 --mode both
for app in "$before" "$after" "$after" "$before" "$before" "$after" "$after" "$before"
do
    MIFTP_RESPONSE_FILES=1000000 MIFTP_BIN="$app" python3 tests/desktop_response_test.py
done
MIFTP_MILLION_TESTS=1 BLOOD_NO_VERDICT_CACHE=1 blood --frozen test --release --show-output --timeout 180 -k 'Measure queue searches'
MIFTP_MILLION_TESTS=1 BLOOD_NO_VERDICT_CACHE=1 blood --frozen test --release --show-output --timeout 180 -k 'Measure opening tabs on large directory trees'
```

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

After timing, the harness checks every destination path and byte. It reads the saved history one page at a time, checking the endpoint, direction, paths, file sizes and outcomes against the fixture. It rejects mixed inline and paged entries, empty or oversized pages, duplicate or missing file names and unfinished folders. It verifies each page's SHA-256 and checks that the page directory contains exactly the set referenced by the final manifest. A second desktop process downloads the uploaded files.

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

### One million recovered files with lighter queue entries

The December 28 test used `run_scale --files 1000000 --flat --crash --timeout 1200` on a private Linux loopback network. Both directions used 16 workers, the Resume policy and binary `8129262f3272` built with `--opt 3`. The test sent SIGKILL at 1,955 checkpoint pages and relaunched the desktop. The timer ends when MiFTP has saved the result. The harness then verified each path, every byte and exactly 1,954 history pages in each direction.

| Direction | Restart to saved result | Peak MiB | First frame | Dispatch p95 | Frame p95 / max | Frames over 100 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Upload | 136.24 s | 1,013.2 | 114.9 ms | 1.6 ms | 17.4 / 171.6 ms | 1 of 679 |
| Download | 128.59 s | 1,138.9 | 86.7 ms | 1.0 ms | 15.4 / 28.0 ms | 0 of 642 |

Against the `1a4d618` measurements above, peak client memory fell by 31% on upload and 22% on download. The 95th-percentile frame time fell by about 80% in both directions. Upload elapsed time was 9.24 seconds longer and download elapsed time 14.26 seconds shorter. Mean CPU use rose from 235% to 290% on upload and from 236% to 269% on download. The largest upload stall occurred 10.9 seconds after SDL initialization. History size stayed at 277.6 and 281.5 MiB.

These are single trials with different amounts of completed work at interruption. They measure behavior under load. They cannot establish sustained network throughput or a one-to-one speed comparison. An intermediate build (`71d2d8c98cc4`) took 345.57 and 168.16 seconds and included a long upload stall. The new startup path postpones unneeded file inspections and uses the scanner when other logins cannot start. Restoring each row no longer allocates storage for unused filters, plans and folder lists.

### Recovery and redraws with 352-byte rows

Two further December 28 trials repeated the same one-million-file command with the same worker limit and interruption point. Build `202481de9f0c` included the listing and selection changes. Build `6b6cb42259d2` also included the smaller row layout and revised page writer. The harness killed each desktop at 1,955 checkpoint pages, then verified one million filenames, file contents, saved outcomes and 1,954 final history pages per direction. These are separate runs for each build and direction.

| Build | Direction | Restart to saved result | Peak MiB | Client CPU seconds | First frame | Dispatch p95 | Frame p95 / max | Frames over 100 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Earlier | Upload | 132.76 s | 1,296.5 | 395.73 | 81.5 ms | 1.8 ms | 18.2 / 33.5 ms | 0 of 662 |
| Revised | Upload | 116.16 s | 1,019.3 | 368.78 | 80.1 ms | 1.3 ms | 15.2 / 26.5 ms | 0 of 580 |
| Earlier | Download | 107.17 s | 1,497.8 | 310.95 | 89.1 ms | 1.0 ms | 14.1 / 28.5 ms | 0 of 535 |
| Revised | Download | 118.09 s | 1,129.5 | 327.21 | 98.4 ms | 1.0 ms | 14.4 / 26.0 ms | 0 of 589 |

The revised build used 277 MiB less peak resident memory uploading and 368 MiB less downloading in these runs. The upload completed 16.60 seconds sooner and the download 10.92 seconds later. The results reflect different machine load, memory pressure and progress when the interruption happened. Use the [paired startup trials](#memory-during-flat-queue-restoration) to compare memory under a fixed history. Use [transfer measurements](benchmarks.md) for separate payload timings.

### Additional recovery runs on December 28

Each row below is one additional run of the flat, one-million-file, 16-worker restart test. The identifiers are prefixes of the optimized binaries' SHA-256 values. The first pair included background page loading. The next pair also included grouped recovery checks. Both builds predate the text layout cache. All four runs matched every destination and all 1,954 history pages in each direction.

| Binary | Direction | Restart to saved result | Peak MiB | Client CPU seconds | First frame | Dispatch p95 | Frame p95 / max | Frames over 100 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `71853d24fa34` | Upload | 125.40 s | 1,019.0 | 387.55 | 82.2 ms | 1.7 ms | 17.4 / 25.9 ms | 0 of 625 |
| `71853d24fa34` | Download | 163.90 s | 1,030.3 | 357.42 | 97.3 ms | 1.0 ms | 17.2 / 33.8 ms | 0 of 818 |
| `4ad47800bcd9` | Upload | 109.18 s | 1,124.9 | 359.37 | 106.8 ms | 1.3 ms | 13.6 / 194.1 ms | 1 of 545 |
| `4ad47800bcd9` | Download | 115.65 s | 1,240.2 | 304.88 | 100.4 ms | 1.0 ms | 11.7 / 18.9 ms | 0 of 577 |

The 194 ms sample included 188 ms before dispatch. The largest difference in elapsed time was between the two downloads. Workload scheduling, storage and connection turnover varied during these trials. A restart can also repeat work performed after the last checkpoint.

The integrated build `92484f0ea069` repeated the same flat test with **1,000,000 files in each direction**. Each desktop was killed at 1,955 checkpoint pages and relaunched with Resume. We verified all one million names, file contents and saved outcomes per direction. The upload history used 277.6 MiB and the download history used 281.5 MiB, each in 1,954 pages.

| Direction | Restart to saved result | Peak MiB | Client CPU seconds | First frame | Dispatch p95 / max | Frame p95 / max | Frames over 100 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Upload | 103.64 s | 1,123.8 | 353.08 | 152.0 ms | 1.1 / 1.7 ms | 9.1 / 11.3 ms | 0 / 517 |
| Download | 104.04 s | 1,231.4 | 301.64 | 231.5 ms | 1.0 / 1.1 ms | 8.2 / 10.5 ms | 0 / 518 |

This is one trial per direction on a local loopback server. Time excludes the original process before interruption and the harness's subsequent verification. Some files were already transferred at restart. Frames were sampled every 200 ms, so a shorter stall between samples could escape detection.

The nested-folder test used 100,000 files, 16 workers and build `1e2b4cb84f93`. It stopped after 59 checkpoint pages on upload and 69 on download. Both restarted transfers matched every file and wrote 196 history pages (15.0 MiB). These times include only work after restart. UI samples were 200 ms apart.

| Direction | Restart to saved result | Peak MiB | Client CPU seconds | First frame | Dispatch p95 / max | Frame p95 / max | Frames over 100 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Upload | 5.37 s | 91.6 | 24.63 | 80.4 ms | 1.5 / 2.5 ms | 5.6 / 5.8 ms | 0 / 26 |
| Download | 3.57 s | 107.9 | 17.20 | 78.4 ms | 1.1 / 1.1 ms | 5.8 / 5.8 ms | 0 / 17 |

### December 28 · Recovery with the revised file panes

Build `d866ae39195d` completed the flat queue test with 16 workers and one million files in each direction. Each run was interrupted after 1,955 checkpoint pages. After restart the test compared every destination name and byte, checked each saved outcome and verified 1,954 history pages per direction. Upload history used 277.6 MiB and download history used 281.5 MiB.

| Direction | Restart to saved result | Peak MiB | Client CPU seconds | First frame | Dispatch p95 / max | Frame p95 / max | Frames over 100 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Upload | 186.57 s | 896.6 | 349.24 | 134.6 ms | 2.1 / 8.9 ms | 11.2 / 29.0 ms | 0 / 927 |
| Download | 120.52 s | 1,124.0 | 322.99 | 101.0 ms | 1.2 / 4.3 ms | 6.9 / 19.3 ms | 0 / 601 |

Both runs took longer and used less peak resident memory than the earlier `92484f0ea069` runs. Other builds and local tests shared the host during this run. The timer excludes work before interruption and the harness's final verification. These are recovery checks with different machine loads, so they cannot establish a throughput change. The UI probe sampled the desktop every 200 ms.

### Painting the desktop while transfers run

A release-mode comparison timed the full dashboard paint with two visible file lists, a transfer queue, Unicode filenames and a changing status line. Six pairs alternated the order of 24 cached and 24 uncached paints on one logical CPU per workload. Each pair compared the final pixels. The times below are medians of the mean per-frame times for each group. This measures drawing into a Cairo surface and excludes SDL display time, event handling and file transfers.

| Desktop | Activity | Uncached | Reuse matching text layouts |
| --- | --- | ---: | ---: |
| 1280 × 900 | Update status | 3.50 ms | 1.86 ms |
| 1280 × 900 | Scroll both panes and queue | 3.85 ms | 2.19 ms |
| 2560 × 970 | Update status | 4.05 ms | 2.19 ms |
| 2560 × 970 | Scroll both panes and queue | 4.24 ms | 2.57 ms |

```sh
MIFTP_LARGE_TESTS=1 blood --frozen test --release --show-output -k 'Measure desktop paints'
```

A separate stress test requested a redraw every 50 ms using the dummy SDL video driver, software rendering and reduced motion. MiFTP, the loopback server and the test shared seven logical CPUs. Each trial restored a 100,000-file upload from a partial checkpoint on tmpfs with 16 simultaneous transfers. The harness verified all names, contents and saved outcomes. The two builds ran in AB, BA, AB order. These trials compare the text cache alone, before the later reduced-motion artwork change.

| Build | Samples over 100 ms | Per-run frame p95 | Seconds after restart |
| --- | ---: | --- | --- |
| Without text cache | 93 of 546 | 189.8, 141.1, 132.7 ms | 8.99, 10.10, 9.90 |
| With text cache | 10 of 560 | 90.7, 74.9, 69.1 ms | 9.87, 8.92, 11.10 |

The worst frame was 358 ms without the cache and 128 ms with it. Transfer times overlapped. To increase the probe rate on a private test run, replace `--ui` with `--ui 50`. The default interval remains 200 ms.

### CPU use in a virtual desktop

The original binary (`c2a69e0f8919`) and a later build (`fa5cf1992477`) ran with the same artwork at 1360 × 810 and 1× scale. MiFTP and a private Xvfb display shared three logical CPUs. Both used SDL's software renderer with GLX disabled. These short tests include MiFTP's X11 framebuffer changes. Each cell reports the median for two launches in reverse order, with 100% representing one fully occupied logical CPU. CPU time covers only MiFTP threads and excludes Xvfb and the input driver.

| Activity | Original | Revised |
| --- | ---: | ---: |
| Focused, butterflies moving | 36.61% | 6.03% |
| Hovering over toolbar buttons, butterflies moving | 55.64% | 12.29% |
| Focused, reduced motion | 0.011% | 0.014% |
| Hovering over toolbar buttons, reduced motion | 51.44% | 8.70% |

The focused interval lasted 2.5 seconds and the hover trial moved between toolbar targets 80 times at 33 ms intervals. Screenshots confirmed motion when enabled and matching reduced-motion artwork. No transfer was active. Native Wayland and hardware-accelerated desktops can differ.

### Removing completed files from a million pending rows

When the queue follows insertion order, MiFTP can compact the affected ranges and move each group of survivors together. Manually reordered lists keep their existing path. Four alternating release pairs ran on one logical CPU. Each run used two warmups and eight measured updates per case. The numbers are medians of the four run medians, including sorting and archiving. Input preparation, verification, rendering and disk writes were outside the timer.

| Completed rows | Previous | Revised |
| --- | ---: | ---: |
| First | 119.48 µs | 120.13 µs |
| Last | 285.69 µs | 0.39 µs |
| Two near the front | 869.99 µs | 140.95 µs |
| First 1,536 | 970.23 µs | 219.24 µs |
| 1,536 from the middle | 1,556.40 µs | 172.47 µs |
| 1,536 scattered, reverse order | 2,201.90 µs | 307.70 µs |
| Manually reordered | 1,381.78 µs | 1,385.99 µs |

All 800 updates preserved the order of survivors and history. Ordered batches of multiple rows finished sooner in every pair. A single completion at the front still moves the remaining rows. The last-row case moves none.

To repeat the update benchmark on one available logical CPU, adjust the CPU number to your machine.

```sh
MIFTP_MILLION_TESTS=1 BLOOD_NO_VERDICT_CACHE=1 taskset -c 10 blood --frozen test --release --show-output -k 'Measure pending row' --timeout 180
```

### Opening one million completed transfers

Six paired launches compared the installed binary `c2a69e0f8919` and `1e2b4cb84f93` on three logical CPUs. The clients read the same synthetic history on tmpfs. We reversed the launch order three times. Median time to the first software frame showing the restored history count fell from 1.62 s to 0.99 s. The first application frame appeared after 199 and 170 ms respectively. Median peak RSS fell from 619.3 to 453.7 MiB. A history launch does no network transfers.

### Opening saved queues across versions

Build `48b0d29` wrote a synthetic queue with 500,000 pending, 250,000 successful and 250,000 skipped transfers across 1,954 pages. The revised build paused one transfer in the middle and saved the queue. Both builds restored every row in order with the edit intact. A separate three-window test interrupted the first queue while the second stayed open, then verified all 1,954 live page hashes after reopening the first.

This covers version 1 and 2 queues and the tested transfer fields. Older versions can replace [newer failure messages](desktop.md#pause-resume-and-retry) with generic ones on save.

## Leaving a large directory

When a new folder appears, MiFTP can release the old file list in groups of 32,768 rows between input checks. Both panes share one slot for deferred work. A second large listing displaced before the first finishes still needs immediate cleanup. This limits how many old listings can accumulate.

An isolated Linux experiment compared immediate cleanup with the first implementation of this change. Each of the 18 samples per version and size used worker-created remote entries with long names and an SDL software window at 960 × 640. The test navigated to the parent and checked the highlighted folder. All times below are milliseconds. The first interval includes painting the parent, polling for input and releasing one group. The last column includes all releases and intervening polls.

| Rows | Cleanup | Median first interval | Longest interval | Median total |
| ---: | --- | ---: | ---: | ---: |
| 100,000 | Immediate | 5.10 | 7.60 | 5.10 |
| 100,000 | In groups | 3.73 | 4.86 | 7.36 |
| 1,000,000 | Immediate | 47.61 | 72.83 | 47.61 |
| 1,000,000 | In groups | 2.91 | 12.59 | 46.72 |

At 100,000 entries total cleanup took 2.26 ms longer. Old rows can remain in memory longer. This synthetic test measures desktop responsiveness after a new list arrives. It excludes network, sorting on the worker and physical display latency. The release test also checks that old click targets disappear and the parent selection survives.

~~~sh
MIFTP_MILLION_TESTS=1 BLOOD_NO_VERDICT_CACHE=1 blood --frozen test --release --show-output -k "Remote navigation paints"
~~~

## Adjusting a selection with Shift

In a million-entry file pane, extending or shrinking a contiguous selection now updates only the names at its edges. Reversing the active column preserves an interval within the files or within the folders. A selection covering every row survives any sort. Other sorts and individual toggles invalidate the saved range. MiFTP also rebuilds the selection in display order if a duplicate name makes the size ambiguous.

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

### Reversing the current column

Clicking the active column again reverses the folders and files separately. MiFTP keeps folders first and locates the focus and Shift anchor by name. Adjacent duplicate names trigger the original stable sort so that equal rows retain their order.

Six alternating pairs on one Linux CPU core compared the full sort with this change alone in Blood 0.0.23 release tests. Each run switched a pane of 100,000 synthetic entries to descending order and back. The medians include both directions, with 12 samples per column per build. The timer excludes the initial sort, directory reads, event delivery and drawing.

| Active column | Full sort | Reverse each group |
| --- | ---: | ---: |
| Name | 24.30 ms | 0.76 ms |
| Type | 43.28 ms | 0.78 ms |
| Size | 20.59 ms | 0.70 ms |
| Modified | 26.30 ms | 0.72 ms |
| Permissions | 27.38 ms | 0.69 ms |

The test thread allocated 128 bytes per reversal, down from 4.8 MB for type and 0.8 MB for each other column. The test checks every adjacent pair, the focused name, the Shift anchor and the selected names. To repeat it, run the following in both versions with the same tests in `src/sol_compare_tests.blood`.

~~~sh
blood check
BLOOD_NO_VERDICT_CACHE=1 MIFTP_LARGE_TESTS=1 blood --frozen test --release --show-output -k "Reversing a file column"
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

### Repeated settings and changing timestamps

Each paired run saved 100,000 synthetic rows with long names and a distinct modification time on every row. The filtered runs excluded `*.rej;*.bak` and `.cache`. History included both completed and skipped files. Every trial reopened the queue and checked the full decoded state. Median results from five release runs per version on three logical CPUs in Linux follow. The baseline already used compact rows and the earlier page writer. The updated version shared the common filter fields while writing a page, wrote source timestamps directly and reused the same writer for completed history.

| Saved rows | Save time before → after | Heap allocations before → after | Page bytes before → after |
| --- | ---: | ---: | ---: |
| Active | 51.6 → 47.3 ms | 106,348 → 6,348 | 39,563,369 → 37,763,369 |
| History | 62.0 → 42.8 ms | 305,949 → 6,145 | 35,663,369 → 33,863,369 |
| Active with filters | 137.7 → 55.8 ms | 205,564 → 6,152 | 70,663,369 → 46,363,369 |
| History with filters | 135.7 → 51.7 ms | 205,361 → 5,949 | 68,163,369 → 42,463,369 |

The byte counts exclude the manifest. Allocation counts measure the save only. Time to load unfiltered active rows was unchanged at 110 ms. Loading filtered history took 121 ms, down from 162 ms. A separate compatibility check wrote 4,097 pending and 4,097 completed transfers with both `48b0d29` and the revised source. Both readers recovered the same accounts, paths, transfer settings, filters and source metadata from each writer.

~~~sh
MIFTP_LARGE_TESTS=1 BLOOD_NO_VERDICT_CACHE=1 blood --frozen test --release --show-output --timeout 180 -k 'Profile flat queue saves'
~~~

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

### Memory during flat queue restoration

The first layout change took a plain transfer row from 528 to 472 bytes on 64-bit Linux. Rows with exclusions, a sync plan or pending scan directories allocate a separate record for those details. Transfer rates stay numeric until the desktop needs to display them.

Four pairs of `--opt 3` builds restored 150,000 completed transfers from 293 pages with the SDL dummy driver. The baseline (`f17dfef7052e`, SHA-256 prefix) included the queue editing improvements on `48b0d29`. The second build (`14e5588db186`) also used smaller rows and reserved space for batches of completed transfers. The order alternated on three CPU cores. Peak resident memory fell in every pair, from a median 136.6 to 128.6 MiB. The exact history count appeared after 385.1 and 371.4 ms at the median. The initial dashboard showed after 112.0 and 108.8 ms, with overlapping ranges. This test covers startup with saved history. Active transfers can hold live and completed rows simultaneously.

Use `python3 tests/queue_startup_test.py --files 150000 --require-loading --scratch "$PWD/build/.blood" ./before ./after ./after ./before` twice to repeat the comparison.

In a separate one-million-row check on December 28, four paired launches restored the same 1,954 history pages with the artwork present. Median time to the restored count fell from 1,582 to 1,347 ms and peak client memory from 615 to 562 MiB. The median first frame took 107 and 102 ms respectively, including one 1,072 ms start on the earlier build. All eight launches showed a loading frame before the saved count. This test uses completed history and no network traffic. The [crash recovery test](#one-million-recovered-files-with-lighter-queue-entries) covers a live queue. The respective executable SHA-256 prefixes were `c2a69e0f8919` and `a3b525ca89d3`.

~~~sh
python3 tests/queue_startup_test.py --files 1000000 --require-loading ./before ./after ./after ./before ./after ./before ./before ./after
~~~

The next build (`6b6cb42259d2`) trimmed rows to 352 bytes by keeping page metadata and large folder searches out of ordinary rows and storing protocol, filename encoding and source details compactly. The saved format still uses the original names. Four paired runs of the million-row command above compared it directly with `48b0d29`. The median peak fell from 619 to 453 MiB. Time to see the full count fell from 2,342 to 1,812 ms, with the first frame at 94 and 93 ms. This host was busier than in the previous trial. Compare builds within the same run.

### Loading two pages per task

On December 28, six paired launches restored the same million completed rows on three Linux logical CPUs. With the smaller rows and batched decoding, the median time to the exact count fell **42%**, from 1,428 to 823 ms. Peak resident memory fell **27%**, from 618 to 452 MiB. The first loading frame appeared in 79 and 80 ms. The two optimized binaries were `48b0d29` (`c2a69e0f8919`) and `52662b6080f8`. This measures a saved history on local memory-backed storage. Transfer speed and disk latency are separate.

When at least 128 pages are saved and enough workers are available, up to two helpers read, verify and decode file rows alongside the main recovery worker. Each helper reads at most 512 KiB of input at a time. These input limits exclude decoded objects, the main worker and the restored history. Pages with folder inventories and oversized pages use the main recovery path. The loader merges results in the original order and publishes the queue only after validating every page.

~~~sh
python3 tests/queue_startup_test.py --files 1000000 --require-loading \
  ./before ./after ./after ./before ./after ./before \
  ./before ./after ./before ./after ./after ./before
~~~

A separate compatibility check used 65,537 pending and 65,537 completed records, including mixed protocols, filename encodings, filters and timestamps. The `48b0d29` reader and the revised reader each loaded both writers’ queues and matched every decoded record. Manifest and page bytes fell from 69.1 to 48.4 MiB on that fixture. The version 2 format is unchanged.

### Searching the transfer history

The client reuses the set of matching rows when you extend a literal search. In a synthetic history of one million transfers, extending `777` to `7777` took 301–368 ms in the earlier build and about 1 ms with `476d2bf`. This measures filtering after the previous results were available. An unrelated query still requires a fresh search.

Six navigation events with a `*.txt` filter over 100,000 history entries took 5.57 ms at the median before `476d2bf` and 3.69 ms after. The 95th percentile fell from 21.47 to 11.39 ms. Each build ran 400 trials, alternating on a single CPU. This includes keyboard handling, list painting and the queue bar.

Four paired runs with one million entries compared fresh searches before and after `96df006`. The median elapsed time went from 191 to 96 ms for `*.zip`, 208 to 90 ms for `1???.txt` and 215 to 128 ms for `*9999*.txt`. A broad `*.txt` search changed little at 129 versus 128 ms. These tests used synthetic ASCII filenames. A large folder, non-ASCII names and the number of matches can all affect search time.

### Updating filters while files move through the queue

A release test simulated one million desktop rows, 500,000 already completed and 16 active. Each sample finished one file and started another. The table compares medians across ten alternating pairs on a single logical CPU. Each time covers **six updates** of the meters and filters. It excludes drawing and network traffic.

| Filter | Discovery in progress, 4,096 more rows exposed | All meters exposed |
| --- | ---: | ---: |
| Waiting with `*.txt` | 181.4 → 37.1 ms | 286.5 → 103.6 ms |
| Active | 3.77 → 1.03 ms | 113.3 → 92.4 ms |
| All states with `*.txt` | 25.0 → 33.9 ms | 114.6 → 98.8 ms |
| No filter | 4.64 → 1.69 ms | 81.0 → 79.5 ms |

The Waiting filter now removes matching flat files as they start, keeping their actual queue positions. In the first row, cumulative Blood allocations over all six updates including paint fell from 403,462,480 to 16,816 bytes in both phases. This counter measures allocation traffic. It excludes native rendering and does not describe peak memory. The static text filter during discovery was slower in this set of runs. User reorders, folder changes and filter edits may require a longer scan.

### Selecting and reprioritizing files

On one million live rows, a warmed sequence of six Ctrl clicks took 74.18 ms before and 3.66 µs after caching short selections. Four short Shift extensions took 43.51 ms and 0.78 µs. These are five-pair release medians for selection logic alone. A single waiting batch already stored its marks compactly. Its Ctrl sequence rose from 0.31 to 1.92 µs. Longer selections and structural changes can still trigger a full walk.

A separate five-pair comparison changed the priority of five paths out of one million in a single waiting batch. Reusing the larger partition's vectors cut median time from 13.31 to 5.38 ms. Cumulative allocation across the edit sequence fell from 50,333,056 to 1,184 bytes. The retained vectors can still hold spare capacity.

The following isolated measurements require enough memory for the synthetic queues. Run each against the same test harness on both builds.

~~~sh
MIFTP_MILLION_TESTS=1 BLOOD_NO_VERDICT_CACHE=1 blood test --release --show-output -k 'Measure filtered samples' --timeout 180
MIFTP_MILLION_TESTS=1 BLOOD_NO_VERDICT_CACHE=1 blood test --release --show-output -k 'Measure desktop queue edits' --timeout 180
~~~

### Editing large queues

When a single transfer is selected in history, Delete and Retry Selected now remove it in place. Pausing or changing the priority of offline transfers also keeps their rows in place. The table compares release builds with `2dd4b72` on synthetic lists of 100,000 transfers. Allocation totals count bytes requested during the command, including any storage released before it returns.

| Action | Median time before → after | Allocated bytes before → after |
| --- | ---: | ---: |
| Delete the middle failure | 43.19 → 1.83 ms | 138,411,008 → 0 |
| Retry the middle failure while disconnected | 37.52 → 1.94 ms | 138,417,784 → 6,776 |
| Pause the middle third of offline rows and set High priority | 70.91 → 0.25 ms | 276,822,016 → 0 |

The history tests used six pairs on one CPU with alternating build order. Three expanded folders checked row positions after removal. The offline tests used six runs per build in separate groups. Timings cover the handlers and exclude drawing, saving the queue and network transfers. Reproduce the current measurements with `MIFTP_LARGE_TESTS=1 BLOOD_NO_VERDICT_CACHE=1 blood --frozen test --release --show-output -k "Sparse history actions" -k "Offline pauses and priorities"`.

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
