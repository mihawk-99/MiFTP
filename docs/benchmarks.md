<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# FTP transfer measurements

See the [SFTP measurements](sftp-benchmarks.md) for encrypted transfers over SSH.

## Compare two builds

Save the output from one driver invocation per file. Use distinct executable basenames. For example, this records three rounds for each direction on a simulated 100 ms route.

```sh
python3 tests/ftp_clients_test.py ./miftp-previous ./miftp --cc bbr --link routed \
  --size 268435467 --runs 3 --timeout 93 > transfers.jsonl
python3 tests/benchmark_report.py --baseline miftp-previous --candidate miftp transfers.jsonl
```

The [report](../tests/benchmark_report.py) compares each round by number. Positive savings mean the candidate finished sooner. It reports the median of the time differences and the median of the percentage saved in each pair. These can differ from a percentage calculated from the two client medians. The nearest-rank 95th percentile appears only with 20 or more observations.

Use the same report on output from [the desktop driver](../tests/performance_test.py). The CLI clock includes launch through exit. The connected desktop clock uses `ready_s` from the transfer shortcut until the destination has its expected files and times. Queue completion uses a separate clock. Each workload, direction, set of worker limits, platform and input file stays separate.

For older logs, supply `--runs N` with the original planned round count. Missing round IDs or verification counts remain unscored. A failed, incomplete, duplicated or mismatched round prevents a paired comparison for that workload. The report displays timings with missing timestamp or content evidence separately and returns status 1 for any unscored comparison. Use `--json` for machine-readable output.

## December 29 · Checked transfers and one-file startup

We found that the setup shortcut in [ea2be63](https://github.com/mihawk-99/MiFTP/commit/ea2be63e04f8d96c341c2369510c1d2249462d62) could miss conflicting file information and follow a symbolic link. That build was never published. The timings under “Startup and transfers on high-latency connections” below are historical. The current code checks fresh directory views and uses a separate check before publishing a new file. FTP still cannot guarantee an atomic replacement if another client changes a name between the last check and the rename.

These Linux tests isolate individual changes during development. They use generated files in private networks. Times below describe the named builds and conditions. They do not predict real internet speeds.

| Workload | Earlier measurement | With the change |
| --- | ---: | ---: |
| 100,000 files of 1 KiB, new folder, eight workers, 1 ms route | 72.324 s | 66.926 s |
| 512 MiB plus 11 bytes, open desktop, existing siblings, 200 ms BBR route | 9.881 s | 9.569 s |
| Linux one-file program, print version and exit | 202.5 ms | 94.5 ms |
| Linux one-file program, print help and exit | 206.2 ms | 92.6 ms |

The folder test compared executable hashes starting with `6f77bedbc0a6` and `8cc51af0ec59`. Three alternating pairs all favored the change. Each run preserved all 100,000 SHA-256 digests and modification times with one final directory rename. The simulated gigabit route measured 1.025–1.056 ms. The one-minute target remains open.

A separate validation of the integrated executable (`1a765d195071`) took **94.861 s** with a measured 1.302 ms round trip. All 100,000 hashes and times matched, with exactly 100,000 stores, 100,000 timestamp updates and one folder rename. We excluded the interrupted comparison from the rankings. One leg measured 1.807 ms and the next failed calibration at 4.161 ms before sending data.

For the populated folder, the WAN build finished sooner in two of three rounds against the earlier MiFTP build. FileZilla took 10.350 s and RustFXP took 9.582 s by median. The 13 ms difference from RustFXP is too small to call a lead. Each client used one data connection. The configured ceiling was eight for FileZilla and MiFTP, while RustFXP used its quick-transfer setting. The measured idle round trip was 204.131 ms on a 1 Gbit/s link. A separate CUBIC run measured 227.825 ms on the nominal 200 ms route, outside our tolerance for ranking.

The launch test rotated 24 warm-cache runs per option with the same application and libraries. The new Zstandard package used 33,536,224 bytes, down from 34,928,792 bytes with zlib. Process launch through exit includes extraction and cleanup. It does not measure the first interactive desktop frame. See the [million-row queue tests](scale.md) for live interaction measurements.

```sh
python3 tests/ftp_clients_test.py ./old ./candidate --link ethernet --workers 8 --direction upload \
  --batch-folders --size 1024 --timeout 460 --files 100000 --runs 3 > bulk.jsonl
python3 tests/benchmark_report.py --baseline old --candidate candidate bulk.jsonl
python3 tests/performance_test.py ./old ./candidate --action --case large-file --direction upload \
  --large-mib 512 --workers 8 --fixed-cc bbr --link distant --probe-rtt --populated \
  --filezilla-plain --rustfxp /path/to/rustFXP --runs 3
python3 tests/portable_bench.py --option version --runs 24 ./previous-pack ./new-pack
```

## December 29 · Startup and transfers on high-latency connections

On a simulated 100 ms route, grouping independent requests cut about **0.9 seconds off an upload** and **0.8 seconds off a download** of a 256 MiB file. The savings came from fewer waits during login, file inspection and publication. For example, in the BBR upload the data phase took 3.266 s with the change and 3.267 s without it.

### Starting with a disconnected client

The wider comparison used a development build with grouped requests. Each time below is the median of three fresh command-line invocations, in seconds. Timing starts before the process launches and ends after exit. The [comparison driver](../tests/ftp_clients_test.py) alternated launch order, checked both copies against the original SHA-256 digest and counted matching modification times. All 150 transfers passed the content checks. A dash means the test used that client only for downloads.

| Client | BBR upload | BBR download | CUBIC upload | CUBIC download | File time preserved |
|---|---:|---:|---:|---:|---|
| MiFTP, grouped requests | 4.698 | 4.107 | 4.774 | **4.623** | Both |
| MiFTP [31d2b7d](https://github.com/mihawk-99/MiFTP/commit/31d2b7dd360870d3bb7793150b657b7aa2f16969) | 5.602 | 4.892 | 5.671 | 5.422 | Both |
| lftp | 4.782 | 4.791 | 5.343 | 5.355 | Both |
| NcFTP | 4.775 | 4.670 | 5.333 | 5.242 | Both |
| rclone | 5.021 | 5.245 | 5.591 | 11.488 | Both |
| tnftp | 4.372 | 4.470 | 4.931 | 5.044 | Download |
| curl | 4.193 | 4.181 | 4.786 | 4.748 | Neither |
| BusyBox | **4.170** | 4.169 | **4.739** | 4.742 | Neither |
| GNU ftp | 4.271 | 4.169 | 4.838 | 4.745 | Neither |
| Python ftplib | 4.195 | **4.095** | 4.767 | 4.642 | Neither |
| KIO | 6.719 | 6.226 | 7.285 | 6.942 | Neither |
| Wget | — | 4.281 | — | 4.848 | No |
| aria2c | — | 5.143 | — | 10.168 | Yes |
| lftp pget | — | 5.040 | — | 5.456 | Yes |

The comparison used plain FTP, a new name at the server root and 256 MiB plus 11 bytes. Each private loopback network had a 1 Gbit/s limit, 1500-byte MTU and a route locked to one TCP algorithm. The client and pyftpdlib 2.0.1 ran on the same Linux x86-64 machine. The results reflect the options the driver used. Timestamps, temporary names and publication checks vary by client. Small differences can disappear between runs.

After adding the compatibility checks, we paired the final build with 31d2b7d again while other builds and tests shared the machine. The new build finished sooner in **11 of 12 pairs**. All 24 files matched their original bytes and times. One BBR upload took 5.759 s against the earlier build’s 5.723 s.

| Final comparison | 31d2b7d median | Updated median | Less time |
|---|---:|---:|---:|
| BBR upload | 5.900 s | 4.815 s | 18.4% |
| BBR download | 5.030 s | 4.156 s | 17.4% |
| CUBIC upload | 6.040 s | 4.934 s | 18.3% |
| CUBIC download | 5.495 s | 4.627 s | 15.8% |

### Folders and connected desktops

- With 256 files of 1 KiB each on a 40 ms, 100 Mbit/s route, the new command-line client downloaded the folder in **4.570 s**. The previous build took **4.922 s** and rclone took **4.821 s**. All three preserved every modification time. MiFTP's grouped upload took **6.375 s**, down from **6.475 s**.
- With an open desktop connection, a 64 MiB download on the 100 ms BBR route finished in **1.888 s** with grouped requests, **2.090 s** with the previous build and **1.984 s** with RustFXP 0.1.4 Quick. Times run from the keyboard action until the file is ready. MiFTP still checks both the selected entry and its parent listing.
- As a baseline on a second server, the previous build and FileZilla 3.72.1 transferred a single 256 MiB file to and from ftpsrv on the 100 ms BBR route. MiFTP took **5.029 s up** and **4.464 s down**. FileZilla took **6.202 s up** and **6.487 s down**. This server supports multiple streams per file. The grouped login change leaves its connection sequence unchanged.

These are medians of three trials per cell. The desktop and folder comparisons used development builds with the corresponding changes enabled. They exclude time spent setting up the simulated network. Results on real networks, other servers and other operating systems can differ.

### One-file Linux startup

Using the same application and libraries in both packages, the parallel launcher reduced median time to print the version from **321 ms to 129 ms** over 21 runs per package. The package grew from 34,850,968 to 34,904,216 bytes. The application and test server shared four physical CPU cores and their SMT siblings. The driver rotated the two packages and a raw executable after one warm-up per build.

With the same packages, a 1 MiB file plus 11 bytes on the 1 ms Ethernet profile took **170 ms to upload** and **160 ms to download**, including startup. The earlier launcher took **367 ms** and **355 ms** respectively. Each time is the median of 11 verified runs. These are launch and transfer times together.

### Reproduce the high-latency checks

Use separate basenames for the current and previous binaries. The TCP profiles require the corresponding algorithms to be enabled on the test host.

```sh
for cc in bbr cubic
do
  python3 tests/ftp_clients_test.py ./miftp ./miftp-31d2b7d curl lftp ncftp \
    ftplib rclone busybox ftp tnftp wget aria2c lftp-pget kio \
    --cc "$cc" --link routed --size 268435467 --runs 3 --timeout 93
done

python3 tests/ftp_clients_test.py ./miftp ./miftp-31d2b7d rclone \
  --files 256 --size 1024 --direction download --link broadband --runs 3

python3 tests/performance_test.py --action --case large-file --large-mib 64 \
  --link routed --fixed-cc bbr --direction download --runs 3 --no-filezilla \
  --rustfxp /path/to/rustFXP ./miftp ./miftp-31d2b7d
```

The comparison driver can also run Windows executables under Wine. Give it a directory containing `miftp.exe` and a portable WinSCP directory with `WinSCP.com` and `WinSCP.exe`. It starts a fresh Wine profile and private display outside each time measurement. Wine results should be reported separately from native Windows results.

```sh
python3 tests/ftp_clients_test.py ./windows-build winscp --wine --winscp /path/to/WinSCP \
  --files 16 --size 8177 --link broadband --batch-folders --runs 1
```

## December 29 · Publishing a new folder of small files

MiFTP can upload a new folder to a temporary name, check the finished inventory, then publish it with one rename. This is automatic for eligible desktop jobs. For a command-line upload, use [`--batch-folders`](linux.md). The usual command-line mode continues to publish one file at a time.

### 100,000 files, 1 KiB each

On the simulated 1 ms, 1 Gbit/s route, the grouped upload took **45% less time** than the previous per-file mode and **6.7% less time** than lftp by median elapsed time. It finished first in all three rounds. All clients preserved every modification time. A separate restart test checked a desktop queue interrupted after 50,000 completed uploads.

| Command-line client | Round 1 | Round 2 | Round 3 | Median | Peak active transfers |
|---|---:|---:|---:|---:|---:|
| MiFTP with `--batch-folders` | 70.11 s | 74.56 s | 74.61 s | **74.56 s** | 8 |
| lftp 4.9.3, parallel mirror | 78.36 s | 83.98 s | 79.94 s | 79.94 s | 8 |
| [MiFTP 2e36c8b](https://github.com/mihawk-99/MiFTP/commit/2e36c8b18e0893468fa1d456ca2dbc4ecba53142), per file | 136.75 s | 135.83 s | 138.01 s | 136.75 s | 8 |

The transfer settings matter. MiFTP issued one final folder rename instead of 100,000 individual renames. lftp wrote straight to the destination. Both approaches used one data transfer for each file. The grouped upload still checked the source, the temporary folder, each new name and the final inventory. A late reply or a change in the destination can require extra checks.

### Desktop, 300 files of 8 KiB each

From an already connected Linux desktop on the simulated 40 ms, 100 Mbit/s route, MiFTP reduced the median upload time by **35%**. The download times of the two MiFTP builds were within 5 ms of each other.

| Desktop client | Upload | Download |
|---|---:|---:|
| MiFTP | **6.81 s** | 5.19 s |
| FileZilla 3.72.1 | 6.95 s | 5.33 s |
| MiFTP 2e36c8b | 10.47 s | 5.19 s |

Each cell is the median of three trials with up to eight simultaneous transfers. We used `ready_s`, from the keyboard command until all final names, sizes and modification times were visible. The driver checks every 20 ms. A server can finish writing its socket before the last bytes reach the PC, so the server's send time alone can understate download time.

We repeated the same 300-file desktop action on the 1 ms, 1 Gbit/s route, including a comparison with a single active transfer. The server recorded the number of data sessions used in each run.

| Desktop client | One session, upload | One session, download | Eight sessions, upload | Eight sessions, download |
|---|---:|---:|---:|---:|
| MiFTP | **1.252 s** | **1.109 s** | **0.377 s** | **0.212 s** |
| FileZilla 3.72.1 | 1.736 s | 1.330 s | 0.436 s | 0.354 s |
| RustFXP 0.1.4 Quick | 36.125 s | 36.045 s | — | — |

The Quick profile used one session. We ran it alongside the eight-session trials and then repeated MiFTP and FileZilla with one session each. RustFXP logged in as a guest with the same file permissions and a private folder. Each value is the median of three runs. This comparison measures how each client handles many short transfers on this server. For single files, see [the large upload results](#december-29--uploading-to-an-empty-folder).

### Seven command-line clients, 256 files of 1 KiB each

The simulated route had a 40 ms round trip and a 100 Mbit/s limit. MiFTP finished the upload **14% sooner** than lftp. On download the gap between rclone and MiFTP was just 32 ms. Three runs are too few to take a small difference like that as a dependable lead.

| Client | Upload | Download | Times kept on upload / download |
|---|---:|---:|---:|
| MiFTP with grouped uploads | **6.468 s** | 4.889 s | 256 / 256 |
| lftp 4.9.3 | 7.531 s | 4.986 s | 256 / 256 |
| curl 8.24.0 | 14.644 s | 5.488 s | 0 / 0 |
| rclone 1.76.1 | 15.360 s | **4.857 s** | 256 / 256 |
| GNU ftp 2.8 | 41.637 s | 31.351 s | 0 / 0 |
| tnftp 20260211 | 41.692 s | 52.079 s | 0 / 256 |
| NcFTP 3.3.0 | 52.383 s | 42.452 s | 256 / 256 |

Each cell is the median of three fresh invocations. Where supported, the driver requested eight parallel transfers. GNU ftp, tnftp and the NcFTP tools transferred one file at a time. The last column counts matching modification times to the second with the listed commands. Other options can change that behavior. All 42 transfers of the full folder passed the byte checks.

### Reproduce the comparisons

The [command-line driver](../tests/ftp_clients_test.py) starts each client with a fresh profile and includes startup, login, transfer, publication and exit. Outside the timer, it checks both file trees, compares each file against the original SHA-256 digest and counts matching timestamps. An incomplete or incorrect transfer gets no time. The [desktop driver](../tests/performance_test.py) uses a private display, verifies the files and also supports RustFXP 0.1.4 with `--rustfxp /path/to/rustFXP` for plain FTP desktop actions.

These tests used optimized Linux x86-64 binaries, a Ryzen 7 5700X3D and pyftpdlib 2.0.1 inside isolated loopback networks with a 1500-byte MTU. The 100,000-file and 40 ms desktop runs used four physical cores. The 1 ms desktop trials and the smaller CLI comparison used two. Other tests ran on separate cores. Each comparison rotated the launch order and ran one client at a time. The measurements include the local server's processing overhead. The 100,000-file driver was interrupted after four results and resumed in the same order. The table includes all nine completed runs. The 1 ms desktop build also included a timing fix for Turbo connections. These comparisons used standard FTP. Real disks, competing traffic and server implementations can change the order.

```sh
python3 tests/ftp_clients_test.py ./miftp lftp ./miftp-2e36c8b \
  --batch-client miftp --direction upload --files 100000 --size 1024 \
  --link ethernet --workers 8 --runs 3 --timeout 460

python3 tests/ftp_clients_test.py ./miftp lftp rclone curl ncftp ftp tnftp \
  --batch-client miftp --files 256 --size 1024 --link broadband \
  --workers 8 --runs 3 --timeout 155

python3 tests/performance_test.py --action --case small --link broadband \
  --filezilla-plain --workers 8 --runs 3 ./miftp ./miftp-2e36c8b

python3 tests/performance_test.py --action --case small --link ethernet \
  --filezilla-plain --workers 8 --runs 3 ./miftp --rustfxp /path/to/rustFXP

python3 tests/performance_test.py --action --case small --link ethernet \
  --filezilla-plain --workers 1 --runs 3 ./miftp
```

## December 29 · Uploading to an empty folder

From an already connected Linux desktop, MiFTP finished before RustFXP in **11 of 12** uploads and before FileZilla in **12 of 12**. Each row shows median time from the transfer shortcut until the final file had the expected name, length and modification time. Lower is faster.

| Upload and simulated route | MiFTP | RustFXP 0.1.4 | FileZilla 3.72.1 | MiFTP ahead of RustFXP | MiFTP ahead of FileZilla |
|---|---:|---:|---:|---:|---:|
| 128 MiB in a folder · 40 ms · 100 Mbit/s · loopback MTU | **11.351 s** | 11.487 s | 11.745 s | 3 of 3 | 3 of 3 |
| 128 MiB in a folder · 40 ms · 100 Mbit/s · MTU 1500 | **11.729 s** | 11.912 s | 12.474 s | 3 of 3 | 3 of 3 |
| 1 GiB file · 100 ms · 1 Gbit/s · MTU 1500 | **10.767 s** | 10.970 s | 11.208 s | 2 of 3 | 3 of 3 |
| 256 MiB file · 200 ms · 1 Gbit/s · MTU 1500 | **6.246 s** | 6.827 s | 7.429 s | 3 of 3 | 3 of 3 |

MiFTP can now check an empty destination and prepare the data connection together. It still waits for a confirmed folder creation and rechecks the temporary file and final name before renaming. A separate four-round comparison with a local build of [preview 500](https://github.com/mihawk-99/MiFTP/commit/0d04336f0947a7566da6fefcd9c749296c7ce0c6) showed setup time on the first route falling from **388 to 148 ms**. That comparison used the upload changes before the final cleanup and filename checks were tightened. The table above uses the finished build.

**Other traffic can see higher delays.** On the 40 ms Ethernet simulation, the earlier four-round comparison reduced upload time from 12.36 to 11.80 seconds. During the upload, the median of the four 95th-percentile delays on a separate TCP echo connection rose from 116 to 478 ms. This Linux host allowed H-TCP. MiFTP can use it on eligible large single-stream uploads with moderate latency. Results depend on the congestion controls available to the socket.

We rotated the three clients through every starting position. Each trial used plain FTP, a fresh profile, an isolated pyftpdlib 2.0.1 server, binary mode and one data stream. MiFTP and FileZilla allowed eight simultaneous files. RustFXP used one slot. Every file had 11 extra bytes. We checked the destination every 2 ms and compared all bytes after timing. These tests cover simulated routes. Physical networks, other operating systems and encrypted protocols can behave differently.

Two earlier folder trials on the 200 ms route stopped after RustFXP requested the folder. The server saw no file data before the first 10-second timeout or the second 45-second timeout. We excluded both incomplete trials, then tested all three clients with the file selected directly. The test did not establish the cause. We also restarted one interrupted 40 ms series and counted only complete rounds.

The [desktop benchmark](../tests/performance_test.py) covers MiFTP and FileZilla with `--action --workers 8 --runs 3 --direction upload --filezilla-plain --probe-rtt`. The folder rows use `--case large` with `--link wan` or `--link broadband`. The individual files use `--case large-file` with `--link routed --large-mib 1024` or `--link distant --large-mib 256`. A local test driver also launched [RustFXP 0.1.4](https://gitlab.com/bobdenard/rustfxp/-/tree/v0.1.4) and used the same anonymous account for all three clients.

In a separate [local recovery test](../tests/folder_upload_test.py), MiFTP resumed a 100,000-file upload after stopping halfway. It read back the first 50,000 files to verify them. The server received exactly 100,000 uploads in total. The test confirmed every file’s contents, timestamp and queue result.

## December 29 · Windows uploads over simulated routes

The Windows x64 build finished first in **26 of 30 pairs** against the source of [preview 499](https://github.com/mihawk-99/MiFTP/commit/fa5e515121bbdd17988d3f463d36cbe270f77fa1). In one stream the median time for a 1 GiB upload fell from **69.37 to 21.59 seconds** on a simulated 100 ms, 1 Gbit/s route. Both 100 Mbit/s cases were about a tenth of a second slower. **These are Wine results.** The network stack, storage and link simulation ran on Linux. Native Windows and Wi-Fi performance still need separate checks.

MiFTP now estimates how much data to keep in flight from sustained writes and the shorter of two control round trips. It ignores the initial burst into an empty socket. The estimate applies to uncapped, direct passive FTP and FTPS uploads with at least 16 MiB per stream. It can suggest up to 16 MiB for one stream and 8 MiB each for two to four streams. MiFTP skips the extra requests while more than four streams are busy. It also considers the Windows provider’s own recommendation, up to 16 MiB, and leaves larger existing buffers alone.

Each row gives the median of three pairs, alternating launch order. **Parts / limit** shows the number of STOR or PSTOR commands issued and the requested maximum. **Wins** counts pairs where the updated client finished first. The last column shows the median of each run’s 95th percentile round trip for a separate echo probe during the timed upload. Higher numbers mean other traffic waited longer. For example, on the FTPS route the upload took less than half the time and the probe latency more than doubled.

| Server and route | Upload | Parts / limit | Preview 499 | Updated | Wins | p95 before → after |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| ftpsrv · 100 ms · 1 Gbit/s | 256 MiB | 1 / 1 | 19.893 s | **8.025 s** | 3 of 3 | 106 → 105 ms |
| ftpsrv · 40 ms · 100 Mbit/s | 128 MiB | 1 / 1 | **14.234 s** | 14.335 s | 1 of 3 | 119 → 116 ms |
| ftpsrv · 200 ms · 1 Gbit/s | 256 MiB | 1 / 1 | 32.461 s | **15.685 s** | 3 of 3 | 204 → 201 ms |
| ftpsrv · 100 ms · 1 Gbit/s | 1 GiB | 1 / 1 | 69.368 s | **21.592 s** | 3 of 3 | 106 → 101 ms |
| ftpsrv · 100 ms · 1 Gbit/s | 1 GiB | 2 / 4 | 39.765 s | **16.685 s** | 3 of 3 | 106 → 157 ms |
| ftpsrv · 200 ms · 100 Mbit/s | 128 MiB | 2 / 4 | **21.546 s** | 21.643 s | 1 of 3 | 438 → 358 ms |
| ftpsrv · 200 ms · 1 Gbit/s | 256 MiB | 4 / 4 | 13.888 s | **11.029 s** | 3 of 3 | 205 → 309 ms |
| pyftpdlib FTPS · 100 ms · 1 Gbit/s | 256 MiB | 1 / 1 | 18.202 s | **7.638 s** | 3 of 3 | 101 → 223 ms |
| pyftpdlib FTP · 100 ms · 1 Gbit/s | 256 MiB | 1 / 1 | 19.930 s | **6.885 s** | 3 of 3 | 106 → 214 ms |
| pyftpdlib FTP (loss) · 80 ms · 250 Mbit/s | 256 MiB | 1 / 1 | 18.517 s | **12.799 s** | 3 of 3 | 102 → 286 ms |

The timer covers launching the single-file executable, logging in, staging the file, setting its modification time, publishing it and exiting. A new server and Wine profile run in a private network with a 1500-byte MTU for every upload. The binary payload ends with an extra 11 bytes. Retries are disabled. After the timer stops, the fixture compares the SHA-256 and modification time against the original and checks the remote directory for unexpected files.

The 250 Mbit/s route adds 2 ms of jitter and 0.02% random loss. All other routes use fixed delays. Two interrupted test sets were restarted and only complete paired sets are included. The Windows executables’ SHA-256 prefixes were `a75a649e2ed9` and `8438b406ccb5`. See the Linux desktop comparisons with FileZilla below.

### Repeat the Windows upload comparison

Follow the [isolated Wine test setup](packaging.md). Use the same computer and packaged x64 builds for both versions. Alternate their order on each run. `--link` uses a local FTP server by default. Add `--secure` for explicit FTPS or `--ftpsrv` for a Linux ftpsrv build with parallel uploads enabled. Set `FTPSRV_BIN` to its executable path. Omit `--upload-only` to retrieve the finished file and verify the local copy too.

```bash
measure_windows_upload() {
    python3 tests/windows_client_test.py "$WINDOWS_BUILD" --upload-only \
        --link "$1" --large-mib "$2" --streams "$3" "${@:4}"
}

WINDOWS_BUILD=build/windows-x86_64
measure_windows_upload routed 256 1
measure_windows_upload routed 256 1 --secure
measure_windows_upload variable 256 1
measure_windows_upload routed 256 1 --ftpsrv "$FTPSRV_BIN"
measure_windows_upload routed 1024 1 --ftpsrv "$FTPSRV_BIN"
measure_windows_upload routed 1024 4 --ftpsrv "$FTPSRV_BIN"
measure_windows_upload distant 256 1 --ftpsrv "$FTPSRV_BIN"
measure_windows_upload distant 256 4 --ftpsrv "$FTPSRV_BIN"
measure_windows_upload distant-100 128 4 --ftpsrv "$FTPSRV_BIN"
measure_windows_upload broadband 128 1 --ftpsrv "$FTPSRV_BIN"
```

## December 29 · High latency and changing bandwidth

We timed one file from the desktop transfer command until the file appeared under its final name with its expected size and modification time. Each trial used an isolated Linux network, MTU 1500, generated binary data with 11 extra bytes, a fresh folder, eight available workers and the same ftpsrv build as [the earlier trials](#repeat-the-ftpsrv-comparison). The harness checked every byte afterwards and looked for leftover temporary files. Times are medians. A win means MiFTP finished sooner in the same round, with the client order changing between rounds.

| Simulated route | Upload | MiFTP | Preview 498 | FileZilla 3.72.1 | MiFTP ahead of FileZilla |
| --- | ---: | ---: | ---: | ---: | ---: |
| 200 ms · 1 Gbit/s | 1 GiB | **14.76 s** | 23.73 s | 37.91 s | 3 of 3 |
| 200 ms · 1 Gbit/s | 4 GiB | **43.45 s** | — | 140.81 s | 2 of 2 |
| 200 ms · 1 Gbit/s, fixed CUBIC | 1 GiB | **18.68 s** | 23.20 s | 37.91 s | 3 of 3 |
| 100 ms · 1 Gbit/s | 4 GiB | **40.14 s** | — | 71.85 s | 2 of 2 |
| 200 ms · 100 Mbit/s | 256 MiB | **28.50 s** | 29.28 s | 29.57 s | 2 of 3 |
| 100 ms · 1 Gbit/s | 1 GiB | 12.27 s | **12.09 s** | 19.11 s | 3 of 3 |
| 80 ms · 500 → 80 → 500 Mbit/s | 256 MiB | **9.33 s** | 9.81 s | 10.06 s | 3 of 5 |
| 80 ms · 250 Mbit/s with jitter and loss | 256 MiB | 11.47 s | **11.24 s** | 11.76 s | 3 of 4 |
| 40 ms · 100 Mbit/s | 128 MiB | 12.68 s | 12.75 s | **12.10 s** | 0 of 3 |

For one large file and a slow server response, MiFTP can send four parts through separate logins on servers with ftpsrv's parallel write extension. The 4 GiB trials paired MiFTP directly with FileZilla. The 200 ms results were 43.40 and 43.50 seconds for MiFTP, compared with 140.80 and 140.82 for FileZilla. The 1 GiB upload finished 38% sooner than preview 498 at 200 ms. The median round trip under load rose from 200 to 211 ms. With CUBIC fixed, the 1 GiB gain over preview 498 was 19%, and the median loaded round trip rose from 202 to 249 ms. This shortcut requires compatible servers and enough available connections. Ordinary FTP and FTPS servers use a single writer per file.

The 100 Mbit/s route was less decisive. FileZilla recorded the fastest run at 27.10 s. In a separate three-round test of an earlier prototype under the same simulated 200 ms and 100 Mbit/s conditions, FileZilla won all three rounds. The final build's median loaded 95th percentile was 369 ms, compared with 564 ms for preview 498 and 622 ms for FileZilla.

MiFTP also limits how much data it feeds to each Linux socket on this path. During the three-second bandwidth drop, the median of each run's 95th percentile round trip fell from **1,311 to 341 ms**. FileZilla measured 687 ms. FileZilla finished all three 40 ms uploads faster, with a 617 ms response time at the 95th percentile compared with MiFTP's 120 ms. The jitter test used 0.02% packet loss. Its timing varied enough that a lead of a few tenths of a second is inconclusive.

The 4 GiB and 200 ms tests used build `b993faefc2f9`. The other routes used development build `e2ffed15e585` before the final changes to opening connections on routes of at least 150 ms. The baseline used `1796c5b58235` built from the preview 498 source. The fixed CUBIC test locks the Linux TCP algorithm for every client. The other tests allow each application’s normal TCP choices. The hashes are prefixes of each Linux binary's SHA-256. The results describe this test setup. They do not predict a particular Wi-Fi link or a real internet route.

## December 29 · Sending several files one at a time

When you send a second file from the same tab, MiFTP can keep the first connection ready for up to eight seconds. It still checks the destination on the server. On FTP and FTPS, the test server saw **one login for the whole sequence**, down from three in preview 498.

These are three separate uploads from a connected desktop on an isolated **100 ms, 1 Gbit/s** route. Each row gives the median of three runs. We measured from each transfer keystroke to the final name, size and modification time on disk, then added those three times. This excludes the pauses between commands. All files had distinct contents. We checked every byte after the transfer and checked MiFTP's saved queue.

| Server and file sizes | MiFTP | Preview 498 | FileZilla 3.72.1 | MiFTP ahead of FileZilla |
| --- | ---: | ---: | ---: | ---: |
| FTP · 3 × 1 GiB | **33.51 s** | 36.72 s | 35.49 s | 3 of 3 |
| FTPS · 3 × 1 GiB | **34.41 s** | 40.04 s | 36.14 s | 2 of 3 |
| ftpsrv · 3 × 1 GiB | **36.27 s** | 39.00 s | 56.12 s | 3 of 3 |
| FTP · 3 × 32 MiB | 7.38 s | 10.59 s | **5.49 s** | 0 of 3 |
| FTPS · 3 × 32 MiB | 8.17 s | 13.39 s | **6.24 s** | 0 of 3 |
| ftpsrv · 3 × 32 MiB | 9.21 s | 11.91 s | **5.93 s** | 0 of 3 |

FileZilla won every 32 MiB sequence. MiFTP sends to a temporary name and checks it before renaming it. Those extra round trips take a larger share of the time on short uploads. At 32 MiB, the median of the two later FTPS uploads fell from 5.34 to 2.73 seconds per file. FileZilla needed 1.68 seconds. At 1 GiB the same later FTPS uploads took 11.47 seconds on MiFTP and 11.33 seconds on FileZilla. MiFTP gained most of its lead on the first file.

We used eight workers, the same TCP defaults and 11 extra bytes per file to exercise the last partial block. The Linux test builds had SHA-256 prefixes `a6fcd4262d0b` for FTP and FTPS, `30c8e14674cb` for ftpsrv and `1796c5b58235` for the preview 498 source. These were development snapshots of the same-tab changes. The ftpsrv trial predates the final adjustment for high bandwidth-delay products. The ftpsrv server has no login counter in this test.

```sh
compare_sequence() {
    python3 tests/performance_test.py ./previous ./miftp --workers 8 --runs 3 \
        --action --direction upload --link routed --sequence 3 "$@"
}
for size in 32 1024; do
    compare_sequence --case large-file --large-mib "$size" --filezilla-plain
    compare_sequence --case ftps-large-file --large-mib "$size"
    compare_sequence --case large-file --large-mib "$size" --filezilla-plain --ftpsrv "$FTPSRV_BIN"
done
```

Use `active_s` for the totals in the table and `warm_s` for the median of the later commands. The individual times are in `sequence_s`. The end-to-end `ready_s` timer also includes the 1.4-second pause after each of the first two files and the time to select the next file.

## December 29 · Earlier large files on ftpsrv

On a simulated **100 ms, 1 Gbit/s** connection to a server that supports parallel uploads, MiFTP finished a 4 GiB upload in **40.33 seconds**. FileZilla took **71.00 seconds**. Both runs in opposite orders favored MiFTP. This result depends on the server. The standard FTP tests below cover a different server and show much smaller gaps.

MiFTP reused an authenticated connection, started a second login during folder and free space checks, then uploaded two separate parts of one file. It checked the temporary file and the destination again before renaming. Both clients could use up to eight workers. FileZilla used its normal single-file upload. The clock started with the transfer action on an already connected desktop and stopped when the final name, length and modification time were visible. The test also checked every byte and MiFTP’s saved queue outcome.

| Simulated route and transfer | MiFTP | FileZilla 3.72.1 | MiFTP finished first |
| --- | ---: | ---: | ---: |
| 100 ms, 1 Gbit/s · 1 GiB upload | **12.018 s** | 19.127 s | 3 of 3 |
| 100 ms, 1 Gbit/s · 4 GiB upload | **40.329 s** | 70.997 s | 2 of 2 |
| 100 ms, 1 Gbit/s, both using CUBIC · 1 GiB upload | **13.943 s** | 19.102 s | 3 of 3 |
| 80 ms, 500 → 80 → 500 Mbit/s · 256 MiB upload | 9.790 s | **8.773 s** | 0 of 3 |
| 80 ms, 250 Mbit/s, jitter and 0.02% loss · 256 MiB upload | **11.327 s** | 12.115 s | 3 of 4 |
| 40 ms, 100 Mbit/s · 128 MiB upload | 12.675 s | **12.146 s** | 0 of 3 |
| 100 ms, 1 Gbit/s · 256 MiB download | **5.528 s** | 6.540 s | 3 of 3 |

FileZilla finished sooner in every run on the 100 Mbit/s route and when the link slowed to 80 Mbit/s for three seconds. In the latter case, the median 95th percentile response time reached 1,313 ms for MiFTP and 657 ms for FileZilla. On the 100 Mbit/s route the first disk allocation on the server took 0.99 seconds in MiFTP and 0.71 in FileZilla. Downloading also exposed a trade-off. On the 1 Gbit/s route MiFTP finished sooner, but the median of the 95th percentile probe times during the download rose to 360 ms against 110 ms for FileZilla.

The previous MiFTP revision took 23.897 seconds for the 1 GiB upload. With the new version, the median loaded round trip was 105 ms and the median of the runs’ 95th percentiles was 109 ms. For the previous revision those figures were 100 and 377 ms. Each probe exchanged one byte on a separate connection while the server was writing. These are Linux desktop medians on a private packet simulator with a 1,500-byte MTU. Each file includes 11 extra bytes for an uneven final block.

The paired tests used Linux binary `81074f22c462` (SHA-256 prefix). After source cleanup, binary `20d5847621fd` repeated the 1 GiB upload in 11.96 seconds (median of two runs) and the 4 GiB upload in 40.30 seconds (one run). Those additional checks are separate from the table.

### Repeat the ftpsrv comparison

Use a Linux build of ftpsrv with the parallel transfer commands enabled. The server here had SHA-256 prefix `d5280ad620dd`. The test runs the server inside its own private network and uses temporary settings and generated files. Both clients use binary transfers over explicitly plain FTP. Supply the server executable as `FTPSRV_BIN`.

```sh
compare_ftpsrv() {
    python3 tests/performance_test.py ./miftp --ftpsrv "$FTPSRV_BIN" --filezilla-plain \
        --case large-file --workers 8 --action --probe-rtt "$@"
}
compare_ftpsrv --direction upload --link distant --large-mib 1024 --runs 3
compare_ftpsrv --direction upload --link distant --large-mib 4096 --runs 2
compare_ftpsrv --direction upload --link distant --large-mib 1024 --fixed-cc cubic --runs 3
compare_ftpsrv --direction upload --link distant-100 --large-mib 256 --runs 3
compare_ftpsrv --direction upload --link routed --large-mib 1024 --runs 3
compare_ftpsrv --direction upload --link routed --large-mib 4096 --runs 2
compare_ftpsrv --direction upload --link routed --large-mib 1024 --fixed-cc cubic --runs 3
compare_ftpsrv --direction upload --link shifting --large-mib 256 --runs 5
compare_ftpsrv --direction upload --link variable --large-mib 256 --runs 4
compare_ftpsrv --direction upload --link broadband --large-mib 128 --runs 3
compare_ftpsrv --direction download --link routed --large-mib 256 --runs 3
```

To set a fixed number of streams for an experiment, add `--fixed-streams N`. The comparisons above kept adaptive concurrency enabled. In an isolated Wine test the Windows x86-64 executable also uploaded and downloaded 100 MiB plus 11 bytes with verification on and retries off. The file digest and modification time matched in both directions.

## December 29 · Uploads with matching connection settings

With both clients set to plain FTP and the same TCP algorithm, MiFTP finished a **1 GiB upload in 11.32 seconds** on a simulated 100 ms, 1 Gbit/s connection. FileZilla 3.72.1 took **13.08 seconds**. MiFTP finished first in each of six rounds. Its slowest run took 11.41 seconds and FileZilla’s fastest took 12.18.

Results depend on the link. On a 100 Mbit/s upload the medians differed by 51 ms, with FileZilla ahead. Other traffic on the same link got a response in 53 ms with MiFTP uploading and 327 ms with FileZilla uploading. FileZilla also finished sooner on the link with jitter and packet loss.

| Simulated connection and file size | MiFTP | FileZilla | MiFTP first | Round trip during upload, MiFTP / FileZilla |
| --- | ---: | ---: | ---: | ---: |
| 100 ms, 1 Gbit/s · 1 GiB | **11.319 s** | 13.084 s | 6 of 6 | 157 / 158 ms |
| 100 ms, 1 Gbit/s · 4 GiB | **38.490 s** | 43.672 s | 2 of 2 | 168 / 184 ms |
| 80 ms, 500 Mbit/s slowing to 80 Mbit/s for 3 seconds · 256 MiB | **9.251 s** | 9.670 s | 4 of 4 | 133 / 226 ms |
| 40 ms, 100 Mbit/s up, 500 Mbit/s down · 256 MiB | 23.139 s | 23.088 s | 0 of 4 | 53 / 327 ms |
| 80 ms, 250 Mbit/s up, 1 Gbit/s down, 0.02% loss · 256 MiB | 10.661 s | **10.438 s** | 0 of 4 | 191 / 306 ms |
| 100 ms, 1 Gbit/s, system TCP choice · 4 GiB | 39.513 s | 39.424 s | 1 of 3 | 185 / 189 ms |

The first five rows lock the isolated route to CUBIC. The last row leaves TCP selection to the OS and client. Three full pairs finished before the test runner stopped during a fourth. Only complete pairs count. The temporary slowdown starts after 32 MiB. The loss profile adds 2 ms of jitter. Times are medians from the desktop action to the completed file with its final name, size and modification time. A separate connection measures how long a one-byte exchange takes during the upload. The last column gives the median of each run’s median. These are local simulations.

Both clients used binary mode, timestamp preservation, no compression and up to eight workers. FileZilla’s standard FTP URL tries to negotiate TLS. For this comparison a private Site Manager profile explicitly selected plain FTP. The server logs showed **zero AUTH attempts** on both sides. The test rotated the launch order and checked every byte after timing. The Linux build’s SHA-256 starts with `5ae5a572751d`.

### Repeat the matching connection tests

Start with the [Linux test setup](linux.md). The harness checks the route, measures the delay and drops its network setup privileges before starting either client. It requires the chosen TCP algorithm to be available on the test host.

```sh
compare_plain_uploads() {
    python3 tests/performance_test.py ./miftp --action --workers 8 --filezilla-plain \
        --case large-file --direction upload --probe-rtt "$@"
}
compare_plain_uploads --link routed --fixed-cc cubic --large-mib 1024 --runs 6
compare_plain_uploads --link routed --fixed-cc cubic --large-mib 4096 --runs 2
compare_plain_uploads --link shifting --fixed-cc cubic --large-mib 256 --runs 4
compare_plain_uploads --link broadband --downlink-mbps 500 --fixed-cc cubic --large-mib 256 --runs 4
compare_plain_uploads --link variable --downlink-mbps 1000 --fixed-cc cubic --large-mib 256 --runs 4
compare_plain_uploads --link routed --large-mib 4096 --runs 3
```

### Groups of large files

The same FTP engine with the earlier SFTP implementation (`9a05885877cb`) ran these batches with eight workers on the simulated 100 ms, 1 Gbit/s link. These runs use FileZilla’s default FTP URL and the system TCP choice. Each file includes 11 additional bytes to exercise the final partial block.

| Workload | Preview 493 | Revised MiFTP | FileZilla 3.72.1 | MiFTP first against FileZilla |
| --- | ---: | ---: | ---: | ---: |
| 16 files of 32 MiB | 8.906 s | **8.520 s** | 12.288 s | 3 of 4 |
| 32 files of 32 MiB | 16.965 s | **14.876 s** | 18.689 s | 3 of 3 |

```sh
python3 tests/performance_test.py ./previous ./miftp --workers 8 --link routed --action \
    --direction upload --case parallel --large-mib 32 --probe-rtt --runs 4
python3 tests/performance_test.py ./previous ./miftp --workers 8 --link routed --action \
    --direction upload --case burst --large-mib 32 --probe-rtt --runs 3
```

### Small files on the same computer

We uploaded 100,000 files of 1 KiB each in 5,000 folders. The median time from starting the transfer to the finished folder was 27.010 seconds in preview 493 and 27.114 seconds with the revised build over four pairs. The difference was less than 0.4%. The [separate interruption test](scale.md) covers recovery of much larger queues.

```sh
python3 tests/performance_test.py ./previous ./miftp --workers 8 --action --direction upload \
    --case wide --process-server --wide-count 100000 --wide-folders 5000 --wide-bytes 1024 \
    --no-filezilla --runs 4
```

## December 28–29 · Initial large-file changes

These earlier results use FileZilla’s standard FTP URL. They predate the CUBIC upload pacing changes and the matching plain FTP profile above.

On a simulated 100 ms, 1 Gbit/s route, the median time to upload **1 GiB** fell from **13.40 s to 11.18 s**. FileZilla took **12.72 s**. MiFTP finished first in five of the six pairs. The difference narrowed at 2 GiB. On the 100 Mbit/s connection and the short local link, FileZilla retained a small lead.

These are Linux desktop measurements with a 1,500-byte MTU. Each cell is a median from a connected tab, from starting the transfer until the destination has the right names, sizes and modification times. The fixture compared every byte after timing. Lower is better. The final column counts rounds in which the revised MiFTP finished before FileZilla, pairing by round even when launch order changed.

| Link and workload | Preview 493 | Revised MiFTP | FileZilla 3.72.1 | Earlier finish |
| --- | ---: | ---: | ---: | ---: |
| 100 ms, 1 Gbit/s · 1 GiB upload | 13.402 s | **11.181 s** | 12.724 s | 5 of 6 |
| 100 ms, 1 Gbit/s · 2 GiB upload | — | **20.692 s** | 21.189 s | 4 of 4 |
| 80 ms, 250 Mbit/s, 0.02% loss · 512 MiB upload | 20.341 s | **19.931 s** | 20.887 s | 5 of 5 |
| 30 ms, 80 Mbit/s, 0.1% loss · 128 MiB upload | 24.891 s | 14.904 s | 14.941 s | 6 of 6 |
| 40 ms, 100 Mbit/s · 256 MiB upload | 23.450 s | 23.759 s | 23.658 s | 2 of 5 |
| 100 ms, 1 Gbit/s · 16 uploads of 8 MiB | 5.545 s | **5.324 s** | 5.863 s | 3 of 5 |
| 100 ms, 1 Gbit/s · 128 MiB folder upload | 3.916 s | **3.601 s** | 4.324 s | 5 of 5 |
| 100 ms, 1 Gbit/s · 128 MiB file upload | 3.834 s | **3.301 s** | 3.622 s | 5 of 5 |
| 100 ms, 1 Gbit/s · 128 MiB FTPS upload | 4.134 s | **3.584 s** | 3.929 s | 5 of 5 |
| 100 ms, 1 Gbit/s · 128 MiB folder download | 3.283 s | **3.272 s** | 3.953 s | 5 of 5 |
| 100 ms, 1 Gbit/s · 128 MiB file download | 2.866 s | 2.866 s | 3.349 s | 5 of 5 |
| 100 ms, 1 Gbit/s · 128 MiB FTPS download | 3.078 s | **3.070 s** | 3.885 s | 5 of 5 |
| 1 ms, 1 Gbit/s · 128 MiB upload | 1.167 s | 1.166 s | 1.155 s | 0 of 5 |
| 1 ms, 1 Gbit/s · 128 MiB FTPS upload | 1.204 s | 1.180 s | 1.173 s | 1 of 5 |

Small gaps under 1% are effectively ties here. No earlier build was timed in the 2 GiB group. These are controlled simulations on one machine, with a small number of repetitions. They do not predict every Internet connection or Wi-Fi network.

**How responsive was the link during an upload?** A separate TCP connection exchanged one byte at a time while the upload ran. A new exchange started 100 ms after the previous one finished. The median of each run's median round trip on the 80 ms variable link was **172 ms** for MiFTP and **477 ms** for FileZilla. On the 40 ms broadband link the figures were **92 ms** and **301 ms**. On the 100 ms route with the 1 GiB file, FileZilla had the lower median at **160 ms** versus **184 ms**. The probe measures delay on the shared test link.

MiFTP can now check a directory or request a fresh, private upload while a passive connection opens. It waits for both the data connection and the server's positive reply before sending file contents. It retains staging, a final destination check, and a rename. The 1 GiB runs took about 0.66 s from the desktop action to the first upload command, down from 0.96 s. On eligible long transfers the Linux client also bounds unsent data when using BBR. No global network settings change.

### Repeat the large-file measurements

The host was a Ryzen 7 5700X3D running Linux 7.3.8 with pyftpdlib 2.0.1. The comparison used [preview 493 source](https://github.com/mihawk-99/MiFTP/commit/196060e5bd9eb2b77a7a620d494858801b6e4d3a) and the revised transfer engine, with Linux executable SHA-256 prefixes `78749bc029bd` and `b2187a40cca8`. Both clients used binary mode, timestamp preservation and up to eight workers. Compression was off. Each large single file contains the stated size plus 11 bytes of generated data. A folder case puts the same file in a directory. FTPS uses explicit TLS with a temporary trusted test certificate.

Follow the [Linux test setup](linux.md) first. Use distinct executable names. Omit `./previous` to compare only the current build and FileZilla. The test rotates the clients and uses a separate network namespace with loopback as the only interface. The two loss profiles add 2 ms jitter with 60% correlation and restart the loss sequence for each client. A separate one-byte probe ran during the first six rows only.

```sh
compare_miftp_desktops() {
    python3 tests/performance_test.py ./previous ./miftp --action --workers 8 "$@"
}
compare_miftp_desktops --link routed --case large-file --large-mib 1024 --direction upload --probe-rtt --runs 6
python3 tests/performance_test.py ./miftp --action --workers 8 --link routed \
    --case large-file --large-mib 2048 --direction upload --probe-rtt --runs 4
compare_miftp_desktops --link variable --case large-file --large-mib 512 --direction upload --probe-rtt --runs 5
compare_miftp_desktops --link lossy --case large-file --large-mib 128 --direction upload --probe-rtt --runs 6
compare_miftp_desktops --link broadband --case large-file --large-mib 256 --direction upload --probe-rtt --runs 5
compare_miftp_desktops --link routed --case parallel --direction upload --probe-rtt --runs 5
compare_miftp_desktops --link routed --case large --case large-file --case ftps-large-file --runs 5
compare_miftp_desktops --link ethernet --case large-file --case ftps-large-file --direction upload --runs 5
```

## December 28 · Long-distance transfers

On a simulated link with a 100 ms round trip, a 128 MiB FTPS download finished **35% sooner**. MiFTP can reuse an eligible idle connection from the same tab and check file details with fewer requests. An unfamiliar or ambiguous response still triggers the full listing checks.

The table compares the Linux desktop at [`d7efe32`](https://github.com/mihawk-99/MiFTP/commit/d7efe32f604ec3d82d05a4e821cf9f7585d5c11d) with the revised transfer engine. Each cell is the median of three runs with the client order rotated. The clock starts at the transfer action in a connected tab and stops when the final names, sizes and timestamps are in place. The harness checks the contents byte for byte after timing. Lower is better.

| Simulated link and payload | Direction | Earlier MiFTP | Revised MiFTP | Time saved |
| --- | --- | ---: | ---: | ---: |
| 100 ms, 1 Gbit/s · FTP file | Upload | 4.54 s | 3.88 s | 15% |
| 100 ms, 1 Gbit/s · FTP file | Download | 3.27 s | 2.87 s | 12% |
| 100 ms, 1 Gbit/s · FTPS folder | Upload | 6.59 s | 4.64 s | 30% |
| 100 ms, 1 Gbit/s · FTPS folder | Download | 5.66 s | 3.68 s | 35% |
| 40 ms, 100 Mbit/s · FTP text | Upload | 12.08 s | 5.14 s | 57% |
| 40 ms, 100 Mbit/s · FTP text | Download | 11.72 s | 4.98 s | 58% |

The first four rows use incompressible data, a 1,500-byte MTU and no compression. FTP sends a single file. Explicit FTPS sends a folder containing one file. The last two rows use generated JSON lines with repeated field names and varying IDs. Enabling [compression](desktop.md#compression) in the revised build cut the payload from 128 MiB to about 47.4 MiB. Compression is off by default and can slow down transfers of archives or video.

On a 1 ms, 1 Gbit/s link, the medians for a 128 MiB folder and for 1,000 files of 1 KiB each changed by less than 1 ms in both directions.

The large queue test uploads 100,000 files of 1 KiB each across 5,000 folders over loopback without added latency. An intermediate build took 17.03 s versus 16.40 s in six runs per build. MiFTP now keeps the next group of files in memory so picking a file in a familiar folder moves the intervening entries only once. Ordinary files also omit the optional copy number from their recovery records. In a fresh three-run comparison the revised queue took **15.95 s** (15.45–16.59 s) versus **16.22 s** (14.71–16.24 s). The ranges overlap, so there is no clear speed advantage for this workload.

A separate recovery test interrupted a folder after 50,000 of 100,000 files. On restart MiFTP verified the completed files and uploaded the rest. The test counted 100,000 uploads and a single folder rename, then checked the contents and history of every file.

These tests use isolated Linux network namespaces, eight available workers and a local server. Actual routes, hardware and servers vary. The SHA-256 prefixes were `1d08d133b9d7` for the earlier build, `d31e5bfb65af` for the long-distance tests and intermediate queue, `e707b1135889` for the revised queue and `30475c13b561` for the LAN tests.

Reproduce the comparisons with two optimized builds named `previous` and `miftp`. The second command enables compression only for `miftp`.

```bash
python3 tests/performance_test.py ./previous ./miftp --no-filezilla --action --workers 8 --runs 3 \
  --link routed --case large-file --case ftps-large --direction upload --direction download
python3 tests/performance_test.py ./previous ./miftp --no-filezilla --action --workers 8 --runs 3 \
  --link wan --case structured --compress-client miftp --direction upload --direction download
python3 tests/performance_test.py ./miftp ./previous --no-filezilla --action --workers 8 --runs 3 \
  --process-server --case wide --wide-count 100000 --wide-folders 5000 --wide-bytes 1024 --direction upload
MIFTP_LARGE_TESTS=1 python3 tests/folder_upload_test.py -k test_large_upload_recovery
```

## December 28 · Scheduling large uploads

MiFTP spreads a new tree across the available connections. Each connection then looks ahead up to 32 jobs for files in a folder it recently checked. This cuts repeated folder queries while keeping the checks for existing names, changed sources and incomplete uploads. Saved queue entries retain their original indices. A crash test stopped the desktop after 71 of 4,200 files had arrived, reduced the limit from 11 connections to five and verified that each remaining file uploaded exactly once.

The following desktop uploads use the [isolated LAN and WAN setup](#december-28--simulated-lan-and-wan-tests) below. Times include preparation, transfer and publication through the final check of destination names, sizes and dates. The harness then compares every file byte for byte. Each file contains 1 KiB. The lower time is better.

| Link and folder layout | Earlier MiFTP | New MiFTP | FileZilla 3.72.1 |
| --- | ---: | ---: | ---: |
| LAN, 3,072 files in 256 folders | 4.02 s | **3.17 s** | 5.16 s |
| LAN, 100,008 files in 8,334 folders | 129.12 s | **99.12 s** | Untested |
| LAN, 100,000 files in 5,000 folders | 94.09 s | **88.35 s** | Incomplete |
| LAN with 4 ms per command, 100,000 files in 5,000 folders | 354.14 s¹ | **331.63 s** | 502.05 s |
| WAN, 1,600 files in 80 folders | 54.02 s | **52.47 s** | 68.29 s |

These are three-run medians with eight simultaneous transfers. ¹ The earlier MiFTP result with the extra 4 ms is a single trial. The revised scheduler took **33.9% less time** than FileZilla in that test, with median peak resident memory of 153 MiB and 147 MiB respectively. With two simultaneous transfers and no extra processing delay, a separate single trial of the same 100,000 files took **345.34 s** in MiFTP and **373.05 s** in FileZilla. The two-connection trial does not fill in the missing eight-connection result.

On the 8,334-folder layout, MiFTP used a single final rename in place of 100,008 file renames. Throughput rose **30.3%**, from 775 to 1,009 files per second. Median peak resident memory increased from 85 to 137 MiB. The 5,000-folder case already used one rename. Its median number of `MLST` queries fell from 67,709 to 33,622.

The Linux scheduler build had SHA-256 prefix `3c2eabea38e1`. The earlier executable for the 8,334-folder test was `cc7267a38541`. The delayed test used `00e5f98716ec` and the other comparisons used `1641c27e942b`, both with the previous scheduler. FileZilla results come from trials with the matching server and link settings. For smaller transfers and large individual files, see the additional comparisons below.

### Resuming an interrupted upload

MiFTP now uses the available upload connections for the read-only folder checks at restart and again before publication. Each connection checks the identity of the folder it inspects. The queue waits for the full inventory to match the saved record before transferring any data. A single accepted login can finish the checks alone.

The fixture stopped MiFTP after 71 files had reached the server. It then timed a fresh desktop launch through the successful queue checkpoint. Each build read back all 71 files, sent only the remaining files and completed one directory rename. A separate check compared all names, file contents and timestamps. The timer excludes this final comparison.

| Simulated link | Files | Folders | Single connection for folder checks | Parallel checks |
| --- | ---: | ---: | ---: | ---: |
| LAN | 6,144 | 512 | 14.93 s | **8.09 s** |
| LAN | 100,008 | 8,334 | 234.60 s | **123.75 s** |
| WAN | 576 | 48 | 49.08 s | **25.74 s** |

The 6,144-file figures are medians of three runs per build. Each of the other rows is one paired run. All used eight upload slots, a private pyftpdlib server and Linux builds before (`3c2eabea38e1`) and after (`687d02910aa0`) the recovery change. The large test reached the first resumed transfer in 10.57 s, down from 66.74 s. Both builds uploaded 99,937 files after restart. The first 256 files range from 0 to 765 bytes and the rest contain 1 KiB. To repeat with your own builds, use the Linux test setup below.

```sh
python3 tests/performance_test.py ./previous ./miftp --case wide --direction upload --no-filezilla \
  --link lan --workers 8 --runs 3 --wide-count 6144 --wide-folders 512 --restart-after 71
python3 tests/performance_test.py ./previous ./miftp --case wide --direction upload --no-filezilla \
  --link lan --workers 8 --runs 1 --wide-count 100008 --wide-folders 8334 --restart-after 71
python3 tests/performance_test.py ./previous ./miftp --case wide --direction upload --no-filezilla \
  --link wan --workers 8 --runs 1 --wide-count 576 --wide-folders 48 --restart-after 71
```

## December 28 · Simulated LAN and WAN tests

These are desktop transfers on an **isolated test network**. Both apps connect to the same private FTP server configuration with eight transfers, binary mode and preserved dates. The LAN profile sets a 1 ms round trip and 1 Gbit/s aggregate capacity. The WAN profile sets 40 ms and 100 Mbit/s. Linux netem applies the delay to packets in both directions, including TCP handshakes. The median of seven TCP echo measurements was 1.0–1.1 ms on LAN and 40.0–40.1 ms on WAN. Physical links, router queues, packet loss and internet servers may behave differently.

Each time starts with the desktop command and ends when the destination shows **all final names, sizes and timestamps** (`ready_s`). The harness then checks content, directories and leftover files, and requires a successful saved queue for MiFTP. The numbers are medians of three trials per app, except the two single 100,000-file trials. All small files are 1 KiB. The tests used FileZilla 3.72.1 and optimized Linux builds of MiFTP during development, before the scheduling changes described above. The small-file trials used a pyftpdlib 2.0.1 process per connection. The bulk trials used its single event loop.

| Link | Transfer | MiFTP | FileZilla |
| --- | --- | ---: | ---: |
| LAN | Upload 256 files in 256 folders | 0.61 s | 0.55 s |
| LAN | Upload 4,200 files in 210 folders | 4.06 s | 5.48 s |
| LAN | Upload 100,000 files in 5,000 folders | 94.09 s | Incomplete |
| LAN + 4 ms processing per command | Upload 100,000 files in 5,000 folders | 354.14 s | 503.30 s |
| WAN | Upload 80 files in four folders | 4.56 s | 4.00 s |
| WAN | Download 80 files in four folders | 2.28 s | 2.34 s |
| WAN | Upload 1,600 files in 80 folders | 54.02 s | 68.29 s |
| WAN | Upload one 128 MiB file | 12.03 s | 11.85 s |
| WAN | Download one 128 MiB file | 11.73 s | 11.91 s |
| WAN | Upload sixteen 8 MiB files | 12.16 s | 11.79 s |
| WAN | Download sixteen 8 MiB files | 11.64 s | 11.65 s |

During the first large test, FileZilla stalled after 28,251 completed files near the local port limit. That provides no end time and no speed comparison. On a fresh network with the **same 4 ms server processing delay for each client**, both completed all 100,000 files. Peak resident memory was 107 MiB for MiFTP and 147 MiB for FileZilla. The server recorded 100,000 file writes and 100,000 timestamp updates per client. MiFTP used one final folder rename. Its data phase alone took 301.90 seconds. Preparation and publication account for most of the other 52 seconds.

To repeat, use the [Linux benchmark setup](#reproduce-the-comparison) with iproute2, netem, unprivileged user namespaces and `setpriv`. The harness requires a fresh loopback-only network namespace and drops setup capabilities before launching either client. The 4 ms delay simulates work in each server process in addition to packet latency. For the other small-file cases, change `--wide-count`, `--wide-folders` and `--link` to the values in the table. Omit `--direction upload` to exercise both directions.

```sh
python3 tests/performance_test.py ./miftp --action --workers 8 --runs 3 --link wan \
  --process-server --case wide --wide-count 1600 --wide-folders 80 --wide-bytes 1024 --direction upload
python3 tests/performance_test.py ./miftp --action --workers 8 --runs 1 --link lan \
  --process-server --case wide --wide-count 100000 --wide-folders 5000 --wide-bytes 1024 \
  --wide-command-ms 4 --direction upload
python3 tests/performance_test.py ./miftp --action --workers 8 --runs 3 --link wan --case parallel --case large
```

## December 28 · Checking many folders in parallel

MiFTP now uses the same signed-in connections to create sibling folders, upload the files and check the resulting tree. It checks each parent before opening its children. If the checks fail, the temporary folder keeps its temporary name.

The table shows median elapsed time from starting the upload through final publication. Each test used eight simultaneous transfers, a new destination, 1 KiB files, a local FTP server and three runs per client. The delayed test added 2 ms per command in the server process. The larger test used the scale fixture and no added delay.

| Folder layout | Previous MiFTP | MiFTP with parallel checks | FileZilla 3.72.1 |
| --- | ---: | ---: | ---: |
| 8,000 files across 400 folders, delayed replies | 21.46 s | **13.11 s** | 17.68 s |
| 100,000 files across 5,000 folders | 88.91 s | **76.24 s** | No result in this run |

On the delayed server, median preparation time fell from 6.50 s to 1.35 s. The file data phase took 10.92 s, up from 10.11 s. The time savings came from preparing and checking directories. The 5,000-folder test also exceeds the previous limit of 4,096 folders for a single rename. The earlier build made 100,000 renames in that test. The revised build made one. Sparse trees and servers without the required directory information still use individual transfers.

The SHA-256 prefixes of the Linux executables were `fbd83980392a` for the previous build, `d7914618b9c0` for the delayed test and `bd381673bebc` for the large test. The commands below use the [desktop test procedure](#repeat-the-desktop-test).

```sh
python3 tests/performance_test.py ./previous ./miftp --direction upload --case wide --wide-count 8000 --wide-folders 400 --wide-bytes 1024 --workers 8 --runs 3 --action --process-server --wide-command-ms 2
python3 tests/performance_test.py ./previous ./miftp --direction upload --case wide --wide-count 100000 --wide-folders 5000 --wide-bytes 1024 --workers 8 --runs 3 --action --no-filezilla
```

## December 28 · Restoring uploads from many local folders

When many separate files are waiting for the same FTP destination, MiFTP can now share one set of workers and one view of the destination across local folders. Each row keeps its own source path, size, date, selection and outcome. This test starts with a saved desktop queue, one 2 KiB file per local folder and eight workers. It measures process startup through the final saved history, including sign-in. The server is pyftpdlib 2.0.1 on isolated loopback.

| Saved files | Build | Runs | Median time | Logins per run | Directory listings per run |
| ---: | --- | ---: | ---: | ---: | ---: |
| 512 | Previous (`98d049e`) | 5 | 12.90 s | 1,025 | 3,848–3,940 |
| 512 | Updated (`fbd83980392a`) | 5 | 1.08 s | 10 | 8 |
| 100,000 | Updated (`fbd83980392a`) | 2 | 73.79 s | 10 | 8 |

The 512-file runs alternated client order. The updated build took 0.46–1.88 seconds and the previous build took 10.33–16.07 seconds under varying load. The two large runs took 74.15 and 73.43 seconds. The test checked every local and remote path, saved outcome, byte and modification date. A separate test replaced one source with a directory and edited another. The desktop flagged both rows, uploaded the remaining 254 and left the unselected directory alone. There was no FileZilla comparison for restoring MiFTP’s queue.

Only compatible rows with known regular files and distinct destination names share work across local folders. A different account, destination, policy, priority, schedule or saved transfer identity starts a separate batch. Folder jobs, renamed files, synchronization plans, filtered transfers and entries with unknown source types retain their previous grouping rules.

```sh
python3 tests/dispatch_test.py ./miftp ./previous --direction upload --known-files --workers 8 --files 512 --runs 5
python3 tests/dispatch_test.py ./miftp --direction upload --known-files --workers 8 --files 100000 --runs 2
```

## December 28 · Uploading large folders of small files

On the Linux desktop, MiFTP can upload an eligible new folder to a temporary sibling and publish it with one rename. The queue saves the file inventory and the identities of the temporary directories before the first upload. A final check covers the names, types, sizes and modification dates. [Using the folder upload and recovering after an interruption](linux.md#uploading-large-folders-from-the-desktop) explains when this applies.

### Desktop timings

The timer starts at the upload keystroke on a connected desktop. It includes scanning the local folder and ends at the last successful server publication command. FileZilla writes directly to the destination and finishes with the last timestamp update. MiFTP finishes with the last rename. A separate MiFTP timer includes writing the completed queue. Neither timer includes preparing the files, signing in or independently checking the result.

| Upload | MiFTP | Previous MiFTP (`c5971e2`) | FileZilla 3.72.1 |
| --- | ---: | ---: | ---: |
| 4,200 × 1 KiB across 210 folders | 2.81 s | 3.09 s | 2.35 s |
| 20,000 × 1 KiB across 20 folders | 11.48 s | 16.52 s | 13.65 s |
| 100,000 × 1 KiB across 100 folders | 56.06 s | 86.35 s | Incomplete |
| 100,000 × 8 KiB in one folder, two workers | 64.67 s | 91.83 s | 368.88 s |
| 100,000 × 8 KiB in one folder, eight workers | 56.22 s | 83.34 s | 281.91 s |
| 200,000 × 8 KiB in one folder | 110.71 s | 156.37 s | 1,390.53 s |
| 1,000,000 × 1 KiB in one folder | 576.85 s | — | — |

Times are medians for the release build (SHA-256 prefix `7fc73d18887a`), the previous build (`d866ae39195d`) and FileZilla. The 4,200-file, 20,000-file and flat 100,000-file comparisons with eight workers used three runs per client, rotating the order each round. The two-worker comparison used two runs per client. Both MiFTP versions ran twice on the 100-folder workload. FileZilla stalled for 60 seconds on that workload and those attempts are excluded from speed comparisons. The 200,000-file figures combine separate trials with the same settings, three for the release build and two each for the other clients. Only MiFTP ran the million-file test, once.

In one folder with eight workers, MiFTP took 51.71–60.45 seconds for 100,000 files and 103.26–118.19 seconds for 200,000. FileZilla took 260.96–449.69 and 1,266.53–1,514.53 seconds respectively. Keeping the upload inventory in memory raised median peak client memory from 97 to 136 MiB at 100,000 files and from 121 to 190 MiB at 200,000. FileZilla used 182 and 246 MiB respectively.

FileZilla won on the layout with 20 files per folder. MiFTP spends more time creating and checking the temporary directories on that layout. FileZilla also won on a separate server configuration with a process per login and a 2 ms delay per command. For 2,000 files of 1 KiB in ten folders, the three-run medians were 2.39 seconds for FileZilla, 2.82 seconds for MiFTP and 4.04 seconds for the previous MiFTP.

### A second FTP server

On an unmodified Linux build of ftpsrv (SHA-256 prefix `d5280ad620dd`), the release build uploaded 4,200 files of 8 KiB in one folder in **0.41 seconds**, compared with **0.54 seconds** for the previous MiFTP and **1.73 seconds** for FileZilla. These are medians of five runs with eight workers, standard FTP and Turbo disabled. MiFTP finished ahead in all five rounds. The timer ran from the upload keystroke to the last filesystem change on the server, using the latest change time of the destination folder and all its files. Every name, file content and modification time was checked.

### Sustained speed

Two Linux builds each uploaded a new folder of one million 1 KiB files once, using eight simultaneous transfers on the same local FTP server. Each run recorded exactly 1,000,000 uploads, 1,000,000 timestamp updates and one directory rename. The harness independently verified every path, file content and modification date. Neither comparison client ran this workload.

| MiFTP build (SHA-256 prefix) | Data transfers | Desktop command to publication | Including final queue save | Files/s to publication | Peak resident memory |
| --- | ---: | ---: | ---: | ---: | ---: |
| `7fc73d18887a` | 557.06 s | 576.85 s | 583.12 s | 1,734 | 475.75 MiB |
| `fbd83980392a` | 551.81 s | 570.14 s | 578.15 s | 1,754 | 480.62 MiB |

The second run used the build with the queue restoration change described above. A single run per build cannot establish a speed difference between these builds.

In the first 200,000-file run on the release build (`7fc73d18887a`), the first 20,000 transfers took 10.80 seconds and the final 20,000 took 11.16. FileZilla took 15.86 and 301.13 seconds respectively. These intervals run from the first data request and between successive completion milestones. They exclude the final directory rename.

FileZilla 3.72.1’s `CDirectoryCache::UpdateFile` in `src/engine/directorycache.cpp` walks the cached listing when updating an entry. That is one possible contributor to the slowdown in a very large single directory. The timings do not isolate the cost of that function. MiFTP uses an index of expected names to check complete directory listings and publishes the new folder in one rename.

### Restarting an interrupted upload

The release build completed the 100,000-file recovery test in **97.37 seconds**. The test stopped MiFTP after 50,000 uploads. On restart it read back all 50,000 to check their contents, sent the other 50,000, and published the folder once. The test also verified all queue entries, names, contents and timestamps.

The [million-file test](../tests/folder_upload_test.py) stopped the release build after the 64th file arrived, before its timestamp update completed, then relaunched it with eight workers. The server recorded exactly 1,000,000 uploads, 64 readbacks and one final rename. The test checked every queue entry, filename, byte and modification date. The entire test took **791.50 seconds** including file creation, restart, verification and cleanup.

```sh
MIFTP_LARGE_TESTS=1 python3 tests/folder_upload_test.py -k large_upload_recovery
MIFTP_MILLION_TESTS=1 python3 tests/folder_upload_test.py -k large_upload_recovery
```

### Replacing existing files

On a server that omitted Unix permissions from machine-readable listings, replacing 512 existing files of 8 KiB took **0.84 seconds**, down from **4.10 seconds**. These are medians of three alternating command-line runs per MiFTP version, from process launch through exit. There was no FileZilla trial for this case.

MiFTP requested four full directory listings, down from 1,028. It checked each temporary file and destination by name and still performed 512 separate renames. The harness compared contents, timestamps and permissions. Servers without an unambiguous file-status response use the directory-listing checks.

```sh
python3 tests/performance_test.py ./miftp ./previous --case replace --cli --direction upload --workers 8 --runs 3
```

### Checking the simultaneous upload limit

The desktop reached the configured limit of 1, 4, 32 and 128 simultaneous requests in separate tests. At 128 workers the test verified all 512 files and their saved queue rows. The test server held the first requests until the configured limit was reached, so these runs measure concurrency only. The test reads both inline history and separately saved pages and verifies each page digest.

```sh
python3 tests/dispatch_test.py --direction upload --files 512 --workers 128 --require-full
```

### What the benchmark measures

Each desktop trial used fresh local and remote folders, a disposable home, a software X11 display and a private loopback network on a Ryzen 7 5700X3D. The three clients used eight simultaneous transfers unless otherwise specified, plain passive FTP, binary mode and preserved modification dates. The main server was pyftpdlib 2.0.1. The harness restricted each trial to four logical CPUs. Other local tests ran concurrently, so load varied.

Every source file has deterministic content and a known whole-second timestamp. The harness compares every directory, filename, byte and timestamp after upload, and rejects extra files, symbolic links and abandoned temporary folders. For large trials the same server fixture gives both clients a dedicated passive port range and half-closes the unused sending side of each upload socket. This reduces short-lived port exhaustion on loopback. The server continues receiving until EOF. No system TCP settings are changed.

These measurements cover the workload and server shown here. A busy server, a high-latency link, different directory layouts, FTPS, SFTP or explicit readback verification can change the ranking.

### Repeat the desktop test

Use two distinct executable names for the current and previous Linux builds. The FileZilla desktop must be installed for a comparison. The harness creates its own isolated network and never connects to a saved site.

```sh
python3 tests/performance_test.py ./miftp ./previous --case wide --direction upload --action --workers 8 --runs 3 --wide-count 4200 --wide-folders 210 --wide-bytes 1024
python3 tests/performance_test.py ./miftp ./previous --case wide --direction upload --action --workers 8 --runs 3 --wide-count 2000 --wide-folders 10 --wide-bytes 1024 --process-server --wide-command-ms 2
python3 tests/performance_test.py ./miftp ./previous --case wide --direction upload --action --workers 8 --runs 3 --wide-count 20000 --wide-folders 20 --wide-bytes 1024
python3 tests/performance_test.py ./miftp ./previous --case wide --direction upload --action --workers 8 --runs 2 --wide-count 100000 --wide-folders 100 --wide-bytes 1024 --no-filezilla
python3 tests/performance_test.py ./miftp ./previous --case wide --direction upload --action --workers 2 --runs 2 --wide-count 100000
python3 tests/performance_test.py ./miftp ./previous --case wide --direction upload --action --workers 8 --runs 3 --wide-count 100000
python3 tests/performance_test.py ./miftp ./previous --case wide --direction upload --action --workers 8 --runs 1 --wide-count 200000
python3 tests/performance_test.py ./miftp --case wide --direction upload --action --workers 8 --runs 1 --wide-count 1000000 --wide-bytes 1024 --no-filezilla
```

The historical desktop comparison above used `action_s`. For the simulated network tests, use `ready_s` to include the last check of the destination names, sizes and dates. The `seconds` and `files_s` fields cover just the first to last data transfer. Use `action_queue_s` to include the MiFTP queue checkpoint. For large runs the output also reports progress at each tenth of the workload, the longest gap between data completions and the client process’s peak resident memory. To model independent command delays, add `--process-server --wide-command-ms 2`. This adds two milliseconds of processing per command on each login. It does not emulate a network round trip.

## December 28 · Starting a transfer from a connected desktop

The Linux build with SHA-256 prefix `d866ae39195d` and FileZilla 3.72.1 each transferred a folder of 16 files of 8 KiB. A private FTP server delayed every command by 40 ms. Both clients started connected with the source selected. The timer starts at Ctrl+V in MiFTP or Enter in FileZilla and ends at the last data close for a download or the last timestamp update or rename for an upload. The test checks filenames, contents and modification dates. It excludes the final screen refresh.

| Workers | Direction | MiFTP from keypress | FileZilla from keypress | MiFTP from first data request | FileZilla from first data request |
| ---: | --- | ---: | ---: | ---: | ---: |
| 2 | Download | 1.111 s | 1.215 s | 0.693 s | 0.626 s |
| 2 | Upload | 2.721 s | 1.588 s | 2.229 s | 0.972 s |
| 8 | Download | 0.617 s | 0.704 s | 0.205 s | 0.130 s |
| 8 | Upload | 1.021 s | 1.187 s | 0.530 s | 0.567 s |

These are medians of five runs per client, direction and worker count. The clients alternated order on an X11 software display. Other local checks ran concurrently. Earlier starts account for MiFTP's download advantage from keypress. FileZilla finished downloads sooner once data requests began. The largest gap was the two-worker upload. MiFTP stages each upload and checks it before renaming, so extra commands are especially costly at this delay. The delay simulates a slow control channel on one host and cannot predict throughput on a real network.

```sh
python3 tests/performance_test.py ./miftp --case delay --workers 2 --runs 5 --action
python3 tests/performance_test.py ./miftp --case delay --workers 8 --runs 5 --action
```

### Folders, missing dates and server limits

Three alternating pairs per case compared `2b10f7a` to individual changes during development. The table measures the median time from launching MiFTP with a saved queue through saving its result, using eight workers.

| Workload | Delay per command | Before | After |
| --- | ---: | ---: | ---: |
| Upload one file in each of 40 new folders | 10 ms | 2.470 s | 1.044 s |
| Download 16 selected files with missing dates | 40 ms | 1.586 s | 1.024 s |
| Download 256 selected files with missing dates | 10 ms | 3.555 s | 1.269 s |
| Download 4,200 selected files with missing dates | 1 ms | 5.517 s | 3.156 s |

Workers can check missing dates concurrently. In the last row, the median number of sessions fell from 53 to 8. Repeat the upload with `--case sparse --direction upload` and the download tests with `--case selection-dates --case selection-dates-medium --case selection-dates-wide --direction download`. Add `--workers 8 --runs 3 --no-filezilla` and pass both executables.

The [wide tests](linux.md) exercise the handoff from listing to transferring at 4,096 files. The revised build uploaded all 4,096 files with a one-login limit and all 4,210 with a four-login limit. It preserved a destination that appeared after the listing. The 4,210-file download test also covered missing dates, an incomplete reply and a changed source. When a custom FTPS trust file changed after discovery, MiFTP refused all 4,100 files in two TLS handshakes. Each file kept its own failed result.

In separate Linux trials of 4,200 new 8 KiB uploads, the optimized control read reduced median client CPU time by 15% in the eight-worker desktop test. Elapsed time increased from 3.229 to 3.320 s. The 16-worker command-line test with a separate server process per login used 14% less CPU and elapsed time fell from 1.884 to 1.797 s. The final build limits this optimization to small direct FTP transfers. Forty cancellation trials across both builds published no files, and a further 40 transfers passed the shared rate checks.

## December 28 desktop results

We compared MiFTP `48b0d29` (binary SHA-256 prefix `c2a69e0f8919`), the revised build (`92484f0ea069`) and FileZilla 3.72.1 on Linux. The clients, FTP server and X11 software display shared seven logical CPUs. Each trial used fresh directories and checked names, contents and modification times.

All times in the comparison tables are **medians in milliseconds** over five trials. A win means the revised MiFTP took less time than FileZilla in the same round. The test rotated the starting client each round. A small difference in a short test can be noise.

Downloads run from first RETR to the last completed data channel. Uploads run from first STOR through the last timestamp update or rename, including MiFTP's staging checks. FileZilla started from an open folder and MiFTP started with a saved queue. The [timers](#what-the-timers-measure) exclude initial setup. Workers still logging in or scanning folders after the first request contribute to the results. A 40 ms delay means the test server waits before handling each command. These loopback results cannot predict internet or LAN throughput.

### Eight workers

| Workload | Direction | Earlier MiFTP | Revised MiFTP | FileZilla | MiFTP wins |
| --- | --- | ---: | ---: | ---: | ---: |
| 300 × 8 KiB | Download | 71 | 70 | 120 | 5 / 5 |
| 300 × 8 KiB | Upload | 205 | 206 | 168 | 0 / 5 |
| 4,200 × 8 KiB | Download | 979 | 984 | 1,306 | 5 / 5 |
| 4,200 × 8 KiB | Upload | 2,859 | 2,888 | 2,021 | 0 / 5 |
| 16 × 8 KiB, 40 ms per command | Download | 245 | 204 | 127 | 0 / 5 |
| 16 × 8 KiB, 40 ms per command | Upload | 528 | 528 | 565 | 5 / 5 |
| 128 MiB plus 11 bytes | Download | 55 | 54 | 62 | 4 / 5 |
| 128 MiB plus 11 bytes | Upload | 77 | 76 | 83 | 4 / 5 |
| 16 × (8 MiB plus 13 bytes) | Download | 31 | 30 | 64 | 5 / 5 |
| 16 × (8 MiB plus 13 bytes) | Upload | 85 | 85 | 81 | 0 / 5 |

MiFTP's medians were shorter for six of the ten intervals. For 4,200 files, downloads took 25% less time than FileZilla and uploads took 43% more on the single-event-loop server. Both clients sent 4,200 STOR and MFMT commands. MiFTP also sent SIZE, MLST, RNFR and RNTO once per file to check the staged size, recheck the destination and publish by rename. The median command counts including setup were 29,467 and 12,692 respectively. MiFTP's upload interval grew 1% relative to the earlier MiFTP.

For MiFTP we also measured the full time from launching the desktop to saving the queue result. This includes work before the first data request. Each row below compares the two MiFTP versions in the same runs.

| Files | Direction | Earlier elapsed | Revised elapsed | Earlier client CPU | Revised client CPU |
| --- | --- | ---: | ---: | ---: | ---: |
| 300 | Download | 484 | 183 | 605 | 160 |
| 300 | Upload | 625 | 324 | 666 | 172 |
| 4,200 | Download | 1,531 | 1,189 | 1,277 | 703 |
| 4,200 | Upload | 3,580 | 3,062 | 1,704 | 911 |

The revised build avoids an extra graphics context under X11 software rendering and honors explicit framebuffer settings. It used 47% less client CPU time on the larger upload. CPU time sums work across threads and can exceed elapsed time. Hardware rendering can behave differently.

### Server and worker sensitivity

We repeated the upload tests with a separate FTP server process for each session. The limit stayed at eight simultaneous transfers. On this server MiFTP finished all ten upload trials sooner than FileZilla. On the single-event-loop server FileZilla finished all ten sooner. See [server concurrency](#how-server-concurrency-affects-small-uploads) for a separate three-CPU trial.

| Workload | Direction | Earlier MiFTP | Revised MiFTP | FileZilla | MiFTP wins |
| --- | --- | ---: | ---: | ---: | ---: |
| 300 × 8 KiB | Upload | 70 | 66 | 114 | 5 / 5 |
| 4,200 × 8 KiB | Upload | 861 | 787 | 1,476 | 5 / 5 |

With only two workers, the server delayed each command by 40 ms. The mixed folder test contains three groups of four files, each with an empty file and files of 8 KiB, 128 KiB and 2 MiB.

| Workload | Direction | Revised MiFTP | FileZilla | MiFTP wins |
| --- | --- | ---: | ---: | ---: |
| 16 × 8 KiB, 40 ms per command | Download | 687 | 615 | 0 / 5 |
| 16 × 8 KiB, 40 ms per command | Upload | 2,218 | 971 | 0 / 5 |
| 12 mixed sizes in three folders, 40 ms per command | Download | 447 | 617 | 5 / 5 |
| 12 mixed sizes in three folders, 40 ms per command | Upload | 1,657 | 1,262 | 0 / 5 |

MiFTP won the mixed-folder downloads and FileZilla won the other three comparisons. The 16-file upload shows the cost of per-file checks on slower connections with few workers to overlap requests. The fastest client in one test may lose in another even with the same files.

Run each command separately so old connections cannot exhaust the next trial's local ports.

~~~sh
python3 tests/performance_test.py ./before ./after --case delay --case small --case large --case parallel --workers 8 --runs 5
python3 tests/performance_test.py ./before ./after --case wide --workers 8 --runs 5
python3 tests/performance_test.py ./before ./after --case small --case wide --direction upload --workers 8 --runs 5 --process-server
python3 tests/performance_test.py ./after --case delay --case mixed --workers 2 --runs 5
~~~

### Earlier upload measurements

An earlier comparison of the 4,200-file upload used seven trials per desktop client on the single-process server. The earlier MiFTP, integrated MiFTP (`f410cf74264b`) and FileZilla medians were 3.026, 3.001 and 2.127 s through publication. MiFTP still took 41% longer than FileZilla. MiFTP's median launch to saved queue result was 3.682 and 3.240 s, with 1.748 and 1.031 s of client CPU time. A separate CLI repeat on three logical CPUs took 3.695 and 3.079 s from launch to exit.

~~~sh
python3 tests/performance_test.py ./before ./after --case wide --direction upload --workers 8 --runs 7
python3 tests/performance_test.py ./before ./after --case wide --direction upload --workers 8 --runs 7 --cli
~~~

### Recovering an upload queue

The desktop relaunched with **Overwrite if newer**. All destinations were newer and had different contents. The test checked for skipped results, zero transfers, an exact inventory and unchanged bytes, inode, modification time and change time on every destination.

Four alternating pairs used two workers. With 256 files, median launch to saved result fell from 614 to 171 ms. Directory LIST requests fell from 260 to four. Both builds still used four MLSD requests and checked each timestamp with MDTM. With 16 files and 40 ms per command, the same interval fell from 3.357 to 2.021 s. These results and the verified transfers below compare `48b0d29` (binary `c2a69e0f8919`) and the integrated changes (`a3b525ca89d3`).

~~~sh
python3 tests/performance_test.py ./before ./after --case recovered --case recovered-delay --no-filezilla --workers 2 --direction upload --runs 4
~~~

### Rechecking hundreds of interrupted files

A second desktop test started from 544 pending **Resume** entries of 64 bytes each and 512 completed rows. The FTP server supplied stable file IDs, sizes and dates but omitted permissions from MLSD. The client used one RETR per file to check its contents. It also needed a fresh LIST to confirm permissions before recording a match. For eligible files in the same folder, MiFTP can now share that last check among up to 512 entries. It also flushes the group between files after 500 ms. Large files, folders, cut operations, filters and uncertain metadata take the individual path.

The following medians cover five alternating pairs per direction on three Linux logical CPUs with the desktop assets installed and reduced motion enabled. The timer runs from process launch through observation of the completed queue. Both versions checked all 544 files, skipped all 544 matches, preserved the 512 history entries and issued no modifying commands.

| Direction | Earlier time | Revised time | Earlier MLSD + LIST pairs | Revised pairs |
| --- | ---: | ---: | ---: | ---: |
| Upload | 4.870 s | 0.310 s | 548 | 6 |
| Download | 5.228 s | 0.288 s | 546 | 4 |

The earlier client was `48b0d29`. The revised executable had SHA-256 prefix `26b285ceb099`. A busy machine can need additional directory checks if reading the files takes longer than 500 ms.

The `--changes` variant starts with one content mismatch. It changes permissions or dates, replaces two files while preserving their size and timestamp and edits another file after its verification read. The original `48b0d29` download marked a replaced remote file as a match. The updated client compares the remote identity as well. In five more pairs we compared two builds that checked identities, one before grouping (`f85d46dff425`) and one after (`d23690242a28`). Both reported all six conflicts, skipped the other 538 files, verified all 544 and left every file intact. Median time went from 5.278 to 0.310 s for upload recovery and from 4.543 to 0.288 s for download recovery.

~~~sh
python3 tests/recovery_performance_test.py --binary ./before --legacy
python3 tests/recovery_performance_test.py --binary ./miftp --legacy --bounded
python3 tests/recovery_performance_test.py --binary ./miftp --legacy --changes --bounded
~~~

Use each executable's own directory with an adjacent `assets` folder. Omit `--legacy` to exercise servers that also supply permissions through MLSD. The test checks every saved row and both copies of every file. The reported times measure verification of existing data. A fresh transfer has different costs.

### Reconnecting after a server stops accepting transfers

The [outage test](../tests/outage_bench.py) closes the working session after a successful download, then refuses new logins with FTP 421. The table uses one loopback trial per build and file count, with one worker, one retry per file and refusals at USER. Only the initial file should exist in the destination. Times run from the disconnection until the client exits.

| Files | Earlier reconnects | Revised reconnects | Earlier time | Revised time |
| ---: | ---: | ---: | ---: | ---: |
| 3 | 3 | 3 | 2.44 s | 2.43 s |
| 5 | 7 | 3 | 6.46 s | 2.42 s |
| 8 | 13 | 3 | 12.48 s | 2.43 s |

For 4,100 files, a final handoff from the scanner allowed the same check under backpressure. The revised build stopped after three refused logins in 2.44 s and accounted for the 4,099 unfinished files. When the replacement login succeeded, all 4,100 files completed. A separate saved-queue check reloaded the desktop journal, retried failures, saved again and verified exactly 4,099 unique unfinished paths on the next reload.

The stop requires evidence that a working connection was lost and repeated exclusive reconnects failed. A working peer, an active scanner that still has a connection, pauses or a pending retry can defer the decision. Higher retry settings can take longer. Separate fixed-worker checks with zero retries covered single-line and multi-line replies during the greeting, USER and PASS. The limits above apply to this fixture.

```sh
python3 tests/outage_bench.py
python3 tests/outage_bench.py --wide
MIFTP_LARGE_TESTS=1 python3 tests/queue_lifecycle_test.py -k service_outage
blood --frozen test -k 'FTP service outage' -k 'Desktop outage'
python3 tests/retry_children_test.py
```

### Verified transfers

The CLI transferred 128 MiB plus 11 bytes over loopback and read the remote file back once. For plain FTP, eligible readbacks can hash one block while receiving the next. Each row reports six alternating pairs. These medians include launch, login, both passes, any final rename and exit.

| Protocol | Direction | Earlier wall time | Revised wall time | Earlier CPU | Revised CPU |
| --- | --- | ---: | ---: | ---: | ---: |
| FTP | Download | 309 ms | 285 ms | 320 ms | 321 ms |
| FTP | Upload | 295 ms | 196 ms | 228 ms | 231 ms |
| Explicit FTPS | Download | 468 ms | 453 ms | 405 ms | 421 ms |
| Explicit FTPS | Upload | 423 ms | 338 ms | 316 ms | 320 ms |

The largest time savings came from overlapping work. CPU time rose slightly. A busy machine or network link can limit the benefit.

~~~sh
python3 tests/performance_test.py ./before ./after --case large --case ftps-large --workers 4 --runs 6 --cli --verify
~~~

### Browsing over a delayed connection

Four launches per build each refreshed the same remote folder four times. The test server delayed every command by 40 ms. The median time from invoking xdotool to send F5 until the server handled XQUOTA fell from 415 to 213 ms across 16 samples per build. The number of logins per launch fell from five to one. All refreshes required fresh MLSD and LIST replies. The timer stops on the server, before the final redraw.

~~~sh
for build in before after after before before after after before; do
    MIFTP_BROWSE_BENCH=1 MIFTP_BIN="$PWD/$build" python3 tests/browsing_test.py -k test_timing
done
~~~

## Reproduce the comparison

The Linux harness runs real graphical clients on a private Xvfb display. Bubblewrap gives the server and clients a shared loopback-only network, private process IDs, a temporary home per trial and a separate D-Bus session. The host desktop, network and saved profiles are inaccessible. The harness exits if isolation fails.

On CachyOS or Arch Linux, install FileZilla, Bubblewrap, Xvfb, xvfb-run, xauth, xdotool, dbus-run-session and Python 3 with pyftpdlib. Ensure these tools are in PATH. The benchmark needs unprivileged user namespaces. ImageMagick is optional for a screenshot of the private display if a trial fails.

```sh
mkdir -p build
blood --frozen build --opt 3 -o build/candidate
python tests/performance_test.py build/candidate --case smoke --runs 1
python tests/performance_test.py build/candidate --runs 3 --workers 2
python tests/performance_test.py build/candidate --case delay --runs 3 --workers 8
python tests/performance_test.py build/candidate --case epsv --runs 3
python tests/performance_test.py build/candidate --no-filezilla --direction upload --case delay --case mixed --wait-refresh --workers 2 --runs 3
python tests/performance_test.py build/candidate --case allo --direction upload --runs 3
python tests/performance_test.py build/candidate --cli --case delay --case epsv --case private --runs 3
python tests/performance_test.py build/candidate --cli --case small --runs 10
python tests/performance_test.py build/candidate --case ftps --no-filezilla --workers 2 --runs 4
python tests/performance_test.py build/candidate --cli --case delay --direction upload --policy resume --workers 2 --runs 3
python tests/performance_test.py build/candidate --cli --case listonly --direction upload --workers 2 --runs 3
```

Add an earlier MiFTP executable before the candidate to compare both with FileZilla. Give each binary a unique filename. Use `--direction download` or `--direction upload` for a single direction. Each trial prints one JSON record with file counts, bytes, elapsed seconds, rates, transfer sessions and FTP commands. Median times follow the individual records.

Use `--cli` to time whole MiFTP commands with the same private filesystem and loopback server. This mode needs Bubblewrap and Python with pyftpdlib. It skips X11, D-Bus and FileZilla. Use `--no-filezilla` for a MiFTP-only desktop run.

## What the timers measure

| JSON field | Interval |
| --- | --- |
| `action_s` | Desktop command through final upload metadata or publication, or the server's last download completion. |
| `ready_s` | Desktop command until every destination name, byte count and whole-second timestamp is visible. Includes polling and the final metadata scan. |
| `action_queue_s` | Desktop command through the successful MiFTP queue checkpoint and observed destination state. |
| `seconds` | First RETR or STOR through the last completed data channel. Includes commands between files. The rates use this interval. |
| `publish_s` | First STOR through the last successful MFMT or RNTO response. Includes final timestamp and rename work. |
| `session_spread_s` | Time from the first RETR or STOR until every session that transferred a file has issued its first RETR or STOR. Zero with one session. |
| `cpu_s` | User and system CPU seconds of the MiFTP process, including shutdown and the desktop harness grace interval. |
| `wall_s` | MiFTP CLI launch through process exit, including login, scanning, all transfers and publication. |
| `queue_s` | MiFTP desktop launch until the harness observes the destination sizes, timestamps and saved successful queue outcome. Polling runs about every 20 ms. |
| `refresh_s` | With `--wait-refresh`, time from the last successful rename through the desktop’s final free-space request on the loopback test server. |
| `before_data_s` and `after_data_s` | Portions of the MiFTP CLI or desktop interval before the first RETR or STOR and after the last completed data channel. |

Only the first three timers apply to both desktop clients. FileZilla starts a transfer from the file pane after login. MiFTP restores a folder job on launch. Both intervals include new sessions and discovery after the first data request. Comparing startup or queue completion across those workflows would include the test driver's interaction delay.

Client order rotates across runs. All clients use passive FTP, binary files, equal worker limits and timestamp preservation. MiFTP uses fixed workers with Turbo and retries off except for the optional adaptive login trials below. The harness checks one transfer per file, the complete set of destination filenames, exact bytes, modification times to the second and the MiFTP exit status or desktop queue outcome. The private and partial replacement cases start with existing files. Recovery tests start with newer destinations and require every file to be skipped. Other cases use empty destinations. All data is generated locally.

| Workload | Files per direction | Server conditions |
| --- | ---: | --- |
| Recovered queue (`recovered`, `recovered-delay`) | 256 or 16 × 8 KiB | Newer destinations on loopback, with 40 ms per command for the smaller queue |
| Small files (`small`, `wide`) | 300 or 4,200 × 8 KiB | Local loopback |
| Control delay | 16 × 8 KiB | Each FTP command waits 40 ms in its own session thread |
| Missing timestamps (`missingdates`, MiFTP downloads) | 16 × 8 KiB | 40 ms per command, no Modify in MLSD, MDTM supported |
| Missing timestamps in a large folder (`wide-dates`, MiFTP downloads) | 4,200 × 8 KiB | 1 ms per command, no Modify in MLSD, MDTM supported |
| Mixed folder (`mixed`) | 3 folders each containing files of 0 B, 8 KiB, 128 KiB and 2 MiB | Each FTP command waits 40 ms |
| EPSV refusal (`epsv`) | 16 × 8 KiB | Same delay, with EPSV advertised in FEAT and refused with 502 |
| Unnecessary allocation (`allo`) | 16 × 8 KiB | Same delay, with ALLO advertised in FEAT and answered with 202 |
| Private replacement (`private`, CLI only) | 16 × 8 KiB | Same delay, replacing existing files and checking each retains mode 0600 |
| Legacy FTP (`listonly`, CLI uploads) | 16 × 8 KiB | Same delay, only MFMT advertised and SIZE refused with 502 |
| Explicit FTPS (`ftps`, MiFTP only) | 300 × 8 KiB | Temporary test CA, encrypted control and data connections required |
| Delayed explicit FTPS (`ftpssingle`, `ftpsdelay`) | Folder of 1 or 16 × 8 KiB | Same TLS protections, 40 ms per command |
| Large explicit FTPS (`ftps-large`, MiFTP only) | 1 × (128 MiB + 11 B) | Same certificate and encryption requirements |
| Bandwidth limit | 1 × 9 MiB | pyftpdlib throttles the single data channel at 4 MiB/s |

The optional CLI login trials use adaptive scheduling, two retries, no Turbo and 1 KiB files. The server counts the scanner against its login limit and rejects excess USER commands with a 421 reply. `admit-two` and `admit-four` use 4,000 files, 0.5 ms per command and two or four simultaneous logins. `admit-dates` and `admit-wide-dates` omit Modify from MLSD, allow four logins and support MDTM. The former uses 4,210 files with 0.3 ms delay, the latter 8,400 without delay. Each JSON record includes accepted logins, refusals, refusals after the first RETR and files read on the scanner's control session. Compare `accepted` and `sessions` to see how many logins never transferred a file.

```sh
python3 tests/performance_test.py ./before ./after --cli --direction download --workers 8 --runs 4 --case admit-two --case admit-four --case admit-dates --case admit-wide-dates
```

The delay models command overhead only. It does not model packet loss, congestion or a particular WAN. The bandwidth limiter allows bursts, so a short sample may exceed the nominal cap.

## When MLSD omits modification times

For a flat folder on direct passive FTP, authenticated workers can help the scanner check missing modification times under all four conflict policies. Both folder listings and all 16 MDTM replies completed before the first RETR in these trials. The time saved was in discovery.

With Overwrite and 40 ms per command, the median CLI time from launch to exit fell from 1.873 to 1.591 s with two workers and from 1.391 to 0.909 s with eight. With complete timestamps, the eight-worker median was 0.823 vs 0.822 s. Each case used five alternating pairs. In three desktop pairs with missing timestamps and eight workers, median launch to saved result fell from 1.727 to 1.245 s. Command and login counts matched within each comparison.

The first build extended sharing from Overwrite if newer to Overwrite. A second build also covered Skip and Resume. In three CLI pairs each with eight workers, the median fell from 1.396 to 0.912 s with Skip and from 1.394 to 0.932 s with Resume. Individual runs varied. One baseline Skip run took 2.474 s and one revised Resume run took 1.342 s. These timings used empty destinations. Separate network tests checked equal-size skips, an existing partial file and incomplete timestamp replies under each applicable policy.

These Linux loopback trials used three logical CPUs, pyftpdlib 2.0.1 and Blood 0.0.23 at `--opt 3`. Binary SHA-256 prefixes were `540a46ea675d` for the baseline, `830f2112cec5` for the first build and `9d75e6733628` for the second.

~~~sh
python3 tests/performance_test.py ./before ./after --cli --direction download --case missingdates --workers 2 --runs 5
python3 tests/performance_test.py ./before ./after --cli --direction download --case missingdates --case delay --workers 8 --runs 5
python3 tests/performance_test.py ./before ./after --no-filezilla --direction download --case missingdates --workers 8 --runs 3
python3 tests/performance_test.py ./before ./all --cli --direction download --case missingdates --workers 8 --runs 3 --policy skip
python3 tests/performance_test.py ./before ./all --cli --direction download --case missingdates --workers 8 --runs 3 --policy resume
~~~

### When the folder exceeds the ready queue

On direct passive FTP, a flat download can use authenticated workers to request missing timestamps even when the folder has 4,096 files or more. MiFTP holds at most 4,096 requests in each batch. It waits for the complete inventory and all timestamp replies before downloading the first file. The scanner then hands its authenticated connection to the first worker before the ready queue can block discovery.

On December 28, 2026, four alternating desktop pairs downloaded 4,200 files of 8 KiB each on Linux. Both clients used eight workers and shared three logical CPUs with pyftpdlib 2.0.1 and the virtual display. Blood 0.0.23 built the two revisions with `--opt 3` (SHA-256 prefixes `52662b6080f8` and `bc4b04b59601`). Times below are medians in seconds.

| Workload | Launch to first RETR | First RETR to last data channel | Launch to saved result | Client CPU |
| --- | ---: | ---: | ---: | ---: |
| MLSD omitted Modify, 1 ms per command | 5.414 → 1.324 | 2.215 → 2.001 | 7.924 → 3.432 | 1.423 → 1.111 |
| Complete dates, no delay | 0.383 → 0.170 | 1.096 → 1.179 | 1.493 → 1.424 | 0.936 → 0.896 |

With missing dates, the revised client finished sooner in all four pairs. Both builds sent 4,200 MDTM commands and 4,200 RETR commands per trial. Login count fell from nine to eight. With complete dates, command counts matched and the data interval grew. All trials checked file names, contents and timestamps.

~~~sh
python3 tests/performance_test.py ./before ./after --no-filezilla --direction download --case wide-dates --case wide --workers 8 --runs 4
~~~

## How server concurrency affects small uploads

The default server for `small` and `wide` handles all FTP sessions in one event loop. Add `--process-server` to run one pyftpdlib process per session. This lets the server handle commands on several cores. The option supports `smoke`, `small` and `wide` without `--verify` or `--wait-refresh`. Each JSON result for this mode includes `"process_server": true`.

```sh
python3 tests/performance_test.py build/candidate --case small --case wide --direction upload --workers 8 --runs 4
python3 tests/performance_test.py build/candidate --case small --case wide --direction upload --workers 8 --runs 4 --process-server
```

On December 28, 2026, MiFTP (`7a07c497110b`) and FileZilla 3.72.1 shared three logical CPUs with pyftpdlib 2.0.1 on Linux. Both desktop clients used eight workers on plain FTP. Each row gives the median `publish_s` from four alternating pairs, measured from the first STOR through the last successful timestamp update or rename. All 72,000 files passed name, byte and timestamp checks.

| Server | Files | MiFTP | FileZilla | Pairs faster in MiFTP |
| --- | ---: | ---: | ---: | ---: |
| One event loop | 300 | 0.215 s | 0.186 s | 0/4 |
| One event loop | 4,200 | 3.346 s | 2.816 s | 0/4 |
| One process per session | 300 | 0.170 s | 0.211 s | 3/4 |
| One process per session | 4,200 | 1.915 s | 2.480 s | 4/4 |

FileZilla wrote each file directly to its final name. MiFTP sent four additional commands per file to check the staged size (SIZE), check the destination (MLST) and publish by rename (RNFR and RNTO). These commands added work to the shared event loop. With one process per session, server work could overlap across sessions. Process startup, CPU availability, storage and network delay can all change the result.

## Small files and delayed acknowledgements

Some FTP servers hold a short completion reply until the client acknowledges the preceding reply. This can add a delay to every small file. On Linux, MiFTP watches for a wait of at least 20 ms while reading a completion or a split reply. It then asks TCP to acknowledge these messages promptly for the rest of that connection. The hint is optional and applies only to direct FTP and FTPS control connections. MiFTP still waits for the final reply and completes all file checks.

On December 27, 2026, two optimized Linux builds ran in alternating order on a private pyftpdlib server. The baseline was `b15d71e` (binary `b938c0f30d0f`). The other build added the adaptive acknowledgement hint (`7a2d55937e91`). Each file was 8 KiB. Times are medians from command launch through exit. The server option `--nagle` enables coalescing on the control socket by switching off TCP_NODELAY.

| Workload | Server | Workers | Pairs | Before | With hint | Client CPU before → after |
|---|---|---:|---:|---:|---:|---:|
| Download 300 files | Nagle | 2 | 4 | 6.561 s | 0.267 s | 0.102 → 0.064 s |
| Upload 300 files | Nagle | 2 | 4 | 6.801 s | 0.545 s | 0.121 → 0.094 s |
| Upload 4,200 files | Default | 8 | 14 | 3.469 s | 3.408 s | 0.822 → 0.826 s |

With Nagle enabled the new build finished sooner in all eight comparisons. On the default server the results were close. The new build used less CPU in seven of 14 trials. The same commands and session counts were recorded in each pair. All 122,400 transferred files passed the content and timestamp checks. Real-world gains depend on server socket settings and network conditions.

~~~sh
python3 tests/performance_test.py before after --cli --case small --nagle --workers 2 --runs 4
python3 tests/performance_test.py before after --cli --case wide --workers 8 --direction upload --runs 6
python3 tests/performance_test.py after before --cli --case wide --workers 8 --direction upload --runs 8
~~~

## Large files and concurrent uploads

On Linux a verified plain FTP download can check each full 2 MiB buffer while writing it. The write still checks that the temporary file belongs to this transfer. MiFTP waits for both operations before reusing the buffer. This runs on a fresh transfer with spare CPU capacity and a single active transfer. A resumed file still needs verification of the earlier bytes.

For large, simultaneous Linux FTP uploads, a worker starting with at least four active uploads uses 512 KiB reads. A file that fits into one 2 MiB buffer keeps that buffer. Encrypted connections and segmented transfers retain their existing I/O sizes. The client keeps the same temporary-file, timestamp, size and destination checks for each file.

These are medians from paired Linux CLI runs on December 27, 2026. Each pair alternated which build went first. Wall time includes startup, the requested transfers and exit. CPU time covers the client. The upload comparison starts with the verified-download change already applied.

| Workload | Pairs | Earlier wall | Updated wall | Earlier CPU | Updated CPU |
|---|---:|---:|---:|---:|---:|
| One verified download, 128 MiB + 11 bytes | 6 | 327 ms | 292 ms | 312 ms | 318 ms |
| 16 uploads, 8 MiB + 13 bytes each | 10 | 106 ms | 101 ms | 100 ms | 72 ms |
| 32 uploads, 4 MiB + 17 bytes each | 10 | 151 ms | 144 ms | 146 ms | 104 ms |

The verified download finished sooner in six of six pairs and used slightly more CPU. The two upload batches finished sooner in seven and nine pairs respectively. Both used less CPU in every pair. Small-file timing varied in separate checks. These numbers describe a private loopback server with pyftpdlib 2.0.1. Network latency, server limits and storage can dominate on another connection.

Use Blood 0.0.23 with `--opt 3`. SHA-256 prefixes for the earlier binaries were `70da148ec2e6` for downloads and `e9a558e412fb` for uploads. The combined build was `7dcf82dea463`. To compare two binaries with unique names, run the updated harness from this checkout.

~~~sh
python3 tests/performance_test.py ./before ./after --cli --verify --case large --direction download --workers 8 --runs 6
python3 tests/performance_test.py ./before ./after --cli --case parallel --direction upload --workers 16 --runs 10
python3 tests/performance_test.py ./before ./after --cli --case burst --direction upload --workers 32 --runs 10
~~~

The fixture has no server-side hash command. With `--verify`, the harness requires one additional read per file. The `seconds` field includes the verification reads. The `payload_s` field ends at the last first pass, which may overlap earlier readbacks from other workers. Reported throughput counts each file once. Use `--cli` or `--no-filezilla` for verification or more than ten simultaneous transfers. Desktop comparisons with FileZilla retain a shared limit of ten.

### Linux CPU usage with many uploads

With more than eight active uploads, MiFTP can use Linux `sendfile` for an ordinary plain FTP upload larger than 2 MiB. This avoids copying file data through the worker buffer. A rate limit or unsupported file system switches back to buffered reads at the exact byte offset. Small batches, TLS, SFTP and multi-stream slices keep their existing paths. Applying the same change to a single file made the initial trial slower.

These medians come from ten alternating pairs per row. The client and loopback server shared three logical CPUs. The benchmark used the same `parallel` and `burst` cases as above, both with 16 workers. SHA-256 prefixes were `a3b525ca89d3` and `8952d79662e7`.

| Workload | Client CPU before | After | Wall before | After | Through publication before | After |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 16 × (8 MiB + 13 B) | 59.7 ms | 34.2 ms | 113.2 ms | 113.1 ms | 99.0 ms | 97.9 ms |
| 32 × (4 MiB + 17 B) | 63.9 ms | 34.4 ms | 135.5 ms | 135.1 ms | 118.6 ms | 120.1 ms |

Client CPU time fell in all 20 pairs. Median elapsed time changed by less than 0.3%. The tests checked every output file and timestamp.

A separate ten-pair repeat compared `48b0d29` with `412e96951fce` using the 32-file burst. At 16 workers the median client CPU time fell from 62.9 to 33.7 ms, and at 32 workers from 75.5 to 37.6 ms. Wall time changed by less than 0.5% in both cases. The threshold uses the number of active uploads when a file starts sending. A new bandwidth limit applies after the in-flight send, which can be up to 2 MiB per worker.

~~~sh
python3 tests/performance_test.py ./before ./after --cli --direction upload --case parallel --case burst --workers 16 --runs 10
~~~

### When an upload receiver stops reading

Linux plain FTP transfers using `sendfile` briefly poll a blocked socket. After two milliseconds without progress, a worker can yield to other tasks for up to 16 ms. A successful write resets the delay. As the inactivity deadline approaches the worker returns to short polls. This change leaves the waits for encrypted transfers alone.

Six trials per executable used three logical CPUs, nine concurrent uploads of 8 MiB plus a short tail each, and a loopback server that waited two seconds before reading. Each run checked the complete destination set and every byte. These are medians for the client from launch through exit.

| Build | Client CPU | Voluntary context switches | Elapsed |
| --- | ---: | ---: | ---: |
| Original `48b0d29` | 64.6 ms | 1,453 | 2,215 ms |
| Initial direct file sends (`649c4a8b6646`) | 196.8 ms | 17,299 | 2,202 ms |
| Direct sends with bounded waits (`d23690242a28`) | 46.4 ms | 1,634 | 2,175 ms |

The revised waits reduced CPU use even relative to the original buffered path. Wake-up latency can increase by part of one wait. Elapsed times varied across runs, including a 3.23 s outlier for the original build. These observations do not establish a speed advantage on slow links.

~~~sh
python3 tests/recovery_test.py --stalls ./before ./after --runs 6
~~~

### Verifying large uploads

On a fresh FTP or FTPS upload of at least 8 MiB, MiFTP can hash the local source while the publishing connection verifies the staged copy. This requires one active transfer, spare worker capacity and no previously approved source digest. The server finishes setting metadata before either check starts. Both checks must succeed before publication.

On December 27, 2026, six alternating pairs per protocol uploaded one 128 MiB file with an 11-byte tail to a private loopback server. Each command used one STOR and one verification RETR. Command counts, bytes and timestamps matched in every pair. The following medians are milliseconds. Publication starts at the first STOR and ends after the final rename. Wall time includes startup and exit.

| Verified upload | Publication | Wall | Client CPU | Faster publication |
|---|---:|---:|---:|---:|
| FTP | 295 → 205 | 323 → 230 | 234 → 254 | 6/6 |
| Explicit FTPS | 665 → 584 | 713 → 640 | 395 → 393 | 6/6 |

The FTP checks finished sooner and consumed more client CPU time in the median. The FTPS upload used similar CPU time in both builds. The Linux trials used three logical CPUs on a Ryzen 7 5700X3D, Blood 0.0.23 with `BLOOD_CPU=generic` and `--opt 3`, pyftpdlib 2.0.1 and pyOpenSSL 25.0.0. The executable SHA-256 prefixes were `fed5143094c1` for `b7b6495` and `418f6c0c7dea` for the build with overlapping verification. These runs used freshly generated local files. A remote server, slower storage or a link with less bandwidth can change the result.

~~~sh
python3 tests/performance_test.py ./before ./after --cli --verify --case large --direction upload --workers 8 --runs 6
python3 tests/performance_test.py ./before ./after --cli --verify --case ftps-large --direction upload --workers 8 --runs 6
~~~

### Large desktop uploads without verification

On the same Linux system, four alternating pairs compared the second MiFTP build with FileZilla 3.72.1 over plain FTP. Both clients had eight workers and preserved timestamps. Times are medians from the first STOR through the last successful timestamp or rename. These ordinary transfers do not use the verification change above.

| Workload | MiFTP | FileZilla | Pairs faster in MiFTP |
|---|---:|---:|---:|
| One file of 128 MiB + 11 bytes | 118 ms | 136 ms | 4/4 |
| 16 files of 8 MiB + 13 bytes each | 147 ms | 166 ms | 3/4 |

The harness checked every name, byte and timestamp in all 16 trials. MiFTP took 757 ms and 820 ms respectively from launch through saved queue results. FileZilla starts from a logged-in window, so the harness only compares the transfer intervals.

~~~sh
python3 tests/performance_test.py ./after --case large --case parallel --direction upload --workers 8 --runs 4
~~~

## Small files on servers with limited metadata

A server may advertise MLST, the command for checking one file, yet return no size for a temporary upload. If the replacement already needs a directory listing to check permissions, MiFTP now checks both the temporary file and the original in that same fresh listing. A reported size mismatch, missing temporary file, symbolic link or changed destination still stops the replacement.

The table shows medians for 16 files of 8 KiB on a private pyftpdlib 2.0.1 server with two workers and a 40 ms delay per command. Blood 0.0.23 built both versions with `--opt 3`. The upload comparison used five alternating pairs based on `8779159`, with executable SHA-256 prefixes `1f0a6fc80da4` and `2bfdde999cb2`. The download comparison used six pairs based on `5f9b463` with and without the listing-session reuse in `1519300`. The tests checked every file.

| Workload | Before | After |
|---|---:|---:|
| Replace 16 files, whole command | 5.17 s | 3.85 s |
| First upload through final publication | 4.54 s | 3.22 s |
| MLSD and LIST commands per replacement batch | 34 of each | 18 of each |
| Download a folder, whole command | 1.44 s | 1.32 s |
| Download time before first payload | 825 ms | 622 ms |
| First through last download payload | 611 ms | 690 ms |

Downloads started sooner and the login count fell from three to two. The first transfer can begin while the second connection is still opening. The measured interval between the first and last payload grew. With no artificial delay, 300 downloads took 129 vs 138 ms initially and 127 vs 126 ms in a ten-pair repeat. These trials establish no consistent speedup on a low-latency connection.

~~~sh
python3 tests/performance_test.py ./before ./after --cli --case partial --direction upload --workers 2 --runs 5
python3 tests/performance_test.py ./before ./after --cli --case delay --case small --direction download --workers 2 --runs 6
~~~

## Worker limits on a delayed connection

This desktop comparison used MiFTP binary `9abe770f5e7a`, FileZilla 3.72.1 and pyftpdlib 2.0.1 on three Linux CPU cores. Each `--case delay` trial transferred 16 files of 8 KiB with 40 ms added to each command in its own session. The table gives medians in seconds from three trials per client and worker limit. Uploads include final publication (`publish_s`). Downloads end with the last data channel (`seconds`). All 60 trials passed.

| Workers | MiFTP upload | FileZilla upload | MiFTP download | FileZilla download |
| ---: | ---: | ---: | ---: | ---: |
| 2 | 2.227 | 0.976 | 0.699 | 0.627 |
| 4 | 1.097 | 0.570 | 0.414 | 0.304 |
| 5 | 1.090 | 0.491 | — | — |
| 6 | 0.811 | 0.485 | 0.327 | 0.213 |
| 7 | 0.812 | 0.486 | — | — |
| 8 | 0.529 | 0.567 | 0.249 | 0.130 |

MiFTP used EPSV, STOR and MFMT, checked the staged size with SIZE and the destination with MLST, then published with RNFR and RNTO. FileZilla used PASV, STOR to the final name and MFMT. With two workers each MiFTP session sent eight files. The timer started after the first EPSV, leaving 55 delayed commands per session and a 2.200 second minimum on this server.

The server also recorded the first transfer time on each session. With eight workers, all MiFTP sessions started STOR within 3 ms. FileZilla staggered its directory changes and the last session started STOR after about 486 ms. For downloads MiFTP used the inventory connection for the first RETR while other sessions finished signing in. Their first RETRs followed about 125 ms later. The shared timers exclude all work before the first payload command. These differences depend on the folder size and server and do not indicate which application completes the entire action sooner.

## Desktop comparison with connection reuse

On December 27, 2026, MiFTP `76b121b` (optimized binary `bd4710a55fa7`) and FileZilla 3.72.1 completed 60 more loopback trials using pyftpdlib 2.2.0. The harness checked 7,596 files. Each number is the median elapsed time in seconds over three trials per client. Upload time includes the final timestamp or rename. Download time ends when the last data channel completes.

| Workload | Workers | MiFTP download | FileZilla download | MiFTP upload | FileZilla upload |
| --- | ---: | ---: | ---: | ---: | ---: |
| 300 small files | 2 | 0.109 | 0.235 | 0.212 | 0.175 |
| 300 small files | 8 | 0.074 | 0.128 | 0.218 | 0.177 |
| 16 files with 40 ms command delay | 2 | 0.607 | 0.615 | 2.217 | 0.970 |
| 16 files with 40 ms command delay | 8 | 0.125 | 0.132 | 0.532 | 0.565 |
| One file with a bandwidth cap | 2 | 2.012 | 2.008 | 2.016 | 2.013 |

MiFTP finished small downloads sooner and FileZilla finished small uploads sooner at both worker limits. With two workers, FileZilla finished the delayed upload in less than half the time. Eight workers narrowed that difference. The bandwidth cap left very little separation. These results include normal run-to-run variation. The most meaningful comparison is between clients in the same set of trials.

With two workers the MiFTP desktop took 0.889 s for the small download, 0.725 s for the small upload and 3.969 s for the delayed upload from launch through saved queue results. The harness does not measure an equivalent launch interval for FileZilla.

## Starting a folder upload

When uploading one flat folder with 1 to 4,095 files on a direct, passive FTP connection, MiFTP can reuse the scanner connection for the first file. It starts other permitted logins while checking the remote folder. No worker writes a file until the checks finish. This applies to ordinary overwrite jobs on servers with MLSD and MLST. Cut, synchronization, recovery, Turbo and encrypted transfers use their existing setup.

Four pairs in each interface compared `9e88cae` (binary `bd36485b108f`) with `76b121b` (`bd4710a55fa7`). The server delayed each command by 40 ms. All 256 files passed the content and timestamp checks. Each run sent 16 files of 8 KiB using two workers.

| Median interval | Earlier | With reuse |
| --- | ---: | ---: |
| Desktop launch to saved successful result | 4.239 s | 3.943 s |
| Desktop first upload to final rename | 2.221 s | 2.220 s |
| CLI launch to exit | 2.952 s | 2.748 s |
| CLI first upload to final rename | 2.219 s | 2.217 s |

Each run saved one login. File-by-file size checks, timestamp setting, verification of the temporary name and final renames were unchanged. The savings are in setup. On loopback without added delay the earlier prototype had almost identical median launch-to-exit times over ten pairs of 300 files, about 0.238 seconds. The client closes unused logins after a failed listing or a cancelled job. An in-flight directory command can still take up to the configured timeout.

~~~bash
python3 tests/performance_test.py before after --direction upload --case delay --workers 2 --runs 4 --cli
python3 tests/performance_test.py before after --direction upload --case delay --workers 2 --runs 4 --no-filezilla --wait-refresh
~~~

### One file at a time

A standalone upload and a folder containing one file can now use the same handoff. Both still check the destination before sending data and again before the final rename. The following medians compare `321f7ed` (executable `fa3f9bed53a2`) with the handoff change alone (`1f689d17f69d`) on Linux using Blood 0.0.23 at `--opt 3` and pyftpdlib 2.0.1. Each file was 8 KiB with a 40 ms delay per control command. Both clients allowed two workers.

| Selection | CLI launch to exit, six pairs | Desktop launch to saved result, four pairs |
| --- | ---: | ---: |
| File (`single`) | 0.941 → 0.740 s | 2.358 → 2.054 s |
| One-file folder (`onefolder`) | 0.981 → 0.777 s | 2.245 → 2.039 s |

All 40 trials passed. Each upload saved five setup commands, reducing logins from two to one on the CLI and from three to two on the desktop. The median interval from STOR through RNTO stayed within 3 ms in each comparison. Desktop launch time varied more than CLI time.

~~~sh
python3 tests/performance_test.py ./before ./after --cli --case single --case onefolder --direction upload --runs 6
python3 tests/performance_test.py ./before ./after --no-filezilla --case single --case onefolder --direction upload --runs 4
~~~

### Selecting multiple new files in the desktop

For 2 to 4,095 individually selected files on the same direct FTP connection, MiFTP can also keep the scanner and start peer logins during the free-space check and fresh inventory. This requires a known file type for every source, no active exclusions and no existing destination among the selected names. A file that became a folder fails its type check. Mixed selections and larger jobs continue to feed the workers during discovery.

Six alternating desktop pairs used the same Linux setup as the one-file comparison. Each restored queue contained 16 new 8 KiB files, with two workers and 40 ms per command. Compared with the one-file change alone, the executable with selection reuse (`03e5b12f8f73`) reduced logins from four to three. Median time before the first STOR fell from 1.912 to 1.720 s. Launch to saved success went from 4.396 to 4.169 s, improving in five of six pairs. The publication interval increased from 2.261 to 2.281 s. All 192 files passed the checks.

~~~sh
python3 tests/performance_test.py ./before ./after --no-filezilla --case selection --direction upload --runs 6
~~~

## Starting a saved queue over FTP

A desktop queue that starts immediately after connecting can reuse that login on direct, passive FTP. MiFTP reasserts binary mode and repeats the folder checks. Download peers defer requesting optional listing facts until their first MLST or MLSD.

The following medians compare the build with upload selection reuse (`a6c4360610f7`) and the two startup changes (`e795193d7f2e`). Each file was 8 KiB. The loopback server delayed each command by 40 ms. The desktop timer ends at saved success, the CLI timer at exit.

| Workload | Workers | Pairs | Earlier | Startup changes |
| --- | ---: | ---: | ---: | ---: |
| Desktop, download one file | 2 | 4 | 1.326 s | 1.185 s |
| Desktop, upload one file | 2 | 4 | 1.909 s | 1.774 s |
| Desktop, download a 16-file folder | 2 | 6 | 2.505 s | 2.195 s |
| Desktop, upload a 16-file folder | 2 | 6 | 4.208 s | 4.099 s |
| CLI, download a 16-file folder | 2 | 6 | 1.314 s | 1.315 s |
| CLI, download a 16-file folder | 8 | 6 | 0.879 s | 0.847 s |

Each desktop run saved one login. The 16-file desktop downloads finished sooner in all six pairs. Uploads varied more, improving in three pairs. Time from the first STOR to the last rename stayed close to 2.24 s.

### Downloading selected files

When downloading 2 to 4,095 known files from one remote folder to new destinations, MiFTP can also keep the scanner for the first file and start the other permitted logins during the fresh inventory. With 16 individually selected files, that change alone (`e795193d7f2e` to `1cbcd4fbde22`) reduced the login count by one more. Median desktop times fell from 1.990 to 1.749 s with two workers and from 1.461 to 1.267 s with eight. Each improved in all six alternating pairs. Both MLSD and LIST were retained.

~~~sh
python3 tests/performance_test.py before after --no-filezilla --case delay --workers 2 --runs 6
python3 tests/performance_test.py before after --cli --case delay --direction download --workers 8 --runs 6
python3 tests/performance_test.py after selected --no-filezilla --case selection --direction download --workers 2 --runs 6
~~~

## Listing one million remote files

For a full directory scan, MiFTP checks each LIST record against the parsed MLSD rows and discards it. It builds a name index only if the order changes. Duplicate names, incomplete replies and contradictory evidence still fail the scan.

The Linux CLI ran four times per build and workload in alternating order on loopback. The earlier build (`0d115fe01362`) retained both parsed views. The revised build (`f8d345aca018`) still buffers each complete reply for decoding. Each run checked both listing commands and every output row in MLSD order.

| LIST format and order | Earlier peak MiB | Revised peak MiB | Earlier CPU s | Revised CPU s | Earlier elapsed s | Revised elapsed s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Unix, same order | 379.2 | 251.6 | 2.621 | 2.723 | 2.852 | 2.957 |
| Unix, reverse order | 380.4 | 251.4 | 3.281 | 3.081 | 3.565 | 3.391 |
| Machine records, same order | 410.7 | 251.1 | 2.455 | 2.208 | 2.726 | 2.488 |

The December 28 build also reads fact names and lines in place, uses fixed space for the first twelve Unix fields and converts ordinary UTC timestamps directly with Blood's civil calendar. Names still come from the complete original line. Fractional seconds, leap seconds and the two boundary years of the timestamp range retain the RFC 3339 parser.

Five alternating pairs per format compared `48b0d29` (binary `c2a69e0f8919`) with the integrated build (`649c4a8b6646`). The client, server and harness shared three logical CPUs. All 30 runs checked one million output records.

| LIST format and order | Earlier peak MiB | Revised peak MiB | Earlier CPU s | Revised CPU s | Earlier elapsed s | Revised elapsed s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Unix, same order | 380.6 | 252.7 | 2.498 | 1.728 | 2.717 | 1.940 |
| Unix, reverse order | 380.3 | 252.4 | 2.655 | 1.828 | 2.887 | 2.024 |
| Machine records, same order | 410.6 | 251.9 | 2.214 | 1.360 | 2.469 | 1.610 |

Values are medians. Peak resident memory and CPU time cover only the client. Elapsed time includes server generation and reading the CLI output. The server generates records in blocks of 1,024 and creates no file per entry. This measures `ls`, excluding queue recovery and file transfers.

~~~sh
python3 tests/listing_memory_test.py ./before ./after --count 1000000 --runs 5
~~~

## Refreshing the remote folder after an upload

A successful desktop upload on plain FTP can reuse the last worker’s connection to read the remote folder. The client still asks the server for a fresh listing and available space. A temporary connection failure during the refresh allows a new login to repeat the read. MiFTP keeps the completed upload.

Four pairs per workload alternated the order of `095ac93` (binary `767f4d4758da`) and `8fc2c46` (`7c799dd95dee`). Both optimized clients used two workers and a 40 ms command delay. All 224 uploaded files passed the contents and timestamp checks. Times are medians in seconds.

| Workload | First upload to last rename | Last rename to refresh | Launch to saved queue result |
| --- | ---: | ---: | ---: |
| 16 small files | 2.220 → 2.220 | 0.403 → 0.202 | 4.430 → 4.191 |
| 12 mixed files | 1.658 → 1.658 | 0.403 → 0.202 | 3.876 → 3.694 |

The client saved five login and configuration commands after publication. The upload itself took about the same time. The refresh timer ends when the test server answers the space request. It excludes the final redraw.

## Starting a transfer over FTPS

On direct passive FTPS, MiFTP can keep the authenticated scanner for the first file. A desktop queue starting immediately after connection can also use the browser login and refresh the pane on the last upload session. Every data connection still negotiates TLS. Reuse requires matching settings and capabilities. A changed custom trust file forces a fresh login.

Four alternating pairs per workload compared `f031d31de359` and `aca1e1bf07fb` on Linux, built with Blood 0.0.23 at `--opt 3`. The explicit FTPS server used pyftpdlib 2.0.1 and pyOpenSSL 25.0.0, with a 40 ms delay per command and two workers. Each file was 8 KiB. Medians run from launch to saved success on the desktop or exit on the CLI.

| Workload | Folder of 1 file | Folder of 16 files |
| --- | ---: | ---: |
| Desktop upload | 2.674 → 1.979 s | 5.021 → 4.247 s |
| Desktop download | 2.056 → 1.431 s | 3.840 → 2.499 s |
| CLI upload | 1.212 → 0.885 s | 3.252 → 3.036 s |
| CLI download | 1.072 → 0.643 s | 1.712 → 1.511 s |

The new build finished sooner in 30 of 32 pairs. One-file folders needed one login. Uploading 16 files from the desktop required two logins, down from five. The first transfer can now begin while a second worker authenticates. On desktop folder uploads this increased the time from first STOR through last RNTO from 2.276 to 2.378 s. Desktop startup varied considerably, so these medians describe this test setup only. All 544 files passed the byte and timestamp checks.

A separate four-pair desktop upload run measured the interval from the final rename to the space reply for a single file at 0.534 → 0.206 s. The queue can save the result before that refresh finishes.

~~~sh
python3 tests/performance_test.py before after --case ftpssingle --case ftpsdelay --no-filezilla --workers 2 --runs 4
python3 tests/performance_test.py before after --case ftpssingle --case ftpsdelay --cli --workers 2 --runs 4
python3 tests/performance_test.py before after --case ftpssingle --no-filezilla --direction upload --wait-refresh --workers 2 --runs 4
~~~

A December 28 desktop repeat of the same workloads compared `48b0d29` (`c2a69e0f8919`) with the integrated changes (`a3b525ca89d3`). This comparison includes the effect of X11 software rendering. Four alternating pairs per workload gave the following median times from launch to saved queue result.

| Direction | Folder of 1 file | Folder of 16 files |
| --- | ---: | ---: |
| Download | 2.120 → 1.144 s | 2.672 → 1.827 s |
| Upload | 2.551 → 1.618 s | 4.864 → 3.707 s |

The first transfer can start before other workers log in. For the 16-file upload, time from the first STOR to the last rename increased from 2.248 to 2.356 s while the complete job finished sooner.

## Faster small transfers over explicit FTPS

On December 27, 2026, two versions of MiFTP used the same loopback FTPS server and two workers. The first was `0aaec91` (executable SHA-256 prefix `20f7606cd1e7`). The second added the TLS socket wait change in `fdc0c57` alone (`b695750007c3`). Both used Blood 0.0.23 at `--opt 3`, pyftpdlib 2.2.0 and pyOpenSSL 26.5.1. Install OpenSSL and pyOpenSSL for this test. The harness generates a new certificate for each server and gives only the corresponding client a copy to trust.

Each entry is a median in seconds. Desktop trials ran in four pairs per direction and command-line trials in six, alternating the order. The first interval runs from the first data command through the last download or published upload. The second includes startup and runs through the saved queue result or command-line exit.

| Client | Direction | Transfer before → after | From launch before → after | CPU before → after |
| --- | --- | ---: | ---: | ---: |
| Desktop | Download | 0.747 → 0.259 | 1.431 → 0.902 | 1.442 → 1.295 |
| Desktop | Upload | 1.871 → 0.582 | 2.608 → 1.284 | 1.522 → 1.287 |
| Command line | Download | 0.821 → 0.279 | 0.895 → 0.318 | 0.204 → 0.191 |
| Command line | Upload | 1.537 → 0.409 | 1.589 → 0.434 | 0.214 → 0.193 |

The client checks the socket in the direction requested by OpenSSL and continues as soon as data is available. A stalled connection still has an inactivity deadline. A missing TLS shutdown acknowledgement prevents publication.

All 40 FTPS trials and 32 plain FTP controls passed, covering 17,056 files. Each pair had identical command counts. The transfer interval improved in every FTPS pair. Plain FTP results varied. With 40 ms command delays the plain upload median stayed at about 2.216 s. On small plain uploads, CPU time rose from 0.069 to 0.077 s in the median and was higher in all four pairs. The cause is unclear. These results are specific to this Linux loopback test.

```sh
python tests/performance_test.py before after --cli --case ftps --runs 6 --workers 2
python tests/performance_test.py before after --no-filezilla --case ftps --runs 4 --workers 2
python tests/performance_test.py before after --cli --case small --case delay --runs 4 --workers 2
```

## Desktop comparison after the replacement checks

On December 27, 2026, the harness ran 60 trials covering 7,596 files. All passed the file list, byte, timestamp and session checks. Both clients used the same private display, loopback server (pyftpdlib 2.2.0), worker limits and workloads. The clients were MiFTP `99c7b9d` at `--opt 3` (binary SHA-256 prefix `8d14caaeec9b`) and FileZilla 3.72.1 (CachyOS package `3.72.1-3.1`). Each value is a median of three trials in seconds, with smaller values indicating less time.

| Workload | Workers | MiFTP download | FileZilla download | MiFTP upload | FileZilla upload |
| --- | ---: | ---: | ---: | ---: | ---: |
| 300 small files | 2 | 0.076 | 0.145 | 0.227 | 0.192 |
| 300 small files | 8 | 0.078 | 0.123 | 0.208 | 0.152 |
| 16 files with 40 ms command delay | 2 | 0.608 | 0.618 | 2.249 | 0.977 |
| 16 files with 40 ms command delay | 8 | 0.129 | 0.129 | 0.527 | 0.567 |
| One file with a bandwidth cap | 2 | 2.014 | 2.013 | 2.016 | 2.020 |

Downloads measure the first RETR through the last data channel. Uploads include the last timestamp or rename command. Both intervals exclude work before the first transfer request. They include any further scanning and connection setup. For perspective, with two workers the complete MiFTP launch through saved queue result took 0.645 s for the small-file download, 0.846 s for the upload and 4.521 s for the delayed upload. The harness lacks a matching end-to-end timer for FileZilla.

MiFTP finished the small-file download interval sooner at both worker counts. FileZilla finished the small-file uploads sooner. The biggest difference was uploading over delayed connections with two workers. MiFTP writes a private file, checks its size, sets the timestamp, rechecks the destination name and renames the finished copy. The server log recorded 16 commands each for SIZE, MFMT, MLST, RNFR and RNTO on the 16-file upload. Eight workers overlapped enough of that work to close the gap in this test. Bandwidth-limited results were very close. These measurements cannot predict performance on every server.

To reproduce both worker limits, build with `blood --frozen build --opt 3 -o build/candidate` and run the three-trial, two-worker command above plus `python tests/performance_test.py build/candidate --case delay --case small --runs 3 --workers 8`.

### Reducing extra requests for new files

These are paired **command-line** uploads to empty folders. The time includes login, discovery, publication and exit. Each row uses the median of three runs with two workers, 16 files of 8 KiB and a 40 ms delay on each control command. All files, timestamps and session counts were checked.

| Test | Before | After | SIZE requests per batch |
| --- | ---: | ---: | ---: |
| Resume on an empty destination | 3.231 s | 2.910 s | 32 → 16 |
| Skip equal sizes on an empty destination | 3.240 s | 2.919 s | 32 → 16 |
| Default overwrite on the same server | 2.984 s | 2.984 s | 16 → 16 |
| Default overwrite on a LIST-only server | 3.050 s | 2.769 s | 16 → 2 |

For the first three rows, the executable changed from `70fa368bdff9` to `003386d27324` (SHA-256 prefixes). A fresh inventory already showed that the name was available. MiFTP kept the size check on the staged file and the destination check before renaming. A file appearing after the scan now stops the upload even if it happens to have the expected size. For the second row, pass `--policy skip` to the delay test.

The fourth row compares `003386d27324` and `bfff3cb11616`. A worker remembers a definite SIZE refusal for its current connection. Each publication checks both names using one current directory listing, including the staged file's size. That still means **17 listings** for 16 new files on this legacy server. For unchanged files under **Overwrite if newer**, the [recovery test](../tests/recovery_test.py) checks that 40 matching entries share one inventory on a server without MDTM.

### Cost of stricter verification

The [publication tests](../tests/publication_test.py) count reads for both verification modes. With 4 MiB each for the existing file and its replacement, a verified upload read back 4 MiB on a server without XSHA256. The earlier `--verify-existing` path read 12 MiB, including the original twice. The current strict replacement checks the pair again. With the same file sizes this takes 20 MiB of readback, three reads of the original and two of the temporary file. A seven-pair local trial with two 4 MiB files took 28.4 ms before and 34.1 ms after the change. Ordinary uploads kept their 17 commands and took about 13.8 ms in both builds over 21 pairs. This extra work protects against edits made while the other file is being checked. It applies only to replacement, and the last original check still cannot make the server rename conditional. Both download modes read 8 MiB. With XSHA256 the uploads needed no data-channel readback and downloads read 4 MiB. The paired strict upload took 29.8 and 34.7 ms, with three and five checksum commands. Additional server hash operations still take time. These are separate CLI checks. The desktop comparison above uses ordinary transfers.

## Connection reuse and integrity checks

Tests on December 26, 2026 used CachyOS Linux 7.3.8, a Ryzen 7 5700X3D, tmpfs and pyftpdlib 2.2.0. Values are median seconds across three runs with two workers unless indicated. The build IDs below are SHA-256 prefixes for optimized executables.

### Whole MiFTP commands

| Workload | Direction | Before mode checks | Mode checks | Dual listings | Connection reuse |
| --- | --- | ---: | ---: | ---: | ---: |
| Control delay | Download | 1.388 | 1.506 | 1.624 | 1.425 |
| Control delay | Upload | 2.560 | 2.752 | 2.840 | 2.649 |
| EPSV refusal | Download | 1.744 | 1.863 | 2.109 | 1.504 |
| EPSV refusal | Upload | 2.896 | 3.113 | 3.271 | 2.746 |
| Private replacement | Download | — | 1.505 | 1.625 | 1.424 |
| Private replacement | Upload | — | 3.865 | 3.975 | 3.777 |

The first three builds were `73ba7c063a3e`, `5fa0d5562f99` and `7e5ca50edf1f`. The last column uses `18ccd20d02c8` for fresh destinations and `4a49336cf25d` for private replacements. The latter adds desktop session reuse. The private workload starts with builds that support remote mode checks. Earlier milestones include other changes, so the command counts matter when interpreting these times.

- Mode negotiation added one OPTS per connection. A fresh folder upload also read a shared directory inventory. Checking both MLSD and LIST exposed links hidden by one view. With both checks, the 16-file download used two MLSD and two LIST commands for the parent and payload together.
- Reusing the initial login removed one USER, PASS, TYPE and two OPTS commands. The two file workers kept independent sessions. On a server that rejected EPSV, remembering permanent refusals per session reduced failed commands from 20 to 3 on downloads and 18 to 3 on uploads. In a separate paired test, that fix alone (`bb2f737dcc37`) cut whole-command times from 2.110 to 1.706 seconds down and 3.244 to 2.917 seconds up.
- Every private upload batch issued 48 MLST and 16 SITE CHMOD commands. MiFTP inspected each destination and temporary file, applied the original access bits and verified the change before renaming. All 288 private replacements across both directions retained mode 0600.
- For 300 files with no added delay, the first three-run sample was noisy. Ten alternating trials of the dual-listing and desktop-reuse builds gave 0.094 and 0.093 seconds down, 0.193 and 0.194 seconds up. These differences do not establish a loopback speedup.

### Desktop uploads

Forwarding the authenticated preflight connection to the scanner removed a separate login. In paired trials of `18ccd20d02c8` and `4a49336cf25d`, each batch used five logins instead of six. The scanner still read fresh directory contents and each transfer worker kept its own connection.

| Workload | Launch to first STOR before | After | Launch to saved outcome before | After |
| --- | ---: | ---: | ---: | ---: |
| Control delay | 1.945 | 1.734 | 4.263 | 3.957 |
| EPSV refusal | 2.120 | 1.866 | 4.509 | 3.996 |
| Small files | 0.530 | 0.584 | 0.808 | 0.807 |

The delayed trials saved about 0.21–0.25 seconds before the first STOR. Queue timing also varies with refresh and persistence. The first STOR through final publication interval stayed near 1.90 seconds in both delayed cases.

### Comparison with FileZilla 3.72.1

The following separate runs used the same Xvfb display settings and server for FileZilla and MiFTP `4a49336cf25d`. The download column measures RETR through the last data channel. The upload column includes publication through the last MFMT or RNTO. Both include work overlapping the first transfer and exclude the preceding setup.

| Workload | Worker limit | MiFTP download | FileZilla download | MiFTP upload | FileZilla upload |
| --- | ---: | ---: | ---: | ---: | ---: |
| Small files | 2 | 0.085 | 0.183 | 0.196 | 0.206 |
| Control delay | 2 | 0.608 | 0.619 | 1.908 | 0.972 |
| Control delay | 8 | 0.126 | 0.128 | 0.448 | 0.565 |
| Bandwidth limit | 2 | 2.013 | 2.013 | 2.019 | 2.014 |

All 48 trials passed, covering 3,996 files. MiFTP finished the small-file download interval sooner. Small-file upload times varied between runs. FileZilla was faster on delayed uploads with two workers. MiFTP was faster with eight, even counting the last rename. The server saw eight transfer sessions for both clients in those trials. Each MiFTP upload retained the SIZE check and temporary-file rename. The result depends on worker limits, server behavior and batch size. The shared timers do not establish which desktop finishes an entire user action first.

### Unnecessary storage allocation

Some FTP servers advertise ALLO and then reply that allocation is unnecessary. In three trials of 16 uploads with a 40 ms command delay, MiFTP reduced ALLO requests from 16 per batch to one per transfer session. The two-worker CLI median from launch to exit fell from 2.963 to 2.684 seconds.

These desktop medians in seconds compare MiFTP builds `c92236fecfc9` and `5dc79a540394` with FileZilla 3.72.1. Publication starts at the first STOR. Queue time starts at MiFTP launch and ends at the saved outcome.

| Server | Workers | Publication before | After | FileZilla publication | Queue before | After |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| ALLO returns 202 | 2 | 2.183 | 1.898 | 0.973 | 4.577 | 4.082 |
| ALLO returns 202 | 8 | 0.488 | 0.448 | 0.565 | 2.492 | 2.472 |
| No ALLO advertised | 2 | 1.898 | 1.898 | 0.970 | 4.088 | 4.086 |

With two workers the first STOR occurred at 1.915 and 1.917 seconds on the ALLO server. The saving came after the first request on each session. The ordinary server showed no measurable improvement. Both MiFTP builds retained the SIZE check, timestamp and two-step rename on every upload.

### Individual uploads to ftpsrv

The tuned ftpsrv server returns `550 No such file or directory` without a terminal period when MLST cannot find a file. MiFTP used to follow that reply with MLSD and LIST for every new destination. This repeatedly read a growing directory. MiFTP now recognizes this exact reply on servers advertising both TURBO and MLST. Other ambiguous replies still require further checks.

The [isolated scale test](scale.md) ran with `--flat --workers 1 --files 1000` and no UI probe. Linux `taskset -c 15` confined the client, server and harness to one logical CPU. Each trial used fresh destinations on local F2FS storage. Three trials per build alternated which build ran first. All files and saved outcomes passed verification.

| Median seconds from launch to saved outcome | Before (`8e11230af1fd`) | After (`c92236fecfc9`) |
| --- | ---: | ---: |
| Upload | 4.78 | 1.46 |
| Return download | 0.37 | 0.46 |

Uploads took 3.93–5.94 seconds before and 0.93–1.47 seconds after. The download intervals overlapped at 0.36–0.41 and 0.36–0.47 seconds respectively. The harness polls every 50 ms. The missing-destination check applies to uploads in this workload.

## Earlier data-channel comparison on December 26, 2026

This run used a Ryzen 7 5700X3D with 16 logical CPUs, CachyOS Linux 7.3.8, tmpfs, software rendering, pyftpdlib 2.2.0 and FileZilla 3.72.1. All values are medians in seconds over three trials. Lower is faster. The two MiFTP builds were the saved baseline (`1dadab9241ab`) and the optimized listing milestone (`26d9130af985`). These identifiers are the first 12 digits of each executable's SHA-256.

| Workload | Direction | Worker limit | MiFTP baseline | MiFTP listing milestone | FileZilla |
| --- | --- | ---: | ---: | ---: | ---: |
| Small files | Download | 2 | 0.075 | 0.076 | 0.168 |
| Small files | Upload | 2 | 0.186 | 0.186 | 0.176 |
| Control delay | Download | 2 | 0.606 | 0.605 | 0.613 |
| Control delay | Upload | 2 | 1.735 | 1.734 | 0.931 |
| Bandwidth limit | Download | 2 | 2.016 | 2.017 | 2.016 |
| Bandwidth limit | Upload | 2 | 2.014 | 2.014 | 2.013 |
| Control delay | Download | 8 | 0.124 | 0.124 | 0.129 |
| Control delay | Upload | 8 | 0.287 | 0.286 | 0.527 |

All 72 measured trials passed, covering 5,994 transfers. The server observed the configured number of transfer sessions for each multi-file trial and one session for the single-file case.

- **Small files.** The listing build completed the measured download phase in about 45% of FileZilla's time. Uploads took about 5% longer. Differences between the two MiFTP builds were small and do not establish a speed improvement.
- **Control delay.** Both clients sent MFMT once per upload to preserve modification times. FileZilla sent each file directly to its final name. MiFTP uploaded a temporary file, checked SIZE and then used RNFR and RNTO to publish the completed file. This added three commands per upload, or 48 commands for the delayed batch and 900 for the small-file batch. Keeping partial bytes away from the final name is valuable on interruption.
- **Concurrency.** With two sessions, MiFTP took 0.803 seconds longer than FileZilla on the delayed uploads. With eight sessions the order reversed for this short batch. Increasing the worker limit reduced MiFTP's measured upload interval from 1.734 to 0.286 seconds. This comparison excludes connection setup and the last file's publication. It is specific to the tested server, worker count and batch length.
- **Bandwidth limit.** Median times for the single file fell within 0.005 seconds of each other. The configured data rate dominated.

These results cover a single Linux machine on standard FTP. The trials do not measure SFTP, FTPS, real WAN traffic or disk durability. Recheck on the target server before changing concurrency or making broader speed claims.
