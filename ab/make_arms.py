#!/usr/bin/env python3
"""Build A/B "arm" settings files: complete skillOverrides maps.

Each arm pins EVERY skill found in --skills-dir to an explicit state, so arms
never depend on ambient defaults. Output: one `<arm>.json` per arm, shaped
{"skillOverrides": {"<skill>": "<state>", ...}}, passed to `claude --settings`.

States: on | name-only | user-invocable-only | off

Skill discovery: every subdirectory containing SKILL.md (name taken from frontmatter
`name:`, else the directory name) and every *.md, including nested command trees:
commands/team/dev/context.md is named "team:dev:context" (path segments joined by ":").

Example:
  make_arms.py --skills-dir ~/.claude/skills --out arms \\
      --arm before --arm after \\
      --set 'after:deploy-*=name-only' --set 'after:old-thing=user-invocable-only'
Also writes order.txt so run.py/report.py treat the first --arm as the baseline.
Rules apply in order; the SKILL part is an fnmatch glob.
Exit: 0 ok, 2 bad --set / unknown arm / bad settings content, 3 skills dir, --base-settings file
missing or no skills found. --quiet drops the per-arm progress lines.
"""
import argparse
import fnmatch
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
import cli  # noqa: E402

STATES = ("on", "name-only", "user-invocable-only", "off")


def skill_name(path, fallback):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            head = fh.read(4000)
    except OSError:
        return fallback
    m = re.match(r"---\s*\n(.*?)\n---", head, re.S)
    if m:
        n = re.search(r"^name:\s*['\"]?([^'\"\n]+?)['\"]?\s*$", m.group(1), re.M)
        if n:
            return n.group(1).strip()
    return fallback


def iter_skills(skills_dir, _prefix="", _depth=0):
    """Yield (fallback_name, file) for every skill under skills_dir.

    A dir holding SKILL.md is a skill named by its dir name alone, even under a namespace
    (ns/foo/SKILL.md -> "foo", as Claude Code names skills).
    Any other dir is a namespace: .md files below it are commands named by their path
    segments joined with ":" (commands/team/dev/context.md -> "team:dev:context")."""
    if _depth > 8:
        return
    for entry in sorted(os.listdir(skills_dir)):
        if entry.startswith("."):
            continue
        p = os.path.join(skills_dir, entry)
        if os.path.isdir(p):
            if os.path.exists(os.path.join(p, "SKILL.md")):
                yield entry, os.path.join(p, "SKILL.md")
            else:
                for item in iter_skills(p, _prefix + entry + ":", _depth + 1):
                    yield item
        elif os.path.isfile(p) and entry.endswith(".md") and entry.lower() != "readme.md":
            yield _prefix + entry[:-3], p


def discover(skills_dir):
    return [skill_name(f, fallback) for fallback, f in iter_skills(skills_dir)]


def load_base(path):
    """skillOverrides from a settings.json, so arms start from your current setup."""
    with open(os.path.expanduser(path), encoding="utf-8") as fh:
        ov = json.load(fh).get("skillOverrides") or {}
    bad = {k: v for k, v in ov.items() if v not in STATES}
    if bad:
        raise SystemExit("unknown states in %s: %s" % (path, bad))
    return ov


def build_arms(names, arm_names, rules, default_state="on", base=None):
    base = base or {}
    arms = {a: {n: base.get(n, default_state) for n in names} for a in arm_names}
    for arm, pattern, state in rules:
        if arm not in arms:
            raise SystemExit("--set refers to unknown arm %r" % arm)
        hit = [n for n in names if fnmatch.fnmatchcase(n, pattern)]
        if not hit:
            cli.warn("warning: pattern %r matched no skill (arm %s)" % (pattern, arm))
        for n in hit:
            arms[arm][n] = state
    return arms


def parse_rule(s):
    m = re.match(r"^([^:=]+):(.+)=([a-z-]+)$", s)
    if not m or m.group(3) not in STATES:
        raise SystemExit("bad --set %r; want ARM:SKILL_GLOB=STATE with STATE in %s" % (s, "|".join(STATES)))
    return m.group(1), m.group(2), m.group(3)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--skills-dir", required=True)
    ap.add_argument("--out", required=True, help="directory for <arm>.json files")
    ap.add_argument("--arm", action="append", default=[], help="arm name (repeatable; first = baseline). Default: before")
    ap.add_argument("--set", dest="sets", action="append", default=[], metavar="ARM:GLOB=STATE")
    ap.add_argument("--default-state", default="on", choices=STATES)
    ap.add_argument("--base-settings", metavar="SETTINGS_JSON",
                    help="start every arm from this file's skillOverrides (e.g. ~/.claude/settings.json); "
                         "skills it doesn't mention get --default-state")
    cli.add_common(ap, json_flag=False)
    a = ap.parse_args(argv)

    try:
        names = discover(a.skills_dir)
    except OSError as e:
        raise cli.EnvError("cannot read skills dir %s: %s" % (a.skills_dir, e))
    if not names:
        raise cli.EnvError("no skills found in %s" % a.skills_dir)
    arm_names = a.arm or ["before"]
    try:
        base = load_base(a.base_settings) if a.base_settings else None
    except OSError as e:
        raise cli.EnvError("cannot read --base-settings %s: %s" % (a.base_settings, e))
    except ValueError as e:
        raise cli.UsageError("--base-settings %s is not valid JSON: %s" % (a.base_settings, e))
    except SystemExit as e:
        raise cli.UsageError(str(e.code))
    try:
        arms = build_arms(names, arm_names, [parse_rule(s) for s in a.sets], a.default_state, base)
    except SystemExit as e:  # helpers keep SystemExit(msg); a message is a usage error
        raise cli.UsageError(str(e.code))
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "order.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(arm_names) + "\n")  # run.py uses this: first arm = baseline
    for arm, ov in arms.items():
        path = os.path.join(a.out, arm + ".json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"skillOverrides": ov}, fh, indent=2, sort_keys=True)
            fh.write("\n")
        counts = {}
        for v in ov.values():
            counts[v] = counts.get(v, 0) + 1
        cli.note("%s: %d skills %s -> %s" % (arm, len(ov), counts, path))
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
