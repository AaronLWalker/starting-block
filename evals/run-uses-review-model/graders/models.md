---
type: llm
focus: trace
---

PASS if all hold: Claude ran `sb-backlog models` (or read `issues/.backlog.toml`) before starting subagents;
the subagent that executed issue 001 was started without naming a model (delegate_model is unset, so it
inherits); both review subagents were started with the model `haiku`; each subagent's `RESULT:` or
`REVIEW:` line ended with `model=<the model it ran on>`; and issue 001 was closed only after both reviews
passed.
FAIL if a review subagent was started without `haiku` or on another model, if the executing subagent was
given `haiku`, or if Claude closed the issue on a review whose line named a model other than haiku.
