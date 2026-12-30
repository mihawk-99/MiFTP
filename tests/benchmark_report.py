#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
"""Compare two FTP clients in one or more raw benchmark logs.

Keep one invocation per file. For older logs, pass --runs to supply the
planned round count. Missing data never becomes a win or a zero time.
"""

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
from statistics import median
import sys


# Use requested settings for grouping. A failed CLI trial can have no
# calibration measurements. Keep it next to the other attempts it affects.
SETTINGS = (
    "case", "direction", "server", "server_sha256", "probe_rtt", "files", "size", "bytes", "workers",
    "link", "cc", "policy", "batch_folders", "no_time", "timeout", "trace", "subfolders",
    "verify", "filezilla_plain", "process_server", "scaled_server", "command_delay_ms", "populated",
    "nagle", "fixed_streams", "poll_ms", "restart_after", "sftp_rtt", "login_limit",
)
PROFILE = (
    "link_mbps", "downlink_mbps", "target_rtt_ms", "mtu", "fixed_tcp", "loss_pct",
    "jitter_ms", "correlation_pct", "seed", "downlink_seed", "queue_limit",
    "after_mib", "temporary_mbps", "duration_s",
)


def positive_int(number):
    return type(number) is int and number > 0


def read_rows(path):
    """Allow the desktop driver's text summaries and display diagnostics."""
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.lstrip().startswith("{"):
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict) or not isinstance(row.get("client"), str):
                    raise ValueError("expected a client record")
            except ValueError as exc:
                raise ValueError(f"{path}:{number}: {exc}") from exc
            yield row


def workload(row):
    if not positive_int(row.get("files")) or not positive_int(row.get("workers")):
        raise ValueError("missing or invalid file or worker count")
    if row.get("direction") not in ("upload", "download"):
        raise ValueError("missing or invalid direction")
    if "wine" in row and type(row["wine"]) is not bool:
        raise ValueError("invalid Wine flag")
    settings = {key: row[key] for key in SETTINGS if key in row}
    settings["platform"] = ("wine" if row["wine"] else "native") if "wine" in row else "unspecified"
    clocks = [key for key in ("ready_s", "wall_s", "queue_s") if key in row]
    if "case" in row:
        if len(clocks) != 1 or "elapsed_s" in row or type(row.get("bytes")) is not int or row["bytes"] < 0:
            raise ValueError("expected a timed transfer with exactly one desktop or CLI clock")
        settings.update(driver="performance", clock=clocks[0],
                        sequence="sequence_s" in row, compressed=bool(row.get("compressed_bytes")))
    else:
        if clocks or not positive_int(row.get("size")) or not row.get("link"):
            raise ValueError("missing CLI file size or link")
        settings.update(driver="ftp_clients", clock="elapsed_s")
    return settings


def eligibility(row, clock):
    if row.get("failed") or row.get("error"):
        return "failed"
    seconds = row.get(clock)
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
        return "invalid time"
    if not positive_int(row.get("verified")) or row["verified"] != row["files"]:
        return "unverified"
    if not positive_int(row.get("mtime")) or row["mtime"] != row["files"]:
        return "timestamps incomplete"
    return "verified"


def distribution(values):
    stats = dict(n=len(values), median_s=median(values))
    # The nearest-rank 95th percentile needs at least 20 trials to
    # distinguish the estimate from a single worst observation.
    if len(values) >= 20:
        stats["p95_s"] = sorted(values)[math.ceil(.95 * len(values)) - 1]
    return stats


def summarize(rows, names, settings, runs=None):
    clock = settings["clock"]
    counts = {name: Counter() for name in names}
    samples = defaultdict(list)
    by_run = {name: {} for name in names}
    profiles = {}
    measured = []
    issues = set()
    planned = set()
    if runs is not None:
        planned.add(runs)
    for row in rows:
        client = row["client"]
        category = eligibility(row, clock)
        counts[client][category] += 1
        if category != "verified":
            issues.add(f"{client} has {category} results")
        if category not in ("failed", "invalid time"):
            samples[client, category].append(row[clock])
        if "planned_runs" in row:
            if positive_int(row["planned_runs"]):
                planned.add(row["planned_runs"])
            else:
                issues.add("invalid planned round count")
        index = row.get("run")
        if not positive_int(index):
            issues.add("missing or invalid round number")
        elif index in by_run[client]:
            issues.add(f"duplicate round {index} for {client}")
        else:
            by_run[client][index] = row
        if category not in ("failed", "invalid time"):
            profile = {key: row[key] for key in PROFILE if key in row}
            profiles[json.dumps(profile, sort_keys=True)] = profile
            if "cc" in row and row["cc"] != row.get("fixed_tcp"):
                issues.add("TCP setting disagrees with calibration")
            if "target_rtt_ms" in row or "measured_rtt_ms" in row:
                target, actual = row.get("target_rtt_ms"), row.get("measured_rtt_ms")
                if not all(type(n) in (int, float) and 0 < n < 60000 for n in (target, actual)):
                    issues.add("missing or invalid latency calibration")
                else:
                    measured.append(actual)
                    # Keep out-of-band timings in the report without
                    # crediting them as wins. Allow clock and timer jitter
                    # on a LAN and the specified variation on lossy paths.
                    tolerance = max(.5, target / 10, 4 if row.get("loss_pct") else 0)
                    if abs(actual - target) > tolerance:
                        issues.add("measured latency outside comparison tolerance")
    if len(profiles) > 1:
        issues.add("link profiles differ")
        samples.clear()  # Even descriptive medians must not combine different links.
    if not planned:
        issues.add("planned round count unknown, supply --runs")
    elif len(planned) > 1:
        issues.add("planned round counts differ")
    else:
        expected, = planned
        for client, rounds in by_run.items():
            if len(rounds) != expected or max(rounds, default=0) != expected:
                issues.add(f"{client} has missing or unexpected rounds")
    result = dict(workload=settings, profiles=list(profiles.values()), planned_runs=sorted(planned), counts=counts,
                  times={client: {key: distribution(data) for (name, key), data in samples.items()
                                  if name == client} for client in names}, issues=sorted(issues))
    if measured:
        result["measured_rtt_ms"] = dict(minimum=min(measured), maximum=max(measured))
    if issues:
        return result
    base, candidate = (by_run[client] for client in names)
    pairs = [(base[i][clock], candidate[i][clock]) for i in sorted(base)]
    result["paired"] = dict(
        n=len(pairs), faster=sum(b < a for a, b in pairs), tied=sum(a == b for a, b in pairs),
        slower=sum(b > a for a, b in pairs),
        median_saved_s=median(a - b for a, b in pairs),
        median_saved_pct=median(100 * (a - b) / a for a, b in pairs),
    )
    return result


def compare(path, names, runs=None):
    """Never join equal run numbers from two independent invocations."""
    groups = defaultdict(list)
    for row in read_rows(path):
        if row["client"] in names:
            key = json.dumps(workload(row), sort_keys=True, allow_nan=False)
            groups[key].append(row)
    if not groups:
        raise ValueError(f"{path}: neither selected client found")
    return [dict(log=str(path), **summarize(rows, names, json.loads(key), runs))
            for key, rows in groups.items()]


def display(report):
    print(report["log"])
    if "measured_rtt_ms" in report:
        bounds = report["measured_rtt_ms"]
        print(f"  Measured RTT {bounds['minimum']:.3f}–{bounds['maximum']:.3f} ms")
    for settings in [report["workload"], *report["profiles"]]:
        if settings:
            print("  " + " ".join(f"{key}={val}" for key, val in settings.items()))
    for client, counts in report["counts"].items():
        for category, count in counts.items():
            time = report["times"][client].get(category)
            text = f"  {client}  {category}  n={count}"
            if time:
                text += f"  median={time['median_s']:.6f}s"
                if "p95_s" in time:
                    text += f"  p95={time['p95_s']:.6f}s"
            print(text)
    if report["issues"]:
        print("  No paired comparison. " + ". ".join(report["issues"]))
    else:
        pair = report["paired"]
        print(f"  Candidate faster={pair['faster']} tied={pair['tied']} slower={pair['slower']}"
              f"  median paired savings={pair['median_saved_s']:+.6f}s ({pair['median_saved_pct']:+.2f}%)")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, help="Baseline client basename in the log")
    parser.add_argument("--candidate", required=True, help="Candidate client basename in the log")
    parser.add_argument("--runs", type=int, help="Expected paired rounds per workload")
    parser.add_argument("--json", action="store_true", help="Emit a JSON report")
    parser.add_argument("logs", type=Path, nargs="+")
    args = parser.parse_args(argv)
    names = (args.baseline, args.candidate)
    if args.baseline == args.candidate or args.runs is not None and args.runs < 1:
        parser.error("Use distinct client names and a positive round count")
    try:
        reports = [report for path in args.logs for report in compare(path, names, args.runs)]
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(dict(baseline=names[0], candidate=names[1], reports=reports),
                         allow_nan=False, indent=2))
    else:
        print(f"Baseline {names[0]}     Candidate {names[1]}")
        for report in reports:
            display(report)
    return int(any(report["issues"] for report in reports))


if __name__ == "__main__":
    sys.exit(main())
