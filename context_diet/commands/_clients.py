"""Where each client keeps its settings files, honoring the env. Read-only helpers.

Each file entry is (absolute path, relative path inside the backup, optional).
Kiro's layout beyond steering/*.md and agents/*.json is UNVERIFIED (measure/kiro_footprint.py
reads only those); settings/*.json is a best guess.
"""
import glob
import os

CLIENTS = ("claude", "codex", "kiro", "opencode")


def _home():
    return os.path.expanduser("~")


def config_roots(env=None):
    """client -> config dir (not checked for existence)."""
    env = os.environ if env is None else env
    home = os.path.expanduser("~")
    xdg = env.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    return {
        "claude": env.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude"),
        "codex": env.get("CODEX_HOME") or os.path.join(home, ".codex"),
        "kiro": os.path.join(home, ".kiro"),
        "opencode": os.path.join(xdg, "opencode"),
    }


def extra_protected(env=None):
    """Directories apply/backup also never write into (client data, not config)."""
    env = os.environ if env is None else env
    data = env.get("XDG_DATA_HOME") or os.path.join(_home(), ".local", "share")
    return [os.path.join(data, "opencode")]


def all_roots(env=None):
    return list(config_roots(env).values()) + extra_protected(env)


def settings_files(client, env=None):
    """Existing and candidate settings files for a client: list of (abs, rel, optional).
    Only files that exist are listed for glob patterns; fixed names are listed regardless
    (callers check existence)."""
    root = config_roots(env)[client]
    out = []

    def fixed(name, optional=False):
        out.append((os.path.join(root, name), name, optional))

    def globbed(pattern):
        for p in sorted(glob.glob(os.path.join(root, pattern))):
            out.append((p, os.path.relpath(p, root), False))

    if client == "claude":
        for n in ("settings.json", "settings.local.json", "CLAUDE.md"):
            fixed(n)
        out.append((os.path.join(_home(), ".claude.json"), ".claude.json", True))
    elif client == "codex":
        for n in ("config.toml", "AGENTS.md", "AGENTS.override.md"):
            fixed(n)
    elif client == "kiro":
        fixed(os.path.join("settings", "cli.json"))
        for pat in ("settings/*.json", "steering/*.md", "agents/*.json"):
            globbed(pat)
    elif client == "opencode":
        for n in ("opencode.json", "opencode.jsonc", "AGENTS.md"):
            fixed(n)
    else:
        raise KeyError(client)
    seen, uniq = set(), []
    for e in out:
        if e[0] not in seen:
            seen.add(e[0])
            uniq.append(e)
    return uniq


def existing_files(client, env=None):
    return [e for e in settings_files(client, env) if os.path.isfile(e[0])]


def live_settings_paths(env=None):
    """Realpaths of every known live settings file, existing or not."""
    paths = set()
    for c in CLIENTS:
        for p, _, _ in settings_files(c, env):
            paths.add(os.path.realpath(p))
    return paths


def is_inside(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def inside_any_root(path, env=None):
    """The config dir that contains path (after symlinks), else None."""
    for r in all_roots(env):
        if is_inside(path, r):
            return r
    return None
