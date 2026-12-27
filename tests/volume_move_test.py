#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise EXDEV on a temporary volume and the build filesystem."""

import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    build = ROOT / "build"
    build.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=build) as destination:
        dst = Path(destination)
        volume = next((d for d in (Path("/tmp"), Path("/dev/shm")) if d.is_dir()
                       and os.access(d, os.W_OK) and d.stat().st_dev != dst.stat().st_dev), None)
        if volume is None:
            raise SystemExit("This test needs a second writable filesystem.")
        with tempfile.TemporaryDirectory(dir=volume) as origin:
            src = Path(origin)
            blob = os.urandom(2_100_000)
            (src / "single").write_bytes(blob)
            (src / "unsupported").mkdir()
            (src / "unsupported/readme").write_text("keep")
            os.mkfifo(src / "unsupported/pipe")
            (src / "collision").write_text("original")
            (dst / "collision").write_text("other")
            (src / "photos/Nested").mkdir(parents=True)
            file = src / "photos/Nested/水.txt"
            file.write_bytes(blob)
            file.chmod(0o640)
            os.utime(file, (1600000000,) * 2)
            (src / "photos/.hidden").hardlink_to(file)
            (src / "photos/link").symlink_to("Nested/水.txt")
            (src / "photos/broken").symlink_to("/missing-target")
            (src / "photos/Nested").chmod(0o750)
            env = dict(os.environ, BLOOD_NO_VERDICT_CACHE="1",
                       MIFTP_MOVE_SRC=origin, MIFTP_MOVE_DST=destination)
            subprocess.run(["blood", "test", "-k", "Local moves between filesystems"],
                           cwd=ROOT, env=env, check=True, timeout=90)
            assert (dst / "single").read_bytes() == blob and not (src / "single").exists()
            assert (src / "unsupported/readme").read_text() == "keep"
            assert (src / "unsupported/pipe").is_fifo() and not (dst / "unsupported").exists()
            assert (src / "collision").read_text() == "original" and (dst / "collision").read_text() == "other"
            assert not (src / "photos").exists() and not (dst / "photos").exists()
            restored = src / "returned"
            target = restored / "Nested/水.txt"
            assert target.read_bytes() == blob and target.stat().st_mtime == 1600000000
            assert target.stat().st_mode & 0o777 == 0o640 and target.parent.stat().st_mode & 0o777 == 0o750
            assert (restored / ".hidden").stat().st_ino == target.stat().st_ino
            assert os.readlink(restored / "link") == "Nested/水.txt"
            assert os.readlink(restored / "broken") == "/missing-target"
            assert (restored / "extra").read_text() == "new"
            assert not any(d.name.startswith(".miftp-") for folder in (dst, src) for d in folder.iterdir())
            print("PASS cross-volume files, trees, times, modes, links, collisions, mutation and unsupported files")


if __name__ == "__main__":
    main()
