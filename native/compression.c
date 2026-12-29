// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <zlib.h>

// Keep z_stream and its platform-dependent fields on the C side. Each
// handle belongs to one data connection and never retains Blood buffers.
struct data_stream {
    z_stream stream;
    bool upload;
};

uint64_t miftp_z_open(uint8_t upload)
{
    struct data_stream *ctx = calloc(1, sizeof *ctx);
    if (!ctx) return 0;
    ctx->upload = upload;
    int result = upload ? deflateInit(&ctx->stream, Z_BEST_SPEED) : inflateInit(&ctx->stream);
    if (result != Z_OK) {
        free(ctx);
        return 0;
    }
    return (uintptr_t)ctx;
}

int32_t miftp_z_step(uint64_t handle, const uint8_t *input, uint64_t length,
                     uint8_t *output, uint64_t capacity, uint64_t *used,
                     uint64_t *made, uint8_t finish)
{
    struct data_stream *ctx = (struct data_stream *)(uintptr_t)handle;
    if (!ctx || (length && !input) || length > UINT_MAX || !output || !capacity ||
        capacity > UINT_MAX || !used || !made) return -1;
    z_stream *z = &ctx->stream;
    z->next_in = length ? (Bytef *)input : Z_NULL;
    z->avail_in = (uInt)length;
    z->next_out = output;
    z->avail_out = (uInt)capacity;
    int result = ctx->upload ? deflate(z, finish ? Z_FINISH : Z_NO_FLUSH) : inflate(z, Z_NO_FLUSH);
    *used = length - z->avail_in;
    *made = capacity - z->avail_out;
    z->next_in = z->next_out = Z_NULL;
    if (result == Z_STREAM_END) return 1;
    return result == Z_OK && (*made || *used) ? 0 : -1;
}

void miftp_z_close(uint64_t handle)
{
    struct data_stream *ctx = (struct data_stream *)(uintptr_t)handle;
    if (!ctx) return;
    if (ctx->upload) deflateEnd(&ctx->stream);
    else inflateEnd(&ctx->stream);
    free(ctx);
}
