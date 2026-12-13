"""cdiet ab data commands (mine, arms, rename-arms, report, verdict): flags, exit codes, --json shape."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
CDIET = os.path.join(ROOT, "cdiet")
MINE = os.path.join(ROOT, "ab", "mine.py")
ARMS = os.path.join(ROOT, "ab", "make_arms.py")
RENAME = os.path.join(ROOT, "ab", "make_rename_arms.py")
REPORT = os.path.join(ROOT, "ab", "report.py")
VERDICT = os.path.join(ROOT, "ab", "noninferiority.py")


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = self._t.name
        self.addCleanup(self._t.cleanup)
        self.env = dict(os.environ, HOME=self.tmp, CLAUDE_CONFIG_DIR=os.path.join(self.tmp, "claude"))

    def p(self, *a):
        return os.path.join(self.tmp, *a)

    def run_py(self, script, *args):
        return subprocess.run([sys.executable, script] + list(args), capture_output=True, text=True,
                              env=self.env, cwd=self.tmp)

    def run_cdiet(self, group, cmd, *args):
        return subprocess.run([sys.executable, CDIET, group, cmd] + list(args), capture_output=True,
                              text=True, env=self.env, cwd=self.tmp)

    def same(self, script, group, cmd, *args):
        a, b = self.run_py(script, *args), self.run_cdiet(group, cmd, *args)
        self.assertEqual(a.returncode, b.returncode, (a.stderr, b.stderr))
        self.assertEqual(a.stdout, b.stdout)
        return a


class Mine(Base):
    def setUp(self):
        super().setUp()
        self.t = self.p("t")
        put(os.path.join(self.t, "s.jsonl"),
            json.dumps({"type": "user", "message": {"content": "please deploy now"}}) + "\n" +
            json.dumps({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "Skill", "input": {"skill": "deploy"}}]}}) + "\n")
        self.out = self.p("c.jsonl")

    def mine(self, *extra):
        return self.run_py(MINE, os.path.join(self.t, "s.jsonl"), "--out", self.out, *extra)

    def test_since_canonical(self):
        r = self.mine("--since", "0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("deprecated", r.stderr)
        self.assertIn("mined 1 positives", r.stderr)

    def test_days_deprecated(self):
        r = self.mine("--days", "0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--days is deprecated; use --since", r.stderr)

    def test_include_headless_deprecated(self):
        r = self.mine("--include-headless")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--include-headless is deprecated; use --all-entrypoints", r.stderr)
        self.assertEqual(self.mine("--all-entrypoints").returncode, 0)

    def test_quiet_drops_progress(self):
        r = self.mine("--quiet", "--config-dir", self.p("cfg"), "--now", "2026-01-01")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")

    def test_no_json_flag(self):
        self.assertEqual(self.mine("--json").returncode, 2)

    def test_missing_path_is_env(self):
        r = self.run_py(MINE, self.p("nope"), "--out", self.out)
        self.assertEqual(r.returncode, 3)
        self.assertIn("no such transcript path", r.stderr)

    def test_scope_error_is_env(self):
        os.makedirs(self.p("root", "other"))
        r = self.run_py(MINE, self.p("root"), "--out", self.out)
        self.assertEqual(r.returncode, 3, r.stderr)

    def test_dispatcher_same(self):
        self.same(MINE, "ab", "mine", self.p("nope"), "--out", self.out)


class Arms(Base):
    def setUp(self):
        super().setUp()
        self.sk = self.p("skills")
        put(os.path.join(self.sk, "deploy", "SKILL.md"), "---\nname: deploy\n---\nx\n")
        self.out = self.p("arms")

    def arms(self, *extra, sk=None):
        return self.run_py(ARMS, "--skills-dir", sk or self.sk, "--out", self.out, *extra)

    def test_ok_and_quiet(self):
        r = self.arms()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("before: 1 skills", r.stderr)
        r = self.arms("--quiet", "--config-dir", self.p("c"), "--now", "2026-01-01")
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_no_json_flag(self):
        self.assertEqual(self.arms("--json").returncode, 2)

    def test_bad_set_is_usage(self):
        r = self.arms("--set", "x:y=bogus")
        self.assertEqual(r.returncode, 2)
        self.assertIn("bad --set", r.stderr)

    def test_unknown_arm_is_usage(self):
        r = self.arms("--set", "nope:deploy=off")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown arm", r.stderr)

    def test_bad_base_states_is_usage(self):
        put(self.p("s.json"), json.dumps({"skillOverrides": {"a": "weird"}}))
        r = self.arms("--base-settings", self.p("s.json"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown states", r.stderr)

    def test_no_skills_is_env(self):
        os.makedirs(self.p("empty"))
        r = self.arms(sk=self.p("empty"))
        self.assertEqual(r.returncode, 3)
        self.assertIn("no skills found", r.stderr)

    def test_missing_skills_dir_is_env(self):
        self.assertEqual(self.arms(sk=self.p("nope")).returncode, 3)

    def test_missing_base_settings_is_env(self):
        self.assertEqual(self.arms("--base-settings", self.p("nope.json")).returncode, 3)

    def test_dispatcher_same(self):
        self.same(ARMS, "ab", "arms", "--skills-dir", self.sk, "--out", self.out, "--set", "x:y=bogus")


class RenameArms(Base):
    def setUp(self):
        super().setUp()
        self.sk = self.p("skills")
        put(os.path.join(self.sk, "alpha", "SKILL.md"), "---\nname: alpha\ndescription: d\n---\nbody\n")
        self.base = self.p("base.json")
        put(self.base, json.dumps({"skillOverrides": {"alpha": "on"}}))
        self.out = self.p("arms")

    def rn(self, *extra, sk=None, base=None):
        return self.run_py(RENAME, "--skills-dir", sk or self.sk, "--base", base or self.base,
                           "--out", self.out, *extra)

    def test_control_ok_and_quiet(self):
        r = self.rn("--control", "--quiet", "--config-dir", self.p("c"), "--now", "2026-01-01")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertIn("control", r.stdout)

    def test_no_json_flag(self):
        self.assertEqual(self.rn("--control", "--json").returncode, 2)

    def test_missing_skills_dir_is_env(self):
        self.assertEqual(self.rn("--control", sk=self.p("nope")).returncode, 3)

    def test_missing_base_is_env(self):
        self.assertEqual(self.rn("--control", base=self.p("nope.json")).returncode, 3)

    def test_missing_rename_file_is_env(self):
        r = self.rn("--name", "x", "--rename", self.p("nope.json"))
        self.assertEqual(r.returncode, 3)

    def test_missing_commands_dir_is_env(self):
        self.assertEqual(self.rn("--control", "--commands-dir", self.p("nope")).returncode, 3)

    def test_bad_name_is_usage(self):
        put(self.p("r.json"), json.dumps({"alpha": "Bad Name"}))
        r = self.rn("--name", "x", "--rename", self.p("r.json"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("bad skill name", r.stderr)

    def test_bad_rename_json_is_usage(self):
        put(self.p("r.json"), "{not json")
        self.assertEqual(self.rn("--name", "x", "--rename", self.p("r.json")).returncode, 2)

    def test_missing_name_is_usage(self):
        self.assertEqual(self.rn("--rename", self.base).returncode, 2)

    def test_dispatcher_same(self):
        self.same(RENAME, "ab", "rename-arms", "--skills-dir", self.p("nope"), "--base", self.base,
                  "--out", self.out, "--control")


def rec(arm, idx, case, rep, hit):
    return {"key": "%s|%s|%d" % (arm, case, rep), "arm": arm, "arm_idx": idx, "case": case, "rep": rep,
            "label": "positive", "expected": ["deploy"], "skills": ["deploy"] if hit else [],
            "explicit": False, "start_tokens": 1000 - 100 * idx}


class Results(Base):
    def setUp(self):
        super().setUp()
        self.res = self.p("res.jsonl")
        rows = [rec(a, i, "p%d" % c, r, 1) for i, a in enumerate(("base", "slim")) for c in range(12)
                for r in range(2)]
        put(self.res, "".join(json.dumps(x) + "\n" for x in rows))


class Report(Results):
    def test_json_has_command(self):
        r = self.run_py(REPORT, self.res, "--json", "--quiet", "--config-dir", self.p("c"),
                        "--now", "2026-01-01")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(d["command"], "ab report")
        self.assertIn("arms", d)

    def test_text(self):
        self.assertEqual(self.run_py(REPORT, self.res).returncode, 0)

    def test_missing_results_is_env(self):
        r = self.run_py(REPORT, self.p("nope.jsonl"))
        self.assertEqual(r.returncode, 3)
        self.assertIn("nope.jsonl", r.stderr)

    def test_bad_results_is_usage(self):
        put(self.p("bad.jsonl"), "{nope\n")
        self.assertEqual(self.run_py(REPORT, self.p("bad.jsonl")).returncode, 2)

    def test_dispatcher_same(self):
        self.same(REPORT, "ab", "report", self.res, "--json")
        self.same(REPORT, "ab", "report", self.p("nope.jsonl"))


class Verdict(Results):
    def test_json_has_command(self):
        r = self.run_py(VERDICT, self.res, "--json", "--quiet", "--now", "2026-01-01")
        self.assertIn(r.returncode, (0, 1), r.stderr)
        self.assertEqual(json.loads(r.stdout)["command"], "ab verdict")

    def test_missing_results_is_env(self):
        r = self.run_py(VERDICT, self.p("nope.jsonl"), "--json")
        self.assertEqual(r.returncode, 3)
        d = json.loads(r.stdout)
        self.assertEqual((d["command"], d["keep"]), ("ab verdict", False))

    def test_missing_rule_is_env(self):
        self.assertEqual(self.run_py(VERDICT, self.res, "--rule", self.p("nope.json")).returncode, 3)

    def test_sha_mismatch_is_usage(self):
        put(self.p("rule.json"), json.dumps({"alpha": 0.05}))
        r = self.run_py(VERDICT, self.res, "--rule", self.p("rule.json"), "--rule-sha256", "0" * 64)
        self.assertEqual(r.returncode, 2)

    def test_too_many_files_is_usage(self):
        self.assertEqual(self.run_py(VERDICT, self.res, self.res, self.res).returncode, 2)

    def test_bad_metric_is_usage(self):
        self.assertEqual(self.run_py(VERDICT, self.res, "--decide", "nope").returncode, 2)

    def test_not_keep_is_one(self):
        rows = [rec("base", 0, "p%d" % c, r, 1) for c in range(30) for r in range(2)] + \
               [rec("slim", 1, "p%d" % c, r, 0) for c in range(30) for r in range(2)]
        put(self.res, "".join(json.dumps(x) + "\n" for x in rows))
        r = self.run_py(VERDICT, self.res, "--json")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertFalse(json.loads(r.stdout)["keep"])

    def test_dispatcher_same(self):
        self.same(VERDICT, "ab", "verdict", self.p("nope.jsonl"))
        self.same(VERDICT, "ab", "verdict", self.res, "--json")


if __name__ == "__main__":
    unittest.main()
