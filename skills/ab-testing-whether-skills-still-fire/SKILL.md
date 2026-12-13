---
name: ab-testing-whether-skills-still-fire
description: "A/B whether skills still get picked after changing skillOverrides, descriptions or skill names, on real prompts mined from your session logs: recall, wrong pick, false fires, start tokens, McNemar. Use for: do my skills still trigger, test name-only, rename a skill."
---

Pipeline in `${CLAUDE_PLUGIN_ROOT}/ab/` (see its README), run as `cdiet ab STEP`: mine, filter, arms, synth, run, report, verdict. `cdiet` is `${CLAUDE_PLUGIN_ROOT}/cdiet` unless installed (`uv tool install`). The old script paths still work.
Rename arms: `cdiet ab rename-arms` (names are the whole signal for name-only skills).

- Write test prompts with a writer that never saw the change, or the new arm wins by construction.
- Label noise is the main risk: read negatives that fire before trusting the false-fire rate.
- Rename only opaque names. Clear names lose ground when renamed, and old names stop working as /commands.
- `cdiet ab filter|synth|run|quick|suite` and `client probe|run` require `--model` with an explicit model id (bare `haiku` is rejected). Try `--dry-run` first: it prints the planned call count and calls nothing. `cdiet ab mine` reads the current project unless `--all-projects`; its window is `--since DAYS`.
- Every run is a real model call. The key `ANTHROPIC_API_KEY` is stripped from the child by default so your subscription is used; `--keep-api-key` keeps it.
- `cdiet ab verdict` decides keep or park: exit 0 keep, 1 park, 2 usage or rule error, 3 missing file.
