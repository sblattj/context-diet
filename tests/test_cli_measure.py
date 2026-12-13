"""CLI contract for the measure group: exit codes, shared flags, deprecated aliases, dry runs.

Every case runs the script as a subprocess with a temp HOME / config dir and either --dry-run
or a stub binary on a temp PATH. No model is ever called.
"""
import json
import os
import shutil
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
from test_codex_start import rollout  # noqa: E402

PY = sys.executable
NOW = "2026-02-01T00:00:00+00:00"


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="cdm-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.cfg = os.path.join(self.tmp, "cfg")
        self.work = os.path.join(self.tmp, "work", "proj")
        os.makedirs(self.home)
        os.makedirs(self.work)

    def env(self, **kw):
        e = dict(os.environ, HOME=self.home, CLAUDE_CONFIG_DIR=self.cfg,
                 CODEX_HOME=os.path.join(self.tmp, "codex-none"))
        e.pop("ANTHROPIC_API_KEY", None)
        # Safety: a real tmux / claude / kiro-cli must never start from a test. Refusing
        # stubs go first on PATH (a test that wants its own stubs passes PATH explicitly).
        guard = os.path.join(self.tmp, "guard-bin")
        if not os.path.isdir(guard):
            os.makedirs(guard)
            for name in ("tmux", "claude", "kiro-cli"):
                stub = os.path.join(guard, name)
                with open(stub, "w") as f:
                    f.write("#!/bin/sh\necho 'test guard: refusing to run %s' >&2\nexit 97\n" % name)
                os.chmod(stub, 0o755)
        e["PATH"] = guard + os.pathsep + e.get("PATH", "")
        e.update(kw)
        return e

    def run_py(self, script, *args, cwd=None, env=None, via_cdiet=None):
        if via_cdiet:
            cmd = [PY, os.path.join(ROOT, "cdiet")] + via_cdiet + list(args)
        else:
            cmd = [PY, os.path.join(ROOT, script)] + list(args)
        return subprocess.run(cmd, cwd=cwd or self.work, env=env or self.env(),
                              capture_output=True, text=True, timeout=60)

    def run_sh(self, script, *args, env=None, cwd=None):
        return subprocess.run(["/bin/bash", os.path.join(ROOT, script)] + list(args),
                              cwd=cwd or self.work, env=env or self.env(),
                              capture_output=True, text=True, timeout=60)


def ev_user(text, ts, entrypoint="cli"):
    return {"type": "user", "entrypoint": entrypoint, "timestamp": ts,
            "message": {"role": "user", "content": text}}


def ev_asst(n):
    return {"type": "assistant", "message": {"model": "m", "usage": {"input_tokens": n}}}


class ClaudeMeasure(Case):
    S = "measure/start_tokens.py"

    def setUp(self):
        super().setUp()
        d = os.path.join(self.cfg, "projects", ccpaths.project_slug(self.work))
        fx.write_jsonl(os.path.join(d, "recent.jsonl"), [ev_user("hi", "2026-01-30T10:00:00Z"), ev_asst(1000)])
        fx.write_jsonl(os.path.join(d, "old.jsonl"), [ev_user("hey", "2026-01-01T10:00:00Z"), ev_asst(2000)])
        fx.write_jsonl(os.path.join(d, "headless.jsonl"),
                       [ev_user("p", "2026-01-31T10:00:00Z", "sdk-cli"), ev_asst(500)])
        self.sessdir = d

    def starts(self, *args, **kw):
        p = self.run_py(self.S, *args, "--json", **kw)
        self.assertEqual(p.returncode, 0, p.stderr)
        rows = json.loads(p.stdout)
        self.assertIsInstance(rows, list)  # the list shape is kept
        return sorted(r["start"] for r in rows)

    def test_since_filters_by_session_start(self):
        self.assertEqual(self.starts(), [1000, 2000])
        self.assertEqual(self.starts("--since", "5", "--now", NOW), [1000])
        self.assertEqual(self.starts("--since", "40", "--now", NOW), [1000, 2000])

    def test_since_beats_the_last_cap(self):
        self.assertEqual(self.starts("--since", "40", "--now", NOW, "--last", "1"), [1000])

    def test_include_headless_is_a_deprecated_alias(self):
        p = self.run_py(self.S, "--include-headless", "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("--include-headless is deprecated; use --all-entrypoints", p.stderr)
        self.assertEqual(sorted(r["start"] for r in json.loads(p.stdout)), [500, 1000, 2000])
        q = self.run_py(self.S, "--quiet", "--include-headless", "--json")  # --quiet must come first (parse order)
        self.assertNotIn("deprecated", q.stderr)

    def test_config_dir_flag(self):
        other = os.path.join(self.tmp, "elsewhere")
        shutil.copytree(self.cfg, other)
        shutil.rmtree(self.cfg)
        self.assertEqual(self.starts("--config-dir", other), [1000, 2000])

    def test_missing_scope_is_exit_3(self):
        p = self.run_py(self.S, cwd=self.tmp)
        self.assertEqual(p.returncode, 3)
        self.assertIn("--all-projects", p.stderr)
        self.assertEqual(self.run_py(self.S, "--dir", os.path.join(self.tmp, "nope")).returncode, 3)

    def test_usage_is_exit_2(self):
        self.assertEqual(self.run_py(self.S, "--bogus").returncode, 2)
        self.assertEqual(self.run_py(self.S, "--now", "yesterday").returncode, 2)

    def test_cdiet_matches_old_path(self):
        a = self.run_py(self.S, "--json")
        b = self.run_py(None, "--json", via_cdiet=["measure", "claude"])
        self.assertEqual((a.returncode, a.stdout), (b.returncode, b.stdout))
        a = self.run_py(self.S, cwd=self.tmp)
        b = self.run_py(None, cwd=self.tmp, via_cdiet=["measure", "claude"])
        self.assertEqual((a.returncode, b.returncode), (3, 3))


class CodexMeasure(Case):
    S = "measure/codex_start.py"

    def setUp(self):
        super().setUp()
        self.ch = os.path.join(self.tmp, "codex")
        rollout(os.path.join(self.ch, "sessions", "2026", "01", "30", "rollout-2026-01-30T10-00-00-a.jsonl"),
                timestamp="2026-01-30T10:00:00.000Z", cwd=self.work)
        rollout(os.path.join(self.ch, "sessions", "2026", "01", "01", "rollout-2026-01-01T10-00-00-b.jsonl"),
                timestamp="2026-01-01T10:00:00.000Z", cwd=self.work)

    def sessions(self, *args):
        p = self.run_py(self.S, *args, "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        d = json.loads(p.stdout)
        self.assertEqual(d["command"], "measure codex")
        return d["sessions"]

    def test_config_dir_and_deprecated_codex_home(self):
        self.assertEqual(len(self.sessions("--config-dir", self.ch)), 2)
        p = self.run_py(self.S, "--codex-home", self.ch, "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("--codex-home is deprecated; use --config-dir", p.stderr)
        self.assertEqual(len(json.loads(p.stdout)["sessions"]), 2)
        q = self.run_py(self.S, "--quiet", "--codex-home", self.ch, "--json")
        self.assertNotIn("deprecated", q.stderr)

    def test_codex_home_env_still_works(self):
        p = self.run_py(self.S, "--json", env=self.env(CODEX_HOME=self.ch))
        self.assertEqual(len(json.loads(p.stdout)["sessions"]), 2)

    def test_since(self):
        self.assertEqual(len(self.sessions("--config-dir", self.ch, "--since", "5", "--now", NOW)), 1)
        self.assertEqual(len(self.sessions("--config-dir", self.ch, "--since", "40", "--now", NOW)), 2)
        self.assertEqual(len(self.sessions("--config-dir", self.ch, "--since", "40", "--now", NOW, "--last", "1")), 1)

    def test_no_rollouts_is_exit_3(self):
        p = self.run_py(self.S, "--config-dir", os.path.join(self.tmp, "nope"))
        self.assertEqual(p.returncode, 3)
        self.assertIn("no rollouts", p.stderr)
        self.assertEqual(self.run_py(self.S).returncode, 3)  # CODEX_HOME points nowhere
        p = self.run_py(self.S, "--config-dir", self.ch, "--since", "1", "--now", NOW)
        self.assertEqual(p.returncode, 3)

    def test_usage_is_exit_2(self):
        self.assertEqual(self.run_py(self.S, "--bogus").returncode, 2)
        self.assertEqual(self.run_py(self.S, "--now", "soon").returncode, 2)

    def test_cdiet_matches_old_path(self):
        a = self.run_py(self.S, "--config-dir", self.ch, "--json")
        b = self.run_py(None, "--config-dir", self.ch, "--json", via_cdiet=["measure", "codex"])
        self.assertEqual((a.returncode, a.stdout), (b.returncode, b.stdout))


class KiroMeasure(Case):
    S = "measure/kiro_footprint.py"

    def setUp(self):
        super().setUp()
        self.ws = os.path.join(self.tmp, "ws")
        os.makedirs(os.path.join(self.ws, ".kiro", "steering"))
        with open(os.path.join(self.ws, ".kiro", "steering", "a.md"), "w") as f:
            f.write("a" * 400)
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        stub = os.path.join(self.bin, "kiro-cli")
        with open(stub, "w") as f:
            f.write('#!/bin/sh\necho "$@" > "$STUB_OUT/args"\n'
                    'echo "K=${KIRO_API_KEY:-unset} A=${ANTHROPIC_API_KEY:-unset}" > "$STUB_OUT/keys"\n'
                    'echo \'{"type":"runFinished","data":{"finalText":"ok"}}\'\n')
        os.chmod(stub, 0o755)

    def live_env(self, **kw):
        return self.env(PATH=self.bin + os.pathsep + os.environ["PATH"], STUB_OUT=self.tmp,
                        KIRO_API_KEY="k-secret", ANTHROPIC_API_KEY="a-secret", **kw)

    def test_static_json_has_command_key(self):
        p = self.run_py(self.S, self.ws, "--home", self.home, "--json", "--quiet", "--config-dir", self.home)
        self.assertEqual(p.returncode, 0, p.stderr)
        d = json.loads(p.stdout)
        self.assertEqual(d["command"], "measure kiro")
        self.assertEqual(d["workspace_steering_tokens"], 100)

    def test_live_needs_model(self):
        p = self.run_py(self.S, self.ws, "--live", "--prompt", "q")
        self.assertEqual(p.returncode, 2)
        self.assertIn("--model", p.stderr)
        p = self.run_py(self.S, self.ws, "--live", "--prompt", "q", "--model", "haiku")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(self.run_py(self.S, self.ws, "--live", "--model", "m-1").returncode, 2)  # no prompt

    def test_dry_run_prints_command_and_runs_nothing(self):
        p = self.run_py(self.S, self.ws, "--live", "--prompt", "q", "--model", "m-1", "--dry-run",
                        "--agent", "dev", env=self.live_env())
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("chat --v3 --agent dev --model m-1", p.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "args")))

    def test_dry_run_needs_no_kiro_cli(self):
        p = self.run_py(self.S, self.ws, "--prompt", "q", "--model", "m-1", "--dry-run",
                        env=self.env(PATH="/usr/bin:/bin"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("--model m-1", p.stdout)

    def test_live_without_kiro_is_exit_3(self):
        p = self.run_py(self.S, self.ws, "--live", "--prompt", "q", "--model", "m-1", "--kiro-bin", "kiro-nope-x")
        self.assertEqual(p.returncode, 3)
        self.assertIn("not found", p.stderr)

    def test_live_with_stub_passes_model_and_drops_keys(self):
        p = self.run_py(self.S, self.ws, "--live", "--prompt", "q", "--model", "m-1", "--bare-home",
                        "--deadline", "20", env=self.live_env())
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(os.path.join(self.tmp, "args")) as f:
            self.assertIn("--model m-1", f.read())
        with open(os.path.join(self.tmp, "keys")) as f:
            self.assertEqual(f.read().strip(), "K=unset A=unset")
        p = self.run_py(self.S, self.ws, "--live", "--prompt", "q", "--model", "m-1", "--bare-home",
                        "--keep-api-key", env=self.live_env())
        with open(os.path.join(self.tmp, "keys")) as f:
            self.assertEqual(f.read().strip(), "K=k-secret A=a-secret")

    def test_timeout_is_a_deprecated_alias_of_deadline(self):
        p = self.run_py(self.S, self.ws, "--live", "--prompt", "q", "--model", "m-1", "--bare-home",
                        "--timeout", "20", env=self.live_env())
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("--timeout is deprecated; use --deadline", p.stderr)

    def test_cdiet_matches_old_path(self):
        a = self.run_py(self.S, self.ws, "--home", self.home, "--json")
        b = self.run_py(None, self.ws, "--home", self.home, "--json", via_cdiet=["measure", "kiro"])
        self.assertEqual((a.returncode, a.stdout), (b.returncode, b.stdout))


class AblateCli(Case):
    S = "measure/ablate.sh"

    def stub(self, body=None):
        d = os.path.join(self.tmp, "stubbin")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "claude")
        with open(p, "w") as f:
            f.write(body or '#!/bin/sh\necho "$@" > "$STUB_OUT/args"\n'
                    'echo "CD=${CLAUDE_CONFIG_DIR:-unset} KEY=${ANTHROPIC_API_KEY:-unset}" > "$STUB_OUT/seen"\n'
                    'echo \'{"type":"result","result":"OK","usage":{"input_tokens":1}}\'\n')
        os.chmod(p, 0o755)
        return d

    def senv(self, d, **kw):
        return self.env(PATH=d + os.pathsep + os.environ["PATH"], STUB_OUT=self.tmp,
                        ANTHROPIC_API_KEY="secret", **kw)

    def test_dry_run_prints_plan_and_writes_nothing(self):
        out = os.path.join(self.tmp, "out")
        env = self.env(PATH="/usr/bin:/bin")  # no claude anywhere
        env.pop("CLAUDE_BIN", None)
        p = self.run_sh(self.S, "-m", "m-1", "-v", "baseline,floor", "-n", "2", "-o", out, "--dry-run", env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = [l for l in p.stdout.splitlines() if "claude" in l]
        self.assertEqual(len(lines), 4)
        self.assertIn("--model m-1", lines[0])
        self.assertIn("--tools Bash Read", lines[3])
        self.assertFalse(os.path.exists(out))

    def test_deadline_kills_a_slow_run(self):
        d = self.stub('#!/bin/sh\nsleep 30\n')
        out = os.path.join(self.tmp, "out")
        p = self.run_sh(self.S, "-m", "m-1", "-v", "baseline", "-o", out, "--deadline", "1", env=self.senv(d))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("deadline", p.stderr)
        with open(os.path.join(out, "baseline.jsonl")) as f:
            self.assertTrue(json.loads(f.read())["is_error"])

    def test_bad_deadline_is_usage(self):
        for bad in ("0", "abc", "-3"):
            p = self.run_sh(self.S, "-m", "m-1", "--deadline", bad, "--dry-run")
            self.assertEqual(p.returncode, 2, bad)

    def test_keep_api_key_and_config_dir(self):
        d = self.stub()
        out = os.path.join(self.tmp, "out")
        cd = os.path.join(self.tmp, "cfgdir")
        p = self.run_sh(self.S, "-m", "m-1", "-v", "baseline", "-o", out, "--config-dir", cd, "--keep-api-key",
                        "--quiet", env=self.senv(d))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stderr.strip(), "")  # --quiet
        with open(os.path.join(self.tmp, "seen")) as f:
            self.assertEqual(f.read().strip(), "CD=%s KEY=secret" % cd)
        p = self.run_sh(self.S, "-m", "m-1", "-v", "baseline", "-o", out, "--quiet", env=self.senv(d))
        with open(os.path.join(self.tmp, "seen")) as f:
            self.assertIn("KEY=unset", f.read())

    def test_missing_claude_is_exit_3(self):
        p = self.run_sh(self.S, "-m", "m-1", "-o", os.path.join(self.tmp, "o"),
                        env=self.env(CLAUDE_BIN="claude-nope-x"))
        self.assertEqual(p.returncode, 3)
        self.assertIn("not found", p.stderr)

    def test_unreadable_prompts_file_is_exit_3(self):
        d = self.stub()
        p = self.run_sh(self.S, "-m", "m-1", "-f", os.path.join(self.tmp, "nope.txt"),
                        "-o", os.path.join(self.tmp, "o"), env=self.senv(d))
        self.assertEqual(p.returncode, 3)

    def test_mkdir_failure_is_exit_3(self):
        d = self.stub()
        blocker = os.path.join(self.tmp, "afile")
        open(blocker, "w").close()
        p = self.run_sh(self.S, "-m", "m-1", "-o", os.path.join(blocker, "sub"), env=self.senv(d))
        self.assertEqual(p.returncode, 3)

    def test_mktemp_failure_is_exit_3(self):
        d = self.stub()
        p = self.run_sh(self.S, "-m", "m-1", "-o", os.path.join(self.tmp, "o"),
                        env=self.senv(d, TMPDIR=os.path.join(self.tmp, "no-such-tmp")))
        self.assertEqual(p.returncode, 3)

    def test_usage_is_exit_2(self):
        self.assertEqual(self.run_sh(self.S, "--bogus").returncode, 2)
        self.assertEqual(self.run_sh(self.S, "--dry-run").returncode, 2)  # no model
        self.assertEqual(self.run_sh(self.S, "-m", "haiku", "--dry-run").returncode, 2)

    def test_cdiet_matches_old_path(self):
        a = self.run_sh(self.S, "-m", "m-1", "-v", "baseline", "--dry-run")
        b = self.run_py(None, "-m", "m-1", "-v", "baseline", "--dry-run", via_cdiet=["measure", "ablate"])
        self.assertEqual((a.returncode, a.stdout), (b.returncode, b.stdout))

    def test_ablate_row_accepts_quiet_and_rejects_bad_args(self):
        p = subprocess.run([PY, os.path.join(ROOT, "measure", "ablate_row.py"), "--variant", "v", "--quiet"],
                           input="{}", capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        p = subprocess.run([PY, os.path.join(ROOT, "measure", "ablate_row.py")], input="{}",
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)


class ProbeCli(Case):
    S = "measure/probe-interactive.sh"

    def no_tmux_env(self):
        d = os.path.join(self.tmp, "tools")
        os.makedirs(d)
        for t in ("dirname", "sed", "date", "mkdir", "cat", "grep", "head", "tee", "env", "sleep"):
            src = shutil.which(t)
            if src:
                os.symlink(src, os.path.join(d, t))
        return self.env(PATH=d)

    def test_help(self):
        p = self.run_sh(self.S, "--help")
        self.assertEqual(p.returncode, 0)
        for flag in ("--model", "--deadline", "--keep-api-key", "--dry-run", "--out", "--cwd", "--config-dir", "--quiet"):
            self.assertIn(flag, p.stdout)

    def test_dry_run_prints_sessions_and_starts_nothing(self):
        out = os.path.join(self.tmp, "probe-out")
        env = self.no_tmux_env()  # proves dry-run needs neither tmux nor claude
        p = self.run_sh(self.S, "--model", "m-1", "--dry-run", "--out", out, "--cwd", self.work, "Artifact", "Agent", env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("Artifact", p.stdout)
        self.assertIn("claude --model m-1 --disallowedTools Artifact", p.stdout)
        self.assertIn("--disallowedTools Agent", p.stdout)
        self.assertFalse(os.path.exists(out))

    def test_dry_run_default_tools(self):
        p = self.run_sh(self.S, "--model", "m-1", "--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        for t in ("Artifact", "Workflow", "Agent", "AskUserQuestion"):
            self.assertIn("--disallowedTools %s" % t, p.stdout)

    def test_env_fallbacks_still_apply(self):
        p = self.run_sh(self.S, "--model", "m-1", "--dry-run", env=self.env(PROBE_WAIT="7"))
        self.assertIn("deadline 7", p.stdout)
        p = self.run_sh(self.S, "--model", "m-1", "--dry-run", "--deadline", "9", env=self.env(PROBE_WAIT="7"))
        self.assertIn("deadline 9", p.stdout)

    def test_model_required_and_bare_haiku_refused(self):
        out = os.path.join(self.tmp, "probe-out")
        p = self.run_sh(self.S, "--out", out)
        self.assertEqual(p.returncode, 2)
        self.assertIn("--model", p.stderr)
        self.assertEqual(self.run_sh(self.S, "--model", "haiku", "--dry-run").returncode, 2)
        self.assertEqual(self.run_sh(self.S, "--model", "", "--dry-run").returncode, 2)
        self.assertFalse(os.path.exists(out))

    def test_usage_errors_are_exit_2(self):
        self.assertEqual(self.run_sh(self.S, "--bogus", "--model", "m-1").returncode, 2)
        self.assertEqual(self.run_sh(self.S, "--model", "m-1", "--deadline", "abc", "--dry-run").returncode, 2)
        self.assertEqual(self.run_sh(self.S, "--model", "m-1", "--cwd", os.path.join(self.tmp, "nope"),
                                     "--dry-run").returncode, 2)

    def test_missing_tmux_is_exit_3(self):
        out = os.path.join(self.tmp, "probe-out")
        p = self.run_sh(self.S, "--model", "m-1", "--out", out, "--cwd", self.work, env=self.no_tmux_env())
        self.assertEqual(p.returncode, 3)
        self.assertIn("needs tmux", p.stderr)
        self.assertFalse(os.path.exists(out))

    def test_cdiet_matches_old_path(self):
        a = self.run_sh(self.S, "--model", "m-1", "--dry-run", "Agent")
        b = self.run_py(None, "--model", "m-1", "--dry-run", "Agent", via_cdiet=["measure", "tools"])
        self.assertEqual((a.returncode, a.stdout), (b.returncode, b.stdout))


if __name__ == "__main__":
    unittest.main()
