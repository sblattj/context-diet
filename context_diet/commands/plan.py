"""cdiet plan: gather suggested config changes into a PLAN file. Read-only on every client config.

Runs the read-only scripts with --json and turns their advice into one PLAN (the format
`cdiet apply PLAN --arm NAME` reads):
  audit skills   each suggested skillOverrides state    -> set ["skillOverrides", SKILL]
  audit mcp      each server to deny                    -> append-unique ["deniedMcpServers"]
  settings.json  enableArtifact / disableArtifact /
                 env.CLAUDE_CODE_DISABLE_ARTIFACT       -> delete (plus a note to export
                 CLAUDE_CODE_DISABLE_ARTIFACT=1 in your shell rc, which is not a settings change)

Scope and window flags (--project, --all-projects, --since, --all-entrypoints, --config-dir,
--now) are passed to the audit scripts; --hide is passed to audit skills only when given here.
The PLAN goes to --out FILE (default stdout); --out inside the Claude config dir is refused.
With --out, text mode prints a table of changes and the path; --json prints the PLAN itself.

A source with no sessions (exit 3) is skipped with a note (in the PLAN "notes" and on stderr);
if every source failed the exit is 3. A source with bad flags (exit 2) makes plan exit 2.
Exit codes: 0 ok (suggestions are advice, not findings), 2 usage, 3 environment.
"""
import argparse
import datetime
import json
import os
import subprocess
import sys

import _paths
_paths.use_lib()
import cli  # noqa: E402
import ccpaths  # noqa: E402

ARTIFACT_KEYS = (("enableArtifact",), ("disableArtifact",), ("env", "CLAUDE_CODE_DISABLE_ARTIFACT"))
SHELL_NOTE = "export CLAUDE_CODE_DISABLE_ARTIFACT=1 in your shell rc (this is not a settings change)"


class SourceFailed(Exception):
    def __init__(self, source, rc, stderr):
        super().__init__("%s exited %d" % (source, rc))
        self.source, self.rc, self.stderr = source, rc, stderr


def _run_json(source, script, args):
    r = subprocess.run([sys.executable, _paths.script(script), "--json"] + args,
                       capture_output=True, text=True, env=os.environ.copy())
    if r.returncode != 0:
        raise SourceFailed(source, r.returncode, r.stderr.strip())
    try:
        return json.loads(r.stdout)
    except ValueError:
        raise SourceFailed(source, 3, "%s printed no JSON" % source)


def skills_changes(a, scope):
    args = scope + (["--hide"] if a.hide else [])
    d = _run_json("audit skills", "audit/audit.py", args)
    out = []
    for row in d.get("suggestions", []):
        name = row["skill"][:-1] if row["skill"].endswith("*") else row["skill"]
        out.append({"op": "set", "path": ["skillOverrides", name], "value": row["suggest"],
                    "why": "%s now; used %d by the model, %d typed (last %s)"
                           % (row["now"], row["model"], row["typed"], row["last_used"] or "never"),
                    "source": "audit skills"})
    return out


def mcp_changes(a, scope):
    d = _run_json("audit mcp", "audit/mcp-usage.py", scope)
    calls = {s["server"]: s for s in d.get("servers", [])}
    out = []
    for item in d.get("deniedMcpServers", []):
        n = item["serverName"]
        out.append({"op": "append-unique", "path": ["deniedMcpServers"], "value": {"serverName": n},
                    "why": "%d calls in %s days" % (calls.get(n, {}).get("calls", 0), d.get("window_days")),
                    "source": "audit mcp"})
    return out


def artifact_changes(config_dir):
    sp = os.path.join(config_dir, "settings.json")
    try:
        with open(sp, encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError) as e:
        raise SourceFailed("artifact status", 3, "cannot read %s: %s" % (sp, e))
    if not isinstance(s, dict):
        raise SourceFailed("artifact status", 3, "%s is not a JSON object" % sp)
    out = []
    for path in ARTIFACT_KEYS:
        cur = s
        for k in path:
            cur = cur.get(k, None) if isinstance(cur, dict) else None
        if cur is not None:
            out.append({"op": "delete", "path": list(path),
                        "why": "blocks the side-session publisher", "source": "artifact status"})
    return out


def inside(path, root):
    p, r = os.path.realpath(path), os.path.realpath(root)
    return p == r or p.startswith(r.rstrip(os.sep) + os.sep)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", metavar="FILE", help="write the PLAN here (default: stdout)")
    ap.add_argument("--hide", action="store_true",
                    help="also suggest hiding rarely used skills (A/B them first)")
    cli.add_window_args(ap, last=False, since=None, since_type=int,
                        since_help="usage window in days (default: each audit's own, 30)")
    cli.add_entrypoint_args(ap)
    cli.add_common(ap)
    ccpaths.add_scope_args(ap)
    a = ap.parse_args(argv)

    config_dir = os.path.abspath(ccpaths.config_dir())
    if a.out and inside(a.out, config_dir):
        raise cli.UsageError("refusing --out %s: it is inside the Claude config dir %s; plan only "
                             "writes outside it" % (a.out, config_dir))
    scope = []
    if a.project:
        scope += ["--project", a.project]
    if a.all_projects:
        scope.append("--all-projects")
    if a.since is not None:
        scope += ["--since", str(a.since)]
    if a.all_entrypoints:
        scope.append("--all-entrypoints")
    if a.now:
        scope += ["--now", a.now.isoformat()]

    now = a.now or datetime.datetime.now(datetime.timezone.utc)
    changes, notes, failed, sources = [], [], 0, [
        ("audit skills", lambda: skills_changes(a, scope)),
        ("audit mcp", lambda: mcp_changes(a, scope)),
        ("artifact status", lambda: artifact_changes(config_dir)),
    ]
    for name, fn in sources:
        try:
            got = fn()
        except SourceFailed as e:
            if e.rc == 2:
                print(e.stderr or "%s: bad flags" % name, file=sys.stderr)
                return cli.EXIT_USAGE
            failed += 1
            msg = "%s skipped: %s" % (name, (e.stderr or str(e)).splitlines()[-1] if (e.stderr or str(e)) else "failed")
            notes.append(msg)
            cli.warn(msg)
            continue
        changes += got
        if name == "artifact status" and got:
            notes.append(SHELL_NOTE)
    if failed == len(sources):
        print("every source failed; nothing to plan", file=sys.stderr)
        return cli.EXIT_ENV

    for i, c in enumerate(changes, 1):
        c.update({"id": "c%d" % i, "client": "claude", "file": "settings.json"})
    plan = {"kind": "context-diet-plan", "version": 1, "created": now.isoformat(),
            "configDir": config_dir,
            "changes": [{k: c[k] for k in ("id", "client", "file", "op", "path", "value", "why", "source")
                         if k in c} for c in changes],
            "notes": notes}
    text = json.dumps(plan, indent=2) + "\n"
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
    if a.json or not a.out:
        sys.stdout.write(text)
    else:
        print("| id | op | path | value | why |\n|---|---|---|---|---|")
        for c in plan["changes"]:
            print("| %s | %s | %s | %s | %s |" % (c["id"], c["op"], ".".join(c["path"]),
                                                   json.dumps(c["value"]) if "value" in c else "", c["why"]))
        for n in notes:
            print("note: " + n)
        print("\nplan written to %s (%d changes)" % (a.out, len(plan["changes"])))
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
