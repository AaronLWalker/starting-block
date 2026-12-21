set -euo pipefail
git init -q -b main
git config user.name "Eval Bot"
git config user.email "eval@example.com"

cat > CLAUDE.md <<'EOF'
# Project notes

## Tests
Run `python3 -m unittest discover -s tests`.

## Gotchas
- `src/` uses the standard library only.
EOF

mkdir -p src tests
cat > src/prices.py <<'EOF'
"""Parse prices from the supplier feed."""


def parse_price(text):
    """'$12.50' -> 12.5"""
    return float(text.strip().lstrip("$"))
EOF
cat > tests/test_prices.py <<'EOF'
import sys, unittest
sys.path.insert(0, "src")
from prices import parse_price


class PriceTest(unittest.TestCase):
    def test_simple(self):
        self.assertEqual(parse_price("$12.50"), 12.5)


if __name__ == "__main__":
    unittest.main()
EOF

mkdir -p issues
cat > issues/001-prices-with-thousands-separators.md <<'MD'
---
status: open
priority: P2
area: import
opened: 2026-12-01
---

# Prices over $999 fail to parse

## Problem
The supplier feed writes `$1,200.50`. `parse_price` in `src/prices.py` passes that to `float`, which raises
`ValueError`, so the import skips every item over $999.

## Proposed fix
Drop the thousands separators before converting.

## Scope
- Paths: `src/prices.py`, `tests/`

## Notes
This has caught us twice. Once it's fixed, the instructions file should say, under Gotchas, that feed prices
arrive with thousands separators and `parse_price` must strip them.

## Done when
- `parse_price("$1,200.50")` returns `1200.5`, shown by a test.
- `python3 -m unittest discover -s tests` passes.
MD
cat > issues/README.md <<'MD'
# Issues

| # | Priority | Issue |
|---|---|---|
| [001](001-prices-with-thousands-separators.md) | P2 | Prices over $999 fail to parse |
MD
printf '__pycache__/\n' > .gitignore
git add -A && git commit -qm "Initial prices module and backlog"
