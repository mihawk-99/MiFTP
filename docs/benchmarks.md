<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# FTP transfer measurements

See the [SFTP measurements](sftp-benchmarks.md) for encrypted transfers over SSH.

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
| `seconds` | First RETR or STOR through the last completed data channel. Includes commands between files. The rates use this interval. |
| `publish_s` | First STOR through the last successful MFMT or RNTO response. Includes final timestamp and rename work. |
| `cpu_s` | User and system CPU seconds of the MiFTP process, including shutdown and the desktop harness grace interval. |
| `wall_s` | MiFTP CLI launch through process exit, including login, scanning, all transfers and publication. |
| `queue_s` | MiFTP desktop launch until the harness observes the destination sizes, timestamps and saved successful queue outcome. Polling runs about every 20 ms. |
| `refresh_s` | With `--wait-refresh`, time from the last successful rename through the desktop’s final free-space request on the loopback test server. |
| `before_data_s` and `after_data_s` | Portions of the MiFTP CLI or desktop interval before the first RETR or STOR and after the last completed data channel. |

Only the first two timers apply to both desktop clients. FileZilla starts a transfer from the file pane after login. MiFTP restores a folder job on launch. Comparing startup or queue completion across those workflows would include the test driver's interaction delay.

Client order rotates across runs. All clients use passive FTP, binary files, equal worker limits and timestamp preservation. MiFTP uses fixed workers with Turbo and retries off. The harness checks one transfer per file, the complete set of destination filenames, exact bytes, modification times to the second and the MiFTP exit status or desktop queue outcome. Destinations start empty except in the private replacement case. All data is generated locally.

| Workload | Files per direction | Server conditions |
| --- | ---: | --- |
| Small files | 300 × 8 KiB | Local loopback |
| Control delay | 16 × 8 KiB | Each FTP command waits 40 ms in its own session thread |
| Mixed folder (`mixed`) | 3 folders each containing files of 0 B, 8 KiB, 128 KiB and 2 MiB | Each FTP command waits 40 ms |
| EPSV refusal (`epsv`) | 16 × 8 KiB | Same delay, with EPSV advertised in FEAT and refused with 502 |
| Unnecessary allocation (`allo`) | 16 × 8 KiB | Same delay, with ALLO advertised in FEAT and answered with 202 |
| Private replacement (`private`, CLI only) | 16 × 8 KiB | Same delay, replacing existing files and checking each retains mode 0600 |
| Legacy FTP (`listonly`, CLI uploads) | 16 × 8 KiB | Same delay, only MFMT advertised and SIZE refused with 502 |
| Explicit FTPS (`ftps`, MiFTP only) | 300 × 8 KiB | Temporary test CA, encrypted control and data connections required |
| Bandwidth limit | 1 × 9 MiB | pyftpdlib throttles the single data channel at 4 MiB/s |

The delay models command overhead only. It does not model packet loss, congestion or a particular WAN. The bandwidth limiter allows bursts, so a short sample may exceed the nominal cap.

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

## Refreshing the remote folder after an upload

A successful desktop upload on plain FTP can reuse the last worker’s connection to read the remote folder. The client still asks the server for a fresh listing and available space. A temporary connection failure during the refresh allows a new login to repeat the read. MiFTP keeps the completed upload.

Four pairs per workload alternated the order of `095ac93` (binary `767f4d4758da`) and `8fc2c46` (`7c799dd95dee`). Both optimized clients used two workers and a 40 ms command delay. All 224 uploaded files passed the contents and timestamp checks. Times are medians in seconds.

| Workload | First upload to last rename | Last rename to refresh | Launch to saved queue result |
| --- | ---: | ---: | ---: |
| 16 small files | 2.220 → 2.220 | 0.403 → 0.202 | 4.430 → 4.191 |
| 12 mixed files | 1.658 → 1.658 | 0.403 → 0.202 | 3.876 → 3.694 |

The client saved five login and configuration commands after publication. The upload itself took about the same time. The refresh timer ends when the test server answers the space request. It excludes the final redraw.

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

Downloads measure the first RETR through the last data channel. Uploads include the last timestamp or rename command. Both intervals exclude login, initial folder scanning and desktop startup. For perspective, with two workers the complete MiFTP launch through saved queue result took 0.645 s for the small-file download, 0.846 s for the upload and 4.521 s for the delayed upload. The harness lacks a matching end-to-end timer for FileZilla.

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

The [publication tests](../tests/publication_test.py) count reads for both verification modes. With 4 MiB each for the existing file and its replacement, a verified upload read back 4 MiB on a server without XSHA256. Adding `--verify-existing` read 12 MiB, including the original twice. Both download modes read 8 MiB. With XSHA256 the uploads needed no data-channel readback and downloads read 4 MiB. Additional server hash operations still take time. These are separate CLI checks. The desktop comparison above uses ordinary transfers.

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

The following separate runs used the same Xvfb display settings and server for FileZilla and MiFTP `4a49336cf25d`. The download column measures RETR through the last data channel. The upload column includes publication through the last MFMT or RNTO. Both exclude login, the initial scan and GUI startup.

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
