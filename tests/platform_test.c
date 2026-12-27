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
    for (int sending = 0; sending <= 1; ++sending) {
        int option = sending ? SO_SNDTIMEO : SO_RCVTIMEO;
        assert(miftp_data_timeout(fd, sending) == 0);
#ifdef _WIN32
        DWORD value = 0;
        int length = sizeof value;
        assert(getsockopt(fd, SOL_SOCKET, option, (char *)&value, &length) == 0);
        assert(length == sizeof value && value == 100);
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
    check_timeout();
    puts("PASS native space, exclusive rename, permissions and socket timeouts");
    return 0;
}
