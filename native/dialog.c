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

#ifdef _WIN32
#include <windows.h>

// SDL supplies the small butterfly. Give Windows a distinct large icon for
// the taskbar without replacing SDL's class icon or owning either handle.
void miftp_dialog_taskbar(SDL_Window *window)
{
    HWND hwnd = SDL_GetPointerProperty(SDL_GetWindowProperties(window), SDL_PROP_WINDOW_WIN32_HWND_POINTER, NULL);
    if (!hwnd) return;
    HICON large = LoadImageW(GetModuleHandleW(NULL), MAKEINTRESOURCEW(1), IMAGE_ICON,
                             GetSystemMetrics(SM_CXICON), GetSystemMetrics(SM_CYICON), LR_SHARED);
    if (!large) return;
    HICON small = (HICON)SendMessageW(hwnd, WM_GETICON, ICON_SMALL, 0);
    if (!small) small = (HICON)GetClassLongPtrW(hwnd, GCLP_HICON);
    if (small) SendMessageW(hwnd, WM_SETICON, ICON_SMALL, (LPARAM)small);
    SendMessageW(hwnd, WM_SETICON, ICON_BIG, (LPARAM)large);
}
#endif
