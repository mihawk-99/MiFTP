#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""End-to-end integration test suite for MiFTP (Blood) against tuned ftpsrv-posix."""

import hashlib
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MIFTP_BIN = Path(__file__).resolve().parent.parent / "miftp"
FTPSRV_BIN = Path(
    os.environ.get(
        "FTPSRV_BIN",
        shutil.which("ftpsrv-posix.elf") or str(Path.cwd() / "ftpsrv-posix.elf"),
    )
)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_port(port: int, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"Server did not open port {port} in {timeout}s")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def run_miftp(port: int, *args: str) -> subprocess.CompletedProcess:
    cmd = [str(MIFTP_BIN), "-H", "127.0.0.1", "-P", str(port), "-q", *args]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise AssertionError(
            f"miftp failed ({res.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        )
    return res


def verify_bandwidth(port: int, root: Path) -> None:
    src = root / "limited"
    remote = root / "limited-up"
    dst = root / "limited-down"
    for path in (src, remote, dst):
        path.mkdir()
    for i in range(4):
        (src / str(i)).write_bytes(bytes([i]) * 65536)
    for direction, source, dest in (("upload", src, remote), ("download", remote / "limited", dst)):
        start = time.monotonic()
        run_miftp(port, "-j", "4", f"--{direction}-limit", "256", direction, str(source), str(dest))
        elapsed = time.monotonic() - start
        assert 0.95 < elapsed < 6, (direction, elapsed)
        for path in src.iterdir():
            assert path.read_bytes() == (dest / "limited" / path.name).read_bytes()
        print(f"PASS shared {direction} cap across 4 workers in {elapsed:.2f}s")


def verify_newer(port, root):
    source = root / "mtime-source/file"
    target = root / "mtime-target/file"
    for path in (source, target):
        path.parent.mkdir()
    for direction in ("upload", "download"):
        source.write_bytes(b"source")
        target.write_bytes(b"target")
        os.utime(source, (1600000000,) * 2)
        os.utime(target, (1700000000,) * 2)
        result = run_miftp(port, "--newer", direction, str(source), str(target.parent))
        assert "skipped=1" in result.stdout and target.read_bytes() == b"target"
        os.utime(source, (1800000000,) * 2)
        run_miftp(port, "--newer", direction, str(source), str(target.parent))
        assert target.read_bytes() == b"source"
        assert int(target.stat().st_mtime) == 1800000000
    print("PASS overwrite-if-newer compares timestamps in both directions")


def verify_resume(port: int, root: Path) -> None:
    source = root / "resume-source" / "payload.bin"
    target = root / "resume-target" / source.name
    source.parent.mkdir()
    target.parent.mkdir()
    content = bytes(range(256)) * 8192
    source.write_bytes(content)
    for direction in ("upload", "download"):
        for previous, skipped, transferred in [
            (content, 1, None),
            (content[:1048576], 0, "1.00 MiB"),
            (bytes(len(content)), 0, "2.00 MiB"),
            (bytes(1048576), 0, "2.00 MiB"),
        ]:
            target.write_bytes(previous)
            # A second name for the old inode proves that replacement happened
            # only after the staged transfer passed verification.
            original = root / "old-destination"
            original.hardlink_to(target)
            result = run_miftp(port, "--no-turbo", "--resume", "--verify",
                               direction, str(source), str(target.parent))
            assert f"skipped={skipped}" in result.stdout, result.stdout
            if transferred:
                assert transferred in result.stdout, result.stdout
            assert target.read_bytes() == content, result.stdout
            assert original.read_bytes() == previous, direction
            original.unlink()
            assert list(target.parent.iterdir()) == [target]
        target.write_bytes(bytes(len(content)))
        run_miftp(port, "--skip", "--verify", direction, str(source), str(target.parent))
        assert target.read_bytes() == content
    print("PASS verified resume and atomic replacement in both directions, including damaged prefixes")


def run_desktop_roundtrip(work: Path, port: int) -> None:
    """Use SDL's dummy driver with the same window, hit targets and worker as the desktop."""
    root = work / "desktop"
    for directory in ("local", "remote", "download", "multi", "inbox/received", "xdg"):
        (root / directory).mkdir(parents=True)
    for side in ("local", "remote"):
        tree = root / f"actions-{side}"
        guard = root / f"guard-{side}"
        plan = root / "plan" / side
        (plan / "nested").mkdir(parents=True)
        (plan / "nested/Match 水.txt").write_text("match")
        (plan / "check.txt").write_text("A" if side == "local" else "B")
        os.utime(plan / "check.txt", (1600000000,) * 2)
        if side == "local":
            (plan / "folder").mkdir()
            for name in ("include", "exclude"):
                (plan / f"folder/{name}.dat").write_text(name)
        else:
            (plan / "remote.txt").write_text("remote")
        (root / f"clip-{side}/Folder").mkdir(parents=True)
        (root / f"clip-{side}/test.txt").write_text("clipboard")
        source = root / f"cut-{side}/folder/inner"
        source.mkdir(parents=True)
        (source / "data").write_text("data")
        (source / "link").symlink_to("data")
        (root / f"cut-{side}/out").mkdir()
        guard.mkdir(mode=0o700)
        (guard / "sentinel").write_bytes(b"untouched")
        (guard / "sentinel").chmod(0o600)
        for name in ("Keep dir", "Trash"):
            folder = tree / name
            (folder / "Nested").mkdir(parents=True)
            folder.chmod(0o750)
            (folder / "Nested").chmod(0o711)
            for leaf in ("direct.txt", ".hidden", "Nested/child 水.txt"):
                (folder / leaf).write_bytes(b"contents")
                (folder / leaf).chmod(0o600)
            (folder / "link").symlink_to(guard, target_is_directory=True)
        (tree / "a.tmp").write_bytes(b"delete this too")
        (tree / "survivor").write_bytes(b"keep this one")
    (root / "batch/files/sub").mkdir(parents=True)
    (root / "batch/target/files/sub/bad.bin").mkdir(parents=True)
    (root / "batch/files/sub/bad.bin").write_text("retry")
    (root / "batch/files/sub/good.bin").write_text("unchanged")
    (root / "batch/files/other.bin").write_text("also pass")
    (root / "pause/large").mkdir(parents=True)
    (root / "pause/large/blob.bin").write_bytes(os.urandom(2 * 1024 * 1024))
    (root / "pause/small").write_text("next file")
    (root / "pause/children").mkdir()
    for i in range(3):
        (root / f"pause/children/child{i}.bin").write_bytes(os.urandom(2 * 1024 * 1024))
    moved = {}
    for name in ("move-local", "move-remote"):
        parent = root / name
        folder = parent / "start"
        (folder / "Child").mkdir(parents=True)
        (folder / "Target").mkdir()
        (parent / "taken.bin").write_bytes(b"original destination")
        for source, target in [
            ("Child/nested file.bin", "Child/nested file.bin"),
            ("Daffodil blue 水.bin", "Daffodil blue 水.bin"),
            ("Delta.bin", "Delta.bin"),
            ("held.bin", "start/Target/held.bin"),
            ("taken.bin", "start/taken.bin"),
        ]:
            path = folder / source
            path.write_bytes(os.urandom(145))
            moved[parent / target] = (path.stat().st_ino, sha256_file(path))
    for i, filename in enumerate(("a.bin", "b.bin", "c.bin", "d.bin")):
        (root / "multi" / filename).write_bytes(bytes([i + 1]) * (2048 + i))
    external = root / "from desktop.txt"
    external.write_text("File manager drop · 水\n", encoding="utf-8")
    filename = "MiFTP test.bin"
    source = root / "local" / filename
    source.write_bytes(bytes(range(256)) * 40960)
    # A second endpoint accepts TCP but sends no greeting. Escape must cancel
    # a connection, a settings probe and a move without losing the site.
    # Give GIO an isolated text/plain handler which copies the opened
    # file to a marker. Never start the user's editor from this test.
    (root / "edit-server").mkdir()
    (root / "edit-server" / "project notes.txt").write_text("before")
    apps = root / "xdg/applications"
    apps.mkdir(parents=True, exist_ok=True)
    config = root / "config"
    config.mkdir(exist_ok=True)
    (apps / "miftp-test-editor.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Test text editor\n"
        f'Exec=/usr/bin/cp -- %f "{root}/editor-opened"\nMimeType=text/plain;\n'
    )
    (config / "mimeapps.list").write_text("[Default Applications]\ntext/plain=miftp-test-editor.desktop;\n")
    ready = root / "ready"
    os.mkfifo(ready)
    with socket.socket() as stall, ready.open("r+b", buffering=0) as signal:
        stall.bind(("127.0.0.1", 0))
        stall.listen()
        stall.settimeout(1)
        test = subprocess.Popen(
            ["blood", "test", "-k", "Sol desktop window"],
            cwd=MIFTP_BIN.parent,
            env={
                **os.environ,
                "BLOOD_NO_VERDICT_CACHE": "1",
                "MIFTP_TEST_ROOT": str(root),
                "XDG_DATA_HOME": str(root / "xdg"),
                "XDG_CONFIG_HOME": str(config),
                "XDG_CONFIG_DIRS": str(config),
                "XDG_DATA_DIRS": str(root / "xdg"),
                "GIO_USE_VFS": "local",
                "DBUS_SESSION_BUS_ADDRESS": f"unix:path={root}/no-session-bus",
                "MIFTP_TEST_EDITOR": "isolated",
                "MIFTP_TEST_PORT": str(port),
                "MIFTP_TEST_STALL": str(stall.getsockname()[1]),
            },
        )
        try:
            for operation in ("connection", "optimizer", "move"):
                deadline = time.monotonic() + 60
                while True:
                    try:
                        client, _ = stall.accept()
                        break
                    except TimeoutError:
                        if test.poll() is not None or time.monotonic() >= deadline:
                            raise AssertionError(f"Desktop test stopped before {operation}")
                with client:
                    signal.write(b"1")
                    client.settimeout(3)
                    assert client.recv(1) == b"", f"The cancelled {operation} socket is still open"
            assert test.wait(timeout=90) == 0, "Desktop action test failed"
        finally:
            if test.poll() is None:
                test.kill()
                test.wait()
    for directory in ("remote", "download"):
        assert sha256_file(root / directory / filename) == sha256_file(source)
    for side in ("local", "remote"):
        tree = root / f"actions-{side}"
        guard = root / f"guard-{side}"
        keep = tree / "Keep dir"
        assert {p.name for p in tree.iterdir()} == {"Keep dir", "survivor"}
        assert (tree / "survivor").read_bytes() == b"keep this one"
        assert keep.stat().st_mode & 0o7777 == 0o750
        assert (keep / "Nested").stat().st_mode & 0o7777 == 0o755
        for leaf in ("direct.txt", ".hidden", "Nested/child 水.txt"):
            assert (keep / leaf).stat().st_mode & 0o7777 == 0o640
            assert (keep / leaf).read_bytes() == b"contents"
        assert (keep / "link").is_symlink() and (keep / "link").resolve() == guard
        assert guard.stat().st_mode & 0o7777 == 0o700
        assert (guard / "sentinel").stat().st_mode & 0o7777 == 0o600
        assert (guard / "sentinel").read_bytes() == b"untouched"
    assert (root / "xdg/Trash/files/a.tmp").read_bytes() == b"delete this too"
    assert (root / "xdg/Trash/files/Trash/.hidden").read_bytes() == b"contents"
    assert (root / "editor-opened").read_text() == "before"
    assert (root / "edit-server" / "project notes.txt").read_text() == "server change"
    print("PASS desktop: View/Edit launch, guarded re-upload, automatic saves and remote conflict")
    print("PASS desktop: confirmed Trash, remote deletion, current folder and recursive file/folder modes, hidden files and link safety on both sides")
    for path, original in moved.items():
        assert (path.stat().st_ino, sha256_file(path)) == original, path
    for name in ("move-local", "move-remote"):
        parent = root / name
        assert (parent / "taken.bin").read_bytes() == b"original destination"
        assert {p.name for p in (parent / "start").iterdir()} == {"Target", "taken.bin"}
    print("PASS desktop: D cycles, parent and child drops, Unicode, folder and multi-file moves, cancellation and collisions on both sides")
    expected = {f.name: sha256_file(f) for f in (root / "multi").iterdir()}
    expected["renamed.bin"] = expected.pop("d.bin")
    expected[external.name] = sha256_file(external)
    for directory in ("remote/Drop target", "inbox/received"):
        actual = {f.name: sha256_file(f) for f in (root / directory).iterdir()}
        assert actual == expected, actual
    for filename in ("a.bin", "b.bin", "c.bin"):
        assert sha256_file(root / "multi" / filename) == sha256_file(root / "remote" / filename)
    assert sha256_file(root / "inbox" / "MiFTP test.bin") == sha256_file(source)
    assert not list(root.rglob(".miftp-*.part"))
    print("PASS desktop: failed-child retry, read-only and opt-in small upload tests, scratch cleanup")
    assert len(list((root / "pause/out/children").iterdir())) == 2
    print("PASS desktop: pause and resume one child, cancel another, finish its sibling with one worker")
    print("PASS desktop: a paused folder frees the sole worker and resumes its verified partial upload")
    print("PASS desktop: restore Quickconnect, mixed upload/download drops and byte verification")
    print("PASS desktop: cancel stalled connection, connect, upload, cancel overwrite, download, skip and disconnect")
    print("PASS desktop: Shift/Ctrl selection, drag both ways, native file drop, skip conflicts, mkdir, rename and verify")


def main() -> int:
    if not MIFTP_BIN.exists():
        print(f"Missing MiFTP binary: {MIFTP_BIN}", file=sys.stderr)
        return 1
    if not FTPSRV_BIN.exists():
        print(f"Missing ftpsrv binary: {FTPSRV_BIN}", file=sys.stderr)
        return 1

    # GIO intentionally refuses Trash on system mounts such as /tmp.
    # Keep the desktop fixture and its private XDG Trash on a user volume.
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    base.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="miftp_e2e_", dir=base))
    srv_proc = None
    try:
        srv_root = work / "srv_root"
        src_dir = work / "src"
        dst_dir = work / "dst"
        srv_root.mkdir()
        src_dir.mkdir()
        dst_dir.mkdir()

        port = free_port()
        srv_proc = subprocess.Popen(
            [str(FTPSRV_BIN), "-p", str(port)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            wait_port(port)
        except RuntimeError:
            err = ""
            if srv_proc.poll() is not None and srv_proc.stderr:
                err = srv_proc.stderr.read()
            raise RuntimeError(f"Server did not open port {port} (rc={srv_proc.poll()}): {err}")

        if "--desktop" in sys.argv:
            run_desktop_roundtrip(work, port)

        # 1. mkdir + ls
        remote_base = str(srv_root / "e2e")
        run_miftp(port, "mkdir", f"{remote_base}/a/b/c")
        assert (srv_root / "e2e" / "a" / "b" / "c").is_dir()

        # 2. Request eight streams and verify the round trip. turbo_test.py checks the wire commands.
        big_src = src_dir / "big_32m.bin"
        chunk = bytes(((i * 131 + 17) & 0xFF) for i in range(1024 * 1024))
        with big_src.open("wb") as f:
            for idx in range(32):
                f.write(bytes([idx & 0xFF]) + chunk[1:])
        expected_sha = sha256_file(big_src)

        run_miftp(port, "-j", "16", "-s", "8", "--verify", "upload", str(big_src), remote_base)
        remote_big = srv_root / "e2e" / "big_32m.bin"
        assert remote_big.exists() and remote_big.stat().st_size == 32 * 1024 * 1024
        assert sha256_file(remote_big) == expected_sha

        out_sha = run_miftp(port, "sha256", str(remote_big)).stdout
        assert expected_sha in out_sha, f"Expected {expected_sha} in:\n{out_sha}"

        dl_turbo = dst_dir / "turbo"
        dl_turbo.mkdir()
        run_miftp(port, "-j", "16", "-s", "8", "--verify", "download", str(remote_big), str(dl_turbo))
        assert sha256_file(dl_turbo / "big_32m.bin") == expected_sha
        assert int((dl_turbo / "big_32m.bin").stat().st_mtime) == int(remote_big.stat().st_mtime)
        print("PASS 1/5: verified 32 MiB round trip with eight streams requested")

        # 3. Standard RFC 959 (--no-turbo) + --skip + --resume
        std_src = src_dir / "std_12m.bin"
        with std_src.open("wb") as f:
            for idx in range(12):
                f.write(bytes([(idx + 77) & 0xFF]) + chunk[1:])
        std_sha = sha256_file(std_src)

        run_miftp(port, "--no-turbo", "-j", "1", "upload", str(std_src), remote_base)
        remote_std = srv_root / "e2e" / "std_12m.bin"
        assert sha256_file(remote_std) == std_sha

        # --skip should skip matching file
        skip_out = run_miftp(port, "--no-turbo", "--skip", "upload", str(std_src), remote_base).stdout
        assert "skipped=1" in skip_out, f"Expected skipped=1 in:\n{skip_out}"

        # --resume from half-file
        dl_resume = dst_dir / "resume"
        dl_resume.mkdir()
        partial = dl_resume / "std_12m.bin"
        partial.write_bytes(std_src.read_bytes()[: 5 * 1024 * 1024])
        resumed = run_miftp(port, "--no-turbo", "--resume", "download", str(remote_std), str(dl_resume))
        assert "7.00 MiB " in resumed.stdout, resumed.stdout
        assert sha256_file(partial) == std_sha
        print("PASS 2/5: Standard --no-turbo + --skip + --resume")

        verify_resume(port, work)
        verify_bandwidth(port, work)
        verify_newer(port, work)

        # 4. 200-file nested tree with 32 persistent workers + MKDP
        tree_src = src_dir / "tree200"
        expected_tree = {}
        for d in range(10):
            sub = tree_src / f"dir_{d:02d}" / f"sub_{d % 3}"
            sub.mkdir(parents=True, exist_ok=True)
            for fidx in range(20):
                p = sub / f"file_{fidx:02d}.bin"
                data = bytes((((d * 31 + fidx * 17 + k) & 0xFF) for k in range(16384)))
                p.write_bytes(data)
                rel = p.relative_to(tree_src)
                expected_tree[rel] = hashlib.sha256(data).hexdigest()

        run_miftp(port, "-j", "32", "-s", "8", "upload", str(tree_src), remote_base)
        for rel, h in expected_tree.items():
            rp = srv_root / "e2e" / "tree200" / rel
            assert rp.exists(), f"Missing uploaded file {rp}"
            assert sha256_file(rp) == h

        dl_tree = dst_dir / "tree_dl"
        dl_tree.mkdir()
        run_miftp(port, "-j", "32", "-s", "8", "download", f"{remote_base}/tree200", str(dl_tree))
        for rel, h in expected_tree.items():
            lp = dl_tree / "tree200" / rel
            assert lp.exists(), f"Missing downloaded file {lp}"
            assert sha256_file(lp) == h
        print("PASS 3/5: 200-file nested tree upload & download at 32 workers")

        # 5. ls + rm recursive
        ls_out = run_miftp(port, "ls", remote_base).stdout
        assert "big_32m.bin" in ls_out and "tree200" in ls_out
        run_miftp(port, "rm", f"{remote_base}/tree200")
        assert not (srv_root / "e2e" / "tree200").exists()
        print("PASS 4/5: ls + recursive rm")

        # 6. Built-in bench subcommand
        bench_out = run_miftp(port, "-j", "16", "-s", "8", "bench", remote_base, "16").stdout
        assert "Bit-exact SHA-256 check: PASS" in bench_out, bench_out
        print("PASS 5/5: Built-in miftp bench (16 MiB) + bit-exact SHA-256")

        print("\nALL 5/5 MiFTP E2E TESTS PASSED!")
        return 0
    finally:
        if srv_proc is not None:
            srv_proc.terminate()
            try:
                srv_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                srv_proc.kill()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
