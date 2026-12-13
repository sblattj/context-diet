#!/usr/bin/env python3
"""Run every read-only start-token measurer that may have data and report them together.

Runs measure claude, codex, kiro (static footprint only) and opencode with --json and collects
{"command": "measure all", "clients": {"claude": {"exit": 0, "data": ...}, "codex": {"exit": 3,
"error": "..."}}}. Never runs a model, ablate, tools or `kiro --live`.

Exit status: 0 at least one client had data, 3 none had, 2 usage error.
"""
import argparse
import json
import os
import statistics
import subprocess
import sys

import _paths
_paths.use_lib()
import cli  # noqa: E402

SCRIPTS = (("claude", "measure/start_tokens.py"), ("codex", "measure/codex_start.py"),
           ("kiro", "measure/kiro_footprint.py"), ("opencode", "measure/opencode_start.py"))
START_KEYS = ("settled", "start", "start_tokens", "tokens_input")
TIMEOUT = 120
# Flags each measurer takes (checked by tests/test_cli_snapshot.py against each --help).
FLAGS = {
    "claude": {"--last", "--since", "--project", "--all-projects", "--now", "--quiet"},
    "codex": {"--last", "--since", "--now", "--quiet"},
    "kiro": {"--now", "--quiet"},
    "opencode": {"--last", "--since", "--project", "--all-projects", "--now", "--quiet"},
}


def _supports(name, flag):
    return flag in FLAGS.get(name, ())


def _tail(text, n=300):
    text = (text or "").strip()
    return text[-n:] if text else ""


def run_one(name, rel, last=5, since=None, project=None, all_projects=False, now=None,
            quiet=False):
    path = _paths.script(rel)
    if not os.path.isfile(path):
        return {"exit": 3, "error": "missing script %s" % rel}
    args = [sys.executable, path]
    if name == "kiro":
        args.append(os.path.abspath(project) if project else os.getcwd())
    args.append("--json")
    if name != "kiro":
        if last is not None and _supports(name, "--last"):
            args += ["--last", str(last)]
        if since is not None and _supports(name, "--since"):
            args += ["--since", str(since)]
        if all_projects and _supports(name, "--all-projects"):
            args.append("--all-projects")
        elif project and name in ("claude", "opencode") and _supports(name, "--project"):
            args += ["--project", project]
    if now is not None and _supports(name, "--now"):
        args += ["--now", now.isoformat()]
    if quiet and _supports(name, "--quiet"):
        args.append("--quiet")
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError) as e:
        return {"exit": 3, "error": "could not run %s: %s" % (rel, e)}
    if r.returncode != 0:
        return {"exit": r.returncode, "error": _tail(r.stderr) or "exit %d" % r.returncode}
    try:
        data = json.loads(r.stdout)
    except ValueError:
        return {"exit": 3, "error": "unreadable JSON from %s" % rel}
    if name == "kiro":
        if not (data.get("workspace_steering") or data.get("agents") or data.get("personal_steering")):
            return {"exit": 3, "error": "no Kiro steering files or agents found"}
    elif not _rows(data):
        return {"exit": 3, "error": "no sessions found"}
    return {"exit": 0, "data": data}


def collect(**kw):
    return {name: run_one(name, rel, **kw) for name, rel in SCRIPTS}


def _rows(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ("sessions", "rows"):
            if isinstance(data.get(k), list):
                return data[k]
    return []


def median_start(data):
    """Median start tokens over the session rows in a measurer's JSON, or None."""
    vals = []
    for r in _rows(data):
        if not isinstance(r, dict):
            continue
        for k in START_KEYS:
            v = r.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v:
                vals.append(v)
                break
    return int(round(statistics.median(vals))) if vals else None


def medians(clients):
    out = {}
    for name in ("claude", "codex", "opencode"):
        c = clients.get(name) or {}
        out[name] = median_start(c["data"]) if c.get("exit") == 0 else None
    return out


def summary_line(name, c):
    if c.get("exit") != 0:
        return "%-9s no data" % name
    d = c["data"]
    if name == "kiro":
        return "%-9s workspace steering %s tokens, %d agents, personal steering %s tokens" % (
            name, format(d.get("workspace_steering_tokens", 0), ","), len(d.get("agents", [])),
            format(d.get("personal_steering_tokens", 0), ","))
    m = median_start(d)
    n = len(_rows(d))
    if m is None:
        return "%-9s %d sessions, no start figure" % (name, n)
    return "%-9s median start %s tokens over %d newest sessions" % (name, format(m, ","), n)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 epilog="\n\n".join(__doc__.split("\n\n")[1:]),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_window_args(ap, last=5, since=None)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--project", metavar="PATH",
                   help="project whose sessions (and Kiro workspace) to read (default: cwd)")
    g.add_argument("--all-projects", action="store_true", help="read sessions of every project")
    cli.add_common(ap)
    a = ap.parse_args(argv)
    if a.last is not None and a.last < 1:
        raise cli.UsageError("--last must be at least 1")
    clients = collect(last=a.last, since=a.since, project=a.project,
                      all_projects=a.all_projects, now=a.now, quiet=a.quiet)
    ok = any(c["exit"] == 0 for c in clients.values())
    if a.json:
        cli.print_json({"command": "measure all", "clients": clients})
    else:
        for name, c in clients.items():
            print(summary_line(name, c))
    return cli.EXIT_OK if ok else cli.EXIT_ENV


if __name__ == "__main__":
    sys.exit(cli.run(main))
