#!/usr/bin/env bash
# Publish (or update) a claude.ai Artifact from a throwaway side session, so your normal sessions
# can keep the Artifact tool off (it adds ~12-16k start tokens to every session).
# MODEL command: it starts a side `claude` session in tmux, so --model is required.
#
# Usage: publish-artifact.sh FILE [EXISTING_ARTIFACT_URL] --model ID [--deadline SECS] [--keep-api-key]
#                            [--dry-run] [--config-dir DIR] [--quiet] [-h]
#   --model ID        required: explicit model id for the side session (the bare alias haiku is refused)
#   --deadline SECS   give up waiting for the URL after SECS seconds (default 180); --timeout is a deprecated alias
#   --keep-api-key    keep ANTHROPIC_API_KEY in the side session (default: unset it, so a subscription login is used)
#   --dry-run         print the side-session command line and exit 0 (no tmux, no claude, no log)
#   --config-dir DIR  Claude config dir (default: $CLAUDE_CONFIG_DIR, else ~/.claude)
#   --quiet           drop informational notes on stderr
# Exit: 0 URL printed; 2 usage (bad flags, missing --model, bad file or quotes); 3 environment (no tmux,
# tmux failed, no URL before the deadline).
# Prints the artifact URL on success. Log: ${PUBLISH_LOG:-/tmp/publish-artifact.log} (includes the
# side session's screen on timeout). Safe to call from inside a Claude Code session: it drops the
# child-session env and forces transcript persistence, which it needs to read the URL back.
# Env: PUBLISH_CWD  a TRUSTED dir to start the side session in (default: $HOME); a new folder stops on the trust prompt
#      PUBLISH_NOTE  text appended to the side session's prompt, e.g. the user's explicit OK to publish a page its rules would refuse
#      LAUNCH_SHELL run claude through a shell, e.g. "zsh -ic" when `claude` is a function in your rc (default: none)
# Keep Artifact off with `export CLAUDE_CODE_DISABLE_ARTIFACT=1` in your shell rc, NOT with
# enableArtifact:false in settings.json: nothing overrides that key, so this script couldn't turn it back on.
set -u
usage() { sed -n 2,26p "$0" | sed 's/^# \{0,1\}//'; }
die() { echo "$1" >&2; exit "${2:-2}"; }
F=""; URL=""; TO=180; MODEL=""; KEEP=0; DRY=0; QUIET=0; NPOS=0
while [ $# -gt 0 ]; do case $1 in
  -h|--help) usage; exit 0;;
  --model) [ $# -ge 2 ] || die "--model needs a value"; MODEL=$2; shift 2;;
  --deadline|--timeout)
    [ $# -ge 2 ] || die "$1 needs a value"
    [ "$1" = --timeout ] && DEP=1
    TO=$2; shift 2;;
  --config-dir) [ $# -ge 2 ] || die "--config-dir needs a value"; export CLAUDE_CONFIG_DIR=$2; shift 2;;
  --keep-api-key) KEEP=1; shift;;
  --dry-run) DRY=1; shift;;
  --quiet) QUIET=1; shift;;
  -*) die "unknown flag: $1 (try --help)";;
  *) NPOS=$((NPOS+1)); case $NPOS in 1) F=$1;; 2) URL=$1;; *) die "too many arguments: $1";; esac; shift;;
esac; done
[ "${DEP:-0}" = 1 ] && [ "$QUIET" = 0 ] && echo "note: --timeout is deprecated; use --deadline" >&2
[ -n "$F" ] || die "usage: publish-artifact.sh FILE [URL] --model ID [--deadline SECS] (try --help)"
[ -n "$MODEL" ] || die "--model is required: name an explicit model id (no default)"
case $(printf '%s' "$MODEL" | tr 'A-Z' 'a-z') in haiku) die 'the bare alias "haiku" is not accepted; pass an explicit model id instead';; esac
case "$MODEL" in *[!A-Za-z0-9._:@/\[\]-]*) die "--model has characters that are not allowed: $MODEL";; esac
case "$TO" in ''|*[!0-9]*|0) die "--deadline wants a positive whole number of seconds, got: $TO";; esac
[ -d "$(dirname "$F")" ] || die "no such file: $F"
F=$(cd "$(dirname "$F")" && pwd -P)/$(basename "$F"); [ -f "$F" ] || die "no such file: $F"
case "$F$URL" in *[\'\"]*) die "no quotes in path/url";; esac
case "${PUBLISH_NOTE:-}" in *[\'\"\$\`]*) die "no quotes, \$ or backticks in PUBLISH_NOTE";; esac
D=$(dirname "$F"); CWD=$(cd "${PUBLISH_CWD:-$HOME}" && pwd -P) || die "PUBLISH_CWD is not a directory"; SH=${LAUNCH_SHELL:-}
LOG=${PUBLISH_LOG:-/tmp/publish-artifact.log}; TAG="pubart-$(date +%s)-$$"; S="pubart$$"
PROJ=${CLAUDE_CONFIG_DIR:-$HOME/.claude}/projects/$(printf '%s' "$CWD" | sed 's#[^A-Za-z0-9]#-#g')
if [ -n "$URL" ]; then ACT="Read $URL with the Artifact tool (action read), then republish $F to that same url"
else ACT="Publish $F with the Artifact tool (one short generic icon word)"; fi
P="$ACT. Do not edit the file. Then reply with only the artifact URL on one line.${PUBLISH_NOTE:+ Note from the user: $PUBLISH_NOTE} [$TAG]"
# The prompt goes BEFORE --add-dir: --add-dir takes a list and would swallow it.
UNSETS="CLAUDE_CODE_DISABLE_ARTIFACT CLAUDE_CODE_CHILD_SESSION"; ENVU="-u CLAUDE_CODE_DISABLE_ARTIFACT -u CLAUDE_CODE_CHILD_SESSION"
[ "$KEEP" = 0 ] && { UNSETS="$UNSETS ANTHROPIC_API_KEY"; ENVU="$ENVU -u ANTHROPIC_API_KEY"; }
RUN="unset $UNSETS; export CLAUDE_CODE_FORCE_SESSION_PERSISTENCE=1; claude \"$P\" --model $MODEL --permission-mode acceptEdits --add-dir \"$D\""
[ -n "$SH" ] && RUN="$SH '$RUN'"
if [ "$DRY" = 1 ]; then
  echo "side session (tmux, cwd $CWD): $RUN"
  echo "env for tmux: unset ${UNSETS}${CLAUDE_CONFIG_DIR:+; CLAUDE_CONFIG_DIR=$CLAUDE_CONFIG_DIR}; deadline ${TO}s; log $LOG"
  exit 0
fi
command -v tmux >/dev/null || die "needs tmux" 3
# Private tmux server: never the caller's (or a fleet's) default socket.
SOCK="ctxpub$$"; tm() { env -u TMUX -u TMUX_PANE tmux -L "$SOCK" "$@"; }
trap 'tm kill-server 2>/dev/null' EXIT
echo "$(date +%T) $TAG start $F ${URL:-new}" >> "$LOG"
MARK=$(mktemp); touch "$MARK"
env $ENVU -u TMUX -u TMUX_PANE tmux -L "$SOCK" new-session -d -s "$S" -x 200 -y 50 -c "$CWD" "$RUN" || { rm -f "$MARK"; echo "tmux failed" >&2; exit 3; }
J=""; OUT=""
for ((i=0; i<TO/2; i++)); do
  tm has-session -t "$S" 2>/dev/null || { OUT=${OUT:-"ERROR: side session exited early"}; break; }
  [ -z "$J" ] && J=$(find "$PROJ" -name '*.jsonl' -newer "$MARK" 2>/dev/null | xargs grep -l -- "$TAG" 2>/dev/null | head -1)
  if [ -n "$J" ]; then
    # Parse the final reply: every assistant line contains "server_tool_use", so grep -v tool_use drops them all.
    OUT=$(python3 - "$J" <<'PY'
import json,re,sys
out=''
for l in open(sys.argv[1],errors='ignore'):
    try: r=json.loads(l)
    except Exception: continue
    # Only a real tool_result error counts: the phrase also appears in skill listings attached to every session.
    if r.get('type')=='user' and isinstance(r.get('message',{}).get('content'),list):
        for c in r['message']['content']:
            if c.get('type')=='tool_result' and 'No such tool available: Artifact' in json.dumps(c.get('content','')):
                out='ERROR: Artifact tool missing in side session (is enableArtifact:false in settings.json?)'
    if r.get('type')!='assistant' or r['message'].get('stop_reason')!='end_turn': continue
    for c in r['message'].get('content',[]):
        if c.get('type')=='text':
            m=re.findall(r'https://claude\.ai/(?:code/artifact/[0-9a-f-]+|artifact/[A-Za-z0-9_-]+)',c['text'])
            if m: out=m[-1]
            elif not out: out='ERROR: side session finished without a URL: '+c['text'].strip().splitlines()[0][:200]
print(out)
PY
)
    [ -n "$OUT" ] && break
  fi; sleep 2
done
rm -f "$MARK"
[ -z "$OUT" ] && { echo "--- pane at timeout:"; tm capture-pane -p -t "$S" | grep -v '^\s*$' | tail -20; } >> "$LOG"
tm kill-server 2>/dev/null
echo "$(date +%T) $TAG result ${OUT:-timeout} jsonl=${J:-none}" >> "$LOG"
case "$OUT" in https://*) echo "$OUT"; exit 0;; esac
echo "${OUT:-timeout after ${TO}s} (log: $LOG)" >&2; exit 3
