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
#include <netinet/tcp.h>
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

void miftp_bulk_receiver(int fd)
{
    struct tcp_info info = {0};
    socklen_t len = sizeof info;
    if (getsockopt(fd, IPPROTO_TCP, TCP_INFO, &info, &len) || info.tcpi_rtt < 20000) return;
    int current = 0, cap = 0, maximum = 0;
    len = sizeof current;
    if (getsockopt(fd, SOL_SOCKET, SO_RCVBUF, &current, &len)) return;
    FILE *input = fopen("/proc/sys/net/core/rmem_max", "re");
    if (!input) return;
    int ok = fscanf(input, "%d", &cap);
    fclose(input);
    if (ok != 1) return;
    input = fopen("/proc/sys/net/ipv4/tcp_rmem", "re");
    if (!input) return;
    ok = fscanf(input, "%*d %*d %d", &maximum);
    fclose(input);
    if (ok != 1) return;
    const int request = miftp_buffer_size(info.tcpi_rtt, cap, maximum, current);
    if (request) (void)setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &request, sizeof request);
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
