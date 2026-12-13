"""cdiet plan: gathers suggestions into a PLAN file, read-only on the config dir."""
import hashlib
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
PLAN = os.path.join(ROOT, "context_diet", "commands", "plan.py")
APPLY = os.path.join(ROOT, "context_diet", "commands", "apply.py")
CDIET = os.path.join(ROOT, "cdiet")


def validate_plan(p):
    """Small validator for the frozen PLAN schema; raises AssertionError."""
    assert p["kind"] == "context-diet-plan"
    assert p["version"] == 1
    assert isinstance(p["created"], str) and p["created"]
    assert os.path.isabs(p["configDir"])
    assert isinstance(p["notes"], list)
    ids = []
    for c in p["changes"]:
        ids.append(c["id"])
        assert c["client"] == "claude" and c["file"] == "settings.json"
        assert c["op"] in ("set", "append-unique", "delete")
        assert isinstance(c["path"], list) and c["path"] and all(isinstance(x, str) for x in c["path"])
        assert (c["op"] == "delete") == ("value" not in c)
        assert c["why"] and c["source"]
    assert ids == ["c%d" % (i + 1) for i in range(len(ids))]


def tree_hash(root):
    out = {}
    for dp, _dn, fns in os.walk(root):
        for f in fns:
            p = os.path.join(dp, f)
            with open(p, "rb") as fh:
                out[p] = hashlib.sha256(fh.read()).hexdigest()
    return out


def mcp_call(server, ts, tid):
    return {"type": "assistant", "timestamp": ts, "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": tid, "name": "mcp__%s__do" % server, "input": {}}]}}


class PlanTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = os.path.realpath(self._td.name)
        self.addCleanup(self._td.cleanup)
        self.cfg = os.path.join(self.tmp, "cfg")
        self.work = os.path.join(self.tmp, "work")
        self.outdir = os.path.join(self.tmp, "out")
        os.makedirs(self.work)
        os.makedirs(self.outdir)
        sess = os.path.join(self.cfg, "projects", ccpaths.project_slug(self.work))
        events = []
        for i in range(5):
            ev = fx.skill_call("beta", "2026-01-30T10:00:00Z")
            ev["message"]["content"][1]["id"] = "s%d" % i
            events.append(ev)
        events.append(mcp_call("plug", "2026-01-30T10:00:00Z", "m1"))
        fx.write_jsonl(os.path.join(sess, "s.jsonl"), events)
        fx.write_skill(os.path.join(self.cfg, "skills"), "beta", "Short.")
        with open(os.path.join(self.cfg, "settings.json"), "w") as f:
            json.dump({"skillOverrides": {"beta": "name-only"}, "enableArtifact": True,
                       "env": {"CLAUDE_CODE_DISABLE_ARTIFACT": "0", "X": "1"}}, f)
        with open(os.path.join(self.cfg, ".claude.json"), "w") as f:
            json.dump({"mcpServers": {"unused": {}, "plug": {}}}, f)

    def run_plan(self, *args, cdiet=False, cwd=None):
        env = dict(os.environ, HOME=self.tmp)
        env.pop("CLAUDE_CONFIG_DIR", None)
        argv = [sys.executable, CDIET, "plan"] if cdiet else [sys.executable, PLAN]
        return subprocess.run(argv + list(args), capture_output=True, text=True,
                              cwd=cwd or self.work, env=env)

    def base(self):
        return ["--config-dir", self.cfg, "--now", NOW]

    def ops(self, plan):
        return [(c["op"], tuple(c["path"]), json.dumps(c.get("value"), sort_keys=True))
                for c in plan["changes"]]

    def test_stdout_plan_has_expected_ops(self):
        before = tree_hash(self.cfg)
        r = self.run_plan(*self.base())
        self.assertEqual(r.returncode, 0, r.stderr)
        plan = json.loads(r.stdout)
        validate_plan(plan)
        self.assertEqual(plan["configDir"], self.cfg)
        ops = self.ops(plan)
        self.assertIn(("set", ("skillOverrides", "beta"), '"on"'), ops)
        self.assertIn(("append-unique", ("deniedMcpServers",), '{"serverName": "unused"}'), ops)
        self.assertNotIn("plug", json.dumps(plan["changes"]))
        for k in (("enableArtifact",), ("env", "CLAUDE_CODE_DISABLE_ARTIFACT")):
            self.assertIn(("delete", k, "null"), ops)
        self.assertNotIn(("delete", ("disableArtifact",), "null"), ops)
        self.assertTrue(any("CLAUDE_CODE_DISABLE_ARTIFACT=1" in n for n in plan["notes"]))
        self.assertEqual(tree_hash(self.cfg), before)

    def test_out_file_text_and_json(self):
        out = os.path.join(self.outdir, "plan.json")
        r = self.run_plan(*self.base(), "--out", out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(out, r.stdout)
        self.assertIn("skillOverrides", r.stdout)
        validate_plan(json.load(open(out)))
        r2 = self.run_plan(*self.base(), "--out", out, "--json")
        self.assertEqual(json.loads(r2.stdout), json.load(open(out)))

    def test_hide_flag_reaches_audit(self):
        with open(os.path.join(self.cfg, "settings.json")) as f:
            s = json.load(f)
        s["skillOverrides"] = {}
        with open(os.path.join(self.cfg, "settings.json"), "w") as f:
            json.dump(s, f)
        fx.write_skill(os.path.join(self.cfg, "skills"), "gamma", "Short.")
        plain = json.loads(self.run_plan(*self.base()).stdout)
        hide = json.loads(self.run_plan(*self.base(), "--hide").stdout)
        self.assertNotIn("gamma", json.dumps(plain["changes"]))
        self.assertIn("gamma", json.dumps(hide["changes"]))

    def test_out_inside_config_dir_refused(self):
        before = tree_hash(self.cfg)
        r = self.run_plan(*self.base(), "--out", os.path.join(self.cfg, "plan.json"))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(tree_hash(self.cfg), before)

    def test_every_source_missing_exits_3(self):
        empty = os.path.join(self.tmp, "empty")
        os.makedirs(empty)
        r = self.run_plan("--config-dir", empty, "--now", NOW)
        self.assertEqual(r.returncode, 3, r.stderr)

    def test_one_source_missing_is_a_note(self):
        os.remove(os.path.join(self.cfg, ".claude.json"))
        # no mcp config is fine for audit mcp; remove sessions instead to fail the audit sources
        r = self.run_plan(*self.base(), "--project", os.path.join(self.tmp, "nowhere"))
        self.assertEqual(r.returncode, 0, r.stderr)
        plan = json.loads(r.stdout)
        validate_plan(plan)
        self.assertTrue(any("audit skills" in n for n in plan["notes"]))
        self.assertIn("audit skills", r.stderr)
        self.assertIn("enableArtifact", json.dumps(plan["changes"]))

    def test_cdiet_matches_script(self):
        a = self.run_plan(*self.base())
        b = self.run_plan(*self.base(), cdiet=True)
        self.assertEqual(a.returncode, b.returncode)
        pa, pb = json.loads(a.stdout), json.loads(b.stdout)
        self.assertEqual(pa, pb)

    @unittest.skipUnless(os.path.exists(APPLY), "context_diet/commands/apply.py is not present yet")
    def test_apply_accepts_plan(self):
        out = os.path.join(self.outdir, "plan.json")
        self.assertEqual(self.run_plan(*self.base(), "--out", out).returncode, 0)
        env = dict(os.environ, HOME=self.tmp, CLAUDE_CONFIG_DIR=self.cfg)
        r = subprocess.run([sys.executable, CDIET, "apply", out, "--arm", "t",
                            "--out", os.path.join(self.outdir, "arm")],
                           capture_output=True, text=True, cwd=self.work, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
