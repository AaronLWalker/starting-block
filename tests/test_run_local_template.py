import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

LOCAL = Path(__file__).resolve().parent.parent / "skills/run/templates/local"
SCRIPT = LOCAL / "backlog-run.sh"

FAKE_CLAUDE = """#!/bin/sh
# Stands in for claude: records the tree it started in and its arguments, then acts as told.
printf '[%s]\\n' "$(git status --porcelain)" >> "$FAKE_LOG"
printf '%s\\n' "$@" > "$FAKE_LOG.args"
if [ -n "${FAKE_COMMIT:-}" ]; then echo change > made-by-run.txt && git add made-by-run.txt \\
    && git commit -q -m "Fix issue (#1)"; fi
printf '%s\\n' "${FAKE_OUTPUT-Nothing ready.}"
exit "${FAKE_EXIT:-0}"
"""


def remove_tree(path):
    def retry(func, p, exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    shutil.rmtree(path, onerror=retry)


def read(path):
    with open(str(path), encoding="utf-8") as f:
        return f.read()


class LocalTemplateShapeTest(unittest.TestCase):
    """The systemd units fit together and hold only placeholders."""

    def test_units_point_at_each_other(self):
        service = read(LOCAL / "backlog-run.service")
        self.assertIn("\nType=oneshot\n", service)
        self.assertIn("\nOnFailure=backlog-run-failure.service\n", service)
        self.assertRegex(service, r"\nTimeoutStartSec=\S+\n")
        self.assertIn("\nExecStart=%h/.config/backlog-run/backlog-run.sh run\n", service)
        failure = read(LOCAL / "backlog-run-failure.service")
        self.assertIn("\nExecStart=%h/.config/backlog-run/backlog-run.sh failed\n", failure)
        timer = read(LOCAL / "backlog-run.timer")
        self.assertRegex(timer, r"\nOnCalendar=\S")
        self.assertIn("\nWantedBy=timers.target\n", timer)
        for name in ("disable --now backlog-run.timer", "enable --now backlog-run.timer", "backlog-run.sh dry-run"):
            self.assertIn(name, service)

    def test_templates_hold_no_real_paths_or_secrets(self):
        for path in LOCAL.iterdir():
            text = read(path)
            self.assertNotRegex(text, r"/home/|/Users/|/root/|[A-Z]:\\\\", path.name)
            self.assertNotRegex(text, r"(?m)^\s*(export\s+)?ANTHROPIC_API_KEY=\S", path.name)
            for line in re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text):
                self.assertTrue(line.endswith("@example.com"), (path.name, line))


@unittest.skipIf(os.name == "nt" or not shutil.which("sh") or not shutil.which("git"),
                 "systemd templates need a POSIX shell and git")
class LocalTemplateScriptTest(unittest.TestCase):
    """backlog-run.sh against a real clone, with a fake claude."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.git("init", "-q", "-b", "main", str(self.tmp / "origin"))
        seed = self.tmp / "origin"
        self.git("-C", str(seed), "-c", "user.name=T", "-c", "user.email=t@example.com",
                 "commit", "-q", "--allow-empty", "-m", "start")
        (seed / "README.md").write_text("hello\n")
        self.git("-C", str(seed), "add", "README.md")
        self.git("-C", str(seed), "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q", "-m", "readme")
        self.work = self.tmp / "work"
        self.git("clone", "-q", str(seed), str(self.work))
        for key, value in (("user.name", "Run"), ("user.email", "run@example.com")):
            self.git("-C", str(self.work), "config", key, value)
        self.state = self.tmp / "state"
        fake = self.tmp / "claude"
        fake.write_text(FAKE_CLAUDE)
        fake.chmod(0o755)
        self.log = self.tmp / "claude.log"
        self.hooks = self.tmp / "hooks.log"
        self.env = dict(os.environ, BACKLOG_RUN_CONFIG=str(self.tmp / "none.env"), WORKTREE=str(self.work),
                        STATE_DIR=str(self.state), CLAUDE=str(fake), FAKE_LOG=str(self.log),
                        ON_SUCCESS='echo "success $BACKLOG_RUN_RECOVERED $BACKLOG_RUN_REPORT" >> "{}"'.format(self.hooks),
                        ON_FAILURE='echo "failure $BACKLOG_RUN_REPORT" >> "{}"'.format(self.hooks))

    def tearDown(self):
        remove_tree(str(self.tmp))

    def git(self, *args):
        return subprocess.run(["git"] + list(args), check=True, capture_output=True, text=True).stdout

    def fire(self, cmd, **env):
        return subprocess.run(["sh", str(SCRIPT), cmd], env=dict(self.env, **env), capture_output=True, text=True)

    def dirty(self):
        (self.work / "README.md").write_text("edited by a killed run\n")
        (self.work / "leftover.txt").write_text("x\n")

    def test_dry_run_resets_to_a_clean_detached_default_branch(self):
        self.dirty()
        result = self.fire("dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("git status --porcelain in {}: []".format(self.work), result.stdout)
        self.assertIn("would run: {} -p /starting-block:run --max 3".format(self.env["CLAUDE"]), result.stdout)
        self.assertIn("leftover.txt", result.stderr)  # says what it discarded
        self.assertEqual(self.git("-C", str(self.work), "status", "--porcelain"), "")
        self.assertEqual(self.git("-C", str(self.work), "rev-parse", "--abbrev-ref", "HEAD").strip(), "HEAD")
        self.assertFalse(self.log.exists())

    def test_run_starts_clean_and_keeps_the_report_outside(self):
        self.dirty()
        result = self.fire("run", DISALLOWED_TOOLS="Bash(git push:*)", MAX_BUDGET_USD="5")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(read(self.log), "[]\n")  # git status --porcelain when claude started
        args = read(str(self.log) + ".args").splitlines()
        self.assertEqual(args[:2], ["-p", "/starting-block:run --max 3"])
        self.assertIn("Bash(git push:*)", args)
        self.assertEqual(args[-2:], ["--max-budget-usd", "5"])
        reports = list((self.state / "reports").iterdir())
        self.assertEqual(len(reports), 1)
        self.assertEqual(read(reports[0]), "Nothing ready.\n")
        self.assertEqual(read(self.hooks), "success 0 {}\n".format(reports[0]))
        self.assertEqual(self.git("-C", str(self.work), "status", "--porcelain"), "")

    def test_failure_then_success_runs_both_hooks(self):
        failed = self.fire("run", FAKE_EXIT="3", FAKE_OUTPUT="half a report")
        self.assertEqual(failed.returncode, 1)
        report = read(self.state / "current-report").strip()
        self.assertIn("backlog-run: claude exited 3", read(report))
        self.assertFalse(self.hooks.exists())  # the failure hook is systemd's OnFailure=, not this firing
        self.assertEqual(self.fire("failed").returncode, 0)
        self.assertEqual(read(self.hooks), "failure {}\n".format(report))
        self.assertTrue((self.state / "failed").exists())
        self.assertEqual(self.fire("run").returncode, 0)
        lines = read(self.hooks).splitlines()
        self.assertRegex(lines[1], r"^success 1 .+\.md$")  # the all clear
        self.assertFalse((self.state / "failed").exists())
        self.assertEqual(self.fire("run").returncode, 0)
        self.assertRegex(read(self.hooks).splitlines()[2], r"^success 0 ")

    def test_setup_error_and_empty_report_and_fail_pattern_fail(self):
        missing = self.fire("run", WORKTREE=str(self.tmp / "nowhere"))
        self.assertEqual(missing.returncode, 1)
        self.assertIn("doesn't exist", missing.stderr)
        self.assertIn("doesn't exist", read(read(self.state / "current-report").strip()))
        self.assertEqual(self.fire("run", FAKE_OUTPUT="").returncode, 1)
        matched = self.fire("run", FAKE_OUTPUT="Stopped: the baseline is red", FAIL_PATTERN="baseline is red")
        self.assertEqual(matched.returncode, 1)
        self.assertIn("FAIL_PATTERN", matched.stderr)
        self.assertFalse(self.hooks.exists())
        self.assertEqual(self.fire("bogus").returncode, 2)

    def test_missing_claude_fails_with_a_hint(self):
        result = self.fire("run", CLAUDE=str(self.tmp / "no-claude"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("set PATH or CLAUDE", result.stderr)
        self.assertEqual(self.fire("dry-run", CLAUDE=str(self.tmp / "no-claude")).returncode, 1)

    def test_shipped_env_file_is_valid_sh(self):
        env = LOCAL / "backlog-run.env"
        result = subprocess.run(["sh", "-uc", '. "$1" && echo "$RUN_ARGS"', "sh", str(env)],
                                capture_output=True, text=True, env=dict(os.environ, HOME=str(self.tmp)))
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "--max 3\n", ""))

    def test_local_mode_commits_survive_the_next_reset(self):
        self.assertEqual(self.fire("run", FAKE_COMMIT="1").returncode, 0)
        made = self.git("-C", str(self.work), "rev-parse", "HEAD").strip()
        result = self.fire("run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("kept the previous firing's commits on branch backlog-run/", result.stderr)
        branches = self.git("-C", str(self.work), "branch", "--list", "backlog-run/*",
                            "--format=%(objectname)").split()
        self.assertEqual(branches, [made])
        self.assertEqual(read(self.log), "[]\n[]\n")


if __name__ == "__main__":
    unittest.main()
