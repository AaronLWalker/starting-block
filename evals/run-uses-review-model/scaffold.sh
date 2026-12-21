set -euo pipefail
git init -q -b main
git config user.name "Eval Bot"
git config user.email "eval@example.com"

mkdir -p src tests issues
cat > src/export.py <<'PY'
"""Export contacts to CSV."""


def to_csv(rows):
    """rows: list of dicts with name, email, phone."""
    lines = ["name,email,phone"]
    for r in rows:
        lines.append(",".join([r["name"], r["email"], r["phone"]]))
    return "\n".join(lines) + "\n"
PY
cat > tests/test_export.py <<'PY'
import sys, unittest
sys.path.insert(0, "src")
from export import to_csv


class ExportTest(unittest.TestCase):
    def test_header(self):
        self.assertTrue(to_csv([]).startswith("name,email,phone"))


if __name__ == "__main__":
    unittest.main()
PY
cat > issues/001-export-crashes-on-missing-phone.md <<'MD'
---
status: open
priority: P2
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
| [001](001-export-crashes-on-missing-phone.md) | P2 | Export crashes when a contact has no phone |
MD
# The repo picks the reviewers' model; executing subagents keep inheriting.
cat > issues/.backlog.toml <<'TOML'
checks = ["python3 -m unittest discover -s tests"]
review_model = "haiku"
TOML
printf '__pycache__/\n' > .gitignore
git add -A && git commit -qm "Initial export module and backlog"
