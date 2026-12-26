<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# MiFTP

**MiFTP** is a fast, open-source FTP client written in **100% pure [Blood](https://github.com/anomalyco/blood)** (`v0.0.23`), engineered to break FileZilla's 10-connection ceiling and saturate gigabit LAN links — especially when paired with a tuned PS5 `ftpsrv` payload.

It ships as a single native `1.4 MiB` binary containing both a **high-speed CLI** and an **interactive dual-pane TUI commander** built on Blood's `pkg/tui` (zero C++ / Qt / Electron dependencies).

## Key Features

- **Uncapped Parallel Persistent Workers (`1..128`):** Reuses authenticated FTP sessions across files via Blood structured concurrency (`scope` / `fork` / MPMC `Channel`) instead of capping at 10 transfers.
- **MiFTP Turbo Multi-Stream Transfers (`ALLOC` + `PSTOR` / `PRETR`):** Automatically detects `TURBO` in `FEAT` and splits large files (`>= 8 MiB` by default, 1 MiB aligned) across `1..32` concurrent TCP streams borrowing a single shared `std.os.Fd` (`pread`/`pwrite` via `Fs.read_at`/`Fs.write_at`).
- **2 MiB Reused Aligned I/O Buffers:** Zero per-chunk heap allocations; coalesces socket receives into full 2 MiB disk writes (`-50%` write syscalls).
- **100% Backwards-Compatible Standard RFC 959 Mode:** Automatically falls back to `EPSV`/`PASV`, `STOR`/`RETR`, `MLSD`/`LIST`, `ALLO`, `REST` (`--resume`), and `--skip` against any stock FTP server (`--no-turbo` forces standard mode).
- **Parallel Client + Server SHA-256 Verification (`--verify`):** Runs local Blood `std.crypto.Sha256` concurrently with server-side `XSHA256` using Blood's structured `all {}`.
- **Interactive Dual-Pane TUI (`miftp tui`):** Live local/remote panes, PS5 storage headroom (`AVBL`/`XQUOTA`), on-the-fly worker (`+/-`) and stream (`[/]`) tuning, Turbo (`t`) and SHA-256 (`v`) toggles.
- **Compile-Time Socket Leak Safety:** `FtpClient` is a Blood `linear struct`, statically guaranteeing every control and data socket is closed on all error and early-return paths.

## Building & Testing

Requires [Blood](https://github.com/anomalyco/blood) (`v0.0.23+`) on `PATH`:

```bash
blood check
blood test
blood lint
blood build --opt 3 -o miftp
```

Run the end-to-end integration test suite against a local `ftpsrv-posix.elf`:

```bash
FTPSRV_BIN=/path/to/ftpsrv-posix.elf python3 tests/e2e_test.py
```

## Quick Usage

```bash
# Launch interactive dual-pane TUI commander
./miftp -H 192.168.1.100 -P 2121 tui /data

# Upload a large file or nested folder with 32 workers + 8 Turbo streams + SHA-256 verify
./miftp -H 192.168.1.100 -P 2121 -j 32 -s 8 --verify upload ./my_folder /data

# Download a remote folder or file
./miftp -H 192.168.1.100 -P 2121 -j 32 -s 8 download /data/my_folder ./local_dst

# Built-in upload + download + bit-exact SHA-256 benchmark (default 64 MiB)
./miftp -H 192.168.1.100 -P 2121 -j 16 -s 8 bench /data 256

# Standard RFC 959 mode against stock FTP servers
./miftp -H 192.168.1.100 -P 2121 --no-turbo -j 16 --resume upload ./file.bin /data
```

## Measured Benchmarks (Linux NVMe Loopback, Median of 3 Runs)

Comparing traditional PS5 FTP server builds (`ps5-payload-dev/ftpsrv`, upstream `drakmor/ftpsrv`) vs our tuned `ftpsrv` fork (`2 MiB` coalesced I/O, pre-`listen()` progressive socket buffers, UFS-safe `sendfile`, PFS-only `O_CREAT` lock, Turbo `ALLOC`/`PSTOR`/`PRETR`/`MKDP`/`XSHA256`):

### 1 GiB Single File (Real NVMe)

| Server Payload | Client Mode | Upload | Upload `syscw` | Download | Download `syscr` | Server DL CPU |
|---|---|---:|---:|---:|---:|---:|
| Stock `ps5-payload-dev/ftpsrv` | `curl` (1-stream) | 2,326.9 MiB/s | 1,240 | 1,300.1 MiB/s | 1,166 | 200 ms |
| Upstream `drakmor/ftpsrv` | `curl` (1-stream) | 2,334.7 MiB/s | 1,035 | 1,219.5 MiB/s | 1,035 | 220 ms |
| **Tuned `ftpsrv` Fork** | **MiFTP `--no-turbo -j1`** | 2,100.1 MiB/s | **531 (-57%)** | 2,046.9 MiB/s | **530 (-55%)** | **70 ms (-68%)** |
| **Tuned `ftpsrv` Fork** | **MiFTP Turbo `-s8`** | 2,125.1 MiB/s | **588 (-53%)** | **2,606.0 MiB/s (2.0×)** | **572 (-51%)** | **70 ms (-68%)** |

### 400-File Nested Folder Upload (20 dirs × 20 × 32 KiB = 12.5 MiB, Real NVMe)

| Server Payload | Client Mode | Wall Time | File Rate | Throughput | Speedup |
|---|---|---:|---:|---:|---:|
| Stock `ps5-payload-dev/ftpsrv` | Python `ftplib` `-j1` | 0.159 s | 2,521 files/s | 78.8 MiB/s | 1.0× |
| Stock `ps5-payload-dev/ftpsrv` | Python `ftplib` `-j10` (FileZilla cap) | 0.126 s | 3,174 files/s | 99.2 MiB/s | 1.3× |
| Stock `ps5-payload-dev/ftpsrv` | MiFTP `-j10` (Blood) | 0.031 s | 12,937 files/s | 404.3 MiB/s | 5.1× |
| **Tuned `ftpsrv` Fork** | **MiFTP `-j32 + MKDP`** | **0.022 s** | **18,568 files/s** | **580.3 MiB/s** | **7.4×** |

## License

Copyright © 2026 Mihawk (<https://github.com/mihawk-99>).
Licensed under the **GNU General Public License v3.0 only (`GPL-3.0-only`)**. See [LICENSE](LICENSE).
