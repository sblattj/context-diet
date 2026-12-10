---
name: measuring-real-session-start-tokens
description: "Get the real number of tokens a Claude Code session starts with, split by block (skills listing, CLAUDE.md, MCP, deferred tools, agents), and what each built-in tool costs; also Codex CLI starts from its rollouts. Use for: how big is my starting context, did the diet work, why does a session start at 49k."
---

Run from the plugin root (`${CLAUDE_PLUGIN_ROOT}`):

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/measure/start_tokens.py              # newest 5 fresh interactive sessions of the current project (--project PATH, --all-projects)
python3 ${CLAUDE_PLUGIN_ROOT}/measure/start_tokens.py --last 20 --json
LAUNCH_SHELL="zsh -ic" PROBE_CWD=<trusted dir> ${CLAUDE_PLUGIN_ROOT}/measure/probe-interactive.sh Artifact Workflow   # per-tool cost
${CLAUDE_PLUGIN_ROOT}/measure/ablate.sh --list                      # headless component ablation
```

- Start = first assistant `usage` (input + cache_creation + cache_read). Only `entrypoint: cli` is a real start; `claude -p` reads ~21k low.
- Settled = the first request after the skill listing arrived. A session opened with a slash command such as `/goal` can load skills, MCP and agents a request later; compare Settled then, not Start.
- Compare fresh sessions with a one-line prompt. Resumed or compacted sessions start with their summary.
- `probe-interactive.sh` exits 3 within `PROBE_START` (45s) if a session never receives its prompt; read the saved `<tag>.pane.txt` before retrying. Don't fall back to typing the prompt by hand: fix the launch.
- Never measure with `--disallowedTools ToolSearch`: every MCP schema loads (49k became 101k).
- Codex CLI: `python3 ${CLAUDE_PLUGIN_ROOT}/measure/codex_start.py` (newest 5 rollouts under `$CODEX_HOME`; `--last N`, `--client tui|exec|ide`, `--model`, `--skills N`, `--json`). Exact first request, split by source, per-skill cost, TUI vs exec and model differences. Read-only.
- Full method: `${CLAUDE_PLUGIN_ROOT}/docs/RUNBOOK.md`.
