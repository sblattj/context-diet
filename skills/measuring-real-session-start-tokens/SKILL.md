---
name: measuring-real-session-start-tokens
description: "Get the real number of tokens a Claude Code session starts with, split by block (skills listing, CLAUDE.md, MCP, deferred tools, agents), and what each built-in tool costs; also Codex CLI starts from its rollouts. Use for: how big is my starting context, did the diet work, why does a session start at 49k."
---

`cdiet` is `${CLAUDE_PLUGIN_ROOT}/cdiet` unless installed (`uv tool install`); the old script paths still work. Run from the plugin root (`${CLAUDE_PLUGIN_ROOT}`):

```bash
cdiet measure claude              # newest 5 fresh interactive sessions of the current project (--project PATH, --all-projects, --since DAYS)
cdiet measure claude --last 20 --json
LAUNCH_SHELL="zsh -ic" cdiet measure tools --model MODEL_ID --cwd <trusted dir> Artifact Workflow   # per-tool cost (--dry-run first)
cdiet measure ablate --list                      # headless component ablation (needs --model MODEL_ID to run)
cdiet measure all                                # every client with data, one line each
```

- Start = first assistant `usage` (input + cache_creation + cache_read). Only `entrypoint: cli` is a real start; `claude -p` reads ~21k low.
- Settled = the first request after the skill listing arrived. A session opened with a slash command such as `/goal` can load skills, MCP and agents a request later; compare Settled then, not Start.
- Compare fresh sessions with a one-line prompt. Resumed or compacted sessions start with their summary.
- `cdiet measure tools` exits 3 within `PROBE_START` (45s) if a session never receives its prompt, or if `tmux` is missing; read the saved `<tag>.pane.txt` before retrying. Don't fall back to typing the prompt by hand: fix the launch.
- Never measure with `--disallowedTools ToolSearch`: every MCP schema loads (49k became 101k).
- Codex CLI: `cdiet measure codex` (newest 5 rollouts under `$CODEX_HOME`, or `--config-dir`; `--last N`, `--since DAYS`, `--client tui|exec|ide`, `--model`, `--skills N`, `--json`). Exact first request, split by source, per-skill cost, TUI vs exec and model differences. Read-only. OpenCode: `cdiet measure opencode`.
- Full method: `${CLAUDE_PLUGIN_ROOT}/docs/RUNBOOK.md`.
