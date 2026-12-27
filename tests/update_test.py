#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Sign disposable update metadata and exercise the Linux updater as a subprocess."""

from functools import partial
import hashlib
import http.server
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "packaging/update.py"
HEADER = b"\x7fELF\x02\x01\x01\x00AI\x02" + bytes(7) + b"\x3e\x00"
OLD = HEADER + b"old test image"
NEW = HEADER + b"new test image" * 100000


class UpdateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = dict(os.environ, HOME=temp.name)
        self.env.pop("SSH_AUTH_SOCK", None)
        self.key = self.make_key("signing")
        self.release = self.root / "release"
        self.release.mkdir()
        self.source = str(self.release)
        self.target = self.root / "MiFTP.AppImage"
        self.target.write_bytes(OLD)
        self.target.chmod(0o755)
        self.image = self.release / "MiFTP-1.2.3-x86_64.AppImage"
        self.image.write_bytes(NEW)
        self.manifest = self.release / "update.json"
        self.meta = dict(app="io.github.mihawk99.MiFTP", platform="linux-x86_64",
                         version="1.2.3", expires=int(time.time()) + 3600,
                         size=len(NEW), sha256=hashlib.sha256(NEW).hexdigest(),
                         upgrades={hashlib.sha256(OLD).hexdigest(): "1.1.0"})
        self.sign()

    def make_key(self, name):
        key = self.root / name
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key],
                       check=True, env=self.env)
        return key

    def sign(self, namespace="miftp-appimage-v1"):
        self.manifest.write_text(json.dumps(self.meta))
        self.manifest.with_suffix(".json.sig").unlink(missing_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", self.key,
                        "-n", namespace, self.manifest], check=True, env=self.env)

    def invoke(self, *args, failure=None):
        result = subprocess.run([sys.executable, SCRIPT, self.target, "--source", self.source,
                                 "--public-key", self.key.with_suffix(".pub"), *args],
                                capture_output=True, text=True, env=self.env, timeout=15)
        self.assertEqual(result.returncode, int(failure is not None), result)
        self.assertFalse(list(self.root.glob(".miftp-update-*")))
        if failure is not None:
            self.assertIn(failure, result.stderr)
            self.assertEqual(self.target.read_bytes(), OLD)
        return result.stdout

    def test_check_apply_and_repeat(self):
        self.image.unlink()
        self.assertIn("Verified release 1.2.3", self.invoke())
        self.assertEqual(self.target.read_bytes(), OLD)
        self.image.write_bytes(NEW)
        with self.target.open("rb") as old:
            self.invoke("--apply")
            self.assertEqual(old.read(), OLD)
        self.assertEqual(self.target.read_bytes(), NEW)
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o755)
        self.assertIn("Already", self.invoke("--apply"))

    def test_tamper_wrong_key_and_namespace(self):
        self.manifest.write_bytes(self.manifest.read_bytes() + b" ")
        self.invoke("--apply", failure="signature verification")
        self.sign("unrelated-signature")
        self.invoke("--apply", failure="signature verification")
        self.sign()
        self.key = self.make_key("untrusted")
        self.invoke("--apply", failure="signature verification")

    def test_damaged_or_unsigned_artifact(self):
        for payload in (NEW[:-1], NEW + b"extra", NEW[:-1] + b"!"):
            self.image.write_bytes(payload)
            self.invoke("--apply", failure="AppImage")
        # Even a valid signature over an unrelated artifact is insufficient.
        foreign = bytes(len(NEW))
        self.image.write_bytes(foreign)
        self.meta["sha256"] = hashlib.sha256(foreign).hexdigest()
        self.sign()
        self.invoke("--apply", failure="type 2 AppImage")
        self.manifest.with_suffix(".json.sig").unlink()
        self.invoke("--apply", failure="update.json.sig")

    def test_rollback_expiry_and_unknown_source(self):
        for changes, error in [({"version": "1.0.9"}, "rollback"),
                               ({"version": "1.1.0"}, "rollback"),
                               ({"version": "../other"}, "version"),
                               ({"expires": 1}, "expired"),
                               ({"platform": "other"}, "platform"),
                               ({"upgrades": {}}, "upgrade source")]:
            with self.subTest(changes=changes):
                initial = self.meta.copy()
                self.meta.update(changes)
                self.sign()
                self.invoke("--apply", failure=error)
                self.meta = initial

    def test_symlink_and_shared_directory(self):
        original = self.root / "original"
        self.target.rename(original)
        self.target.symlink_to(original)
        self.invoke("--apply", failure="Update error")
        self.assertTrue(self.target.is_symlink())
        self.target.unlink()
        original.rename(self.target)
        self.root.chmod(0o770)
        self.invoke("--apply", failure="private")

    def test_https_requires_a_trusted_certificate(self):
        self.source = "http://127.0.0.1"
        self.invoke("--apply", failure="HTTPS")
        cert, key = self.root / "cert.pem", self.root / "tls.key"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-days", "1", "-out", cert, "-keyout", key], check=True,
                       stderr=subprocess.DEVNULL, env=self.env)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        test = self

        class Handler(http.server.SimpleHTTPRequestHandler):
            change_target = False

            def do_GET(self):
                if self.change_target and self.path.endswith(".AppImage"):
                    # An unrelated writer replaced the original inode.
                    modified = test.root / "intervening"
                    modified.write_bytes(OLD)
                    modified.replace(test.target)
                super().do_GET()

        handler = partial(Handler, directory=str(self.release))
        with http.server.HTTPServer(("127.0.0.1", 0), handler) as server:
            server.socket = context.wrap_socket(server.socket, server_side=True)
            self.source = f"https://127.0.0.1:{server.server_port}"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                self.invoke("--apply", failure="CERTIFICATE_VERIFY_FAILED")
                self.env["SSL_CERT_FILE"] = str(cert)
                Handler.change_target = True
                self.invoke("--apply", failure="changed while downloading")
                Handler.change_target = False
                self.invoke("--apply")
                self.assertEqual(self.target.read_bytes(), NEW)
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main(verbosity=2)
