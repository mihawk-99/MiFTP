#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise SFTP tab handoffs and large uploads on isolated loopback."""

import argparse
import asyncio
from collections import Counter
import hashlib
import os
from pathlib import Path
import tempfile

import asyncssh

from sftp_performance_test import delayed_port

HOST = "127.0.0.1"
BINARY = Path(__file__).resolve().parents[1] / "miftp"
MIB = 1024 * 1024
STAMP = 1577836800
ORIGINAL = b"original"


async def run(root, binary, data, case):
    remote = root / "server"
    remote.mkdir()
    target = remote / "report"
    target.write_bytes(ORIGINAL)
    target.chmod(0o600)
    path = root / "report"
    path.write_bytes(data)
    path.chmod(0o600)
    os.utime(path, (STAMP, STAMP))
    flags, writers, sessions, lengths = [], Counter(), Counter(), []
    changed = False
    checkpoint = 0
    shadow = root / "other"
    shadow.write_bytes(b"never write here")
    pause = case in ("pause", "cancel", "pause-edit", "plain-pause")
    tail = len(data) - 65536 - 4096
    extensions = []
    reads = 0
    close_errors = []
    observations = []
    stale = []
    plain = case.startswith("plain")

    class Server(asyncssh.SSHServer):
        def password_auth_supported(self):
            return True

        def validate_password(self, username, password):
            sessions["attempts"] += 1
            return (username == "test" and password == "loopback-only" and
                    (case != "limit" or sessions["attempts"] == 1))

    class Files(asyncssh.SFTPServer):
        def __init__(self, channel):
            super().__init__(channel, chroot=os.fsencode(remote))
            sessions["connected"] += 1
            self.number = sessions["connected"]
            self.saw_extension = False

        def open(self, file, pflags, attrs):
            if pflags & asyncssh.FXF_WRITE:
                assert file != b"/report"
                flags.append((self.number, pflags))
                if pflags == asyncssh.FXF_WRITE:
                    if case == "lock":
                        raise asyncssh.SFTPPermissionDenied("File already open")
                    if case == "different":
                        # A second login may see an unrelated backing store.
                        return shadow.open("r+b")
            return super().open(file, pflags, attrs)

        def fstat(self, handle):
            if case == "plain-fstat" and self.number > 1 and self.number in writers:
                raise asyncssh.SFTPFailure("writer size unavailable")
            if case == "no-fstat":
                raise asyncssh.SFTPOpUnsupported("FSTAT")
            if plain and self.number > 1 and self.number in writers and not self.saw_extension:
                size = super().fstat(handle).st_size
                observations.append((self.number, size))
                if extensions:
                    self.saw_extension = True
                    if case == "plain-stale" and self.number != extensions[0][0] and not stale:
                        # An acknowledged extension must be visible on
                        # every other open handle, even after the write.
                        stale.append(self.number)
                        return asyncssh.SFTPAttrs(size=tail, permissions=0o100600)
            return super().fstat(handle)

        def fsetstat(self, handle, attrs):
            if attrs.size is not None:
                if case == "no-fsetstat":
                    raise asyncssh.SFTPOpUnsupported("FSETSTAT")
                lengths.append(attrs.size)
                if case == "rollback" and len(lengths) == 2:
                    return  # Acknowledgement without shortening the file.
            return super().fsetstat(handle, attrs)

        def close(self, handle):
            result = super().close(handle)
            if case == "plain-close" and self.number > 1 and self.number in writers and not close_errors:
                close_errors.append(self.number)
                raise asyncssh.SFTPFailure("cannot flush")
            return result

        def read(self, handle, offset, size):
            nonlocal reads
            reads += 1
            return super().read(handle, offset, size)

        def write(self, handle, offset, block):
            nonlocal changed
            writers[self.number] += len(block)
            if plain and tail <= offset < len(data) - 65536:
                extensions.append((self.number, offset, len(block)))
                if case in ("plain-missing", "plain-retry") and len(extensions) == 1:
                    # A server that accepts the write but never makes
                    # its new length visible to the next session.
                    return len(block)
                if case == "plain-changed" and len(extensions) == 1:
                    handle.seek(len(data) + 8192)
                    handle.write(b"later edit")
                    handle.flush()
                    raise asyncssh.SFTPFailure("changed during upload")
            if offset > 16 * MIB and self.number > 1 and not changed:
                changed = True
                if case in ("write-error", "retry", "rollback"):
                    raise asyncssh.SFTPFailure("interrupted writer")
                if case == "corrupt":
                    block = bytes([block[0] ^ 1]) + block[1:]
                if pause:
                    (root / "writing").touch()
            return super().write(handle, offset, block)

    class SlowWriter(Files):
        async def write(self, handle, offset, block):
            if self.number == 2 and self.number not in writers:
                await asyncio.sleep(.65)
            return super().write(handle, offset, block)

    async def observe():
        nonlocal checkpoint
        for _ in range(12000):
            if (root / "paused").exists():
                staged = [file for file in remote.iterdir() if file != target]
                assert len(staged) == 1, staged
                assert target.read_bytes() == ORIGINAL
                partial = staged[0]
                assert len(lengths) == 2 and lengths[0] == lengths[1], lengths
                checkpoint = lengths[0]
                assert 3 * MIB // 2 <= checkpoint < 2 * MIB
                assert partial.stat().st_size == checkpoint, (partial.stat(), lengths)
                assert partial.read_bytes() == data[:checkpoint]
                if case == "pause-edit":
                    stamp = partial.stat().st_mtime_ns
                    partial.write_bytes(b"x" * checkpoint)
                    os.utime(partial, ns=(stamp, stamp))
                (root / "continue").touch()
                return
            await asyncio.sleep(.01)
            if proc.returncode is not None:
                out, err = await proc.communicate()
                raise AssertionError((out[-1200:], err[-1200:], flags, lengths))
        raise AssertionError("No paused transfer")

    key = asyncssh.generate_private_key("ssh-ed25519")
    host_file = root / "known_hosts"
    async with await asyncssh.create_server(
            Server, HOST, 0, server_host_keys=[key], sftp_factory=SlowWriter if case == "slow" else Files,
    ) as server, delayed_port(server.get_port(), 0 if case == "near" else 40) as port:
        host_file.write_bytes(f"[{HOST}]:{port} ".encode() + key.export_public_key())
        env = os.environ.copy()
        if pause:
            env.update(MIFTP_WRITER_PORT=str(port), MIFTP_WRITER_ROOT=str(root),
                       MIFTP_WRITER_ACTION=case, BLOOD_NO_VERDICT_CACHE="1")
            args = ["blood", "test", "--release", "--show-output", "-k", "SFTP writer interruption"]
        else:
            args = [binary, "--sftp", "--known-hosts", host_file, "-H", HOST, "-P", str(port),
                    "-u", "test", "-p", "loopback-only", "-j", "1" if case == "one-job" else "4",
                    "--fixed-workers", "-s", "1" if case == "one-stream" else "4", "-q",
                    "--retries", "1" if case in ("retry", "plain-retry") else "0"]
            if case != "ordinary" and not plain:
                args.append("--verify")
            if case == "off":
                args.append("--no-turbo")
            if case == "rate":
                args.extend(["--upload-limit", "49152"])
            args.extend(["upload", path, "/"])
        started = asyncio.get_running_loop().time()
        proc = await asyncio.create_subprocess_exec(*args, cwd=BINARY.parent, env=env,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            if pause:
                await observe()
            out, err = await asyncio.wait_for(proc.communicate(), timeout=45)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        fail = case in ("write-error", "rollback", "corrupt", "plain-missing", "plain-changed", "plain-fstat", "plain-close", "plain-stale")
        assert (proc.returncode != 0) == fail, (case, out[-700:], err[-700:], sessions, flags, lengths)
        if case == "rollback":
            assert len(lengths) == 2 and lengths[0] == lengths[1]
            assert b"Cannot restore the SFTP checkpoint" in out + err, (out, err)
        if case == "corrupt":
            assert b"SHA-256 mismatch" in out + err, (out, err)
    assert shadow.read_bytes() == b"never write here"
    if case == "slow":
        # The third and fourth sessions should keep taking blocks while
        # the second is still waiting for its initial acknowledgements.
        assert writers[2] > 0 and writers[2] * 2 < min(writers[3], writers[4]), writers
    if case == "plain-close":
        assert len(close_errors) == 1, close_errors
        assert extensions, "close failed before extension"
    if case == "plain-fstat":
        assert not extensions
    if case == "plain":
        assert reads == 0 and sum(writers.values()) == len(data), (reads, writers)
        assert [(at, size) for _, at, size in extensions] == [(tail, 4096)], extensions
        assert sorted(n for n, size in observations if size == tail + 4096) == [2, 3, 4], observations
        assert (extensions[0][0], tail) in observations
    if case == "plain-stale":
        assert stale and stale[0] != extensions[0][0], (stale, extensions)
    if case in ("plain-missing", "plain-retry"):
        assert len(extensions) == 1, extensions
    if case == "plain-changed":
        assert any(file.stat().st_size == len(data) + 8192 + len(b"later edit") for file in remote.iterdir())
    if fail or case in ("cancel", "pause-edit"):
        assert target.read_bytes() == ORIGINAL, case
        if case == "pause-edit":
            assert any(file.read_bytes() == b"x" * checkpoint for file in remote.iterdir() if file != target)
    else:
        assert list(remote.iterdir()) == [target], list(remote.iterdir())
        assert target.read_bytes() == data and int(target.stat().st_mtime) == STAMP, case
        assert target.stat().st_mode & 0o777 == 0o600
    if case in ("off", "one-job", "one-stream", "near", "ordinary", "rate"):
        assert sessions["attempts"] == 1, sessions
    elif case not in ("pause", "cancel", "pause-edit", "retry"):
        assert sessions["attempts"] >= 3, (case, sessions)
    if plain or case in ("rollback", "slow", "parallel", "pause", "cancel", "pause-edit", "corrupt", "write-error", "retry"):
        assert changed and len(writers) >= 2, (case, flags, writers)
        if case in ("parallel", "plain"):
            assert len(writers) == 4 and sessions["connected"] == 4, (flags, writers)
            assert sum(writers.values()) == len(data)
            assert all(mode == asyncssh.FXF_WRITE for _, mode in flags[1:]), flags
    else:
        assert len(writers) == 1, (case, writers)
    elapsed = asyncio.get_running_loop().time() - started
    if case in ("retry", "write-error"):
        # Closing a failed writer must not wait for the 30 s socket timeout.
        assert elapsed < 25, (case, elapsed)
    print(f"PASS {case} (writers={len(writers)}, logins={sessions['attempts']}, {elapsed:.2f}s)", flush=True)


async def tab_handoff(root, mode):
    hosts = root / "known_hosts"
    folder = root / "server"
    (folder / "next").mkdir(parents=True)
    sessions, lists, probes = [], [], []

    class Server(asyncssh.SSHServer):
        def password_auth_supported(self):
            return True

        def validate_password(self, username, password):
            sessions.append(username)
            return username == "test" and password == "loopback-only"

    class Files(asyncssh.SFTPServer):
        def __init__(self, channel):
            super().__init__(channel, chroot=os.fsencode(folder))

        async def scandir(self, path):
            lists.append(path)
            async for entry in super().scandir(path):
                yield entry

        def lstat(self, path):
            # The read-only check of the held connection must happen
            # before opening a second directory on that session.
            if path == b"/" and lists:
                probes.append(path)
                if len(probes) == 1:
                    if mode == "idle":
                        self.channel.abort()
                    elif mode == "revoked":
                        hosts.write_bytes(b"@revoked " + hosts.read_bytes())
            return super().lstat(path)

    key = asyncssh.generate_private_key("ssh-ed25519")
    async with await asyncssh.create_server(
        Server, HOST, 0, server_host_keys=[key], sftp_factory=Files,
    ) as server:
        port = server.get_port()
        hosts.write_bytes(f"[{HOST}]:{port} ".encode() + key.export_public_key())
        env = dict(os.environ, MIFTP_SFTP_TAB_PORT=str(port), MIFTP_SFTP_TAB_ROOT=str(root),
                   MIFTP_SFTP_TAB_MODE=mode, BLOOD_NO_VERDICT_CACHE="1")
        proc = await asyncio.create_subprocess_exec(
            "blood", "test", "--release", "--show-output", "-k", "SFTP tab rechecks",
            cwd=BINARY.parent, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=120)
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        assert proc.returncode == 0, (mode, sessions, lists, probes, out[-1400:], err[-1400:])
    if mode in ("changed", "revoked"):
        assert lists == [b"/"] and sessions == (["test", "different"] if mode == "changed" else ["test"]), (lists, sessions)
        assert len(probes) == int(mode == "revoked"), probes
    else:
        assert lists == [b"/", b"/next"] and len(probes) == 2, (lists, probes)
        assert sessions == ["test"] * (2 if mode == "idle" else 1), sessions
    print(f"PASS SFTP tab {mode} (logins={len(sessions)}, checks={len(probes)})", flush=True)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path, nargs="?", default=BINARY)
    cases = [
        "parallel", "slow", "limit", "lock", "different", "no-fstat", "no-fsetstat", "one-stream",
        "one-job", "off", "near", "ordinary", "rate", "write-error", "rollback", "retry", "corrupt",
        "pause", "cancel", "pause-edit", "plain", "plain-pause", "plain-missing", "plain-changed", "plain-retry",
        "plain-fstat", "plain-close", "plain-stale", "tab",
    ]
    parser.add_argument("--cases", nargs="+", choices=cases, default=cases)
    opts = parser.parse_args()
    large = hashlib.shake_256(b"MiFTP writer offsets").digest(64 * MIB + 11)
    small = large[:32 * MIB + 11]
    for case in opts.cases:
        if case == "tab":
            for mode in ("fresh", "idle", "changed", "revoked"):
                with tempfile.TemporaryDirectory(prefix="miftp-tab-", dir="/tmp") as name:
                    await tab_handoff(Path(name), mode)
            continue
        with tempfile.TemporaryDirectory(prefix="miftp-writers-", dir="/tmp") as name:
            await run(Path(name), opts.binary.resolve(), large if case.startswith("plain") else small, case)


if __name__ == "__main__":
    asyncio.run(main())
