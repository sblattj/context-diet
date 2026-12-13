"""`cdiet ab client` (ab/run_client.py): --model, --dry-run, --keep-api-key, --json, exit codes.
Every client binary is a stub; nothing here calls a model or writes a live config dir."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_run_client as trc  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPT = os.path.join(ROOT, "ab", "run_client.py")
CDIET = os.path.join(ROOT, "cdiet")

# Records its argv and whether two API keys reached it, then exits 0 with no output.
STUB = r'''#!/usr/bin/env python3
import json, os, sys
with open(os.environ["STUB_LOG"], "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "anthropic": "ANTHROPIC_API_KEY" in os.environ,
                        "openai": "OPENAI_API_KEY" in os.environ}) + "\n")
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.home = os.path.join(t, "home")
        os.makedirs(self.home)
        self.env = dict(os.environ, HOME=self.home, CLAUDE_CONFIG_DIR=os.path.join(t, "claude"),
                        CODEX_HOME=os.path.join(t, "codexhome"))
        for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
            self.env.pop(k, None)
        self.log = os.path.join(t, "stub.log")
        self.env["STUB_LOG"] = self.log
        self.stub = os.path.join(t, "stub")
        trc._exe(self.stub, STUB)
        self.root = os.path.join(t, "arms")
        os.makedirs(os.path.join(self.root, "store"))
        with open(os.path.join(self.root, "manifest.json"), "w") as fh:
            json.dump({"client": "omp", "store": os.path.join(self.root, "store"),
                       "arms": ["listed", "index", "hidden"], "plan": {}}, fh)
        self.cases = os.path.join(t, "cases.jsonl")
        with open(self.cases, "w") as fh:
            for i in (1, 2):
                fh.write(json.dumps({"id": "n%d" % i, "label": "negative", "skills": [],
                                     "prompt": "what is %d+%d" % (i, i)}) + "\n")
        self.out = os.path.join(t, "results.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def sh(self, *args, env=None, script=SCRIPT):
        p = subprocess.run([sys.executable, script] + list(args), env=env or self.env,
                           capture_output=True, text=True, timeout=120)
        return p.returncode, p.stdout, p.stderr

    def base(self, cmd, client="omp", binflag=None):
        return [cmd, "--client", client, "--arms-root", self.root,
                binflag or "--%s-bin" % client, self.stub]

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as fh:
            return [json.loads(x) for x in fh.read().splitlines()]


class ModelFlag(Base):
    def test_run_and_probe_need_model(self):
        for args in (self.base("run") + ["--cases", self.cases, "--out", self.out],
                     self.base("probe") + ["--arm", "listed", "--prompt", "hi"]):
            code, _o, err = self.sh(*args)
            self.assertEqual(code, 2, err)
            self.assertIn("--model", err)
        self.assertEqual(self.calls(), [])

    def test_bare_haiku_refused(self):
        code, _o, err = self.sh(*self.base("probe"), "--arm", "listed", "--prompt", "hi", "--model", "haiku")
        self.assertEqual(code, 2)
        self.assertIn("haiku", err)
        self.assertEqual(self.calls(), [])

    def test_build_and_check_do_not_need_model(self):
        code, _o, err = self.sh(*self.base("check"), "--bun-bin", self.stub)
        self.assertNotIn("--model", err)  # fails later on its own terms, never for --model


class DryRun(Base):
    def test_run_dry_run_spawns_nothing(self):
        for client in ("omp", "agy", "codex"):
            code, out, err = self.sh(*self.base("run", client), "--bun-bin", self.stub, "--cases", self.cases,
                                     "--out", self.out, "--model", "m-test", "--reps", "2", "--dry-run")
            self.assertEqual(code, 0, err)
            self.assertIn("12 runs", out)  # 2 cases x 3 arms x 2 reps
            self.assertIn("m-test", out)
        self.assertEqual(self.calls(), [])
        self.assertFalse(os.path.exists(self.out))
        self.assertFalse(os.path.exists(os.path.join(self.root, "cwd")))

    def test_probe_dry_run(self):
        code, out, err = self.sh(*self.base("probe"), "--arm", "index", "--prompt", "hello there",
                                 "--model", "m-test", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("hello there", out)
        self.assertEqual(self.calls(), [])

    def test_dry_run_json(self):
        code, out, _e = self.sh(*self.base("run"), "--cases", self.cases, "--out", self.out,
                                "--model", "m-test", "--dry-run", "--json")
        self.assertEqual(code, 0)
        d = json.loads(out)
        self.assertEqual(d["command"], "ab client run")
        self.assertTrue(d["dry_run"])
        self.assertEqual(d["runs"], 6)
        self.assertEqual(len(d["planned"]), 6)
        self.assertIn("--model", d["planned"][0]["argv"])

    def test_dry_run_skips_binary_check(self):
        code, _o, err = self.sh("probe", "--client", "omp", "--arms-root", self.root, "--omp-bin",
                                os.path.join(self.tmp.name, "no-such-bin"), "--arm", "listed", "--prompt", "x",
                                "--model", "m-test", "--dry-run")
        self.assertEqual(code, 0, err)


class Exits(Base):
    def test_missing_binary_is_3(self):
        gone = os.path.join(self.tmp.name, "no-such-bin")
        code, _o, err = self.sh("probe", "--client", "omp", "--arms-root", self.root, "--omp-bin", gone,
                                "--arm", "listed", "--prompt", "x", "--model", "m-test")
        self.assertEqual(code, 3, err)
        self.assertIn(gone, err)
        code, _o, err = self.sh("check", "--client", "agy", "--arms-root", self.root, "--agy-bin", gone)
        self.assertEqual(code, 3, err)
        code, _o, err = self.sh("run", "--client", "codex", "--arms-root", self.root, "--codex-bin", self.stub,
                                "--bun-bin", gone, "--cases", self.cases, "--out", self.out, "--model", "m-test")
        self.assertEqual(code, 3, err)
        self.assertEqual(self.calls(), [])

    def test_errored_runs_stay_1(self):
        code, _o, err = self.sh(*self.base("run"), "--cases", self.cases, "--out", self.out, "--model", "m-test")
        self.assertEqual(code, 1, err)
        self.assertEqual(len(self.calls()), 6)

    def test_missing_manifest_and_overrides_are_3(self):
        code, _o, err = self.sh("check", "--client", "omp", "--arms-root", os.path.join(self.tmp.name, "none"),
                                "--omp-bin", self.stub)
        self.assertEqual(code, 3, err)
        self.assertNotIn("Traceback", err)
        code, _o, err = self.sh("build", "--client", "omp", "--arms-root", self.root, "--omp-bin", self.stub,
                                "--overrides", os.path.join(self.tmp.name, "nope.json"), "--skill-roots", self.tmp.name)
        self.assertEqual(code, 3, err)
        self.assertNotIn("Traceback", err)


class ApiKeys(Base):
    def run_with(self, *extra, clients=("omp", "agy", "codex")):
        got = {}
        for client in clients:
            if os.path.exists(self.log):
                os.unlink(self.log)
            if os.path.exists(self.out):
                os.unlink(self.out)
            env = dict(self.env, ANTHROPIC_API_KEY="sk-test-a", OPENAI_API_KEY="sk-test-o")
            self.sh(*self.base("run", client), "--bun-bin", self.stub, "--cases", self.cases, "--out", self.out,
                    "--model", "m-test", "--limit", "1", "--arm", "listed", *extra, env=env)
            c = self.calls()
            self.assertEqual(len(c), 1, client)
            got[client] = c[0]
        return got

    def test_default_strips_anthropic_only(self):
        for client, c in self.run_with().items():
            self.assertFalse(c["anthropic"], client)
            self.assertTrue(c["openai"], client)

    def test_keep_api_key(self):
        for client, c in self.run_with("--keep-api-key").items():
            self.assertTrue(c["anthropic"], client)
            self.assertTrue(c["openai"], client)


class ConfigAndJson(Base):
    def test_config_dir_supplies_default_overrides(self):
        # no --overrides: skillOverrides come from <config-dir>/settings.json, which is only read
        cfg = os.path.join(self.tmp.name, "cfg")
        os.makedirs(cfg)
        code, _o, err = self.sh("build", "--client", "omp", "--arms-root", self.root, "--omp-bin", self.stub,
                                "--skill-roots", self.tmp.name, "--config-dir", cfg)
        self.assertEqual(code, 3, err)  # cfg/settings.json missing: named in the message
        self.assertIn(os.path.join(cfg, "settings.json"), err)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".claude")))

    def test_quiet_drops_progress(self):
        a = ["--cases", self.cases, "--out", self.out, "--model", "m-test"]
        _c, _o, err = self.sh(*self.base("run"), *a)
        self.assertIn("runs to do", err)
        os.unlink(self.out)
        _c, _o, err = self.sh(*self.base("run"), *a, "--quiet")
        self.assertNotIn("runs to do", err)
        self.assertNotIn("[1/", err)


class CheckJson(unittest.TestCase):
    """check --json and cdiet parity, on the codex fixture (stub codex/bun, temp HOME)."""

    def setUp(self):
        trc.EndToEnd.setUp(self)
        self.env = dict(os.environ, HOME=os.path.join(self.tmp.name, "home"),
                        CLAUDE_CONFIG_DIR=os.path.join(self.tmp.name, "claude"))

    def tearDown(self):
        trc.EndToEnd.tearDown(self)

    def sh(self, script, *args):
        p = subprocess.run([sys.executable, script] + list(args), env=self.env, capture_output=True,
                           text=True, timeout=120)
        return p.returncode, p.stdout, p.stderr

    def test_check_json_and_cdiet_parity(self):
        self.assertEqual(self.sh(SCRIPT, "build", *self.common)[0], 0)
        code, out, err = self.sh(SCRIPT, "check", "--json", *self.common)
        self.assertEqual(code, 0, err)
        d = json.loads(out)
        self.assertEqual(d["command"], "ab client check")
        self.assertEqual(d["client"], "codex")
        self.assertTrue(d["ok"])
        self.assertEqual([a["arm"] for a in d["arms"]], ["listed", "index", "hidden"])
        a0 = d["arms"][0]
        self.assertEqual(a0["catalog"], a0["expected"])
        self.assertTrue(all(c["ok"] for c in a0["checks"]))
        # text mode unchanged
        code, text, _e = self.sh(SCRIPT, "check", *self.common)
        self.assertIn("listed  catalog=3 (+1 system) expected=3", text)
        # cdiet gives the same exit code and stdout
        c2, o2, _e2 = self.sh(CDIET, "ab", "client", "check", "--json", *self.common)
        self.assertEqual((c2, o2), (0, out))

    def test_check_json_failing_arm_exits_1(self):
        self.assertEqual(self.sh(SCRIPT, "build", *self.common)[0], 0)
        with open(os.path.join(self.root, "hidden", "AGENTS.md"), "a") as fh:
            fh.write("\nOther skills (not listed above). read /x/<name>/SKILL.md first: deploy.\n")
        code, out, _e = self.sh(SCRIPT, "check", "--json", *self.common)
        self.assertEqual(code, 1)
        d = json.loads(out)
        self.assertFalse(d["ok"])
        bad = [c["label"] for c in d["arms"][2]["checks"] if not c["ok"]]
        self.assertEqual(bad, ["index paragraph absent"])


if __name__ == "__main__":
    unittest.main()
