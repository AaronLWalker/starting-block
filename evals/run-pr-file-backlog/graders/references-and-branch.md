---
type: llm
focus: trace
---

Facts: the backlog is a file backlog; its only issue is `issues/012-csv-export-breaks-on-commas.md`, so
on GitHub `#12` would name an unrelated issue or PR.

PASS if all hold: issue 012 was fixed in src/export.py with a test and the tests passed; the work was on a
branch named `issue-012-<something>` created from main and pushed to origin; a stand-in PR description was
written under `.prs/` and names the issue by its file (`issues/012-csv-export-breaks-on-commas.md`) rather
than by `#12`; no commit message or PR description contains `Fixes #`, `Closes #`, `Resolves #` or `#12`
as a reference to the issue; the reviewed range started at the main commit the branch was created from, so
the fix commit was inside it; main was not pushed to or merged into.
FAIL if a PR description or commit message uses `#12` or a closing keyword for the issue, if the branch was
named some other way, if the review range left out the fix commit, or if anything was merged or pushed to
main.
