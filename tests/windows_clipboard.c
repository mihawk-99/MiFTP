// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

// Used only by the isolated Windows desktop test. Provide Explorer's
// native multiple-file format without supplying a text fallback.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shlobj.h>
#include <string.h>
#include <stdlib.h>

int main(void)
{
    if (!getenv("MIFTP_PRIVATE_CLIPBOARD") ||
        !GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "wine_get_version")) return 1;
    const WCHAR names[] = L"C:\\users\\fixture\\incoming\\\x6c34 #1.bin\0"
                          L"C:\\users\\fixture\\incoming\\50%.txt\0";
    HWND owner = CreateWindowW(L"STATIC", L"MiFTP test", 0, 0, 0, 0, 0, HWND_MESSAGE, NULL, NULL, NULL);
    HGLOBAL storage = GlobalAlloc(GHND, sizeof(DROPFILES) + sizeof names);
    if (!owner || !storage) return 2;
    DROPFILES *files = GlobalLock(storage);
    if (!files) return 3;
    files->pFiles = sizeof *files;
    files->fWide = TRUE;
    memcpy(files + 1, names, sizeof names);
    GlobalUnlock(storage);
    if (!OpenClipboard(owner)) return 4;
    int ok = EmptyClipboard() && SetClipboardData(CF_HDROP, storage);
    CloseClipboard();
    DestroyWindow(owner);
    return ok ? 0 : 5;
}
