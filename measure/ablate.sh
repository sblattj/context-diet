#!/usr/bin/env bash
# Context ablation runner: run the same prompts under context variants with
# `claude -p --output-format json` and write one JSONL file per variant.
# Portable to macOS bash 3.2 (no mapfile, no associative arrays).
set -u

HERE=$(cd "$(dirname "$0")" && pwd)
OUT="./ablate-out"
REPS=1
EXPECT=""
PROMPTS_FILE=""
PROMPT="Reply with exactly: OK"
MAX_TURNS=""
MODEL=""
VARIANTS=""
DEADLINE=""
KEEP_KEY="${ABLATE_KEEP_API_KEY:-0}"
DRY=0
QUIET=0
CFG=""
CLAUDE_BIN="${CLAUDE_BIN:-claude}"

usage() {
  cat <<'USAGE'
Usage: ablate.sh -m MODEL_ID [options]

Runs each prompt under each variant (REPS times) via `claude -p` and writes
<out>/<variant>.jsonl, one row per run: start_tokens (input + cache write +
cache read), input/output/cache tokens, turns, duration_ms, wall_ms, is_error,
and pass when --expect is given.

Options:
  -v, --variants LIST   comma-separated variant names (default: baseline,no-workflow,no-skills,no-mcp,no-instructions,six-tools,six-tools-no-mcp,floor)
  -p, --prompt TEXT     single prompt (default: "Reply with exactly: OK")
  -f, --prompts-file F  file with one prompt per line (overrides --prompt)
  -n, --reps N          repetitions per prompt per variant (default 1)
  -o, --out DIR         output directory (default ./ablate-out)
  -e, --expect STR      mark a run pass/fail by whether the reply contains STR
  -m, --model ID        required: explicit model id passed as --model ID
                        (the bare alias "haiku" is rejected)
      --deadline SECS   hard wall-clock limit per claude run; a run past it is
                        killed and its row is marked is_error
      --keep-api-key    keep ANTHROPIC_API_KEY in the claude child (default: unset it)
      --dry-run         print each planned claude command line, write nothing, exit 0
                        (claude is not needed)
      --config-dir DIR  run claude with CLAUDE_CONFIG_DIR=DIR
      --quiet           no progress lines on stderr
      --max-turns N     pass --max-turns N
      --list            print the known variants and exit
  -h, --help            this help

Variants:
  baseline          your normal config
  no-workflow       --disallowedTools Workflow (the pair for no-skills)
  no-skills         --disable-slash-commands plus no Workflow tool. With skills
                    off, Claude Code inlines the workflow-authoring skill into
                    the Workflow tool (about +4k tokens), so skills cost =
                    no-workflow minus no-skills, not baseline minus no-skills
  no-mcp            --strict-mcp-config with an empty server map
  no-instructions   CLAUDE_CODE_DISABLE_CLAUDE_MDS=1 (no CLAUDE.md files)
  six-tools         --tools Bash Read Edit Write Grep Glob (omits ToolSearch:
                    MCP schemas then load in full, so this can go UP)
  six-tools-no-mcp  six-tools plus an empty MCP config
  floor             six tools, no MCP, no instructions files

Environment: CLAUDE_BIN overrides the claude executable. If ANTHROPIC_API_KEY
is set it is unset for the run so the subscription is used; pass --keep-api-key
(or set ABLATE_KEEP_API_KEY=1) to keep it.

Exit: 0 ok, 2 usage, 3 environment (no claude or python3, unreadable prompts
file, cannot create a temp or output dir).
USAGE
}

KNOWN="baseline no-workflow no-skills no-mcp no-instructions six-tools six-tools-no-mcp floor"
DEFAULT_VARIANTS="baseline,no-workflow,no-skills,no-mcp,no-instructions,six-tools,six-tools-no-mcp,floor"

while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --list) for k in $KNOWN; do echo "$k"; done; exit 0 ;;
    -v|--variants) VARIANTS="${2:-}"; shift 2 ;;
    -p|--prompt) PROMPT="${2:-}"; shift 2 ;;
    -f|--prompts-file) PROMPTS_FILE="${2:-}"; shift 2 ;;
    -n|--reps) REPS="${2:-}"; shift 2 ;;
    -o|--out) OUT="${2:-}"; shift 2 ;;
    -e|--expect) EXPECT="${2:-}"; shift 2 ;;
    -m|--model) MODEL="${2:-}"; shift 2 ;;
    --max-turns) MAX_TURNS="${2:-}"; shift 2 ;;
    --deadline) DEADLINE="${2:-}"; shift 2 ;;
    --keep-api-key) KEEP_KEY=1; shift ;;
    --dry-run) DRY=1; shift ;;
    --config-dir) CFG="${2:-}"; shift 2 ;;
    --quiet) QUIET=1; shift ;;
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done
[ -z "$VARIANTS" ] && VARIANTS="$DEFAULT_VARIANTS"
[ -n "$MODEL" ] || { echo "-m/--model is required: name an explicit model id (see -h)" >&2; exit 2; }
case "$MODEL" in
  haiku|Haiku|HAIKU) echo "the bare alias \"$MODEL\" is not accepted; pass an explicit model id with -m" >&2; exit 2 ;;
esac
case "$REPS" in ''|*[!0-9]*) echo "--reps must be a positive integer" >&2; exit 2 ;; esac
[ "$REPS" -ge 1 ] || { echo "--reps must be >= 1" >&2; exit 2; }
if [ -n "$DEADLINE" ]; then
  case "$DEADLINE" in *[!0-9.]*|*.*.*|.|'') echo "--deadline must be a positive number of seconds, got: $DEADLINE" >&2; exit 2 ;; esac
  awk -v d="$DEADLINE" 'BEGIN { exit !(d + 0 > 0) }' || { echo "--deadline must be a positive number of seconds, got: $DEADLINE" >&2; exit 2; }
fi
if [ -n "$CFG" ]; then
  case "$CFG" in "~"/*) CFG="$HOME/${CFG#"~/"}" ;; esac
  export CLAUDE_CONFIG_DIR="$CFG"
fi
say() { [ "$QUIET" = 1 ] || echo "$1" >&2; }

EMPTY_MCP='{"mcpServers":{}}'
SIX_TOOLS="Bash Read Edit Write Grep Glob"

# Sets ARGS (array) and VENV (array of NAME=VALUE) for a variant; returns 1 if unknown.
variant_config() {
  ARGS=(); VENV=()
  case "$1" in
    baseline) ;;
    no-workflow) ARGS=(--disallowedTools Workflow) ;;
    no-skills) ARGS=(--disable-slash-commands --disallowedTools Workflow) ;;
    no-mcp) ARGS=(--strict-mcp-config --mcp-config "$EMPTY_MCP") ;;
    no-instructions) VENV=(CLAUDE_CODE_DISABLE_CLAUDE_MDS=1) ;;
    six-tools) ARGS=(--tools $SIX_TOOLS) ;;
    six-tools-no-mcp) ARGS=(--tools $SIX_TOOLS --strict-mcp-config --mcp-config "$EMPTY_MCP") ;;
    floor) ARGS=(--tools $SIX_TOOLS --strict-mcp-config --mcp-config "$EMPTY_MCP"); VENV=(CLAUDE_CODE_DISABLE_CLAUDE_MDS=1) ;;
    *) return 1 ;;
  esac
  return 0
}

# Validate variants before spending anything.
OLDIFS=$IFS; IFS=,
for v in $VARIANTS; do
  variant_config "$v" || { IFS=$OLDIFS; echo "unknown variant: $v (see --list)" >&2; exit 2; }
done
IFS=$OLDIFS

if [ "$DRY" != 1 ]; then
  command -v "$CLAUDE_BIN" >/dev/null 2>&1 || { echo "claude executable not found: $CLAUDE_BIN" >&2; exit 3; }
  command -v python3 >/dev/null 2>&1 || { echo "python3 is required" >&2; exit 3; }
fi

# Collect prompts into an array (bash 3.2: no mapfile).
PROMPTS=()
if [ -n "$PROMPTS_FILE" ]; then
  [ -r "$PROMPTS_FILE" ] || { echo "cannot read $PROMPTS_FILE" >&2; exit 3; }
  while IFS= read -r line || [ -n "$line" ]; do
    [ -z "$line" ] && continue
    PROMPTS[${#PROMPTS[@]}]="$line"
  done < "$PROMPTS_FILE"
else
  PROMPTS[0]="$PROMPT"
fi
NPROMPTS=${#PROMPTS[@]}
[ "$NPROMPTS" -ge 1 ] || { echo "no prompts" >&2; exit 2; }

now_ms() { python3 -c 'import time;print(int(time.time()*1000))'; }

# claude_cmd VARIANT PROMPT_INDEX: build CMD (env words, then claude and its arguments).
claude_cmd() {
  variant_config "$1"
  extra=(--model "$MODEL")
  [ -n "$MAX_TURNS" ] && extra=(${extra[@]+"${extra[@]}"} --max-turns "$MAX_TURNS")
  envp=()
  [ "$KEEP_KEY" = "1" ] || envp=(-u ANTHROPIC_API_KEY)
  CMD=(env ${envp[@]+"${envp[@]}"} ${VENV[@]+"${VENV[@]}"} "$CLAUDE_BIN" -p "${PROMPTS[$2]}" \
       --output-format json ${ARGS[@]+"${ARGS[@]}"} ${extra[@]+"${extra[@]}"})
}

if [ "$DRY" = 1 ]; then
  OLDIFS=$IFS; IFS=,
  for v in $VARIANTS; do
    IFS=$OLDIFS
    p=0
    while [ "$p" -lt "$NPROMPTS" ]; do
      claude_cmd "$v" "$p"
      r=1
      while [ "$r" -le "$REPS" ]; do
        printf '%s prompt=%s rep=%s:' "$v" "$p" "$r"
        [ -n "$CFG" ] && printf ' CLAUDE_CONFIG_DIR=%q' "$CFG"
        printf ' %q' "${CMD[@]}"
        printf '\n'
        r=$((r + 1))
      done
      p=$((p + 1))
    done
    IFS=,
  done
  IFS=$OLDIFS
  exit 0
fi

WORK=$(mktemp -d "${TMPDIR:-/tmp}/ablate.XXXXXX") || { echo "cannot create a temp dir under ${TMPDIR:-/tmp}" >&2; exit 3; }
trap 'rm -rf "${WORK:?}"' EXIT
mkdir -p "$OUT" || { echo "cannot create $OUT" >&2; exit 3; }

# run_claude: run CMD with stdout in raw.json and stderr in err.txt; with --deadline, kill it
# when SECS pass (a background watcher, no GNU timeout needed). Sets rc.
run_claude() {
  rm -f "$WORK/deadline.hit"
  "${CMD[@]}" > "$WORK/raw.json" 2> "$WORK/err.txt" &
  local pid=$! watcher=""
  if [ -n "$DEADLINE" ]; then
    ( exec >/dev/null 2>&1; sleep "$DEADLINE"; : > "$WORK/deadline.hit"
      pkill -P "$pid" 2>/dev/null; kill "$pid" 2>/dev/null ) &
    watcher=$!
  fi
  wait "$pid"; rc=$?
  if [ -n "$watcher" ]; then
    kill "$watcher" 2>/dev/null; wait "$watcher" 2>/dev/null
    pkill -P "$watcher" 2>/dev/null
  fi
  if [ -e "$WORK/deadline.hit" ]; then
    echo "deadline ${DEADLINE}s hit: killed the claude run" >&2
    : > "$WORK/raw.json"
  fi
  return 0
}

OLDIFS=$IFS; IFS=,
for v in $VARIANTS; do
  IFS=$OLDIFS
  : > "$OUT/$v.jsonl"
  p=0
  while [ "$p" -lt "$NPROMPTS" ]; do
    r=1
    while [ "$r" -le "$REPS" ]; do
      claude_cmd "$v" "$p"
      t0=$(now_ms)
      run_claude
      t1=$(now_ms)
      rowargs=(--variant "$v" --prompt "$p" --rep "$r" --wall-ms $((t1 - t0)))
      [ -n "$EXPECT" ] && rowargs=("${rowargs[@]}" --expect "$EXPECT")
      python3 "$HERE/ablate_row.py" "${rowargs[@]}" < "$WORK/raw.json" >> "$OUT/$v.jsonl"
      say "$v prompt=$p rep=$r rc=$rc"
      r=$((r + 1))
    done
    p=$((p + 1))
  done
  IFS=,
done
IFS=$OLDIFS
say "wrote $OUT/*.jsonl"
