// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

// Test-only probe for the dummy driver. Require actual dashboard text and
// a successful frame, including the number of rows in the restored tab.
#define _GNU_SOURCE
#include <SDL3/SDL.h>
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static bool dashboard, loading, restored, requested;
static const char *quit_on;

void pango_cairo_show_layout(void *cr, void *layout) {
    static void (*show)(void *, void *);
    static const char *(*get_text)(void *);
    static char full[64], compact[64];
    if (!show) {
        show = dlsym(RTLD_NEXT, "pango_cairo_show_layout");
        get_text = dlsym(RTLD_NEXT, "pango_layout_get_text");
        quit_on = getenv("MIFTP_QUIT_ON_QUEUE_FRAME");
        const char *rows = getenv("MIFTP_HISTORY_ROWS");
        snprintf(full, sizeof full, "Successful transfers (%s)", rows);
        snprintf(compact, sizeof compact, "Successful (%s)", rows);
    }
    const char *text = get_text(layout);
    if (!strcmp(text, "Queued files")) dashboard = true;
    if (!strcmp(text, "Restoring the transfer queue…")) loading = true;
    if (!strcmp(text, full) || !strcmp(text, compact)) restored = true;
    if (quit_on && !strcmp(text, quit_on)) requested = true;
    show(cr, layout);
}

bool SDLCALL SDL_RenderPresent(SDL_Renderer *renderer) {
    static bool (SDLCALL *present)(SDL_Renderer *);
    if (!present) present = dlsym(RTLD_NEXT, "SDL_RenderPresent");
    bool ok = present(renderer);
    if (ok) {
        if (requested) {
            SDL_Event quit = {0};
            quit.type = SDL_EVENT_QUIT;
            if (!SDL_PushEvent(&quit)) abort();
        }
        struct timespec stamp;
        if (clock_gettime(CLOCK_MONOTONIC, &stamp)) abort();
        const char *state = requested ? "quit" : !dashboard ? "other" : restored ? "restored" : loading ? "loading" : "empty";
        dprintf(atoi(getenv("MIFTP_HISTORY_FD")), "%s %lld%09ld\n",
                state, (long long)stamp.tv_sec, stamp.tv_nsec);
    }
    dashboard = loading = restored = requested = false;
    return ok;
}
