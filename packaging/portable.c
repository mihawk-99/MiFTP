// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

// Native one-file distribution. The read-only manifest and compressed data
// are linked in at build time. Never load a runtime from a previous launch.
#ifdef __APPLE__
// The Apple SDK hides mkdtemp in its strict POSIX namespace.
#define _DARWIN_C_SOURCE
#else
#define _POSIX_C_SOURCE 200809L
#endif
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zlib.h>

struct component {
    const char *path;
    unsigned long offset, compressed, size;
};
extern const unsigned char miftp_payload[];
#include "manifest.h"

#define COUNT(a) (sizeof(a) / sizeof((a)[0]))

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <bcrypt.h>
#include <sddl.h>
#include <wchar.h>

typedef wchar_t letter;
#define LIMIT 32768
static letter base[LIMIT];
static letter path[LIMIT];

static PSECURITY_DESCRIPTOR permissions(void) {
    HANDLE token;
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token)) return NULL;
    DWORD size;
    union { TOKEN_USER info; unsigned char bytes[sizeof(TOKEN_USER) + SECURITY_MAX_SID_SIZE]; } user;
    int ok = GetTokenInformation(token, TokenUser, &user, sizeof user, &size);
    CloseHandle(token);
    wchar_t *id;
    if (!ok || !ConvertSidToStringSidW(user.info.User.Sid, &id)) return NULL;
    wchar_t rules[256];
    int count = swprintf(rules, COUNT(rules), L"D:P(A;OICI;FA;;;%ls)(A;OICI;FA;;;SY)", id);
    LocalFree(id);
    PSECURITY_DESCRIPTOR acl = NULL;
    if (count <= 0 || !ConvertStringSecurityDescriptorToSecurityDescriptorW(
            rules, SDDL_REVISION_1, &acl, NULL)) return NULL;
    return acl;
}

static int prepare(void) {
    wchar_t temp[LIMIT];
    DWORD n = GetTempPathW(LIMIT, temp);
    unsigned char random[16];
    if (!n || n >= LIMIT - 512 ||
        BCryptGenRandom(NULL, random, sizeof random, BCRYPT_USE_SYSTEM_PREFERRED_RNG) != 0)
        return 0;
    swprintf(base, LIMIT, L"%lsMiFTP-", temp);
    for (size_t i = 0; i < sizeof random; ++i)
        swprintf(base + wcslen(base), 3, L"%02x", random[i]);

    // Temp might be redirected to a shared directory. Do not inherit
    // write permissions for other users on the extracted DLLs.
    PSECURITY_DESCRIPTOR acl = permissions();
    if (!acl) return 0;
    SECURITY_ATTRIBUTES sa = { sizeof sa, acl, FALSE };
    int ok = CreateDirectoryW(base, &sa);
    LocalFree(acl);
    return ok;
}

static const letter *location(const char *name) {
    size_t i = wcslen(base);
    if (i + 2 + strlen(name) > LIMIT) return NULL;
    wcscpy(path, base);
    path[i++] = L'\\';
    while (*name) {
        path[i++] = *name == '/' ? L'\\' : (unsigned char)*name;
        ++name;
    }
    path[i] = 0;
    return path;
}

static int make_folder(const letter *dir) { return CreateDirectoryW(dir, NULL); }

// A file can still be open briefly after the child exits. Retry only
// this launch's manifest entries, with one wait budget for the whole tree.
static void discard(const letter *entry, int directory) {
    static ULONGLONG deadline;
    DWORD delay = 10;
    for (;;) {
        if (directory ? RemoveDirectoryW(entry) : DeleteFileW(entry)) return;
        DWORD error = GetLastError();
        if (error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND) return;
        int transient = error == ERROR_SHARING_VIOLATION || error == ERROR_LOCK_VIOLATION ||
                        error == ERROR_ACCESS_DENIED || error == ERROR_USER_MAPPED_FILE ||
                        error == ERROR_DELETE_PENDING || (directory && error == ERROR_DIR_NOT_EMPTY);
        ULONGLONG now = GetTickCount64();
        if (!deadline) deadline = now + 2000;
        if (!transient || now >= deadline) {
            fprintf(stderr, "MiFTP could not remove temporary %ls (Windows error %lu).\n",
                    entry == base ? L"directory" : entry + wcslen(base) + 1, error);
            return;
        }
        DWORD remaining = (DWORD)(deadline - now);
        Sleep(delay < remaining ? delay : remaining);
        if (delay < 160) delay *= 2;
    }
}

static void remove_folder(const letter *dir) { discard(dir, 1); }
static void erase(const letter *file) { discard(file, 0); }

static int write_file(const letter *file, const void *data, unsigned long size, int executable) {
    (void)executable;
    HANDLE f = CreateFileW(file, GENERIC_WRITE, 0, NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) return 0;
    DWORD written;
    int ok = WriteFile(f, data, size, &written, NULL) && written == size;
    return CloseHandle(f) && ok;
}

static BOOL WINAPI keep_cleaning(DWORD event) {
    return event == CTRL_C_EVENT || event == CTRL_BREAK_EVENT;
}

static int execute(void) {
    STARTUPINFOW startup = {
        .cb = sizeof startup, .dwFlags = STARTF_USESTDHANDLES,
        .hStdInput = GetStdHandle(STD_INPUT_HANDLE),
        .hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE),
        .hStdError = GetStdHandle(STD_ERROR_HANDLE),
    };
    PROCESS_INFORMATION child;
    wchar_t *args = _wcsdup(GetCommandLineW());
    const wchar_t *binary = location("bin/miftp.exe");
    SetConsoleCtrlHandler(keep_cleaning, TRUE);
    int ok = args && binary && CreateProcessW(binary, args, NULL, NULL, TRUE, CREATE_NO_WINDOW,
                                              NULL, NULL, &startup, &child);
    free(args);
    if (!ok) return EXIT_FAILURE;
    CloseHandle(child.hThread);
    DWORD result = EXIT_FAILURE;
    if (WaitForSingleObject(child.hProcess, INFINITE) == WAIT_OBJECT_0)
        GetExitCodeProcess(child.hProcess, &result);
    CloseHandle(child.hProcess);
    return (int)result;
}
#else
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

typedef char letter;
static char base[PATH_MAX], path[PATH_MAX];

static int prepare(void) {
    const char *temp = getenv("TMPDIR");
    if (!temp || *temp != '/') temp = "/tmp";
    int n = snprintf(base, sizeof base, "%s/MiFTP-XXXXXX", temp);
    return n > 0 && (size_t)n < sizeof base && mkdtemp(base) != NULL;
}

static const letter *location(const char *name) {
    int n = snprintf(path, sizeof path, "%s/%s", base, name);
    return n > 0 && (size_t)n < sizeof path ? path : NULL;
}

static int make_folder(const letter *dir) { return mkdir(dir, 0700) == 0; }
static void remove_folder(const letter *dir) { rmdir(dir); }
static void erase(const letter *file) { unlink(file); }

static int write_file(const letter *file, const void *data, unsigned long size, int executable) {
    int fd = open(file, O_WRONLY | O_CREAT | O_EXCL, executable ? 0700 : 0600);
    if (fd < 0) return 0;
    size_t done = 0;
    while (done < size) {
        ssize_t n = write(fd, (const unsigned char *)data + done, size - done);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) break;
        done += (size_t)n;
    }
    return close(fd) == 0 && done == size;
}

static volatile sig_atomic_t running;
static void forward(int sig) {
    int saved = errno;
    if (running > 0) kill((pid_t)running, sig);
    errno = saved;
}

static int execute(char **args) {
    const char *binary = location("bin/miftp");
    if (!binary) return EXIT_FAILURE;
    const int signals[] = { SIGINT, SIGTERM, SIGHUP, SIGQUIT };
    sigset_t mask, prior;
    sigemptyset(&mask);
    for (size_t i = 0; i < COUNT(signals); ++i) sigaddset(&mask, signals[i]);
    if (sigprocmask(SIG_BLOCK, &mask, &prior) != 0) return EXIT_FAILURE;
    pid_t pid = fork();
    if (pid < 0) return EXIT_FAILURE;
    if (!pid) {
        sigprocmask(SIG_SETMASK, &prior, NULL);
        execv(binary, args);
        perror("Could not start MiFTP from temporary storage");
        _exit(126);
    }
    running = pid;
    struct sigaction handler = { .sa_handler = forward };
    sigemptyset(&handler.sa_mask);
    for (size_t i = 0; i < COUNT(signals); ++i) sigaction(signals[i], &handler, NULL);
    sigprocmask(SIG_SETMASK, &prior, NULL);
    int status;
    pid_t child;
    do { child = waitpid(pid, &status, 0); } while (child < 0 && errno == EINTR);
    running = 0;
    if (child < 0) return EXIT_FAILURE;
    if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
    return WIFEXITED(status) ? WEXITSTATUS(status) : EXIT_FAILURE;
}
#endif

static int unpack(const struct component *part) {
    unsigned long len = part->size;
    unsigned char *bytes = malloc(len ? len : 1);
    if (!bytes) return 0;
    const letter *file = location(part->path);
    int ok = file && uncompress(bytes, &len, miftp_payload + part->offset, part->compressed) == Z_OK &&
             len == part->size && write_file(file, bytes, len, !strcmp(part->path, "bin/miftp"));
    free(bytes);
    return ok;
}

#ifdef _WIN32
int wmain(void) {
#else
int main(int argc, char **argv) {
    (void)argc;
#endif
    int result = EXIT_FAILURE;
    if (!prepare()) {
#ifdef _WIN32
        fprintf(stderr, "Temporary directory error %lu\n", GetLastError());
#endif
        fputs("MiFTP could not create a private temporary directory.\n", stderr);
        return result;
    }
    size_t made = 0, files = 0;
    while (made < COUNT(folders)) {
        const letter *dir = location(folders[made]);
        if (!dir || !make_folder(dir)) goto failed;
        ++made;
    }
    while (files < COUNT(components)) {
        if (!unpack(&components[files++])) goto failed;
    }
#ifdef _WIN32
    result = execute();
#else
    result = execute(argv);
#endif
    goto cleanup;
failed:
    fputs("Could not unpack MiFTP. Check the download and available temporary space.\n", stderr);
cleanup:
    // Only remove this launch's known files. Never walk a user directory.
    while (files) {
        const letter *file = location(components[--files].path);
        if (file) erase(file);
    }
    while (made) {
        const letter *dir = location(folders[--made]);
        if (dir) remove_folder(dir);
    }
    remove_folder(base);
    return result;
}
