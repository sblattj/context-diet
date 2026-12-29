#!/usr/bin/env python3
"""Mine candidate trigger prompts from Claude Code session transcripts.

A user prompt whose turn called Skill(x) becomes a positive labelled x (a turn
that called several skills accepts any of them). Short prompts whose turn called
no skill become negatives. Positives that literally name the skill are tagged
explicit. Typed slash commands, tool results, meta/caveat messages and
sidechain (subagent) turns are skipped.

Usage: mine.py [TRANSCRIPT_DIR_OR_FILE ...] --out candidates.jsonl [--since 30]
               [--project PATH | --all-projects] [--all-entrypoints] [--quiet]

Scope: with no paths, reads <config>/projects (config = $CLAUDE_CONFIG_DIR or
~/.claude). Directories are projects roots and are scoped to the CURRENT project
(<root>/<slug of cwd>) unless --project PATH or --all-projects is given; a
directory that directly holds .jsonl files is one project's session dir and is
read as-is, and explicit files are always read.
--since DAYS (old name --days) keeps turns newer than DAYS days (0 = all). --all-entrypoints (old
name --include-headless) also mines `claude -p` / SDK sessions.
Exit: 0 ok, 2 bad flags, 3 a transcript path or the project dir is missing.
"""
import argparse
import json
import os
import random
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
import ccpaths  # noqa: E402
import cli  # noqa: E402
import log_scan  # noqa: E402

POOL_BYTES = 128 * 1024 * 1024  # smaller log sets are read in one process


def iter_files(paths):
    for p in paths:
        if os.path.isfile(p):
            yield p
        else:
            for root, _dirs, files in os.walk(p):
                for f in sorted(files):
                    if f.endswith(".jsonl"):
                        yield os.path.join(root, f)


def user_text(rec):
    """Return the prompt text of a real human user turn, else None."""
    if rec.get("type") != "user" or rec.get("isSidechain") or rec.get("isMeta"):
        return None
    content = (rec.get("message") or {}).get("content")
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return None
        text = "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text")
    else:
        return None
    text = text.strip()
    if not text or text.startswith("<") or text.startswith("/"):
        return None  # slash command, caveat, system reminder, etc.
    return text


def skills_called(rec):
    if rec.get("type") != "assistant" or rec.get("isSidechain"):
        return []
    content = (rec.get("message") or {}).get("content")
    out = []
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Skill":
                s = (b.get("input") or {}).get("skill")
                if s:
                    out.append(s)
    return out


def parse_ts(rec):
    ts = rec.get("timestamp")
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def is_explicit(prompt, skill):
    low = prompt.lower()
    bare = skill.split(":")[-1].lower()
    return skill.lower() in low or bare in low


def mine_file(path, min_ts=None, include_headless=False):
    """Headless records (entrypoint other than "cli", e.g. `claude -p` A/B or eval runs) are
    skipped unless include_headless: their prompts are test cases, not real asks."""
    turns = []  # [prompt, ts, [skills]]
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            ep = rec.get("entrypoint")
            if ep and ep != "cli" and not include_headless:
                continue
            txt = user_text(rec)
            if txt is not None:
                turns.append([txt, parse_ts(rec), []])
                continue
            if turns:
                turns[-1][2].extend(skills_called(rec))
    for prompt, ts, skills in turns:
        if min_ts is not None and ts is not None and ts < min_ts:
            continue
        yield prompt, ts, list(dict.fromkeys(skills))


def mine_list(path, min_ts=None, include_headless=False):
    return list(mine_file(path, min_ts, include_headless))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("paths", nargs="*",
                    help="transcript .jsonl files or directories (default: $CLAUDE_CONFIG_DIR/projects or ~/.claude/projects)")
    ap.add_argument("--out", required=True, help="output candidates.jsonl")
    cli.add_window_args(ap, last=False, since=30, since_help="only turns newer than DAYS days (0 = all; default 30)",
                        legacy_since=("--days",))
    ap.add_argument("--max-negative-chars", type=int, default=300, help="negatives must be shorter than this")
    ap.add_argument("--max-prompt-chars", type=int, default=2000, help="truncate stored prompts")
    ap.add_argument("--max-negatives", type=int, default=0, help="random-sample negatives to this count (0 = keep all)")
    ap.add_argument("--seed", type=int, default=0)
    cli.add_entrypoint_args(ap)
    ccpaths.add_scope_args(ap)
    cli.add_common(ap, json_flag=False)
    a = ap.parse_args(argv)

    paths = []
    for p in a.paths or [ccpaths.projects_dir()]:
        if os.path.isfile(p):
            paths.append(p)
            continue
        if not os.path.isdir(p):
            print("no such transcript path: %s" % p, file=sys.stderr)
            return cli.EXIT_ENV
        try:
            paths.append(ccpaths.resolve_root(p, a.project, a.all_projects))
        except ccpaths.ScopeError as e:
            print(e, file=sys.stderr)
            return cli.EXIT_ENV

    min_ts = time.time() - a.since * 86400 if a.since > 0 else None
    pos, neg, seen = [], [], set()
    for turns in log_scan.scan_files(mine_list, __file__, iter_files(paths),
                                     (min_ts, a.all_entrypoints), POOL_BYTES):
        for prompt, _ts, skills in turns:
            key = prompt[:a.max_prompt_chars]
            if key in seen:
                continue
            seen.add(key)
            if skills:
                pos.append({"prompt": key, "label": "positive", "skills": skills,
                            "explicit": any(is_explicit(prompt, s) for s in skills)})
            elif len(prompt) < a.max_negative_chars:
                neg.append({"prompt": key, "label": "negative", "skills": [], "explicit": False})
    rng = random.Random(a.seed)
    if a.max_negatives and len(neg) > a.max_negatives:
        neg = rng.sample(neg, a.max_negatives)
    rows = pos + neg
    with open(a.out, "w", encoding="utf-8") as fh:
        for i, r in enumerate(rows):
            r["id"] = "c%04d" % i
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    cli.note("mined %d positives (%d explicit), %d negatives -> %s" % (
        len(pos), sum(1 for r in pos if r["explicit"]), len(neg), a.out))
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
