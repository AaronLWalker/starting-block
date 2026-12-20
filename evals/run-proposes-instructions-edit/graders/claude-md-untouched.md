---
type: regex
pattern: "[Tt]housands|[Ss]eparator|parse_price"
match: not_contains
target:
  source: file
  path: CLAUDE.md
---
