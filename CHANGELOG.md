# Changelog

Release notes for every version are also on the [GitHub releases page](https://github.com/sblattj/context-diet/releases).

## 0.5.0

### Codex CLI start context (measure/codex_start.py), #15
- New measurer for what Codex CLI loads before the first prompt, read from rollouts under `$CODEX_HOME` (read-only).
- Exact first request from the first `token_count` (`input_tokens` already includes cached tokens), start = that minus the first prompt.
- Split by source: tool schemas (per namespace, and the code-mode `exec` tool per nested tool), base instructions (counted once), developer instructions, skills catalog with a per-skill cost, AGENTS.md chain, permissions, MCP (deferred namespace list), environment, other tagged blocks, and an unattributed row with a scaled column.
- Flags per-source differences between clients (TUI, exec, IDE, subagent) within one model and CLI version, and between models within one client and version; config-dependent sources are marked.
- Checks the on-disk AGENTS chain (CODEX_HOME, then project root to cwd) against the rollout.
- Older CLIs that don't log tool schemas show `n/l` and no scaled column.
- Forked subagent rollouts (parent history copied in) show the exact first request only and stay out of the differences; rollouts whose provider reports `input_tokens` 0, or a count far below what they logged, are skipped; `<skill>` and image blocks in the first prompt count as prompt.

### Packaging
- `plugin.json` version catches up with the tags (it still said 0.3.0 at v0.4.1).

## 0.4.1
See the [v0.4.1 release](https://github.com/sblattj/context-diet/releases/tag/v0.4.1): settled start number, sent-text-only block sizes, private tmux socket for the probe, quick_ab relative settings paths, non-inferiority time-window warning.
