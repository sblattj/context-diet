"""CLI contract for tools/artifacts.sh and tools/publish-artifact.sh (bash scripts, also run via ./cdiet).

No model call and no real tmux: publish is only run with --dry-run, error paths, or a stub tmux on PATH."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ART = os.path.join(ROOT, "tools", "artifacts.sh")
PUB = os.path.join(ROOT, "tools", "publish-artifact.sh")
CDIET = os.path.join(ROOT, "cdiet")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfg = os.path.join(self.tmp, "claude")
        os.makedirs(self.cfg)
        self.settings = os.path.join(self.cfg, "settings.json")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, **extra):
        e = {k: v for k, v in os.environ.items()
             if k not in ("CLAUDE_SETTINGS", "CLAUDE_CODE_DISABLE_ARTIFACT", "ANTHROPIC_API_KEY",
                          "CLAUDE_CONFIG_DIR")}
        e.update(HOME=self.tmp, CLAUDE_CONFIG_DIR=self.cfg, PUBLISH_LOG=os.path.join(self.tmp, "p.log"))
        # Safety: a real tmux/claude must never start from a test. A refusing tmux stub is always first on PATH.
        guard = os.path.join(self.tmp, "guard")
        os.makedirs(guard, exist_ok=True)
        for name in ("tmux", "claude"):
            gp = os.path.join(guard, name)
            if not os.path.exists(gp):
                with open(gp, "w") as f:
                    f.write("#!/bin/sh\nexit 1\n")
                os.chmod(gp, 0o755)
        e["PATH"] = guard + os.pathsep + e["PATH"]
        e.update(extra)
        if "PATH" in extra and extra["PATH"] != e["PATH"]:
            e["PATH"] = extra["PATH"]
        return e

    def write_settings(self, obj):
        with open(self.settings, "w") as f:
            json.dump(obj, f)

    def sh(self, script, args, **extra):
        return subprocess.run(["/bin/bash", script] + args, env=self.env(**extra), capture_output=True,
                              text=True, timeout=60)

    def cdiet(self, args, **extra):
        return subprocess.run([sys.executable, CDIET] + args, env=self.env(**extra),
                              capture_output=True, text=True, timeout=60)


class ArtifactStatus(Base):
    def test_clean_exit0_and_json(self):
        self.write_settings({"model": "x"})
        r = self.sh(ART, ["status", "--json"], CLAUDE_CODE_DISABLE_ARTIFACT="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(d["command"], "artifact status")
        self.assertEqual(d["settings"], self.settings)
        self.assertEqual(d["settings_keys"], [])
        self.assertEqual(d["env_disable_artifact"], "1")
        self.assertIs(d["clean"], True)

    def test_blocking_key_exit1(self):
        self.write_settings({"enableArtifact": False, "env": {"CLAUDE_CODE_DISABLE_ARTIFACT": "1"}})
        r = self.sh(ART, ["status", "--json"], CLAUDE_CODE_DISABLE_ARTIFACT="1")
        self.assertEqual(r.returncode, 1)
        d = json.loads(r.stdout)
        self.assertEqual(d["settings_keys"], ["enableArtifact", "env.CLAUDE_CODE_DISABLE_ARTIFACT"])
        self.assertIs(d["clean"], False)

    def test_env_unset_exit1_and_null(self):
        self.write_settings({})
        r = self.sh(ART, ["status", "--json"])
        self.assertEqual(r.returncode, 1)
        d = json.loads(r.stdout)
        self.assertIsNone(d["env_disable_artifact"])
        self.assertIs(d["clean"], False)

    def test_text_output_kept(self):
        self.write_settings({})
        r = self.sh(ART, ["status"], CLAUDE_CODE_DISABLE_ARTIFACT="1")
        self.assertIn("settings.json: clean", r.stdout)
        self.assertIn("CLAUDE_CODE_DISABLE_ARTIFACT=1", r.stdout)

    def test_config_dir_flag(self):
        other = os.path.join(self.tmp, "other")
        os.makedirs(other)
        with open(os.path.join(other, "settings.json"), "w") as f:
            json.dump({"disableArtifact": True}, f)
        r = self.sh(ART, ["status", "--json", "--config-dir", other])
        d = json.loads(r.stdout)
        self.assertEqual(d["settings"], os.path.join(other, "settings.json"))
        self.assertEqual(d["settings_keys"], ["disableArtifact"])

    def test_claude_settings_env_still_wins(self):
        alt = os.path.join(self.tmp, "alt.json")
        with open(alt, "w") as f:
            json.dump({}, f)
        r = self.sh(ART, ["status", "--json", "--config-dir", self.cfg], CLAUDE_SETTINGS=alt)
        self.assertEqual(json.loads(r.stdout)["settings"], alt)

    def test_quiet_drops_text(self):
        self.write_settings({})
        r = self.sh(ART, ["status", "--quiet"], CLAUDE_CODE_DISABLE_ARTIFACT="1")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.strip(), "")

    def test_usage_errors_exit2(self):
        for args in (["bogus"], ["status", "--nope"], ["fix", "--json"], ["status", "--dry-run"]):
            r = self.sh(ART, args)
            self.assertEqual(r.returncode, 2, (args, r.stdout, r.stderr))

    def test_help_exit0(self):
        for args in (["-h"], ["--help"], ["status", "--help"]):
            r = self.sh(ART, args)
            self.assertEqual(r.returncode, 0)
            self.assertIn("Usage", r.stdout)

    def test_cdiet_matches_script(self):
        self.write_settings({"enableArtifact": True})
        a = self.sh(ART, ["status", "--json"])
        b = self.cdiet(["artifact", "status", "--json"])
        self.assertEqual(a.returncode, b.returncode)
        self.assertEqual(a.stdout, b.stdout)
        self.assertEqual(b.returncode, 1)


class ArtifactFix(Base):
    def test_fix_removes_keys_and_backs_up(self):
        self.write_settings({"enableArtifact": False, "disableArtifact": True, "model": "m",
                             "env": {"CLAUDE_CODE_DISABLE_ARTIFACT": "1", "KEEP": "1"}})
        r = self.sh(ART, ["fix"])
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.settings) as f:
            s = json.load(f)
        self.assertEqual(s, {"model": "m", "env": {"KEEP": "1"}})
        self.assertTrue([n for n in os.listdir(self.cfg) if n.startswith("settings.json.bak.")])

    def test_fix_dry_run_writes_nothing(self):
        self.write_settings({"enableArtifact": False})
        before = open(self.settings).read()
        r = self.sh(ART, ["fix", "--dry-run"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("enableArtifact", r.stdout)
        self.assertEqual(open(self.settings).read(), before)
        self.assertEqual(os.listdir(self.cfg), ["settings.json"])

    def test_fix_missing_settings_exit3(self):
        r = self.sh(ART, ["fix"])
        self.assertEqual(r.returncode, 3)
        self.assertIn("settings.json", r.stderr)

    def test_fix_config_dir_and_quiet(self):
        self.write_settings({"disableArtifact": True})
        other = os.path.join(self.tmp, "o2")
        os.makedirs(other)
        with open(os.path.join(other, "settings.json"), "w") as f:
            json.dump({"enableArtifact": True}, f)
        r = self.sh(ART, ["fix", "--config-dir", other, "--quiet"])
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.strip(), "")
        self.assertEqual(json.load(open(os.path.join(other, "settings.json"))), {})
        self.assertEqual(json.load(open(self.settings)), {"disableArtifact": True})

    def test_cdiet_fix_missing_exit3(self):
        r = self.cdiet(["artifact", "fix"])
        self.assertEqual(r.returncode, 3)


class Publish(Base):
    def setUp(self):
        super().setUp()
        self.page = os.path.join(self.tmp, "page.html")
        with open(self.page, "w") as f:
            f.write("<p>hi</p>")

    def stub_tmux(self, body):
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir, exist_ok=True)
        p = os.path.join(bindir, "tmux")
        with open(p, "w") as f:
            f.write("#!/bin/sh\n" + body + "\n")
        os.chmod(p, 0o755)
        return bindir + os.pathsep + self.env()["PATH"]

    def test_model_required_exit2(self):
        r = self.sh(PUB, [self.page, "--dry-run"])
        self.assertEqual(r.returncode, 2)
        self.assertIn("--model", r.stderr)

    def test_bare_haiku_refused(self):
        r = self.sh(PUB, [self.page, "--model", "haiku", "--dry-run"])
        self.assertEqual(r.returncode, 2)
        self.assertIn("haiku", r.stderr)

    def test_dry_run_prints_command_no_tmux(self):
        path = self.stub_tmux("echo TMUX-CALLED >> %s/tmux.called; exit 1" % self.tmp)
        r = self.sh(PUB, [self.page, "--model", "some-model-1", "--dry-run"], PATH=path,
                    ANTHROPIC_API_KEY="k")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("claude", r.stdout)
        self.assertIn("--model some-model-1", r.stdout)
        self.assertIn("ANTHROPIC_API_KEY", r.stdout)  # stripped by default
        self.assertNotIn("TMUX-CALLED", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "tmux.called")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "p.log")))

    def test_keep_api_key_not_stripped(self):
        r = self.sh(PUB, [self.page, "--model", "m1", "--dry-run", "--keep-api-key"])
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("ANTHROPIC_API_KEY", r.stdout)

    def test_url_positional_in_prompt(self):
        r = self.sh(PUB, [self.page, "https://claude.ai/artifact/abc", "--model", "m1", "--dry-run"])
        self.assertEqual(r.returncode, 0)
        self.assertIn("https://claude.ai/artifact/abc", r.stdout)

    def test_timeout_deprecated_alias(self):
        r = self.sh(PUB, [self.page, "--model", "m1", "--timeout", "30", "--dry-run"])
        self.assertEqual(r.returncode, 0)
        self.assertIn("note: --timeout is deprecated; use --deadline", r.stderr)
        r = self.sh(PUB, [self.page, "--model", "m1", "--timeout", "30", "--dry-run", "--quiet"])
        self.assertNotIn("deprecated", r.stderr)

    def test_deadline_no_note(self):
        r = self.sh(PUB, [self.page, "--model", "m1", "--deadline", "30", "--dry-run"])
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stderr, "")

    def test_bad_deadline_exit2(self):
        r = self.sh(PUB, [self.page, "--model", "m1", "--deadline", "soon", "--dry-run"])
        self.assertEqual(r.returncode, 2)

    def test_usage_errors_exit2(self):
        for args in ([], ["--model", "m1"], [self.page, "--model", "m1", "--bogus"],
                     [os.path.join(self.tmp, "nope.html"), "--model", "m1"],
                     [self.page, "u", "extra", "--model", "m1"]):
            r = self.sh(PUB, args)
            self.assertEqual(r.returncode, 2, (args, r.stderr))

    def test_quote_in_url_exit2(self):
        r = self.sh(PUB, [self.page, "http://x/'y", "--model", "m1", "--dry-run"])
        self.assertEqual(r.returncode, 2)

    def test_help_exit0(self):
        r = self.sh(PUB, ["--help"])
        self.assertEqual(r.returncode, 0)
        self.assertIn("--model", r.stdout)
        self.assertIn("--deadline", r.stdout)

    def test_config_dir_in_dry_run(self):
        r = self.sh(PUB, [self.page, "--model", "m1", "--dry-run", "--config-dir", "/tmp/cfgx"])
        self.assertEqual(r.returncode, 0)
        self.assertIn("CLAUDE_CONFIG_DIR=/tmp/cfgx", r.stdout)

    def test_no_tmux_exit3(self):
        bindir = os.path.join(self.tmp, "nobin")
        os.makedirs(bindir)
        for n in ("dirname", "basename", "date", "sed", "env", "mktemp", "cat"):
            os.symlink(shutil.which(n), os.path.join(bindir, n))
        r = self.sh(PUB, [self.page, "--model", "m1"], PATH=bindir)
        self.assertEqual(r.returncode, 3)
        self.assertIn("tmux", r.stderr)

    def test_tmux_failed_exit3(self):
        path = self.stub_tmux("exit 1")
        r = self.sh(PUB, [self.page, "--model", "m1"], PATH=path)
        self.assertEqual(r.returncode, 3)
        self.assertIn("tmux failed", r.stderr)

    def test_no_url_before_deadline_exit3(self):
        path = self.stub_tmux("case \"$*\" in *capture-pane*) echo pane;; esac; exit 0")
        r = self.sh(PUB, [self.page, "--model", "m1", "--deadline", "2"], PATH=path)
        self.assertEqual(r.returncode, 3)
        self.assertIn("timeout after 2s", r.stderr)

    def test_cdiet_matches_script(self):
        args = [self.page, "--model", "m1", "--dry-run"]
        a = self.sh(PUB, args)
        b = self.cdiet(["artifact", "publish"] + args)
        self.assertEqual(a.returncode, b.returncode)
        norm = lambda t: re.sub(r"pubart-\d+-\d+", "TAG", t)
        self.assertEqual(norm(a.stdout), norm(b.stdout))
        self.assertEqual(self.cdiet(["artifact", "publish", self.page]).returncode, 2)


if __name__ == "__main__":
    unittest.main()
