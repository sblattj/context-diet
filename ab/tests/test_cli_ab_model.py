"""cdiet ab model commands (filter, synth, run, quick, suite): --dry-run, --quiet, --keep-api-key,
--config-dir, the missing-claude exit 3 and the unified exit codes. Subprocess runs, stub claude only."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest

import helpers  # noqa: F401  (puts ab/ on sys.path)

AB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(AB)
LIB = os.path.join(ROOT, "lib")
M = "test-model-1"
SCRIPTS = ("filter", "synth", "run", "quick_ab", "suite")
CDIET_NAME = {"filter": "filter", "synth": "synth", "run": "run", "quick_ab": "quick", "suite": "suite"}


def write(path, text, mode=None):
    with open(path, "w") as fh:
        fh.write(text)
    if mode:
        os.chmod(path, mode)
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.t = self._tmp.name
        self.marker = os.path.join(self.t, "MARKER")
        self.marker_bin = write(os.path.join(self.t, "marker-claude"),
                                "#!/bin/sh\ntouch '%s'\nexit 1\n" % self.marker, 0o755)
        self.fake = helpers.make_fake_bin(os.path.join(self._mk("fakebin")))
        self.log = os.path.join(self.t, "calls.log")
        self.cases = os.path.join(self.t, "cases.jsonl")
        rows = [{"id": "d%d" % i, "prompt": "please deploy thing %d" % i, "label": "positive",
                 "skills": ["deploy"]} for i in range(2)]
        rows.append({"id": "n0", "prompt": "rename a variable", "label": "negative", "skills": ["none"]})
        helpers.write_jsonl(self.cases, rows)
        self.arms = self._mk("arms")
        for n in ("a", "b"):
            write(os.path.join(self.arms, n + ".json"), json.dumps({"skillOverrides": {}}))
        self.skills = self._mk("skills/deploy")
        write(os.path.join(self.skills, "SKILL.md"), "---\nname: deploy\ndescription: ship it\n---\nbody\n")
        self.prompts = write(os.path.join(self.t, "p.tsv"), "deploy\tplease deploy thing 1\ndeploy\tdeploy now\n")
        self.ws = self._mk("ws/.claude/skills/deploy")
        write(os.path.join(self.ws, "SKILL.md"), "---\nname: deploy\ndescription: ship\n---\nx\n")
        self.ws = os.path.join(self.t, "ws")

    def tearDown(self):
        self._tmp.cleanup()

    def _mk(self, rel):
        p = os.path.join(self.t, rel)
        os.makedirs(p, exist_ok=True)
        return p

    def env(self, **extra):
        e = dict(os.environ, HOME=self.t, CLAUDE_CONFIG_DIR=os.path.join(self.t, "claude"),
                 FAKE_CLAUDE_LOG=self.log, ANTHROPIC_API_KEY="sk-test-not-real")
        e.update(extra)
        return e

    def go(self, script, argv, env=None, cdiet=False):
        if cdiet:
            cmd = [sys.executable, os.path.join(ROOT, "cdiet"), "ab", CDIET_NAME[script]]
        else:
            cmd = [sys.executable, os.path.join(AB, script + ".py")]
        return subprocess.run(cmd + argv, capture_output=True, text=True, timeout=120, env=env or self.env())

    def argv(self, script, binary=None, *extra):
        b = ["--claude-bin", binary or self.fake]
        out = os.path.join(self.t, "out-" + script)
        if script == "filter":
            a = [self.cases, "--out", out + ".jsonl", "--model", M]
        elif script == "synth":
            a = [self.cases, "--skills-dir", self.skills, "--model", M]
        elif script == "run":
            a = ["--cases", self.cases, "--arms", os.path.join(self.arms, "a.json"),
                 os.path.join(self.arms, "b.json"), "--out", out + ".jsonl", "--reps", "2", "--model", M]
        elif script == "quick_ab":
            a = ["--prompts", self.prompts, "--a", os.path.join(self.arms, "a.json"),
                 "--b", os.path.join(self.arms, "b.json"), "--reps", "3", "--model", M]
        else:
            a = ["--workspace", self.ws, "--cases", self.cases, "--out", out, "--model", M, "--reps", "1"]
        return a + b + list(extra)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as fh:
            return [json.loads(x) for x in fh if x.strip()]


class ModelArgTests(unittest.TestCase):
    def test_claude_model_arg_is_the_cli_one(self):
        sys.path.insert(0, LIB)
        import cli
        import _claude
        self.assertIs(_claude.model_arg, cli.model_arg)


class DryRunTests(Base):
    EXPECT = {"filter": 2, "synth": 1, "run": 3 * 2 * 2, "quick_ab": 2 * 2 * 3, "suite": 3 * 2 * 1}

    def test_dry_run_spawns_nothing_and_plans(self):
        for s in SCRIPTS:
            more = ["--min-positives", "3"] if s == "synth" else []
            r = self.go(s, self.argv(s, self.marker_bin, "--dry-run", *more))
            self.assertEqual(r.returncode, 0, (s, r.stderr))
            self.assertFalse(os.path.exists(self.marker), "%s ran claude under --dry-run" % s)
            self.assertIn("planned model calls = %d" % self.EXPECT[s], r.stdout, s)
            self.assertIn("first call: %s -p" % self.marker_bin, r.stdout, s)
            self.assertIn("--model " + M, r.stdout, s)

    def test_dry_run_with_a_missing_binary_is_fine(self):
        for s in SCRIPTS:
            r = self.go(s, self.argv(s, "/nonexistent/claude", "--dry-run"))
            self.assertEqual(r.returncode, 0, (s, r.stderr))

    def test_run_dry_run_writes_no_results(self):
        self.go("run", self.argv("run", self.marker_bin, "--dry-run"))
        self.assertFalse(os.path.exists(os.path.join(self.t, "out-run.jsonl")))

    def test_filter_selftest_dry_run(self):
        r = self.go("filter", ["--selftest", "--model", M, "--claude-bin", self.marker_bin, "--dry-run"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(self.marker))
        self.assertIn("planned model calls = 1", r.stdout)

    def test_cdiet_matches_the_script_path(self):
        for s in SCRIPTS:
            argv = self.argv(s, self.marker_bin, "--dry-run", *(["--min-positives", "3"] if s == "synth" else []))
            old, new = self.go(s, argv), self.go(s, argv, cdiet=True)
            self.assertEqual((new.returncode, new.stdout), (old.returncode, old.stdout), s)


class MissingBinaryTests(Base):
    def test_missing_claude_is_exit_3_before_any_work(self):
        for s in SCRIPTS:
            r = self.go(s, self.argv(s, "/nonexistent/claude"))
            self.assertEqual(r.returncode, 3, (s, r.stderr))
            self.assertIn("claude", r.stderr, s)
        self.assertFalse(os.path.exists(os.path.join(self.t, "out-run.jsonl")))
        self.assertFalse(os.path.exists(os.path.join(self.t, "out-suite")))

    def test_selftest_without_binary(self):
        r = self.go("filter", ["--selftest", "--model", M, "--claude-bin", "/nonexistent/claude"])
        self.assertEqual(r.returncode, 3, r.stderr)

    def test_cdiet_same_code(self):
        r = self.go("run", self.argv("run", "/nonexistent/claude"), cdiet=True)
        self.assertEqual(r.returncode, 3, r.stderr)


class ExitCodeTests(Base):
    def test_suite_refused_paths_are_usage(self):
        r = self.go("suite", self.argv("suite", None, "--refuse", self.ws, "--dry-run"))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("refusing", r.stderr)
        argv = self.argv("suite", None, "--dry-run")
        argv[argv.index("--out") + 1] = os.path.join(self.ws, "out")
        self.assertEqual(self.go("suite", argv).returncode, 2)

    def test_suite_arm_build_failure_is_env(self):
        out = os.path.join(self.t, "out-suite")
        os.makedirs(os.path.join(out, "arms", "slim.json"))  # copying onto a directory fails
        slim = write(os.path.join(self.t, "slim.json"), json.dumps({"skillOverrides": {}}))
        r = self.go("suite", self.argv("suite", None, "--arm", "baseline," + slim, "--dry-run"))
        self.assertEqual(r.returncode, 3, r.stderr)

    def test_suite_run_failure_is_env(self):
        import contextlib
        import io
        from unittest import mock
        import run
        import suite
        argv = self.argv("suite", None, "--arm", "baseline")
        with mock.patch.object(run, "main", return_value=1), \
                contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(suite.main(argv), 3)

    def test_suite_error_rate_over_cap_is_findings(self):
        r = self.go("suite", self.argv("suite", self.marker_bin, "--workers", "1", "--arm", "baseline"))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("error rate over", r.stderr)

    def test_quick_errored_runs_are_findings(self):
        r = self.go("quick_ab", self.argv("quick_ab", self.marker_bin, "--reps", "1"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("errored runs", r.stdout)

    def test_quick_bad_prompts_line_is_usage(self):
        write(self.prompts, "no tab on this line\n")
        r = self.go("quick_ab", self.argv("quick_ab", self.fake))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("skill<TAB>prompt", r.stderr)

    def test_run_with_errors_stays_1(self):
        r = self.go("run", self.argv("run", self.marker_bin, "--reps", "1", "--workers", "1"))
        self.assertEqual(r.returncode, 1, r.stderr)

    def test_selftest_failure_stays_1(self):
        for s in ("filter", "synth"):
            r = self.go(s, ["--selftest", "--model", M, "--claude-bin", self.fake],
                        env=self.env(FAKE_JUDGE="bad", FAKE_SYNTH="short"))
            self.assertEqual(r.returncode, 1, (s, r.stderr))


class QuietTests(Base):
    def test_quiet_drops_notes_not_errors(self):
        for s, marker in (("run", "runs to do"), ("filter", "batch 0"), ("synth", "appended")):
            base = self.argv(s, None, "--no-selftest") if s != "run" else self.argv(s)
            loud = self.go(s, base)
            self.assertIn(marker, loud.stderr, s)
            # fresh outputs for the quiet run
            p = os.path.join(self.t, "out-run.jsonl")
            if os.path.exists(p):
                os.remove(p)
            q = self.go(s, base + ["--quiet"])
            self.assertEqual(q.returncode, loud.returncode, (s, q.stderr))
            self.assertNotIn(marker, q.stderr, s)

    def test_quiet_keeps_errors(self):
        r = self.go("run", self.argv("run", "/nonexistent/claude", "--quiet"))
        self.assertEqual(r.returncode, 3)
        self.assertTrue(r.stderr.strip())

    def test_suite_quiet(self):
        r = self.go("suite", self.argv("suite", None, "--dry-run", "--quiet"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr.strip(), "")


class KeyAndConfigTests(Base):
    def test_suite_keep_api_key_reaches_run(self):
        self.go("suite", self.argv("suite", None, "--arm", "baseline"))
        c = self.calls()
        self.assertTrue(c)
        self.assertFalse(any(x["has_key"] for x in c), "key stripped by default")
        os.remove(self.log)
        self.go("suite", self.argv("suite", None, "--arm", "baseline", "--keep-api-key",
                                      "--out", os.path.join(self.t, "out-suite-2")), env=self.env())
        c = self.calls()
        self.assertTrue(c)
        self.assertTrue(all(x["has_key"] for x in c))

    def test_config_dir_reaches_the_child(self):
        seen = os.path.join(self.t, "seen")
        stub = write(os.path.join(self.t, "env-claude"),
                     "#!/bin/sh\necho \"$CLAUDE_CONFIG_DIR\" >> '%s'\n"
                     "echo '{\"type\":\"result\",\"is_error\":false,\"num_turns\":1}'\n" % seen, 0o755)
        cfg = os.path.join(self.t, "other-config")
        r = self.go("quick_ab", self.argv("quick_ab", stub, "--reps", "1", "--config-dir", cfg))
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(seen) as fh:
            self.assertEqual({x.strip() for x in fh}, {cfg})

    def test_deadline_must_be_positive(self):
        for s in SCRIPTS:
            r = self.go(s, self.argv(s, None, "--deadline", "0"))
            self.assertEqual(r.returncode, 2, (s, r.stderr))


if __name__ == "__main__":
    unittest.main()
