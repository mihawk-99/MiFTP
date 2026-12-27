<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# Desktop FTP measurements

## Reproduce the comparison

The Linux harness runs real graphical clients on a private Xvfb display. Bubblewrap gives the server and clients a shared loopback-only network, private process IDs, a temporary home per trial and a separate D-Bus session. The host desktop, network and saved profiles are inaccessible. The harness exits if isolation fails.

On CachyOS or Arch Linux, install FileZilla, Bubblewrap, Xvfb, xvfb-run, xauth, xdotool, dbus-run-session and Python 3 with pyftpdlib. Ensure these tools are in PATH. The benchmark needs unprivileged user namespaces. ImageMagick is optional for a screenshot of the private display if a trial fails.

```sh
mkdir -p build
blood build --opt 2 -o build/candidate
python tests/performance_test.py build/candidate --case smoke --runs 1
python tests/performance_test.py build/candidate --runs 3 --workers 2
python tests/performance_test.py build/candidate --case delay --runs 3 --workers 8
```

Add an earlier MiFTP executable before the candidate to compare both with FileZilla. Give each binary a unique filename. Use `--direction download` or `--direction upload` for a single direction. Each trial prints one JSON record with file counts, bytes, elapsed seconds, rates, transfer sessions and FTP commands. Median times follow the individual records.

## What the timer measures

The server starts its clock on the first RETR or STOR and stops it when the last file finishes on the data channel. This includes control commands between files. It excludes setup, initial directory scans, the final metadata and rename commands, queue persistence and GUI startup. Results describe that specific transfer interval. A faster interval cannot establish faster end-to-end operation or better responsiveness.

For each trial, MiFTP restores one folder job and FileZilla starts one folder from its file pane. The order rotates across runs. All clients use standard passive FTP, binary files, equal worker limits, a fresh destination and timestamp preservation. MiFTP uses fixed workers with Turbo and retries off. The harness checks one transfer per file, the complete set of destination filenames, exact bytes, modification times to the second and the MiFTP queue outcome. All data is generated locally. No production credentials or files are involved.

| Workload | Files per direction | Server conditions |
| --- | ---: | --- |
| Small files | 300 × 8 KiB | Local loopback |
| Control delay | 16 × 8 KiB | Each FTP command waits 40 ms in its own session thread |
| Bandwidth limit | 1 × 9 MiB | pyftpdlib throttles the single data channel at 4 MiB/s |

The delay models command overhead only. It does not model packet loss, congestion or a particular WAN. The bandwidth limiter allows bursts, so a short sample may exceed the nominal cap.

## Results on December 26, 2026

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
