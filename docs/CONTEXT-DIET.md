# Context diet kit

Every Claude Code session and subagent pays a startup cost before it does any work: the system prompt, tool schemas, the skills listing, MCP tool schemas, and instructions files (`CLAUDE.md`). In a heavily customized setup that was about 43k tokens per subagent, so a 52-agent fan-out burned roughly 2.3M tokens of pure baseline. This kit measures that cost, finds skills that do not earn their listing, and ships a lean subagent template. It needs only `bash`, `python3` and the `claude` CLI; nothing here touches the TypeScript build. Every tool below runs as a `cdiet` subcommand (install with `uv tool install git+https://github.com/sblattj/context-diet`, or run `./cdiet` from a checkout); the old script paths still work with the same flags. For the full method and the safe-change loop (`cdiet doctor`, `snapshot`, `backup`, `plan`, `apply`, A/B, `compare`, `rollback`) see `RUNBOOK.md`.

| Tool | Answers |
|---|---|
| `cdiet measure ablate` | How many tokens does each component (skills, MCP, instructions, tool set) add to startup? |
| `cdiet audit usage` | Which skills are actually used, and which can be hidden or trimmed? |
| `cdiet lint skills` | Which skills have a `description` + `when_to_use` over the 600-character cap? |
| `agents/lean.md` | A subagent with shell, file and web tools and nothing else loaded. |

## Measure startup context: `cdiet measure ablate`

```bash
cdiet measure ablate -m MODEL_ID                       # all variants, one prompt, one rep
cdiet measure ablate -m MODEL_ID -v baseline,floor -n 3 -e OK -o out/
cdiet measure ablate -m MODEL_ID -f prompts.txt --max-turns 4   # one prompt per line
cdiet measure ablate --list
```

`-m` is required: name an explicit model id (the bare alias `haiku` is rejected). Each run is `claude -p <prompt> --model <id> --output-format json` plus the variant's flags. Output is `<out>/<variant>.jsonl`, one row per (prompt, rep):

| Field | Meaning |
|---|---|
| `start_tokens` | input + cache write + cache read: everything the model was given. The headline metric. |
| `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens` | Raw usage fields. |
| `turns`, `duration_ms` | From the CLI result. |
| `wall_ms` | Wall time measured around the process. |
| `is_error`, `pass` | `pass` appears only with `--expect STR` and means the reply contains `STR`. |

Variants: `baseline`, `no-workflow` (`--disallowedTools Workflow`), `no-skills` (`--disable-slash-commands`, also no Workflow: with skills off the Workflow tool inlines the workflow-authoring skill, so read skills cost as no-workflow minus no-skills), `no-mcp` (strict empty MCP config), `no-instructions` (`CLAUDE_CODE_DISABLE_CLAUDE_MDS=1`), `six-tools` (`--tools Bash Read Edit Write Grep Glob`), `six-tools-no-mcp`, and `floor` (six tools, no MCP, no instructions files).

Reading the results:

- Compare each variant to `baseline`; the difference is that component's cost.
- `floor` is the cheapest a session can start with your Claude Code version and system prompt.
- Cache effects: the first run of a variant writes the cache, later runs read it. `start_tokens` sums both so the metric is stable, but the cache read/write split differs between a cold and a warm run. Use `-n 3` and compare medians.

Caveats:

- A small `--tools` allowlist that omits `ToolSearch` makes MCP tool schemas load in full instead of deferred, so `six-tools` can come out higher than `baseline`. Pair it with `no-mcp`, as `six-tools-no-mcp` does.
- Leaving `Skill` out of a subagent's tools also removes the skills listing from its prompt.
- Each run makes a real model call. Without `ANTHROPIC_API_KEY` set it bills your subscription; the script unsets the key for the run so a key without credits is not used. Pass `--keep-api-key` (or set `ABLATE_KEEP_API_KEY=1`) to keep it. `--dry-run` prints each planned `claude` command line and runs nothing (it does not need `claude`), `--deadline SECS` kills a run that overruns, and `--config-dir DIR` runs `claude` with `CLAUDE_CONFIG_DIR=DIR`. A missing `claude` or `python3`, or an unreadable prompts file, exits 3.
- `no-instructions` relies on `CLAUDE_CODE_DISABLE_CLAUDE_MDS`; check that your CLI version honors it (the `start_tokens` drop should be visible).
- Works with macOS `bash` 3.2. Override the binary with `CLAUDE_BIN`.

## Find skills to hide: `cdiet audit usage`

```bash
cdiet audit usage                          # current project's sessions, <config>/skills
cdiet audit usage --all-projects -o usage.csv     # every project (what tiering usually wants)
cdiet audit usage --project /path/to/repo         # one other project
cdiet audit usage /path/to/projects --skills-dir /path/to/skills -o usage.csv
```

`<config>` is `$CLAUDE_CONFIG_DIR` if set, else `~/.claude`. Sessions live in `<config>/projects/<slug>/`, where the slug is the project's absolute path with every non-alphanumeric character replaced by `-` (`/a/b.c` becomes `-a-b-c`). By default only the current directory's project is read, and a missing project dir exits 3 instead of silently reading everything. An explicit projects root is scoped the same way; a directory that directly holds `.jsonl` files is read as-is.

It scans transcript `.jsonl` files for `Skill` tool calls (model invocations) and `<command-name>` markers (typed slash commands), joins them with the `SKILL.md` files on disk, and writes CSV: `skill, model_invocations, typed_invocations, invocations, last_used, description_length, suggested_tier`. `--since DAYS` (default 30; `--window-days` is a deprecated alias) and `--cap` (default 600) tune the tiers. Headless `claude -p` and SDK runs are skipped unless `--all-entrypoints` (`--include-headless` is the deprecated alias). `--json` prints `{"command", "rows"}` instead of the CSV.

The CSV also carries two deprecated alias columns, `auto_tool_use` and `typed_slash` (the pre-packaging names for `model_invocations` and `typed_invocations`), so readers written against the old file keep working; `--no-legacy-columns` drops them. Anything that reads the file should call `audit/usage_csv.py`'s `load_usage(path)` instead of indexing by column name: it accepts both header sets, parses the counts and fills `invocations`, and raises `UsageSchemaError` naming the columns it found when the file is not a usage CSV. `audit.py` uses it.

| Old column (schema 1) | Now |
|---|---|
| `auto_tool_use` | `model_invocations` |
| `typed_slash` | `typed_invocations` |
| `override`, `sessions` | dropped (`audit.py` reads overrides from `settings.json`) |

| Tier | Rule | Suggested override |
|---|---|---|
| `keep` | Used in the window, listing within the cap | none |
| `trim` | Used in the window, `description` + `when_to_use` over the cap | shorten; move triggers to `## More triggers` |
| `user-invocable-only` | Used in the window but only ever typed as `/name` | `skillOverrides: user-invocable-only` |
| `name-only` | Unused in the window, or never used | `skillOverrides: name-only` |

Caveats: the tier is a suggestion from usage counts alone. `user-invocable-only` stops model invocation entirely, so apply it only to skills you always type. `name-only` listings give the model only a name to go on; in a trigger A/B, skills that were `name-only` fired less often than fully listed ones. Transcripts you have deleted or never kept undercount usage. Skills shipped by plugins are only included if you pass their directory with `--skills-dir`.

## Cap skill descriptions: `cdiet lint skills`

```bash
cdiet lint skills ~/.claude/skills            # scans every SKILL.md below
cdiet lint skills path/to/SKILL.md --cap 400
cdiet lint skills ~/.claude/skills --settings ~/.claude/settings.json   # skip name-only / hidden skills (their description never loads)
```

Exits 0 when clean, 1 when any skill's `description` + `when_to_use` exceeds the cap (default 600 characters), 2 on usage errors, 3 when no `SKILL.md` is found or a `--settings` file is missing. For each violation it prints the lengths and suggests keeping the core sentence in the description and moving extra trigger phrases to a `## More triggers` section in the body, which loads only after the skill fires. In a trigger check, trimmed descriptions with the overflow moved there still fired 9 of 9 times. The linter reports only; it does not rewrite files.

## Lean subagent: `agents/lean.md`

A subagent definition with the tools `Bash, Read, Edit, Write, Grep, Glob, WebSearch, WebFetch` and a short prompt. Copy it to `.claude/agents/lean.md` (project) or `~/.claude/agents/lean.md` (user) and use it as the default agent type for workflow fan-out. A custom subagent with a six-tool allowlist (before web tools were added, about +0.9k) started at about 9.6k tokens against roughly 43k for the default. It has no `Skill` tool, so it gets no skills listing, and no MCP tools. Do not use it for tasks that need either.

## Tests

```bash
python3 -m unittest discover -s tests && python3 -m unittest discover -s ab/tests
```

The tests use synthetic transcripts and skills generated in a temp directory and a fake `claude` executable; they make no model calls. They are not part of `npm test`, which runs only the TypeScript suites.
