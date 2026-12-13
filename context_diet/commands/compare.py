#!/usr/bin/env python3
"""Diff two snapshots made by `cdiet snapshot`: sizes, settings, start tokens.

Reports per size entry added / removed / grew / shrank with the delta, skillOverrides keys added,
removed or changed, denied MCP servers added or removed, and the change in each client's median
start. Growth (an added or bigger entry, a higher start) exits 1 unless --allow-growth.

Exit status: 0 nothing grew (or --allow-growth), 1 something grew, 2 a snapshot of the wrong kind
or version or not JSON, 3 a snapshot file is missing.
"""
import argparse
import json
import os
import sys

import _paths
_paths.use_lib()
import cli  # noqa: E402

KIND = "context-diet-snapshot"
VERSION = 1


def load(path):
    path = os.path.expanduser(path)
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        raise cli.EnvError("no such snapshot: %s" % path)
    except OSError as e:
        raise cli.EnvError("cannot read snapshot %s: %s" % (path, e))
    except ValueError as e:
        raise cli.UsageError("not a snapshot (invalid JSON) %s: %s" % (path, e))
    if not isinstance(d, dict) or d.get("kind") != KIND:
        raise cli.UsageError("not a context-diet snapshot: %s" % path)
    if d.get("version") != VERSION:
        raise cli.UsageError("unsupported snapshot version %r in %s (want %d)"
                             % (d.get("version"), path, VERSION))
    return d


def diff_sizes(old, new):
    old, new = old if isinstance(old, dict) else {}, new if isinstance(new, dict) else {}
    out = []
    for k in sorted(set(old) | set(new)):
        if k not in old:
            out.append({"entry": k, "status": "added", "old": None, "new": new[k], "delta": new[k]})
        elif k not in new:
            out.append({"entry": k, "status": "removed", "old": old[k], "new": None, "delta": -old[k]})
        elif new[k] > old[k]:
            out.append({"entry": k, "status": "grew", "old": old[k], "new": new[k],
                        "delta": new[k] - old[k]})
        elif new[k] < old[k]:
            out.append({"entry": k, "status": "shrank", "old": old[k], "new": new[k],
                        "delta": new[k] - old[k]})
    return out


def _keyed(items):
    return {json.dumps(x, sort_keys=True): x for x in items}


def diff_settings(a, b):
    a, b = a if isinstance(a, dict) else {}, b if isinstance(b, dict) else {}
    so, sn = a.get("skillOverrides") or {}, b.get("skillOverrides") or {}
    ds, dn = _keyed(a.get("deniedMcpServers") or []), _keyed(b.get("deniedMcpServers") or [])
    ko, kn = set(a.get("artifactKeys") or []), set(b.get("artifactKeys") or [])
    return {
        "sha_changed": a.get("sha256") != b.get("sha256"),
        "skillOverrides": {
            "added": sorted(set(sn) - set(so)), "removed": sorted(set(so) - set(sn)),
            "changed": [{"key": k, "old": so[k], "new": sn[k]} for k in sorted(set(so) & set(sn))
                        if so[k] != sn[k]]},
        "deniedMcpServers": {"added": [dn[k] for k in sorted(set(dn) - set(ds))],
                             "removed": [ds[k] for k in sorted(set(ds) - set(dn))]},
        "artifactKeys": {"added": sorted(kn - ko), "removed": sorted(ko - kn)},
        "env_disable_artifact": None if a.get("env_disable_artifact") == b.get("env_disable_artifact")
        else {"old": a.get("env_disable_artifact"), "new": b.get("env_disable_artifact")},
    }


def diff_start(a, b):
    a, b = a if isinstance(a, dict) else {}, b if isinstance(b, dict) else {}
    out = {}
    for k in sorted(set(a) | set(b)):
        o, n = a.get(k), b.get(k)
        out[k] = {"old": o, "new": n, "delta": n - o if o is not None and n is not None else None}
    return out


def grew_count(sizes, start):
    n = sum(1 for e in sizes if e["status"] in ("added", "grew"))
    return n + sum(1 for v in start.values() if v["delta"] is not None and v["delta"] > 0)


def render(sizes, settings, start, grew):
    L = []
    for e in sizes:
        if e["status"] == "added":
            L.append("ADDED   %s %d" % (e["entry"], e["new"]))
        elif e["status"] == "removed":
            L.append("REMOVED %s (was %d)" % (e["entry"], e["old"]))
        else:
            L.append("%-7s %s %+d (%d -> %d)" % (e["status"].upper(), e["entry"], e["delta"],
                                                 e["old"], e["new"]))
    sk = settings["skillOverrides"]
    for k in sk["added"]:
        L.append("skillOverrides + %s" % k)
    for k in sk["removed"]:
        L.append("skillOverrides - %s" % k)
    for c in sk["changed"]:
        L.append("skillOverrides ~ %s: %s -> %s" % (c["key"], c["old"], c["new"]))
    for x in settings["deniedMcpServers"]["added"]:
        L.append("deniedMcpServers + %s" % json.dumps(x))
    for x in settings["deniedMcpServers"]["removed"]:
        L.append("deniedMcpServers - %s" % json.dumps(x))
    for k in settings["artifactKeys"]["added"]:
        L.append("artifactKeys + %s" % k)
    for k in settings["artifactKeys"]["removed"]:
        L.append("artifactKeys - %s" % k)
    if settings["env_disable_artifact"]:
        L.append("env_disable_artifact: %s -> %s" % (settings["env_disable_artifact"]["old"],
                                                      settings["env_disable_artifact"]["new"]))
    if settings["sha_changed"]:
        L.append("settings.json changed")
    for k, v in start.items():
        if v["delta"]:
            L.append("start %s %+d (%s -> %s)" % (k, v["delta"], v["old"], v["new"]))
    L.append("%d grew" % grew if grew else "nothing grew")
    return L


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 epilog="\n\n".join(__doc__.split("\n\n")[1:]),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("a", metavar="A", help="the older snapshot")
    ap.add_argument("b", metavar="B", help="the newer snapshot")
    ap.add_argument("--allow-growth", action="store_true", help="exit 0 even when something grew")
    cli.add_common(ap, now=False, config_dir=False)
    a = ap.parse_args(argv)
    old, new = load(a.a), load(a.b)
    sizes = diff_sizes(old.get("sizes"), new.get("sizes"))
    settings = diff_settings(old.get("settings"), new.get("settings"))
    start = diff_start(old.get("start"), new.get("start"))
    grew = grew_count(sizes, start)
    if a.json:
        cli.print_json({"command": "compare", "sizes": sizes, "settings": settings,
                        "start": start, "grew": grew})
    else:
        print("\n".join(render(sizes, settings, start, grew)))
    return cli.EXIT_FINDINGS if grew and not a.allow_growth else cli.EXIT_OK


if __name__ == "__main__":
    sys.exit(cli.run(main))
