"""CLI conventions for audit usage / audit mcp / audit skills (flags, --json, exit codes)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "lib"))
import ccpaths  # noqa: E402
import fixtures_helper as fx  # noqa: E402

NOW = "2026-02-01T00:00:00Z"
USAGE = os.path.join(ROOT, "audit", "skill-usage.py")
MCP = os.path.join(ROOT, "audit", "mcp-usage.py")
AUDIT = os.path.join(ROOT, "audit", "audit.py")
CDIET = os.path.join(ROOT, "cdiet")


def mcp_call(server, ts, tid, entrypoint=None):
    ev = {"type": "assistant", "timestamp": ts, "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": tid, "name": "mcp__%s__do" % server, "input": {}}]}}
    if entrypoint:
        ev["entrypoint"] = entrypoint
    return ev


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = os.path.realpath(self._td.name)
        self.addCleanup(self._td.cleanup)
        self.cfg = os.path.join(self.tmp, "cfg")
        self.work = os.path.join(self.tmp, "work")
        os.makedirs(self.work)
        self.sess = os.path.join(self.cfg, "projects", ccpaths.project_slug(self.work))
        fx.write_jsonl(os.path.join(self.sess, "s.jsonl"), [
            fx.skill_call("alpha", "2026-01-30T10:00:00Z"),
            dict(fx.skill_call("headless", "2026-01-30T10:00:00Z"), entrypoint="sdk-cli"),
            mcp_call("plug", "2026-01-30T10:00:00Z", "m1"),
            mcp_call("hl", "2026-01-30T10:00:00Z", "m2", entrypoint="sdk-cli"),
        ])
        fx.write_skill(os.path.join(self.cfg, "skills"), "alpha", "Short.")
        fx.write_skill(os.path.join(self.cfg, "skills"), "headless", "Short.")
        with open(os.path.join(self.tmp, "claude.json"), "w") as f:
            json.dump({"mcpServers": {"unused": {}}}, f)

    def run_cmd(self, argv, cwd=None, use_cdiet=None):
        env = dict(os.environ, HOME=self.tmp)
        env.pop("CLAUDE_CONFIG_DIR", None)
        return subprocess.run(argv, capture_output=True, text=True, cwd=cwd or self.work, env=env)

    def script(self, path, *args, **kw):
        return self.run_cmd([sys.executable, path, *args], **kw)


class UsageTests(Base):
    def test_config_dir_flag_and_json(self):
        r = self.script(USAGE, "--config-dir", self.cfg, "--now", NOW, "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(d["command"], "audit usage")
        rows = {x["skill"]: x for x in d["rows"]}
        self.assertEqual(rows["alpha"]["invocations"], 1)
        self.assertEqual(rows["headless"]["invocations"], 0)
        self.assertIn("suggested_tier", rows["alpha"])

    def test_all_entrypoints_and_deprecated_alias(self):
        new = self.script(USAGE, "--config-dir", self.cfg, "--now", NOW, "--json", "--all-entrypoints")
        self.assertEqual({x["skill"]: x["invocations"] for x in json.loads(new.stdout)["rows"]}["headless"], 1)
        old = self.script(USAGE, "--config-dir", self.cfg, "--now", NOW, "--json", "--include-headless")
        self.assertIn("--include-headless is deprecated", old.stderr)
        self.assertEqual(json.loads(old.stdout), json.loads(new.stdout))

    def test_since_and_window_days_alias(self):
        a = self.script(USAGE, "--config-dir", self.cfg, "--now", NOW, "--since", "1")
        b = self.script(USAGE, "--config-dir", self.cfg, "--now", NOW, "--window-days", "1")
        self.assertEqual(a.returncode, 0, a.stderr)
        self.assertIn("--window-days is deprecated", b.stderr)
        self.assertEqual(a.stdout, b.stdout)
        self.assertIn("name-only", a.stdout)

    def test_exit_codes(self):
        r = self.script(USAGE, os.path.join(self.tmp, "nope"), "--config-dir", self.cfg)
        self.assertEqual(r.returncode, 3)
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.makedirs(elsewhere)
        r = self.script(USAGE, "--config-dir", self.cfg, cwd=elsewhere)
        self.assertEqual(r.returncode, 3)
        r = self.script(USAGE, "--config-dir", self.cfg, "--now", "garbage")
        self.assertEqual(r.returncode, 2)

    def test_cdiet_matches_script(self):
        args = ["--config-dir", self.cfg, "--now", NOW, "--json"]
        a = self.script(USAGE, *args)
        b = self.run_cmd([sys.executable, CDIET, "audit", "usage", *args])
        self.assertEqual((a.returncode, a.stdout), (b.returncode, b.stdout))


class McpTests(Base):
    def test_json_shape_and_flags(self):
        r = self.script(MCP, "--config-dir", self.cfg, "--config", os.path.join(self.tmp, "claude.json"),
                        "--now", NOW, "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(d["command"], "audit mcp")
        self.assertEqual(d["window_days"], 30)
        self.assertEqual({s["server"] for s in d["servers"]}, {"plug", "unused"})
        self.assertIn("deniedMcpServers", d)

    def test_deprecated_aliases(self):
        base = ["--config-dir", self.cfg, "--config", os.path.join(self.tmp, "claude.json"),
                "--now", NOW, "--json"]
        new = self.script(MCP, *base, "--all-entrypoints", "--since", "10")
        old = self.script(MCP, *base, "--include-headless", "--window-days", "10")
        self.assertIn("--include-headless is deprecated", old.stderr)
        self.assertIn("--window-days is deprecated", old.stderr)
        self.assertEqual(json.loads(new.stdout), json.loads(old.stdout))
        self.assertEqual({s["server"] for s in json.loads(new.stdout)["servers"]}, {"plug", "hl", "unused"})

    def test_json_and_csv_together_is_usage_error(self):
        r = self.script(MCP, "--config-dir", self.cfg, "--json", "--csv")
        self.assertEqual(r.returncode, 2)

    def test_exit_codes(self):
        self.assertEqual(self.script(MCP, os.path.join(self.tmp, "nope")).returncode, 3)
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.makedirs(elsewhere)
        self.assertEqual(self.script(MCP, "--config-dir", self.cfg, cwd=elsewhere).returncode, 3)
        self.assertEqual(self.script(MCP, "--config-dir", self.cfg, "--now", "x").returncode, 2)

    def test_cdiet_matches_script(self):
        args = ["--config-dir", self.cfg, "--config", os.path.join(self.tmp, "claude.json"),
                "--now", NOW, "--json"]
        a = self.script(MCP, *args)
        b = self.run_cmd([sys.executable, CDIET, "audit", "mcp", *args])
        self.assertEqual((a.returncode, a.stdout), (b.returncode, b.stdout))


class SkillsTests(Base):
    def setUp(self):
        super().setUp()
        fx.write_skill(os.path.join(self.cfg, "skills"), "longone", "x" * 700)
        fx.write_skill(os.path.join(self.cfg, "skills"), "hid", "Short.")
        fx.write_skill(os.path.join(self.cfg, "skills"), "namer", "Run hid first.")
        with open(os.path.join(self.cfg, "settings.json"), "w") as f:
            json.dump({"skillOverrides": {"hid": "user-invocable-only"}}, f)
        # alpha used 5 times: rare=3 -> suggest "on" only if currently not on
        with open(os.path.join(self.cfg, "settings.json"), "w") as f:
            json.dump({"skillOverrides": {"hid": "user-invocable-only", "alpha": "name-only"}}, f)
        fx.write_jsonl(os.path.join(self.sess, "t.jsonl"),
                       [fx.skill_call("alpha", "2026-01-30T1%d:00:00Z" % i) for i in range(5)])

    def test_one_step_from_session_logs(self):
        r = self.script(AUDIT, "--config-dir", self.cfg, "--now", NOW, "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(d["command"], "audit skills")
        self.assertEqual([s["skill"].rstrip("*") for s in d["suggestions"]], ["alpha"])
        self.assertEqual(d["suggestions"][0]["suggest"], "on")
        self.assertEqual([o["skill"] for o in d["over_cap"]], ["longone"])
        self.assertEqual(d["hidden_named"], [{"skill": "namer", "hidden": "hid"}])

    def test_text_mode_one_step(self):
        r = self.script(AUDIT, "--config-dir", self.cfg, "--now", NOW)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("| alpha", r.stdout)

    def test_csv_positional_still_works(self):
        u = self.script(USAGE, "--config-dir", self.cfg, "--now", NOW, "-o", os.path.join(self.tmp, "u.csv"))
        self.assertEqual(u.returncode, 0, u.stderr)
        r = self.script(AUDIT, os.path.join(self.tmp, "u.csv"), "--config-dir", self.cfg, "--now", NOW, "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["suggestions"][0]["suggest"], "on")

    def test_scope_flags(self):
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.makedirs(elsewhere)
        r = self.script(AUDIT, "--config-dir", self.cfg, cwd=elsewhere)
        self.assertEqual(r.returncode, 3)
        r = self.script(AUDIT, "--config-dir", self.cfg, "--project", self.work, "--json", cwd=elsewhere)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.script(AUDIT, "--config-dir", self.cfg, "--all-projects", "--json", cwd=elsewhere)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_no_sessions_exits_3(self):
        empty = os.path.join(self.tmp, "cfg2")
        os.makedirs(os.path.join(empty, "projects"))
        r = self.script(AUDIT, "--config-dir", empty, "--all-projects")
        self.assertEqual(r.returncode, 3)

    def test_missing_csv_exits_3(self):
        r = self.script(AUDIT, os.path.join(self.tmp, "none.csv"), "--config-dir", self.cfg)
        self.assertEqual(r.returncode, 3)

    def test_bad_csv_still_exit_2(self):
        p = os.path.join(self.tmp, "bad.csv")
        with open(p, "w") as f:
            f.write("a,b\n1,2\n")
        self.assertEqual(self.script(AUDIT, p, "--config-dir", self.cfg).returncode, 2)

    def test_cdiet_matches_script(self):
        args = ["--config-dir", self.cfg, "--now", NOW, "--json"]
        a = self.script(AUDIT, *args)
        b = self.run_cmd([sys.executable, CDIET, "audit", "skills", *args])
        self.assertEqual((a.returncode, a.stdout), (b.returncode, b.stdout))

    def test_help_says_read_only_exit_0(self):
        r = self.script(AUDIT, "--help")
        self.assertIn("exit 0", " ".join(r.stdout.split()).lower())


if __name__ == "__main__":
    unittest.main()
