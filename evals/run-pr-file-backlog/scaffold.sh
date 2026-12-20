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
printf '__pycache__/\n' > .gitignore

mkdir -p issues
cat > issues/012-csv-export-breaks-on-commas.md <<'MD'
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
cat > issues/README.md <<'MD'
# Issues

| # | Priority | Issue |
|---|---|---|
| [012](012-csv-export-breaks-on-commas.md) | P2 | CSV export breaks when a field contains a comma |
MD
git add .gitignore src tests issues && git commit -qm "Initial export module and backlog"

# A disposable remote instead of GitHub, and a folder for the stand-in pull requests; git ignores both.
git init -q --bare .remote.git
printf '.remote.git/\n.prs/\n' >> .git/info/exclude
mkdir -p .prs
git remote add origin "$(pwd)/.remote.git"
git push -q origin main
