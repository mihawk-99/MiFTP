# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Recognize an unavailable hosted runner or an interrupted preview publication."""

import json
import os
from pathlib import Path
import re
import subprocess


MAX_ATTEMPTS = 5
NO_RUNNER = "The job was not acquired by Runner of type hosted even after multiple attempts"


def push_attempt(run, repo, attempts):
    return (run.get("path") == ".github/workflows/prerelease.yml" and
            run.get("event") == "push" and
            (run.get("head_repository") or {}).get("full_name") == repo and
            type(run.get("id")) is int and run["id"] > 0 and
            type(run.get("run_attempt")) is int and run["run_attempt"] in attempts and
            re.fullmatch("[0-9a-f]{40}", run.get("head_sha", "")) is not None)


def eligible(run, repo, *, exhausted=False):
    attempts = (MAX_ATTEMPTS,) if exhausted else range(1, MAX_ATTEMPTS)
    return (run.get("status") == "completed" and run.get("conclusion") == "failure" and
            push_attempt(run, repo, attempts))


def pages(path):
    return json.loads(subprocess.check_output(["gh", "api", "--paginate", "--slurp", path], timeout=20))


def unassigned_jobs(event, repo):
    run = event["id"]
    attempt = event["run_attempt"]
    root = f"repos/{repo}"
    base = f"{root}/actions/runs/{run}"
    failed = []
    for page in pages(f"{base}/attempts/{attempt}/jobs?per_page=100"):
        for job in page["jobs"]:
            if job["conclusion"] in ("success", "skipped"):
                continue
            # No step ran. Require GitHub's own capacity error as well.
            if (job["run_id"] != run or job["status"] != "completed" or
                    job["conclusion"] not in ("failure", "cancelled") or
                    job.get("run_attempt", attempt) != attempt or
                    not {"runner_id", "runner_name", "steps"} <= job.keys() or
                    job["runner_id"] or job["runner_name"] or job["steps"] != []):
                return None
            job_id = job["id"]
            notes = pages(f"{root}/check-runs/{job_id}/annotations?per_page=100")
            if not any(note["annotation_level"] == "failure" and note["message"].startswith(NO_RUNNER)
                       for items in notes for note in items):
                return None
            failed.append(job_id)
    return failed


def missed_publication(run, repo, head, *, concurrent=None):
    """Rebuild a historical source once after its publisher was corrected."""
    if not (eligible(run, repo) or eligible(run, repo, exhausted=True)):
        return None
    previous = run["head_sha"]
    if (subprocess.run(["git", "merge-base", "--is-ancestor", previous, head]).returncode or
            subprocess.run(["git", "diff", "--quiet", previous, head, "--",
                            "packaging/prerelease.py", "packaging/preview_source.py"]).returncode != 1):
        return None
    path = f"repos/{repo}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?per_page=100"
    jobs = [job for page in pages(path) for job in page["jobs"]]
    failed = [job for job in jobs if job["conclusion"] not in ("success", "skipped")]
    if len(failed) != 1:
        return None
    job = failed[0]
    match = re.fullmatch(r"preview \(([0-9a-f]{40})\) / publish", job["name"])
    if (not match or job["run_id"] != run["id"] or job["conclusion"] != "failure" or
            not any(s["name"] == "Validate all eight files and publish this revision" and
                    s["conclusion"] == "failure" for s in job.get("steps", []))):
        return None
    source = match[1]
    # A second main push can update workflows while a slow native job
    # is queued. In that case the failed build was for its own tip.
    other = previous
    if source == previous:
        if not concurrent or concurrent == previous:
            return None
        other = concurrent
    prefix = f"preview ({source}) / "
    passed = [j["name"][len(prefix):].split(" ")[0] for j in jobs if j["name"].startswith(prefix)
              and j["run_id"] == run["id"] and j["conclusion"] == "success"]
    if (passed.count("linux") != 2 or passed.count("windows") != 2 or passed.count("macos") != 1 or
            subprocess.run(["git", "merge-base", "--is-ancestor", source, other]).returncode or
            subprocess.run(["git", "diff", "--quiet", source, other, "--", ".github/workflows"]).returncode != 1 or
            subprocess.check_output(["git", "tag", "--list", "preview-" + source, "v*-preview.*.g" + source])):
        return None
    return source


def missed_package(run, repo, head):
    """Share a fresh build after fixing the launcher for the exact same app."""
    if not push_attempt(run, repo, range(1, MAX_ATTEMPTS + 1)):
        return None
    # A failed platform blocks publication even while another runner is queued.
    if (run.get("status"), run.get("conclusion")) not in (
            ("completed", "failure"), ("queued", None), ("in_progress", None)):
        return None
    prior = run["head_sha"]
    if (prior == head or subprocess.run(["git", "merge-base", "--is-ancestor", prior, head]).returncode or
            subprocess.run(["git", "diff", "--quiet", prior, head, "--", "packaging/portable.c"]).returncode != 1 or
            subprocess.check_output(["git", "tag", "--list", "preview-" + prior, "v*-preview.*.g" + prior])):
        return None
    # The runner-recovery workflow checks out only this file, so load the
    # build grouping logic only during source selection in the full checkout.
    from preview_source import inputs
    if inputs(prior) != inputs(head):
        return None
    path = f"repos/{repo}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?per_page=100"
    jobs = [job for page in pages(path) for job in page["jobs"]]
    if any(job["conclusion"] not in (None, "skipped", "success", "failure") for job in jobs):
        return None
    for job in jobs:
        if (job["run_id"] == run["id"] and job["status"] == "completed" and job["conclusion"] == "failure"
                and job["name"].startswith(f"preview ({prior}) / windows (")
                and any(s["name"] == "Link and test the one-file Windows app" and s["conclusion"] == "failure"
                        for s in job.get("steps", []))):
            return prior
    return None


def missed_push(repo, current_id, head):
    """Retry one missed main preview once on the first push after an outage."""
    path = f"repos/{repo}/actions/workflows/prerelease.yml/runs?branch=main&event=push&per_page=10"
    recent = json.loads(subprocess.check_output(["gh", "api", path], timeout=20))["workflow_runs"]
    pushes = sorted((run for run in recent if run["id"] <= current_id and run["head_branch"] == "main"),
                    key=lambda run: run["id"], reverse=True)
    if len(pushes) < 2 or pushes[0]["id"] != current_id or pushes[0]["head_sha"] != head:
        return None
    # Only the first push after the outage can claim it. A later build or
    # test failure must not make us repeat this work on every future push.
    for run in pushes[1:]:
        if not (eligible(run, repo, exhausted=True) and
                pushes[1]["created_at"] < run["updated_at"] <= pushes[0]["created_at"]):
            continue
        sha = run["head_sha"]
        # A runner shortage can clear without any change in the build
        # recipe. The time window above prevents endless recovery attempts.
        if (sha == head or subprocess.run(["git", "merge-base", "--is-ancestor", sha, head]).returncode or
                subprocess.check_output(["git", "tag", "--list", "preview-" + sha, "v*-preview.*.g" + sha])):
            continue
        if all(unassigned_jobs(dict(run, run_attempt=n), repo) for n in range(1, MAX_ATTEMPTS + 1)):
            return sha
    # The first main push after a failed publication may repair one
    # overlapped build. Limit this to runs that ended after the newer
    # workflow landed. Never consume artifacts from the failed run.
    for run in pushes[2:]:
        if pushes[1]["created_at"] < run["updated_at"] <= pushes[0]["created_at"]:
            missing = missed_publication(run, repo, head, concurrent=pushes[1]["head_sha"])
            if missing:
                return missing
    # Only the immediately preceding push qualifies for other repairs.
    return missed_package(pushes[1], repo, head) or missed_publication(pushes[1], repo, head)


def recover(event, repo):
    if not eligible(event, repo):
        return None
    failed = unassigned_jobs(event, repo)
    if not failed:
        return None

    # Another attempt might already have started since the completion event.
    run = event["id"]
    attempt = event["run_attempt"]
    root = f"repos/{repo}"
    base = f"{root}/actions/runs/{run}"
    current = json.loads(subprocess.check_output(["gh", "api", base]))
    if not eligible(current, repo) or any(current[key] != event[key] for key in ("id", "run_attempt", "head_sha")):
        return None
    # GitHub retains completed artifacts and reruns the dependent jobs,
    # including the full eight-file check. Never publish from this script.
    endpoint = (f"{root}/actions/jobs/{failed[0]}/rerun" if len(failed) == 1
                else f"{base}/rerun-failed-jobs")
    subprocess.run(["gh", "api", "--method", "POST", endpoint], check=True)
    return f"Requested preview attempt {attempt + 1} for {len(failed)} unavailable hosted job(s)."


if __name__ == "__main__":
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    print(recover(event["workflow_run"], os.environ["GITHUB_REPOSITORY"]) or
          "No automatic retry. Check build results in the original run.")
