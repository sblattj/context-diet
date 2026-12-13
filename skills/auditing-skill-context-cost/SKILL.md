---
name: auditing-skill-context-cost
description: "Find which skills to fully list, list by name only, or hide (skillOverrides), from real usage in session logs, plus descriptions over the 600-char cap. Use for: skill diet, which skills can I hide, trim skill descriptions."
---

```bash
cdiet audit usage --all-projects -o /tmp/usage.csv     # interactive sessions only (--all-entrypoints to count -p runs); window --since DAYS (30); default scope is the current project
cdiet audit skills /tmp/usage.csv --hide       # suggested skillOverrides changes, read-only; A/B every hide (without the CSV it reads session logs itself)
cdiet lint skills ~/.claude/skills --settings ~/.claude/settings.json   # fully listed skills over 600 chars (exit 1 when over)
```

- Built-in skills (/loop, /init, dataviz...) obey skillOverrides too but aren't on disk; find them in the `skill_listing` block.
- A skill a CLAUDE.md line tells Claude to load must stay at least `name-only`.
- Never name a hidden skill in a listed description; say "the user command /x".
- Prove a change with the A/B before keeping it (ab-testing-whether-skills-still-fire).
- `cdiet` is `${CLAUDE_PLUGIN_ROOT}/cdiet` unless installed (`uv tool install`). No sessions for the scope exits 3.
