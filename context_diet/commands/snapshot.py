#!/usr/bin/env python3
"""Record what loads into each Claude Code session, and the settings that shape it, as one JSON file.

Writes (to --out FILE, default stdout) {"kind": "context-diet-snapshot", "version": 1, "created",
"configDir", "sizes": {entry: bytes} (the size-ratchet measurement), "settings": {sha256,
skillOverrides, deniedMcpServers, artifactKeys, env_disable_artifact}, "start": {claude, codex,
opencode: median start tokens of the newest --last N sessions, or null}}. Compare two with
`cdiet compare A B`. --no-measure skips the session readers (start values are null).
Read-only on the config dir; --out inside it is refused.

Exit status: 0 ok, 2 usage error (including --out inside the Claude config dir), 3 environment.
"""
import argparse
import datetime
import hashlib
import importlib.util
import json
import os
import sys

import _paths
_paths.use_lib()
import ccpaths  # noqa: E402
import cli  # noqa: E402
import measure_all  # noqa: E402

KIND = "context-diet-snapshot"
VERSION = 1


def load_ratchet():
    path = _paths.script("audit/size-ratchet.py")
    if not os.path.isfile(path):
        raise cli.EnvError("missing script %s (broken install?)" % path)
    spec = importlib.util.spec_from_file_location("size_ratchet", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def settings_state(cfg):
    path = os.path.join(cfg, "settings.json")
    out = {"sha256": None, "skillOverrides": {}, "deniedMcpServers": [], "artifactKeys": [],
           "env_disable_artifact": None}
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return out
    out["sha256"] = hashlib.sha256(raw).hexdigest()
    try:
        s = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return out
    if not isinstance(s, dict):
        return out
    if isinstance(s.get("skillOverrides"), dict):
        out["skillOverrides"] = s["skillOverrides"]
    if isinstance(s.get("deniedMcpServers"), list):
        out["deniedMcpServers"] = s["deniedMcpServers"]
    env = s.get("env") if isinstance(s.get("env"), dict) else {}
    out["artifactKeys"] = [k for k in ("enableArtifact", "disableArtifact") if k in s] + \
        (["env.CLAUDE_CODE_DISABLE_ARTIFACT"] if "CLAUDE_CODE_DISABLE_ARTIFACT" in env else [])
    v = env.get("CLAUDE_CODE_DISABLE_ARTIFACT")
    out["env_disable_artifact"] = None if v is None else str(v)
    return out


def inside(path, top):
    p, t = os.path.realpath(path), os.path.realpath(top)
    return p == t or p.startswith(t.rstrip(os.sep) + os.sep)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 epilog="\n\n".join(__doc__.split("\n\n")[1:]),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", metavar="FILE", help="write the snapshot here (default: stdout)")
    ap.add_argument("--with-project-md", metavar="DIR",
                    help="also track DIR/CLAUDE.md and DIR/.claude/CLAUDE.md")
    ap.add_argument("--project", metavar="PATH", help="project whose sessions to read (default: cwd)")
    ap.add_argument("--no-measure", action="store_true", help="skip the session readers")
    cli.add_window_args(ap, last=5, since=False)
    cli.add_common(ap, json_flag=False)
    a = ap.parse_args(argv)
    if a.last < 1:
        raise cli.UsageError("--last must be at least 1")
    cfg = ccpaths.config_dir()
    if a.out and inside(os.path.abspath(os.path.expanduser(a.out)), cfg):
        raise cli.UsageError("refusing to write the snapshot inside the Claude config dir (%s)" % cfg)
    pm = os.path.expanduser(a.with_project_md) if a.with_project_md else None
    if pm and not os.path.isdir(pm):
        raise cli.EnvError("no such project dir: %s" % pm)
    sizes = load_ratchet().collect(pm)
    start = {"claude": None, "codex": None, "opencode": None}
    if not a.no_measure:
        clients = measure_all.collect(last=a.last, project=a.project, now=a.now, quiet=a.quiet)
        start = measure_all.medians(clients)
    now = a.now or datetime.datetime.now(datetime.timezone.utc)
    snap = {"kind": KIND, "version": VERSION, "created": now.isoformat(), "configDir": cfg,
            "sizes": sizes, "settings": settings_state(cfg), "start": start}
    text = json.dumps(snap, indent=2, sort_keys=False) + "\n"
    if a.out:
        out = os.path.expanduser(a.out)
        try:
            with open(out, "w", encoding="utf-8") as f:
                f.write(text)
        except OSError as e:
            raise cli.EnvError("cannot write %s: %s" % (out, e))
        cli.note("wrote %d size entries to %s" % (len(sizes), out))
    else:
        sys.stdout.write(text)
    return cli.EXIT_OK


if __name__ == "__main__":
    sys.exit(cli.run(main))
