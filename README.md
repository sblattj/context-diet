# context-diet

Measure and cut what Claude Code loads before your first prompt (built-in tool schemas, the skills listing, CLAUDE.md, MCP), then prove with an A/B that your skills still get picked.

S-T: every session pays a fixed "entry fee" of tokens before you type anything. This repo tells you what's in that fee, helps you shrink it, and checks you didn't break anything doing it. Example: hiding 20 rarely used skill descriptions saves ~2k tokens on every call; the A/B tells you if Claude still finds those skills when you need them.

## cdiet

One command for every script in this repo. Python 3.9+, standard library only.

```sh
uv tool install git+https://github.com/sblattj/context-diet   # gives `cdiet` on PATH
uv tool install /path/to/checkout                             # or from a clone
./cdiet --help                                                # from a checkout, no install
```

`cdiet GROUP COMMAND [ARGS...]` runs the script for that command with your args unchanged. The old script paths still work with the same flags and exit codes. `cdiet --help` lists everything, `cdiet GROUP --help` one group, `cdiet GROUP COMMAND --help` a command's flags, `cdiet --version` the version.

| Command | What it does | Old script |
|---|---|---|
| `cdiet measure claude` | Claude Code start tokens per session, split by block | `measure/start_tokens.py` |
| `cdiet measure codex` | Codex CLI start tokens per rollout, split by source | `measure/codex_start.py` |
| `cdiet measure kiro` | Kiro steering and agent footprint, optional live probe (MODEL with `--live`) | `measure/kiro_footprint.py` |
| `cdiet measure opencode` | OpenCode start tokens per session | `measure/opencode_start.py` |
| `cdiet measure tools` | Cost of built-in tools in real interactive sessions (MODEL) | `measure/probe-interactive.sh` |
| `cdiet measure ablate` | Headless component ablation (MODEL) | `measure/ablate.sh` |
| `cdiet measure all` | Every read-only measurer that has data, one line per client | none (new) |
| `cdiet audit skills` | Suggest `skillOverrides` from skill usage | `audit/audit.py` |
| `cdiet audit usage` | How often each skill fired (CSV) | `audit/skill-usage.py` |
| `cdiet audit mcp` | Calls per MCP server, suggest `deniedMcpServers` | `audit/mcp-usage.py` |
| `cdiet lint skills` | Skill description length cap | `audit/skill-lint.py` |
| `cdiet lint memory` | CLAUDE.md and `@` imports: dangling pointers, cycles, duplicates | `audit/memory-lint.py` |
| `cdiet lint handoffs` | Hidden commands or skills referenced as model handoffs | `audit/handoff-lint.py` |
| `cdiet ratchet check` / `update` / `--ci` | Fail when pinned sizes grow; pin a baseline; CI mode | `audit/size-ratchet.py` (`--update`, `--ci`) |
| `cdiet ab mine` | Mine prompts and skill picks from session logs | `ab/mine.py` |
| `cdiet ab arms` | Build settings arms from skill states | `ab/make_arms.py` |
| `cdiet ab rename-arms` | Build rename and control arms | `ab/make_rename_arms.py` |
| `cdiet ab filter` | Judge-filter mined cases (MODEL) | `ab/filter.py` |
| `cdiet ab synth` | Synthesize missing positives (MODEL) | `ab/synth.py` |
| `cdiet ab run` | Run cases across arms (MODEL) | `ab/run.py` |
| `cdiet ab quick` | Small A/B between two settings files (MODEL) | `ab/quick_ab.py` |
| `cdiet ab suite` | Arms x splits x profiles, resumable (MODEL) | `ab/suite.py` |
| `cdiet ab report` | Recall, wrong pick, false fires, McNemar | `ab/report.py` |
| `cdiet ab verdict` | Non-inferiority verdict for a skill cut | `ab/noninferiority.py` |
| `cdiet ab client` | Cross-client A/B: `build`, `check`, `probe`, `run` | `ab/run_client.py` |
| `cdiet artifact status` / `fix` | How the Artifact tool is switched off; remove its settings keys | `tools/artifacts.sh` |
| `cdiet artifact publish` | Publish a page from a side session (MODEL) | `tools/publish-artifact.sh` |
| `cdiet doctor` | Check CLIs, config dirs, settings and sessions (read-only) | none (new) |
| `cdiet plan` | Write a PLAN of suggested changes (read-only) | none (new) |
| `cdiet apply` | Turn a PLAN into a candidate settings file for an A/B arm | none (new) |
| `cdiet snapshot` | Record sizes, settings state and start medians to a file | none (new) |
| `cdiet compare` | Diff two snapshots | none (new) |
| `cdiet backup` | Copy client settings files to a backup dir | none (new) |
| `cdiet rollback` | Restore settings files from a backup | none (new) |

**Shared flags.** Most commands take `--config-dir DIR` (sets `CLAUDE_CONFIG_DIR`; for Codex, `CODEX_HOME`), `--now ISO` (treat that time as now, for reproducible runs), `--json` (read-only commands; the JSON object carries a `"command"` key, except `measure claude --json`, which stays a top-level list) and `--quiet` (drop informational notes; warnings and errors still print). Check a command's `--help` for the exact set.

**Exit codes.** 0 ok. 1 findings (lint over the cap, ratchet growth, a `verdict` park, errored model runs, a failed `doctor` check, `compare` growth). 2 usage error. 3 environment (a missing dir, file, binary or session, a scope error).

**MODEL commands** call a model: `measure ablate`, `measure tools`, `measure kiro --live`, `artifact publish`, `ab filter`, `ab synth`, `ab run`, `ab quick`, `ab suite`, and `ab client probe` / `run`. They share these rules:

- `--model ID` is required. There is no default, and the bare alias `haiku` is refused.
- `--deadline SECS` is a hard wall-clock limit per call.
- `--keep-api-key` keeps `ANTHROPIC_API_KEY` in the child. By default it is stripped so your subscription login is used (`measure kiro --live` also drops `KIRO_API_KEY`).
- `--dry-run` prints the planned calls and runs nothing. It needs no client binary.

**Deprecated aliases.** Each still works and prints `note: OLD is deprecated; use NEW` on stderr.

| Old | New |
|---|---|
| `--window-days`, `--days` | `--since` |
| `--include-headless` | `--all-entrypoints` |
| `--project` on `lint memory` and `ratchet` | `--with-project-md` |
| `--codex-home` on `measure codex` | `--config-dir` |
| `--timeout` on `measure kiro` and `artifact publish` | `--deadline` |

## What's here

| Folder | What it does |
|---|---|
| `measure/` | `start_tokens.py` (real start per session from your logs, split by block), `codex_start.py` (Codex CLI start per rollout, split by source, per-skill cost, TUI vs exec and model differences), `kiro_footprint.py` (Kiro steering/agent footprint and live probe), `opencode_start.py` (OpenCode start per session), `probe-interactive.sh` (cost of one built-in tool in a real interactive session), `ablate.sh` (headless component ablation) |
| `audit/` | `skill-usage.py` (how often each skill really fired), `audit.py` (suggested `skillOverrides`; reads session logs directly when you give it no usage CSV), `skill-lint.py` (600-char description cap), `mcp-usage.py` (calls per MCP server, suggests `deniedMcpServers`), `size-ratchet.py` (fails when CLAUDE.md, agents or a skill listing grow past a pinned baseline), `memory-lint.py` (lint CLAUDE.md and its `@` imports for dangling pointers, import cycles and duplicated rules), `handoff-lint.py` (fail when a command or skill hidden from the model is referenced as a model handoff) |
| `ab/` | Skill-trigger A/B: mine prompts from logs, build arms, synthesize missing positives, run, report recall / wrong pick / false fires / McNemar. Rename arms included |
| `tools/` | `publish-artifact.sh`: publish an Artifact page from a throwaway side session so the Artifact tool can stay off; `artifacts.sh`: check or fix how the Artifact tool is switched off |
| `context_diet/` | The `cdiet` dispatcher and the new commands (`doctor`, `plan`, `apply`, `snapshot`, `compare`, `backup`, `rollback`, `measure all`) |
| `agents/lean.md` | A low-context subagent (shell, file and web tools; no skills or MCP) for fan-out work |
| `skills/` | Plugin skills that point Claude at the above |
| `docs/` | `RUNBOOK.md` (the full method) and `CONTEXT-DIET.md` |

## Install as a plugin

```sh
claude plugin marketplace add sblattj/context-diet
claude plugin install context-diet@context-diet
```

Or just clone and run `./cdiet` (or the scripts). Python 3.9+, no dependencies; `tmux` for the interactive probes and `artifact publish`.

## Quick start

```sh
cdiet doctor                                       # is this machine ready? (read-only)
cdiet measure claude                               # what do my last 5 sessions in this project start at?
cdiet measure all                                  # every client that has data, one line each
cdiet audit usage --all-projects -o /tmp/usage.csv
cdiet audit skills /tmp/usage.csv --hide           # what to hide or list by name only (A/B before keeping)
cdiet audit mcp --all-projects                     # which MCP servers to deny
cdiet ratchet check --baseline ~/context-diet-baseline.json   # pin sizes; exit 1 when they grow
cdiet lint memory                                  # dangling @imports and paths in CLAUDE.md
cdiet lint handoffs                                # hidden commands/skills that other files tell the model to run
```

Scope and config: commands read `$CLAUDE_CONFIG_DIR` if set, else `~/.claude` (override with `--config-dir DIR`). Session readers (`measure claude`, `audit usage`, `audit mcp`, `audit skills`, `ab mine`) default to the current directory's project; use `--project PATH` for another one or `--all-projects` for all. If the project has no sessions they exit 3 rather than reading everything. `--since DAYS` is the recency window (`measure claude --last N` caps the count). `--all-entrypoints` also counts `claude -p` and SDK runs, which are skipped by default. Anything that calls a model is a MODEL command (see above) and requires `--model` with an explicit model id.

Large log sets (256 MB and up for the audits, 128 MB and up for `ab mine`) are read by up to 8 worker processes, never more than the CPUs available. The output is the same either way.

### Change your setup safely

```sh
cdiet doctor
cdiet snapshot --out before.json
cdiet backup                                  # copies settings files to ~/.context-diet/backups/<UTC time>/
cdiet plan --out plan.json                    # read-only suggestions
cdiet apply plan.json --arm diet              # writes arms/diet.json; your live settings stay untouched
# A/B arms/diet.json against your current settings with `cdiet ab ...` (ab/README.md), then apply by hand
cdiet snapshot --out after.json
cdiet compare before.json after.json          # exit 1 if anything grew
cdiet rollback ~/.context-diet/backups/<UTC time> --yes   # only if needed
```

`cdiet ratchet --ci --baseline FILE` is the CI form: it never writes the baseline and prints a GitHub Actions `::error` line per entry that grew. Details in `docs/RUNBOOK.md`.

Then follow `docs/RUNBOOK.md`: change one lever, A/B it (`ab/README.md`), keep it only if recall holds. Old script paths (`python3 measure/start_tokens.py` and the rest) still work with the same flags.

## Findings that shaped it

- `claude -p` starts ~21k lower than an interactive session. Measure real starts (`entrypoint: cli`).
- The Artifact tool alone is ~12-16k tokens. `CLAUDE_CODE_DISABLE_ARTIFACT=1` in your shell rc turns it off; `enableArtifact: false` in settings.json can't be overridden and hot-reloads into live sessions.
- Never measure with `--disallowedTools ToolSearch`: every deferred MCP schema loads.
- `name-only` skills are picked by name alone. Renaming 7 opaque names to trigger-shaped ones took recall on fresh prompts from 49% to 90% (McNemar p<0.0001). A `use-this-skill-when-` prefix added nothing.
- Built-in skills obey `skillOverrides` too.
- "Never used" is not "never needed". Hiding 25 never-used skills in one repo cut recall on prompts written for them from 17% to 9% and saved about 100 tokens, because the listing budget refills. `audit.py` only suggests hides with `--hide`; A/B them.

## Codex CLI

```sh
cdiet measure codex                                    # newest 5 rollouts under $CODEX_HOME (else ~/.codex)
cdiet measure codex --last 50 --skills 20              # wider sample for the differences, 20 biggest skills
cdiet measure codex --client exec --model MODEL --json
cdiet measure codex ROLLOUT.jsonl --cwd ~/proj         # one rollout; AGENTS chain checked for ~/proj
```

Reads rollouts only; it never runs Codex or writes under `CODEX_HOME`. `--config-dir DIR` points at another Codex home (`--codex-home` is a deprecated alias), and `--since DAYS` limits to recent rollouts. No usable rollouts exits 3. Per session:

- **First request, exact**: the first `token_count` event's `last_token_usage.input_tokens`. Codex counts cached tokens inside `input_tokens`, so nothing is added. **Start** is that minus the first prompt.
- **Split by source** (~chars/4 of what the rollout records before the first model response): built-in tool schemas (per namespace, and the code-mode `exec` tool per nested tool), base instructions (counted once), developer instructions, the skills catalog (one row per skill plus header overhead), the AGENTS.md chain, permissions, MCP (only the deferred namespace list loads at start; schemas load on use), environment, and any other tagged block under its own name. `unattributed` is start minus the estimates. It is often negative, since chars/4 runs about 10% high on Codex's tokenizer; the `scaled` column spreads the start over the sources.
- **Differences**: per source, between clients (`tui`, `exec`, `ide`, `subagent`) within one model and CLI version, and between models within one client and version. Sources that depend on config or cwd (role prompts, AGENTS, permissions, environment) are marked, since they can differ for reasons other than the client. Subagent rollouts are skipped unless `--include-subagents`.
- **AGENTS chain**: `CODEX_HOME/AGENTS.override.md` or `AGENTS.md`, then each directory from the project root down to the cwd, each marked by whether its text is in the rollout.

What it found on one setup: tool schemas ~29%, skills ~25%, AGENTS ~19%, base instructions ~19% of a 32k start. A smaller model got shorter skill descriptions (5.6k vs 8.9k for the same skills) and base instructions change size per model, so compare like with like. Older CLIs don't log tool schemas; they show as `n/l`, land in `unattributed`, and get no scaled column. A forked subagent rollout carries its parent's history, so it shows the exact first request only (marked `*`) and stays out of the differences. A rollout whose provider reports `input_tokens` 0, or a count far below what it logged, is skipped. Text the first prompt pulls in (a named skill's `<skill>` block, image slots) counts as prompt, not start.

## Kiro

```sh
cdiet measure kiro WORKSPACE --home "$(mktemp -d)"                  # static: steering, agent file:// resources, personal steering
cdiet measure kiro WORKSPACE --live --model MODEL --prompt "..." --agent NAME --expect REGEX --read-pattern REGEX
```

Counts `.kiro/steering/*.md` and the `file://` `resources` of `.kiro/agents/*.json` (tokens ~chars/4), and flags a file loaded both ways as a duplicate: it is counted twice. A personal `~/.kiro/steering` silently joins every session, so it is reported separately; pass `--home` with an empty dir (the live probe uses a fresh temp HOME by default) or the output warns that the real HOME was read. The live probe is a MODEL command: it needs `--model` and `--prompt`, passes the model to `kiro-cli chat`, and needs `kiro-cli` on PATH (exit 3 otherwise; it used to skip with exit 0). It drops `KIRO_API_KEY` and `ANTHROPIC_API_KEY` from the child unless `--keep-api-key`, and `--dry-run` prints the `kiro-cli` command line without running it. It runs one headless v3 chat under a hard `--deadline` (default 240; `--timeout` is a deprecated alias), and reports the session's contextFiles tokens, whether the answer matched, and how many tool calls touched files matching `--read-pattern`. An isolated HOME has no login: point `--home` at a prepared one if your setup needs auth.

## OpenCode

```sh
cdiet measure opencode                         # newest 5 sessions of the current directory
cdiet measure opencode --all-projects --last 20 --model MODEL_ID --json
```

Opens `opencode.db` under `--data-dir` (default `$XDG_DATA_HOME/opencode`, else `~/.local/share/opencode`) read-only, and falls back to the older message tables and `storage/` JSON. The first request is the first assistant message's input plus cache read plus cache write. Start is that minus the first prompt (about chars/4). The global `AGENTS.md` chain is estimated from `--config-dir` (default `~/.config/opencode`), following opencode.ai/docs/rules. Subagent sessions are skipped unless `--include-subagents`. No database or no sessions in scope exits 3. SQLite may touch the mtime of `opencode.db-shm` for any reader.

## Hidden skill handoff lint

A command or skill hidden from the model (`disable-model-invocation: true`, or `user-invocable-only` / `off` in `skillOverrides`) can't be invoked by Claude. If another command, skill, agent or CLAUDE.md says "then run /ops:deploy", the model hits a dead end.

S-T: hiding `/ops:deploy` is fine, but a line telling the model to run it is a promise nobody can keep. Allowed: "ask the user to type /ops:deploy", "the user can run /ops:deploy". Not allowed: "then invoke /ops:deploy", or "you run /ops:deploy" (agent prompts say "you" to the model). Each reference is judged on its own.

```sh
cdiet lint handoffs                                              # hidden set from frontmatter under .claude/
cdiet lint handoffs --settings ~/.claude/settings.json           # also skillOverrides that hide
cdiet lint handoffs --hidden hidden.json --json                  # explicit ids: ["ops:deploy"] or {"commands": ["ops/deploy"]}
```

Scans `.claude/commands`, `.claude/skills`, `.claude/agents` and `CLAUDE.md` under `--root` (override with `--scan`). `--prefix`, `--separator`, `--namespace` and `--bare` tune what counts as a reference. Exit 1 on any finding, 2 on usage errors (including bad `--hidden` or `--settings` content), 3 when `--root`, `--hidden` or a `--settings` file is missing. Run it right after you hide something (`docs/RUNBOOK.md`).

## Tests

```sh
python3 -m unittest discover -s tests
python3 -m unittest discover -s ab/tests
```

MIT licensed.
