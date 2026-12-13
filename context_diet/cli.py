"""cdiet: one entry point for every context-diet script.

`cdiet GROUP COMMAND [ARGS...]` runs the existing script for that command with ARGS passed
through unchanged, so `cdiet measure claude --last 10` is `measure/start_tokens.py --last 10`.
The old script paths keep working; both share the same flags and exit codes (lib/cli.py):
0 ok, 1 findings, 2 usage, 3 environment.

Standard library only, Python 3.9+.
"""
import os
import sys

from context_diet import __version__

HERE = os.path.dirname(os.path.realpath(__file__))


def tree_root():
    """Where measure/, audit/, ab/, lib/, tools/ live: inside the package when installed
    (the wheel copies them in), else the repo checkout one level up."""
    if os.path.isdir(os.path.join(HERE, "measure")):
        return HERE
    return os.path.dirname(HERE)


def script_path(rel):
    """Absolute path of a COMMANDS entry. Paths are written from the checkout root, so
    context_diet/commands/x.py is commands/x.py inside an installed package."""
    root = tree_root()
    if root == HERE and rel.startswith("context_diet/"):
        rel = rel[len("context_diet/"):]
    return os.path.join(root, rel)


# group -> command -> (path relative to the tree root, args put before the user's, summary)
COMMANDS = {
    "measure": {
        "claude": ("measure/start_tokens.py", [], "Claude Code start tokens per session, split by block"),
        "codex": ("measure/codex_start.py", [], "Codex CLI start tokens per rollout, split by source"),
        "kiro": ("measure/kiro_footprint.py", [], "Kiro steering and agent footprint (optional live probe)"),
        "opencode": ("measure/opencode_start.py", [], "OpenCode start tokens per session"),
        "tools": ("measure/probe-interactive.sh", [], "cost of built-in tools in real interactive sessions (MODEL)"),
        "ablate": ("measure/ablate.sh", [], "headless component ablation (MODEL)"),
        "all": ("context_diet/commands/measure_all.py", [], "every read-only measurer that has data, in one report"),
    },
    "audit": {
        "skills": ("audit/audit.py", [], "suggest skillOverrides from skill usage"),
        "usage": ("audit/skill-usage.py", [], "how often each skill fired (CSV)"),
        "mcp": ("audit/mcp-usage.py", [], "calls per MCP server, suggest deniedMcpServers"),
    },
    "lint": {
        "skills": ("audit/skill-lint.py", [], "skill description length cap"),
        "memory": ("audit/memory-lint.py", [], "CLAUDE.md and @imports: dangling pointers, cycles, duplicates"),
        "handoffs": ("audit/handoff-lint.py", [], "hidden commands or skills referenced as model handoffs"),
    },
    "ratchet": {
        "check": ("audit/size-ratchet.py", [], "fail when pinned sizes grow past the baseline"),
        "update": ("audit/size-ratchet.py", ["--update"], "pin the current sizes as the baseline"),
    },
    "ab": {
        "mine": ("ab/mine.py", [], "mine prompts and skill picks from session logs"),
        "arms": ("ab/make_arms.py", [], "build settings arms from skill states"),
        "rename-arms": ("ab/make_rename_arms.py", [], "build rename arms"),
        "filter": ("ab/filter.py", [], "judge-filter mined cases (MODEL)"),
        "synth": ("ab/synth.py", [], "synthesize missing positives (MODEL)"),
        "run": ("ab/run.py", [], "run cases across arms (MODEL)"),
        "quick": ("ab/quick_ab.py", [], "small A/B between two settings files (MODEL)"),
        "suite": ("ab/suite.py", [], "arms x splits x profiles, resumable (MODEL)"),
        "report": ("ab/report.py", [], "recall, wrong pick, false fires, McNemar"),
        "verdict": ("ab/noninferiority.py", [], "non-inferiority verdict for a skill cut"),
        "client": ("ab/run_client.py", [], "cross-client A/B: build | check | probe | run"),
    },
    "artifact": {
        "status": ("tools/artifacts.sh", ["status"], "how the Artifact tool is switched off"),
        "fix": ("tools/artifacts.sh", ["fix"], "remove Artifact keys from settings.json (backs it up first)"),
        "publish": ("tools/publish-artifact.sh", [], "publish a page from a side session (MODEL)"),
    },
    "doctor": ("context_diet/commands/doctor.py", [], "check the machine: CLIs, config dirs, settings, sessions"),
    "plan": ("context_diet/commands/plan.py", [], "write a PLAN of suggested changes (read-only)"),
    "apply": ("context_diet/commands/apply.py", [], "turn a PLAN into a candidate settings file for an arm"),
    "snapshot": ("context_diet/commands/snapshot.py", [], "record sizes and settings state to a file"),
    "compare": ("context_diet/commands/compare.py", [], "diff two snapshots"),
    "backup": ("context_diet/commands/backup.py", [], "copy client settings files to a backup dir"),
    "rollback": ("context_diet/commands/rollback.py", [], "restore settings files from a backup"),
}

MODEL_NOTE = "MODEL commands call a model: they require --model ID and take --deadline, --keep-api-key, --dry-run."


def usage_text():
    lines = ["usage: cdiet GROUP COMMAND [ARGS...] | cdiet COMMAND [ARGS...]", "",
             "Run `cdiet GROUP COMMAND --help` for a command's flags.", ""]
    for name, spec in COMMANDS.items():
        if isinstance(spec, dict):
            lines.append("%s:" % name)
            for cmd, (_, _, summary) in spec.items():
                lines.append("  %-12s %s" % (cmd, summary))
        else:
            lines.append("%-14s %s" % (name, spec[2]))
    lines += ["", "ratchet --ci     same as `ratchet check --ci`", "",
              MODEL_NOTE, "Exit codes: 0 ok, 1 findings, 2 usage, 3 environment.",
              "Shared flags: --config-dir DIR, --now ISO, --json, --quiet."]
    return "\n".join(lines)


def group_usage(group):
    lines = ["usage: cdiet %s COMMAND [ARGS...]" % group, ""]
    for cmd, (_, _, summary) in COMMANDS[group].items():
        lines.append("  %-12s %s" % (cmd, summary))
    return "\n".join(lines)


def resolve(argv):
    """Map argv to (script path, full args). Raises SystemExit(2) on a usage error."""
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(usage_text(), file=sys.stdout if argv else sys.stderr)
        raise SystemExit(0 if argv else 2)
    if argv[0] == "--version":
        print("cdiet %s" % __version__)
        raise SystemExit(0)
    name, rest = argv[0], list(argv[1:])
    spec = COMMANDS.get(name)
    if spec is None:
        print("cdiet: unknown command %r\n\n%s" % (name, usage_text()), file=sys.stderr)
        raise SystemExit(2)
    if isinstance(spec, dict):
        if name == "ratchet" and rest and rest[0] == "--ci":
            rest = ["check"] + rest
        if not rest or rest[0] in ("-h", "--help"):
            print(group_usage(name), file=sys.stdout if rest else sys.stderr)
            raise SystemExit(0 if rest else 2)
        cmd = spec.get(rest[0])
        if cmd is None:
            print("cdiet %s: unknown command %r\n\n%s" % (name, rest[0], group_usage(name)),
                  file=sys.stderr)
            raise SystemExit(2)
        rel, pre, _ = cmd
        rest = rest[1:]
    else:
        rel, pre, _ = spec
    return script_path(rel), pre + rest


def command_line(path, args):
    if path.endswith(".sh"):
        return ["bash", path] + args
    return [sys.executable, path] + args


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        path, args = resolve(argv)
    except SystemExit as e:
        return e.code
    if not os.path.isfile(path):
        print("cdiet: missing script %s (broken install?)" % path, file=sys.stderr)
        return 3
    cmd = command_line(path, args)
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        os.execvp(cmd[0], cmd)
    except OSError as e:
        print("cdiet: cannot run %s: %s" % (cmd[0], e), file=sys.stderr)
        return 3
    return 0  # not reached


if __name__ == "__main__":
    sys.exit(main())
