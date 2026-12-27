// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

#include <stdlib.h>
#include <stdio.h>
#include <windows.h>

#ifndef _UCRT
#error "Build the Windows client with a UCRT-based MinGW-w64 toolchain"
#endif

// Blood 0.0.23 consumes UTF-8 argv through its emitted main. MinGW's narrow
// startup substitutes unrepresentable characters using the system code page.
extern int main(int, char **, char **);

int wmain(int argc, wchar_t **wide) {
    char **args = calloc((size_t)argc + 1, sizeof *args);
    if (!args) return EXIT_FAILURE;
    int result = EXIT_FAILURE;
    for (int i = 0; i < argc; ++i) {
        int bytes = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, wide[i], -1, NULL, 0, NULL, NULL);
        if (bytes <= 0 || !(args[i] = malloc((size_t)bytes)) ||
            WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, wide[i], -1, args[i], bytes, NULL, NULL) != bytes) {
            fputs("Cannot convert Windows arguments to UTF-8.\n", stderr);
            goto done;
        }
    }
    result = main(argc, args, _environ);
done:
    for (int i = 0; i < argc; ++i) free(args[i]);
    free(args);
    return result;
}
