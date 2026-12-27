// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

// Match MiFTP's store/lookup subset of secret-tool. The runtime's libsecret
// manages a per-app keyring using the Secret portal, without a bus grant.
// Keep these synchronous operations in a child with the existing timeout.
#include <libsecret/secret.h>
#include <stdio.h>
#include <string.h>

static int store(GHashTable *attrs, const char *label)
{
    // Match the desktop's valid_setting limit. Reject any truncated input.
    char password[4097];
    size_t n = fread(password, 1, sizeof password, stdin);
    if (!n || n == sizeof password || ferror(stdin) ||
        !g_utf8_validate(password, n, NULL) || memchr(password, '\r', n) || memchr(password, '\n', n))
        return 1;
    password[n] = 0;
    gboolean saved = secret_password_storev_sync(NULL, attrs, NULL, label, password, NULL, NULL);
    secret_password_wipe(password);
    return saved ? 0 : 1;
}

int main(int argc, char **argv)
{
    if (argc == 2 && !strcmp(argv[1], "--help")) {
        puts("MiFTP Flatpak keyring helper");
        return 0;
    }
    if (argc < 11 || !g_file_test("/.flatpak-info", G_FILE_TEST_EXISTS)) return 1;
    gboolean save = !strcmp(argv[1], "store");
    int i = save ? 4 : 3;
    if ((!save && strcmp(argv[1], "lookup")) || (save && !g_str_has_prefix(argv[2], "--label=")) ||
        strcmp(argv[i - 1], "--") || (argc - i != 8 && argc - i != 10)) return 1;
    g_autoptr(GHashTable) attrs = g_hash_table_new(g_str_hash, g_str_equal);
    for (; i < argc; i += 2) g_hash_table_insert(attrs, argv[i], argv[i + 1]);
    g_setenv("SECRET_BACKEND", "file", TRUE);
    if (save) return store(attrs, argv[2] + strlen("--label="));
    char *password = secret_password_lookupv_sync(NULL, attrs, NULL, NULL);
    if (!password) return 1;
    int status = fputs(password, stdout) == EOF || fflush(stdout) != 0;
    secret_password_free(password);
    return status;
}
