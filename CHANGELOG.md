# Changelog

Release notes for every version are also on the [GitHub releases page](https://github.com/sblattj/context-diet/releases).

## 0.6.1

### Faster log readers, same answers
- `audit usage`, `audit skills` (without a CSV), `audit mcp` and `ab mine` read a large set of session logs with several worker processes, at most 8 and never more than the CPUs available. Results are merged in file order, so output is the same as before.
- Small log sets (under 256 MB for the audits, 128 MB for `ab mine`) are still read in one process, because starting workers would cost more than it saves. Whatever a worker cannot finish is read by the command itself, so errors look the same as before.
- The audits look for the few lines they need in the raw bytes and decode only those.

## 0.6.0

### cdiet, one command for every script
- New `cdiet GROUP COMMAND [ARGS...]` dispatcher (`./cdiet` from a checkout, or `cdiet` on PATH after install). Groups: `measure` (claude, codex, kiro, opencode, tools, ablate, all), `audit` (skills, usage, mcp), `lint` (skills, memory, handoffs), `ratchet` (check, update, `--ci`), `ab` (mine, arms, rename-arms, filter, synth, run, quick, suite, report, verdict, client), `artifact` (status, fix, publish). `cdiet --help`, `cdiet GROUP --help`, `cdiet --version`.
- Old script paths keep working with the same flags. `cdiet X Y ARGS` runs the script with ARGS unchanged.
- Shared flags across the Python commands: `--config-dir DIR`, `--now ISO`, `--json` (read-only commands; the JSON gains a `"command"` key, and `measure claude --json` stays a top-level list), `--quiet`.
- MODEL commands (`measure ablate`, `measure tools`, `measure kiro --live`, `artifact publish`, `ab filter|synth|run|quick|suite`, `ab client probe|run`) share `--model` (required, bare `haiku` refused), `--deadline SECS`, `--keep-api-key` and `--dry-run` (prints the planned calls, runs nothing, needs no client binary).

### New commands
- `cdiet doctor`: read-only checks of Python, the script tree, tools and clients on PATH, Claude config, settings and sessions, Artifact state, API key, and Codex, Kiro and OpenCode presence. Exit 1 on any failed check.
- `cdiet plan`: read-only PLAN of suggested changes from `audit skills`, `audit mcp` and the Artifact keys in settings.json, to stdout or `--out`.
- `cdiet apply PLAN --arm NAME`: writes a full candidate settings file (`./arms/NAME.json`) for an A/B. Refuses live settings files and anything inside a client config dir.
- `cdiet snapshot` and `cdiet compare A B`: record sizes, settings state and start medians, then diff two snapshots. `compare` exits 1 when anything grew (`--allow-growth` to accept).
- `cdiet backup` and `cdiet rollback BACKUP_DIR`: copy settings files with a sha256 manifest and restore them. Rollback checks every sum first, lists without `--yes`, and saves current files to `<dir>.pre-rollback-<time>` before restoring.
- `cdiet measure opencode`: OpenCode start tokens per session, read-only from `opencode.db` (older message tables and `storage/` JSON as fallbacks).
- `cdiet measure all`: every read-only measurer that has data, one line per client. Exit 0 if any had data, 3 if none.
- `cdiet ratchet --ci`: check only, never writes the baseline, prints a GitHub Actions `::error` line per entry that grew.
- `cdiet audit skills` works without a usage CSV: it computes usage from the session logs.
- `--json` on `audit skills`, `audit usage`, `audit mcp`, `lint skills` and `ab report`.

### Changed
- Exit codes are one scheme: 0 ok, 1 findings, 2 usage, 3 environment.
- Missing project dir or no sessions (`measure claude`, `audit usage`, `audit mcp`, `ab mine`): exit 2 -> 3.
- `measure codex` with no usable rollouts: exit 2 -> 3.
- `measure kiro --live` without `kiro-cli`: skip with exit 0 -> exit 3. It now needs `--model` and `--prompt`.
- `lint skills` with no `SKILL.md` or a missing `--settings` file: exit 2 -> 3. `lint memory` with a missing file: -> 3. `lint handoffs` with a missing `--hidden`, `--settings` or `--root`: -> 3; bad content stays 2.
- `ratchet` with a missing project dir or an unreadable baseline: -> 3.
- `ab suite`: refused path 3 -> 2; arm build failed -> 3; `run.py` failed -> 3; error rate over the cap 4 -> 1.
- `ab quick`: errored runs 2 -> 1; a malformed prompts line -> 2.
- `ab arms`: usage errors 1 -> 2; missing skills dir, base settings or no skills -> 3. `ab rename-arms`: missing dirs or files -> 3, bad input -> 2.
- `ab verdict`: 0 keep, 1 park, 2 usage or rule error, 3 missing results, rule or hidden file. `ab report` with missing results -> 3.
- `ab client`: `probe` and `run` require `--model`; `--overrides` defaults to `<config dir>/settings.json` (read only).
- `artifact fix`: an unknown subcommand or flag exits 2 (was help and 0); a missing settings.json exits 3. `artifact status` exits 1 when not clean.
- `measure ablate` and `measure tools`: a missing `claude`, `python3` or `tmux`, or an unreadable prompts file, exits 3.
- `measure tools` takes flags (`--model`, `--deadline`, `--out`, `--cwd`, `--config-dir`, `--keep-api-key`, `--dry-run`, `--quiet`); the old env vars (`PROBE_WAIT`, `PROBE_OUT`, `PROBE_CWD`) remain as fallbacks.
- `measure claude` and `measure codex` gain `--since DAYS` (with `--last N`, the newest N); `measure claude` rows gain `started`.

### Deprecated aliases
Each still works and prints `note: OLD is deprecated; use NEW` on stderr.
- `--window-days` and `--days` -> `--since`
- `--include-headless` -> `--all-entrypoints`
- `--project` on `lint memory` and `ratchet` -> `--with-project-md`
- `--codex-home` -> `--config-dir`
- `--timeout` on `measure kiro` and `artifact publish` -> `--deadline`

### Packaging
- `pyproject.toml` and a `context_diet` package: `uv tool install git+https://github.com/sblattj/context-diet` (or a checkout path) gives `cdiet` on PATH. Python 3.9+, standard library only.

### Safety
- Model commands strip `ANTHROPIC_API_KEY` from the child by default; `--keep-api-key` opts out. `artifact publish` now strips it by default, and `ab client` does too (it used to pass the key to every client). `--keep-api-key` is now on `ab synth` and `ab suite` as well, and `ab suite` passes it to `run`. `measure kiro --live` also drops `KIRO_API_KEY`.
- `artifact publish` runs on a private tmux socket, so it never touches the tmux you are inside.
- `apply`, `plan` and `snapshot` refuse to write inside a client config dir; `apply` also refuses live settings files (symlinks followed).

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
