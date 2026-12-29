# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Identify the exact application inputs and archive them with the tested packager."""

import json
import re
import subprocess
from urllib.parse import quote


# Keep the grouping key, old-source checkout and archive in lockstep.
APPLICATION = ("src", "native", "assets", "package.blood", "package.lock", "LICENSE", "tests")


def revision(value):
    if not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError("Expected a full commit SHA")
    return value


def entries(sha, *paths):
    data = subprocess.check_output(["git", "ls-tree", "-z", revision(sha), "--", *paths])
    result = {}
    for item in data.decode().split("\0"):
        if item:
            info, path = item.split("\t", 1)
            mode, kind, oid = info.split()
            result[path] = (mode, kind, oid)
    if not set(paths) <= result.keys():
        raise ValueError(f"Missing build inputs at {sha}")
    return result


def inputs(sha):
    return tuple(sorted(entries(sha, *APPLICATION).items()))


def builds(commits, head):
    """One native build per distinct app, with a separate preview for every source."""
    groups = {}
    for sha in sorted(dict.fromkeys(commits), key=lambda s: s != head):
        group = groups.setdefault(inputs(sha), [])
        group.append(sha)
    # Matrix inputs to a reusable workflow are scalar values.
    return [dict(commit=first, additional=json.dumps(rest, separators=(",", ":")))
            for first, *rest in groups.values()]


def checked_sources(first, additional, builder):
    if not isinstance(additional, list):
        raise ValueError("Expected a list of source revisions")
    key = inputs(first)
    for sha in [first, *additional]:
        subprocess.run(["git", "merge-base", "--is-ancestor", revision(sha), revision(builder)], check=True)
        if sha != first and inputs(sha) != key:
            raise ValueError(f"Refusing to reuse packages for a different application at {sha}")
    return list(dict.fromkeys([*additional, first]))


def api(repo, path, **payload):
    cmd = ["gh", "api", f"repos/{repo}/git/{path}"]
    if payload:
        cmd.extend(["--method", "POST", "--input", "-"])
    return json.loads(subprocess.run(cmd, input=json.dumps(payload) if payload else None, text=True,
                                     capture_output=True, check=True, timeout=45).stdout)


def remote_entries(tree):
    if tree.get("truncated"):
        raise ValueError("Incomplete GitHub preview tree")
    return {e["path"]: (e["mode"], e["type"], e["sha"]) for e in tree["tree"]}


def current_default(repo, branch):
    # A push checkout can force origin/main back to the triggering SHA.
    # Read the current branch ref without changing the tested checkout.
    name = "heads/" + branch
    ref = api(repo, "ref/" + quote(name))
    if ref["ref"] != "refs/" + name or ref["object"]["type"] != "commit":
        raise ValueError("Unexpected default branch reference")
    return revision(ref["object"]["sha"])


def release_target(repo, source, builder, default, existing=None):
    """Keep the original target whenever its workflow files match the default branch.

    GitHub's Actions token cannot release an outdated workflow definition.
    A rebuild instead tags the actual build inputs. Never change a branch,
    write workflow files or load an older revision's release scripts.
    """
    if existing == source:
        return source
    # A newer push can even arrive after checkout. Only read tree
    # metadata in this case. Never run code from the new branch tip.
    local = subprocess.run(["git", "cat-file", "-e", revision(default) + "^{commit}"],
                           stderr=subprocess.DEVNULL).returncode == 0
    if local:
        if existing is None:
            same = subprocess.run(["git", "diff", "--quiet", revision(source), default,
                                   "--", ".github/workflows"])
            if not same.returncode:
                return source
            if same.returncode != 1:
                same.check_returncode()
        base = entries(default)
    else:
        base_tree = revision(api(repo, "commits/" + default)["tree"]["sha"])
        base = remote_entries(api(repo, "trees/" + base_tree))
        if existing is None and base.get(".github") == entries(source).get(".github"):
            return source

    wanted = {**base, **entries(source, *APPLICATION), **entries(builder, "packaging")}
    if existing:
        # A retry can see a draft whose tag has not been created yet.
        actual = remote_entries(api(repo, "trees/" + revision(existing)))
        if actual != wanted:
            raise ValueError("Release target differs from the tested build inputs")
        return existing
    if wanted == base:
        return default
    if wanted == entries(builder):
        return builder

    # A genuinely different historical app needs an archive containing its
    # own source. Only the release tag will ever point at this snapshot.
    changes = [dict(path=p, mode=m, type=t, sha=s) for p, (m, t, s) in wanted.items()
               if base.get(p) != (m, t, s)]
    if local:
        base_tree = subprocess.check_output(["git", "rev-parse", default + "^{tree}"], text=True).strip()
    tree = api(repo, "trees", base_tree=base_tree, tree=changes)
    if remote_entries(tree) != wanted:
        raise ValueError("GitHub archive differs from the tested build inputs")
    result = api(repo, "commits", tree=revision(tree["sha"]), parents=[default],
                 message=f"MiFTP preview archive for {source}\n\nPackaged with {builder}")
    if result["tree"]["sha"] != tree["sha"]:
        raise ValueError("Unexpected preview archive commit")
    return revision(result["sha"])
