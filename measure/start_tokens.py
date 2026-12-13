#!/usr/bin/env python3
"""Real start tokens of Claude Code sessions, read from the session jsonl (no /context needed).
start   = first request's usage: input + cache_creation + cache_read.
settled = same sum for the first request sent after the skill listing was logged. Usually the same request.
          A session opened with a slash command such as /goal can get its skills, MCP, deferred tools and
          agents only on a later request, so its start reads low and settled is the number to compare.
          It is empty if no listing shows up in the first 5 requests (skills off, or an older CLI).
Blocks ~= chars of the text sent / 4, up to the settled request (bookkeeping fields in the log are not counted).
Usage: start_tokens.py [FILE.jsonl ...] [--dir PROJECT_DIR | --project PATH | --all-projects] [--last N] [--since DAYS]
                       [--all-entrypoints] [--config-dir DIR] [--now ISO] [--json] [--quiet]
--since DAYS keeps sessions that STARTED within DAYS of --now (default: now); alone it shows every one of them,
with --last it caps them at the newest N. --include-headless is the old name of --all-entrypoints.
--json prints a list of rows (each has a `started` UTC timestamp).
Exit: 0 ok, 2 usage, 3 no session directory for the scope (or --dir missing).
Rows are keyed by session START time (file mtime moves when a session is resumed).
Default: newest 5 fresh interactive (entrypoint=cli) sessions of the CURRENT project
($CLAUDE_CONFIG_DIR or ~/.claude, then projects/<slug of cwd>). Resumed/compacted sessions
("This session is being continued...") are skipped: they start with a summary, not a fresh context.
Explicit FILEs are always shown as-is."""
import json,sys,os,glob,argparse,datetime,statistics
sys.path.insert(0,os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))),'lib'))
import ccpaths  # noqa: E402
import cli  # noqa: E402
BLOCKS=['skill_listing','instructions','mcp_instructions_delta','deferred_tools_delta','agent_listing_delta','output_style_instructions','prompt_snapshot']
SETTLE_MAX=5  # requests to look at before giving up on a skill listing
# The log keeps names, digests and flags beside the text that goes to the model: count only the text.
TEXT={'skill_listing':'content','mcp_instructions_delta':'addedBlocks','deferred_tools_delta':'addedLines','agent_listing_delta':'addedLines','instructions':'files','prompt_snapshot':'systemPrompt'}
RESUMED_PREFIX='This session is being continued'
def chars(v):
    """Characters of text in a logged value: strings as they are, lists summed, dicts by their content/text."""
    if isinstance(v,str): return len(v)
    if isinstance(v,list): return sum(chars(x) for x in v)+max(0,len(v)-1)
    if isinstance(v,dict): return chars(v['content'] if 'content' in v else v.get('text',''))
    return 0
def block_chars(x):
    f=TEXT.get(x.get('type'))
    return (chars(x[f]) if f in x else 0) or len(json.dumps(x))  # unknown shape: the whole record, as before
def parse(p):
    att={};ep=None;prompt='';model=None;ts=None;resumed=False;start=settled=None;first_blocks={};ids=set();n=0
    try:
        for l in open(p,errors='ignore'):
            try: r=json.loads(l)
            except Exception: continue
            t=r.get('type');ts=ts or r.get('timestamp')
            if t=='user' and ep is None:
                ep=r.get('entrypoint');c=r.get('message',{}).get('content');txt=c if isinstance(c,str) else json.dumps(c)
                if isinstance(c,list): txt=' '.join(b.get('text','') for b in c if isinstance(b,dict) and b.get('type')=='text') or txt
                resumed=bool(r.get('isCompactSummary')) or txt.lstrip().startswith(RESUMED_PREFIX);prompt=txt[:60]
            elif t=='attachment':
                x=r.get('attachment',{});k=x.get('type')
                if k in BLOCKS: att[k]=att.get(k,0)+block_chars(x)
            elif t=='assistant':
                m=r.get('message',{});u=m.get('usage') or {}
                tot=u.get('input_tokens',0)+u.get('cache_creation_input_tokens',0)+u.get('cache_read_input_tokens',0)
                if not tot or (m.get('id') and m['id'] in ids): continue  # one request can be logged as several rows
                ids.add(m.get('id'));n+=1
                if start is None: start,model,first_blocks=tot,m.get('model'),dict(att)
                if 'skill_listing' in att: settled=tot;break
                if n>=SETTLE_MAX: break
    except OSError: return None
    if start is None: return None
    when=datetime.datetime.fromisoformat(ts.replace('Z','+00:00')) if ts else datetime.datetime.fromtimestamp(os.path.getmtime(p))
    if when.tzinfo is None: when=when.astimezone()
    return dict(file=p,started=when.astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),when=when.astimezone().strftime('%m-%d %H:%M'),entrypoint=ep,model=model,start=start,settled=settled,resumed=resumed,
                blocks={k:round(v/4) for k,v in (att if settled else first_blocks).items()},prompt=prompt.replace('\n',' '))
def keep(r,all_entrypoints=False):
    """Discovery filter: fresh interactive sessions only (what the medians are over)."""
    return bool(r) and not r['resumed'] and (all_entrypoints or r['entrypoint']=='cli')
def discover(a):
    if a.dir: return sorted(glob.glob(os.path.join(os.path.expanduser(a.dir),'*.jsonl')),key=os.path.getmtime,reverse=True)
    d=ccpaths.scoped_dir(a.project,a.all_projects)
    return sorted(glob.glob(os.path.join(d,'*/*.jsonl' if a.all_projects else '*.jsonl')),key=os.path.getmtime,reverse=True)
def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__.splitlines()[0]);ap.add_argument('files',nargs='*');ap.add_argument('--dir',help='one project session dir (overrides --project)')
    cli.add_window_args(ap,last=None,since=None,last_help='newest N sessions (default 5; no cap when --since is given)',since_help='only sessions that started within the last DAYS days of --now')
    ccpaths.add_scope_args(ap);cli.add_entrypoint_args(ap);cli.add_common(ap);a=ap.parse_args(argv)
    last=a.last if a.last is not None else (None if a.since is not None else 5)
    cutoff=(a.now or datetime.datetime.now(datetime.timezone.utc))-datetime.timedelta(days=a.since) if a.since is not None else None
    try:
        if a.dir and not a.files and not os.path.isdir(os.path.expanduser(a.dir)): raise ccpaths.ScopeError('no such session directory: %s'%a.dir)
        files=a.files or discover(a)
    except ccpaths.ScopeError as e: print(e,file=sys.stderr);return cli.EXIT_ENV
    out=[]
    for f in files:
        r=parse(f)
        if not r or (not a.files and not keep(r,a.all_entrypoints)): continue
        if cutoff and not a.files and datetime.datetime.fromisoformat(r['started'].replace('Z','+00:00'))<cutoff: continue
        out.append(r)
        if not a.files and last is not None and len(out)>=last*3: break
    out=sorted(out,key=lambda r:r['started'],reverse=True)[:len(out) if a.files or last is None else last]
    if a.json: print(json.dumps(out,indent=1));return 0
    short={'skill_listing':'skills','instructions':'CLAUDE.md','mcp_instructions_delta':'mcp','deferred_tools_delta':'deferred','agent_listing_delta':'agents','output_style_instructions':'style','prompt_snapshot':'snapshot'}
    print('| When | Entry | Start | Settled | '+' | '.join(short[b] for b in BLOCKS)+' | First prompt |');print('|---'*(len(BLOCKS)+5)+'|')
    for r in out: print(f"| {r['when']} | {r['entrypoint']} | {r['start']:,} | {format(r['settled'],',') if r['settled'] else '-'} | "+' | '.join(f"{r['blocks'].get(b,0)/1000:.1f}k" for b in BLOCKS)+f" | {r['prompt']} |")
    if out: print(f"\nMedian start: {statistics.median(r['start'] for r in out):,.0f} over {len(out)} session(s).")
    done=[r['settled'] for r in out if r['settled']]
    if any(r['settled'] and r['settled']!=r['start'] for r in out): print(f"Median settled: {statistics.median(done):,.0f} over {len(done)} session(s).")
    print('\nStart and Settled are exact. Block columns are ~chars/4 estimates of logged attachments; the rest (system prompt + tool schemas) is not logged.')
    return 0
if __name__=='__main__': sys.exit(main())
