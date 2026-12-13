#!/usr/bin/env bash
# Real INTERACTIVE start tokens: one fresh session for the baseline, then one per tool removed
# with --disallowedTools. `claude -p` reads ~21k low (no Artifact tool, smaller system prompt), so
# use this when the question is "what does a real session start at".
#
# Usage: probe-interactive.sh --model ID [options] [TOOL ...]    default tools: Artifact Workflow Agent AskUserQuestion
#   --model ID       required: explicit model id passed to claude (the bare alias haiku is refused)
#   --deadline SECS  seconds to wait per session (default 90; env PROBE_WAIT)
#   --keep-api-key   keep ANTHROPIC_API_KEY in the session (default: unset it, so the subscription is used)
#   --dry-run        print the planned sessions (tool, claude command line) and exit 0; starts no tmux, no claude
#   --out DIR        results dir (default ./probe-out; env PROBE_OUT); log: DIR/probe.log, rows: probe.jsonl
#   --cwd DIR        trusted dir to start sessions in (default $PWD; env PROBE_CWD; a new folder stops on the trust prompt)
#   --config-dir DIR export CLAUDE_CONFIG_DIR for the sessions and the transcript lookup
#   --quiet          no progress lines on stdout (the log file still gets them)
#   -h, --help       this text
# Env:   LAUNCH_SHELL run claude through a shell, e.g. "zsh -ic" when `claude` is a function in your rc
#        PROBE_START seconds for the prompt to reach the session (default 45). If no transcript holds
#                    the prompt by then, the run aborts (exit 3) with the pane saved to the out dir, rather
#                    than idling the deadline on every remaining session.
# Exit: 0 ok, 2 usage (no --model, bad flag), 3 environment (no tmux, a session never started or finished).
# Sessions run on a private tmux server (its own -L socket), so nothing touches a tmux you are inside.
# Needs tmux. The prompt goes in as an argument: a bare `claude` may open agent view, where
# tmux send-keys lands in the draft box and never submits. Run it twice: agent view can hand
# you a pre-warmed session that still has the old settings, so the first base row can be stale.
# The prompt goes after `--`: a wrapper that puts a variadic option such as `--add-dir <dirs...>`
# in front of your args would otherwise swallow it, and the session opens empty.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
usage() { sed -n '2,/^set -u/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; }
die() { echo "$1" >&2; exit "${2:-2}"; }
MODEL=""; DEADLINE=""; KEEP_KEY=0; DRY=0; QUIET=0; CFG=""; TOOLS=()
OUT=${PROBE_OUT:-./probe-out}; CWD_IN=${PROBE_CWD:-$PWD}
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --model) [ $# -ge 2 ] || die "--model needs a value"; MODEL=$2; shift 2 ;;
    --deadline) [ $# -ge 2 ] || die "--deadline needs a value"; DEADLINE=$2; shift 2 ;;
    --keep-api-key) KEEP_KEY=1; shift ;;
    --dry-run) DRY=1; shift ;;
    --out) [ $# -ge 2 ] || die "--out needs a value"; OUT=$2; shift 2 ;;
    --cwd) [ $# -ge 2 ] || die "--cwd needs a value"; CWD_IN=$2; shift 2 ;;
    --config-dir) [ $# -ge 2 ] || die "--config-dir needs a value"; CFG=$2; shift 2 ;;
    --quiet) QUIET=1; shift ;;
    --) shift; while [ $# -gt 0 ]; do TOOLS+=("$1"); shift; done ;;
    -*) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
    *) TOOLS+=("$1"); shift ;;
  esac
done
[ -n "$MODEL" ] || die "--model is required: name an explicit model id (see -h)"
case "$MODEL" in haiku|Haiku|HAIKU) die "the bare alias \"$MODEL\" is not accepted; pass an explicit model id with --model" ;; esac
WAIT=${DEADLINE:-${PROBE_WAIT:-90}}
case "$WAIT" in ''|*[!0-9]*) die "--deadline must be a whole number of seconds, got: $WAIT" ;; esac
[ "$WAIT" -ge 1 ] || die "--deadline must be >= 1"
START=${PROBE_START:-45}; SH=${LAUNCH_SHELL:-}
if [ -n "$CFG" ]; then case "$CFG" in "~"/*) CFG="$HOME/${CFG#"~/"}" ;; esac; export CLAUDE_CONFIG_DIR=$CFG; fi
CWD=$(cd "$CWD_IN" 2>/dev/null && pwd -P) || die "--cwd is not a directory: $CWD_IN"
[ ${#TOOLS[@]} -eq 0 ] && TOOLS=(Artifact Workflow Agent AskUserQuestion)
[ "$KEEP_KEY" = 1 ] || unset ANTHROPIC_API_KEY
MQ=$(printf '%q' "$MODEL")
cmdline() { printf 'claude --model %s%s -- "Reply with exactly: OK [%s]"' "$MQ" "${2:+ $2}" "$1"; }
if [ "$DRY" = 1 ]; then
  R=$(date +%H%M%S)
  echo "plan: ${#TOOLS[@]} tool(s) + 3 baseline sessions, deadline $WAIT s, cwd $CWD, out $OUT"
  echo "base-$R: $(cmdline "base-$R" "")"
  for tool in "${TOOLS[@]}"; do echo "no-$tool-$R: $(cmdline "no-$tool-$R" "--disallowedTools $tool")"; done
  echo "base2-$R: $(cmdline "base2-$R" "")"
  exit 0
fi
command -v tmux >/dev/null || die "needs tmux" 3
mkdir -p "$OUT" || die "cannot create $OUT" 3
LOG=$OUT/probe.log; ROWS=$OUT/probe.jsonl
PROJ=${CLAUDE_CONFIG_DIR:-$HOME/.claude}/projects/$(printf '%s' "$CWD" | sed 's#[^A-Za-z0-9]#-#g')
say() { if [ "$QUIET" = 1 ]; then echo "$1" >> "$LOG"; else echo "$1" | tee -a "$LOG"; fi; }
SOCK="ctxprobe$$"; tm() { env -u TMUX -u TMUX_PANE tmux -L "$SOCK" "$@"; }
trap 'tm kill-server 2>/dev/null' EXIT; trap 'exit 130' INT TERM
probe() { # tag, extra flags
  local tag=$1 flags=$2 s="probe$$$RANDOM" f="" t="" t0=$SECONDS
  say "$(date +%T) start $tag ($flags)"
  local run; run=$(cmdline "$tag" "$flags"); [ -n "$SH" ] && run="$SH '$run'"
  tm new-session -d -s "$s" -x 200 -y 50 -c "$CWD" "$run" \; set-option -t "$s" remain-on-exit on
  while [ $((SECONDS-t0)) -lt "$WAIT" ]; do
    sleep 2
    f=$(grep -l -F "OK [$tag]" "$PROJ"/*.jsonl 2>/dev/null | head -1)
    [ -n "$f" ] && grep -q '"end_turn"' "$f" && break
    if [ -z "$f" ] && { [ $((SECONDS-t0)) -ge "$START" ] || [ "$(tm display -p -t "$s" '#{pane_dead}' 2>/dev/null)" != 0 ]; }; then
      tm capture-pane -p -t "$s" > "$OUT/$tag.pane.txt" 2>/dev/null; tm kill-session -t "$s" 2>/dev/null
      echo "$(date +%T) ABORT $tag: the prompt never reached a session within $((SECONDS-t0))s (no transcript in $PROJ holds it)." | tee -a "$LOG" >&2
      echo "  Screen: $OUT/$tag.pane.txt. Launched: $run" | tee -a "$LOG" >&2
      echo "  Usual causes: a trust or login prompt, agent view, or a shell wrapper that dropped the prompt." | tee -a "$LOG" >&2
      exit 3
    fi
  done
  tm kill-session -t "$s" 2>/dev/null
  [ -n "$f" ] && t=$(python3 "$HERE/start_tokens.py" "$f" --json | python3 -c 'import json,sys;r=json.load(sys.stdin);print((r[0]["settled"] or r[0]["start"]) if r else "")')
  printf '{"variant": "%s", "start_tokens": %s}\n' "$tag" "${t:-null}" | tee -a "$ROWS" "$LOG"
  [ -n "$t" ] || { echo "$(date +%T) ABORT $tag: no finished first turn within ${WAIT}s ($f)" | tee -a "$LOG" >&2; exit 3; }
}
R=$(date +%H%M%S)
probe "base-$R" ""
for tool in "${TOOLS[@]}"; do probe "no-$tool-$R" "--disallowedTools $tool"; done
probe "base2-$R" ""
echo "$(date +%T) DONE" >> "$LOG"; echo "rows:"; grep -- "-$R\"" "$ROWS"
