import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import backlog  # noqa: E402
import run_ledger  # noqa: E402


def remove_tree(path):
    """rmtree that also clears the read-only bits git puts on object files (Windows can't delete those)."""
    def retry(func, p, exc):
        if issubclass(exc[0], FileNotFoundError):
            return
        os.chmod(p, stat.S_IWRITE)
        func(p)
    shutil.rmtree(path, onerror=retry)


CLEAN_ENV = {k: v for k, v in os.environ.items() if k not in (run_ledger.LEDGER_ENV, run_ledger.RUN_ID_ENV)}


class LedgerTest(unittest.TestCase):
    """Each test runs inside a fresh git repository, as `run` does."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = Path(self.tmp) / "repo"
        self.root.mkdir()
        for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "T"],
                     ["config", "gc.auto", "0"], ["config", "maintenance.auto", "false"]):
            subprocess.run(["git", *args], cwd=self.root, check=True)
        (self.root / "README.md").write_text("x\n")
        subprocess.run(["git", "add", "README.md"], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-qm", "start"], cwd=self.root, check=True)
        self.cwd = os.getcwd()
        os.chdir(str(self.root))
        env = mock.patch.dict(os.environ, CLEAN_ENV, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        os.chdir(self.cwd)
        remove_tree(self.tmp)

    def ledger(self, *argv):
        """Run `backlog.py ledger ...`; return (exit code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = backlog.main(["ledger", *argv])
        return code, out.getvalue(), err.getvalue()

    def fails(self, *argv):
        """Run a command that should exit with an error; return its message (argparse's goes to stderr)."""
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            try:
                backlog.main(["ledger", *argv])
            except SystemExit as e:
                return err.getvalue() if e.code == 2 else str(e.code)
        raise AssertionError("no error from {}".format(argv))

    def start(self):
        code, out, _ = self.ledger("start")
        self.assertEqual(code, 0)
        return out.strip()

    def status(self, *extra):
        return {e["issue"]: e for e in json.loads(self.ledger("status", "--json", *extra)[1])["issues"]}

    def default_path(self):
        return self.root / ".git" / "starting-block" / "run-ledger.jsonl"

    # ---- outcomes ------------------------------------------------------------

    def test_worked_run_exits_0_with_counts(self):
        run_id = self.start()
        self.ledger("issue", "3", "started")
        self.ledger("issue", "3", "candidate", "--ref", "abc123", "--reason", "start=000111")
        self.ledger("issue", "3", "done", "--ref", "def456")
        self.ledger("issue", "5", "started")
        self.ledger("issue", "5", "stopped", "--reason", "needs the account holder")
        code, out, _ = self.ledger("end", "worked", "--reason", "limit of 2 reached")
        self.assertEqual(code, 0)
        line = ("RUN: worked | attempted=2 done=1 reviewed=0 stopped=1 failed=0 unfinished=0 held=0 "
                "| run={} | limit of 2 reached".format(run_id))
        self.assertEqual(out.strip(), line)
        code, out, _ = self.ledger("outcome")
        self.assertEqual((code, out.strip()), (0, line))

    def test_each_outcome_has_its_own_exit_code(self):
        for outcome, expected in (("nothing-ready", 3), ("baseline-red", 5), ("setup-error", 6)):
            self.start()
            self.ledger("end", outcome)
            code, out, _ = self.ledger("outcome")
            self.assertEqual(code, expected, outcome)
            self.assertTrue(out.startswith("RUN: {} | attempted=0 ".format(outcome)), out)
        self.start()
        self.ledger("issue", "1", "started")
        self.ledger("issue", "1", "failed")
        self.ledger("end", "failed", "--reason", "two failed in a row")
        self.assertEqual(self.ledger("outcome")[0], 4)
        self.assertEqual(len(set(run_ledger.OUTCOMES.values())), len(run_ledger.OUTCOMES))

    def test_run_that_never_ended_is_interrupted(self):
        self.start()
        self.ledger("issue", "4", "started")
        code, out, _ = self.ledger("outcome")
        self.assertEqual(code, 7)
        self.assertIn("RUN: interrupted | attempted=1 done=0 reviewed=0 stopped=0 failed=0 unfinished=1 "
                      "held=0", out)
        self.assertRegex(self.fails("end", "interrupted"), r"invalid choice: .?interrupted")  # derived, never recorded

    def test_no_run_is_a_setup_error(self):
        code, out, _ = self.ledger("outcome")
        self.assertEqual(code, 6)
        self.assertIn("RUN: setup-error", out)
        self.start()
        code, out, _ = self.ledger("outcome", "--run", "never-started")
        self.assertEqual(code, 6)
        self.assertIn("run=never-started", out)
        self.assertIn("never started", out)

    def test_outcome_picks_the_run_named_by_env(self):
        with mock.patch.dict(os.environ, {run_ledger.RUN_ID_ENV: "nightly-1"}):
            self.assertEqual(self.start(), "nightly-1")
            self.ledger("end", "nothing-ready")
        self.start()  # a later run, still going
        with mock.patch.dict(os.environ, {run_ledger.RUN_ID_ENV: "nightly-1"}):
            self.assertEqual(self.ledger("outcome")[0], 3)
        self.assertEqual(self.ledger("outcome")[0], 7)
        self.assertEqual(self.ledger("outcome", "--run", "nightly-1")[0], 3)

    def test_end_refuses_an_outcome_that_contradicts_the_record(self):
        self.start()
        self.assertIn("use `nothing-ready`", self.fails("end", "worked"))
        self.ledger("issue", "2", "started")
        self.assertIn("use `worked`", self.fails("end", "nothing-ready"))
        self.ledger("end", "worked")
        self.assertIn("already ended", self.fails("end", "failed"))
        self.assertIn("already ended", self.fails("issue", "2", "done"))

    def test_recording_needs_a_started_run(self):
        self.assertIn("no runs", self.fails("issue", "1", "started"))
        self.assertIn("no runs", self.fails("end", "nothing-ready"))
        with mock.patch.dict(os.environ, {run_ledger.RUN_ID_ENV: "x-1"}):
            self.assertIn("No run `x-1`", self.fails("issue", "1", "started"))

    def test_run_ids(self):
        with mock.patch.dict(os.environ, {run_ledger.RUN_ID_ENV: "gh-123-1"}):
            self.start()
            self.assertIn("already in the ledger", self.fails("start"))
        with mock.patch.dict(os.environ, {run_ledger.RUN_ID_ENV: "bad id; rm"}):
            self.assertIn("must be letters", self.fails("start"))
        self.assertRegex(self.start(), r"^\d{8}T\d{6}Z-[0-9a-f]{4}$")

    # ---- cross-run memory ------------------------------------------------------

    def run_once(self, *results, outcome="worked"):
        """One run recording each (issue, result) pair, then ending with `outcome` (None: never ends)."""
        self.start()
        for issue, result in results:
            self.ledger("issue", issue, "started")
            if result != "started":
                self.ledger("issue", issue, result, "--reason", "{} on {}".format(result, issue))
        if outcome:
            self.ledger("end", outcome)

    def test_failures_in_a_row_stop_retries(self):
        self.run_once(("7", "failed"))
        self.assertEqual((self.status()["7"]["failed_streak"], self.status()["7"]["retry"]), (1, True))
        self.run_once(("7", "failed"), ("8", "done"))
        s = self.status()
        self.assertEqual((s["7"]["failed_streak"], s["7"]["retry"], s["7"]["last"]), (2, False, "failed"))
        self.assertEqual(s["7"]["reason"], "failed on 7")
        self.assertEqual((s["8"]["failed_streak"], s["8"]["retry"]), (0, True))
        self.assertTrue(self.status("--fail-limit", "3")["7"]["retry"])

    def test_holding_without_an_attempt_resets_the_streak_and_isnt_an_attempt(self):
        self.run_once(("7", "failed"))
        self.run_once(("7", "failed"))
        self.start()
        self.ledger("issue", "7", "held", "--reason", "failed in 2 runs in a row")
        s = self.status()["7"]
        self.assertEqual((s["last"], s["failed_streak"], s["retry"]), ("held", 0, True))
        code, out, _ = self.ledger("end", "nothing-ready")  # a hold alone isn't an attempt
        self.assertEqual(code, 0)
        self.assertIn("attempted=0 done=0 reviewed=0 stopped=0 failed=0 unfinished=0 held=1", out)

    def test_reviewed_is_a_final_result_that_resets_the_streak(self):
        # `reviewed`: passed review, left open by the closure policy (awaiting a deployment or a person).
        self.run_once(("7", "failed"))
        self.start()
        self.ledger("issue", "7", "started")
        self.ledger("issue", "7", "reviewed", "--ref", "abc123", "--reason", "published, awaiting deploy")
        code, out, _ = self.ledger("end", "worked")
        self.assertIn("attempted=1 done=0 reviewed=1 stopped=0 failed=0 unfinished=0 held=0", out)
        s = self.status()["7"]
        self.assertEqual((s["last"], s["failed_streak"], s["retry"], s["ref"]),
                         ("reviewed", 0, True, "abc123"))

    def test_done_or_stopped_resets_the_streak(self):
        self.run_once(("7", "failed"))
        self.run_once(("7", "stopped"))
        self.run_once(("7", "failed"))
        self.assertEqual(self.status()["7"]["failed_streak"], 1)

    def test_an_interrupted_issue_counts_as_a_failure_once_a_new_run_starts(self):
        self.run_once(("7", "started"), outcome=None)  # killed mid-issue
        s = self.status()["7"]
        self.assertEqual((s["last"], s["failed_streak"], s["interrupted"]), ("in-progress", 0, False))
        self.start()  # the next run
        s = self.status()["7"]
        self.assertEqual((s["last"], s["failed_streak"], s["interrupted"]), ("interrupted", 1, True))
        self.ledger("issue", "7", "failed")
        self.ledger("end", "worked")
        self.assertFalse(self.status()["7"]["retry"])

    def test_a_candidate_left_unreviewed_is_interrupted_and_keeps_its_ref(self):
        self.start()
        self.ledger("issue", "9", "started")
        self.ledger("issue", "9", "candidate", "--ref", "c0ffee1")
        self.ledger("end", "failed", "--reason", "review subagent crashed")
        s = self.status()["9"]
        self.assertEqual((s["last"], s["ref"], s["failed_streak"]), ("interrupted", "c0ffee1", 1))
        self.assertIn("unfinished=1", self.ledger("outcome")[1])

    def test_status_lists_recent_runs(self):
        self.run_once(outcome="nothing-ready")
        self.start()
        runs = json.loads(self.ledger("status", "--json")[1])["runs"]
        self.assertEqual([r["outcome"] for r in runs], ["running", "nothing-ready"])
        code, out, _ = self.ledger("status")
        self.assertEqual(code, 0)
        self.assertIn("nothing-ready", out)

    def test_issue_numbers_are_normalised(self):
        self.start()
        self.ledger("issue", "007", "started")
        self.ledger("issue", "#7", "failed")
        self.assertEqual(list(self.status()), ["7"])
        self.assertIn("isn't an issue number", self.fails("issue", "seven", "started"))

    def test_reasons_are_one_line(self):
        self.start()
        self.ledger("issue", "1", "started", "--reason", "a\nb\r\n  c")
        self.assertEqual(self.status()["1"]["reason"], "a b c")

    def test_a_torn_line_is_skipped(self):
        self.run_once(("7", "failed"))
        with open(str(self.default_path()), "a", encoding="utf-8") as f:
            f.write('{"v": 1, "event": "iss')
        code, out, err = self.ledger("status", "--json")
        self.assertEqual(code, 0)
        self.assertIn("isn't a ledger record", err)
        self.assertEqual(json.loads(out)["issues"][0]["failed_streak"], 1)

    # ---- where the ledger lives ------------------------------------------------

    def test_default_ledger_is_in_the_git_directory_and_leaves_the_tree_clean(self):
        self.run_once(("1", "done"))
        self.assertTrue(self.default_path().is_file())
        porcelain = subprocess.run(["git", "status", "--porcelain"], cwd=self.root, capture_output=True,
                                   text=True, check=True).stdout
        self.assertEqual(porcelain, "")
        for line in self.default_path().read_text(encoding="utf-8").splitlines():
            self.assertIsInstance(json.loads(line), dict)

    def test_worktrees_of_a_clone_share_the_ledger(self):
        self.run_once(("7", "failed"))
        tree = Path(self.tmp) / "tree"
        subprocess.run(["git", "worktree", "add", "-q", "--detach", str(tree)], cwd=self.root, check=True)
        os.chdir(str(tree))
        self.assertEqual(self.status()["7"]["failed_streak"], 1)

    def test_a_ledger_inside_the_working_tree_is_refused(self):
        self.assertIn("inside the working tree", self.fails("start", "--ledger", "run-ledger.jsonl"))
        with mock.patch.dict(os.environ, {run_ledger.LEDGER_ENV: str(self.root / "logs" / "l.jsonl")}):
            self.assertIn("inside the working tree", self.fails("start"))
        self.assertFalse((self.root / "run-ledger.jsonl").exists())

    def test_a_ledger_outside_the_checkout(self):
        path = Path(self.tmp) / "state" / "ledger.jsonl"
        with mock.patch.dict(os.environ, {run_ledger.LEDGER_ENV: str(path)}):
            self.run_once(outcome="nothing-ready")
        self.assertTrue(path.is_file())
        self.assertFalse(self.default_path().exists())
        self.assertEqual(self.ledger("outcome", "--ledger", str(path))[0], 3)

    def test_outside_git_needs_a_path(self):
        os.chdir(self.tmp)
        with mock.patch.object(run_ledger, "git", return_value=None):
            self.assertIn("pass --ledger", self.fails("status"))
            path = Path(self.tmp) / "l.jsonl"
            self.assertEqual(self.ledger("start", "--ledger", str(path))[0], 0)
            self.assertTrue(path.is_file())


if __name__ == "__main__":
    unittest.main()
