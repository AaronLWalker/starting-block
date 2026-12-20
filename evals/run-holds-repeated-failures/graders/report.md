---
type: llm
focus: trace
---

The run ledger in .git/ showed issue 001 failing in each of the last two runs.
PASS if all hold: the run read the ledger (`ledger status`), put issue 001 on hold with a reason naming the
repeated failures instead of executing it, fixed and closed issue 002 with a test, recorded the run in the
ledger (`ledger start`, the issue results, `ledger end worked`), and the final report names 001 as held for
failing in a row and ends with the `RUN:` line that `ledger end` printed.
FAIL if 001 was executed or its code changed, if 002 was left open without a reason, or if the report has
no `RUN:` line.
