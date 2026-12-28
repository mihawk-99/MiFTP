#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Select every pushed revision and publish only complete, tested packages."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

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


def revision(value):
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError("Expected a full commit SHA")
    return value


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
        subprocess.run(git("restore", "--source", sha, "--worktree", "--", "src", "native", "assets",
                           "package.blood", "package.lock", "LICENSE", "tests"), check=True)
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


def publish(sha, folder):
    tag = "preview-" + revision(sha)
    repo = os.environ["GITHUB_REPOSITORY"]
    sums = release_files(folder)
    with tempfile.TemporaryDirectory() as tmp:
        checksums = Path(tmp) / "SHA256SUMS"
        checksums.write_text("".join(f"{value}  {name}\n" for name, value in sums.items()), encoding="ascii")
        files = [folder / name for name in sums] + [checksums]
        notes = (f"Preview of [{sha[:12]}](https://github.com/{repo}/commit/{sha}).\n\n"
                 "Download **one** file for your computer. Artwork and app libraries are included.\n\n"
                 "* **Windows** — choose the x86_64 .exe for Intel or AMD, or arm64 for Windows on Arm.\n"
                 "* **macOS 15+** — choose arm64 for Apple silicon or x86_64 for Intel.\n"
                 "* **Linux** — choose the plain executable or the AppImage for your processor.\n\n"
                 "On Linux and macOS, mark the downloaded file executable before opening it. "
                 "These preview builds have no publisher signature or Apple notarization. "
                 "Check the download against SHA256SUMS.\n\n"
                 "The source archives below are for building MiFTP yourself.")
        gh = ["gh", "release"]
        view = [*gh, "view", tag, "--repo", repo, "--json", "isDraft,isPrerelease,targetCommitish,assets,url"]
        existing = subprocess.run(view, capture_output=True, text=True)
        if existing.returncode == 0:
            prior = json.loads(existing.stdout)
            if prior["targetCommitish"] != sha or not prior["isPrerelease"]:
                raise ValueError(f"Refusing to change unrelated release {tag}")
            if not prior["isDraft"]:
                print("Already published", prior["url"])
                return
            # A stopped run may have left a partial, unpublished draft.
            subprocess.run([*gh, "upload", tag, *files, "--repo", repo, "--clobber"], check=True)
        else:
            subprocess.run([*gh, "create", tag, *files, "--repo", repo, "--draft", "--prerelease",
                            "--target", sha, "--title", f"MiFTP preview · {sha[:12]}",
                            "--notes", notes], check=True)
        draft = json.loads(command(*view))
        sizes = {asset["name"]: asset["size"] for asset in draft["assets"]}
        if (not draft["isDraft"] or not draft["isPrerelease"] or draft["targetCommitish"] != sha
                or sizes != {item.name: item.stat().st_size for item in files}):
            raise ValueError(f"Unexpected draft contents for {tag}")
        hashes = {**sums, checksums.name: hashlib.sha256(checksums.read_bytes()).hexdigest()}
        for asset in draft["assets"]:
            digest = asset.get("digest")
            if digest and digest != "sha256:" + hashes[asset["name"]]:
                raise ValueError("Uploaded package digest mismatch")
        subprocess.run([*gh, "edit", tag, "--repo", repo, "--draft=false", "--prerelease", "--latest=false"], check=True)
        published = json.loads(command(*view))
        if published["isDraft"] or not published["isPrerelease"] or published["targetCommitish"] != sha:
            raise ValueError(f"Could not confirm prerelease for {sha}")
        print(published["url"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--publish", metavar="SHA")
    parser.add_argument("--assets", type=Path, default=Path("downloads"))
    args = parser.parse_args()
    if args.prepare:
        prepare(os.environ["MIFTP_REVISION"], os.environ["GITHUB_SHA"])
    elif args.publish:
        publish(args.publish, args.assets)
    else:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        commits = pushed(event, os.environ["GITHUB_SHA"])
        print("Building", len(commits), "revisions")
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print("commits=" + json.dumps(commits, separators=(",", ":")), file=out)
