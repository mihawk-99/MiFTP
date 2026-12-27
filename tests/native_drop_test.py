#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Drag between MiFTP and Dolphin in a private desktop and verify the loopback transfer."""

from contextlib import contextmanager, ExitStack
import json
import logging
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

from network_test import BINARY, ftp, config_logging


@contextmanager
def background(*args):
    proc = subprocess.Popen(args)
    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def run(*args, check=True):
    return subprocess.run(args, timeout=10, check=check, text=True, stdout=subprocess.PIPE).stdout.strip()


def wait_for(test, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = test()
        if value:
            return value
        time.sleep(.08)
    raise AssertionError(f"Timed out waiting for {test!r}")


def mouse(*args):
    run("xdotool", *map(str, args))


def window(name):
    # SDL may recreate the first mapped X window while setting up rendering.
    previous = None

    def stable():
        nonlocal previous
        ids = run("xdotool", "search", "--onlyvisible", "--name", name, check=False).splitlines()
        current = ids[-1] if ids else None
        if current and current == previous:
            return current
        previous = current

    return wait_for(stable)


def screenshot(label):
    if "--screenshots" in sys.argv and "--wayland" not in sys.argv:
        run("magick", "import", "-window", "root", BINARY.parent / f"build/drop-x-{label}.png", check=False)


def nested_wayland(stack, root):
    socket = "wayland-miftp-test"
    compositor = stack.enter_context(background("kwin_wayland", "--virtual",
                                               "--width", "2304", "--height", "960", "--socket", socket,
                                               "--no-global-shortcuts", "--no-kactivities", "--no-lockscreen"))
    wait_for(lambda: (root / "runtime" / socket).exists() or compositor.poll() is not None)
    assert compositor.poll() is None
    wait_for(lambda: compositor.poll() is not None or "org.kde.KWin" in run("qdbus6"))
    assert compositor.poll() is None, compositor.poll()
    script = root / "positions.js"
    script.write_text("""
        workspace.windowAdded.connect(function(w) {
            var title = w.caption;
            var app = w.resourceClass;
            if (app.toLowerCase().indexOf("dolphin") >= 0 || title.indexOf("Incoming") >= 0) {
                w.noBorder = true;
                w.frameGeometry = {x: 1365, y: 0, width: 910, height: 850};
            } else if (title.indexOf("MiFTP") >= 0 || app.toLowerCase().indexOf("miftp") >= 0) {
                w.noBorder = true;
                w.frameGeometry = {x: 0, y: 0, width: 1360, height: 810};
            }
        });
    """)
    idx = run("qdbus6", "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.loadScript", script, "miftp-test")
    assert idx.isdigit(), idx
    run("qdbus6", "org.kde.KWin", f"/Scripting/Script{idx}", "org.kde.kwin.Script.run")
    os.environ.update(WAYLAND_DISPLAY=socket, XDG_SESSION_TYPE="wayland",
                      QT_QPA_PLATFORM="wayland", SDL_VIDEO_DRIVER="wayland")


def test():
    config_logging(level=logging.ERROR)
    root = Path(os.environ["MIFTP_ISOLATED_DISPLAY"])
    if "--wayland" not in sys.argv:
        assert os.environ["DISPLAY"] == (root / "display").read_text()
    home = Path.home()
    assert home == root / "home"
    server = root / "server"
    dolphin = home / "Incoming"
    server.mkdir()
    dolphin.mkdir()
    upload = "--upload" in sys.argv
    if upload:
        (server / "Incoming").mkdir()
    source, dest = (dolphin, server / "Incoming") if upload else (server, dolphin)
    nested = "--folders" in sys.argv
    portable = "--portable" in sys.argv
    files = ["A file #1.txt", "B Étoile 水 %.bin"]
    if nested:
        files = ["A directory/nested/" + files[0], "B directory/" + files[1]]
        (source / "A directory/empty").mkdir(parents=True)
    for name in files:
        (source / name).parent.mkdir(exist_ok=True, parents=True)
        (source / name).write_bytes(os.urandom(512000))
    quick = home / ".config/miftp/quickconnect.json"
    queue = home / ".config/miftp/queue.json"
    with ExitStack() as stack:
        delay = .7 if "--slow" in sys.argv else 0
        port, events = stack.enter_context(ftp(server, "127.0.0.1", delay_download=delay))
        wayland = "--wayland" in sys.argv
        if wayland:
            nested_wayland(stack, root)
        stack.enter_context(background("dolphin", "--new-window", dolphin))
        time.sleep(1.1)
        screenshot("initial")
        if not wayland:
            manager = window("Incoming|Dolphin")
            mouse("windowmove", manager, 1365, 0, "windowsize", manager, 910, 850)
        if not portable:
            os.environ["XDG_CURRENT_DESKTOP"] = "KDE"
        client = stack.enter_context(background(BINARY, "-H", "127.0.0.1", "-P", str(port),
                                               "-u", "client", "-p", "loopback-test", "gui", "/"))
        if not wayland:
            w = window("^MiFTP$")
            mouse("windowmove", w, 0, 0, "windowsize", w, 1360, 810, "windowfocus", w)
        wait_for(quick.exists)
        time.sleep(.7)

        def drag():
            if upload:
                # Cancel over MiFTP first. Then drop onto the first remote
                # folder, so a misplaced drop into the parent fails the test.
                mouse("windowfocus", manager, "key", "ctrl+a")
                mouse("mousemove", 1580, 95, "mousedown", 1, "mousemove", 1510, 95, "sleep", .25,
                      "mousemove", 1250, 500, "sleep", .33, "key", "Escape", "mouseup", 1)
                time.sleep(.4)
                assert "STOR" not in events and list(server.iterdir()) == [dest], events
                mouse("key", "ctrl+a", "mousemove", 1580, 95, "mousedown", 1)
                for x, y in [(1510, 95), (1400, 165), (1300, 235), (1080, 330),
                             (900, 385), (810, 415), (770, 416)]:
                    mouse("mousemove", x, y)
                    time.sleep(.1)
                screenshot("motion")
                mouse("mouseup", 1)
            elif wayland:
                run(root / "kwin-drag", "copy" if portable else "drop")
            else:
                # A cancelled drag into unused desktop space must not start a job.
                before = events.count("RETR")
                mouse("mousemove", 583, 416, "mousedown", 1, "mousemove", 610, 416,
                      "mousemove", 640, 914, "sleep", .25, "key", "Escape", "mouseup", 1)
                time.sleep(.55)
                assert events.count("RETR") == before, events
                mouse("mousemove", 583, 416, "click", 1, "keydown", "Shift_L",
                      "mousemove", 583, 442, "click", 1, "keyup", "Shift_L")
                screenshot("selection")
                mouse("mousemove", 583, 416, "mousedown", 1)
                if portable:
                    mouse("keydown", "Control_L")
                for x in [600, 1000, 1340, 1390, 1550, 1800, 1970]:
                    mouse("mousemove", x, 416)
                    time.sleep(.08)
                time.sleep(.4)
                screenshot("motion")
                mouse("mouseup", 1)
                # The Dolphin choice menu checks Ctrl when the desktop
                # receives the file list, even after button release.
                time.sleep(1.7 if delay and portable else .25)
                if portable:
                    mouse("keyup", "Control_L")

        def complete():
            if not queue.exists():
                return False
            rows = json.loads(queue.read_text())["rows"]
            return rows if len(rows) == 2 and all(r["outcome"] == 1 for r in rows) else False

        try:
            drag()
            rows = wait_for(complete)
            if portable and delay:
                # The initial drop can time out before the receiving app has the list.
                # A second drag must reuse the verified private download.
                time.sleep(.85)
                if not any(dest.iterdir()):
                    drag()
            wait_for(lambda: all((dest / f).is_file() and (dest / f).stat().st_size == 512000 for f in files))
            for f in files:
                assert (source / f).read_bytes() == (dest / f).read_bytes()
            if nested:
                wait_for(lambda: (dest / "A directory/empty").is_dir())
            if not portable:
                assert {Path(r["local"]) for r in rows} == set(dolphin.iterdir())
                assert not (home / ".cache/miftp/drops").exists()
            else:
                assert all(Path(r["local"]).is_relative_to(home / ".cache/miftp/drops") for r in rows)
            if upload:
                assert events.count("STOR") == 2 and list(server.iterdir()) == [dest], events
                assert {r["remote"] for r in rows} == {"/Incoming/" + f.name for f in dolphin.iterdir()}
            else:
                assert events.count("RETR") == 2, events
            assert client.poll() is None
            print("PASS", "Wayland" if wayland else "X11", "folder" if nested else "file",
                  "drag from Dolphin, exactly two uploads" if upload else "drag into Dolphin, exactly two downloads",
                  "Unicode, spaces, # and %")
        finally:
            screenshot("end")
            print("Server commands", events)
            if queue.exists():
                print("Transfer results", [(r["remote"], r["local"], r["outcome"]) for r in json.loads(queue.read_text())["rows"]])


def isolated():
    # Never inject events into the user's desktop or send files there.
    if "--upload" in sys.argv and {"--wayland", "--portable", "--slow"}.intersection(sys.argv):
        raise SystemExit("Use --upload alone or with --folders on X11")
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="miftp-display-") as tmp:
        root = Path(tmp)
        home = root / "home"
        home.mkdir()
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
        env = {k: os.environ[k] for k in ("PATH", "LD_LIBRARY_PATH", "LANG", "USER") if k in os.environ}
        env.update(HOME=str(home), XDG_RUNTIME_DIR=str(runtime), MIFTP_ISOLATED_DISPLAY=str(root),
                   MIFTP_BIN=str(BINARY),
                   SDL_RENDER_DRIVER="software", MIFTP_REDUCED_MOTION="1", LC_ALL="C.UTF-8", NO_AT_BRIDGE="1")
        command = ["dbus-run-session", "--", sys.executable, __file__, "--inside", *sys.argv[1:]]
        if "--wayland" in sys.argv:
            flags = run("pkg-config", "--cflags", "--libs", "KWaylandClient", "wayland-client", "Qt6Core")
            subprocess.run(["c++", "-std=c++20", Path(__file__).with_name("kwin_drag.cpp"),
                            "-o", root / "kwin-drag", *flags.split()], check=True, timeout=60)
            env.update(KWIN_DISABLE_VULKAN="1", XDG_SESSION_TYPE="wayland")
            subprocess.run(command, check=True, timeout=60, env=env)
            return
        display = f":{1000 + secrets.randbelow(30000)}"
        (root / "display").write_text(display)
        auth = root / "xauth"
        auth.touch(mode=0o600)
        env.update(XDG_SESSION_TYPE="x11", XAUTHORITY=str(auth), DISPLAY=display,
                   QT_QPA_PLATFORM="xcb", SDL_VIDEO_DRIVER="x11")
        subprocess.run(["xauth", "-f", auth, "add", display, ".", secrets.token_hex(16)], env=env, check=True)
        # Both clients use a software display. Avoid loading the host GPU driver
        # into Xvfb when its devices are absent from the test namespace.
        with subprocess.Popen(["Xvfb", display, "-auth", auth, "-nolisten", "tcp",
                               "-extension", "GLX", "-screen", "0", "2304x960x24"],
                              env=env) as xvfb:
            try:
                time.sleep(.5)
                assert xvfb.poll() is None
                subprocess.run(command, check=True, timeout=60, env=env)
            finally:
                xvfb.terminate()


if __name__ == "__main__":
    test() if "--inside" in sys.argv else isolated()
