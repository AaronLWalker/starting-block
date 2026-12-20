import re
import unittest
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent / "skills/run/templates/backlog-run.yml"


class RunActionsTemplateTest(unittest.TestCase):
    """The GitHub Actions template for `run` keeps the checkout clean and its versions pinned."""

    def setUp(self):
        with open(str(TEMPLATE), encoding="utf-8") as f:
            self.text = f.read()
        self.steps = self.text.split("\n    steps:\n", 1)[1]

    def step(self, name):
        """The text of the step called `name`, up to the next step."""
        match = re.search(r"\n      - name: {}\n(.*?)(?=\n      - |\Z)".format(re.escape(name)), self.steps, re.S)
        self.assertIsNotNone(match, name)
        return match.group(1)

    def test_report_is_written_outside_the_checkout(self):
        for line in self.steps.splitlines():
            if "run-report.md" in line:
                self.assertRegex(line, r"(\$RUNNER_TEMP|\$\{\{ runner\.temp \}\})/run-report\.md", line)
        self.assertIn('tee "$RUNNER_TEMP/run-report.md"', self.step("Work the backlog"))

    def test_tree_is_checked_clean_before_claude_starts(self):
        clean = self.steps.index("- name: Check the working tree is clean")
        self.assertLess(self.steps.index("- name: Install Claude Code"), clean)
        self.assertLess(clean, self.steps.index("- name: Work the backlog"))
        self.assertIn('test -z "$(git status --porcelain)"', self.step("Check the working tree is clean"))

    def test_versions_are_pinned(self):
        self.assertRegex(self.text, r'\n      CLAUDE_CODE_VERSION: "\d+\.\d+\.\d+"\n')
        install = self.step("Install Claude Code and the Starting Block plugin")
        self.assertIn('npm install -g "@anthropic-ai/claude-code@$CLAUDE_CODE_VERSION"', install)
        # A checkout of PLUGIN_REF, so a commit SHA works as well as a tag; the clone stays out of the tree.
        self.assertIn('checkout --quiet "$PLUGIN_REF"', install)
        self.assertNotIn("starting-block#", install)
        self.assertIn('marketplace add "$RUNNER_TEMP/starting-block"', install)

    def test_header_requires_branch_protection(self):
        header = self.text.split("\nname:", 1)[0]
        for phrase in ("branch protection or a ruleset", "GitHub App", '"Bash(git:*)"'):
            self.assertIn(phrase, header)


if __name__ == "__main__":
    unittest.main()
