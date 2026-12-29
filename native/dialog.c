// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

#include <SDL3/SDL.h>

// SDL can finish on a different thread, including after the requesting
// dialog has closed. Only copy the result here. Blood owns all UI state.
static SDL_AtomicInt status;
static char initial[4097], selected[4097];
static const SDL_DialogFileFilter filters[] = {
    { "Site profiles", "json;xml;ini;dat" }, { "All files", "*" }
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
#elif defined(__linux__)
#include <xcb/xcb.h>
#include <stdlib.h>

// SDL's X11 backend can publish only the primary surface. Reuse the Cairo
// ARGB32 buffers so X11 panels also get the larger, lettered alternatives.
// Keep SDL's original icon if the window or display is unavailable.
bool miftp_dialog_x11_icons(SDL_Window *window, SDL_Surface *icon)
{
    xcb_window_t xid = (xcb_window_t)SDL_GetNumberProperty(
        SDL_GetWindowProperties(window), SDL_PROP_WINDOW_X11_WINDOW_NUMBER, 0);
    if (!xid) return false;

    SDL_Surface **images = SDL_GetSurfaceImages(icon, NULL);
    if (!images) return false;
    bool applied = false;
    xcb_connection_t *c = xcb_connect(NULL, NULL);
    if (c && !xcb_connection_has_error(c)) {
        static const char name[] = "_NET_WM_ICON";
        xcb_intern_atom_cookie_t atom = xcb_intern_atom(c, 0, sizeof name - 1, name);
        // One atomic property update. Stay within a core X11 request even
        // without BIG-REQUESTS by omitting oversized trailing images.
        uint32_t capacity = xcb_get_setup(c)->maximum_request_length;
        uint32_t *data = SDL_malloc(capacity * sizeof *data);
        uint32_t used = 0;
        for (int i = 0; data && images[i]; ++i) {
            const SDL_Surface *s = images[i];
            if (s->format != SDL_PIXELFORMAT_ARGB8888 || s->w <= 0 || s->w > 256 ||
                s->w != s->h || s->pitch != s->w * 4) continue;
            uint32_t n = s->w * s->h;
            if (used + n + 2 + sizeof(xcb_change_property_request_t)/4 > capacity) continue;
            data[used++] = s->w;
            data[used++] = s->h;
            SDL_memcpy(data + used, s->pixels, n * sizeof *data);
            used += n;
        }
        xcb_intern_atom_reply_t *reply = xcb_intern_atom_reply(c, atom, NULL);
        if (reply && used) {
            xcb_void_cookie_t request = xcb_change_property_checked(
                c, XCB_PROP_MODE_REPLACE, xid, reply->atom, XCB_ATOM_CARDINAL, 32, used, data);
            xcb_generic_error_t *error = xcb_request_check(c, request);
            applied = !error && !xcb_connection_has_error(c);
            free(error);
        }
        free(reply);
        SDL_free(data);
    }
    if (c) xcb_disconnect(c);
    SDL_free(images);
    return applied;
}
#endif
