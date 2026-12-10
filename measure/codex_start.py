#!/usr/bin/env python3
"""What Codex CLI loads before your first prompt, read from its rollouts (read-only).

first request = the first token_count event's last_token_usage.input_tokens (exact; Codex counts
                cached tokens inside input_tokens, so nothing is added). info:null events are skipped.
start         = first request minus the first user prompt (~chars/4).
Sources       ~ chars/4 of every item the rollout records before the first model response:
                tool_schemas (additional_tools; not logged by older CLIs), base_instructions (counted once,
                from session_meta, even when also logged as a developer message), developer_instructions,
                skills (one row per catalog line plus header overhead), agents_md, permissions, mcp (the
                deferred <tools> namespace list; MCP schemas load on use), environment, and any other
                tagged block under its own <tag> name.
unattributed  = start minus the estimates. It can be negative: tokenizer density differs from chars/4,
                and anything the rollout does not record (older CLIs: tool schemas) lands here.
world_state records are a snapshot of the same content and are never counted. Items after the first
model response (its reply, tool output) were not in the first request and are not counted either.
fresh         = the first count's total equals its last usage; a resumed or forked rollout is not fresh.
Differences   : per source, between clients (tui / exec / ide / subagent) within one model and CLI
                version, and between models within one client and CLI version, when medians differ by
                at least --min-delta tokens. Config-dependent sources (developer_instructions, agents_md,
                permissions, environment) can differ for reasons other than the client; check them.
AGENTS chain  : CODEX_HOME/AGENTS.override.md or AGENTS.md, then from the project root (nearest .git)
                down to the session cwd, AGENTS.override.md or AGENTS.md per directory, each marked
                by whether its text appears in the rollout. Files on disk may have changed since.
Usage: codex_start.py [ROLLOUT.jsonl ...] [--codex-home DIR] [--last N] [--client C] [--model M]
                      [--include-subagents] [--skills N] [--min-delta N] [--cwd DIR] [--json]
Default: the newest 5 non-subagent rollouts under $CODEX_HOME (else ~/.codex)/sessions.
Explicit files are shown as-is, with no filter."""
import argparse
import glob
import json
import os
import re
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
from tokens import est_tokens  # noqa: E402

TAG_EXACT = re.compile(r"^<([A-Za-z_]\w*(?: [A-Za-z_]\w*)?)>")
TAG_OPEN = re.compile(r"^<([A-Za-z_]\w*)[\s/>]")
TAG_SOURCE = {"skills_instructions": "skills", "permissions instructions": "permissions",
              "tools": "mcp", "environment_context": "environment"}
AGENTS_PREFIX = "# AGENTS.md instructions"
# response_item types that belong to the model's reply: the first request ends before them
RESPONSE_TYPES = {"reasoning", "function_call", "function_call_output", "custom_tool_call",
                  "custom_tool_call_output", "local_shell_call", "web_search_call", "tool_search_call"}
COLUMNS = ["tool_schemas", "base_instructions", "developer_instructions", "skills", "agents_md",
           "permissions", "mcp", "environment"]
SHORT = {"tool_schemas": "tools", "base_instructions": "base", "developer_instructions": "dev",
         "skills": "skills", "agents_md": "AGENTS", "permissions": "perms", "mcp": "mcp",
         "environment": "env"}
CONFIG_DEPENDENT = {"developer_instructions", "agents_md", "permissions", "environment"}
SKILL_LINE = re.compile(r"^- (\S+?): ")  # plugin skills read "- plug:name: ..."
EXEC_TOOL = re.compile(r"^### `([^`]+)`")


def _tok(n):
    """chars -> tokens, the same rounding as tokens.est_tokens."""
    return (n + 3) // 4


def codex_home():
    return os.path.expanduser(os.environ.get("CODEX_HOME") or "~/.codex")


def client_of(meta):
    src, orig = meta.get("source"), str(meta.get("originator") or "")
    if isinstance(src, dict):
        return "subagent" if "subagent" in src else next(iter(src), "other")
    if src == "vscode" or "vscode" in orig:
        return "ide"
    if src == "exec" or orig == "codex_exec":
        return "exec"
    if src == "cli" or orig == "codex-tui":
        return "tui"
    return orig or str(src or "other")


def classify(role, text):
    t = text.lstrip()
    m = TAG_EXACT.match(t) or TAG_OPEN.match(t)
    if m:
        tag = m.group(1)
        return TAG_SOURCE.get(tag, "<%s>" % tag)
    if t.startswith(AGENTS_PREFIX):
        return "agents_md"
    return "developer_instructions" if role == "developer" else "prompt"


def skill_costs(text):
    """[{name, tokens}] for each catalog line, and the header/roots overhead in tokens."""
    lines = text.split("\n")
    marker = next((i for i, l in enumerate(lines) if l.strip().lower() == "### available skills"), None)
    out = []
    for i, line in enumerate(lines):
        if marker is not None and i <= marker:
            continue
        m = SKILL_LINE.match(line)
        if m and (marker is not None or "(file:" in line):
            out.append({"name": m.group(1), "tokens": est_tokens(line)})
    return out, est_tokens(text) - sum(s["tokens"] for s in out)


def mcp_namespaces(text):
    out = []
    for line in text.split("\n"):
        m = re.match(r"^- (\S+?)(?::\s|$)", line)
        if m:
            out.append({"name": m.group(1), "tokens": est_tokens(line)})
    return out


def split_exec(desc):
    """Code-mode exec description -> {section: chars}, one section per '### `tool`' heading."""
    out, cur, buf = {}, "exec (preamble)", []
    for line in desc.split("\n"):
        m = EXEC_TOOL.match(line)
        if m:
            out[cur] = out.get(cur, 0) + len("\n".join(buf))
            cur, buf = "exec:" + m.group(1), []
        buf.append(line)
    out[cur] = out.get(cur, 0) + len("\n".join(buf))
    return out


def tool_detail(namespaces):
    chars = {}
    for ns in namespaces:
        tools = ns.get("tools") if isinstance(ns.get("tools"), list) else [ns]
        prefix = ns.get("name", "") if ns.get("type") == "namespace" else ""
        for tool in tools:
            if not isinstance(tool, dict):
                continue
            name = tool.get("name", "?")
            desc = tool.get("description") or ""
            if name == "exec" and "### `" in desc:
                for k, v in split_exec(desc).items():
                    chars[k] = chars.get(k, 0) + v
                chars["exec (schema)"] = len(json.dumps(tool)) - len(desc)
            else:
                key = "%s.%s" % (prefix, name) if prefix else name
                chars[key] = chars.get(key, 0) + len(json.dumps(tool))
    return dict(sorted(((k, _tok(v) if v > 0 else 0) for k, v in chars.items()), key=lambda kv: -kv[1]))


def parse_rollout(path):
    """One rollout -> dict, or None when it has no usable token_count."""
    meta, model, cwd = {}, None, None
    chars = {}
    base_text, prompt_chars = "", 0
    skills, overhead, mcp, detail = [], 0, [], {}
    agents_text, tools_logged, collecting = "", False, True
    first = fresh = None

    def add(k, n):
        chars[k] = chars.get(k, 0) + n

    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return None
    with fh:
        for line in fh:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            typ, pl = ev.get("type"), ev.get("payload")
            pl = pl if isinstance(pl, dict) else {}
            pt = pl.get("type")
            if typ == "session_meta" and not meta:
                meta = pl
                bi = pl.get("base_instructions")
                base_text = bi.get("text", "") if isinstance(bi, dict) else (bi if isinstance(bi, str) else "")
                cwd = pl.get("cwd")
                continue
            if typ == "turn_context" and model is None:
                model, cwd = pl.get("model"), pl.get("cwd") or cwd
                continue
            if typ == "event_msg" and pt == "token_count":
                info = pl.get("info")
                if not info:
                    continue
                last, total = info.get("last_token_usage") or {}, info.get("total_token_usage") or {}
                first = last.get("input_tokens")
                fresh = total.get("input_tokens") == first
                break
            if typ != "response_item" or not collecting:
                continue
            if pt == "additional_tools":
                tools_logged = True
                for ns in pl.get("tools") or []:
                    add("tool_schemas", len(json.dumps(ns)))
                detail = tool_detail(pl.get("tools") or [])
            elif pt == "message":
                role = pl.get("role")
                if role not in ("developer", "user", "system"):
                    collecting = False  # the model's reply: the first request ended before it
                    continue
                for c in pl.get("content") or []:
                    text = c.get("text") if isinstance(c, dict) else None
                    if not text:
                        continue
                    if role != "user" and base_text and text == base_text:
                        continue  # base instructions, counted once from session_meta
                    src = classify("developer" if role != "user" else "user", text)
                    if src == "prompt":
                        prompt_chars += len(text)
                        continue
                    add(src, len(text))
                    if src == "skills":
                        s, o = skill_costs(text)
                        skills, overhead = skills + s, overhead + o
                    elif src == "mcp":
                        mcp += mcp_namespaces(text)
                    elif src == "agents_md":
                        agents_text += text
            elif pt in RESPONSE_TYPES:
                collecting = False
    if first is None:
        return None
    if base_text:
        add("base_instructions", len(base_text))
    sources = {k: _tok(v) for k, v in chars.items()}
    estimated = sum(sources.values())
    prompt_tokens = _tok(prompt_chars) if prompt_chars else 0
    start = first - prompt_tokens
    return {
        "file": path, "when": meta.get("timestamp"), "client": client_of(meta),
        "originator": meta.get("originator"), "source": meta.get("source"),
        "cli_version": meta.get("cli_version"), "model": model, "cwd": cwd,
        "first_request": first, "prompt_tokens": prompt_tokens, "start": start, "fresh": bool(fresh),
        "tools_logged": tools_logged,
        "sources": dict(sorted(sources.items(), key=lambda kv: -kv[1])),
        "estimated": estimated, "unattributed": start - estimated,
        "tools_detail": detail, "skills": sorted(skills, key=lambda s: -s["tokens"]),
        "skills_overhead": overhead, "mcp_namespaces": mcp, "_agents_text": agents_text,
    }


def _medians(rows):
    keys = set()
    for r in rows:
        keys.update(r["sources"])
    return {k: int(round(statistics.median(r["sources"].get(k, 0) for r in rows))) for k in keys}


def _compare(rows, kind, group_key, label_key, min_delta):
    groups = {}
    for r in rows:
        groups.setdefault(group_key(r), {}).setdefault(label_key(r), []).append(r)
    out = []
    for g, by_label in sorted(groups.items(), key=lambda kv: str(kv[0])):
        if len(by_label) < 2:
            continue
        med = {lab: _medians(rs) for lab, rs in by_label.items()}
        sources = set()
        for m in med.values():
            sources.update(m)
        for src in sorted(sources):
            vals = {lab: med[lab].get(src, 0) for lab in by_label}
            if max(vals.values()) - min(vals.values()) >= min_delta:
                out.append({"kind": kind, "group": "%s / %s" % g, "source": src, "values": vals,
                            "sessions": {lab: len(rs) for lab, rs in by_label.items()},
                            "config_dependent": src in CONFIG_DEPENDENT})
    return out


def differences(rows, min_delta=200):
    """Per-source differences between clients (same model and CLI version) and between models
    (same client and CLI version)."""
    rows = [r for r in rows if r]
    return (_compare(rows, "client", lambda r: (r["model"], r["cli_version"]), lambda r: r["client"], min_delta)
            + _compare(rows, "model", lambda r: (r["client"], r["cli_version"]), lambda r: r["model"], min_delta))


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def _pick(d):
    for name in ("AGENTS.override.md", "AGENTS.md"):
        p = os.path.join(d, name)
        text = _read(p) if os.path.isfile(p) else None
        if text and text.strip():
            return p, text
    return None, None


def agents_chain(home, cwd):
    """AGENTS files Codex would load for cwd: CODEX_HOME first, then project root down to cwd."""
    chain = []
    p, text = _pick(home)
    if p:
        chain.append({"path": p, "tokens": est_tokens(text), "_text": text})
    cwd = os.path.realpath(os.path.expanduser(cwd))
    root, d = cwd, cwd
    while True:
        if os.path.exists(os.path.join(d, ".git")):
            root = d
            break
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    dirs, d = [], cwd
    while True:
        dirs.append(d)
        if d == root or os.path.dirname(d) == d:
            break
        d = os.path.dirname(d)
    for d in reversed(dirs):
        p, text = _pick(d)
        if p:
            chain.append({"path": p, "tokens": est_tokens(text), "_text": text})
    return chain


def match_chain(chain, blob):
    return [dict(c, in_rollout=bool(c.get("_text", "").strip()) and c["_text"].strip() in blob) for c in chain]


def discover(home):
    files = glob.glob(os.path.join(home, "sessions", "**", "rollout-*.jsonl"), recursive=True)
    return sorted(files, key=os.path.basename, reverse=True)


def public(r):
    return {k: v for k, v in r.items() if not k.startswith("_")}


def fmt(n):
    return "%.1fk" % (n / 1000.0)


def render(rows, diffs, chain, top_skills, cwd=None):
    L = ["| When | Client | Model | CLI | First req | Start | " + " | ".join(SHORT[c] for c in COLUMNS)
         + " | other | unattr |", "|---" * (len(COLUMNS) + 8) + "|"]
    for r in rows:
        other = sum(v for k, v in r["sources"].items() if k not in COLUMNS)
        cells = [fmt(r["sources"][c]) if c in r["sources"] else ("n/l" if c == "tool_schemas" else "0")
                 for c in COLUMNS]
        L.append("| %s | %s | %s | %s | %s%s | %s | %s | %s | %s |" % (
            (r["when"] or "")[:16].replace("T", " "), r["client"], r["model"], r["cli_version"],
            format(r["first_request"], ","), "" if r["fresh"] else "*", format(r["start"], ","),
            " | ".join(cells), fmt(other), format(r["unattributed"], ",")))
    L.append("First req is exact (* = not a fresh start). Sources are ~chars/4; n/l = tool schemas not logged "
             "by this CLI (they sit in unattr).")
    r = rows[0]
    L += ["", "Newest session: %s" % r["file"],
          "  %-28s %8s %8s %7s" % ("source", "~chars/4", "scaled", "share")]
    scale = float(r["start"]) / r["estimated"] if r["estimated"] else 0.0
    for k, v in r["sources"].items():
        L.append("  %-28s %8s %8s %6.1f%%" % (k, format(v, ","), format(int(round(v * scale)), ","),
                                             100.0 * v / r["estimated"] if r["estimated"] else 0))
    L.append("  %-28s %8s   (start minus the ~chars/4 sum; scaled = each source x %.3f so they add up to the start)"
             % ("unattributed", format(r["unattributed"], ","), scale))
    L.append("  %-28s %8s   (first prompt, not part of the start)" % ("prompt", format(r["prompt_tokens"], ",")))
    if r["tools_detail"]:
        L += ["", "Tool schemas, biggest first:"]
        L += ["  %6s  %s" % (format(v, ","), k) for k, v in list(r["tools_detail"].items())[:15]]
    if r["skills"]:
        L += ["", "Skills catalog: %d skills, %s tokens, header/roots overhead %s. Biggest %d:" % (
            len(r["skills"]), format(r["sources"].get("skills", 0), ","), format(r["skills_overhead"], ","),
            min(top_skills, len(r["skills"])))]
        L += ["  %6d  %s" % (s["tokens"], s["name"]) for s in r["skills"][:top_skills]]
    if r["mcp_namespaces"]:
        L += ["", "MCP (deferred namespace list; schemas load on use):"]
        L += ["  %6d  %s" % (m["tokens"], m["name"]) for m in r["mcp_namespaces"]]
    if chain is None:
        L += ["", "AGENTS chain: skipped, the session cwd %s no longer exists (pass --cwd DIR)." % r["cwd"]]
    else:
        L += ["", "AGENTS chain on disk for %s (rollout blob %s tokens):" % (cwd or r["cwd"], format(r["sources"].get("agents_md", 0), ","))]
        if not chain:
            L.append("  none found")
        for c in chain:
            L.append("  %6d  %s%s" % (c["tokens"], c["path"], "" if c["in_rollout"] else "  NOT IN ROLLOUT (changed since, or not loaded)"))
    L += ["", "Differences (median tokens, >= threshold):"]
    if not diffs:
        L.append("  none (compare more sessions with --last N, or none differ)")
    for d in diffs:
        vals = ", ".join("%s %s (n=%d)" % (k, format(v, ","), d["sessions"][k]) for k, v in sorted(d["values"].items()))
        L.append("  %s [%s] %s: %s%s" % (d["kind"], d["group"], d["source"], vals,
                                        "  (config-dependent)" if d["config_dependent"] else ""))
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="*", help="rollout files (default: discover under CODEX_HOME)")
    ap.add_argument("--codex-home", help="default $CODEX_HOME, else ~/.codex")
    ap.add_argument("--last", type=int, default=5)
    ap.add_argument("--client", help="tui, exec, ide or subagent")
    ap.add_argument("--model")
    ap.add_argument("--include-subagents", action="store_true")
    ap.add_argument("--skills", type=int, default=10, help="biggest N skills to list")
    ap.add_argument("--min-delta", type=int, default=200, help="smallest median difference to flag")
    ap.add_argument("--cwd", help="cwd for the on-disk AGENTS chain (default: the newest session's)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    home = os.path.expanduser(a.codex_home) if a.codex_home else codex_home()
    rows = []
    if a.files:
        rows = [r for r in (parse_rollout(f) for f in a.files) if r]
    else:
        for f in discover(home):
            r = parse_rollout(f)
            if not r or (r["client"] == "subagent" and not a.include_subagents and a.client != "subagent"):
                continue
            if (a.client and r["client"] != a.client) or (a.model and r["model"] != a.model):
                continue
            rows.append(r)
            if len(rows) >= a.last:
                break
    if not rows:
        print("no rollouts with a token_count found (%s)" % (", ".join(a.files) if a.files else os.path.join(home, "sessions")),
              file=sys.stderr)
        return 2
    diffs = differences(rows, a.min_delta)
    cwd = a.cwd or rows[0]["cwd"]
    chain = match_chain(agents_chain(home, cwd), rows[0]["_agents_text"]) if cwd and os.path.isdir(cwd) else None
    if a.json:
        print(json.dumps({"codex_home": home, "sessions": [public(r) for r in rows], "differences": diffs,
                          "agents_chain": [public(c) for c in chain] if chain is not None else None}, indent=1))
        return 0
    print(render(rows, diffs, chain, a.skills, cwd))
    return 0


if __name__ == "__main__":
    sys.exit(main())
