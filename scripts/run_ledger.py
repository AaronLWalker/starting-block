#!/usr/bin/env python3
"""The run ledger: what each unattended `run` did, kept outside the checkout so the next run (and the
scheduler that started it) can see it.

  backlog.py ledger start                      record that a run began; prints its id ($SB_RUN_ID if set)
  backlog.py ledger issue N RESULT             record an issue's progress in the current run: started,
                                               candidate, done, reviewed, stopped or failed (--ref,
                                               --reason); or held: put on hold without an attempt (not
                                               counted as one)
  backlog.py ledger end OUTCOME                record how the run ended and print its `RUN:` summary line
  backlog.py ledger status [--json]            per issue: last result, failures in a row, interrupted, retry
  backlog.py ledger outcome [--run ID]         print a run's `RUN:` line and exit with its outcome's code

Outcomes and the exit code `outcome` gives each (0 and 3 are success for a scheduler):

  worked         0  at least one issue was attempted and the run ended normally (a limit, nothing left)
  nothing-ready  3  no issue was ready, so nothing was attempted
  failed         4  the run stopped on failures: two `failed` in a row, or the checks went red after an
                    issue passed review
  baseline-red   5  the repo's checks were already failing before the first issue
  setup-error    6  the run's setup is broken (a dirty tree, a tool it needs missing or denied, a refused
                    push, no `--label` where one is needed); also when `outcome --run ID` finds no such
                    run (it never started)
  interrupted    7  the run started but never ended: killed by a budget, a timeout or a crash (derived; never
                    passed to `end`)

An issue's final result in a run is `done`, `reviewed` (passed review; the repo's closure policy leaves it
open), `stopped`, `failed` or `held`. Its `failed_streak` counts the runs in a row, most recent last, whose
final result for it was `failed` or that were interrupted while it was in progress; any other final result
resets it. `status`
reports `retry: false` once the streak reaches --fail-limit (default 2).

The ledger is a JSON Lines file, one record per line. It lives at --ledger, else $SB_RUN_LEDGER, else
`starting-block/run-ledger.jsonl` in the clone's git directory (`git rev-parse --git-common-dir`), which
git never shows as a change and every worktree of the clone shares. A path inside the working tree is
refused: it would dirty the tree the run checks.

Standard library only.
"""

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path

LEDGER_ENV = "SB_RUN_LEDGER"
RUN_ID_ENV = "SB_RUN_ID"
DEFAULT_NAME = Path("starting-block") / "run-ledger.jsonl"
VERSION = 1

OUTCOMES = {"worked": 0, "nothing-ready": 3, "failed": 4, "baseline-red": 5, "setup-error": 6,
            "interrupted": 7}
RESULTS = ("started", "candidate", "done", "reviewed", "stopped", "failed", "held")
FINAL = ("done", "reviewed", "stopped", "failed", "held")
COUNTS = ("attempted", "done", "reviewed", "stopped", "failed", "unfinished", "held")
DEFAULT_FAIL_LIMIT = 2
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@-]{0,99}$")
ISSUE_RE = re.compile(r"^#?0*(\d+)$")
REASON_MAX = 300


def now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def git(args, cwd=None):
    try:
        out = subprocess.run(["git"] + args, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                             errors="replace", check=True)
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def real(path):
    return Path(os.path.realpath(str(path)))


def inside(path, parent):
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def ledger_path(arg):
    """The ledger file: --ledger, else $SB_RUN_LEDGER, else in the git directory. Exits on a path that
    would land in the working tree."""
    given = arg or os.environ.get(LEDGER_ENV)
    if given:
        path = real(Path(os.path.expanduser(given)))
    else:
        common = git(["rev-parse", "--git-common-dir"])
        if not common:
            sys.exit("Not in a git repository, so there's no default ledger; pass --ledger PATH or set "
                     "${}.".format(LEDGER_ENV))
        path = real(Path.cwd() / common / DEFAULT_NAME)
    top = git(["rev-parse", "--show-toplevel"])
    if top:
        top = real(top)
        git_dirs = [real(Path.cwd() / d) for d in
                    filter(None, (git(["rev-parse", "--git-dir"]), git(["rev-parse", "--git-common-dir"])))]
        if inside(path, top) and not any(inside(path, d) for d in git_dirs):
            sys.exit("{} is inside the working tree {}; the ledger must live outside it (it would dirty the "
                     "tree a run checks). Use a path outside the checkout, or leave it unset for the "
                     "default in the git directory.".format(path, top))
    return path


def issue_key(value):
    m = ISSUE_RE.match(value.strip())
    if not m:
        raise argparse.ArgumentTypeError("`{}` isn't an issue number".format(value))
    return str(int(m.group(1)))


def one_line(text):
    text = " ".join((text or "").split())
    return text if len(text) <= REASON_MAX else text[:REASON_MAX - 3] + "..."


def read(path):
    """The ledger's records in order. A line that isn't a JSON object (e.g. cut short when a run was
    killed mid-write) is skipped with a warning."""
    records = []
    if not path.exists():
        return records
    with open(str(path), encoding="utf-8", errors="replace") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                rec = None
            if not isinstance(rec, dict) or not isinstance(rec.get("run"), str):
                print("warning: {} line {} isn't a ledger record; skipped".format(path, n), file=sys.stderr)
                continue
            records.append(rec)
    return records


def append(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)
    record = dict({"v": VERSION, "at": now()}, **record)
    line = json.dumps(record, ensure_ascii=False, sort_keys=True)
    with open(str(path), "a", encoding="utf-8", newline="\n") as f:
        f.write(line + "\n")
    return record


class Run:
    def __init__(self, run_id, started):
        self.id = run_id
        self.started = started
        self.end = None
        self.issues = {}  # issue -> last record for it in this run, the most recently recorded last

    def final(self, issue):
        """This run's final state for an issue: one of FINAL, or `unfinished` (it was started and never got
        a final result)."""
        result = self.issues[issue]["result"]
        return result if result in FINAL else "unfinished"

    def counts(self):
        counts = dict.fromkeys(COUNTS, 0)
        for issue in self.issues:
            final = self.final(issue)
            counts[final] += 1
            if final != "held":
                counts["attempted"] += 1
        return counts


def runs(records):
    """Runs in the order they started: run id -> Run."""
    out = {}
    for rec in records:
        event, run_id = rec.get("event"), rec["run"]
        if event == "start":
            out.setdefault(run_id, Run(run_id, rec.get("at")))
        elif run_id not in out:
            continue  # a record for a run whose start line was lost
        elif event == "issue" and rec.get("result") in RESULTS and isinstance(rec.get("issue"), str):
            run = out[run_id]
            run.issues.pop(rec["issue"], None)
            run.issues[rec["issue"]] = rec
        elif event == "end":
            out[run_id].end = rec
    return out


def outcome_of(run, latest):
    """A run's outcome: what `end` recorded; for a run with no end, `interrupted`, unless it's the latest
    run and `latest` says to call that `running`."""
    if run.end:
        return run.end.get("outcome", "setup-error")
    return latest if latest else "interrupted"


def summary_line(run, outcome, reason=None):
    c = run.counts()
    fields = " ".join("{}={}".format(k, c[k]) for k in COUNTS)
    if reason is None:
        reason = (run.end or {}).get("reason") or ("never ended: killed or crashed mid-run"
                                                   if outcome == "interrupted" else "")
    return "RUN: {} | {} | run={}{}".format(outcome, fields, run.id, " | " + reason if reason else "")


def current_run(all_runs, arg):
    """The run a call refers to: --run, else $SB_RUN_ID, else the latest started."""
    run_id = arg or os.environ.get(RUN_ID_ENV)
    if run_id:
        if run_id not in all_runs:
            sys.exit("No run `{}` in the ledger; record it with `ledger start` first.".format(run_id))
        return all_runs[run_id]
    if not all_runs:
        sys.exit("The ledger has no runs; record one with `ledger start` first.")
    return list(all_runs.values())[-1]


def issue_status(all_runs, fail_limit):
    """Per issue, from every run that touched it, oldest first."""
    order = list(all_runs.values())
    latest = order[-1] if order else None
    table = {}
    for run in order:
        for issue, rec in run.issues.items():
            final = run.final(issue)
            in_progress = final == "unfinished" and run is latest and not run.end
            if final == "unfinished" and not in_progress:
                final = "interrupted"
            entry = table.setdefault(issue, {"issue": issue, "failed_streak": 0, "runs": 0})
            entry["runs"] += 1
            if final in ("failed", "interrupted"):
                entry["failed_streak"] += 1
            elif final in FINAL:
                entry["failed_streak"] = 0
            entry.update(last="in-progress" if in_progress else final, at=rec.get("at"), run=run.id,
                         ref=rec.get("ref"), reason=rec.get("reason"), interrupted=final == "interrupted")
    for entry in table.values():
        entry["retry"] = entry["failed_streak"] < fail_limit
    return sorted(table.values(), key=lambda e: int(e["issue"]))


# ---- commands ---------------------------------------------------------------

def cmd_start(args):
    path = ledger_path(args.ledger)
    all_runs = runs(read(path))
    run_id = os.environ.get(RUN_ID_ENV) or "{}-{}".format(
        dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ"), os.urandom(2).hex())
    if not RUN_ID_RE.match(run_id):
        sys.exit("Run id `{}` must be letters, digits and `._:@-`, at most 100 characters.".format(run_id))
    if run_id in all_runs:
        sys.exit("Run `{}` is already in the ledger; give each run its own ${}.".format(run_id, RUN_ID_ENV))
    record = {"event": "start", "run": run_id}
    if args.note:
        record["note"] = one_line(args.note)
    append(path, record)
    print(run_id)
    return 0


def cmd_issue(args):
    path = ledger_path(args.ledger)
    run = current_run(runs(read(path)), args.run)
    if run.end:
        sys.exit("Run `{}` has already ended ({}).".format(run.id, run.end.get("outcome")))
    record = {"event": "issue", "run": run.id, "issue": args.number, "result": args.result}
    if args.ref:
        record["ref"] = one_line(args.ref)
    if args.reason:
        record["reason"] = one_line(args.reason)
    append(path, record)
    print("Recorded #{} {} in run {}".format(args.number, args.result, run.id))
    return 0


def cmd_end(args):
    path = ledger_path(args.ledger)
    run = current_run(runs(read(path)), args.run)
    if run.end:
        sys.exit("Run `{}` has already ended ({}).".format(run.id, run.end.get("outcome")))
    attempted = run.counts()["attempted"]
    if args.outcome == "nothing-ready" and attempted:
        sys.exit("{} issue(s) were attempted in run `{}`, so it isn't `nothing-ready`; use `worked` (or what "
                 "stopped it).".format(attempted, run.id))
    if args.outcome == "worked" and not attempted:
        sys.exit("No issue was attempted in run `{}`, so it isn't `worked`; use `nothing-ready` (or what "
                 "stopped it).".format(run.id))
    reason = one_line(args.reason) if args.reason else ""
    record = {"event": "end", "run": run.id, "outcome": args.outcome}
    record.update(run.counts())
    if reason:
        record["reason"] = reason
    append(path, record)
    print(summary_line(run, args.outcome, reason))
    return 0


def cmd_status(args):
    path = ledger_path(args.ledger)
    all_runs = runs(read(path))
    issues = issue_status(all_runs, args.fail_limit)
    recent = list(all_runs.values())[-5:][::-1]
    latest = recent[0] if recent else None
    run_rows = []
    for run in recent:
        row = {"run": run.id, "started": run.started, "outcome": outcome_of(run, "running" if run is latest else None),
               "ended": (run.end or {}).get("at")}
        row.update(run.counts())
        run_rows.append(row)
    if args.json:
        print(json.dumps({"ledger": str(path), "fail_limit": args.fail_limit, "runs": run_rows,
                          "issues": issues}, indent=2))
        return 0
    print("Ledger: {}".format(path))
    if not run_rows:
        print("No runs recorded.")
        return 0
    for row in run_rows:
        print("run {}  {}  {}  {}".format(row["run"], row["started"], row["outcome"],
                                          " ".join("{}={}".format(k, row[k]) for k in COUNTS)))
    for e in issues:
        print("#{:<5} {:<12} failed in a row: {}  retry: {}  {}{}".format(
            e["issue"], e["last"], e["failed_streak"], "yes" if e["retry"] else "no", e["at"] or "",
            "  " + e["reason"] if e["reason"] else ""))
    return 0


def cmd_outcome(args):
    path = ledger_path(args.ledger)
    all_runs = runs(read(path))
    run_id = args.run or os.environ.get(RUN_ID_ENV)
    if run_id and run_id not in all_runs or not all_runs:
        print("RUN: setup-error | {} | run={} | no such run in {}: the run never started (login, plugin, "
              "permissions?)".format(" ".join(k + "=0" for k in COUNTS), run_id or "-", path))
        return OUTCOMES["setup-error"]
    run = all_runs[run_id] if run_id else list(all_runs.values())[-1]
    outcome = outcome_of(run, None)
    print(summary_line(run, outcome))
    return OUTCOMES.get(outcome, OUTCOMES["setup-error"])


def fail_limit(value):
    try:
        n = int(value)
    except ValueError:
        n = 0
    if n < 1:
        raise argparse.ArgumentTypeError("--fail-limit must be a whole number of at least 1")
    return n


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--ledger", metavar="PATH",
                        help="the ledger file (default: ${}, else starting-block/run-ledger.jsonl in the git "
                             "directory)".format(LEDGER_ENV))
    ap = argparse.ArgumentParser(prog="backlog.py ledger", description=__doc__.rsplit("\n\nStandard", 1)[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("start", parents=[common], help="record that a run began; prints its id")
    p.add_argument("--note", help="a line to keep with the run (e.g. its arguments)")

    p = sub.add_parser("issue", parents=[common], help="record an issue's progress in the current run")
    p.add_argument("number", type=issue_key)
    p.add_argument("result", choices=RESULTS)
    p.add_argument("--ref", help="the commit, PR URL or start hash")
    p.add_argument("--reason", help="one line")
    p.add_argument("--run", help="the run (default: ${}, else the latest started)".format(RUN_ID_ENV))

    p = sub.add_parser("end", parents=[common], help="record how the run ended; prints its RUN: line")
    p.add_argument("outcome", choices=[o for o in OUTCOMES if o != "interrupted"])
    p.add_argument("--reason", help="one line: what stopped the run")
    p.add_argument("--run", help="the run (default: ${}, else the latest started)".format(RUN_ID_ENV))

    p = sub.add_parser("status", parents=[common], help="per issue: last result, failures in a row, retry")
    p.add_argument("--fail-limit", type=fail_limit, default=DEFAULT_FAIL_LIMIT,
                   help="failed or interrupted runs in a row after which an issue isn't retried (default 2)")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("outcome", parents=[common], help="print a run's RUN: line; exit with its outcome's code")
    p.add_argument("--run", help="the run (default: ${}, else the latest started)".format(RUN_ID_ENV))

    args = ap.parse_args(argv)
    return {"start": cmd_start, "issue": cmd_issue, "end": cmd_end, "status": cmd_status,
            "outcome": cmd_outcome}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
