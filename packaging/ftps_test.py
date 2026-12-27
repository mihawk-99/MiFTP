#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Check a Debian-built AppImage against isolated Linux trust stores."""

import argparse
import asyncio
from pathlib import Path
import re
import ssl
import subprocess
import tempfile

from verify import verify


def certificate(root, name, ip="127.0.0.1"):
    cert, key = root / f"{name}.pem", root / f"{name}.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-keyout", key, "-out", cert, "-subj", "/CN=loopback", "-days", "1",
                    "-addext", f"subjectAltName=IP:{ip}"], check=True, capture_output=True)
    return cert, key


def sandbox(app):
    # No host /etc or /usr/lib/ssl. Supply only the dynamic loader and the
    # glibc dependencies absent from the image. The server keeps its key.
    loader = "/lib64/ld-linux-x86-64.so.2"
    args = ["bwrap", "--ro-bind", loader, loader, "--die-with-parent", "--unshare-pid", "--clearenv",
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
            "--setenv", "HOME", "/tmp", "--chdir", "/tmp", "--ro-bind", app, "/app"]
    listing = subprocess.check_output(["ldd", app / "usr/bin/miftp"], text=True)
    for line in listing.splitlines():
        match = re.fullmatch(r"[\w.+-]+ => (/\S+) \(0x[0-9a-f]+\)", line.strip())
        if match and not Path(match[1]).resolve().is_relative_to(app):
            args.extend(["--ro-bind", match[1], match[1]])
    return args


async def exercise(app, root):
    base = sandbox(app)
    trusted, key = certificate(root, "trusted")
    other, _ = certificate(root, "other")
    wrong_name, wrong_key = certificate(root, "wrong-name", "127.0.0.2")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(trusted, key)
    logins = []

    async def greeting(reader, writer):
        try:
            writer.write(b"220 Fixture ready\r\n")
            logins.append(await reader.readline())
            writer.write(b"530 End of trust test\r\n")
        finally:
            writer.close()

    async with await asyncio.start_server(greeting, "127.0.0.1", 0, ssl=context) as listener:
        port = str(listener.sockets[0].getsockname()[1])

        async def check(bundle, *, cert=trusted, setup=(), options=(), accepted=False):
            logins.clear()
            command = [*base, "--ro-bind", cert, bundle, "--ro-bind", other, "/other.pem",
                       *setup, "--", "/app/AppRun", "-H", "127.0.0.1", "-P", port,
                       "-u", "fixture", "-p", "unused", "--ftps-implicit", "--timeout", "3",
                       "--retries", "0", *options, "ls"]
            process = await asyncio.create_subprocess_exec(
                *command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            try:
                output, _ = await asyncio.wait_for(process.communicate(), 8)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
                raise
            expected = b"End of trust test" if accepted else b"certificate verification failed"
            assert process.returncode == 1 and expected in output, (bundle, options, setup, output)
            assert logins == ([b"USER fixture\r\n"] if accepted else []), logins

        pem = "/etc/ssl/cert.pem"
        ca = "/etc/ssl/certs/ca-certificates.crt"
        rpm = "/etc/pki/tls/certs/ca-bundle.crt"
        await check("/explicit.pem", options=("--ca-file", "/explicit.pem"), accepted=True)
        await check("/explicit.pem", setup=("--setenv", "SSL_CERT_FILE", "/explicit.pem"),
                    accepted=True)
        await check(pem, accepted=True)
        await check(ca, accepted=True)
        await check(rpm, accepted=True)
        await check(rpm, cert=other)
        await check(rpm, setup=("--ro-bind", other, "/usr/lib/ssl/cert.pem"))
        await check(rpm, setup=("--dir", "/usr/lib/ssl/certs"))
        await check(rpm, setup=("--symlink", "/missing", "/usr/lib/ssl/cert.pem"))
        await check(rpm, setup=("--ro-bind", other, pem))
        await check(rpm, options=("--ca-file", "/other.pem"))
        await check(rpm, setup=("--setenv", "SSL_CERT_FILE", "/other.pem"))
        await check(rpm, setup=("--setenv", "SSL_CERT_DIR", "/tmp"))
        await check(rpm, setup=("--setenv", "SSL_CERT_FILE", ""))
        context.load_cert_chain(wrong_name, wrong_key)
        await check(rpm, cert=wrong_name)
        print("PASS FTPS system roots, explicit CA, environment and hostname verification")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("appimage", type=Path)
    image = parser.parse_args().appimage.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="miftp-ftps-") as temp:
        work = Path(temp)
        verify(image, work)
        asyncio.run(exercise(work / "squashfs-root", work))
