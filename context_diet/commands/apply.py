"""cdiet apply PLAN --arm NAME: turn a PLAN into a candidate settings file.

  cdiet apply PLAN --arm NAME [--base FILE] [--out DIR] [--only ID]... [--skip ID]...
                   [--force] [--dry-run] [--json]

Applies the PLAN's claude/settings.json changes (ops set, append-unique, delete) to a deep
copy of --base (default $CLAUDE_CONFIG_DIR/settings.json, else ~/.claude/settings.json; read
only, missing means {}) and writes the FULL candidate to OUT/NAME.json (default OUT ./arms),
usable as `claude --settings OUT/NAME.json`. Never writes a live settings file: an output
path that is one, or lies inside a client config dir (symlinks followed), is refused, as is
an existing candidate without --force. Other-client changes are reported as skipped.
Exit: 0 ok, 1 a change could not be applied, 2 usage/refused/malformed plan, 3 missing plan.
"""
import argparse
import copy
import json
import os
import sys

import _paths; _paths.use_lib()
import cli
import _clients

OPS = ("set", "append-unique", "delete")


def validate(plan):
    if not isinstance(plan, dict) or plan.get("kind") != "context-diet-plan":
        raise cli.UsageError('malformed PLAN: kind must be "context-diet-plan"')
    if plan.get("version") != 1:
        raise cli.UsageError("malformed PLAN: unsupported version %r (want 1)" % (plan.get("version"),))
    changes = plan.get("changes")
    if not isinstance(changes, list):
        raise cli.UsageError("malformed PLAN: changes must be a list")
    ids = set()
    for i, c in enumerate(changes):
        if not isinstance(c, dict):
            raise cli.UsageError("malformed PLAN: change %d is not an object" % i)
        if c.get("op") not in OPS:
            raise cli.UsageError("malformed PLAN: change %d has unknown op %r" % (i, c.get("op")))
        p = c.get("path")
        if not isinstance(p, list) or not p or not all(isinstance(k, str) for k in p):
            raise cli.UsageError("malformed PLAN: change %d path must be a non-empty list of strings" % i)
        if c["op"] != "delete" and "value" not in c:
            raise cli.UsageError("malformed PLAN: change %d (%s) needs a value" % (i, c["op"]))
        if not isinstance(c.get("id"), str):
            raise cli.UsageError("malformed PLAN: change %d needs a string id" % i)
        if c["id"] in ids:
            raise cli.UsageError("malformed PLAN: duplicate change id %r" % c["id"])
        ids.add(c["id"])
    return changes


def apply_change(doc, c):
    """Mutate doc. Return 'applied', 'unchanged' or 'conflict: ...'."""
    path, node = c["path"], doc
    for k in path[:-1]:
        if k not in node:
            if c["op"] == "delete":
                return "unchanged"
            node[k] = {}
        node = node[k]
        if not isinstance(node, dict):
            return "conflict: %s is not an object" % k
    last = path[-1]
    if c["op"] == "set":
        if last in node and node[last] == c["value"]:
            return "unchanged"
        node[last] = copy.deepcopy(c["value"])
        return "applied"
    if c["op"] == "delete":
        if last not in node:
            return "unchanged"
        del node[last]
        return "applied"
    cur = node.get(last)
    if last in node and not isinstance(cur, list):
        return "conflict: %s is not a list" % last
    if cur is None:
        node[last] = [copy.deepcopy(c["value"])]
        return "applied"
    if c["value"] in cur:
        return "unchanged"
    cur.append(copy.deepcopy(c["value"]))
    return "applied"


def check_target(target, base):
    real = os.path.realpath(target)
    if real in _clients.live_settings_paths() or real == os.path.realpath(base):
        raise cli.UsageError("refusing to write %s: it resolves to the live settings file %s"
                             % (target, real))
    root = _clients.inside_any_root(real)
    if root:
        raise cli.UsageError("refusing to write %s: it resolves inside the client config dir %s"
                             % (target, root))
    return real


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cdiet apply", description=__doc__.split("\n\n")[0])
    ap.add_argument("plan", metavar="PLAN")
    ap.add_argument("--arm", required=True, metavar="NAME", help="candidate name; writes OUT/NAME.json")
    ap.add_argument("--base", metavar="FILE", help="settings to start from (read only)")
    ap.add_argument("--out", metavar="DIR", default="arms", help="output dir (default ./arms)")
    ap.add_argument("--only", action="append", metavar="ID", help="apply only this change id (repeatable)")
    ap.add_argument("--skip", action="append", metavar="ID", help="skip this change id (repeatable)")
    ap.add_argument("--force", action="store_true", help="overwrite an existing candidate")
    ap.add_argument("--dry-run", action="store_true", help="show the changes, write nothing")
    cli.add_common(ap)
    args = ap.parse_args(argv)
    if not args.arm or os.sep in args.arm or args.arm in (".", "..") or (os.altsep and os.altsep in args.arm):
        raise cli.UsageError("--arm must be a plain name, got %r" % args.arm)
    plan_path = os.path.expanduser(args.plan)
    if not os.path.isfile(plan_path):
        raise cli.EnvError("PLAN not found: %s" % plan_path)
    try:
        with open(plan_path, encoding="utf-8") as fh:
            plan = json.load(fh)
    except ValueError as e:
        raise cli.UsageError("malformed PLAN: not JSON (%s)" % e)
    except OSError as e:
        raise cli.EnvError("cannot read PLAN %s: %s" % (plan_path, e))
    changes = validate(plan)
    known = {c["id"] for c in changes}
    for flag, ids in (("--only", args.only), ("--skip", args.skip)):
        for i in ids or []:
            if i not in known:
                raise cli.UsageError("%s %s: no such change id in the PLAN" % (flag, i))
    base = os.path.expanduser(args.base) if args.base else os.path.join(
        _clients.config_roots()["claude"], "settings.json")
    target = os.path.join(os.path.abspath(os.path.expanduser(args.out)), args.arm + ".json")
    real = check_target(target, base)
    if os.path.lexists(target) and not args.force:
        raise cli.UsageError("candidate exists: %s (pass --force to overwrite)" % target)
    doc = {}
    if os.path.isfile(base):
        try:
            with open(base, encoding="utf-8") as fh:
                doc = json.load(fh)
        except (ValueError, OSError) as e:
            raise cli.EnvError("cannot read base %s: %s" % (base, e))
        if not isinstance(doc, dict):
            raise cli.EnvError("base %s is not a JSON object" % base)
    doc = copy.deepcopy(doc)
    report = []
    for c in changes:
        row = {"id": c["id"], "client": c.get("client"), "file": c.get("file"), "op": c["op"],
               "path": c["path"], "why": c.get("why")}
        if args.only and c["id"] not in args.only:
            row["status"] = "skipped"
            row["reason"] = "not in --only"
        elif args.skip and c["id"] in args.skip:
            row["status"] = "skipped"
            row["reason"] = "--skip"
        elif c.get("client") != "claude" or c.get("file") != "settings.json":
            row["status"] = "skipped"
            row["reason"] = "only claude settings.json changes are applied in v1"
        else:
            st = apply_change(doc, c)
            if st.startswith("conflict"):
                row["status"], row["reason"] = "conflict", st[len("conflict: "):]
            else:
                row["status"] = st
        report.append(row)
    conflicts = [r for r in report if r["status"] == "conflict"]
    if not args.dry_run:
        os.makedirs(os.path.dirname(real), exist_ok=True)
        with open(real, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2)
            fh.write("\n")
    if args.json:
        cli.print_json({"command": "apply", "arm": args.arm, "base": base, "out": target,
                        "dry_run": args.dry_run, "changes": report})
    else:
        for r in report:
            extra = " (%s)" % r["reason"] if r.get("reason") else ""
            print("%-10s %s %s %s%s" % (r["status"], r["id"], r["op"], ".".join(r["path"]), extra))
        print("%s %s" % ("would write" if args.dry_run else "wrote", target))
        if not args.dry_run:
            print("use: claude --settings %s" % target)
    return cli.EXIT_FINDINGS if conflicts else cli.EXIT_OK


if __name__ == "__main__":
    sys.exit(cli.run(main))
