"""Tests for measure/codex_start.py on synthetic Codex rollouts (no real session data)."""
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))
spec = importlib.util.spec_from_file_location("codex_start", os.path.join(ROOT, "measure", "codex_start.py"))
cs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cs)
from tokens import est_tokens  # noqa: E402

BASE = "B" * 4000            # 1000 tokens
ROLE = "# Role: tester\n" + "r" * 385   # 400 chars -> 100 tokens
PERMS = "<permissions instructions>\n" + "p" * 373 + "</permissions instructions>"
DEFERRED = ("<tools>\nDeferred tool namespaces:\n- mcp__alpha: Alpha server does things.\n"
            "- mcp__beta\n</tools>")
MULTI = "<multi_agent_role>" + "m" * 182 + "</multi_agent_role>"
INTERNAL = "<codex_internal_context>" + "i" * 776 + "</codex_internal_context>"
AGENTS = "# AGENTS.md instructions\n\n<INSTRUCTIONS>\nGLOBAL RULES " + "g" * 400 + "\n\nPROJECT RULES " + "h" * 200 + "\n</INSTRUCTIONS>"
ENV = "<environment_context>\n  <cwd>/work/proj</cwd>\n</environment_context>"


def skills_block(desc_len=80):
    lines = ["<skills_instructions>", "## Skills", "A skill is a set of local instructions.",
             "### Skill roots", "- `r0` = `/home/u/.codex/skills`", "### Available skills"]
    for name in ("alpha-skill", "beta-skill", "gamma", "plug:plug-skill"):
        lines.append("- %s: %s (file: r0/%s/SKILL.md)" % (name, "d" * desc_len, name))
    lines.append("</skills_instructions>")
    return "\n".join(lines)


def tools_payload():
    exec_desc = ("Run JavaScript code\n- preamble line\n"
                 "### `exec_command`\n" + "e" * 400 + "\n"
                 "### `apply_patch`\n" + "a" * 200 + "\n"
                 "## web\n### `web__run`\n" + "w" * 300 + "\n## Citations\nmore web text\n")
    return [
        {"type": "namespace", "name": "functions", "description": "", "tools": [
            {"type": "custom", "name": "exec", "description": exec_desc, "format": {"type": "grammar"}},
            {"type": "function", "name": "wait", "description": "w" * 100, "parameters": {}}]},
        {"type": "namespace", "name": "collaboration", "description": "spawn", "tools": [
            {"type": "function", "name": "spawn_agent", "description": "s" * 600, "parameters": {}}]},
    ]


def msg(role, *texts):
    kind = "output_text" if role == "assistant" else "input_text"
    return {"type": "response_item", "payload": {"type": "message", "role": role,
                                                 "content": [{"type": kind, "text": t} for t in texts]}}


def usage(n, cached=0):
    return {"input_tokens": n, "cached_input_tokens": cached, "output_tokens": 5, "total_tokens": n + 5}


def token_count(n, total=None, cached=0):
    last = usage(n, cached)
    return {"type": "event_msg", "payload": {"type": "token_count", "info": {
        "total_token_usage": total or last, "last_token_usage": last, "model_context_window": 400000}}}


def rollout(path, originator="codex-tui", source="cli", model="model-a", version="0.174.0",
            log_tools=True, base_as_message=True, dev_extra=(ROLE,), skills=None, first=9000,
            prompt="Reply with OK.", tool_output_before_count=True, null_first=False, total=None,
            internal=False, cwd="/work/proj", agents=AGENTS, timestamp="2026-12-07T17:28:35.000Z",
            reply="assistant", fork=False, prompt_extra=(), provider="openai", tool_desc=None):
    meta = {"id": "00000000-0000-0000-0000-000000000000", "timestamp": timestamp, "cwd": cwd,
            "originator": originator, "cli_version": version, "source": source, "model_provider": provider,
            "base_instructions": {"text": BASE, "provenance": {"type": "model", "model": model}}}
    if fork:
        meta["forked_from_id"] = "11111111-1111-1111-1111-111111111111"
    ev = [{"type": "session_meta", "payload": meta}]
    if fork:  # a forked subagent: the parent's history is copied in first, parent reply included
        ev += [{"type": "session_meta", "payload": dict(meta, id="parent")},
               msg("user", "parent prompt " + "q" * 400), msg("assistant", "parent reply")]
    ev.append({"type": "event_msg", "payload": {"type": "task_started"}})
    if log_tools:
        tools = tools_payload()
        if tool_desc is not None:
            tools[1]["tools"][0]["description"] = tool_desc
        ev.append({"type": "response_item", "payload": {"type": "additional_tools", "role": "developer",
                                                        "tools": tools}})
    if base_as_message:
        ev.append(msg("developer", BASE))
    dev = list(dev_extra) + [skills if skills is not None else skills_block(), PERMS, DEFERRED]
    ev.append(msg("developer", *dev))
    ev.append(msg("developer", MULTI))
    if internal:
        ev.append(msg("developer", INTERNAL))
    ev.append(msg("user", *( [agents] if agents else [] ), ENV))
    ev.append({"type": "world_state", "payload": {"full": True, "state": {
        "agents_md": {"text": "X" * 50000}, "skills": {"includeInstructions": True}}}})
    ev.append({"type": "turn_context", "payload": {"model": model, "cwd": cwd, "approval_policy": "never"}})
    ev.append(msg("user", *(list(prompt_extra) + [prompt])))
    if null_first:
        ev.append({"type": "event_msg", "payload": {"type": "token_count", "info": None}})
    if reply == "reasoning":
        ev.append({"type": "response_item", "payload": {"type": "reasoning", "summary": []}})
        ev.append(msg("developer", "<late_block>" + "L" * 4000 + "</late_block>"))
    elif reply == "function_call":
        ev.append({"type": "response_item", "payload": {"type": "function_call", "name": "x", "arguments": "{}"}})
        ev.append(msg("developer", "<late_block>" + "L" * 4000 + "</late_block>"))
    ev.append(msg("assistant", "OK"))
    ev.append({"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec", "input": "x"}})
    if tool_output_before_count:
        ev.append({"type": "response_item", "payload": {"type": "custom_tool_call_output", "output": "Z" * 40000}})
        ev.append(msg("developer", "<late_block>" + "L" * 4000 + "</late_block>"))
    ev.append(token_count(first, total))
    ev.append(token_count(first + 5000, usage(first * 2 + 5000)))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for e in ev:
            fh.write(json.dumps(e) + "\n")
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "codex")
        self.n = 0

    def make(self, **kw):
        self.n += 1
        day = kw.pop("day", "07")
        p = os.path.join(self.home, "sessions", "2026", "12", day, "rollout-2026-12-%sT00-00-%02d-x.jsonl" % (day, self.n))
        return rollout(p, **kw)


class ParseTests(Base):
    def test_exact_start_is_input_tokens_not_a_cache_sum(self):
        r = cs.parse_rollout(self.make(first=9000))
        self.assertEqual(r["first_request"], 9000)
        r2 = cs.parse_rollout(self.make(first=9000, total=None))
        self.assertEqual(r2["first_request"], 9000)
        # cached tokens are already inside input_tokens
        p = self.make()
        with open(p) as fh:
            lines = fh.read().splitlines()
        out = []
        for l in lines:
            e = json.loads(l)
            if e["type"] == "event_msg" and e["payload"].get("type") == "token_count":
                e["payload"]["info"]["last_token_usage"]["cached_input_tokens"] = 8000
                e["payload"]["info"]["total_token_usage"]["cached_input_tokens"] = 8000
            out.append(json.dumps(e))
        with open(p, "w") as fh:
            fh.write("\n".join(out) + "\n")
        self.assertEqual(cs.parse_rollout(p)["first_request"], 9000)

    def test_prompt_is_split_off_the_start(self):
        r = cs.parse_rollout(self.make(first=9000, prompt="P" * 400))
        self.assertEqual(r["prompt_tokens"], 100)
        self.assertEqual(r["start"], 8900)

    def test_sources_split(self):
        r = cs.parse_rollout(self.make())
        s = r["sources"]
        self.assertEqual(s["base_instructions"], 1000)
        self.assertEqual(s["developer_instructions"], est_tokens(ROLE))
        self.assertEqual(s["skills"], est_tokens(skills_block()))
        self.assertEqual(s["permissions"], est_tokens(PERMS))
        self.assertEqual(s["mcp"], est_tokens(DEFERRED))
        self.assertEqual(s["agents_md"], est_tokens(AGENTS))
        self.assertEqual(s["environment"], est_tokens(ENV))
        self.assertEqual(s["<multi_agent_role>"], est_tokens(MULTI))
        self.assertEqual(s["tool_schemas"], (sum(len(json.dumps(ns)) for ns in tools_payload()) + 3) // 4)
        self.assertTrue(r["tools_logged"])

    def test_base_instructions_counted_once(self):
        r = cs.parse_rollout(self.make(base_as_message=True))
        r2 = cs.parse_rollout(self.make(base_as_message=False))
        self.assertEqual(r["sources"]["base_instructions"], 1000)
        self.assertEqual(r2["sources"]["base_instructions"], 1000)
        self.assertEqual(r["estimated"], r2["estimated"])

    def test_world_state_and_post_response_items_are_not_counted(self):
        r = cs.parse_rollout(self.make(tool_output_before_count=True))
        r2 = cs.parse_rollout(self.make(tool_output_before_count=False))
        self.assertEqual(r["estimated"], r2["estimated"])
        self.assertNotIn("<late_block>", r["sources"])
        self.assertLess(r["estimated"], 12000)  # world_state alone would add 12.5k

    def test_unattributed_is_exact_minus_estimates_and_can_be_negative(self):
        r = cs.parse_rollout(self.make(first=9000))
        self.assertEqual(r["unattributed"], r["start"] - r["estimated"])
        low = cs.parse_rollout(self.make(first=1900))   # chars/4 runs high
        self.assertLess(low["unattributed"], 0)

    def test_null_info_skipped_and_fresh_flag(self):
        r = cs.parse_rollout(self.make(null_first=True, first=9000))
        self.assertEqual(r["first_request"], 9000)
        self.assertTrue(r["fresh"])
        resumed = cs.parse_rollout(self.make(first=9000, total=usage(50000)))
        self.assertFalse(resumed["fresh"])

    def test_old_layout_without_tool_schemas(self):
        r = cs.parse_rollout(self.make(log_tools=False, base_as_message=False, version="0.159.3"))
        self.assertFalse(r["tools_logged"])
        self.assertNotIn("tool_schemas", r["sources"])
        self.assertEqual(r["sources"]["base_instructions"], 1000)

    def test_unknown_tag_kept_by_name(self):
        r = cs.parse_rollout(self.make(internal=True))
        self.assertEqual(r["sources"]["<codex_internal_context>"], est_tokens(INTERNAL))

    def test_per_skill_cost_and_overhead(self):
        r = cs.parse_rollout(self.make(skills=skills_block(desc_len=80)))
        names = [x["name"] for x in r["skills"]]
        self.assertEqual(sorted(names), ["alpha-skill", "beta-skill", "gamma", "plug:plug-skill"])
        line = "- gamma: %s (file: r0/gamma/SKILL.md)" % ("d" * 80)
        self.assertEqual([x["tokens"] for x in r["skills"] if x["name"] == "gamma"][0], est_tokens(line))
        self.assertGreater(r["skills_overhead"], 0)
        self.assertLessEqual(sum(x["tokens"] for x in r["skills"]) + r["skills_overhead"],
                             r["sources"]["skills"] + 4)

    def test_overhead_is_only_header_and_roots(self):
        r = cs.parse_rollout(self.make())
        header = "\n".join(skills_block().split("\n")[:6] + ["</skills_instructions>"])
        self.assertLessEqual(r["skills_overhead"], est_tokens(header) + 2)

    def test_tool_detail_splits_exec_per_nested_tool(self):
        r = cs.parse_rollout(self.make())
        d = r["tools_detail"]
        self.assertIn("exec:exec_command", d)
        self.assertIn("exec:apply_patch", d)
        self.assertIn("exec:web__run", d)
        self.assertGreater(d["exec:exec_command"], 100)
        self.assertIn("collaboration.spawn_agent", d)
        self.assertIn("functions.wait", d)

    def test_mcp_namespaces(self):
        r = cs.parse_rollout(self.make())
        self.assertEqual([x["name"] for x in r["mcp_namespaces"]], ["mcp__alpha", "mcp__beta"])

    def test_client_labels(self):
        self.assertEqual(cs.client_of({"originator": "codex-tui", "source": "cli"}), "tui")
        self.assertEqual(cs.client_of({"originator": "codex_exec", "source": "exec"}), "exec")
        self.assertEqual(cs.client_of({"originator": "codex-tui", "source": "vscode"}), "ide")
        self.assertEqual(cs.client_of({"originator": "codex_exec", "source": {"subagent": {"thread_spawn": {}}}}), "subagent")

    def test_no_token_count_returns_none(self):
        p = os.path.join(self.tmp, "empty.jsonl")
        with open(p, "w") as fh:
            fh.write(json.dumps({"type": "session_meta", "payload": {"originator": "codex-tui"}}) + "\n")
        self.assertIsNone(cs.parse_rollout(p))


class CompareTests(Base):
    def test_client_difference_only_within_same_model_and_version(self):
        rows = [cs.parse_rollout(self.make(originator="codex-tui", source="cli", internal=True)),
                cs.parse_rollout(self.make(originator="codex_exec", source="exec", internal=False)),
                cs.parse_rollout(self.make(originator="codex_exec", source="exec", version="0.160.0", internal=True))]
        diffs = cs.differences(rows, min_delta=50)
        client = [d for d in diffs if d["kind"] == "client"]
        self.assertTrue(any(d["source"] == "<codex_internal_context>" and d["values"] == {"tui": est_tokens(INTERNAL), "exec": 0}
                            for d in client), client)
        for d in client:
            self.assertEqual(d["group"], "model-a / 0.174.0")

    def test_model_difference_flags_base_and_skills(self):
        rows = [cs.parse_rollout(self.make(model="model-a", skills=skills_block(240))),
                cs.parse_rollout(self.make(model="model-b", skills=skills_block(80)))]
        diffs = [d for d in cs.differences(rows, min_delta=50) if d["kind"] == "model"]
        self.assertTrue(any(d["source"] == "skills" for d in diffs), diffs)
        self.assertFalse(any(d["source"] == "agents_md" for d in diffs))

    def test_no_flags_below_threshold(self):
        rows = [cs.parse_rollout(self.make(model="model-a", skills=skills_block(80))),
                cs.parse_rollout(self.make(model="model-b", skills=skills_block(84)))]
        self.assertEqual([d for d in cs.differences(rows, min_delta=50) if d["source"] == "skills"], [])


class ChainTests(Base):
    def test_agents_chain_global_then_project_root_to_cwd(self):
        os.makedirs(self.home)
        with open(os.path.join(self.home, "AGENTS.md"), "w") as fh:
            fh.write("GLOBAL RULES " + "g" * 400)
        proj = os.path.join(self.tmp, "proj")
        sub = os.path.join(proj, "pkg")
        os.makedirs(os.path.join(proj, ".git"))
        os.makedirs(sub)
        with open(os.path.join(proj, "AGENTS.md"), "w") as fh:
            fh.write("PROJECT RULES " + "h" * 200)
        with open(os.path.join(sub, "AGENTS.override.md"), "w") as fh:
            fh.write("NOT IN BLOB")
        with open(os.path.join(sub, "AGENTS.md"), "w") as fh:
            fh.write("shadowed by override")
        chain = cs.agents_chain(self.home, sub)
        self.assertEqual([os.path.basename(c["path"]) for c in chain], ["AGENTS.md", "AGENTS.md", "AGENTS.override.md"])
        matched = cs.match_chain(chain, AGENTS)
        self.assertEqual([c["in_rollout"] for c in matched], [True, True, False])

    def test_override_in_codex_home_wins(self):
        os.makedirs(self.home)
        for n in ("AGENTS.md", "AGENTS.override.md"):
            with open(os.path.join(self.home, n), "w") as fh:
                fh.write(n)
        chain = cs.agents_chain(self.home, self.tmp)
        self.assertEqual([os.path.basename(c["path"]) for c in chain], ["AGENTS.override.md"])


class CliTests(Base):
    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = cs.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def test_discovery_newest_first_skips_subagents_by_default(self):
        self.make(day="05", originator="codex_exec", source="exec")
        self.make(day="06", originator="codex_exec", source={"subagent": {"thread_spawn": {}}})
        self.make(day="07", originator="codex-tui", source="cli")
        rc, out, _ = self.run_main("--codex-home", self.home, "--json")
        self.assertEqual(rc, 0)
        rows = json.loads(out)["sessions"]
        self.assertEqual([r["client"] for r in rows], ["tui", "exec"])
        rc, out, _ = self.run_main("--codex-home", self.home, "--json", "--include-subagents")
        self.assertEqual(len(json.loads(out)["sessions"]), 3)

    def test_filters_and_text_report(self):
        self.make(originator="codex-tui", source="cli", internal=True)
        self.make(originator="codex_exec", source="exec")
        rc, out, _ = self.run_main("--codex-home", self.home, "--client", "exec", "--json")
        self.assertEqual([r["client"] for r in json.loads(out)["sessions"]], ["exec"])
        rc, out, _ = self.run_main("--codex-home", self.home, "--skills", "2")
        self.assertEqual(rc, 0)
        self.assertIn("scaled", out)
        for needle in ("tool_schemas", "skills", "unattributed", "alpha-skill", "<codex_internal_context>", "exec:exec_command"):
            self.assertIn(needle, out)

    def test_gone_cwd_says_so(self):
        self.make(cwd=os.path.join(self.tmp, "gone"))
        rc, out, _ = self.run_main("--codex-home", self.home)
        self.assertEqual(rc, 0)
        self.assertIn("AGENTS chain: skipped", out)

    def test_cwd_flag_names_the_chain_dir(self):
        self.make(cwd=os.path.join(self.tmp, "gone"))
        other = os.path.join(self.tmp, "elsewhere")
        os.makedirs(other)
        rc, out, _ = self.run_main("--codex-home", self.home, "--cwd", other)
        self.assertIn("AGENTS chain on disk for %s" % other, out)

    def test_missing_home_exits_2(self):
        rc, _, err = self.run_main("--codex-home", os.path.join(self.tmp, "nope"))
        self.assertEqual(rc, 2)
        self.assertIn("no rollouts", err)

    def test_reads_codex_home_env(self):
        self.make()
        old = os.environ.get("CODEX_HOME")
        os.environ["CODEX_HOME"] = self.home
        try:
            rc, out, _ = self.run_main("--json")
        finally:
            if old is None:
                os.environ.pop("CODEX_HOME")
            else:
                os.environ["CODEX_HOME"] = old
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(out)["sessions"]), 1)

    def test_read_only(self):
        p = self.make()
        before = {f: os.path.getmtime(os.path.join(dp, f)) for dp, _, fs in os.walk(self.home) for f in fs}
        self.run_main("--codex-home", self.home)
        self.run_main(p)
        after = {f: os.path.getmtime(os.path.join(dp, f)) for dp, _, fs in os.walk(self.home) for f in fs}
        self.assertEqual(before, after)



class ReviewFixTests(Base):
    def test_zero_usage_count_is_unusable(self):
        r = cs.parse_rollout(self.make(first=0, provider="proxy"))
        self.assertIsNone(r)

    def test_model_provider_is_reported(self):
        self.assertEqual(cs.parse_rollout(self.make(provider="openai"))["model_provider"], "openai")

    def test_forked_rollout_is_not_fresh_and_has_no_split(self):
        r = cs.parse_rollout(self.make(fork=True, first=12000))
        self.assertFalse(r["fresh"])
        self.assertFalse(r["split"])
        self.assertEqual(r["first_request"], 12000)
        self.assertEqual(r["sources"], {})
        self.assertIsNone(r["unattributed"])

    def _insert_after_meta(self, record):
        p = self.make()
        with open(p, encoding="utf-8") as fh:
            lines = fh.readlines()
        lines.insert(1, json.dumps(record) + "\n")
        with open(p, "w", encoding="utf-8") as fh:
            fh.writelines(lines)
        return cs.parse_rollout(p)

    def test_each_fork_signal_alone_drops_the_split(self):
        self.assertFalse(self._insert_after_meta({"type": "session_meta", "payload": {"id": "parent"}})["split"])
        self.assertFalse(self._insert_after_meta({"type": "compacted", "payload": {"message": "summary"}})["split"])
        self.assertFalse(self._insert_after_meta(msg("assistant", "parent reply"))["split"])

    def test_forked_from_id_alone_drops_the_split(self):
        p = self.make()
        with open(p, encoding="utf-8") as fh:
            lines = fh.readlines()
        meta = json.loads(lines[0])
        meta["payload"]["forked_from_id"] = "parent-id"
        lines[0] = json.dumps(meta) + "\n"
        with open(p, "w", encoding="utf-8") as fh:
            fh.writelines(lines)
        self.assertFalse(cs.parse_rollout(p)["split"])

    def test_implausibly_small_first_count_is_unusable(self):
        self.assertIsNone(cs.parse_rollout(self.make(first=1)))
        self.assertIsNone(cs.parse_rollout(self.make(first=800)))    # under half the ~2.2k logged
        self.assertIsNotNone(cs.parse_rollout(self.make(first=4000)))

    def test_normal_rollout_has_split(self):
        self.assertTrue(cs.parse_rollout(self.make())["split"])

    def test_forked_rows_stay_out_of_differences(self):
        rows = [cs.parse_rollout(self.make(originator="codex_exec", source="exec")),
                cs.parse_rollout(self.make(fork=True, first=50000))]
        self.assertEqual(cs.differences(rows), [])

    def test_forked_row_renders_without_split(self):
        rows = [cs.parse_rollout(self.make(fork=True, first=12000))]
        out = cs.render(rows, [], None, 5)
        self.assertIn("no split", out)

    def test_skill_and_image_in_first_prompt_are_prompt(self):
        skill = "<skill>\n<name>x</name>\n" + "s" * 4000 + "\n</skill>"
        image = '<image name=[Image #1]>'
        plain = cs.parse_rollout(self.make())
        r = cs.parse_rollout(self.make(prompt_extra=(skill, image)))
        self.assertNotIn("<skill>", r["sources"])
        self.assertNotIn("<image>", r["sources"])
        self.assertEqual(r["estimated"], plain["estimated"])
        self.assertEqual(r["prompt_tokens"], plain["prompt_tokens"] + est_tokens(skill) + est_tokens(image))

    def test_reply_starting_with_reasoning_or_function_call_ends_collection(self):
        plain = cs.parse_rollout(self.make(tool_output_before_count=False))
        for kind in ("reasoning", "function_call"):
            r = cs.parse_rollout(self.make(reply=kind, tool_output_before_count=False))
            self.assertNotIn("<late_block>", r["sources"], kind)
            self.assertEqual(r["estimated"], plain["estimated"], kind)

    def test_assistant_reply_alone_ends_collection(self):
        r = cs.parse_rollout(self.make(tool_output_before_count=False))
        p = r["file"]
        with open(p, encoding="utf-8") as fh:
            lines = [l for l in fh if '"custom_tool_call"' not in l]
        lines.insert(len(lines) - 2, json.dumps(msg("developer", "<late_block>" + "L" * 4000 + "</late_block>")) + "\n")
        with open(p, "w", encoding="utf-8") as fh:
            fh.writelines(lines)
        self.assertNotIn("<late_block>", cs.parse_rollout(p)["sources"])

    def test_no_scaling_when_tool_schemas_not_logged(self):
        rows = [cs.parse_rollout(self.make(log_tools=False))]
        out = cs.render(rows, [], None, 5)
        self.assertIn("not scaled", out)
        self.assertNotIn("x 1.", out)

    def test_scaling_shown_when_tools_logged(self):
        r = cs.parse_rollout(self.make(first=4000))
        out = cs.render([r], [], None, 5)
        scale = float(r["start"]) / r["estimated"]
        self.assertIn("x %.3f" % scale, out)
        self.assertNotAlmostEqual(scale, 1.0, places=2)

    def test_tool_detail_adds_up_to_tool_schemas_with_non_ascii(self):
        r = cs.parse_rollout(self.make(tool_desc="caf\u00e9 " * 200))
        self.assertEqual(sum(r["tools_detail"].values()), r["sources"]["tool_schemas"])
        p = self.make(tool_desc="caf\u00e9 " * 200)
        with open(p, encoding="utf-8") as fh:
            tools = next(json.loads(l)["payload"]["tools"] for l in fh if '"additional_tools"' in l)
        want = sum((len(json.dumps(ns, ensure_ascii=False))) for ns in tools)
        self.assertEqual(cs.parse_rollout(p)["sources"]["tool_schemas"], (want + 3) // 4)

    def test_json_says_why_chain_is_missing(self):
        self.make(cwd=os.path.join(self.tmp, "gone"))
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cs.main(["--codex-home", self.home, "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertIsNone(data["agents_chain"])
        self.assertIn("no longer exists", data["agents_chain_note"])

    def test_when_column_is_labelled_utc(self):
        out = cs.render([cs.parse_rollout(self.make())], [], None, 5)
        self.assertIn("When (UTC)", out)

if __name__ == "__main__":
    unittest.main()
