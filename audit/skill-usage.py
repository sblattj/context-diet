#!/usr/bin/env python3
"""Mine local Claude Code transcripts for per-skill usage and suggest overrides.

Counts, per skill, model invocations (`Skill` tool_use blocks) and typed slash
commands (`<command-name>/skill</command-name>` in user turns), then joins the
counts with the skills found on disk to write a CSV:

  skill,model_invocations,typed_invocations,invocations,last_used,description_length,suggested_tier

plus, unless --no-legacy-columns, the deprecated aliases `auto_tool_use` and
`typed_slash` (schema 1 names) so older readers keep working. Read the file with
`usage_csv.load_usage()` rather than by column name.

Tiers (see docs/CONTEXT-DIET.md):
  keep                 used in the window; listing is within the length cap
  trim                 used in the window but description+when_to_use exceeds the cap
  user-invocable-only  only ever typed as /name, never invoked by the model
  name-only            not used in the window (or never): list the name only

Scope: by default only the CURRENT project's sessions are read
(<config>/projects/<slug of cwd>, config = $CLAUDE_CONFIG_DIR or ~/.claude).
--project PATH picks another project, --all-projects reads every project. An explicit
transcript root is scoped the same way, unless it directly holds .jsonl files (one
project's session dir), which is read as-is. Skill usage is global, so for tiering
decisions you usually want --all-projects.

Window: --since DAYS (default 30; --window-days is a deprecated alias). Headless runs are
skipped unless --all-entrypoints (--include-headless is a deprecated alias). --json prints
{"command": "audit usage", "rows": [...]} with the CSV columns as keys instead of the CSV.
--now ISO treats that timestamp as now. Exit codes: 0 ok, 2 bad flags, 3 missing transcript
directory or no sessions for the project scope.
"""
import argparse
import csv
import datetime as dt
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
import ccpaths  # noqa: E402
import cli  # noqa: E402
import log_scan  # noqa: E402
import skill_meta  # noqa: E402
import usage_csv  # noqa: E402

CMD_RE = re.compile(r"<command-name>\s*/?([^<\s]+)\s*</command-name>")
HEADER = usage_csv.HEADER
POOL_BYTES = 256 * 1024 * 1024  # smaller log sets are read in one process


def default_projects_dir():
    return ccpaths.projects_dir()


def default_skill_dirs():
    return [ccpaths.config_path("skills")]


def _text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text")
    return ""


def scan_transcript(path, stats, include_headless=False):
    """Accumulate counts from one .jsonl transcript into stats[skill].

    Headless runs (entrypoint other than "cli", e.g. `claude -p` A/B or eval runs) are
    skipped by default: they would count test traffic as real usage."""
    try:
        f = open(path, "rb")
    except OSError:
        return
    with f:
        for line in log_scan.matching_lines(f, (b"Skill", b"command-name")):
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            ep = ev.get("entrypoint")
            if ep and ep != "cli" and not include_headless:
                continue
            ts = ev.get("timestamp") or ""
            msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
            content = msg.get("content")
            hits = []
            if ev.get("type") == "assistant" and isinstance(content, list):
                for b in content:
                    if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Skill":
                        name = (b.get("input") or {}).get("skill")
                        if isinstance(name, str) and name:
                            hits.append((name.lstrip("/"), "model"))
            elif ev.get("type") == "user":
                for m in CMD_RE.finditer(_text_of(content)):
                    hits.append((m.group(1), "typed"))
            for name, kind in hits:
                s = stats.setdefault(name, {"model": 0, "typed": 0, "last": ""})
                s[kind] += 1
                if ts > s["last"]:
                    s["last"] = ts


def scan_one(path, include_headless=False):
    """The counts of one transcript: {skill: {"model", "typed", "last"}}."""
    stats = {}
    scan_transcript(path, stats, include_headless)
    return stats


def merge_stats(stats, part):
    for name, p in part.items():
        s = stats.setdefault(name, {"model": 0, "typed": 0, "last": ""})
        s["model"] += p["model"]
        s["typed"] += p["typed"]
        if p["last"] > s["last"]:
            s["last"] = p["last"]


def find_transcripts(root):
    return sorted(glob.glob(os.path.join(root, "**", "*.jsonl"), recursive=True))


def load_skills(dirs):
    """Map skill name -> listing length from <dir>/<name>/SKILL.md."""
    out = {}
    for d in dirs:
        for p in sorted(glob.glob(os.path.join(d, "*", "SKILL.md"))):
            sk = skill_meta.read_skill(p)
            if sk is None:
                continue
            name = sk["meta"].get("name") or os.path.basename(os.path.dirname(p))
            out[name] = skill_meta.listing_length(sk["meta"])
    return out


def parse_ts(s):
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def suggest_tier(model, typed, last, length, now, window_days, cap):
    t = parse_ts(last)
    recent = t is not None and (now - t) <= dt.timedelta(days=window_days)
    if model + typed == 0 or not recent:
        return "name-only"
    if model == 0:
        return "user-invocable-only"
    if length > cap:
        return "trim"
    return "keep"


def build_rows(stats, skills, now, window_days=30, cap=600):
    names = sorted(set(stats) | set(skills))
    rows = []
    for n in names:
        s = stats.get(n, {"model": 0, "typed": 0, "last": ""})
        length = skills.get(n, "")
        tier = suggest_tier(s["model"], s["typed"], s["last"],
                            length if length != "" else 0, now, window_days, cap)
        rows.append([n, s["model"], s["typed"], s["model"] + s["typed"],
                     s["last"][:10], length, tier])
    rows.sort(key=lambda r: (-r[3], r[0]))
    return rows


def collect(root, skills_dirs, now, since=30, cap=600, all_entrypoints=False):
    """Rows (HEADER order) from every transcript under root, joined with the skills on disk."""
    stats = {}
    for part in log_scan.scan_files(scan_one, __file__, find_transcripts(root), (all_entrypoints,), POOL_BYTES):
        merge_stats(stats, part)
    return build_rows(stats, load_skills(skills_dirs), now, since, cap)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__.split("\n\n", 1)[1])
    ap.add_argument("projects_dir", nargs="?", default=None,
                    help="projects root (default: $CLAUDE_CONFIG_DIR/projects or ~/.claude/projects), "
                         "or one project's session dir")
    ap.add_argument("--skills-dir", action="append", default=None,
                    help="directory of <name>/SKILL.md (repeatable; default <config>/skills)")
    cli.add_window_args(ap, last=False, since=30, legacy_since=("--window-days",), since_type=int,
                        since_help="recency window in days (default 30)")
    ap.add_argument("--cap", type=int, default=600, help="description+when_to_use cap (default 600)")
    ap.add_argument("-o", "--output", help="write CSV here instead of stdout")
    cli.add_entrypoint_args(ap)
    ap.add_argument("--no-legacy-columns", action="store_true",
                    help="omit the deprecated auto_tool_use/typed_slash alias columns")
    cli.add_common(ap)
    ccpaths.add_scope_args(ap)
    a = ap.parse_args(argv)

    root = a.projects_dir or default_projects_dir()
    if not os.path.isdir(root):
        print("no such transcript directory: %s" % root, file=sys.stderr)
        return cli.EXIT_ENV
    try:
        root = ccpaths.resolve_root(root, a.project, a.all_projects)
    except ccpaths.ScopeError as e:
        print(e, file=sys.stderr)
        return cli.EXIT_ENV
    now = a.now or dt.datetime.now(dt.timezone.utc)

    rows = collect(root, a.skills_dir or default_skill_dirs(), now, a.since, a.cap, a.all_entrypoints)
    if a.json:
        cli.print_json({"command": "audit usage", "rows": [dict(zip(HEADER, r)) for r in rows]})
        return 0
    out = open(a.output, "w", newline="") if a.output else sys.stdout
    w = csv.writer(out, lineterminator="\n")
    legacy = not a.no_legacy_columns
    w.writerow(usage_csv.header(legacy))
    w.writerows(usage_csv.alias_row(r) if legacy else r for r in rows)
    if a.output:
        out.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
