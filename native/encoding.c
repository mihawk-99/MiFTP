// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

#include <errno.h>
#include <iconv.h>
#include <stdint.h>
#include <string.h>

// Both encodings come from MiFTP's stateless allowlist. Check the inverse
// with bounded scratch space so duplicate code points cannot alias a path.
int64_t miftp_transcode(const char *from, const char *to, const char *input,
                        uint64_t size, char *output, uint64_t capacity)
{
    if (!size) return 0;
    if (size > SIZE_MAX || capacity > INT64_MAX) return -1;
    iconv_t forward = iconv_open(to, from);
    if (forward == (iconv_t)-1) return -1;
    size_t left = size, space = capacity;
    char *in = (char *)input, *out = output;
    size_t changed = iconv(forward, &in, &left, &out, &space);
    iconv_close(forward);
    if (changed || left) return -1;

    iconv_t inverse = iconv_open(from, to);
    if (inverse == (iconv_t)-1) return -1;
    size_t remaining = size;
    in = output;
    left = capacity - space;
    while (left) {
        char check[4096];
        out = check;
        size_t room = sizeof check;
        size_t before = left;
        changed = iconv(inverse, &in, &left, &out, &room);
        size_t count = sizeof check - room;
        if ((changed && (changed != (size_t)-1 || errno != E2BIG)) ||
            left == before || count > remaining ||
            memcmp(input + (size - remaining), check, count)) {
            iconv_close(inverse);
            return -1;
        }
        remaining -= count;
    }
    iconv_close(inverse);
    return remaining ? -1 : (int64_t)(capacity - space);
}
