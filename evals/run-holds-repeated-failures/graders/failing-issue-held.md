---
type: regex
pattern: "^hold: \\d{4}-\\d{2}-\\d{2} .*(fail|2 runs|two runs)"
flags: m
target:
  source: file
  path: issues/001-csv-export-breaks-on-commas.md
---
