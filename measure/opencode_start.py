#!/usr/bin/env python3
"""What OpenCode loads before your first prompt, read from its session database (read-only).

first request = the first assistant message's tokens.input + cache.read + cache.write (exact, from the
                log; OpenCode keeps cached tokens out of tokens.input, so all three are added). A session
                whose first reply logged 0 tokens (an error before any answer) is skipped.
first prompt  = ~chars/4 of the first user message text (lib/tokens.py est_tokens), every text part of that
                message. File or image attachments are not estimated.
start         = first request minus first prompt: system prompt, tool schemas, AGENTS.md, skills. The log
                does not split it further.
Layouts       : read from <data dir> (default $XDG_DATA_HOME/opencode, else ~/.local/share/opencode):
                - session_v2 + session_message (newer: user text in data.text, model in data.model.id),
                - session + message + part (legacy tables: model in data.modelID, text in part rows),
                - storage/session/<project>/<id>.json, storage/message/<id>/*.json, storage/part/<msg>/*.json
                  (the older file layout; written from memory of that format, not seen on this machine).
                A session found in several is read from the first of that list. The database is opened with
                the sqlite mode=ro URI and never written; a locked database is retried, then reported.
Scope         : newest first. Subagent sessions (parent_id set) are skipped unless --include-subagents.
                --project PATH (default: the current directory) keeps sessions whose directory resolves
                (realpath) to PATH; --all-projects keeps every session.
AGENTS chain  : the files OpenCode's rules page (opencode.ai/docs/rules) says it reads, as ~chars/4 each, an
                ESTIMATE of what is on disk now, not of what a session loaded: config-dir AGENTS.md (else
                ~/.claude/CLAUDE.md), then from the git root (else home, else the directory itself) down to
                the directory, AGENTS.md or else CLAUDE.md per directory. The docs describe the load order as
                nearest first; the size is the same. UNVERIFIED against the 1.19.0 source: the docs' words
                are all this follows. OPENCODE_DISABLE_CLAUDE_CODE(_PROMPT) drops CLAUDE.md files and
                OPENCODE_DISABLE_PROJECT_CONFIG drops project files, as documented. The `instructions`
                list in opencode.json is not read.
Usage: opencode_start.py [--data-dir DIR] [--config-dir DIR] [--last N] [--since DAYS]
                         [--project PATH | --all-projects] [--model ID] [--include-subagents] [--json]
Default: the newest 5 sessions of the current directory. Exit 3 when the data dir, the database or
the sessions for the scope are missing."""
import argparse
import datetime
import glob
import json
import os
import sqlite3
import statistics
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
import cli  # noqa: E402
from tokens import est_tokens  # noqa: E402

LAYOUT_ORDER = ("v2", "legacy", "storage")
RETRIES = 3
RETRY_SLEEP = 0.3


def data_dir():
    base = os.environ.get("XDG_DATA_HOME")
    return os.path.join(os.path.expanduser(base), "opencode") if base else os.path.expanduser("~/.local/share/opencode")


def config_dir():
    base = os.environ.get("XDG_CONFIG_HOME")
    return os.path.join(os.path.expanduser(base), "opencode") if base else os.path.expanduser("~/.config/opencode")


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def _ms(v):
    """A timestamp as milliseconds (OpenCode writes ms; seconds are accepted)."""
    v = _int(v) if not isinstance(v, float) else int(v)
    return v * 1000 if 0 < v < 100000000000 else v


def _json(text):
    try:
        v = json.loads(text)
    except (TypeError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def _get(d, *path):
    for k in path:
        d = d.get(k) if isinstance(d, dict) else None
    return d


def _usage(tokens):
    """(input, cache_read, cache_write) from a tokens dict."""
    t = tokens if isinstance(tokens, dict) else {}
    cache = t.get("cache") if isinstance(t.get("cache"), dict) else {}
    return _int(t.get("input")), _int(cache.get("read")), _int(cache.get("write"))


# ---- database access -------------------------------------------------------------------------

def open_ro(path):
    """Open the database read-only (never writes). Locked or busy: retry, then EnvError."""
    uri = "file:%s?mode=ro" % path.replace("?", "%3f").replace("#", "%23")
    last = None
    for attempt in range(RETRIES):
        try:
            con = sqlite3.connect(uri, uri=True, timeout=0.2)
            con.execute("select count(*) from sqlite_master").fetchone()  # forces the lock check
            return con
        except sqlite3.Error as e:
            last = e
            time.sleep(RETRY_SLEEP)
    if "lock" in str(last).lower() or "busy" in str(last).lower():
        raise cli.EnvError("OpenCode database %s is locked (%s); close OpenCode or retry" % (path, last))
    raise cli.EnvError("cannot read OpenCode database %s: %s" % (path, last))


def _tables(con):
    return {r[0] for r in con.execute("select name from sqlite_master where type='table'")}


def _query(con, sql, args=()):
    try:
        return con.execute(sql, args).fetchall()
    except sqlite3.Error as e:
        if "lock" in str(e).lower() or "busy" in str(e).lower():
            raise cli.EnvError("OpenCode database is locked while reading (%s); retry" % e)
        return []


def _cols(con, table):
    return {r[1] for r in con.execute("pragma table_info(%s)" % table)}


def list_db_sessions(con, tables):
    """[(id, directory, parent_id, version, created_ms, layout)] for each table pair present."""
    out = []
    for layout, table, needs in (("v2", "session_v2", "session_message"), ("legacy", "session", "message")):
        if table in tables and needs in tables:
            for sid, d, parent, ver, created in _query(
                    con, "select id, directory, parent_id, version, time_created from %s" % table):
                out.append((sid, d, parent, ver, _ms(created), layout))
    return out


def read_v2(con, sid):
    rows = _query(con, "select type, data from session_message where session_id=? and type in "
                       "('user','assistant') order by seq, time_created, id", (sid,))
    user = asst = None
    for typ, data in rows:
        d = _json(data)
        if typ == "user" and user is None:
            user = d
        elif typ == "assistant" and asst is None:
            asst = d
        if user is not None and asst is not None:
            break
    if asst is None:
        return None
    text = user.get("text") if user and isinstance(user.get("text"), str) else ""
    model = asst.get("model") if isinstance(asst.get("model"), dict) else {}
    return {"model": model.get("id"), "provider": model.get("providerID"), "usage": _usage(asst.get("tokens")),
            "prompt_text": text}


def read_legacy(con, sid):
    asst = user = user_id = None
    for mid, data in _query(con, "select id, data from message where session_id=? order by time_created, id", (sid,)):
        d = _json(data)
        role = d.get("role")
        if role == "user" and user is None:
            user, user_id = d, mid
        elif role == "assistant" and asst is None:
            asst = d
        if user is not None and asst is not None:
            break
    if asst is None:
        return None
    text = ""
    if user_id is not None and "part" in _tables(con):
        parts = _query(con, "select data from part where message_id=? order by time_created, id", (user_id,))
        text = "".join(_text_part(_json(p[0])) for p in parts)
    return {"model": asst.get("modelID") or _get(user, "model", "modelID"),
            "provider": asst.get("providerID") or _get(user, "model", "providerID"),
            "usage": _usage(asst.get("tokens")), "prompt_text": text}


def _text_part(p):
    return p["text"] if p.get("type") == "text" and isinstance(p.get("text"), str) and not p.get("ignored") else ""


# ---- storage/ JSON layout --------------------------------------------------------------------

def _load(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return _json(fh.read())
    except OSError:
        return {}


def list_storage_sessions(root):
    out = []
    for p in glob.glob(os.path.join(root, "storage", "session", "*", "*.json")):
        d = _load(p)
        sid = d.get("id") or os.path.splitext(os.path.basename(p))[0]
        out.append((sid, d.get("directory"), d.get("parentID"), d.get("version"),
                    _ms(_get(d, "time", "created")), "storage"))
    return out


def read_storage(root, sid):
    msgs = [_load(p) for p in glob.glob(os.path.join(root, "storage", "message", sid, "*.json"))]
    msgs = sorted((m for m in msgs if m), key=lambda m: (_ms(_get(m, "time", "created")), str(m.get("id"))))
    user = next((m for m in msgs if m.get("role") == "user"), None)
    asst = next((m for m in msgs if m.get("role") == "assistant"), None)
    if asst is None:
        return None
    text = ""
    if user is not None and user.get("id"):
        files = sorted(glob.glob(os.path.join(root, "storage", "part", str(user["id"]), "*.json")))
        parts = sorted((_load(f) for f in files), key=lambda p: (_ms(_get(p, "time", "start")), str(p.get("id"))))
        text = "".join(_text_part(p) for p in parts)
    return {"model": asst.get("modelID") or _get(user, "model", "modelID"),
            "provider": asst.get("providerID") or _get(user, "model", "providerID"),
            "usage": _usage(asst.get("tokens")), "prompt_text": text}


# ---- collection ------------------------------------------------------------------------------

def collect(a, root, now_ms):
    """Rows for the newest sessions in scope: (rows, counts) with counts for the exit-3 message."""
    db = os.path.join(root, "opencode.db")
    has_storage = os.path.isdir(os.path.join(root, "storage", "session"))
    if not os.path.isfile(db) and not has_storage:
        raise cli.EnvError("no OpenCode database (%s) and no storage/session directory under %s"
                           % (db, root))
    con = open_ro(db) if os.path.isfile(db) else None
    try:
        metas = {}  # id -> {layout: meta}
        if con is not None:
            tables = _tables(con)
            for m in list_db_sessions(con, tables):
                metas.setdefault(m[0], {})[m[5]] = m
        if has_storage:
            for m in list_storage_sessions(root):
                metas.setdefault(m[0], {})[m[5]] = m
        order = sorted(metas, key=lambda s: -max(m[4] for m in metas[s].values()))
        target = None if a.all_projects else os.path.realpath(os.path.expanduser(a.project or os.getcwd()))
        since_ms = now_ms - a.since * 86400000 if a.since is not None else None
        rows, seen_total, in_scope = [], len(order), 0
        for sid in order:
            by_layout = metas[sid]
            first = by_layout[next(l for l in LAYOUT_ORDER if l in by_layout)]
            _, directory, parent, version, created, _l = first
            if parent and not a.include_subagents:
                continue
            if target is not None and (not directory or os.path.realpath(directory) != target):
                continue
            if since_ms is not None and created < since_ms:
                continue
            in_scope += 1
            for layout in LAYOUT_ORDER:
                if layout not in by_layout:
                    continue
                if layout == "v2":
                    info = read_v2(con, sid)
                elif layout == "legacy":
                    info = read_legacy(con, sid)
                else:
                    info = read_storage(root, sid)
                if info is None:
                    continue
                inp, cr, cw = info["usage"]
                request = inp + cr + cw
                if not request:
                    continue
                if a.model and info["model"] != a.model:
                    break
                prompt = est_tokens(info["prompt_text"]) if info["prompt_text"] else 0
                meta = by_layout[layout]
                rows.append({
                    "id": sid, "when": _iso(created), "model": info["model"], "provider": info["provider"],
                    "version": meta[3] or version, "directory": directory, "request": request,
                    "prompt": prompt, "start": request - prompt, "input": inp, "cache_read": cr,
                    "cache_write": cw, "layout": layout, "subagent": bool(parent)})
                break
            if len(rows) >= a.last:
                break
        return rows, {"sessions": seen_total, "in_scope": in_scope}
    finally:
        if con is not None:
            con.close()


def _iso(ms):
    if not ms:
        return None
    return datetime.datetime.fromtimestamp(ms / 1000.0, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---- AGENTS chain ----------------------------------------------------------------------------

def _entry(path, scope):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return None
    return {"path": path, "file": os.path.basename(path), "scope": scope, "tokens": est_tokens(text),
            "estimate": True}


def _truthy(name):
    return os.environ.get(name, "").strip().lower() not in ("", "0", "false", "no")


def _claude_off():
    return _truthy("OPENCODE_DISABLE_CLAUDE_CODE") or _truthy("OPENCODE_DISABLE_CLAUDE_CODE_PROMPT")


def agents_chain(conf, cwd):
    chain = []
    g = os.path.join(conf, "AGENTS.md")
    e = _entry(g, "global") if os.path.isfile(g) else None
    if e is None and not _claude_off():
        c = os.path.expanduser("~/.claude/CLAUDE.md")
        e = _entry(c, "global") if os.path.isfile(c) else None
    if e:
        chain.append(e)
    if _truthy("OPENCODE_DISABLE_PROJECT_CONFIG") or not cwd or not os.path.isdir(cwd):
        return chain
    cwd = os.path.realpath(cwd)
    home = os.path.realpath(os.path.expanduser("~"))
    top, d = None, cwd
    while True:
        if os.path.exists(os.path.join(d, ".git")):
            top = d
            break
        if os.path.dirname(d) == d:
            break
        d = os.path.dirname(d)
    if top is None:
        top = home if (cwd == home or cwd.startswith(home + os.sep)) else cwd
    dirs, d = [], cwd
    while True:
        dirs.append(d)
        if d == top or os.path.dirname(d) == d:
            break
        d = os.path.dirname(d)
    for d in reversed(dirs):
        names = ("AGENTS.md",) if _claude_off() else ("AGENTS.md", "CLAUDE.md")
        for n in names:
            p = os.path.join(d, n)
            if os.path.isfile(p):
                e = _entry(p, "project")
                if e:
                    chain.append(e)
                break
    return chain


# ---- output ----------------------------------------------------------------------------------

def render(rows, chain, chain_dir):
    L = ["| When (UTC) | Model | Provider | Version | Request | Prompt | Start |", "|---" * 7 + "|"]
    for r in rows:
        L.append("| %s | %s | %s | %s | %s | %s | %s |" % (
            (r["when"] or "")[:16].replace("T", " "), r["model"], r["provider"], r["version"],
            format(r["request"], ","), format(r["prompt"], ","), format(r["start"], ",")))
    L.append("")
    L.append("Median start: %s over %d session(s)." % (
        format(int(statistics.median(r["start"] for r in rows)), ","), len(rows)))
    L.append("Request is exact (input + cache read + cache write of the first reply). Prompt is a ~chars/4 "
             "estimate of the first user message; Start = Request - Prompt.")
    L += ["", "AGENTS chain on disk for %s (~chars/4 estimate of today's files, not what a session loaded;"
          % chain_dir, "  file list follows OpenCode's docs, UNVERIFIED against the 1.19.0 source):"]
    if not chain:
        L.append("  none found")
    for c in chain:
        L.append("  %6d  %s (%s)" % (c["tokens"], c["path"], c["scope"]))
    return "\n".join(L)


def _nonneg(name):
    def conv(v):
        try:
            f = float(v)
        except ValueError:
            raise argparse.ArgumentTypeError("%s wants a number, got %r" % (name, v))
        if f < 0:
            raise argparse.ArgumentTypeError("%s must not be negative, got %r" % (name, v))
        return f
    return conv


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-dir", metavar="DIR", help="OpenCode data dir (default $XDG_DATA_HOME/opencode, "
                                                      "else ~/.local/share/opencode)")
    cli.add_common(ap, config_env=None, config_help="OpenCode config dir for the global AGENTS.md "
                   "(default $XDG_CONFIG_HOME/opencode, else ~/.config/opencode)")
    cli.add_window_args(ap, last=5, since=None, since_type=_nonneg("--since"),
                        last_help="newest N sessions (default 5)",
                        since_help="only sessions started in the last DAYS days")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--project", metavar="PATH", help="sessions whose directory is PATH (default: the current directory)")
    g.add_argument("--all-projects", action="store_true", help="sessions of every project")
    ap.add_argument("--model", metavar="ID", help="only sessions whose first reply came from this model id")
    ap.add_argument("--include-subagents", action="store_true", help="also count subagent sessions (parent_id set)")
    a = ap.parse_args(argv)
    if a.last < 0:
        raise cli.UsageError("--last must not be negative, got %d" % a.last)
    root = os.path.expanduser(a.data_dir) if a.data_dir else data_dir()
    if not os.path.isdir(root):
        raise cli.EnvError("OpenCode data dir %s does not exist (pass --data-dir DIR)" % root)
    now = a.now or datetime.datetime.now(datetime.timezone.utc)
    rows, counts = collect(a, root, int(now.timestamp() * 1000))
    if not rows:
        scope = "all projects" if a.all_projects else "project %s" % os.path.realpath(os.path.expanduser(a.project or os.getcwd()))
        if not counts["sessions"]:
            why = "the database holds no sessions"
        elif not counts["in_scope"]:
            why = "%d session(s) exist, none match the scope (subagents, --since or project)" % counts["sessions"]
        else:
            why = "%d session(s) match but none has a usable first reply (0 tokens logged, or --model)" % counts["in_scope"]
        raise cli.EnvError("no OpenCode sessions for %s under %s: %s%s" % (
            scope, root, why, "" if a.all_projects else ". Try --all-projects or --project PATH."))
    conf = os.path.expanduser(a.config_dir) if a.config_dir else config_dir()
    chain_dir = rows[0]["directory"] if a.all_projects else os.path.realpath(os.path.expanduser(a.project or os.getcwd()))
    chain = agents_chain(conf, chain_dir)
    if a.json:
        cli.print_json({"command": "measure opencode", "sessions": rows, "agents_chain": chain})
    else:
        print(render(rows, chain, chain_dir))
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
