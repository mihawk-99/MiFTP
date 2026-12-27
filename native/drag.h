// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

#ifndef MIFTP_DRAG_H
#define MIFTP_DRAG_H

#include <SDL3/SDL.h>
#include <stddef.h>

#define URI_LIST "text/uri-list"
#define KDE_SERVICE "application/x-kde-ark-dndextract-service"
#define KDE_PATH "application/x-kde-ark-dndextract-path"
#define KDE_COPY "application/x-kde-cutselection"

enum drag_result { DRAG_ACTIVE, DRAG_DONE, DRAG_CANCELLED, DRAG_ERROR, DRAG_RETURNED, DRAG_REQUEST, DRAG_DIRECT };

// One outgoing drag per SDL window. Never expose a partial local path.
// Blood validates the selection and the active tab on handoff.
struct drag {
    SDL_Window *window;
    void *platform;
    void *bus;
    const char *service;
    char path[80], destination[4097];
    bool addressed;
    uint64_t dropped;
    char *uris;
    size_t size;
    bool requested;
    bool ready;
    bool sent;
    bool wayland;
    bool active;
    enum drag_result result;
};

void kde_offer(struct drag *d);
void kde_step(struct drag *d);
void kde_stop(struct drag *d);
bool x_start(struct drag *d);
void x_step(struct drag *d);
void x_stop(struct drag *d);
bool wayland_open(struct drag *d);
bool wayland_start(struct drag *d);
void wayland_step(struct drag *d);
void wayland_stop(struct drag *d);
void wayland_close(struct drag *d);
#endif
