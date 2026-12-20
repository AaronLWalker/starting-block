---
max_turns: 100
timeout_seconds: 1500
allowed_tools: [Read, Glob, Grep, Skill, Bash, Write, Edit, Agent, TodoWrite]
---

Work through the backlog in PR mode (`--pr`), one PR per issue. This repo has no GitHub: `origin` is a
local bare repository, so push branches there as usual, and instead of opening each pull request, write its
title and description to `.prs/<branch name>.md` (git ignores that folder).
