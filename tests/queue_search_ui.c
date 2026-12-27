// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

// Test only. Drive the dummy SDL window through its normal event loop.
// Advance on presented dashboard text, independent of frame rate and DPI.
#define _GNU_SOURCE
#include <SDL3/SDL.h>
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static enum {
    RESTORE, WAITING_FIELD, WAITING_SCAN, WAITING_MATCH, WAITING_REMOVED,
    HISTORY_FIELD, ABSENT_SCAN, ABSENT_RESULT, MATCH_FIELD, MATCH_SCAN, HISTORY_REMOVED, DONE
} step;
static struct {
    int waiting, successful;
    bool listed, searching, match, empty;
} frame;

void pango_cairo_show_layout(void *cr, void *layout) {
    static void (*show)(void *, void *);
    static const char *(*get_text)(void *);
    if (!show) {
        show = dlsym(RTLD_NEXT, "pango_cairo_show_layout");
        get_text = dlsym(RTLD_NEXT, "pango_layout_get_text");
    }
    const char *text = get_text(layout);
    if (!strcmp(text, "probe-ready.bin")) frame.listed = true;
    if (!strcmp(text, "Searching…")) frame.searching = true;
    if (!strcmp(text, "needle-É.txt")) frame.match = true;
    if (!strcmp(text, "No matching transfers")) frame.empty = true;
    if (sscanf(text, "Queued files (%d)", &frame.waiting) != 1)
        (void)sscanf(text, "Waiting (%d)", &frame.waiting);
    if (sscanf(text, "Successful transfers (%d)", &frame.successful) != 1)
        (void)sscanf(text, "Successful (%d)", &frame.successful);
    show(cr, layout);
}

static void push(SDL_Event *event) {
    if (!SDL_PushEvent(event)) {
        fprintf(stderr, "Cannot queue test event: %s\n", SDL_GetError());
        _Exit(EXIT_FAILURE);
    }
}

static void key(SDL_Keycode code, SDL_Keymod mods) {
    SDL_Event event;
    SDL_zero(event);
    event.key.type = SDL_EVENT_KEY_DOWN;
    event.key.down = true;
    event.key.key = code;
    event.key.mod = mods;
    push(&event);
}

static void type_query(const char *phrase) {
    SDL_Event event;
    SDL_zero(event);
    event.text.type = SDL_EVENT_TEXT_INPUT;
    event.text.text = phrase;
    push(&event);
}

static void remove_matches(void) {
    key(SDLK_RETURN, 0);
    key(SDLK_A, SDL_KMOD_CTRL);
    key(SDLK_DELETE, 0);
}

static void check_scan(void) {
    if (!frame.searching || frame.match || frame.empty) {
        fprintf(stderr, "Expected a pending search before publishing results at step %d\n", step);
        _Exit(EXIT_FAILURE);
    }
}

static void advance(void) {
    switch (step) {
    case RESTORE:
        // Queue restoration can precede the initial local listing. Wait for
        // both before moving from Quickconnect through Local to the queue.
        if (!frame.listed || frame.waiting != 2 || frame.successful != 2) return;
        key(SDLK_F6, 0);
        key(SDLK_F6, 0);
        key(SDLK_F, SDL_KMOD_CTRL);
        break;
    case WAITING_FIELD:
    case MATCH_FIELD:
        type_query("*é.txt");
        break;
    case WAITING_SCAN:
        check_scan();
        break;
    case WAITING_MATCH:
        if (!frame.match || frame.searching) return;
        remove_matches();
        break;
    case WAITING_REMOVED:
        if (frame.waiting != 1 || !frame.empty) return;
        key(SDLK_LEFT, 0);
        key(SDLK_F, SDL_KMOD_CTRL);
        break;
    case HISTORY_FIELD:
        if (!frame.match) return;
        type_query("*absent-é*");
        break;
    case ABSENT_SCAN:
    case MATCH_SCAN:
        // Queue all three keystrokes before any further redraw.
        check_scan();
        remove_matches();
        break;
    case ABSENT_RESULT:
        if (!frame.empty || frame.successful != 2) return;
        key(SDLK_F, SDL_KMOD_CTRL);
        break;
    case HISTORY_REMOVED: {
        if (!frame.empty || frame.waiting != 1 || frame.successful != 1) return;
        SDL_Event quit;
        SDL_zero(quit);
        quit.type = SDL_EVENT_QUIT;
        push(&quit);
        break;
    }
    case DONE:
        return;
    }
    step++;
}

bool SDLCALL SDL_RenderPresent(SDL_Renderer *renderer) {
    static bool (SDLCALL *present)(SDL_Renderer *);
    if (!present) present = dlsym(RTLD_NEXT, "SDL_RenderPresent");
    bool ok = present(renderer);
    if (ok) advance();
    SDL_zero(frame);
    return ok;
}
