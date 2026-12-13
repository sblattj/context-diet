"""cdiet rollback BACKUP_DIR: restore settings files from a `cdiet backup` directory.

  cdiet rollback BACKUP_DIR [--only CLIENT]... [--dry-run] [--yes] [--json]

Every backup copy is checked against its sha256 first; any mismatch or missing copy exits 3
and restores nothing. Without --yes it lists what would be restored and exits 2. With --yes
it first saves the current versions of the files it will overwrite into
<BACKUP_DIR>.pre-rollback-<ts>, then restores, then prints both dirs.
Exit: 0 ok, 2 needs --yes / usage, 3 bad or missing backup.
"""
import argparse
import datetime
import json
import os
import shutil
import sys

import _paths; _paths.use_lib()
import cli
import _clients
import backup


def load_manifest(bdir):
    mp = os.path.join(bdir, "manifest.json")
    if not os.path.isfile(mp):
        raise cli.EnvError("no manifest.json in %s" % bdir)
    try:
        with open(mp, encoding="utf-8") as fh:
            m = json.load(fh)
    except (OSError, ValueError) as e:
        raise cli.EnvError("unreadable manifest %s: %s" % (mp, e))
    if not isinstance(m, dict) or m.get("kind") != "context-diet-backup" or m.get("version") != 1 \
            or not isinstance(m.get("files"), list):
        raise cli.EnvError("%s is not a context-diet-backup v1 manifest" % mp)
    return m


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cdiet rollback", description=__doc__.split("\n\n")[0])
    ap.add_argument("backup_dir", metavar="BACKUP_DIR")
    ap.add_argument("--only", action="append", choices=list(_clients.CLIENTS), metavar="CLIENT",
                    help="restore only this client (repeatable)")
    ap.add_argument("--dry-run", action="store_true", help="list source <- backup and whether they differ")
    ap.add_argument("--yes", action="store_true", help="really restore (default: list and exit 2)")
    cli.add_common(ap, config_dir=False)
    args = ap.parse_args(argv)
    bdir = os.path.abspath(os.path.expanduser(args.backup_dir))
    if not os.path.isdir(bdir):
        raise cli.EnvError("backup dir not found: %s" % bdir)
    m = load_manifest(bdir)
    files = [f for f in m["files"] if not args.only or f.get("client") in args.only]
    if not files:
        raise cli.EnvError("no files in the manifest for the requested clients")
    items = []
    for f in files:
        try:
            client, rel, src, want = f["client"], f["path"], f["source"], f["sha256"]
        except (KeyError, TypeError):
            raise cli.EnvError("malformed manifest entry: %r" % (f,))
        copy = os.path.realpath(os.path.join(bdir, client, rel))
        if not _clients.is_inside(copy, bdir):
            raise cli.EnvError("manifest path escapes the backup dir: %s" % rel)
        if not os.path.isfile(copy):
            raise cli.EnvError("backup copy missing: %s" % copy)
        if backup.sha256(copy) != want:
            raise cli.EnvError("backup copy changed (sha256 mismatch): %s" % copy)
        differs = not os.path.isfile(src) or backup.sha256(src) != want
        items.append({"client": client, "source": src, "path": rel, "backup": copy, "differs": differs})
    now = args.now or datetime.datetime.now(datetime.timezone.utc)
    pre = None
    restored = False
    if args.yes and not args.dry_run:
        stamp = now.astimezone(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        pre = "%s.pre-rollback-%s" % (bdir.rstrip(os.sep), stamp)
        n = 1
        while os.path.exists(pre):
            n += 1
            pre = "%s.pre-rollback-%s-%d" % (bdir.rstrip(os.sep), stamp, n)
        current = [{"client": i["client"], "source": i["source"], "path": i["path"]}
                   for i in items if os.path.isfile(i["source"])]
        os.makedirs(pre)
        backup.write_manifest(pre, backup.copy_into(pre, current), now)
        for i in items:
            os.makedirs(os.path.dirname(i["source"]), exist_ok=True)
            shutil.copy2(i["backup"], i["source"])
        restored = True
    if args.json:
        cli.print_json({"command": "rollback", "backup_dir": bdir, "pre_rollback_dir": pre,
                        "dry_run": args.dry_run, "restored": restored, "files": items})
    else:
        for i in items:
            print("%s <- %s (%s)" % (i["source"], i["backup"], "differs" if i["differs"] else "same"))
        if restored:
            print("restored %d files from %s" % (len(items), bdir))
            print("previous versions saved in %s" % pre)
        elif not args.dry_run:
            print("pass --yes to restore")
    if not restored and not args.dry_run:
        if args.json:
            print("pass --yes to restore", file=sys.stderr)
        return cli.EXIT_USAGE
    return cli.EXIT_OK


if __name__ == "__main__":
    sys.exit(cli.run(main))
