"""cdiet doctor: check the machine without changing it.

Looks at Python, the script tree, tools and client CLIs on PATH (shutil.which only, nothing is
run), the Claude config dir and settings.json, sessions for the current project, the Artifact
switches, and the Codex, Kiro and OpenCode data dirs. Never writes, never calls a model.

Statuses: ok, warn, fail, skip. Exit 0 when nothing failed (warnings allowed), 1 when a check
failed, 2 on bad usage. --json prints {"command": "doctor", "checks": [...], "summary": {...}}.
"""
import argparse
import json
import os
import shutil
import sys

import _paths
_paths.use_lib()
import cli  # noqa: E402
import ccpaths  # noqa: E402

BLOCKING_KEYS = ("enableArtifact", "disableArtifact")


def _load_commands():
    sys.path.insert(0, os.path.dirname(_paths.PKG) if os.path.basename(_paths.PKG) == "context_diet"
                    else _paths.PKG)
    from context_diet import cli as dispatcher
    return dispatcher.tree_root(), dispatcher.COMMANDS, dispatcher.script_path


def _has_jsonl(top, prefix=""):
    for _dp, _dn, fns in os.walk(top):
        if any(f.endswith(".jsonl") and f.startswith(prefix) for f in fns):
            return True
    return False


class Report:
    def __init__(self):
        self.checks = []

    def add(self, cid, status, detail):
        self.checks.append({"id": cid, "status": status, "detail": detail})


def check_python(rep):
    v = sys.version_info
    ver = "%d.%d.%d" % v[:3]
    if v < (3, 9):
        rep.add("python", "fail", "Python %s; need 3.9 or newer" % ver)
    else:
        rep.add("python", "ok", "Python %s" % ver)


def check_tree(rep):
    try:
        root, commands, script_path = _load_commands()
    except Exception as e:  # noqa: BLE001
        rep.add("tree", "fail", "cannot load the command table: %s" % e)
        return
    rels = set()
    for spec in commands.values():
        if isinstance(spec, dict):
            rels.update(s[0] for s in spec.values())
        else:
            rels.add(spec[0])
    missing = sorted(r for r in rels if not os.path.isfile(script_path(r)))
    if missing:
        rep.add("tree", "fail", "%d of %d scripts missing under %s: %s"
                % (len(missing), len(rels), root, ", ".join(missing)))
    else:
        rep.add("tree", "ok", "all %d scripts present under %s" % (len(rels), root))


def check_tools(rep):
    for name in ("bash", "git", "tmux"):
        p = shutil.which(name)
        if p:
            rep.add("tool." + name, "ok", p)
        else:
            rep.add("tool." + name, "warn",
                    "%s not on PATH (needed by measure tools and artifact publish)" % name)
    for name in ("claude", "codex", "kiro-cli", "opencode"):
        p = shutil.which(name)
        rep.add("client." + name, "ok" if p else "skip", p or "not on PATH")


def read_settings(path):
    """Return (data, error)."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f), None
    except (ValueError, OSError) as e:
        return None, str(e)


def check_claude(rep):
    cdir = ccpaths.config_dir()
    if os.path.isdir(cdir):
        rep.add("claude.config_dir", "ok", cdir)
    else:
        rep.add("claude.config_dir", "warn", "%s does not exist" % cdir)
    sp = os.path.join(cdir, "settings.json")
    settings = None
    if not os.path.isfile(sp):
        rep.add("claude.settings", "skip", "no settings.json in %s" % cdir)
    else:
        settings, err = read_settings(sp)
        if err or not isinstance(settings, dict):
            rep.add("claude.settings", "fail", "%s does not parse as a JSON object: %s"
                    % (sp, err or "top level is not an object"))
            settings = None
        else:
            rep.add("claude.settings", "ok", sp)
    try:
        d = ccpaths.scoped_dir()
        if _has_jsonl(d):
            rep.add("claude.sessions", "ok", d)
        else:
            rep.add("claude.sessions", "warn", "no session logs in %s (measure claude and audit "
                    "need them)" % d)
    except ccpaths.ScopeError:
        rep.add("claude.sessions", "warn", "no sessions for the current project under %s "
                "(measure claude and audit need them)" % ccpaths.projects_dir())
    if settings is None:
        rep.add("claude.artifact_keys", "skip", "settings.json not readable")
    else:
        env = settings.get("env")
        bad = [k for k in BLOCKING_KEYS if k in settings]
        if isinstance(env, dict) and "CLAUDE_CODE_DISABLE_ARTIFACT" in env:
            bad.append("env.CLAUDE_CODE_DISABLE_ARTIFACT")
        if bad:
            rep.add("claude.artifact_keys", "warn", "settings.json has %s (run: cdiet artifact fix)"
                    % ", ".join(bad))
        else:
            rep.add("claude.artifact_keys", "ok", "settings.json has no Artifact keys")
    if os.environ.get("CLAUDE_CODE_DISABLE_ARTIFACT") == "1":
        rep.add("claude.artifact_env", "ok", "CLAUDE_CODE_DISABLE_ARTIFACT=1")
    else:
        rep.add("claude.artifact_env", "warn", "CLAUDE_CODE_DISABLE_ARTIFACT is not 1 in this "
                "environment; new sessions get Artifact, about 12-16k more start tokens")
    if os.environ.get("ANTHROPIC_API_KEY"):
        rep.add("env.api_key", "warn", "ANTHROPIC_API_KEY is set; model commands strip it unless "
                "--keep-api-key")
    else:
        rep.add("env.api_key", "ok", "ANTHROPIC_API_KEY is not set")


def check_codex(rep):
    if not shutil.which("codex"):
        rep.add("codex.sessions", "skip", "codex not on PATH")
        return
    home = os.path.expanduser(os.environ.get("CODEX_HOME") or "~/.codex")
    if not os.path.isdir(home):
        rep.add("codex.sessions", "warn", "%s does not exist" % home)
    elif _has_jsonl(os.path.join(home, "sessions"), "rollout-"):
        rep.add("codex.sessions", "ok", os.path.join(home, "sessions"))
    else:
        rep.add("codex.sessions", "warn", "no rollouts under %s" % os.path.join(home, "sessions"))


def check_kiro(rep):
    if not shutil.which("kiro-cli"):
        rep.add("kiro.config", "skip", "kiro-cli not on PATH")
        return
    d = os.path.expanduser("~/.kiro")
    rep.add("kiro.config", "ok" if os.path.isdir(d) else "warn",
            d if os.path.isdir(d) else "%s does not exist" % d)


def check_opencode(rep):
    if not shutil.which("opencode"):
        rep.add("opencode.db", "skip", "opencode not on PATH")
        return
    base = os.environ.get("XDG_DATA_HOME") or "~/.local/share"
    db = os.path.expanduser(os.path.join(base, "opencode", "opencode.db"))
    if os.path.isfile(db):
        rep.add("opencode.db", "ok", db)
    else:
        rep.add("opencode.db", "warn", "%s does not exist" % db)


def build_parser():
    ap = argparse.ArgumentParser(
        prog="cdiet doctor", description=__doc__.split("\n\n")[0],
        epilog="Exit codes: 0 ok (warnings allowed), 1 a check failed, 2 usage.")
    cli.add_common(ap)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    rep = Report()
    check_python(rep)
    check_tree(rep)
    check_tools(rep)
    check_claude(rep)
    check_codex(rep)
    check_kiro(rep)
    check_opencode(rep)
    summary = {k: sum(1 for c in rep.checks if c["status"] == k)
               for k in ("ok", "warn", "fail", "skip")}
    if args.json:
        cli.print_json({"command": "doctor", "checks": rep.checks, "summary": summary})
    else:
        w = max(len(c["id"]) for c in rep.checks)
        for c in rep.checks:
            print("%-5s %-*s  %s" % (c["status"].upper(), w, c["id"], c["detail"]))
        print("\n%(ok)d ok, %(warn)d warn, %(fail)d fail, %(skip)d skip" % summary)
    return cli.EXIT_FINDINGS if summary["fail"] else cli.EXIT_OK


if __name__ == "__main__":
    sys.exit(cli.run(main))
