# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

"""Recover a failed push when GitHub never assigned its hosted runner."""

import json
import os
from pathlib import Path
import re
import subprocess


MAX_ATTEMPTS = 3
NO_RUNNER = "The job was not acquired by Runner of type hosted even after multiple attempts"


def eligible(run, repo):
    return (run.get("path") == ".github/workflows/prerelease.yml" and
            run.get("event") == "push" and run.get("status") == "completed" and
            run.get("conclusion") == "failure" and
            (run.get("head_repository") or {}).get("full_name") == repo and
            type(run.get("id")) is int and run["id"] > 0 and
            type(run.get("run_attempt")) is int and 1 <= run["run_attempt"] < MAX_ATTEMPTS and
            re.fullmatch("[0-9a-f]{40}", run.get("head_sha", "")) is not None)


def pages(path):
    return json.loads(subprocess.check_output(["gh", "api", "--paginate", "--slurp", path]))


def recover(event, repo):
    if not eligible(event, repo):
        return None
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
                    job.get("runner_id") or job.get("runner_name") or job.get("steps")):
                return None
            job_id = job["id"]
            notes = pages(f"{root}/check-runs/{job_id}/annotations?per_page=100")
            if not any(note["annotation_level"] == "failure" and note["message"].startswith(NO_RUNNER)
                       for items in notes for note in items):
                return None
            failed.append(job_id)
    if not failed:
        return None

    # Another attempt might already have started since the completion event.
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
