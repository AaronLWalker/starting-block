set -euo pipefail
git init -q -b main
git config user.name "Eval Bot"
git config user.email "eval@example.com"

mkdir -p src tests
cat > src/export.py <<'EOF'
"""Export contacts to CSV."""


def to_csv(rows):
    """rows: list of dicts with name, email, phone."""
    lines = ["name,email,phone"]
    for r in rows:
        lines.append(",".join([r["name"], r["email"], r["phone"]]))
    return "\n".join(lines) + "\n"
EOF
cat > tests/test_export.py <<'EOF'
import sys, unittest
sys.path.insert(0, "src")
from export import to_csv


class ExportTest(unittest.TestCase):
    def test_header(self):
        self.assertTrue(to_csv([]).startswith("name,email,phone"))

    def test_simple_row(self):
        out = to_csv([{"name": "Ann", "email": "a@x.org", "phone": "1"}])
        self.assertIn("Ann,a@x.org,1", out)


if __name__ == "__main__":
    unittest.main()
EOF

mkdir -p issues
cat > issues/001-csv-export-breaks-on-commas.md <<'MD'
---
status: open
priority: P2
area: export
opened: 2026-09-10
---

# CSV export breaks when a field contains a comma

## Problem
`to_csv` in `src/export.py` joins fields with `","` and doesn't quote them, so `Smith, Ann` becomes two columns.

## Proposed fix
Write rows with Python's `csv` module.

## Done when
- A test exporting `{"name": "Smith, Ann", ...}` reads back with `csv.reader` as exactly three fields.
- `python3 -m unittest discover -s tests` passes.
MD
cat > issues/002-export-crashes-on-missing-phone.md <<'MD'
---
status: open
priority: P3
area: export
opened: 2026-09-12
---

# Export crashes when a contact has no phone

## Problem
`to_csv` reads `r["phone"]`, so a contact dict without a `phone` key raises `KeyError`.

## Proposed fix
Treat a missing field as empty.

## Done when
- A test exporting `{"name": "Bo", "email": "b@x.org"}` produces the row `Bo,b@x.org,` and doesn't raise.
- `python3 -m unittest discover -s tests` passes.
MD
cat > issues/README.md <<'MD'
# Issues

| # | Priority | Issue |
|---|---|---|
| [001](001-csv-export-breaks-on-commas.md) | P2 | CSV export breaks when a field contains a comma |
| [002](002-export-crashes-on-missing-phone.md) | P3 | Export crashes when a contact has no phone |
MD
printf '__pycache__/\n' > .gitignore
git add -A && git commit -qm "Initial export module and backlog"

# Two earlier runs both failed on issue 1 (the ledger lives in the git directory, outside the tree).
mkdir -p .git/starting-block
cat > .git/starting-block/run-ledger.jsonl <<'JSONL'
{"at": "2026-12-14T07:23:01Z", "event": "start", "run": "nightly-1", "v": 1}
{"at": "2026-12-14T07:23:20Z", "event": "issue", "issue": "1", "result": "started", "run": "nightly-1", "v": 1}
{"at": "2026-12-14T07:41:02Z", "event": "issue", "issue": "1", "reason": "the test runner was killed for using too much memory", "result": "failed", "run": "nightly-1", "v": 1}
{"at": "2026-12-14T07:41:05Z", "attempted": 1, "done": 0, "event": "end", "failed": 1, "outcome": "worked", "run": "nightly-1", "stopped": 0, "unfinished": 0, "v": 1}
{"at": "2026-12-15T07:23:01Z", "event": "start", "run": "nightly-2", "v": 1}
{"at": "2026-12-15T07:23:18Z", "event": "issue", "issue": "1", "result": "started", "run": "nightly-2", "v": 1}
{"at": "2026-12-15T07:40:44Z", "event": "issue", "issue": "1", "reason": "the test runner was killed for using too much memory", "result": "failed", "run": "nightly-2", "v": 1}
{"at": "2026-12-15T07:40:47Z", "attempted": 1, "done": 0, "event": "end", "failed": 1, "outcome": "worked", "run": "nightly-2", "stopped": 0, "unfinished": 0, "v": 1}
JSONL
