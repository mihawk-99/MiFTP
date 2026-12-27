// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif
#include <errno.h>
#include <fcntl.h>
#include <libssh2.h>
#include <stdio.h>
#include <string.h>
#ifdef _WIN32
int miftp_open_windows_hosts(const char *name, FILE **input);
#else
#include <sys/stat.h>
#include <unistd.h>
#endif

// libssh2_knownhost_readfile silently skips records it cannot parse. Read
// once, bound each line, and keep policy markers separate from trusted keys.
// Never treat an unreadable file as missing or an unsupported rule as trust.
int miftp_ssh_hosts(LIBSSH2_KNOWNHOSTS *keys, LIBSSH2_KNOWNHOSTS *restricted, const char *path)
{
#ifdef _WIN32
    FILE *file;
    int opened = miftp_open_windows_hosts(path, &file);
    if (opened) return opened;
#else
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0) return errno == ENOENT ? -2 : -1;
    struct stat st;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size > 16777216) {
        close(fd);
        return -1;
    }
    FILE *file = fdopen(fd, "r");
    if (!file) {
        close(fd);
        return -1;
    }
#endif
    int result = -3;
    char line[32768];
    size_t n = 0;
    for (;;) {
        int ch = getc(file);
        if (ch != EOF && ch != '\n') {
            if (!ch || n >= sizeof(line) - 1) break;
            line[n++] = (char)ch;
            continue;
        }
        if (n && line[n-1] == '\r') --n;
        line[n] = 0;
        n = 0;
        char *p = line + strspn(line, " \t");
        if (*p && *p != '#') {
            LIBSSH2_KNOWNHOSTS *store = keys;
            if (*p == '@') {
                if (strncmp(p, "@revoked", 8) && strncmp(p, "@cert-authority", 15)) break;
                p += strcspn(p, " \t");
                p += strspn(p, " \t");
                store = restricted;
            }
            // libssh2 cannot apply OpenSSH wildcards or negated patterns.
            size_t hostlen = strcspn(p, " \t");
            if (!hostlen || !p[hostlen] || strcspn(p, "*?!") < hostlen) break;
            // libssh2 compares literal names byte for byte. Canonicalize
            // just the hostname list, never the OpenSSH hash or key data.
            if (*p != '|') {
                for (size_t i = 0; i < hostlen; ++i) {
                    if (p[i] >= 'A' && p[i] <= 'Z') p[i] += 'a' - 'A';
                }
            }
            if (libssh2_knownhost_readline(store, p, strlen(p), LIBSSH2_KNOWNHOST_FILE_OPENSSH)) break;
        }
        if (ch == EOF) {
            result = ferror(file) ? -1 : 0;
            break;
        }
    }
    fclose(file);
    return result;
}
