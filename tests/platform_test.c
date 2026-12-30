// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

// Run inside a disposable directory. The Windows socket probe uses loopback.
#include "../native/platform.c"
#include <assert.h>
#include <stdio.h>
#ifdef _WIN32
#include <direct.h>
#else
#include <unistd.h>
#endif

static void check_files(void)
{
#ifdef _WIN32
    assert(_mkdir("platform-test") == 0 && _chdir("platform-test") == 0);
#else
    assert(mkdir("platform-test", 0700) == 0 && chdir("platform-test") == 0);
#endif
    uint64_t unit, blocks, available;
    uint64_t dev = 0, ino = 0;
    int identity = miftp_folder_identity(".", &dev, &ino);
    assert(identity == 1 || identity == -1);
#ifndef _WIN32
    if (identity == 1) {
        struct stat parent;
        assert(stat(".", &parent) == 0);
        assert(dev == (uint64_t)parent.st_dev && ino == (uint64_t)parent.st_ino);
        assert(mkdir("real", 0700) == 0 && mkdir("real/sub", 0700) == 0);
        assert(symlink("real", "redirect") == 0);
        assert(miftp_folder_identity("real/sub", &dev, &ino) == 1);
        assert(miftp_folder_identity("redirect/sub", &dev, &ino) == 0);
        assert(miftp_folder_identity("redirect", &dev, &ino) == 0);
        assert(miftp_folder_identity("missing", &dev, &ino) == 0);
    }
#endif
    assert(miftp_local_space(".", &unit, &blocks, &available) == 0);
    assert(unit && blocks && available <= blocks);
    assert(miftp_local_space("missing", &unit, &blocks, &available) != 0);
    const char *unicode = "notes-\xe6\xb0\xb4.txt";
    FILE *source = fopen("source", "wb");
    FILE *target = fopen("target", "wb");
    assert(source && target);
    assert(fputc('a', source) == 'a' && fclose(source) == 0);
    assert(fputc('b', target) == 'b' && fclose(target) == 0);
    assert(miftp_rename_new("source", "target") == -1 && errno == EEXIST);
    assert(miftp_rename_new("source", unicode) == 0);
    assert(miftp_rename_new(unicode, "returned") == 0);
    source = fopen("returned", "rb");
    target = fopen("target", "rb");
    assert(source && target);
    assert(fgetc(source) == 'a' && fclose(source) == 0);
    assert(fgetc(target) == 'b' && fclose(target) == 0);
#ifdef _WIN32
    assert(miftp_rename_new("returned", "bad-\xff") == -1);
    assert(miftp_set_mode("returned", 0600) == -1 && errno == ENOTSUP);
#else
    struct stat info;
    assert(miftp_set_mode("returned", 0600) == 0);
    assert(symlink("returned", "link") == 0);
    assert(miftp_rename_new("target", "link") == -1 && errno == EEXIST);
    (void)miftp_set_mode("link", 0644);
    assert(stat("returned", &info) == 0 && (info.st_mode & 0777) == 0600);
#endif
}

#ifdef _WIN32
static void check_windows_hosts(void)
{
    FILE *input;
    uint64_t size = 0;
    assert(!miftp_load_windows_key("missing", &size));
    assert(!miftp_load_windows_key(".", &size));
    assert(!miftp_load_windows_key("NUL", &size));
    assert(!miftp_load_windows_key("bad-\xff", &size));
    assert(miftp_open_windows_hosts("missing_hosts", &input) == -2);
    assert(miftp_open_windows_hosts(".", &input) == -1);
    assert(miftp_open_windows_hosts("NUL", &input) == -1);
    assert(miftp_open_windows_hosts("bad-\xff", &input) == -1);
    // Text-mode reads would silently skip everything after Ctrl-Z.
    const char data[] = "# test\r\n\x1a\n@revoked\r\n";
    FILE *out = fopen("hosts", "wb");
    assert(out && fwrite(data, 1, sizeof data - 1, out) == sizeof data - 1);
    assert(fclose(out) == 0);
    HANDLE locked = CreateFileW(L"hosts", GENERIC_READ, 0, NULL, OPEN_EXISTING, 0, NULL);
    assert(locked != INVALID_HANDLE_VALUE);
    assert(miftp_open_windows_hosts("hosts", &input) == -1);
    assert(!miftp_load_windows_key("hosts", &size));
    assert(CloseHandle(locked));
    const char *path = "known_hosts-\xe6\xb0\xb4";
    assert(miftp_rename_new("hosts", path) == 0);
    assert(miftp_open_windows_hosts(path, &input) == 0);
    char bytes[sizeof data];
    assert(fread(bytes, 1, sizeof bytes, input) == sizeof data - 1);
    assert(!memcmp(data, bytes, sizeof data - 1) && fclose(input) == 0);
    char *key = miftp_load_windows_key(path, &size);
    assert(key && size == sizeof data - 1 && !memcmp(data, key, sizeof data));
    miftp_free_windows_key(key, size);
    out = fopen("empty", "wb");
    assert(out && fclose(out) == 0 && !miftp_load_windows_key("empty", &size));
    out = fopen("large_hosts", "wb");
    assert(out && fseek(out, 16777216, SEEK_SET) == 0 && fputc('x', out) == 'x');
    assert(fclose(out) == 0);
    assert(miftp_open_windows_hosts("large_hosts", &input) == -1);
    assert(!miftp_load_windows_key("large_hosts", &size));
    puts("PASS Windows known_hosts and identity UTF-8, binary mode, size and open failures");
}
#endif

#ifdef _WIN32
static void check_timeout(void)
{
    WSADATA data;
    assert(WSAStartup(MAKEWORD(2, 2), &data) == 0);
    WSASetLastError(WSAETIMEDOUT);
    assert(win_io_result(SOCKET_ERROR) == -WSAETIMEDOUT);
    WSASetLastError(WSAECONNRESET);
    assert(win_io_result(SOCKET_ERROR) == -WSAECONNRESET);
    WSASetLastError(WSAEWOULDBLOCK);
    assert(win_io_result(SOCKET_ERROR) == -1);
    SOCKET listener = socket(AF_INET, SOCK_STREAM, 0);
    assert(listener != INVALID_SOCKET);
    struct sockaddr_in addr = {0};
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    int length = sizeof addr;
    assert(bind(listener, (struct sockaddr *)&addr, length) == 0);
    assert(getsockname(listener, (struct sockaddr *)&addr, &length) == 0);
    assert(listen(listener, 1) == 0);
    SOCKET fd = socket(AF_INET, SOCK_STREAM, 0);
    assert(fd != INVALID_SOCKET);
    assert(connect(fd, (struct sockaddr *)&addr, length) == 0);
    SOCKET peer = accept(listener, NULL, NULL);
    assert(peer != INVALID_SOCKET);
    assert(closesocket(listener) == 0);
    assert(miftp_win_prepare(fd) == 0);
    int bytes = 0;
    length = sizeof bytes;
    assert(getsockopt(fd, SOL_SOCKET, SO_SNDBUF, (char *)&bytes, &length) == 0);
    assert(length == sizeof bytes && bytes >= 1024 * 1024);
    const int mib = 1024 * 1024;
    assert(!win_upload_target(0, 2 * mib));
    assert(!win_upload_target(mib, 0));
    assert(!win_upload_target(mib, mib));
    assert(win_upload_target(mib, mib + 1) == 2 * mib);
    assert(win_upload_target(mib, 5 * mib) == 8 * mib);
    assert(win_upload_target(8 * mib, ULONG_MAX) == 16 * mib);
    assert(!win_upload_target(16 * mib, ULONG_MAX));
    assert(!win_upload_target(32 * mib, 16 * mib));
    assert(!miftp_win_tune_upload(INVALID_SOCKET, -1));
    const int original = bytes;
    (void)miftp_win_tune_upload(fd, -1);
    assert(getsockopt(fd, SOL_SOCKET, SO_SNDBUF, (char *)&bytes, &length) == 0);
    assert(bytes >= original);
    // The hint grows a socket without requiring provider advice. A small
    // subsequent sample must never undo an earlier capacity increase.
    assert(!miftp_win_tune_upload(INVALID_SOCKET, 4 * mib));
    const int before = bytes;
    (void)miftp_win_tune_upload(fd, 4 * mib);
    assert(getsockopt(fd, SOL_SOCKET, SO_SNDBUF, (char *)&bytes, &length) == 0);
    assert(bytes >= before);  // The OS may clamp SO_SNDBUF below the requested size.
    const int enlarged = bytes;
    (void)miftp_win_tune_upload(fd, mib);
    assert(getsockopt(fd, SOL_SOCKET, SO_SNDBUF, (char *)&bytes, &length) == 0);
    assert(bytes >= enlarged);
    uint8_t byte = 0;
    assert(miftp_win_recv(fd, &byte, 1) == -1);
    assert(miftp_win_wait(fd, 1, 0) == 0);
    assert(miftp_win_wait(fd, 0, 1) == 1);
    assert(send(peer, "x", 1, 0) == 1);
    assert(shutdown(peer, SD_SEND) == 0);
    // A final byte must be returned before EOF even if both are ready.
    for (int i = 0; i < 2; ++i) {
        int ready = 0;
        for (int attempt = 0; !ready && attempt < 500; ++attempt)
            ready = miftp_win_wait(fd, 1, 0);
        assert(ready == 1);
        assert(miftp_win_recv(fd, &byte, 1) == 1 - i && byte == 'x');
    }
    // The other half of the socket is open. Fill it until backpressure,
    // then compare everything accepted, including any partial writes.
    static uint8_t block[65536];
    for (size_t i = 0; i < sizeof block; i++) block[i] = (uint8_t)i;
    int sent = 0;
    while (sent < 64 * 1024 * 1024) {
        int n = miftp_win_send(fd, block, sizeof block);
        if (n == -1) break;
        assert(n > 0 && n <= (int)sizeof block);
        sent += n;
        if (n < (int)sizeof block) break;
    }
    assert(sent > 0 && sent < 64 * 1024 * 1024);
    assert(shutdown(fd, SD_SEND) == 0);
    int received = 0;
    for (;;) {
        int n = recv(peer, (char *)block, sizeof block, 0);
        if (n == 0) break;
        assert(n > 0);
        for (int i = 0; i < n; i++) assert(block[i] == (uint8_t)(received + i));
        received += n;
    }
    assert(received == sent);
    assert(closesocket(peer) == 0 && closesocket(fd) == 0);
    assert(miftp_win_send(INVALID_SOCKET, &byte, 1) < -1);
    assert(miftp_win_recv(INVALID_SOCKET, &byte, 1) < -1);
    assert(WSACleanup() == 0);
}
#else
static void check_timeout(void)
{
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    assert(fd >= 0);
#ifdef __linux__
    const int mb = 1024 * 1024;
    assert(miftp_buffer_size(1000, 32 * mb, 32 * mb, mb) == 0);
    assert(miftp_buffer_size(50000, 256 * 1024, 32 * mb, mb) == 0);
    assert(miftp_buffer_size(50000, 64 * mb, 64 * mb, mb) == 0);
    assert(miftp_buffer_size(50000, 64 * mb, 32 * mb, 48 * mb) == 0);
    assert(miftp_buffer_size(50000, 16 * mb, 32 * mb, mb) == 16 * mb);
    assert(!limit_unsent(-1));
    assert(send_buffer_size(149999, 32 * mb, 32 * mb, mb) == 0);
    assert(send_buffer_size(200000, 256 * 1024, 32 * mb, mb) == 0);
    assert(send_buffer_size(200000, 32 * mb, 16 * mb, mb) == 0);
    assert(send_buffer_size(200000, 64 * mb, 64 * mb, mb) == 0);
    assert(send_buffer_size(200000, 64 * mb, 32 * mb, 48 * mb) == 0);
    assert(send_buffer_size(150000, 24 * mb, 32 * mb, mb) == 24 * mb);
    miftp_bulk_receiver(fd);
    assert(!bulk_route(1000, "cubic"));
    assert(!bulk_route(19999, "reno"));
    assert(bulk_route(20000, "cubic"));
    assert(bulk_route(125000, "reno"));
    assert(bulk_route(125000, "bbr"));
    assert(!bulk_route(1000, "bbr"));
    assert(!bulk_route(125000, "dctcp"));
    assert(!bulk_route(125000, "other"));
    assert(miftp_bulk_sender(fd, 0) == 0);
    assert(miftp_bulk_sender(fd, 1) == 0);
    uint64_t cap = 0;
    assert(miftp_pace_upload(-1, &cap, mb) == 0 && cap == 0);
    struct miftp_upload_window window = {0};
    assert(miftp_upload_allowance(-1, &window, mb) == mb);
#ifdef TCP_INQ
    struct tcp_info sample = {
        .tcpi_min_rtt = 80000,
        .tcpi_rtt = 80000,
        .tcpi_busy_time = 80000,
        .tcpi_delivery_rate = 30000000,
        .tcpi_bytes_acked = 2 * mb,
        .tcpi_snd_mss = 1448,
    };
    // The H-TCP path leaves startup and early loss alone, then bounds
    // all outstanding bytes, including those still waiting to be sent.
    struct miftp_upload_window fast = {.htcp = 1};
    struct tcp_info medium = sample;
    medium.tcpi_min_rtt = medium.tcpi_rtt = 40000;
    medium.tcpi_delivery_rate = 12500000;
    assert(window_allowance(&fast, &medium, mb) == mb && !fast.limit);
    medium.tcpi_rtt = 88000;
    medium.tcpi_total_retrans = 1;
    assert(window_allowance(&fast, &medium, mb) == mb && !fast.limit);
    medium.tcpi_total_retrans = 0;
    assert(window_allowance(&fast, &medium, mb) == mb && fast.limit == 4 * mb + 2000000);
    medium.tcpi_notsent_bytes = fast.limit;
    assert(!window_allowance(&fast, &medium, mb));
    medium.tcpi_notsent_bytes = 0;
    medium.tcpi_unacked = 5000;
    assert(!window_allowance(&fast, &medium, mb));
    medium.tcpi_unacked = 0;
    medium.tcpi_delivery_rate = 125000000;
    assert(window_allowance(&fast, &medium, mb) == mb && fast.limit == 16 * mb);
    medium.tcpi_delivery_rate = 12500000;
    assert(window_allowance(&fast, &medium, mb) == mb && fast.limit < 16 * mb && fast.limit > 15 * mb);

    // No override on an ordinary path, a small pipe or early losses.
    assert(window_allowance(&window, &sample, mb) == mb && !window.limit);
    sample.tcpi_rtt = 140000;
    sample.tcpi_delivery_rate = 6000000;
    assert(window_allowance(&window, &sample, mb) == mb && !window.limit);
    sample.tcpi_delivery_rate = 30000000;
    sample.tcpi_total_retrans = 1;
    assert(window_allowance(&window, &sample, mb) == mb && !window.limit);
    sample.tcpi_total_retrans = 0;
    sample.tcpi_unacked = 3000;
    assert(!window_allowance(&window, &sample, mb));
    uint64_t initial = window.limit;
    assert(initial >= 3 * mb && initial < 4 * mb);
    sample.tcpi_unacked = 0;
    sample.tcpi_notsent_bytes = initial - 64 * 1024;
    assert(window_allowance(&window, &sample, mb) == 64 * 1024);
    // A capacity drop can leave the old peak delivery rate intact.
    sample.tcpi_rtt = 500000;
    sample.tcpi_busy_time += 100000;
    sample.tcpi_bytes_acked += 500000;
    assert(!window_allowance(&window, &sample, mb) && window.limit < initial);
    uint64_t drained = window.limit;
    assert(!window_allowance(&window, &sample, mb) && window.limit == drained);
    sample.tcpi_rtt = 82000;
    sample.tcpi_notsent_bytes = 0;
    sample.tcpi_busy_time += 100000;
    sample.tcpi_bytes_acked += 3000000;
    assert(window_allowance(&window, &sample, mb) == mb && window.limit > drained);
    sample.tcpi_total_retrans++;
    sample.tcpi_busy_time += 100000;
    sample.tcpi_bytes_acked += 3000000;
    assert(window_allowance(&window, &sample, mb) == mb && !window.limit);
    sample.tcpi_total_retrans = 0;
    sample.tcpi_rtt = 140000;
    assert(window_allowance(&window, &sample, mb) == mb && window.limit);
    sample.tcpi_busy_time = 1;
    assert(window_allowance(&window, &sample, mb) == mb && !window.limit);
    // A 200 ms path delivering 100 MB/s needs more than 19 MiB in flight.
    sample.tcpi_min_rtt = 200000;
    sample.tcpi_rtt = 235000;
    sample.tcpi_delivery_rate = 100000000;
    sample.tcpi_notsent_bytes = 1024 * 1024;
    sample.tcpi_unacked = 12000;
    sample.tcpi_snd_mss = 1448;
    assert(window_allowance(&window, &sample, mb) == mb && window.limit >= 20000000);
    // On a much slower 200 ms route each sender can build a queue
    // before it has a full MiB in flight.
    window = (struct miftp_upload_window){0};
    sample.tcpi_delivery_rate = 3000000;
    sample.tcpi_unacked = 500;
    assert(!window_allowance(&window, &sample, mb));
    assert(window.limit >= 384 * 1024 && window.limit < mb);
    sample.tcpi_notsent_bytes = 0;
    sample.tcpi_unacked = 0;
    assert(window_allowance(&window, &sample, 65536) == 65536);
#endif
#if defined(SO_MAX_PACING_RATE) && defined(TCP_INQ)
    // Guard local, low-bandwidth, idle and uncongested routes.
    assert(upload_rate(0, 10000000, 20000, 9000, mb) == 0);
    assert(upload_rate(0, 2000000, 100000, 40000, mb) == 0);
    assert(upload_rate(0, 0, 70000, 40000, mb) == 0);
    assert(upload_rate(0, 10000000, 60000, 40000, mb) == 0);
    assert(upload_rate(0, 10000000, 60001, 40000, mb) == 11000000);
    assert(upload_rate(0, 40000000, 120000, 100000, mb) == 0);
    assert(upload_rate(0, 20000000, 230000, 200000, mb) == 0);
    assert(upload_rate(0, 40000000, 220000, 200000, mb) == 0);
    assert(upload_rate(0, 40000000, 220001, 200000, mb) == 42000000);
    assert(upload_rate(40000000, 40000000, 220000, 200000, mb) == 40000000);
    assert(upload_rate(40000000, 40000000, 240000, 200000, mb) == 39400000);
    assert(upload_rate(10000000, 10000000, 40500, 40000, mb) == 11200000);
    assert(upload_rate(10000000, 10000000, 50000, 40000, mb) > 10000000);
    assert(upload_rate(10000000, 10000000, 60000, 40000, mb) < 10000000);
    assert(upload_rate(10000000, 8000000, 300000, 40000, mb) == 9000000);
    assert(upload_rate(10000000, 3000000, 300000, 40000, mb) == 10000000);
    assert(upload_rate(10000000, 10000000, 300000, 40000, 0) == 0);
    unsigned long limit = 18000000;
    if (setsockopt(fd, SOL_SOCKET, SO_MAX_PACING_RATE, &limit, sizeof limit) == 0) {
        // A change by another owner always takes precedence, even on reset.
        cap = 20000000;
        assert(miftp_pace_upload(fd, &cap, 0) == 0);
        socklen_t size = sizeof limit;
        assert(getsockopt(fd, SOL_SOCKET, SO_MAX_PACING_RATE, &limit, &size) == 0);
        assert(limit == 18000000);
        struct tcp_info tcp = {0};
        size = sizeof tcp;
        if (getsockopt(fd, IPPROTO_TCP, TCP_INFO, &tcp, &size) == 0 &&
            size >= offsetof(struct tcp_info, tcpi_delivery_rate) + sizeof tcp.tcpi_delivery_rate) {
            cap = limit;
            assert(miftp_pace_upload(fd, &cap, 0) == 0 && cap == 0);
            size = sizeof limit;
            assert(getsockopt(fd, SOL_SOCKET, SO_MAX_PACING_RATE, &limit, &size) == 0);
            assert(limit == ULONG_MAX);
        }
    }
#endif
#endif
#if defined(__linux__) && defined(TCP_QUICKACK)
    // A fresh socket cannot race with incoming data resetting this hint.
    int quick = 0;
    if (setsockopt(fd, IPPROTO_TCP, TCP_QUICKACK, &quick, sizeof quick) == 0) {
        socklen_t length = sizeof quick;
        miftp_ack_control(fd);
        assert(getsockopt(fd, IPPROTO_TCP, TCP_QUICKACK, &quick, &length) == 0 && quick);
    }
#endif
    for (int sending = 0; sending <= 1; ++sending) {
        int option = sending ? SO_SNDTIMEO : SO_RCVTIMEO;
        assert(miftp_data_timeout(fd, sending) == 0);
        struct timeval value = {0};
        socklen_t length = sizeof value;
        assert(getsockopt(fd, SOL_SOCKET, option, &value, &length) == 0);
        assert(length == sizeof value && !value.tv_sec && value.tv_usec >= 100000 && value.tv_usec < 200000);
    }
    assert(close(fd) == 0);
}
#endif

int main(void)
{
    check_files();
#ifdef _WIN32
    check_windows_hosts();
#endif
    check_timeout();
    puts("PASS native space, exclusive rename, permissions and socket timeouts");
    return 0;
}
