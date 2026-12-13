#!/usr/bin/env bash
# Check / fix how the Artifact tool is switched off.
#
# Usage: artifacts.sh [status|fix] [--config-dir DIR] [--json] [--quiet] [--dry-run] [-h]
#   status   report blocking keys in settings.json and this shell's CLAUDE_CODE_DISABLE_ARTIFACT
#            --json  print {"command","settings","settings_keys","env_disable_artifact","clean"}
#   fix      remove the blocking keys (backs settings.json up first)
#            --dry-run  print the keys it would remove, write nothing
#   --config-dir DIR  use DIR/settings.json (default $CLAUDE_CONFIG_DIR, else ~/.claude; the
#                     CLAUDE_SETTINGS env var, a full file path, still wins)
#   --quiet           drop informational text
# Exit: status 0 clean (no blocking keys AND CLAUDE_CODE_DISABLE_ARTIFACT=1), 1 not clean;
#       fix 0 ok, 3 settings.json missing or unreadable; 2 for a bad subcommand or flag.
# Recommended: `export CLAUDE_CODE_DISABLE_ARTIFACT=1` in your shell rc, and publish with tools/publish-artifact.sh.
# `fix` removes enableArtifact / disableArtifact / env.CLAUDE_CODE_DISABLE_ARTIFACT from settings.json:
# nothing overrides those keys, running sessions hot-reload them ("off" reaches live sessions, "on" never does),
# and they block the side-session publisher.
set -u
usage() { sed -n 2,16p "$0" | sed 's/^# \{0,1\}//'; }
die() { echo "$1" >&2; exit 2; }
SUB=""; JSON=0; QUIET=0; DRY=0; CFG=""
while [ $# -gt 0 ]; do case $1 in
  -h|--help) usage; exit 0;;
  --config-dir) [ $# -ge 2 ] || die "--config-dir needs a value"; CFG=$2; shift 2;;
  --json) JSON=1; shift;;
  --quiet) QUIET=1; shift;;
  --dry-run) DRY=1; shift;;
  -*) die "unknown flag: $1 (try --help)";;
  *) [ -z "$SUB" ] || die "unexpected argument: $1"; SUB=$1; shift;;
esac; done
SUB=${SUB:-status}
case $SUB in status|fix) ;; *) die "unknown subcommand: $SUB (status or fix)";; esac
[ "$SUB" = status ] && [ "$DRY" = 1 ] && die "--dry-run applies to fix only"
[ "$SUB" = fix ] && [ "$JSON" = 1 ] && die "--json applies to status only"
if [ -n "$CFG" ]; then CDIR=$CFG; else CDIR=${CLAUDE_CONFIG_DIR:-$HOME/.claude}; fi
S=${CLAUDE_SETTINGS:-$CDIR/settings.json}
case $SUB in
  status)
    python3 - "$S" "$JSON" "$QUIET" <<'PY'
import json,os,sys
p,as_json,quiet=sys.argv[1],sys.argv[2]=='1',sys.argv[3]=='1'
try: s=json.load(open(p)) if os.path.exists(p) else {}
except (OSError,ValueError) as e:
    print('cannot read %s: %s'%(p,e),file=sys.stderr); sys.exit(3)
env=s.get('env',{}) if isinstance(s,dict) else {}
bad=[k for k in ('enableArtifact','disableArtifact') if k in s]+(['env.CLAUDE_CODE_DISABLE_ARTIFACT'] if 'CLAUDE_CODE_DISABLE_ARTIFACT' in env else [])
e=os.environ.get('CLAUDE_CODE_DISABLE_ARTIFACT') or None
clean=not bad and e=='1'
if as_json:
    print(json.dumps({'command':'artifact status','settings':p,'settings_keys':bad,'env_disable_artifact':e,'clean':clean},indent=1))
elif not quiet:
    print('settings.json:', ('has '+', '.join(bad)+' (run: artifacts.sh fix)') if bad else 'clean')
    print('this shell: CLAUDE_CODE_DISABLE_ARTIFACT=%s (%s)'%(e or 'unset','new sessions start without Artifact' if e=='1' else 'new sessions get Artifact, ~12-16k more start tokens'))
sys.exit(0 if clean else 1)
PY
    exit $?;;
  fix)
    [ -f "$S" ] || { echo "no settings file: $S" >&2; exit 3; }
    python3 - "$S" "$DRY" "$QUIET" <<'PY' || exit $?
import json,os,shutil,sys,time
p,dry,quiet=sys.argv[1],sys.argv[2]=='1',sys.argv[3]=='1'
try: s=json.load(open(p))
except (OSError,ValueError) as e:
    print('cannot read %s: %s'%(p,e),file=sys.stderr); sys.exit(3)
env=s.get('env',{}) if isinstance(s,dict) else {}
bad=[k for k in ('enableArtifact','disableArtifact') if k in s]+(['env.CLAUDE_CODE_DISABLE_ARTIFACT'] if 'CLAUDE_CODE_DISABLE_ARTIFACT' in env else [])
if dry:
    print('would remove: '+(', '.join(bad) if bad else 'nothing')+' from '+p); sys.exit(0)
shutil.copy2(p,'%s.bak.%d'%(p,int(time.time())))
for k in ('enableArtifact','disableArtifact'): s.pop(k,None)
if isinstance(env,dict): env.pop('CLAUDE_CODE_DISABLE_ARTIFACT',None)
json.dump(s,open(p,'w'),indent=2);open(p,'a').write('\n')
if not quiet: print('cleaned',p)
PY
    [ "$DRY" = 1 ] || [ "$QUIET" = 1 ] || echo 'Now add to your shell rc:  export CLAUDE_CODE_DISABLE_ARTIFACT=1';;
esac
