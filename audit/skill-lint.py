#!/usr/bin/env python3
"""Lint SKILL.md files: `description` + `when_to_use` must fit in a character cap.

Every skill's description and when_to_use are loaded into every prompt, so long
trigger lists are a recurring token cost. Overflow belongs in a `## More
triggers` section in the skill body, which loads only when the skill fires.

With --settings, skills whose skillOverrides state is not "on" (name-only,
user-invocable-only, off) are skipped: their description is never loaded.

--json prints {command, cap, findings: [{path, name, chars, ...}], checked, skipped}.

Exit status: 0 clean, 1 over the cap, 2 usage error, 3 no SKILL.md files found.
"""
import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "lib"))
import cli  # noqa: E402
import skill_meta  # noqa: E402

DEFAULT_CAP = 600


def collect(paths):
    """Expand files/dirs to SKILL.md paths. A dir may be a skill dir or a root of skill dirs."""
    out = []
    for p in paths:
        if os.path.isdir(p):
            direct = os.path.join(p, "SKILL.md")
            if os.path.isfile(direct):
                out.append(direct)
            out.extend(sorted(glob.glob(os.path.join(p, "**", "SKILL.md"), recursive=True)))
        elif os.path.isfile(p):
            out.append(p)
    seen, uniq = set(), []
    for p in out:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq


def load_overrides(path):
    with open(os.path.expanduser(path), encoding="utf-8") as fh:
        return json.load(fh).get("skillOverrides") or {}


def skill_name(path, meta):
    return (meta or {}).get("name") or os.path.basename(os.path.dirname(path))


def lint_file(path, cap):
    """Return a violation dict or None."""
    sk = skill_meta.read_skill(path)
    if sk is None:
        return {"path": path, "length": 0, "cap": cap, "problem": "unreadable"}
    meta = sk["meta"]
    n = skill_meta.listing_length(meta)
    if n <= cap:
        return None
    return {"path": path, "length": n, "cap": cap, "over": n - cap,
            "problem": "over-cap",
            "fields": {k: len(meta.get(k, "") or "") for k in skill_meta.FIELDS_COUNTED},
            "has_more_triggers": "## More triggers" in sk["body"]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 epilog="\n\n".join(__doc__.split("\n\n")[1:]),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", help="SKILL.md files or directories to scan")
    ap.add_argument("--cap", type=int, default=DEFAULT_CAP,
                    help="max description+when_to_use chars (default %d)" % DEFAULT_CAP)
    ap.add_argument("--settings", metavar="SETTINGS_JSON",
                    help="skip skills this file's skillOverrides doesn't fully list (e.g. ~/.claude/settings.json)")
    cli.add_common(ap)
    a = ap.parse_args(argv)
    try:
        overrides = load_overrides(a.settings) if a.settings else {}
    except OSError as e:
        print("cannot read --settings %s: %s" % (a.settings, e), file=sys.stderr)
        return cli.EXIT_ENV
    except ValueError as e:
        print("--settings %s is not valid JSON: %s" % (a.settings, e), file=sys.stderr)
        return cli.EXIT_USAGE
    files = collect(a.paths)
    if not files:
        print("no SKILL.md files found", file=sys.stderr)
        return cli.EXIT_ENV
    bad = skipped = 0
    found = []
    for f in files:
        if overrides:
            sk = skill_meta.read_skill(f)
            if overrides.get(skill_name(f, sk and sk["meta"]), "on") != "on":
                skipped += 1
                continue
        v = lint_file(f, a.cap)
        if v is None:
            continue
        bad += 1
        sk = skill_meta.read_skill(f)
        v["name"] = skill_name(f, sk and sk["meta"])
        v["chars"] = v["length"]
        found.append(v)
        if a.json:
            continue
        if v["problem"] == "unreadable":
            print("%s: unreadable" % f)
            continue
        print("%s: description+when_to_use is %d chars (cap %d, over by %d; description=%d, when_to_use=%d)"
              % (f, v["length"], v["cap"], v["over"], v["fields"]["description"], v["fields"]["when_to_use"]))
        if v["has_more_triggers"]:
            print("  suggestion: shorten the description; extra trigger phrases can go in the existing '## More triggers' section")
        else:
            print("  suggestion: keep the first sentence(s) in the description and move the extra trigger phrases to a '## More triggers' section in the body")
    if a.json:
        cli.print_json({"command": "lint skills", "cap": a.cap, "findings": found,
                        "checked": len(files) - skipped, "skipped": skipped})
        return cli.EXIT_FINDINGS if bad else cli.EXIT_OK
    print("%d skill(s) checked, %d over the cap" % (len(files) - skipped, bad)
          + (", %d skipped (not fully listed in %s)" % (skipped, a.settings) if skipped else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
