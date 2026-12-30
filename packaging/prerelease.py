#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Select every pushed revision and publish only complete, tested packages."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from preview_source import APPLICATION, builds, checked_sources, current_default, release_target, revision
from retry_preview import missed_push

ASSETS = {
    "MiFTP-linux-x86_64": "elf-x86_64",
    "MiFTP-linux-arm64": "elf-arm64",
    "MiFTP-linux-x86_64.AppImage": "elf-x86_64",
    "MiFTP-linux-arm64.AppImage": "elf-arm64",
    "MiFTP-windows-x86_64.exe": "windows-x86_64",
    "MiFTP-windows-arm64.exe": "windows-arm64",
    "MiFTP-macos-arm64": "macos-arm64",
    "MiFTP-macos-x86_64": "macos-x86_64",
}


def command(*args):
    return subprocess.check_output(args, text=True).strip()


def git(*args):
    # In a job container the checkout belongs to the host runner UID.
    # Limit the exception to this checkout for this invocation only.
    return ["git", "-c", "safe.directory=" + Path.cwd().as_posix(), *args]


def prepare(sha, head):
    revision(sha)
    revision(head)
    if os.environ.get("GITHUB_ACTIONS") != "true" or Path(os.environ["GITHUB_WORKSPACE"]).resolve() != Path.cwd():
        raise ValueError("Source selection requires the disposable Actions workspace")
    if command(*git("rev-parse", "HEAD")) != head:
        raise ValueError("Unexpected workflow checkout")
    if sha != head:
        # A later packaging fix can rebuild an earlier source revision.
        # Never execute packaging scripts from the requested old commit.
        subprocess.run(git("merge-base", "--is-ancestor", sha, head), check=True)
        subprocess.run(git("restore", "--source", sha, "--worktree", "--", *APPLICATION), check=True)
    print("MiFTP source", sha, "packaging", head)


def pushed(event, head):
    revision(head)
    if event.get("deleted"):
        return []
    before = event.get("before")
    if not before:  # workflow_dispatch
        return [revision(event.get("inputs", {}).get("revision") or head)]
    revision(before)
    if before != "0" * 40 and not subprocess.run(
            ["git", "cat-file", "-e", before + "^{commit}"], stderr=subprocess.DEVNULL).returncode:
        return command("git", "rev-list", "--reverse", "--topo-order", head, "^" + before).splitlines()
    # A new branch has no 'before'. A force push can also remove it
    # completely. Avoid rebuilding the entire history of the parent branch.
    commits = [revision(item["id"]) for item in event.get("commits", []) if item.get("distinct", True)]
    return list(dict.fromkeys([*commits, head]))


def revisions(event, head):
    commits = pushed(event, head)
    if (commits and os.getenv("GITHUB_EVENT_NAME") == "push" and os.getenv("GITHUB_REF") == "refs/heads/main"
            and os.getenv("GITHUB_RUN_ATTEMPT") == "1"):
        try:
            prior = missed_push(os.environ["GITHUB_REPOSITORY"], int(os.environ["GITHUB_RUN_ID"]), head)
            if prior and prior not in commits:
                print("Including an earlier unpublished preview:", prior)
                commits.append(prior)
        except (subprocess.SubprocessError, OSError, KeyError, TypeError, ValueError):
            # A history lookup failure must never hold up this push.
            print("::warning::Could not check for a missed preview. Building the pushed commits.")
    # This revision never shipped. Its first-login shortcut could
    # replace a file or follow a link on contradictory FTP listings.
    # A later runner recovery must not distribute it retroactively.
    withdrawn = "ea2be63e04f8d96c341c2369510c1d2249462d62"
    if withdrawn in commits:
        print("::warning::Skipping withdrawn preview", withdrawn, "due to incorrect FTP listing checks.")
        commits.remove(withdrawn)
    return commits


def release_files(folder):
    actual = {file.name for file in folder.iterdir()}
    if actual != ASSETS.keys():
        raise ValueError(f"Expected exactly {len(ASSETS)} packages. Missing {sorted(ASSETS.keys() - actual)}, "
                         f"extra {sorted(actual - ASSETS.keys())}")
    sums = {}
    for name, kind in sorted(ASSETS.items()):
        path = folder / name
        if not path.is_file() or path.is_symlink() or path.stat().st_size < 1_000_000:
            raise ValueError(f"Invalid release file {name}")
        with path.open("rb") as f:
            header = f.read(4096)
            if kind.startswith("elf"):
                arch = 183 if kind == "elf-arm64" else 62
                ok = (header[:6] == b"\x7fELF\x02\x01" and int.from_bytes(header[18:20], "little") == arch
                      and int.from_bytes(header[16:18], "little") in (2, 3)
                      and (header[8:11] == b"AI\x02") == name.endswith(".AppImage"))
            elif kind.startswith("windows-"):
                f.seek(int.from_bytes(header[60:64], "little"))
                pe = f.read(26)
                machine = 0xAA64 if kind == "windows-arm64" else 0x8664
                ok = (header[:2] == b"MZ" and pe[:4] == b"PE\0\0" and int.from_bytes(pe[4:6], "little") == machine
                      and int.from_bytes(pe[22:24], "little") & 0x2002 == 2 and pe[24:] == b"\x0b\x02")
            else:
                arch = 12 if kind == "macos-arm64" else 7
                ok = (header[:8] == b"\xcf\xfa\xed\xfe" + bytes([arch, 0, 0, 1])
                      and int.from_bytes(header[12:16], "little") == 2)
            if not ok:
                raise ValueError(f"Wrong executable format or architecture for {name}")
            f.seek(0)
            sums[name] = hashlib.file_digest(f, "sha256").hexdigest()
    return sums


def preview_name(sha):
    # GitHub can order same-day releases by version. Commit order must
    # survive a slower platform finishing an older build after a newer one.
    revision(sha)
    source = command(*git("show", sha + ":package.blood"))
    version = re.search(r'^\s*version: "(\d+\.\d+\.\d+)"', source, re.MULTILINE)
    if not version:
        raise ValueError("Missing MiFTP version")
    epoch = int(command(*git("show", "-s", "--format=%ct", sha)))
    date = datetime.fromtimestamp(epoch, timezone.utc)
    number = int(command(*git("rev-list", "--count", sha)))
    tag = f"v{version[1]}-preview.{date:%Y%m%d%H%M%S}.{number}.g{sha}"
    return tag, f"MiFTP {version[1]} preview · {date:%Y-%m-%d %H:%M UTC} · {sha[:12]}"


def download_links(repo, tag, sha, builder=None, target=None):
    base = f"https://github.com/{repo}/releases/download/{tag}"
    details = f"[Source commit {sha[:12]}](https://github.com/{repo}/commit/{sha})"
    if builder and builder != sha:
        details += f" · [Build tools {builder[:12]}](https://github.com/{repo}/commit/{builder})"
    if target and target != sha:
        details += (f"\n\nRebuilt with current packaging. The [release tag](https://github.com/{repo}/commit/{target}) "
                    f"contains the same application, artwork, tests and dependency lock as the "
                    f"[original source](https://github.com/{repo}/archive/{sha}.zip).")
    return f"""Download **one file** for your computer. MiFTP includes its artwork and libraries.

| System | Intel or AMD (64-bit) | Arm (64-bit) |
| --- | --- | --- |
| Windows | [Windows .exe]({base}/MiFTP-windows-x86_64.exe) | [Windows on Arm .exe]({base}/MiFTP-windows-arm64.exe) |
| macOS 15+ | [Intel Mac]({base}/MiFTP-macos-x86_64) | [Apple silicon]({base}/MiFTP-macos-arm64) |
| Linux | [Executable]({base}/MiFTP-linux-x86_64) · [AppImage]({base}/MiFTP-linux-x86_64.AppImage) | [Executable]({base}/MiFTP-linux-arm64) · [AppImage]({base}/MiFTP-linux-arm64.AppImage) |

On Linux and macOS, mark the file executable before opening it. These previews have no publisher signature or Apple notarization.

[Checksums]({base}/SHA256SUMS) · {details}"""


def release(repo, action, tag, *args):
    cmd = ["gh", "release", action, tag, "--repo", repo, *args]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if action == "view" and result.returncode == 1 and result.stderr.strip() == "release not found":
        return None
    result.check_returncode()
    return result.stdout


def lookup(repo, tag):
    output = release(repo, "view", tag, "--json", "isDraft,isPrerelease,targetCommitish,assets,url,body")
    return json.loads(output) if output is not None else None


def after_write(repo, tag, *, draft):
    # GitHub can take a few seconds to expose a new or just-published draft.
    for wait in (0, 1, 2, 4):
        if wait:
            time.sleep(wait)
        record = lookup(repo, tag)
        if record and record["isDraft"] is draft:
            return record
    raise ValueError(f"Could not confirm release state for {tag}")


def publish_once(repo, sha, folder, sums, tag, title, builder, default):
    prior = lookup(repo, tag)
    if prior is None:
        # Earlier previews and interrupted drafts used the full SHA alone.
        legacy = "preview-" + sha
        prior = lookup(repo, legacy)
        if prior is not None:
            tag = legacy
    if prior is not None and (not prior["isPrerelease"] or
                              (prior["targetCommitish"] != sha and
                               f"https://github.com/{repo}/archive/{sha}.zip" not in prior.get("body", ""))):
        raise ValueError(f"Refusing to change unrelated release {tag}")
    target = sha
    if default:
        target = release_target(repo, sha, builder, default, prior["targetCommitish"] if prior else None)
    if target != sha:
        title += " · rebuilt"
        print(f"Rebuilt source {sha} with {builder}. Archive target {target}.")
    if prior is not None:
        if prior["targetCommitish"] != target:
            raise ValueError(f"Refusing to change unrelated release {tag}")
        if not prior["isDraft"]:
            print("Already published", prior["url"])
            return

    with tempfile.TemporaryDirectory() as tmp:
        checksums = Path(tmp) / "SHA256SUMS"
        checksums.write_text("".join(f"{value}  {name}\n" for name, value in sums.items()), encoding="ascii")
        files = [folder / name for name in sums] + [checksums]
        notes = download_links(repo, tag, sha, builder, target)
        if prior is not None:
            release(repo, "upload", tag, *files, "--clobber")
        else:
            release(repo, "create", tag, *files, "--draft", "--prerelease",
                    "--target", target, "--title", title, "--notes", notes)
        draft = after_write(repo, tag, draft=True)
        sizes = {asset["name"]: asset["size"] for asset in draft["assets"]}
        if (not draft["isPrerelease"] or draft["targetCommitish"] != target
                or sizes != {item.name: item.stat().st_size for item in files}):
            raise ValueError(f"Unexpected draft contents for {tag}")
        hashes = {**sums, checksums.name: hashlib.sha256(checksums.read_bytes()).hexdigest()}
        for asset in draft["assets"]:
            digest = asset.get("digest")
            if digest and digest != "sha256:" + hashes[asset["name"]]:
                raise ValueError("Uploaded package digest mismatch")
        # Check the bytes from the release service, including the checksum
        # file, while the draft is still hidden from users.
        received = Path(tmp) / "received"
        received.mkdir()
        release(repo, "download", tag, "--dir", received)
        if {p.name for p in received.iterdir()} != hashes.keys():
            raise ValueError("Incomplete release download")
        for name, digest in hashes.items():
            with (received / name).open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    raise ValueError(f"Downloaded bytes differ for {name}")
        print(f"Verified {len(sums)} downloads and SHA256SUMS from GitHub")
        release(repo, "edit", tag, "--draft=false", "--prerelease", "--latest=false")
        published = after_write(repo, tag, draft=False)
        if not published["isPrerelease"] or published["targetCommitish"] != target:
            raise ValueError(f"Could not confirm prerelease for {sha}")
        print(published["url"])
        if os.getenv("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
                print(f"## [{title}]({published['url']})\n\n{notes}", file=out)


def publish(sha, folder, builder=None, default=None):
    repo = os.environ["GITHUB_REPOSITORY"]
    sums = release_files(folder)
    tag, title = preview_name(sha)
    # Reconcile the actual draft after a dropped response. A completed
    # release is immutable even when GitHub lost the final acknowledgement.
    for delay in (2, 6, None):
        try:
            return publish_once(repo, sha, folder, sums, tag, title, builder, default)
        except subprocess.TimeoutExpired:
            if delay is None:
                raise
        except subprocess.CalledProcessError as error:
            message = error.stderr or ""
            if delay is None or not re.search(
                    r"HTTP (?:408|429|50[0234])\b|timed? out|timeout|connection reset|unexpected EOF",
                    message, re.IGNORECASE):
                raise RuntimeError(f"GitHub release operation failed: {message.strip()}") from error
        print(f"Transient GitHub failure, checking the release again in {delay}s.")
        time.sleep(delay)


def publish_build(first, folder):
    builder = revision(os.environ["GITHUB_SHA"])
    branch = os.environ["MIFTP_DEFAULT_BRANCH"]
    if command(*git("rev-parse", "HEAD")) != builder:
        raise ValueError("Unexpected publishing checkout")
    additional = json.loads(os.environ.get("MIFTP_ADDITIONAL", "[]"))
    errors = []
    for sha in checked_sources(first, additional, builder):
        try:
            repo = os.environ["GITHUB_REPOSITORY"]
            default = current_default(repo, branch)
            try:
                publish(sha, folder, builder, default)
            except RuntimeError as error:
                # Re-evaluate once if a push changed the default branch
                # during publication. Never repeat a permission failure
                # against the same target.
                if "HTTP 403:" not in str(error):
                    raise
                new = current_default(repo, branch)
                if new == default:
                    raise
                publish(sha, folder, builder, new)
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
            # A missed preview must never prevent publication of the new one.
            print(f"::error::Could not publish {sha}: {error}")
            errors.append(error)
    if errors:
        raise errors[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--publish", metavar="SHA")
    parser.add_argument("--assets", type=Path, default=Path("downloads"))
    args = parser.parse_args()
    if args.prepare:
        prepare(os.environ["MIFTP_REVISION"], os.environ["GITHUB_SHA"])
    elif args.publish:
        publish_build(args.publish, args.assets)
    else:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        commits = revisions(event, os.environ["GITHUB_SHA"])
        groups = builds(commits, os.environ["GITHUB_SHA"])
        print("Building", len(groups), "distinct applications for", len(commits), "revisions")
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print("builds=" + json.dumps(groups, separators=(",", ":")), file=out)
