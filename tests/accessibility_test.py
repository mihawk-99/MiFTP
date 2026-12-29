#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Check actual window geometry, modal focus and keyboard actions on private X displays."""

from pathlib import Path
import os
import secrets
import shutil
import subprocess
import tempfile
import time
import unittest

from PIL import ImageChops, ImageGrab

ROOT = Path(__file__).resolve().parents[1]
BINARY = Path(os.environ.get("MIFTP_BIN", ROOT / "miftp")).resolve()
OUTPUT = os.environ.get("MIFTP_SCREENSHOTS")


class DesktopTest(unittest.TestCase):
    def tool(self, *args):
        result = subprocess.run(["xdotool", *args], env=self.env, text=True, timeout=5,
                                capture_output=True)
        if result.returncode and args[0] != "search":
            self.fail(result.stderr)
        return result.stdout.strip()

    def stop(self, child):
        child.terminate()
        try:
            child.wait(5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()

    def start(self, width, height, scale):
        tmp = tempfile.TemporaryDirectory(prefix="miftp-access-")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        auth = self.home / ".Xauthority"
        auth.touch(mode=0o600)
        display = f":{1000 + secrets.randbelow(30000)}"
        self.env = {k: os.environ[k] for k in ("PATH", "LD_LIBRARY_PATH") if k in os.environ}
        self.env.update(HOME=tmp.name, XDG_RUNTIME_DIR=tmp.name, XDG_CONFIG_HOME=tmp.name + "/cfg",
                        XDG_DATA_HOME=tmp.name + "/data", XDG_CACHE_HOME=tmp.name + "/cache",
                        DISPLAY=display, XAUTHORITY=str(auth), DBUS_SESSION_BUS_ADDRESS="disabled:",
                        LC_ALL="C.UTF-8", SDL_VIDEO_DRIVER="x11", SDL_RENDER_DRIVER="software",
                        SDL_VIDEO_X11_SCALING_FACTOR=str(scale), MIFTP_REDUCED_MOTION="1")
        # Xvfb has no GPU. Avoid probing a host EGL driver during SDL startup.
        self.env.update(LIBGL_ALWAYS_SOFTWARE="1", __EGL_VENDOR_LIBRARY_DIRS=tmp.name)
        subprocess.run(["xauth", "-f", auth, "add", display, ".", secrets.token_hex(16)],
                       env=self.env, check=True)
        # Keep this private display available during immediate app restarts.
        # A server reset between the last X client and SDL can reject a login.
        server = subprocess.Popen(["Xvfb", display, "-noreset", "-auth", auth, "-nolisten", "tcp",
                                   "-extension", "GLX", "-screen", "0", f"{width}x{height}x24"], env=self.env)
        self.addCleanup(self.stop, server)
        for _ in range(60):
            time.sleep(.05)
            self.assertIsNone(server.poll())
            if self.tool("search", "--name", "^$"):
                break
        return self.launch()

    def launch(self):
        self.app = subprocess.Popen([BINARY, "gui"], cwd=ROOT, env=self.env)
        self.addCleanup(self.stop, self.app)
        # SDL can replace its initial X window during renderer setup. Wait
        # for the same visible MiFTP window on consecutive polls before focus.
        previous = None
        for _ in range(100):
            time.sleep(.05)
            self.assertIsNone(self.app.poll())
            windows = self.tool("search", "--onlyvisible", "--pid", str(self.app.pid),
                                "--name", "^MiFTP$").splitlines()
            current = windows[-1] if windows else None
            if current and current == previous:
                self.window = current
                break
            previous = current
        else:
            self.fail("No stable MiFTP window on the isolated display")
        self.tool("windowfocus", "--sync", self.window)
        w, h = self.geometry()
        # The mapped window can still be loading its initial directory. Its
        # tree selection only appears once keyboard commands are accepted.
        def ready(image):
            column = image.crop((1, h // 5, 2, h * 2 // 3))
            return any(n >= 8 and rgb in ((25, 60, 121), (214, 229, 243))
                       for n, rgb in column.getcolors(h))
        self.capture(None, until=ready)
        return w, h

    def geometry(self):
        geometry = self.tool("getwindowgeometry", "--shell", self.window)
        g = dict(line.split("=", 1) for line in geometry.splitlines())
        x, y, w, h = [int(g[key]) for key in ("X", "Y", "WIDTH", "HEIGHT")]
        self.bounds = (x, y, x + w, y + h)
        return w, h

    def capture(self, name, *, until=None):
        if until is None:
            time.sleep(.2)
        previous = os.environ.get("XAUTHORITY")
        try:
            os.environ["XAUTHORITY"] = self.env["XAUTHORITY"]
            deadline = time.monotonic() + 5
            while True:
                self.assertIsNone(self.app.poll(), "MiFTP exited before drawing the requested frame")
                image = ImageGrab.grab(bbox=self.bounds, xdisplay=self.env["DISPLAY"]).convert("RGB")
                if until is None or until(image):
                    break
                if time.monotonic() >= deadline:
                    self.fail(f"Timed out waiting for {name or 'the initial folder listing'}")
                time.sleep(.05)
        finally:
            if previous is None:
                del os.environ["XAUTHORITY"]
            else:
                os.environ["XAUTHORITY"] = previous
        if OUTPUT and name:
            Path(OUTPUT).mkdir(parents=True, exist_ok=True)
            image.save(Path(OUTPUT) / f"{name}.png")
        return image


class AccessibilityTest(DesktopTest):
    @unittest.skipUnless(shutil.which("xprop"), "requires xprop to inspect X11 window icons")
    def test_taskbar_and_title_icons(self):
        self.start(1280, 800, 1)
        # A desktop entry alone cannot supply the icon to unregistered
        # builds or to panels reading the window's own _NET_WM_ICON.
        props = subprocess.check_output([
            "xprop", "-id", self.window, "-len", "1048576", "-notype",
            "-f", "_NET_WM_ICON", "32c", "WM_CLASS", "_NET_WM_ICON",
        ], env=self.env, text=True, timeout=5)
        self.assertIn('"io.github.mihawk99.MiFTP"', props)
        pixels = list(map(int, props.split("_NET_WM_ICON = ", 1)[1].split(",")))
        white = {}
        start = 0
        while start < len(pixels):
            w, h = pixels[start:start + 2]
            self.assertEqual(w, h)
            image = pixels[start + 2:start + 2 + w*h]
            self.assertEqual(len(image), w*h)
            white[w] = sum(p >> 24 >= 128 and min(p >> n & 255 for n in (0, 8, 16)) > 225
                           for p in image)
            start += 2 + w*h
        self.assertEqual(white.get(24), 0, white)
        for size in (32, 48, 128):
            self.assertGreater(white.get(size, 0), size*size//50, white)

    def test_toolbar_hint(self):
        # Animations are disabled in start(). A stationary pointer still
        # needs to wake the window, and Escape must dismiss the hint.
        self.start(1440, 900, 1)
        strip = (200, 70, 456, 96)
        clean = self.capture(None).crop(strip)
        self.tool("mousemove", "--window", self.window, "212", "46")

        def visible(image):
            changed = ImageChops.difference(image.crop(strip), clean).getbbox()
            return changed and changed[2] - changed[0] > 160 and changed[3] - changed[1] > 15

        self.capture("refresh-hint", until=visible)
        self.tool("key", "Escape")
        self.capture("dismissed-hint", until=lambda image: not visible(image))

    def check_compact_dividers(self, width, height, scale):
        w, h = self.start(width, height, scale)
        self.tool("key", "Escape")

        def bars(image):
            # The log, trees and queue each have a full-width grab bar.
            runs = []
            for y in range(h):
                if sum(image.getpixel((w * i // 12, y)) == (18, 47, 98) for i in range(1, 12)) < 9:
                    continue
                if not runs or runs[-1][-1] != y - 1:
                    runs.append([])
                runs[-1].append(y)
            return [r[len(r) // 2] for r in runs if len(r) >= 3]

        def drag(y, distance):
            x = str(w // 3)
            self.tool("mousemove", "--window", self.window, x, str(y),
                      "mousedown", "1", "sleep", ".08",
                      "mousemove", "--window", self.window, x, str(y + distance),
                      "sleep", ".08", "mouseup", "1")
            self.tool("mousemove", "--window", self.window, "8", str(h-8))

        def within(actual, expected):
            return len(actual) == len(expected) and all(abs(a-b) <= 3 for a, b in zip(actual, expected))

        initial = bars(self.capture(None))
        self.assertEqual(len(initial), 3)
        unit = h / 636
        self.assertLess(initial[0], 175 * unit)
        self.assertGreater(initial[2], 478 * unit)
        drag(initial[0], round(22 * unit))
        after = bars(self.capture(None))
        self.assertEqual(len(after), 3)
        self.assertAlmostEqual(after[0] - initial[0], 22 * unit, delta=6 * unit)
        drag(after[2], -round(13 * unit))
        final = bars(self.capture(f"compact-dividers-{width}"))
        self.assertEqual(len(final), 3)
        self.assertAlmostEqual(final[2] - after[2], -13 * unit, delta=6 * unit)
        self.tool("key", "ctrl+q")
        self.app.wait(timeout=10)
        self.assertEqual(self.launch(), (w, h))
        self.capture(None, until=lambda image: within(bars(image), final))

    def test_short_display_drag_and_restore(self):
        self.check_compact_dividers(1024, 640, 1)

    def test_scaled_display_drag_and_restore(self):
        self.check_compact_dividers(1536, 960, 1.5)

    def test_equal_pane_widths(self):
        w, h = self.start(1440, 900, 1)

        def divider(image, x):
            column = image.crop((x, h // 3, x + 1, 2 * h // 3))
            return sum(n for n, rgb in column.getcolors(h) if rgb == (18, 47, 98)) >= h // 5

        def centered(image):
            return divider(image, w // 2) and not divider(image, 464)

        self.tool("mousemove", "--window", self.window, "464", str(h // 2))
        self.assertFalse(centered(self.capture(None)))
        self.tool("click", "--repeat", "2", "--delay", "75", "1")
        self.capture("equal-panes", until=centered)
        self.tool("key", "ctrl+q")
        self.app.wait(timeout=10)
        self.assertEqual(self.launch(), (w, h))
        self.capture("restored-panes", until=centered)

    def test_small_display(self):
        w, h = self.start(1024, 640, 1)
        self.assertLessEqual(w, 1024)
        self.assertLessEqual(h, 640)
        self.check_manager("small-manager", w, h, min(w/960, h/636))

    def test_large_display(self):
        w, h = self.start(2560, 1440, 1.5)
        self.assertGreaterEqual(w, 1980)
        self.assertGreaterEqual(h, 1180)
        self.check_manager("large-manager", w, h, 1.5)

    def test_resize_open_dialog(self):
        w, h = self.start(2560, 1440, 1.5)
        scale = 1.5
        for width, height in [(920, 560), (1800, 1200)]:
            with self.subTest(width=width, height=height):
                self.tool("key", "ctrl+s")
                self.manager_frame(None, w, h, scale)
                self.tool("windowsize", "--sync", self.window, str(width), str(height))
                w, h = self.geometry()
                self.assertEqual((w, h), (width, height))
                scale = min(1.5, w / 960, h / 636)
                self.check_manager(f"resized-{w}", w, h, scale, opened=True)

    def manager_frame(self, name, width, height, scale):
        # Both visible edges of the Site Manager must follow the same scale
        # as its hit targets. Click Cancel at the physical pixel coordinate.
        left = (width - 876 * scale) / 2
        top = (height - 565 * scale) / 2
        self.assertGreater(min(left, top), 2)
        color = (12, 33, 81)
        point = (round(left + 10 * scale), round(top + 10 * scale))
        opposite = (width - point[0], height - point[1])
        self.capture(name, until=lambda im: im.getpixel(point) == im.getpixel(opposite) == color)
        return left, top, point, color

    def check_manager(self, name, width, height, scale, *, opened=False):
        if not opened:
            self.tool("key", "ctrl+s")
        left, top, point, color = self.manager_frame(name, width, height, scale)
        x, y = round(left + 584 * scale), round(top + 530 * scale)
        self.tool("mousemove", "--window", self.window, str(x), str(y), "click", "1")
        self.capture(f"closed-{width}", until=lambda im: im.getpixel(point) != color)

    def test_name_dialog_buttons(self):
        self.start(1600, 1000, 1)
        self.tool("key", "Escape", "Left", "ctrl+shift+n")
        self.tool("type", "cancelled")
        text = self.capture("name-text")
        self.tool("key", "Tab")
        cancel = self.capture("name-cancel")
        self.tool("key", "Return")
        time.sleep(.3)
        self.assertFalse((self.home / "cancelled").exists(), "Enter ignored the focused Cancel button")
        diff = ImageChops.difference(text, cancel).getbbox()
        self.assertIsNotNone(diff, "Keyboard focus must be visible")
        self.assertGreater(diff[3], text.height // 2 + 80, "Missing button focus indicator")
        self.tool("key", "ctrl+shift+n")
        self.tool("type", "created")
        self.tool("key", "shift+Tab")
        self.capture("name-create")
        self.tool("key", "space")
        for _ in range(60):
            if (self.home / "created").is_dir():
                break
            time.sleep(.05)
        self.assertTrue((self.home / "created").is_dir())


if __name__ == "__main__":
    unittest.main(verbosity=2)
