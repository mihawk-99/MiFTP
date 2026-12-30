// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#else
#define _GNU_SOURCE
#endif
#include <errno.h>
#include <limits.h>
#include <stdint.h>
#include <stdlib.h>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <fcntl.h>
#include <io.h>
#include <stdio.h>

static wchar_t *wide_path(const char *name)
{
    int count = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, name, -1, NULL, 0);
    if (!count) { errno = EINVAL; return NULL; }
    wchar_t *path = malloc((size_t)count * sizeof *path);
    if (!path) return NULL;
    if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, name, -1, path, count) != count) {
        free(path);
        errno = EINVAL;
        return NULL;
    }
    return path;
}

// Read SSH files from the handle we inspected, without following a
// final reparse point or relying on a legacy Windows code page.
static int open_windows_ssh_file(const char *name, HANDLE *file, DWORD *size)
{
    wchar_t *path = wide_path(name);
    if (!path) return -1;
    if ((path[0] == L'\\' || path[0] == L'/') && (path[1] == L'\\' || path[1] == L'/')) {
        free(path);
        return -1;
    }
    HANDLE handle = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                                FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    DWORD code = GetLastError();
    free(path);
    if (handle == INVALID_HANDLE_VALUE) {
        return code == ERROR_FILE_NOT_FOUND || code == ERROR_PATH_NOT_FOUND ? -2 : -1;
    }
    BY_HANDLE_FILE_INFORMATION info;
    if (GetFileType(handle) != FILE_TYPE_DISK || !GetFileInformationByHandle(handle, &info) ||
        (info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) ||
        info.nFileSizeHigh || info.nFileSizeLow > 16777216) {
        CloseHandle(handle);
        return -1;
    }
    *file = handle;
    *size = info.nFileSizeLow;
    return 0;
}

// Keep the same bytes for every nonblocking libssh2 retry. Wipe the
// buffer when authentication completes, including errors and timeouts.
void miftp_free_windows_key(char *key, uint64_t size)
{
    SecureZeroMemory(key, size);
    free(key);
}

char *miftp_load_windows_key(const char *name, uint64_t *length)
{
    HANDLE handle;
    DWORD size, used;
    if (open_windows_ssh_file(name, &handle, &size)) return NULL;
    char *key = size ? malloc((size_t)size + 1) : NULL;
    if (key && (!ReadFile(handle, key, size, &used, NULL) || used != size)) {
        miftp_free_windows_key(key, size);
        key = NULL;
    }
    CloseHandle(handle);
    if (key) {
        key[size] = 0;
        *length = size;
    }
    return key;
}

// Neither inherit a descriptor nor let Ctrl-Z hide a revocation.
int miftp_open_windows_hosts(const char *name, FILE **input)
{
    HANDLE handle;
    DWORD size;
    int result = open_windows_ssh_file(name, &handle, &size);
    if (result) return result;
    int fd = _open_osfhandle((intptr_t)handle, _O_RDONLY | _O_BINARY | _O_NOINHERIT);
    if (fd < 0) {
        CloseHandle(handle);
        return -1;
    }
    *input = _fdopen(fd, "rb");
    if (*input) return 0;
    _close(fd);
    return -1;
}
#else
#include <fcntl.h>
#include <stdio.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/time.h>
#ifdef __linux__
#include <netinet/in.h>
#include <linux/tcp.h>
#include <stddef.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>
#if __has_include(<linux/openat2.h>)
#include <linux/openat2.h>
#endif
#endif
#endif

// Return 1 with the directory identity, 0 for an unsafe or missing path,
// or -1 to use the portable per-component walk. Resolve the whole path and
// inspect that same directory, including when an ancestor was redirected.
int miftp_folder_identity(const char *path, uint64_t *dev, uint64_t *ino)
{
#if defined(SYS_openat2) && defined(RESOLVE_NO_SYMLINKS)
    const struct open_how how = {
        .flags = O_PATH | O_DIRECTORY | O_CLOEXEC,
        .resolve = RESOLVE_NO_SYMLINKS,
    };
    int fd;
    do {
        fd = (int)syscall(SYS_openat2, AT_FDCWD, path, &how, sizeof how);
    } while (fd < 0 && errno == EINTR);
    if (fd < 0) {
        if (errno == ENOSYS || errno == EINVAL || errno == EPERM) return -1;
        return 0;
    }
    struct stat st;
    int result = fstat(fd, &st);
    close(fd);
    if (result || !S_ISDIR(st.st_mode)) return 0;
    *dev = st.st_dev;
    *ino = st.st_ino;
    return 1;
#else
    (void)path;
    (void)dev;
    (void)ino;
    return -1;
#endif
}

// A preflight existence check cannot make an ordinary rename exclusive.
int miftp_rename_new(const char *from, const char *to)
{
#ifdef _WIN32
    wchar_t *source = wide_path(from);
    if (!source) return -1;
    wchar_t *target = wide_path(to);
    if (!target) { free(source); return -1; }
    // Neither REPLACE_EXISTING nor COPY_ALLOWED. Cross-volume moves must
    // return to Blood's staged copy and verification path.
    BOOL ok = MoveFileExW(source, target, 0);
    DWORD code = GetLastError();
    free(target);
    free(source);
    if (ok) return 0;
    switch (code) {
    case ERROR_NOT_SAME_DEVICE: errno = EXDEV; break;
    case ERROR_FILE_EXISTS:
    case ERROR_ALREADY_EXISTS: errno = EEXIST; break;
    case ERROR_FILE_NOT_FOUND:
    case ERROR_PATH_NOT_FOUND: errno = ENOENT; break;
    case ERROR_ACCESS_DENIED: errno = EACCES; break;
    default: errno = EIO; break;
    }
    return -1;
#elif defined(__APPLE__)
    return renameatx_np(AT_FDCWD, from, AT_FDCWD, to, RENAME_EXCL);
#else
    return renameat2(AT_FDCWD, from, AT_FDCWD, to, RENAME_NOREPLACE);
#endif
}

int miftp_set_mode(const char *path, uint32_t mode)
{
#ifdef _WIN32
    // Windows read-only attributes cannot preserve POSIX permissions.
    (void)path;
    (void)mode;
    errno = ENOTSUP;
    return -1;
#else
    return fchmodat(AT_FDCWD, path, mode, AT_SYMLINK_NOFOLLOW);
#endif
}

// Keep native struct sizes, field order and alignment on the C side.
int miftp_local_space(const char *path, uint64_t *unit, uint64_t *blocks, uint64_t *available)
{
#ifdef _WIN32
    wchar_t *dir = wide_path(path);
    if (!dir) return -1;
    ULARGE_INTEGER bytes, total;
    BOOL ok = GetDiskFreeSpaceExW(dir, &bytes, &total, NULL);
    free(dir);
    if (!ok) return -1;
    *unit = 1;
    *blocks = total.QuadPart;
    *available = bytes.QuadPart;
#else
    struct statvfs st;
    if (statvfs(path, &st)) return -1;
    *unit = st.f_frsize ? st.f_frsize : st.f_bsize;
    *blocks = st.f_blocks;
    *available = st.f_bavail;
#endif
    return 0;
}

#ifdef __linux__
// Best effort only. The next control reply must still be read normally.
void miftp_ack_control(int fd)
{
#ifdef TCP_QUICKACK
    const int enabled = 1;
    (void)setsockopt(fd, IPPROTO_TCP, TCP_QUICKACK, &enabled, sizeof enabled);
#else
    (void)fd;
#endif
}

// Keep congestion control local to a single long-distance upload. Only
// use a registered algorithm available to an unprivileged application.
// Never request a module, change system defaults or replace a different
// specialized algorithm selected for this route.
static int bulk_route(unsigned int rtt_us, const char *current)
{
    return rtt_us >= 20000 && (!strcmp(current, "reno") || !strcmp(current, "cubic") ||
                               !strcmp(current, "htcp") || !strcmp(current, "dctcp-reno") ||
                               !strcmp(current, "bbr"));
}

#ifdef TCP_CONGESTION
static int try_congestion(int fd, const char *requested)
{
    char name[32] = {0};
    FILE *input = fopen("/proc/sys/net/ipv4/tcp_allowed_congestion_control", "re");
    if (!input) return 0;
    int ok = 0;
    while (fscanf(input, "%31s", name) == 1) {
        if (strcmp(name, requested)) continue;
        ok = !setsockopt(fd, IPPROTO_TCP, TCP_CONGESTION, name, (socklen_t)strlen(name) + 1);
        break;
    }
    fclose(input);
    return ok;
}
#endif

static int limit_unsent(int fd)
{
#ifdef TCP_NOTSENT_LOWAT
    // Keep unsent data small without limiting bytes in flight or turning
    // off send-buffer autotuning. Respect smaller application and OS limits.
    const unsigned int limit = 512 * 1024;
    unsigned int current = 0;
    socklen_t len = sizeof current;
    if (getsockopt(fd, IPPROTO_TCP, TCP_NOTSENT_LOWAT, &current, &len)) return 0;
    if (!current) {
        FILE *input = fopen("/proc/sys/net/ipv4/tcp_notsent_lowat", "re");
        if (!input) return 0;
        int ok = fscanf(input, "%u", &current);
        fclose(input);
        if (ok != 1) return 0;
    }
    if (current <= limit) return current != 0;
    return !setsockopt(fd, IPPROTO_TCP, TCP_NOTSENT_LOWAT, &limit, sizeof limit);
#else
    (void)fd;
    return 0;
#endif
}

static void bulk_buffer(int fd, unsigned int rtt_us, int sending);

// Return 1 for CUBIC pacing, 2 for BBR or 3 for a bounded H-TCP upload.
// A route can lock the algorithm even when BBR is available system-wide.
int miftp_bulk_sender(int fd, int single)
{
#ifdef TCP_CONGESTION
    struct tcp_info info = {0};
    socklen_t len = sizeof info;
    if (getsockopt(fd, IPPROTO_TCP, TCP_INFO, &info, &len)) return 0;
    char name[32] = {0};
    len = sizeof name - 1;
    if (getsockopt(fd, IPPROTO_TCP, TCP_CONGESTION, name, &len) || !bulk_route(info.tcpi_rtt, name)) return 0;
#ifdef TCP_INQ
    // A single stream on a medium-delay route can spend several RTTs
    // ramping up. Use H-TCP only where explicitly enabled by the OS.
    // Ranges and longer paths keep the existing congestion policy.
    if (single && info.tcpi_rtt < 75000 &&
        (!strcmp(name, "htcp") || try_congestion(fd, "htcp"))) return 3;
#else
    (void)single;
#endif
    if (!strcmp(name, "bbr") || try_congestion(fd, "bbr")) {
        const int bounded = limit_unsent(fd);
        if (bounded && single && info.tcpi_rtt >= 150000) bulk_buffer(fd, info.tcpi_rtt, 1);
        return 2;
    }
    if (!strcmp(name, "cubic")) {
        limit_unsent(fd);
        return 1;
    }
#else
    (void)fd;
    (void)single;
#endif
    return 0;
}

#if defined(SO_MAX_PACING_RATE) && defined(TCP_INQ)
// Rates in bytes/s, RTTs in microseconds. Bound queue growth while CUBIC
// still controls the congestion window and responds to loss. Leave fast
// local links and rates beyond the measurement range to the kernel.
static uint64_t upload_rate(uint64_t cap, uint64_t delivered, uint32_t rtt_us,
                            uint32_t base_us, uint64_t block)
{
    const uint64_t rtt = rtt_us, base = base_us;
    if (!block || base < 10000 || !rtt || !delivered || delivered > 1000000000) return 0;
    // A fast path at 150 ms or more already has several MiB in flight.
    // Let CUBIC start normally, then react to a smaller rise in delay.
    const int distant = base >= 150000 && delivered >= 32 * 1024 * 1024;
    if (!cap) {
        if (distant && rtt * 10 > base * 11) return delivered * 105 / 100;
        // Wait for a substantial sustained flight. At low bandwidth a
        // single ACK burst can otherwise trigger a premature ceiling.
        if (rtt * 2 <= base * 3 || delivered < 1000000 ||
            delivered * base < 256 * 1024 * 1000000ULL) return 0;
        return delivered * 11 / 10;
    }
    // Sample at most once per baseline RTT or payload block. Budget a
    // tenth of a trip on fast, distant paths and a third elsewhere.
    const uint64_t block_us = block * 1000000 / delivered;
    const uint64_t period = block_us > base ? block_us : base;
    const uint64_t target = base + base / (distant ? 10 : 3);
    if (rtt < target) {
        uint64_t rise = rtt * 100 < base * 107 ? 120 : 450 * (target - rtt) / period;
        if (rise > 120) rise = 120;
        return cap + cap * rise / 1000;
    }
    // Don't ratchet down on a single stall or temporary bandwidth dip.
    if (delivered * 5 < cap * 4) return cap;
    uint64_t drain = 150 * (rtt - target) / period;
    if (drain > 50) drain = 50;
    uint64_t paced = (delivered < cap ? delivered : cap) * (1000 - drain) / 1000;
    return paced < cap * 90 / 100 ? cap * 90 / 100 : paced;
}
#endif

// A limit belongs to one socket for the life of the upload. Never
// replace a limit applied outside MiFTP. Return the next interval in ns
// or zero to stop. A zero block releases our limit after a user rate change.
uint64_t miftp_pace_upload(int fd, uint64_t *cap, uint64_t block)
{
#if defined(SO_MAX_PACING_RATE) && defined(TCP_INQ)
    struct tcp_info info = {0};
    socklen_t len = sizeof info;
    if (getsockopt(fd, IPPROTO_TCP, TCP_INFO, &info, &len) ||
        len < offsetof(struct tcp_info, tcpi_delivery_rate) + sizeof info.tcpi_delivery_rate ||
        info.tcpi_max_pacing_rate != (*cap ? *cap : ULONG_MAX)) return 0;
    // Give control back to CUBIC when it has to recover lost data.
    if (!*cap && (!block || info.tcpi_total_retrans)) return 0;
    uint64_t next = info.tcpi_total_retrans ? 0 :
        upload_rate(*cap, info.tcpi_delivery_rate, info.tcpi_rtt, info.tcpi_min_rtt, block);
    if (next != *cap) {
        unsigned long value = (next < 1000000 || next > 1000000000) ? ULONG_MAX : (unsigned long)next;
        if (setsockopt(fd, SOL_SOCKET, SO_MAX_PACING_RATE, &value, sizeof value)) return 0;
        *cap = value == ULONG_MAX ? 0 : next;
        if (!*cap) return 0;
    }
    return (uint64_t)info.tcpi_min_rtt * 1000;
#else
    (void)fd;
    (void)cap;
    (void)block;
    return 0;
#endif
}

// The send buffer may hold several round trips of data when the
// bottleneck changes. Only limit new writes. TCP still handles pacing,
// recovery and congestion control. Each socket starts with fresh counters.
struct miftp_upload_window {
    uint64_t limit;
    uint64_t busy_us;
    uint64_t acked;
    uint64_t htcp;
};

#ifdef TCP_INQ
static uint64_t window_allowance(struct miftp_upload_window *state, const struct tcp_info *tcp, uint64_t want)
{
    const uint64_t base = tcp->tcpi_min_rtt, rtt = tcp->tcpi_rtt;
    const uint64_t rate = tcp->tcpi_delivery_rate;
    if (base < 10000 || base > 1000000 || !rtt || rate < 500000 || rate > 1000000000 ||
        tcp->tcpi_bytes_acked < 512 * 1024 || !tcp->tcpi_busy_time) return want;

    if (state->htcp) {
        // Leave slow start alone. On sustained delay, budget four trips
        // of delivered bytes plus 4 MiB of write headroom. Ease into
        // lower estimates and let the kernel handle congestion and loss.
        if (!state->limit && (rtt * 10 < base * 17 || tcp->tcpi_total_retrans)) return want;
        const uint64_t bdp = rate * base / 1000000;
        uint64_t desired = 4 * bdp + 4096 * 1024;
        if (desired > 16 * 1024 * 1024) desired = 16 * 1024 * 1024;
        if (state->limit && desired < state->limit)
            desired = state->limit - (state->limit - desired) / 32;
        state->limit = desired;
        const uint64_t flight = (uint64_t)tcp->tcpi_unacked * tcp->tcpi_snd_mss + tcp->tcpi_notsent_bytes;
        if (flight >= desired - 65536) return 0;
        return want;
    }

    uint64_t limit = state->limit;
    const uint64_t bdp = rate * base / 1000000;
    // Allow a full bandwidth-delay product on fast intercontinental
    // routes. A fixed ceiling would become a throughput cap there.
    const uint64_t ceiling = bdp > 6 * 1024 * 1024 ? bdp * 3 / 2 : 9 * 1024 * 1024;
    if (!limit) {
        // Start only if delay is rising before any loss. On the longest
        // routes up to four senders share the same bottleneck, so a
        // smaller per-socket backlog can already delay other traffic.
        const uint64_t threshold = base >= 150000 ? 320 * 1024 : 1536 * 1024;
        if (rtt * 100 < base * 114 || bdp < threshold || tcp->tcpi_total_retrans) return want;
        limit = bdp * 3 / 2 + 96 * 1024;
        state->busy_us = tcp->tcpi_busy_time;
        state->acked = tcp->tcpi_bytes_acked;
    }
    if (tcp->tcpi_busy_time < state->busy_us || tcp->tcpi_bytes_acked < state->acked) {
        state->limit = 0;
        return want;
    }
    uint64_t elapsed = tcp->tcpi_busy_time - state->busy_us;
    if (elapsed > base && tcp->tcpi_bytes_acked > state->acked) {
        // Delivery rate can retain an earlier peak while a queue drains.
        // Measure new acknowledgments over at least one baseline RTT.
        uint64_t bytes = tcp->tcpi_bytes_acked - state->acked;
        uint64_t sample = bytes > UINT64_MAX / base ? ceiling : bytes * base / elapsed;
        if (sample > ceiling) sample = ceiling;
        uint64_t target = sample * 142 / 100 + 96 * 1024;
        if (rtt * 10 > base * 24) {
            limit = (limit + target) / 2;
        } else if (tcp->tcpi_total_retrans >= 3 || (tcp->tcpi_total_retrans && rtt * 10 < base * 15)) {
            // Relinquish the window once the initial backlog clears.
            state->limit = 0;
            return want;
        } else if (rtt * 10 > base * 17 && target < limit && bdp * 14 / 10 < limit) {
            limit -= (limit - target) / 8;
        } else if (rtt * 10 < base * 17) {
            // As delay falls, probe for newly available bandwidth.
            if (bdp * 14 / 10 > limit) limit = bdp * 14 / 10;
            if (target > limit) limit += (target - limit) / 3;
            if (rtt * 100 < base * 132) limit += limit / 8;
        }
        state->acked = tcp->tcpi_bytes_acked;
        state->busy_us = tcp->tcpi_busy_time;
    }
    const uint64_t floor = base >= 150000 ? 384 * 1024 : 768 * 1024;
    if (limit < floor) limit = floor;
    if (limit > ceiling) limit = ceiling;
    state->limit = limit;
    uint64_t flight = (uint64_t)tcp->tcpi_unacked * tcp->tcpi_snd_mss + tcp->tcpi_notsent_bytes;
    if (flight >= limit - 32 * 1024) return 0;
    return limit - flight < want ? limit - flight : want;
}
#endif

uint64_t miftp_upload_allowance(int fd, struct miftp_upload_window *state, uint64_t want)
{
#ifdef TCP_INQ
    struct tcp_info info = {0};
    socklen_t n = sizeof info;
    if (!getsockopt(fd, IPPROTO_TCP, TCP_INFO, &info, &n) &&
        n >= offsetof(struct tcp_info, tcpi_busy_time) + sizeof info.tcpi_busy_time)
        return window_allowance(state, &info, want);
#else
    (void)fd;
    (void)state;
#endif
    return want;
}

// Setting SO_RCVBUF locks the receiver out of Linux TCP autotuning.
// Do it only if the effective buffer (Linux doubles the requested size)
// can reach at least the full automatic ceiling. A restricted /proc or
// the usual small SO_*BUF cap leaves the kernel entirely in charge.
static int miftp_buffer_size(unsigned int rtt_us, int cap, int maximum, int current)
{
    const int request = 16 * 1024 * 1024;
    if (rtt_us < 20000 || cap < request || maximum <= 0 || maximum > request * 2 ||
        current <= 0 || current >= request * 2) return 0;
    return request;
}

// A single BBR stream at 1 Gbit/s and 200 ms can have 24 MiB in
// flight before TCP accounts for packet overhead. Linux doubles the
// request to 48 MiB. Keep the unsent limit and respect smaller system
// settings and larger automatic limits.
static int send_buffer_size(unsigned int rtt_us, int cap, int maximum, int current)
{
    const int request = 24 * 1024 * 1024;
    if (rtt_us < 150000 || cap < request || maximum < request || maximum >= request * 2 ||
        current <= 0 || current >= request * 2) return 0;
    return request;
}

static void bulk_buffer(int fd, unsigned int rtt_us, int sending)
{
    int current = 0, cap = 0, maximum = 0;
    const int option = sending ? SO_SNDBUF : SO_RCVBUF;
    socklen_t len = sizeof current;
    if (getsockopt(fd, SOL_SOCKET, option, &current, &len)) return;
    FILE *input = fopen(sending ? "/proc/sys/net/core/wmem_max" : "/proc/sys/net/core/rmem_max", "re");
    if (!input) return;
    int ok = fscanf(input, "%d", &cap);
    fclose(input);
    if (ok != 1) return;
    input = fopen(sending ? "/proc/sys/net/ipv4/tcp_wmem" : "/proc/sys/net/ipv4/tcp_rmem", "re");
    if (!input) return;
    ok = fscanf(input, "%*d %*d %d", &maximum);
    fclose(input);
    if (ok != 1) return;
    const int request = sending ? send_buffer_size(rtt_us, cap, maximum, current)
                                : miftp_buffer_size(rtt_us, cap, maximum, current);
    if (request) (void)setsockopt(fd, SOL_SOCKET, option, &request, sizeof request);
}

void miftp_bulk_receiver(int fd)
{
    struct tcp_info info = {0};
    socklen_t len = sizeof info;
    if (getsockopt(fd, IPPROTO_TCP, TCP_INFO, &info, &len) || info.tcpi_rtt < 20000) return;
    bulk_buffer(fd, info.tcpi_rtt, 0);
}
#endif

#ifdef _WIN32
// Never retry a timed-out blocking Winsock operation. Use nonblocking
// sockets throughout and let Blood enforce inactivity and cancellation.
int miftp_win_prepare(uint64_t handle)
{
    SOCKET fd = (SOCKET)handle;
    u_long on = 1;
    if (ioctlsocket(fd, FIONBIO, &on) != 0) return -1;

    // The default 64 KiB buffer holds a single write. The socket then
    // stays unwritable until the peer acknowledges all of it, which a
    // delayed ACK can hold back for 100 ms. Keep several writes queued.
    const int bytes = 1024 * 1024;
    int current = 0, size = sizeof current;
    if (getsockopt(fd, SOL_SOCKET, SO_SNDBUF, (char *)&current, &size) != 0 || current < bytes)
        (void)setsockopt(fd, SOL_SOCKET, SO_SNDBUF, (const char *)&bytes, sizeof bytes);
    return 0;
}

// The 1 MiB floor handles short stalls. On a long, fast route Winsock
// may recommend much more once it has seen the peer's receive window.
// Never shrink the existing queue or grow past 16 MiB on our account.
static int win_upload_target(int current, ULONG ideal)
{
    if (current <= 0 || ideal <= 1024 * 1024) return 0;
    int target = 2 * 1024 * 1024;
    while ((ULONG)target < ideal && target < 16 * 1024 * 1024) target *= 2;
    return target > current && ideal > (ULONG)current ? target : 0;
}

// Query only, never subscribe or wait for changes. A long upload can
// supply a bounded estimate if the provider cannot report a backlog.
int miftp_win_tune_upload(uint64_t handle, int hint)
{
    SOCKET fd = (SOCKET)handle;
    ULONG ideal = 0;
    DWORD count = 0;
    int current = 0, length = sizeof current;
    if (WSAIoctl(fd, SIO_IDEAL_SEND_BACKLOG_QUERY, NULL, 0, &ideal, sizeof ideal,
                 &count, NULL, NULL) != 0 || count != sizeof ideal) {
        if (hint < 0) return 0;
        ideal = 0;
    }
    if (hint > 0 && (ULONG)hint > ideal) ideal = (ULONG)hint;
    if (getsockopt(fd, SOL_SOCKET, SO_SNDBUF, (char *)&current, &length) != 0 ||
        length != sizeof current || current <= 0 || current >= 16 * 1024 * 1024) return 0;
    const int target = win_upload_target(current, ideal);
    if (target && setsockopt(fd, SOL_SOCKET, SO_SNDBUF, (const char *)&target, sizeof target) != 0)
        return 0;
    return target < 16 * 1024 * 1024;
}

// A single nonblocking syscall, without a runtime readiness wait or a
// 64 KiB split. Only -1 means retry. Preserve the other Winsock errors.
static int win_io_result(int rc)
{
    if (rc != SOCKET_ERROR) return rc;
    int error = WSAGetLastError();
    if (error == WSAEWOULDBLOCK || error == WSAEINTR) return -1;
    return error > 1 ? -error : -2;
}

int miftp_win_recv(uint64_t handle, uint8_t *buf, int size)
{
    return win_io_result(recv((SOCKET)handle, (char *)buf, size, 0));
}

int miftp_win_send(uint64_t handle, const uint8_t *buf, int size)
{
    return win_io_result(send((SOCKET)handle, (const char *)buf, size, 0));
}

int miftp_win_wait(uint64_t handle, uint8_t reading, uint8_t writing)
{
    WSAPOLLFD fd = { (SOCKET)handle, 0, 0 };
    if (reading) fd.events |= POLLRDNORM;
    if (writing) fd.events |= POLLWRNORM;
    // A hangup can still have unread bytes. Retry the operation for EOF
    // or the real error. Yield the worker after one quiet millisecond.
    int rc = win_io_result(WSAPoll(&fd, 1, 1));
    return rc == -1 ? 0 : rc;
}
#else
// POSIX reports EWOULDBLOCK after this short interval.
int miftp_data_timeout(uint64_t handle, uint8_t sending)
{
    int option = sending ? SO_SNDTIMEO : SO_RCVTIMEO;
    if (handle > INT_MAX) return -1;
    struct timeval interval = {0, 100000};
    return setsockopt((int)handle, SOL_SOCKET, option, &interval, sizeof interval);
}
#endif
