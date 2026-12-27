// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

#include <SDL3/SDL.h>

// SDL can finish on a different thread, including after the requesting
// dialog has closed. Only copy the result here. Blood owns all UI state.
static SDL_AtomicInt status;
static char initial[4097], selected[4097];
static const SDL_DialogFileFilter filters[] = {
    { "Site profiles", "json;xml" }, { "All files", "*" }
};

static const SDL_DialogFileFilter certificates[] = {
    { "CA certificates", "pem;crt;cer" }, { "All files", "*" }
};

static void SDLCALL selected_file(void *userdata, const char *const *paths, int filter)
{
    (void)userdata;
    (void)filter;
    int result = -1;
    if (paths && !paths[0]) {
        result = 1;
    } else if (paths && SDL_strlcpy(selected, paths[0], sizeof selected) < sizeof selected) {
        result = 2;
    }
    SDL_SetAtomicInt(&status, result);
}

void miftp_dialog_start(SDL_Window *window, const char *path, bool loading)
{
    SDL_strlcpy(initial, path, sizeof initial);
    SDL_SetAtomicInt(&status, 0);
    if (loading) {
        SDL_ShowOpenFileDialog(selected_file, NULL, window, filters, 2, initial, false);
    } else {
        SDL_ShowSaveFileDialog(selected_file, NULL, window, filters, 2, initial);
    }
}

void miftp_dialog_key(SDL_Window *window, const char *path, bool certificate)
{
    SDL_strlcpy(initial, path, sizeof initial);
    SDL_SetAtomicInt(&status, 0);
    SDL_ShowOpenFileDialog(selected_file, NULL, window,
                           certificate ? certificates : NULL,
                           certificate ? 2 : 0, initial, false);
}

int miftp_dialog_result(char *out, size_t capacity)
{
    int result = SDL_GetAtomicInt(&status);
    if (result == 2 && SDL_strlcpy(out, selected, capacity) >= capacity) {
        return -1;
    }
    return result;
}
