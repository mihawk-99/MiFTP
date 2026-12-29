// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

// Run inside a disposable directory. No connection or listener is needed.
#include "../native/platform.c"
#include <assert.h>
#include <stdio.h>
#ifdef _WIN32
#include <direct.h>
#else
#include <unistd.h>
#endif

static void check_files(void)
{
#ifdef _WIN32
    assert(_mkdir("platform-test") == 0 && _chdir("platform-test") == 0);
#else
    assert(mkdir("platform-test", 0700) == 0 && chdir("platform-test") == 0);
#endif
    uint64_t unit, blocks, available;
    uint64_t dev = 0, ino = 0;
    int identity = miftp_folder_identity(".", &dev, &ino);
    assert(identity == 1 || identity == -1);
#ifndef _WIN32
    if (identity == 1) {
        struct stat parent;
        assert(stat(".", &parent) == 0);
        assert(dev == (uint64_t)parent.st_dev && ino == (uint64_t)parent.st_ino);
        assert(mkdir("real", 0700) == 0 && mkdir("real/sub", 0700) == 0);
        assert(symlink("real", "redirect") == 0);
        assert(miftp_folder_identity("real/sub", &dev, &ino) == 1);
        assert(miftp_folder_identity("redirect/sub", &dev, &ino) == 0);
        assert(miftp_folder_identity("redirect", &dev, &ino) == 0);
        assert(miftp_folder_identity("missing", &dev, &ino) == 0);
    }
#endif
    assert(miftp_local_space(".", &unit, &blocks, &available) == 0);
    assert(unit && blocks && available <= blocks);
    assert(miftp_local_space("missing", &unit, &blocks, &available) != 0);
    const char *unicode = "notes-\xe6\xb0\xb4.txt";
    FILE *source = fopen("source", "wb");
    FILE *target = fopen("target", "wb");
    assert(source && target);
    assert(fputc('a', source) == 'a' && fclose(source) == 0);
    assert(fputc('b', target) == 'b' && fclose(target) == 0);
    assert(miftp_rename_new("source", "target") == -1 && errno == EEXIST);
    assert(miftp_rename_new("source", unicode) == 0);
    assert(miftp_rename_new(unicode, "returned") == 0);
    source = fopen("returned", "rb");
    target = fopen("target", "rb");
    assert(source && target);
    assert(fgetc(source) == 'a' && fclose(source) == 0);
    assert(fgetc(target) == 'b' && fclose(target) == 0);
#ifdef _WIN32
    assert(miftp_rename_new("returned", "bad-\xff") == -1);
    assert(miftp_set_mode("returned", 0600) == -1 && errno == ENOTSUP);
#else
    struct stat info;
    assert(miftp_set_mode("returned", 0600) == 0);
    assert(symlink("returned", "link") == 0);
    assert(miftp_rename_new("target", "link") == -1 && errno == EEXIST);
    (void)miftp_set_mode("link", 0644);
    assert(stat("returned", &info) == 0 && (info.st_mode & 0777) == 0600);
#endif
}

#ifdef _WIN32
static void check_windows_hosts(void)
{
    FILE *input;
    uint64_t size = 0;
    assert(!miftp_load_windows_key("missing", &size));
    assert(!miftp_load_windows_key(".", &size));
    assert(!miftp_load_windows_key("NUL", &size));
    assert(!miftp_load_windows_key("bad-\xff", &size));
    assert(miftp_open_windows_hosts("missing_hosts", &input) == -2);
    assert(miftp_open_windows_hosts(".", &input) == -1);
    assert(miftp_open_windows_hosts("NUL", &input) == -1);
    assert(miftp_open_windows_hosts("bad-\xff", &input) == -1);
    // Text-mode reads would silently skip everything after Ctrl-Z.
    const char data[] = "# test\r\n\x1a\n@revoked\r\n";
    FILE *out = fopen("hosts", "wb");
    assert(out && fwrite(data, 1, sizeof data - 1, out) == sizeof data - 1);
    assert(fclose(out) == 0);
    HANDLE locked = CreateFileW(L"hosts", GENERIC_READ, 0, NULL, OPEN_EXISTING, 0, NULL);
    assert(locked != INVALID_HANDLE_VALUE);
    assert(miftp_open_windows_hosts("hosts", &input) == -1);
    assert(!miftp_load_windows_key("hosts", &size));
    assert(CloseHandle(locked));
    const char *path = "known_hosts-\xe6\xb0\xb4";
    assert(miftp_rename_new("hosts", path) == 0);
    assert(miftp_open_windows_hosts(path, &input) == 0);
    char bytes[sizeof data];
    assert(fread(bytes, 1, sizeof bytes, input) == sizeof data - 1);
    assert(!memcmp(data, bytes, sizeof data - 1) && fclose(input) == 0);
    char *key = miftp_load_windows_key(path, &size);
    assert(key && size == sizeof data - 1 && !memcmp(data, key, sizeof data));
    miftp_free_windows_key(key, size);
    out = fopen("empty", "wb");
    assert(out && fclose(out) == 0 && !miftp_load_windows_key("empty", &size));
    out = fopen("large_hosts", "wb");
    assert(out && fseek(out, 16777216, SEEK_SET) == 0 && fputc('x', out) == 'x');
    assert(fclose(out) == 0);
    assert(miftp_open_windows_hosts("large_hosts", &input) == -1);
    assert(!miftp_load_windows_key("large_hosts", &size));
    puts("PASS Windows known_hosts and identity UTF-8, binary mode, size and open failures");
}
#endif

static void check_timeout(void)
{
#ifdef _WIN32
    WSADATA data;
    assert(WSAStartup(MAKEWORD(2, 2), &data) == 0);
    SOCKET fd = socket(AF_INET, SOCK_STREAM, 0);
    assert(fd != INVALID_SOCKET);
#else
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    assert(fd >= 0);
#endif
#if defined(__linux__) && defined(TCP_QUICKACK)
    // A fresh socket cannot race with incoming data resetting this hint.
    int quick = 0;
    if (setsockopt(fd, IPPROTO_TCP, TCP_QUICKACK, &quick, sizeof quick) == 0) {
        socklen_t length = sizeof quick;
        miftp_ack_control(fd);
        assert(getsockopt(fd, IPPROTO_TCP, TCP_QUICKACK, &quick, &length) == 0 && quick);
    }
#endif
    for (int sending = 0; sending <= 1; ++sending) {
        int option = sending ? SO_SNDTIMEO : SO_RCVTIMEO;
        assert(miftp_data_timeout(fd, sending) == 0);
#ifdef _WIN32
        DWORD value = 0;
        int length = sizeof value;
        assert(getsockopt(fd, SOL_SOCKET, option, (char *)&value, &length) == 0);
        assert(length == sizeof value && value == 30000);
        if (sending) {
            int bytes = 0;
            length = sizeof bytes;
            assert(getsockopt(fd, SOL_SOCKET, SO_SNDBUF, (char *)&bytes, &length) == 0);
            assert(length == sizeof bytes && bytes >= 1024 * 1024);
        }
#else
        struct timeval value = {0};
        socklen_t length = sizeof value;
        assert(getsockopt(fd, SOL_SOCKET, option, &value, &length) == 0);
        assert(length == sizeof value && !value.tv_sec && value.tv_usec >= 100000 && value.tv_usec < 200000);
#endif
    }
#ifdef _WIN32
    assert(closesocket(fd) == 0 && WSACleanup() == 0);
#else
    assert(close(fd) == 0);
#endif
}

int main(void)
{
    check_files();
#ifdef _WIN32
    check_windows_hosts();
#endif
    check_timeout();
    puts("PASS native space, exclusive rename, permissions and socket timeouts");
    return 0;
}
