#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Click Retry all on a private X display with a disposable loopback FTP site."""

import hashlib
import logging
import threading
import unittest

import queue_lifecycle_test
from accessibility_test import DesktopTest
from restart_test import stop, wait_for


class RetryDesktopTest(DesktopTest):
    def setUp(self):
        self.site = queue_lifecycle_test.DesktopQueue()
        self.addCleanup(self.site.doCleanups)
        self.site.setUp()
        self.site.retry_limit = 0
        self.site.workers = 1
        self.requests = []
        self.site.on_file_command = self.record

    def record(self, cmd, path):
        self.requests.append((cmd, path.relative_to(self.site.remote).as_posix()))

    def launch(self):
        q = self.site
        q.env.update({key: self.env[key] for key in
                      ("DISPLAY", "XAUTHORITY", "SDL_VIDEO_DRIVER", "SDL_VIDEO_X11_SCALING_FACTOR",
                       "LIBGL_ALWAYS_SOFTWARE", "__EGL_VENDOR_LIBRARY_DIRS")})
        q.start()
        self.addCleanup(stop, q.child)
        self.app = q.child
        wait_for(self.app, lambda: q.logins and self.tool(
            "search", "--onlyvisible", "--pid", str(self.app.pid), "--name", "^MiFTP$"), "desktop login")
        self.window = self.tool("search", "--onlyvisible", "--pid", str(self.app.pid),
                                "--name", "^MiFTP$").splitlines()[-1]
        self.tool("windowfocus", "--sync", self.window)
        self.width, self.height = self.geometry()

    def wait_for_cancel(self, y):
        # The cancel button is a red cross, drawn only for actionable rows.
        def visible(image):
            strip = image.crop((self.width - 38, y - 6, self.width - 10, y + 6))
            return any(r > g + 55 and r > b + 45 for _, (r, g, b) in strip.getcolors(400))
        self.capture(None, until=visible)

    def click(self, x, y):
        self.tool("mousemove", "--window", self.window, str(x), str(y), "click", "1")

    def retry_all(self, name, *, replace=False):
        self.click(180, self.height - 41)  # Failed transfers
        self.requests.clear()
        self.click(455, self.height - 41)  # Retry all
        if replace:
            # An explicit retry still needs approval to replace the published file.
            x, y = self.width // 2 + 130, self.height // 2 + 124
            self.capture(None, until=lambda im: im.getpixel((x, y))[1] > 200)
            self.assertFalse(any(cmd in ("STOR", "RNTO") for cmd, _ in self.requests))
            self.click(x, y)
        wait_for(self.app, lambda: self.site.saved().get(name, {}).get("outcome") == 1,
                 "completion of the retried file")
        stop(self.app)

    def test_outage_retry_preserves_a_paused_partial_across_restart(self):
        q = self.site
        q.put(q.remote / "held", b"source")
        row = q.item("held", size=6, started=True, stage_id="123-456", paused=True,
                     outcome=4, reason="FTP service unavailable after repeated 421 replies")
        key = f"123-456/false\0{row['local']}\0{row['remote']}"
        stage = q.local / (".miftp-" + hashlib.sha256(key.encode()).hexdigest()[:32] + ".part")
        q.put(stage, b"sou")
        q.save(row)
        self.start(1280, 960, 1)
        self.click(180, self.height - 41)  # Failed transfers
        self.click(455, self.height - 41)  # Retry all
        wait_for(self.app, lambda: q.saved()["held"]["outcome"] == 0, "paused retry")
        self.assertTrue(q.saved()["held"]["paused"])
        self.assertFalse(q.reads)
        self.assertEqual(q.saved()["held"]["stage_id"], "123-456")
        stop(self.app)
        self.launch()
        self.wait_for_cancel(self.height - 143)
        self.assertFalse(q.reads)
        self.click(self.width - 58, self.height - 143)  # Resume
        wait_for(self.app, lambda: q.saved()["held"]["outcome"] == 1, "resume")
        self.assertEqual((q.local / "held").read_bytes(), b"source")
        self.assertFalse(stage.exists())

    def test_retry_after_leaf_denial_rechecks_late_arrival_on_restart(self):
        q = self.site
        q.workers = 8
        q.retry_limit = 2
        source = q.local / "export/sub"
        source.mkdir(parents=True)
        q.put(source / "report", b"source")
        target = q.remote / "export/sub/report"
        q.before_list = lambda path: "550 Directory listing denied." if path == target.parent else None
        q.save(q.item("export", upload=True, policy="overwrite", verify=False))
        self.start(1280, 960, 1)
        wait_for(self.app, lambda: q.saved()["export"]["outcome"] == 4, "denied leaf")
        stop(self.app)
        self.assertFalse(target.exists())
        self.assertFalse(q.saved()["export"]["incomplete_scan"])

        q.before_list = None
        q.put(target, b"late arrival")
        q.logins = 0
        self.requests.clear()
        self.launch()
        self.capture(None)
        self.click(180, self.height - 41)  # Failed transfers
        self.click(455, self.height - 41)  # Retry all
        x, y = self.width // 2 + 130, self.height // 2 + 124
        self.capture(None, until=lambda im: im.getpixel((x, y))[1] > 200)
        self.click(self.width // 2 - 20, y)  # Skip existing
        wait_for(self.app, lambda: not q.saved(), "skip the newly occupied name")
        stop(self.app)
        self.assertFalse(any(cmd in ("STOR", "RNTO") for cmd, _ in self.requests), self.requests)
        self.assertEqual(target.read_bytes(), b"late arrival")

    def test_recovery_waits_for_retry_after_publication(self):
        q = self.site
        mismatch = "Published file differs from the source. Check it before retrying."
        unverified = "Published file could not be verified. Check it before retrying."
        (q.local / "tree").mkdir()
        (q.remote / "tree").mkdir()
        children = []
        for name, warning in [("wrong", mismatch), ("cancelled", unverified), ("pending", "")]:
            q.put(q.local / "tree" / name, b"source")
            if warning:
                q.put(q.remote / "tree" / name, b"edited", 1_500_000_000)
            children.append(dict(name=name, outcome=4 if warning else 0, error=warning,
                                 cancelled=name == "cancelled", size=6, modified=1_600_000_000_000_000_000))
        q.save(q.item("tree", upload=True, scanned=True, started=True, size=18, children=children,
                      policy="overwrite"))
        self.start(1280, 960, 1)
        wait_for(self.app, lambda: q.saved()["tree"]["outcome"] == 4, "sibling recovery")
        files = q.saved()["tree"]["children"]
        self.assertEqual([(f["outcome"], f["error"]) for f in files], [(4, mismatch), (4, unverified), (1, "")])
        self.assertTrue(files[1]["cancelled"])
        self.assertEqual([p for cmd, p in self.requests if cmd == "RNTO"], ["tree/pending"])
        self.assertEqual((q.remote / "tree/pending").read_bytes(), b"source")
        self.assertEqual((q.remote / "tree/wrong").read_bytes(), b"edited")
        self.retry_all("tree/wrong", replace=True)
        self.assertEqual([p for cmd, p in self.requests if cmd == "RNTO"], ["tree/wrong"])
        self.assertEqual((q.remote / "tree/cancelled").read_bytes(), b"edited")

    def test_cancel_during_folder_download(self):
        q = self.site
        (q.remote / "tree").mkdir()
        for name in ("a", "b", "c"):
            q.put(q.remote / "tree" / name, name.encode())
        q.save(q.item("tree", verify=False))
        first, release = threading.Event(), threading.Event()

        def fail_first(cmd, path):
            self.record(cmd, path)
            if cmd == "RETR" and not first.is_set():
                first.set()
                release.wait(10)
                return "550 Refused for the first attempt."

        q.on_file_command = fail_first
        self.start(1280, 960, 1)
        try:
            wait_for(self.app, first.is_set, "first transfer")
            self.wait_for_cancel(self.height - 143)
            self.click(10, self.height - 143)  # Expand the running folder.
            self.wait_for_cancel(self.height - 92)
            self.click(self.width - 30, self.height - 92)  # Cancel its second child.
        finally:
            release.set()
        wait_for(self.app, lambda: q.saved()["tree"]["outcome"] == 4, "failed folder")
        row = q.saved()["tree"]
        self.assertFalse(row["incomplete_scan"])
        failed, cancelled, done = row["children"]
        self.assertEqual([(f["outcome"], f["cancelled"]) for f in row["children"]],
                         [(4, False), (4, True), (1, False)])
        self.assertEqual([path for cmd, path in self.requests if cmd == "RETR"],
                         ["tree/" + f["name"] for f in (failed, done)])
        target = "tree/" + failed["name"]
        self.retry_all(target)
        self.assertEqual([path for cmd, path in self.requests if cmd == "RETR"], [target])
        self.assertFalse(any(path == "tree/" + f["name"] for cmd, path in self.requests
                             for f in (cancelled, done)), self.requests)
        self.assertEqual(set(q.saved()), {target})
        self.assertEqual({p.name: p.read_bytes() for p in (q.local / "tree").iterdir()},
                         {f["name"]: f["name"].encode() for f in (done, failed)})

    def check_archived(self, upload):
        q = self.site
        src, dst = (q.local, q.remote) if upload else (q.remote, q.local)

        def history(folder, mixed):
            (src / folder).mkdir()
            (dst / folder).mkdir()
            files = []

            def child(name, outcome, **flags):
                q.put(src / folder / name, b"source")
                files.append(dict(name=name, outcome=outcome, size=6,
                                  modified=1_600_000_000_000_000_000, **flags))

            child("cancelled", 4, cancelled=True)
            child("pending-cancel", 0, cancelled=True)
            child("success", 1, transferred=6)
            child("skipped", 2, transferred=6)
            if mixed:
                child("held", 0, paused=True)
                child("failed", 4)
            return q.item(folder, started=True, upload=upload, outcome=4, size=len(files) * 6,
                          children=files, verify=False, policy="overwrite")

        q.save(history("tree", True), history("other", False))
        self.start(1280, 960, 1)
        self.retry_all("tree/failed")
        rows = q.saved()
        self.assertEqual(set(rows), {"tree/failed", "tree/held", "other"}, self.requests)
        self.assertEqual(rows["other"]["outcome"], 4)
        self.assertTrue(rows["tree/held"]["paused"])
        self.assertEqual(rows["tree/held"]["outcome"], 0)
        self.assertFalse(any(p.startswith("other") or p.split("/")[-1] in
                             ("held", "success", "skipped", "cancelled", "pending-cancel")
                             for cmd, p in self.requests), self.requests)
        self.assertEqual(sum(cmd == ("STOR" if upload else "RETR") for cmd, _ in self.requests), 1)
        self.assertEqual([p for cmd, p in self.requests if cmd == ("RNTO" if upload else "RETR")],
                         ["tree/failed"])
        self.assertEqual({p.relative_to(dst).as_posix(): p.read_bytes()
                          for p in dst.rglob("*") if p.is_file()}, {"tree/failed": b"source"})

    def test_archived_download(self):
        self.check_archived(False)

    def test_archived_upload(self):
        self.check_archived(True)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    unittest.main()
