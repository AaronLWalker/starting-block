#!/bin/sh
# One firing of the backlog run in a dedicated worktree, for backlog-run.service (a systemd user unit).
# (Template from the Starting Block plugin's `run` skill. Setup: see the comments in backlog-run.service.)
#
#   backlog-run.sh run       reset the worktree, run /starting-block:run, keep the report, run the success hook
#   backlog-run.sh dry-run   reset the worktree and show what `run` would start, without starting Claude
#   backlog-run.sh failed    the failure hook; backlog-run-failure.service runs it through OnFailure=
#
# Settings come from backlog-run.env (sh syntax), next to this script unless $BACKLOG_RUN_CONFIG names one.
# Exit status: 0 when the run ended (an issue done, stopped or held, or nothing ready); 1 when it failed
# (setup error, claude failed or timed out, an empty report, or a report line matching FAIL_PATTERN).
set -u

die() {
    echo "backlog-run: $*" >&2
    if [ -n "${REPORT:-}" ]; then echo "backlog-run: $*" >> "$REPORT"; fi
    exit 1
}

CONFIG=${BACKLOG_RUN_CONFIG:-$(dirname "$0")/backlog-run.env}
if [ -f "$CONFIG" ]; then
    . "$CONFIG" || die "can't read $CONFIG"
fi
REMOTE=${REMOTE:-origin}
BRANCH=${BRANCH:-}
RUN_ARGS=${RUN_ARGS:---max 3}
ALLOWED_TOOLS=${ALLOWED_TOOLS:-Bash,Read,Write,Edit,Glob,Grep,Skill,Agent,TodoWrite}
DISALLOWED_TOOLS=${DISALLOWED_TOOLS:-}
MAX_BUDGET_USD=${MAX_BUDGET_USD:-}
FAIL_PATTERN=${FAIL_PATTERN:-}
ON_SUCCESS=${ON_SUCCESS:-}
ON_FAILURE=${ON_FAILURE:-}
CLAUDE=${CLAUDE:-claude}
STATE_DIR=${STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/backlog-run}
STAMP=$(date +%Y%m%dT%H%M%S)
REPORT=

# Run a hook command with the report's path (and, for success, whether the last firing had failed).
hook() {
    [ -n "$1" ] || return 0
    BACKLOG_RUN_REPORT=$2 BACKLOG_RUN_RECOVERED=$3 sh -c "$1" \
        || echo "backlog-run: warning: the $4 hook exited $?" >&2
}

# A clean, detached default branch, as `run` needs for its baseline. Ignored files (dependencies, caches)
# stay; anything else a previous firing left (a killed run's edits) is discarded, and commits it made on
# the detached HEAD (local mode) are kept on a backlog-run/<time> branch first.
reset_worktree() {
    [ -n "${WORKTREE:-}" ] || die "set WORKTREE in $CONFIG"
    cd "$WORKTREE" 2>/dev/null || die "WORKTREE $WORKTREE doesn't exist"
    git rev-parse --git-dir > /dev/null 2>&1 || die "WORKTREE $WORKTREE isn't a git checkout"
    git fetch --quiet --prune "$REMOTE" || die "git fetch $REMOTE failed"
    if [ -z "$BRANCH" ]; then
        BRANCH=$(git symbolic-ref --quiet --short "refs/remotes/$REMOTE/HEAD" 2>/dev/null)
        BRANCH=${BRANCH#"$REMOTE"/}
        [ -n "$BRANCH" ] || die "can't tell $REMOTE's default branch; set BRANCH in $CONFIG"
    fi
    target=$REMOTE/$BRANCH
    git rev-parse --quiet --verify "$target^{commit}" > /dev/null || die "no branch $target"
    if [ -n "$(git rev-list -n 1 "$target..HEAD" 2>/dev/null)" ] \
            && [ -z "$(git for-each-ref --count=1 --contains HEAD refs/heads refs/remotes)" ]; then
        git branch "backlog-run/$STAMP" HEAD || die "can't keep the previous firing's commits"
        echo "backlog-run: kept the previous firing's commits on branch backlog-run/$STAMP" >&2
    fi
    left=$(git status --porcelain)
    if [ -n "$left" ]; then
        printf 'backlog-run: discarding what the previous firing left:\n%s\n' "$left" >&2
    fi
    git checkout --quiet --force --detach "$target" || die "can't check out $target"
    git reset --quiet --hard "$target" || die "git reset failed"
    git clean -ffdq || die "git clean failed"
    left=$(git status --porcelain)
    [ -z "$left" ] || die "the worktree isn't clean after the reset: $left"
}

claude_command() {
    command -v "$CLAUDE" > /dev/null 2>&1 || die "can't find $CLAUDE on PATH ($PATH); set PATH or CLAUDE in $CONFIG"
    set -- "$CLAUDE" -p "/starting-block:run $RUN_ARGS" --permission-mode acceptEdits \
        --allowedTools "$ALLOWED_TOOLS"
    if [ -n "$DISALLOWED_TOOLS" ]; then set -- "$@" --disallowedTools "$DISALLOWED_TOOLS"; fi
    if [ -n "$MAX_BUDGET_USD" ]; then set -- "$@" --max-budget-usd "$MAX_BUDGET_USD"; fi
    if [ -n "${DRY:-}" ]; then set -- echo "would run:" "$@"; fi
    "$@"
}

case "${1:-}" in
dry-run)
    reset_worktree
    echo "git status --porcelain in $WORKTREE: [$(git status --porcelain)]"
    DRY=1 claude_command
    ;;
run)
    rm -f "$STATE_DIR/current-report"   # so a failure before the new report exists doesn't send an old one
    mkdir -p "$STATE_DIR/reports" || die "can't create $STATE_DIR"
    REPORT=$STATE_DIR/reports/$STAMP.md
    : > "$REPORT"
    printf '%s\n' "$REPORT" > "$STATE_DIR/current-report"
    reset_worktree
    claude_command > "$REPORT"
    code=$?
    cat "$REPORT"
    [ "$code" -eq 0 ] || die "claude exited $code"
    grep -q '[^[:space:]]' "$REPORT" || die "claude wrote no report"
    if [ -n "$FAIL_PATTERN" ] && grep -Eq -- "$FAIL_PATTERN" "$REPORT"; then
        die "the report matches FAIL_PATTERN"
    fi
    recovered=0
    if [ -f "$STATE_DIR/failed" ]; then
        recovered=1
        rm -f "$STATE_DIR/failed"
    fi
    hook "$ON_SUCCESS" "$REPORT" "$recovered" success
    ;;
failed)
    mkdir -p "$STATE_DIR" || die "can't create $STATE_DIR"
    date > "$STATE_DIR/failed"
    report=
    if [ -f "$STATE_DIR/current-report" ]; then report=$(cat "$STATE_DIR/current-report"); fi
    hook "$ON_FAILURE" "$report" 0 failure
    ;;
*)
    echo "usage: $0 run | dry-run | failed" >&2
    exit 2
    ;;
esac
