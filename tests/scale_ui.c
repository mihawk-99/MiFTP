// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

// Optional test-only timing for the isolated SDL dummy driver. This shared
// object is never linked into MiFTP. Time redraw requests across the same
// event queue and presenter used by the desktop.
#define _GNU_SOURCE
#include <SDL3/SDL.h>
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static SDL_WindowID window_id;
static int output = -1;
static const Sint32 marker = 0x4d465450;
static Uint64 queued[1024], dispatched[1024];
static unsigned pending;

static Uint32 SDLCALL tick(void *ctx, SDL_TimerID id, Uint32 interval) {
    (void)ctx;
    (void)id;
    SDL_Event event = {0};
    event.window.type = SDL_EVENT_WINDOW_EXPOSED;
    event.window.windowID = window_id;
    event.window.timestamp = SDL_GetTicksNS();
    event.window.data1 = marker;
    return SDL_PushEvent(&event) ? interval : 0;
}

static bool record(bool received, const SDL_Event *event) {
    if (received && event && event->type == SDL_EVENT_WINDOW_EXPOSED &&
        event->window.data1 == marker) {
        if (pending == SDL_arraysize(queued)) abort();
        queued[pending] = event->window.timestamp;
        dispatched[pending++] = SDL_GetTicksNS();
    }
    return received;
}

bool SDLCALL SDL_PollEvent(SDL_Event *event) {
    static bool (SDLCALL *poll_event)(SDL_Event *);
    if (!poll_event) poll_event = dlsym(RTLD_NEXT, "SDL_PollEvent");
    return record(poll_event(event), event);
}

bool SDLCALL SDL_WaitEventTimeout(SDL_Event *event, Sint32 ms) {
    static bool (SDLCALL *wait_event)(SDL_Event *, Sint32);
    if (!wait_event) wait_event = dlsym(RTLD_NEXT, "SDL_WaitEventTimeout");
    return record(wait_event(event, ms), event);
}

bool SDLCALL SDL_RenderPresent(SDL_Renderer *renderer) {
    static bool (SDLCALL *present)(SDL_Renderer *);
    static bool first_frame;
    if (!present) {
        present = dlsym(RTLD_NEXT, "SDL_RenderPresent");
        const char *fd = getenv("MIFTP_SCALE_FD");
        const char *driver = SDL_GetCurrentVideoDriver();
        if (fd && driver && !strcmp(driver, "dummy")) {
            output = atoi(fd);
            window_id = SDL_GetWindowID(SDL_GetRenderWindow(renderer));
            const char *ms = getenv("MIFTP_SCALE_INTERVAL_MS");
            if (!SDL_AddTimer(ms && !strcmp(ms, "50") ? 50 : 200, tick, NULL)) abort();
        }
    }
    bool ok = present(renderer);
    if (ok && output >= 0 && !first_frame) {
        // Share Linux's monotonic clock with the launching Python process.
        struct timespec stamp;
        if (clock_gettime(CLOCK_MONOTONIC, &stamp)) abort();
        dprintf(output, "first %lld%09ld\n", (long long)stamp.tv_sec, stamp.tv_nsec);
        first_frame = true;
    }
    Uint64 now = SDL_GetTicksNS();
    for (unsigned i = 0; i < pending; i++)
        dprintf(output, "%llu %llu %llu\n", (unsigned long long)queued[i],
                (unsigned long long)dispatched[i], (unsigned long long)now);
    pending = 0;
    return ok;
}
