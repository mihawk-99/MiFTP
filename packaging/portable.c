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
    unsigned long first, begin, size;
};
struct block {
    unsigned long offset, compressed, begin, size;
};
extern const unsigned char miftp_payload[];
#include "manifest.h"

#define COUNT(a) (sizeof(a) / sizeof((a)[0]))

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <bcrypt.h>
#include <process.h>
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
#include <pthread.h>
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

// Work on one bounded group of complete files at a time. Threads
// write disjoint spans into memory. Only the main thread creates files,
// manages paths, starts the child and performs cleanup.
enum { WORKERS = 6, WINDOW = 32 << 20 };

struct lane {
    unsigned char *buffer;
    size_t origin, first, end, step;
    int ok;
};

static void inflate_lane(struct lane *lane) {
    for (size_t i = lane->first; i < lane->end; i += lane->step) {
        const struct block *b = &blocks[i];
        // A zero-length component still checks its complete
        // zlib stream. Do not point it into a neighboring output span.
        unsigned char empty;
        unsigned char *dst = b->size ? lane->buffer + (b->begin - lane->origin) : &empty;
        unsigned long len = b->size ? b->size : 1;
        if (uncompress(dst, &len,
                       miftp_payload + b->offset, b->compressed) != Z_OK || len != b->size) return;
    }
    lane->ok = 1;
}

#ifdef _WIN32
typedef HANDLE worker;
static unsigned __stdcall run_lane(void *arg) {
    inflate_lane(arg);
    return 0;
}
static int start_lane(worker *thread, struct lane *lane) {
    *thread = (HANDLE)_beginthreadex(NULL, 0, run_lane, lane, 0, NULL);
    return *thread != NULL;
}
static void wait_lane(worker thread) {
    if (WaitForSingleObject(thread, INFINITE) != WAIT_OBJECT_0) _Exit(EXIT_FAILURE);
    CloseHandle(thread);
}
static size_t processors(void) {
    SYSTEM_INFO info;
    GetSystemInfo(&info);
    return info.dwNumberOfProcessors;
}
#else
typedef pthread_t worker;
static void *run_lane(void *arg) {
    inflate_lane(arg);
    return NULL;
}
static int start_lane(worker *thread, struct lane *lane) {
    return !pthread_create(thread, NULL, run_lane, lane);
}
static void wait_lane(worker thread) {
    if (pthread_join(thread, NULL)) _Exit(EXIT_FAILURE);
}
static size_t processors(void) {
    long n = sysconf(_SC_NPROCESSORS_ONLN);
    return n > 0 ? (size_t)n : 1;
}
#endif

static int unpack_group(size_t *files, size_t end, unsigned char *buffer, size_t cpus) {
    const struct component *first = &components[*files];
    size_t stop = end == COUNT(components) ? COUNT(blocks) : components[end].first;
    size_t count = stop - first->first;
    if (count > WORKERS) count = WORKERS;
    if (cpus && count > cpus) count = cpus;
    struct lane lanes[WORKERS];
    worker threads[WORKERS];
    size_t active = 0;
    for (size_t i = 0; i < count; ++i) {
        lanes[i] = (struct lane){buffer, first->begin, first->first + i, stop, count, 0};
        // Run the final lane and any unavailable threads inline.
        if (i + 1 < count && start_lane(&threads[active], &lanes[i])) ++active;
        else inflate_lane(&lanes[i]);
    }
    while (active) wait_lane(threads[--active]);
    for (size_t i = 0; i < count; ++i)
        if (!lanes[i].ok) return 0;
    while (*files < end) {
        const struct component *part = &components[(*files)++];
        const letter *path = location(part->path);
        if (!path || !write_file(path, buffer + (part->begin - first->begin), part->size,
                                 !strcmp(part->path, "bin/miftp"))) return 0;
    }
    return 1;
}

static int unpack(size_t *files) {
    const size_t cpus = processors();
    while (*files < COUNT(components)) {
        const size_t first = *files;
        size_t end = first + 1;
        while (end < COUNT(components) &&
               components[end].begin - components[first].begin + components[end].size <= WINDOW) ++end;
        unsigned char *bytes;
        for (;;) {
            size_t size = components[end - 1].begin - components[first].begin + components[end - 1].size;
            bytes = malloc(size ? size : 1);
            if (bytes) break;
            // Low memory must not prevent an archive that fits one
            // component at a time from starting as it did previously.
            if (end == first + 1) return 0;
            end = first + (end - first) / 2;
        }
        int ok = unpack_group(files, end, bytes, cpus);
        free(bytes);
        if (!ok) return 0;
    }
    return 1;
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
    if (!unpack(&files)) goto failed;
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
