#!/usr/bin/env python3
"""GitHub Issues as the backlog: the same JSON shape as `backlog.py list --json`.

  backlog.py github list [--status open|closed|all] [--label NAME] [--reachable NAME] [--repo OWNER/NAME] [--json]
  backlog.py github from-json FILE [--status ...] [--label NAME] [--reachable NAME] [--json]

--label keeps only issues carrying that label. On a public repo anyone can open an issue, but only
people with triage rights can label one, so an unattended run should work only labelled issues. A label
doesn't fix the text it approved, though: the issue's author can edit the body after it's applied. So
with --label, an issue whose author isn't the repo's owner, a member or a collaborator (GitHub's
author_association) is reported `untrusted` and isn't `ready`; a maintainer opens their own copy instead.
--reachable NAME (repeatable, or comma-separated) adds a place this call can work in, besides "repo".

`list` reads the issues through the gh CLI's REST calls (`gh api`; installed and logged in). Without gh,
fetch the issues another way (e.g. the GitHub MCP tools), save them as a JSON list, and pass the file to
`from-json` ("-" reads stdin). Both the REST names (created_at, html_url) and gh's GraphQL names
(createdAt, url) are accepted.

Fields read from each issue: number, title, body, state, labels, assignees, created/closed dates, url,
author and author_association.
They map onto the file format like this:

  priority   a label P1, P2 or P3 (also "priority: P1", "priority/p1"), else a "Priority: P1" line in the body
  runs_on    a label "runs-on:<place>" (any case), one per place
  hold       "on-hold label" when the issue has an "on-hold" label, else null
  area       every other label, minus an "area:" prefix
  owner      the first assignee
  depends    "Depends on #12" or "Blocked by #12, #14" lines in the body
  sections   `## ` headings in the body: Done when, Needs <someone> (a checklist), and so on
  observe    an `## Observe` section: its "after YYYY-MM-DD" date, or "" (observe_due says whether it's due)
  investigate  true with an `## Investigate` section (the cause isn't known yet)
  scope      backticked paths on the `Paths:` line of a `## Scope` section

`unreachable` lists the runs_on places not reachable. An issue is `ready` when it's open, has a non-empty
Done when, no open depends, no unticked Needs, no hold, no Observe or Investigate section, nothing
unreachable, and (with --label) a trusted author.

Standard library only.
"""

import argparse
import datetime as dt
import json
import re
import subprocess
import sys

__version__ = "0.5.0"

PRIORITIES = ("P1", "P2", "P3")
PRIORITY_LABEL = re.compile(r"(?i)^(?:priority\s*[:/ -]\s*)?(p[123])$")
RUNS_ON_LABEL = re.compile(r"(?i)^runs-on\s*:\s*(\S.*)$")
HOLD_LABEL = "on-hold"
DEPENDS_LINE = re.compile(r"(?im)^\W*(?:depends on|blocked by)\b(.*)$")
DONE_RE = re.compile(r"^(done when|close when|acceptance( criteria)?)\b", re.I)
STEP_RE = re.compile(r"\s*(?:[-*]|\d+[.)])\s")
TICKED_RE = re.compile(r"\s*(?:[-*]|\d+[.)])\s+\[[xX]\]")
PRIORITY_LINE = re.compile(r"(?im)^\W*priority\W*\s*(p[123])\b")
OBSERVE_AFTER_RE = re.compile(r"(?i)\bafter\s+(\d{4}-\d{2}-\d{2})\b")
PATHS_LINE_RE = re.compile(r"(?i)^\W*paths\W*:")
TRUSTED = ("OWNER", "MEMBER", "COLLABORATOR")
GH_JQ = (".[] | select(.pull_request == null) | {number, title, body, state, created_at, closed_at, html_url,"
         " author_association, user: {login: .user.login}, labels: [.labels[].name],"
         " assignees: [.assignees[].login]}")


def sections_of(body):
    """Return [(heading, [lines])] for each `## ` heading in a Markdown body."""
    out = []
    for line in (body or "").replace("\r\n", "\n").splitlines():
        if line.startswith("## "):
            out.append((line[3:].strip(), []))
        elif out:
            out[-1][1].append(line)
    return out


def unticked_needs(sections):
    """`## Needs ...` sections that still have steps to do (done once every step is `- [x]`)."""
    names = []
    for name, lines in sections:
        if name.lower().startswith("needs"):
            steps = [l for l in lines if STEP_RE.match(l)]
            if not steps or not all(TICKED_RE.match(l) for l in steps):
                names.append(name)
    return names


def section_lines(sections, prefix):
    """Lines of every section whose heading starts with `prefix` (any case), or None if there's none."""
    found = [lines for name, lines in sections if name.lower().startswith(prefix)]
    return None if not found else [l for lines in found for l in lines]


def observe_after(lines):
    """For an `## Observe` section's lines: its "after YYYY-MM-DD" date, "" if it names none, None if no section."""
    if lines is None:
        return None
    m = OBSERVE_AFTER_RE.search("\n".join(lines))
    if not m:
        return ""
    try:
        dt.date(*map(int, m.group(1).split("-")))
    except ValueError:
        return ""
    return m.group(1)


def scope_paths(lines):
    paths = []
    for line in lines or []:
        if PATHS_LINE_RE.match(line):
            paths += [p.strip() for p in re.findall(r"`([^`]+)`", line) if p.strip()]
    return paths


def has_content(lines):
    """True when a section's lines hold more than blanks and bare list markers (`-`, `- [ ]`)."""
    return any(re.sub(r"^(?:[-*+]|\d+[.)])?\s*(?:\[[ xX]\])?", "", l.strip()).strip() for l in lines)


def author_of(it):
    """(login, association) of an issue's author, from REST (user, author_association) or gh's GraphQL names."""
    user = it.get("user") or it.get("author") or {}
    login = user.get("login") if isinstance(user, dict) else str(user)
    assoc = it.get("author_association") or it.get("authorAssociation") or ""
    return login or "", assoc.upper()


def reachable_places(values):
    """"repo" plus each --reachable value (comma-separated lists too)."""
    places = ["repo"]
    for value in values or []:
        places += [v.strip() for v in re.split(r"[,\s]+", value) if v.strip()]
    return places


def normalize(raw, reachable=("repo",)):
    """Map gh/GitHub API issue dicts onto the dicts `backlog.py list --json` prints."""
    have = {r.lower() for r in reachable} | {"repo"}
    issues = []
    for it in raw:
        labels = [(l.get("name") if isinstance(l, dict) else str(l)) or "" for l in it.get("labels") or []]
        priority, areas, runs_on, hold = "", [], [], None
        for name in labels:
            m = PRIORITY_LABEL.match(name.strip())
            place = RUNS_ON_LABEL.match(name.strip())
            if m:
                priority = priority or m.group(1).upper()
            elif place:
                if place.group(1).strip() not in runs_on:
                    runs_on.append(place.group(1).strip())
            elif name.strip().lower() == HOLD_LABEL:
                hold = "on-hold label"
            else:
                areas.append(re.sub(r"(?i)^area\s*[:/]\s*", "", name.strip()))
        body = it.get("body") or ""
        if not priority:
            m = PRIORITY_LINE.search(body)
            priority = m.group(1).upper() if m else ""
        depends = []
        for m in DEPENDS_LINE.finditer(body):
            depends += ["#" + n for n in re.findall(r"#(\d+)", m.group(1)) if "#" + n not in depends]
        secs = sections_of(body)
        assignees = it.get("assignees") or []
        created = it.get("createdAt") or it.get("created_at") or ""
        closed = it.get("closedAt") or it.get("closed_at") or ""
        state = (it.get("state") or "").lower()
        observe = observe_after(section_lines(secs, "observe"))
        login, assoc = author_of(it)
        unreachable = [r for r in runs_on if r.lower() not in have]
        issues.append({
            "number": "#{}".format(it["number"]),
            "file": it.get("html_url") or it.get("url") or "",
            "title": it.get("title") or "",
            "status": "closed" if state == "closed" else "open",
            "priority": priority,
            "area": areas,
            "labels": labels,
            "opened": created[:10] or None,
            "closed": closed[:10] or None,
            "depends": depends,
            "owner": (assignees[0].get("login") if isinstance(assignees[0], dict) else assignees[0]) if assignees else None,
            "sections": [name for name, _ in secs],
            "needs_human": unticked_needs(secs),
            "runs_on": runs_on,
            "unreachable": unreachable,
            "hold": hold,
            "observe": observe,
            "observe_due": observe is not None and not unreachable
                           and (not observe or observe <= dt.date.today().isoformat()),
            "investigate": section_lines(secs, "investigat") is not None,
            "scope": scope_paths(section_lines(secs, "scope")),
            "author": login or None,
            "author_association": assoc or None,
            "untrusted": None,
            "_has_done_when": any(DONE_RE.match(name) and has_content(lines) for name, lines in secs),
        })
    state = {i["number"]: i["status"] for i in issues}
    for i in issues:
        i["open_depends"] = [d for d in i["depends"] if state.get(d) == "open"]
        i["ready"] = (i["status"] == "open" and i.pop("_has_done_when") and not i["open_depends"]
                      and not i["needs_human"] and not i["unreachable"] and not i["hold"]
                      and i["observe"] is None and not i["investigate"])
        i.pop("_has_done_when", None)
    return issues


def select(issues, status, label=None):
    """Issues with `status` (and `label`), sorted. With a label, an untrusted author's issue isn't ready."""
    sel = [i for i in issues if (status == "all" or i["status"] == status)
           and (not label or label.lower() in (l.lower() for l in i["labels"]))]
    if label:
        for i in sel:
            if i["author_association"] not in TRUSTED:
                i["untrusted"] = "opened by {} ({}), who can edit it after it's labelled".format(
                    i["author"] or "an unknown author", (i["author_association"] or "association unknown").lower())
                i["ready"] = False
    sel.sort(key=lambda i: (PRIORITIES.index(i["priority"]) if i["priority"] in PRIORITIES else 9,
                            int(i["number"].lstrip("#"))))
    return sel


def fetch(repo):
    # REST rather than `gh issue list`, which needs GraphQL (not available everywhere).
    path = "repos/{}/issues?state=all&per_page=100".format(repo or "{owner}/{repo}")
    cmd = ["gh", "api", path, "--paginate", "--jq", GH_JQ]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError:
        sys.exit("The gh CLI isn't installed. Fetch the issues another way and use `github from-json`.")
    if out.returncode != 0:
        sys.exit("gh failed: {}\n(Is it logged in? `gh auth status`.) Or fetch the issues another way and use "
                 "`github from-json`.".format(out.stderr.strip()))
    return [json.loads(line) for line in out.stdout.splitlines() if line.strip()]


def show(issues, as_json):
    if as_json:
        print(json.dumps(issues, indent=2))
        return
    for i in issues:
        flags = []
        if i["open_depends"]:
            flags.append("blocked by " + ", ".join(i["open_depends"]))
        if i["needs_human"]:
            flags.append("needs a person")
        if i["unreachable"]:
            flags.append("runs on " + ", ".join(i["unreachable"]))
        if i["hold"]:
            flags.append("on hold: " + i["hold"])
        if i["observe"] is not None:
            flags.append("observing" + (", due" if i["observe_due"] else " until " + i["observe"]))
        if i["investigate"]:
            flags.append("investigating")
        if i["untrusted"]:
            flags.append("untrusted: " + i["untrusted"])
        if i["status"] == "open" and not i["ready"] and not flags:
            flags.append("no 'Done when'")
        if not i["priority"]:
            flags.append("no priority label")
        print("{:>5}  {:2}  {:6}  {}{}".format(i["number"], i["priority"] or "--", i["status"], i["title"],
                                               "  [" + "; ".join(flags) + "]" if flags else ""))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="backlog.py github", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("list", "from-json"):
        p = sub.add_parser(name)
        if name == "from-json":
            p.add_argument("file", help="JSON list of issues, or - for stdin")
        else:
            p.add_argument("--repo", help="OWNER/NAME (default: the current repo)")
        p.add_argument("--status", default="open", choices=("open", "closed", "all"))
        p.add_argument("--label", help="only issues with this label (an unattended run's trust gate)")
        p.add_argument("--reachable", action="append", metavar="NAME",
                       help="a runs-on place this call can work in, besides repo (repeatable, or comma-separated)")
        p.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "list":
        raw = fetch(args.repo)
    else:
        f = sys.stdin if args.file == "-" else open(args.file, encoding="utf-8")
        with f:
            raw = json.load(f)
    show(select(normalize(raw, reachable_places(args.reachable)), args.status, args.label), args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
