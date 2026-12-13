"""Shared command-line conventions for every context-diet script and the cdiet dispatcher.

Exit codes (the same for the old script paths and for `cdiet ...`):
  0  ok
  1  findings: the check ran and found something (a lint hit, growth past a baseline, errored runs)
  2  usage: bad flags or arguments, a refused path, a missing required --model
  3  environment: a needed binary, file, directory or session log is missing or unreadable

Shared flags: --config-dir DIR, --now ISO, --json, --quiet (add_common).
Model-calling commands: --model ID (required, no default, no bare "haiku"), --deadline SECS,
--keep-api-key, --dry-run (add_model_args).
Windows: --last N (newest N sessions) and --since DAYS (add_window_args).
Old flag names stay as deprecated aliases: they still work and print one note on stderr
(deprecated).
Standard library only, Python 3.9+.
"""
import argparse
import datetime
import json
import os
import sys

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_USAGE = 2
EXIT_ENV = 3

BARE_ALIASES = ("haiku",)

_state = {"quiet": False}


class EnvError(Exception):
    """Something the command needs is missing from the machine (exit 3)."""


class UsageError(Exception):
    """The command was called wrongly (exit 2)."""


def quiet():
    return _state["quiet"]


def note(msg):
    """Informational line on stderr, dropped under --quiet."""
    if not _state["quiet"]:
        print(msg, file=sys.stderr)


def warn(msg):
    """Warning on stderr; always shown (even under --quiet)."""
    print(msg, file=sys.stderr)


class _Quiet(argparse.Action):
    def __init__(self, option_strings, dest, **kw):
        kw.setdefault("nargs", 0)
        kw.setdefault("default", False)
        super().__init__(option_strings, dest, **kw)

    def __call__(self, parser, ns, values, option_string=None):
        _state["quiet"] = True
        setattr(ns, self.dest, True)


class _ConfigDir(argparse.Action):
    """Store the dir and export it in env_var, so library code that reads the env sees it."""

    def __init__(self, option_strings, dest, env_var=None, **kw):
        self.env_var = env_var
        super().__init__(option_strings, dest, **kw)

    def __call__(self, parser, ns, values, option_string=None):
        path = os.path.expanduser(values)
        setattr(ns, self.dest, path)
        if self.env_var:
            os.environ[self.env_var] = path


def parse_now(value):
    """argparse type for --now: an ISO timestamp (date or date-time, 'Z' allowed)."""
    v = (value or "").strip()
    try:
        dt = datetime.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        raise argparse.ArgumentTypeError("--now wants an ISO timestamp, got %r" % value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


def add_common(ap, json_flag=True, now=True, config_dir=True, config_env="CLAUDE_CONFIG_DIR",
               config_help=None):
    """Add the shared flags. Skip one by passing False (e.g. json_flag=False on a writer)."""
    if config_dir:
        ap.add_argument("--config-dir", metavar="DIR", action=_ConfigDir, env_var=config_env,
                        help=config_help or "client config dir (default: $%s, else its usual home)"
                        % config_env)
    if now:
        ap.add_argument("--now", metavar="ISO", type=parse_now,
                        help="treat this ISO timestamp as now (reproducible runs)")
    if json_flag:
        ap.add_argument("--json", action="store_true", help="print JSON instead of text")
    ap.add_argument("--quiet", action=_Quiet, help="drop informational notes on stderr")
    return ap


def model_arg(value):
    """argparse type for --model: required, explicit id, no bare "haiku" alias."""
    v = (value or "").strip()
    if not v:
        raise argparse.ArgumentTypeError("--model must not be empty; name an explicit model id")
    if v.lower() in BARE_ALIASES:
        raise argparse.ArgumentTypeError(
            'the bare alias "%s" is not accepted; pass an explicit model id instead' % v)
    return v


def positive_float(value):
    try:
        v = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("want a number of seconds, got %r" % value)
    if not v > 0:
        raise argparse.ArgumentTypeError("want a positive number of seconds, got %r" % value)
    return v


def add_model_args(ap, deadline=180.0, keep_api_key=True, dry_run=True):
    """--model (required), --deadline, --keep-api-key, --dry-run for commands that call a model."""
    ap.add_argument("--model", required=True, type=model_arg, metavar="ID",
                    help="required: explicit model id (no default; the bare alias haiku is refused)")
    ap.add_argument("--deadline", type=positive_float, default=deadline, metavar="SECS",
                    help="hard wall-clock limit per model call (default %s)" % deadline)
    if keep_api_key:
        ap.add_argument("--keep-api-key", action="store_true",
                        help="keep ANTHROPIC_API_KEY in the child env (default: strip it, so a "
                             "subscription login is used rather than API billing)")
    if dry_run:
        ap.add_argument("--dry-run", action="store_true",
                        help="print the planned model calls and exit 0 without calling a model")
    return ap


class _Deprecated(argparse.Action):
    """An old flag name: stores into the new flag's dest and prints one stderr note."""

    def __init__(self, option_strings, dest, canonical=None, store_const=None, **kw):
        self.canonical = canonical
        self.store_const = store_const
        if store_const is not None:
            kw["nargs"] = 0
        super().__init__(option_strings, dest, **kw)

    def __call__(self, parser, ns, values, option_string=None):
        # Queued, not printed: a --quiet later on the line must still drop it.
        _state.setdefault("pending", []).append(
            "note: %s is deprecated; use %s" % (option_string, self.canonical))
        setattr(ns, self.dest, self.store_const if self.store_const is not None else values)


def _flush_after_parse(ap):
    """Print queued deprecation notes once parsing is done (so --quiet anywhere wins)."""
    if getattr(ap, "_cdiet_flush", False):
        return
    inner = ap.parse_known_args

    def parse_known_args(*a, **kw):
        try:
            return inner(*a, **kw)
        finally:
            for msg in _state.pop("pending", []):
                note(msg)

    ap.parse_known_args = parse_known_args
    ap._cdiet_flush = True


def deprecated(ap, old, canonical, dest, flag=False, **kw):
    """Register old (e.g. "--window-days") as a hidden alias of canonical (e.g. "--since").

    flag=True for store_true flags. Other keywords (type, nargs, metavar) match the canonical's."""
    olds = [old] if isinstance(old, str) else list(old)
    _flush_after_parse(ap)
    ap.add_argument(*olds, dest=dest, action=_Deprecated, canonical=canonical,
                    store_const=True if flag else None, help=argparse.SUPPRESS,
                    default=argparse.SUPPRESS, **kw)


def add_window_args(ap, last=None, since=None, last_help=None, since_help=None,
                    legacy_since=(), since_type=float):
    """--last N and/or --since DAYS. legacy_since: old names for --since (e.g. --days, --window-days)."""
    if last is not False:
        ap.add_argument("--last", type=int, default=last, metavar="N",
                        help=last_help or "newest N sessions (default %s)" % last)
    if since is not False:
        ap.add_argument("--since", type=since_type, default=since, metavar="DAYS",
                        help=since_help or "only the last DAYS days (default %s)" % since)
        for old in legacy_since:
            deprecated(ap, old, "--since", "since", type=since_type, metavar="DAYS")
    return ap


def add_entrypoint_args(ap, legacy=("--include-headless",)):
    """One name for 'also count claude -p / SDK sessions': --all-entrypoints."""
    ap.add_argument("--all-entrypoints", action="store_true",
                    help="also count `claude -p` / SDK runs (default: interactive sessions only)")
    for old in legacy:
        deprecated(ap, old, "--all-entrypoints", "all_entrypoints", flag=True)
    return ap


def print_json(obj):
    print(json.dumps(obj, indent=1, sort_keys=False, default=str))


def run(main, argv=None):
    """Call main(argv) and turn EnvError/UsageError into exit 3/2; return the exit code."""
    try:
        rc = main(argv)
    except EnvError as e:
        print(str(e), file=sys.stderr)
        return EXIT_ENV
    except UsageError as e:
        print(str(e), file=sys.stderr)
        return EXIT_USAGE
    except BrokenPipeError:
        return EXIT_OK
    return EXIT_OK if rc is None else rc
