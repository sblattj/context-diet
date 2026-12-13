# Skill-trigger A/B pipeline

Measures whether a skill-visibility change (for example moving skills to `name-only` in `skillOverrides`) still lets the model pick the right skill, using **real prompts mined from your own session logs**. Part of the context-diet kit (see [docs/CONTEXT-DIET.md](../docs/CONTEXT-DIET.md)). Python 3.9+, standard library only. Order: mine, filter, arms, synth (optional), run, report. Run every step as `cdiet ab STEP` (`cdiet ab mine`, `cdiet ab arms`, ...); the old script paths (`python3 ab/mine.py`) still work with the same flags and exit codes. The diagram below uses the script names.

```
transcripts --mine.py--> candidates.jsonl --filter.py--> cases.jsonl --run.py--> results.jsonl --report.py--> tables
                                      skills dir --make_arms.py--> arms/*.json ----^
```

## Billing: unset `ANTHROPIC_API_KEY`

Every model call is `claude -p ...` in a subprocess. With `ANTHROPIC_API_KEY` set, Claude Code bills that API key; without it, your subscription login is used. Every model command (`filter`, `synth`, `run`, `quick`, `suite`, and `client probe` / `run`) **strips the key from the child environment by default**; `--keep-api-key` disables that (`suite` passes it on to `run`). `client` strips only `ANTHROPIC_API_KEY`: before, it passed through to every client. Other variables such as `OPENAI_API_KEY` are untouched. Every call has a hard wall-clock `--deadline` (the whole process group is killed) and bounded output (captured stdout is capped; `filter.py` also sets `CLAUDE_CODE_MAX_OUTPUT_TOKENS`).

## Model: always explicit

`filter`, `synth`, `run`, `quick`, `suite` and `client probe` / `run` require `--model` and have no implicit default. Name an explicit model id (`MODEL_ID` below); the bare alias `haiku` is rejected. Any other value is passed through to `claude --model`. Pin the same id across arms and rounds so results compare.

## Shared flags

Every `cdiet ab` step takes `--config-dir DIR` (exports `CLAUDE_CONFIG_DIR` for the step), `--now ISO` and `--quiet` (drops informational notes; warnings and errors still print). `report`, `verdict` and `client check` also take `--json`, and the JSON carries a `"command"` key. The model steps (`filter`, `synth`, `run`, `quick`, `suite`, `client probe` / `run`) add:

- `--dry-run`: print `dry-run: planned model calls = N` and the first command line, call nothing. It needs no `claude` binary. `client --dry-run` prints the planned client command lines and the run count.
- `--keep-api-key`: see Billing.
- `--deadline SECS`: hard wall-clock limit per call; must be greater than 0.

A missing `claude` binary exits 3, not a crash.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | ok |
| 1 | findings: `verdict` park, errored runs in `quick`, an arm over the error cap in `suite`, a failed selftest or check |
| 2 | usage: bad flags, a bad `--set`, a malformed prompts line, a refused path, bad input, a rule mismatch |
| 3 | environment: missing dir, file or binary (skills dir, base settings, results, rule, hidden file, `claude`), no sessions for the scope, an arm build or `run.py` failure inside `suite` |

## Walkthrough

```sh
# 1. Mine. Default root: $CLAUDE_CONFIG_DIR/projects, else ~/.claude/projects.
cdiet ab mine --all-projects --out work/candidates.jsonl --since 30 --max-negatives 150
```
Scope: without `--all-projects`, `mine.py` reads only the current directory's project (`<root>/<slug of cwd>`, slug = absolute path with every non-alphanumeric char turned into `-`), or the one named by `--project PATH`, and exits 3 if that project has no session dir. `--since DAYS` is the window (`--days` is a deprecated alias; 0 keeps everything). An explicit root (`mine.py /some/projects ...`) is scoped the same way; a directory that directly holds `.jsonl` files, or an explicit file, is read as-is.

A user prompt whose turn called `Skill(x)` is a positive labelled `x` (several skills in one turn: any is accepted). Short prompts whose turn called no skill are negatives. Positives that literally name the skill get `explicit: true`. Typed slash commands, tool results, meta/caveat messages and subagent (sidechain) turns are skipped; prompts are de-duplicated. Headless sessions (`claude -p`, SDK: any `entrypoint` other than `cli`) are skipped too, because those are your own A/B and eval runs; `--all-entrypoints` keeps them (`--include-headless` is a deprecated alias).

```sh
# 2. Filter with a cheap judge (batches of 25; keeps prompts understandable without prior context)
cdiet ab filter work/candidates.jsonl --out work/cases.jsonl --model MODEL_ID
```
Mined negatives are noisy (some no-skill turns *should* have used a skill): relabel by hand before trusting the negative fire rate.

**Selftest.** Before judging anything, `filter.py` runs the judge on 12 committed, clear-cut prompts (`ab/fixtures/selftest/filter.jsonl`: 6 self-contained requests it must keep, 6 replies or noise it must drop). It aborts with `ABORT: judge selftest failed ...` (exit 1) if agreement with the labels is below `--selftest-min` (default 10 of 12). Every disagreement is printed. This catches judge drift, which would otherwise silently bias which prompts reach the recall arms. `--selftest` runs only the check (exit 0 pass, 1 fail); `--no-selftest` skips it. The selftest costs 1 model call, reported in the final summary line (`N selftest calls`).

```sh
cdiet ab filter --selftest --model MODEL_ID
```

```sh
# 2b. Synthetic positives for skills with no (or too few) mined positives (the issue added 14)
cdiet ab synth work/cases.jsonl --skills-dir "$HOME/.claude/skills" --arms work/arms/*.json \
    --min-positives 1 --per-skill 2 --model MODEL_ID
```
Appends `"synthetic": true` positives (same schema, `explicit: false`) to `cases.jsonl`, generated from each skill's name and description through the same `claude -p` path as `filter.py` (your `--model`, deadline, key stripped). Prompts that name the skill, duplicates of existing cases, and skills hidden from the model (`user-invocable-only`/`off` in any `--arms` file, or `disable-model-invocation: true`) are skipped. `--min-positives` defaults to 1 and `--per-skill` to 2. `--dry-run` lists what would be generated. Run it after `make_arms.py` so `--arms` exists, and re-run `run.py` afterwards (it only runs the new cases). `report.py` excludes synthetic cases by default (`--synthetic include|only` to change) and prints their recall on a separate line, so real recall is not inflated.

**Selftest.** `synth.py` first generates 3 prompts for a synthetic fixture skill (`ab/fixtures/selftest/synth.json`). It aborts (exit 1) unless the reply parses, has exactly 3 non-empty prompts, and none contains the skill's literal name. One PASS/FAIL line per check. `cdiet ab synth --selftest --model MODEL_ID` runs only the check; `--no-selftest` skips it (`--dry-run` makes no calls, so it never runs it). The call count appears in the summary line.

```sh
# 3. Arms: complete skillOverrides maps; each arm pins every skill explicitly. First --arm = baseline.
cdiet ab arms --skills-dir "$HOME/.claude/skills" --out work/arms \
    --arm before --arm after --set 'after:jira-*=name-only' --set 'after:rarely-used=name-only'
# states: on | name-only | user-invocable-only | off. --set is ARM:GLOB=STATE, applied in order.
# Usage errors exit 2; a missing skills dir, base settings file or no skills found exits 3.
# To compare against your setup as it is today, start every arm from your settings:
#   --base-settings ~/.claude/settings.json --arm current --arm after --set 'after:x=name-only'

# 4. Run (resumable; re-run the same command after an interruption)
cdiet ab run --cases work/cases.jsonl --arms work/arms --out work/results.jsonl --reps 2 --workers 3 --model MODEL_ID
tail -f work/results.jsonl.progress     # in another terminal
```
Each run is `claude -p <prompt> --model <id> --settings <arm>.json --tools Skill Read Grep Glob --strict-mcp-config --mcp-config '{"mcpServers":{}}' --max-turns 2 --output-format stream-json --verbose` in an empty temp directory (read-only tools, no MCP: side-effect free). It records the `Skill` tool_use names and the first assistant turn's `usage` (input + cache creation + cache read = start tokens). Results are append-only; keys are `arm|case|rep`; finished keys are skipped, errored keys are retried. Positives whose expected skills are all `user-invocable-only`/`off` in an arm are excluded by design (recorded, no call made). Skills are installed where Claude Code finds them (your user skills dir, or `.claude/skills` under `--cwd`).

```sh
# 5. Report
cdiet ab report work/results.jsonl
```
Per arm: recall (all / implicit), wrong-skill rate, fire rate on negatives, median start tokens, each with a Wilson 95% CI. For every non-baseline arm: an exact two-sided McNemar test (binomial on discordant pairs) over per-case majority outcomes across reps, plus per-skill regressions. `--json` for machine output, `--baseline NAME` to change the baseline.

**Token savings.** For each case, `report.py` takes the median start tokens over that case's usable reps, per arm, and pairs each non-baseline arm with the baseline on cases where both have a value. The per-case ratio is arm/baseline. The report shows the geometric-mean ratio as a percent change, a 95% percentile bootstrap interval (cases resampled with replacement, 2000 resamples, seeded by `--seed`, default 0), and an exact two-sided sign test on cheaper vs costlier cases (ties excluded):

    slim start tokens vs base: -25.9% [-30.9, -16.0] (geo-mean, 95% bootstrap, 8 cases); cheaper on 7/8, sign p = 0.07

With fewer than 2 paired cases the line reads `n/a (k paired cases)`. The same numbers are under `savings.<arm>` in `--json` output.

## Is this cut safe? (`noninferiority.py`)

`cdiet ab report` describes a round; `cdiet ab verdict` (`noninferiority.py`) decides one. It pairs a baseline and a candidate row by `(case, rep)` (two results files, or one file with both arms split by `--arm-field`, default `arm`), drops `--exclude-cases` (a frozen floor list), and splits expected skills into visible and hidden (`--commands-dir` scans for `disable-model-invocation: true`; `--hidden`/`--hidden-file` name them directly).

```sh
cdiet ab verdict work/base.jsonl work/slim.jsonl --commands-dir .claude/commands --exclude-cases floor.txt
cdiet ab verdict work/results.jsonl --base-arm before --arm after --rule rule.json --rule-sha256 HEX --json
```

Default rule: KEEP iff the `recall_visible` paired delta has a 95% CI lower bound >= -5 pp and neither `wrong_pick` nor `false_fire` is worse beyond its CI (the lower bound of the increase stays <= 0). `--decide`, `--margin-pp`, `--harm-margin-pp`, `--alpha`, `--sides` and `--cluster` change it; `recall_pure_visible` and `recall_mixed` are shown but never decide unless the rule names them, so there is no post-hoc subsetting. Recall is scored conservatively: the baseline hits on any expected skill, the candidate only on a visible one. Output is a text table or a `--json` verdict `{keep, reasons, warnings, metrics: {name: {delta_pp, ci_pp, n, base, arm, discordant, mcnemar_p, pass, decides}}, n, rule, ...}` plus median start tokens and the same savings CI as `report.py`. Exit 0 keep, 1 park, 2 usage or rule error (a `--rule-sha256` mismatch included), 3 a results, rule or hidden file is missing. `--json` adds `"command": "ab verdict"`, errors too.

**Pre-registration.** Write the rule before the data:

```json
{"alpha": 0.05, "sides": 2, "cluster": "case",
 "metrics": {"recall_visible": {"margin_pp": 5}, "wrong_pick": {}, "false_fire": {}},
 "exclude_cases": ["c07"], "hidden": ["tools:deploy"]}
```

Record `shasum -a 256 rule.json` with the plan. `--rule` stamps `rule_sha256` into the output, refuses flags the file fixes, and `--rule-sha256 HEX` turns any later edit into `keep: false`, exit 2.

**Method.** The CI is the normal approximation on the paired difference with a case-clustered (sandwich) standard error, because reps of one prompt are correlated and independent-pair errors come out too narrow. At 300 to 500 pairs this is accurate above about 10 discordant pairs and a bootstrap would not fix sparse discordance, so below 10 the verdict warns and a zero variance falls back to one pseudo-discordant pair.

The default is two-sided 95% (z 1.96, matching the rule above), while `report.py`'s non-inferiority line is one-sided (z 1.645) at the prompt level after rep aggregation, so their bounds differ. `--exclude-cases` and `--commands-dir` given beside a `--rule` without those keys are allowed and not covered by the sha; the resolved `hidden` and `excluded_cases` lists are in the output for audit.

## Testing a candidate from `cdiet plan` / `cdiet apply`

`cdiet apply plan.json --arm diet` writes the full candidate settings to `arms/diet.json` and never touches your live files. Use it as an arm next to your current settings:

```sh
cdiet ab quick --prompts prompts.tsv --a ~/.claude/settings.json --b arms/diet.json --reps 3 --model MODEL_ID
cdiet ab run --cases work/cases.jsonl --arms arms/current.json arms/diet.json --out work/results.jsonl --model MODEL_ID
```

`arms/current.json` is a copy of your live settings (the baseline arm comes first). Add `--dry-run` first to see the call count. Keep the change only if `cdiet ab verdict` says keep. See `docs/RUNBOOK.md` for the whole loop.

## Quick version

`quick_ab.py` is the single-file check for hand-written prompts (`skill<TAB>prompt` per line) and two settings files:
```sh
cdiet ab quick --prompts prompts.tsv --a work/arms/before.json --b work/arms/after.json --reps 3 --model MODEL_ID
```
A run that exceeds `--deadline` or exits nonzero is left out of every count, shown as `(N err)` on its row and on an `errored runs:` summary line, and makes the exit code 1 (it was 2). A malformed prompts line exits 2. A prompt with no ok runs in an arm is left out of McNemar. Progress lines are flushed, so you can tail a redirected output file while it runs.

## Whole suite in one command (`suite.py`)
`suite.py` wraps steps 3 to 5 for a workspace whose `.claude/skills` (and `.claude/commands`) you want to test. It builds the arms, splits the cases, plans the call count, runs `run.py` arm by arm and writes one report per split. `--keep-api-key` goes through to `run.py`.
```sh
cdiet ab suite --workspace ~/scratch/my-project --cases work/cases.jsonl --out work/suite-1 \
    --model MODEL_ID --arm baseline,control --split splits.json --reps 2 --workers 2 --refuse ~/dev/my-project
cdiet ab suite ... --dry-run        # prints the planned call count and the first claude command; no model call
```
- Arms: `baseline` (`{"skillOverrides":{}}` in the workspace), `control` and `control-on` (`make_rename_arms.py --control`, `--state on`), `desc-blank` (every skill and command `name-only`), or any arm `.json` you built (its `.meta.json` is copied). Control arms run in a copy of the workspace `.claude`; the workspace itself is only read.
- Splits: optional `--split` JSON, for example `{"starters": ["deploy", "release"], "slow": {"tags": ["slow"]}}`. A case goes to the first split whose skills meet its expected names or whose tags meet its `tags`; the rest go to `headline`. Cases with `prior_turns` are skipped and listed in the manifest. Cases may use the kit schema (`label`/`skills`) or `kind`/`expected`/`expected_any`.
- Profiles: optional `--profiles` JSON `{"stock": {"claude_args": ["--setting-sources", "project,local"], "env": {}}}`, merged into every arm meta; each profile gets its own subdir.
- Output: `manifest.json` (kit sha, workspace sha, cases sha256, counts, planned calls, runner snapshot), `progress.log`, `results-<split>.jsonl`, `report-<split>.txt|json`.
- Bounds and resume: per-call `--deadline`; the run stops with exit 1 (it was 4) when an arm's errors exceed `--max-error-rate` (default 0.2) of its finished calls. Other exits: a refused path is 2 (it was 3); a failed arm build or a failed `run.py` is 3. Re-run the same command on the same `--out` to resume: finished keys are skipped, errored keys retried.
- Snapshot: run as a script, `suite.py` copies `ab/*.py` to a private temp dir and re-executes from there, so editing the kit mid-run cannot change a live run. The manifest records the snapshot path and `runner_sha256`; the snapshot is removed on exit.

Tests: `ab/tests/test_suite.py` (the fake `claude`; no network).

## Cost notes

Runs = cases x arms x reps. The issue's reference run (98 cases, 2 arms, 2 reps) was 448 runs per round on Sonnet. A run is about 1 to 2 model turns with a start context of roughly 17k to 36k tokens depending on your setup, so budget accordingly; try `--limit 10 --reps 1` first. Filtering is 1 model call per 25 candidates. `--model` picks the model for every step; keep `--workers` low enough to stay under rate limits.

## Tests

```sh
python3 -m unittest discover -s ab/tests
```
Synthetic transcripts and a fake `claude` binary on `PATH`; no network or credits.

## Rename arms: does a better NAME help a name-only skill?

For a `name-only` skill the name is all the model sees. `make_rename_arms.py` builds an arm where chosen skills get new names (copies installed as project skills in a per-arm run dir, originals set to `off`); `run.py` runs that arm in its dir and maps fired names back, so `report.py` compares on the original names.

```sh
echo '{"boil-the-ocean": "going-all-in-or-about-to-claim-done"}' > renames.json
cdiet ab rename-arms --skills-dir ~/.claude/skills --base arms/before.json --rename renames.json --name renamed --out arms
cdiet ab run --arms arms/before.json arms/renamed.json --cases work/cases.jsonl --reps 3 --model MODEL_ID --out work/results.jsonl
```

Write the test prompts from the SKILL.md with a writer that never sees the new names, or the arm wins by construction. Measured once (7 opaque names, 35 fresh prompts x 3 reps): recall 49% -> 90%, McNemar p < 0.0001, other skills flat. A `use-this-skill-when-` prefix (`--prefix`) gained nothing over the same names and cost ~300 start tokens.

## Negative control arm

A round where nothing regresses might only mean the prompts were easy. A control arm proves the harness can see a loss. Setting skills to `off` does not work: those positives are excluded by design, so no calls are made. Instead every skill stays callable but loses its signal. It is renamed to an opaque `skill-NN` and set to `name-only`.

```sh
cdiet ab rename-arms --skills-dir ~/.claude/skills --base arms/before.json --control --out arms
```

This writes `arms/control.json`, `arms/control.meta.json` (`"control": true`) and the renamed copies. `--name` changes the arm name.

The default control removes two signals at once: the name and the listed description. That shows the harness sees a loss, but not which signal the prompts lean on. Add `--state on --name control-on` for a names-only control (opaque names, descriptions still listed). If it keeps most of baseline recall, the prompts are matched by description and description cuts can be judged; if it collapses, the round mostly measures names. For the reverse (names kept, descriptions hidden) skip the rename and write a plain arm with every skill at `name-only`.

`run.py` runs it like any arm, maps fired names back, and stamps `control: true` on its records. `report.py` labels it `[control]`, skips the regression list for it, and prints a calibration line:

    control control: recall 0% vs baseline 100% (harness can detect loss: yes; McNemar p = 0.03125)

`yes` means control recall is below baseline and McNemar p < 0.05. `no` means the prompts or model find skills without the name, so "no loss" results in that round are weak evidence. `--json` adds `controls`, `calibration`, and `control: true` on the arm and paired entries. `report.py --control ARM` marks an arm as control for results recorded without the flag.

## Other clients: does a name index replace the native skill list? (`run_client.py`)

Question: if a CLI's native skill catalog drops most skills and its instructions file instead carries ONE "name index" paragraph, does the model still find and read the right skill? `run_client.py` builds three arms per client from Claude's `skillOverrides`:

- `listed`: every model-invocable skill in the client's native catalog (today's state).
- `index`: skills that are `name-only` in `skillOverrides` are removed from the catalog, and the instructions file gets one appended paragraph: `Other skills (not listed above). When one matches the task, read <store>/<name>/SKILL.md first: a, b, c.` `<store>` is `<arms-root>/store`, symlinks to every skill dir, outside the client's skill roots.
- `hidden`: the same removal with no paragraph. This is the control: `index` has to beat `hidden` to mean anything.

A run "fires" skill X when the agent's tool calls name a path ending in `/X/SKILL.md`. Only commands are scanned, never tool output, and globs are ignored. Start tokens are the input tokens of the first model request. A positive is excluded (recorded, no call) when none of its expected skills has a `SKILL.md` in the store, e.g. a dangling link. Records use `run.py`'s keys (`arm, case, rep, label, expected, skills, start_tokens, excluded, error`, ...), plus `client`, `session_id`, `read_paths`, `exit_status`. `report.py` reads them unchanged, and `listed` is the baseline.

```sh
R=/path/to/arms-codex
cdiet ab client build --client codex --arms-root $R          # build + free check, no model call
cdiet ab client probe --arms-root $R --model MODEL_ID --arm listed --prompt "Read the SKILL.md of the skill named readback and summarize it."
cdiet ab client run --arms-root $R --model MODEL_ID --cases work/cases.jsonl --out work/codex-results.jsonl --reps 2
cdiet ab report work/codex-results.jsonl --synthetic include
```

`probe` and `run` are MODEL commands: `--model ID` is required, `--dry-run` prints the planned client command lines and spawns nothing (with `--json` it prints the planned argv), and `ANTHROPIC_API_KEY` is stripped unless `--keep-api-key`. `--overrides` defaults to `<config dir>/settings.json` (`$CLAUDE_CONFIG_DIR`, else `~/.claude`) and is only read. A missing client binary, manifest, overrides file or cases file exits 3; a failed check or an errored run exits 1.

**codex adapter.** Each arm is its own `CODEX_HOME`. It holds a symlinked `auth.json` (credentials are never copied), the live `config.toml` with every `[mcp_servers...]` table removed, `AGENTS.md` (the live `AGENTS.override.md`, plus the paragraph in `index`), and `skills/` symlinks for the visible set. codex also scans `~/.agents/skills`, which sits outside `CODEX_HOME`, so hidden skills are also turned off with `[[skills.config]] name = "<n>" enabled = false`. codex leaves a skill out of its catalog when that skill's `agents/openai.yaml` sets `policy.allow_implicit_invocation: false`, and those skills stay out of every arm. Front-matter `disable-model-invocation` is ignored by codex. `build`/`check` render each arm with `codex debug prompt-input` (free) and print PASS/FAIL per arm: the catalog equals the plan, `AGENTS.md` is loaded, and the paragraph is present exactly once in `index` and absent elsewhere.

Runs go through ach, so they show up in `ach dash`: `bun ach.ts run --agent codex --wall-ms <deadline> --extra-args=--skip-git-repo-check --sandbox read-only --json <prompt>`. Each run gets a fresh empty cwd under `<arms-root>/cwd/`. `CODEX_HOME` passes through ach to codex because ach scrubs env only when a sandbox policy flag such as `--permission-mode` is given, and none is. Reads are detected from ach's `tool_call` events and from the arm's codex rollout (`<arm>/sessions/.../rollout-*<sessionId>.jsonl`, `custom_tool_call` / `function_call` items). Start tokens come from the rollout's first `token_count.last_token_usage.input_tokens`. ach's `tokens[0].inputTokens` covers the whole codex turn (every request, minus cache reads), so it is never used. Keep `--workers` at 1 or 2, because runs in one arm share that arm's sqlite state.

**agy adapter** (Google Antigravity CLI, `--client agy`). Each arm is its own `HOME`, because every root agy reads is HOME-relative: `~/.gemini/config/GEMINI.md` (and `AGENTS.md`, a symlink to it, deduped by agy), `~/.gemini/config/skills`, `~/.agents/skills`, and the app data under `~/.gemini/antigravity-cli`. agy keeps its OAuth token in the macOS login keychain and reaches it through `$HOME/Library/Keychains`, so each arm symlinks that directory (nothing is copied). An arm holds the keychain symlink, `antigravity-cli/settings.json` with only the live `model` plus `permissions.allow: ["read_file(*)"]`, `GEMINI.md` (the live one, plus the paragraph in `index`), and `.gemini/config/skills/<name>` symlinks for the visible set. There is no MCP config, no hooks.json and no `~/.agents`. agy leaves out a skill whose front matter sets `disable-model-invocation: true`. Headless print mode auto-denies every tool that needs approval, so without the read rule a SKILL.md read is refused and the run looks like a miss. Every other tool (shell, edits) stays denied, which keeps runs effectively read-only. `check` is free. It lists what agy will scan under the arm HOME, so the "+N system" figure counts the builtin skills agy installs, not the ones it lists. Passing `run --verify-prompt` records `prompt_catalog`, the `<skills>` block the model actually got, decoded from the run's conversation db (`antigravity-cli/conversations/<id>.db`, `gen_metadata`). Builtin skills show up there as `system`.

Runs call `agy -p <prompt> --output-format stream-json --print-timeout <deadline>s` directly (agy is not an ach agent), with HOME set to the arm and a subprocess wall-clock deadline of deadline + 30 s. Each model request is a `step_update` with `step_type: agent_response` and its own `usage`. Start tokens are the first of these (`input_tokens + cache_read_tokens`). The final `result.usage` is the whole-turn sum: on a two-request run it was 28287 + 2056 = 30343. Reads are detected from `step_type: tool` events' `tool_info.parameters` (for example `view_file {"AbsolutePath": ".../<name>/SKILL.md"}`). Tool outputs are not scanned. If a run reports `read_file` in `denied_actions` (agy then says SUCCESS with an empty response), it is recorded as an error, so a resumed run does it again instead of counting it as a miss. The raw stream is kept as `<cwd>/.agy-stream.jsonl`. Keep `--workers 1`, because every arm shares the one login keychain.

**omp adapter** (oh-my-pi, `--client omp`). Each arm is its own agent dir via `PI_CODING_AGENT_DIR=<arm>` (`OMP_PROFILE`/`PI_PROFILE`/`PI_CONFIG_DIR` are dropped from the env). omp scans `<agent dir>/skills`, `~/.claude/skills`, `~/.codex/skills`, `~/.agents/skills`, project dirs and third-party sources such as Claude plugin caches; a third-party source is on whenever any of the Claude/Codex/Pi toggles is on. So the arm's `config.yml` (the live one with its `skills:` block replaced) sets all seven `skills.enable*User/Project` toggles to false and lists the arm's `skills/` as the one `skills.customDirectories` entry, which omp scans unconditionally. omp hides a skill whose front matter sets `hide` or `disable-model-invocation` to true, or has no description; those stay out of every arm. Credentials live in the live `agent.db`, which an arm must not share, so provider keys must come from the environment (e.g. the provider's `*_API_KEY`). `build`/`check` start `omp --mode rpc` and send `get_state` (no model call): the returned system prompt's `<skills>` block is the catalog, and `<file path="<arm>/AGENTS.md">` proves the instructions file loaded.

Runs call `omp -p --no-title --session-dir <cwd>/.omp-session --max-time <deadline> --tools read,grep,glob <prompt>` directly (`--omp-tools` changes the list; bash/write are off by default because omp has no read-only sandbox). The session JSONL's assistant `toolCall` blocks are scanned: a `read` of `skill://<name>` is omp's native skill load (`native_skills`), and read paths / bash commands go through the `SKILL.md` path detector. Start tokens are the first assistant message's `usage.input + cacheRead + cacheWrite`.

**Adding a client** (another CLI, ...): write a class with `discover()`, `build_arm(arm, root, plan, catalog)`, `check_arm(root, cwd)` and `run(prompt, root, cwd, opts)` (returns `read_skills, native_skills, start_tokens, error, session_id, read_paths`), then register it in `ADAPTERS`. `native_skills` is for clients that have a real skill-invocation event. An adapter can define `model_invocable(skill_dir)` when its catalog rule differs from codex's. Constructor keywords are matched by name, so an adapter only gets the CLI flags it accepts.

Tests: `ab/tests/test_run_client.py` (a fake `codex`, a fake ach-running `bun` and a fake `agy`; no network); `ab/tests/test_run_client_omp.py` (a fake `omp`).
