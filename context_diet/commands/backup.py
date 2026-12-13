"""cdiet backup: copy each client's settings files into a backup dir (sources are only read).

  cdiet backup [--client claude|codex|kiro|opencode|all]... [--out DIR] [--dry-run] [--json]

Default --out is ~/.context-diet/backups/<UTC timestamp>. An --out inside any client config
dir is refused (exit 2). Writes OUT/<client>/<relative path> and OUT/manifest.json.
Exit: 0 ok, 2 refused/usage, 3 nothing found to back up.
"""
import argparse
import datetime
import hashlib
import json
import os
import shutil
import sys

import _paths; _paths.use_lib()
import cli
import _clients


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def collect(clients, env=None):
    files = []
    for c in clients:
        for src, rel, _opt in _clients.existing_files(c, env):
            files.append({"client": c, "source": os.path.abspath(src), "path": rel})
    return files


def copy_into(out, files):
    """Copy each file into out/<client>/<path>, return manifest entries (with sha256, bytes)."""
    entries = []
    for f in files:
        dst = os.path.join(out, f["client"], f["path"])
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(f["source"], dst)
        entries.append(dict(f, sha256=sha256(dst), bytes=os.path.getsize(dst)))
    return entries


def write_manifest(out, entries, now):
    m = {"kind": "context-diet-backup", "version": 1, "created": now.isoformat(), "files": entries}
    with open(os.path.join(out, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(m, fh, indent=1)
        fh.write("\n")
    return m


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cdiet backup", description=__doc__.split("\n\n")[0])
    ap.add_argument("--client", action="append", choices=list(_clients.CLIENTS) + ["all"],
                    help="client to back up (repeatable; default all)")
    ap.add_argument("--out", metavar="DIR", help="backup dir (default ~/.context-diet/backups/<UTC ts>)")
    ap.add_argument("--dry-run", action="store_true", help="list what would be copied, copy nothing")
    cli.add_common(ap)
    args = ap.parse_args(argv)
    clients = list(_clients.CLIENTS)
    if args.client and "all" not in args.client:
        clients = [c for c in _clients.CLIENTS if c in args.client]
    now = args.now or datetime.datetime.now(datetime.timezone.utc)
    stamp = now.astimezone(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = os.path.abspath(os.path.expanduser(args.out)) if args.out else os.path.join(
        os.path.expanduser("~"), ".context-diet", "backups", stamp)
    root = _clients.inside_any_root(out)
    if root:
        raise cli.UsageError("refusing --out %s: it is inside the client config dir %s" % (out, root))
    files = collect(clients)
    if not files:
        raise cli.EnvError("nothing to back up: no settings files found for %s" % ", ".join(clients))
    if args.dry_run:
        entries = files
    else:
        os.makedirs(out, exist_ok=True)
        entries = copy_into(out, files)
        write_manifest(out, entries, now)
    if args.json:
        cli.print_json({"command": "backup", "dir": out, "dry_run": args.dry_run, "files": entries})
    else:
        for e in entries:
            print("%s %s -> %s" % ("would copy" if args.dry_run else "copied", e["source"],
                                    os.path.join(out, e["client"], e["path"])))
        print(out)
    return cli.EXIT_OK


if __name__ == "__main__":
    sys.exit(cli.run(main))
