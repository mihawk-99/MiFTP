// SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
// SPDX-License-Identifier: GPL-3.0-only

// Exercise the exact same gesture as the X11 test inside a disposable KWin.
#include <KWayland/Client/fakeinput.h>
#include <KWayland/Client/registry.h>
#include <QCoreApplication>
#include <QPointF>
#include <linux/input-event-codes.h>
#include <unistd.h>
#include <wayland-client.h>

int main(int argc, char **argv)
{
    QCoreApplication app(argc, argv);
    QByteArray root = qgetenv("MIFTP_ISOLATED_DISPLAY");
    if (!root.startsWith("/tmp/miftp-display-") || qgetenv("XDG_RUNTIME_DIR") != root + "/runtime" ||
        qgetenv("HOME") != root + "/home" || qgetenv("WAYLAND_DISPLAY") != "wayland-miftp-test" ||
        qEnvironmentVariableIsSet("WAYLAND_SOCKET")) return 1;
    auto *display = wl_display_connect("wayland-miftp-test");
    if (!display) return 2;
    using namespace KWayland::Client;
    Registry registry;
    FakeInput *input = nullptr;
    QObject::connect(&registry, &Registry::fakeInputAnnounced, [&](quint32 name, quint32 version) {
        input = registry.createFakeInput(name, version, &registry);
    });
    registry.create(display);
    registry.setup();
    auto wait = [&](int ms) {
        if (wl_display_roundtrip(display) < 0) std::exit(3);
        usleep(ms * 1000);
    };
    wait(10);
    if (!input) return 4;
    input->authenticate("MiFTP", "Isolated desktop test");
    wait(100);
    input->requestPointerMoveAbsolute({583, 416});
    wait(120);
    input->requestPointerButtonClick(Qt::LeftButton);
    wait(120);
    input->requestKeyboardKeyPress(KEY_LEFTSHIFT);
    input->requestPointerMoveAbsolute({583, 442});
    wait(80);
    input->requestPointerButtonClick(Qt::LeftButton);
    input->requestKeyboardKeyRelease(KEY_LEFTSHIFT);
    wait(100);
    input->requestPointerMoveAbsolute({583, 416});
    wait(80);
    input->requestPointerButtonPress(Qt::LeftButton);
    const bool copy = argc == 2 && QByteArray(argv[1]) == "copy";
    if (copy) input->requestKeyboardKeyPress(KEY_LEFTCTRL);
    for (int x : {600, 1000, 1340, 1390, 1550, 1800, 1970}) {
        input->requestPointerMoveAbsolute({double(x), 416});
        wait(80);
    }
    wait(400);
    input->requestPointerButtonRelease(Qt::LeftButton);
    wait(250);
    if (copy) input->requestKeyboardKeyRelease(KEY_LEFTCTRL);
    wait(100);
    return 0;
}
