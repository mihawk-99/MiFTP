// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

// Read file manager selections only for an explicit file Paste. A paste
// from another application never grants permission to remove originals.
#include <SDL3/SDL.h>
#include <stdint.h>
#include <string.h>

enum { TOO_LARGE = -2, INVALID = -1, NO_FILES = 0, URI_LIST = 1, WINDOWS_PATHS = 2 };
enum { MAX_LIST = 64 * 1024 * 1024 };

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shlobj.h>

// Explorer's CF_HDROP contains absolute UTF-16 paths separated by NULs.
// Require a complete list. Don't read a partial offer as a shorter one.
static char *windows_paths(const void *data, size_t bytes, int *kind)
{
    *kind = INVALID;
    if (!data || bytes < sizeof(DROPFILES)) return NULL;
    const DROPFILES *header = data;
    size_t offset = header->pFiles;
    if (!header->fWide || offset < sizeof(*header) || offset > bytes || offset % sizeof(WCHAR)) return NULL;
    const WCHAR *paths = (const WCHAR *)((const unsigned char *)data + offset);
    size_t units = (bytes - offset) / sizeof(WCHAR);
    if (units < 3 || !paths[0]) return NULL;
    size_t end = 0;
    while (end + 1 < units && (paths[end] || paths[end + 1])) {
        if (end >= MAX_LIST) { *kind = TOO_LARGE; return NULL; }
        if (paths[end] == '\r' || paths[end] == '\n') return NULL;
        ++end;
    }
    if (end + 1 >= units || !end) return NULL;
    int n = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, paths, (int)end, NULL, 0, NULL, NULL);
    if (n <= 0) return NULL;
    if (n > MAX_LIST) { *kind = TOO_LARGE; return NULL; }
    char *list = SDL_malloc((size_t)n + 1);
    if (!list) return NULL;
    if (WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, paths, (int)end, list, n, NULL, NULL) != n) {
        SDL_free(list);
        return NULL;
    }
    for (int i = 0; i < n; ++i) {
        if (!list[i]) list[i] = '\n';
        else if (list[i] == '\\') list[i] = '/';
    }
    list[n] = 0;
    *kind = WINDOWS_PATHS;
    return list;
}

// Test the native representation and encoding without opening or changing
// the user's clipboard, including when run from a portable signed copy.
bool miftp_clipboard_check(void)
{
    struct { DROPFILES header; WCHAR names[64]; } sample = {
        { .pFiles = sizeof(DROPFILES), .fWide = TRUE },
        L"C:\\Donn\xe9" L"es\\\x6c34.jpg\0C:\\Donn\xe9" L"es\\%20.txt\0"
    };
    int kind = INVALID;
    char *names = windows_paths(&sample, sizeof sample, &kind);
    bool ok = names && kind == WINDOWS_PATHS &&
              !strcmp(names, "C:/Donn\xc3\xa9" "es/\xe6\xb0\xb4.jpg\nC:/Donn\xc3\xa9" "es/%20.txt");
    SDL_free(names);
    names = windows_paths(&sample, sizeof(DROPFILES) + 7 * sizeof(WCHAR), &kind);
    ok = ok && !names && kind == INVALID;
    SDL_free(names);
    return ok;
}
#endif

char *miftp_clipboard_files(int *kind)
{
    *kind = NO_FILES;
#ifdef _WIN32
    if (IsClipboardFormatAvailable(CF_HDROP)) {
        *kind = INVALID;
        if (!OpenClipboard(NULL)) return NULL;
        HGLOBAL package = GetClipboardData(CF_HDROP);
        const void *contents = package ? GlobalLock(package) : NULL;
        char *list = contents ? windows_paths(contents, GlobalSize(package), kind) : NULL;
        if (contents) GlobalUnlock(package);
        CloseClipboard();
        return list;
    }
    // SDL 3.4 on Windows treats any text/* request as Unicode text.
    // Only CF_HDROP distinguishes an Explorer selection from our path text.
    return NULL;
#else
    // SDL supplies file URLs from Finder and the Linux desktop. Some
    // file managers offer only the GNOME list with a copy/cut header.
    const char *types[] = {"text/uri-list", "x-special/gnome-copied-files"};
    for (size_t i = 0; i < SDL_arraysize(types); ++i) {
        if (!SDL_HasClipboardData(types[i])) continue;
        size_t n = 0;
        char *list = SDL_GetClipboardData(types[i], &n);
        if (list && n && list[n - 1] == 0) --n;
        if (n > MAX_LIST || !list || !n || memchr(list, 0, n)) {
            SDL_free(list);
            *kind = n > MAX_LIST ? TOO_LARGE : INVALID;
            return NULL;
        }
        // Binary clipboard types do not promise a trailing NUL.
        char *terminated = SDL_realloc(list, n + 1);
        if (!terminated) { SDL_free(list); *kind = INVALID; return NULL; }
        terminated[n] = 0;
        *kind = URI_LIST;
        return terminated;
    }
    return NULL;
#endif
}
