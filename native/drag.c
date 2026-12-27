// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

#include "drag.h"
#include <stdlib.h>
#include <string.h>

struct drag *miftp_drag_open(SDL_Window *window)
{
    const char *driver = SDL_GetCurrentVideoDriver();
    if (!driver || (strcmp(driver, "x11") && strcmp(driver, "wayland"))) return NULL;
    struct drag *d = calloc(1, sizeof *d);
    if (!d) return NULL;
    d->window = window;
    d->wayland = !strcmp(driver, "wayland");
    if (d->wayland && !wayland_open(d)) {
        wayland_close(d);
        free(d);
        return NULL;
    }
    return d;
}

void miftp_drag_abort(struct drag *d)
{
    if (!d || !d->active) return;
    if (d->wayland) wayland_stop(d);
    else x_stop(d);
    kde_stop(d);
    free(d->uris);
    d->uris = NULL;
    d->active = false;
    SDL_CaptureMouse(false);
}

void miftp_drag_close(struct drag *d)
{
    if (!d) return;
    miftp_drag_abort(d);
    if (d->wayland) wayland_close(d);
    free(d);
}

bool miftp_drag_provide(struct drag *d, const char *uris, size_t size)
{
    if (!d || !d->active || d->uris || !size || size > 64 * 1024 * 1024) return false;
    d->uris = malloc(size);
    if (!d->uris) return false;
    memcpy(d->uris, uris, size);
    d->size = size;
    return true;
}

bool miftp_drag_begin(struct drag *d, const char *uris, size_t size, bool ready, bool direct)
{
    if (!d || d->active) return false;
    d->active = true;
    d->ready = ready;
    d->requested = d->sent = false;
    if (ready && !miftp_drag_provide(d, uris, size)) {
        miftp_drag_abort(d);
        return false;
    }
    d->result = DRAG_ACTIVE;
    d->addressed = false;
    d->destination[0] = 0;
    d->dropped = 0;
    if (direct) kde_offer(d);
    if (!(d->wayland ? wayland_start(d) : x_start(d))) {
        miftp_drag_abort(d);
        return false;
    }
    return true;
}

int miftp_drag_step(struct drag *d, bool ready)
{
    if (!d) return DRAG_ERROR;
    d->ready = ready && d->uris;
    if (d->wayland) wayland_step(d);
    else if (d->active) x_step(d);
    if (!d->active) return DRAG_ACTIVE;
    kde_step(d);
    if (d->result == DRAG_ACTIVE && d->requested && !d->uris) return DRAG_REQUEST;
    int status = d->result;
    if (status != DRAG_ACTIVE) miftp_drag_abort(d);
    return status;
}
