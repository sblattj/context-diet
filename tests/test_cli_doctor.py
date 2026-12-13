"""cdiet doctor: read-only machine check."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "context_diet", "commands", "doctor.py")
CDIET = os.path.join(ROOT, "cdiet")


def snapshot(top):
    out = {}
    for dp, dns, fns in os.walk(top):
        for n in dns + fns:
            p = os.path.join(dp, n)
            st = os.lstat(p)
            out[p] = (st.st_size, st.st_mtime_ns)
    return out


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        self.cfg = os.path.join(self.home, "claude")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.cfg)
        os.makedirs(self.bin)
        self.base = os.path.join(self.tmp, "base")
        os.makedirs(self.base)
        for n in ("bash", "git", "tmux"):
            real = shutil.which(n)
            if real:
                os.symlink(real, os.path.join(self.base, n))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def stub(self, name):
        p = os.path.join(self.bin, name)
        with open(p, "w") as f:
            f.write("#!/bin/sh\ntouch %s/RAN\nexit 0\n" % self.tmp)
        os.chmod(p, 0o755)

    def run_doc(self, *args, cdiet=False, path=None, env_extra=None):
        env = dict(os.environ, HOME=self.home, CLAUDE_CONFIG_DIR=self.cfg,
                   PATH=path if path is not None else self.bin + os.pathsep + self.base)
        env.pop("CODEX_HOME", None)
        env.pop("CLAUDE_CODE_DISABLE_ARTIFACT", None)
        env.pop("ANTHROPIC_API_KEY", None)
        env.pop("XDG_DATA_HOME", None)
        # The interpreter, not doctor: Apple's system Python caches .pyc files under $HOME/Library.
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.update(env_extra or {})
        cmd = [sys.executable, CDIET, "doctor"] if cdiet else [sys.executable, SCRIPT]
        return subprocess.run(cmd + list(args), capture_output=True, text=True, env=env, cwd=self.tmp)

    def checks(self, r):
        return {c["id"]: c for c in json.loads(r.stdout)["checks"]}

    def fails(self, r):
        # the tree check depends on sibling seats' scripts landing; judge the rest here
        return [c["id"] for c in json.loads(r.stdout)["checks"]
                if c["status"] == "fail" and c["id"] != "tree"]

    def test_tree_reports_missing(self):
        c = self.checks(self.run_doc("--json"))["tree"]
        self.assertIn(c["status"], ("ok", "fail"))
        self.assertEqual(c["status"] == "fail", "missing" in c["detail"])

    def test_clean(self):
        for a in (False, True):
            r = self.run_doc("--json", cdiet=a)
            d = json.loads(r.stdout)
            self.assertEqual(self.fails(r), [])
            self.assertEqual(r.returncode, 1 if d["summary"]["fail"] else 0, r.stderr)
            self.assertEqual(d["command"], "doctor")
            self.assertEqual(set(d["summary"]), {"ok", "warn", "fail", "skip"})
            self.assertEqual(sum(d["summary"].values()), len(d["checks"]))
            for c in d["checks"]:
                self.assertIn(c["status"], ("ok", "warn", "fail", "skip"))

    def test_text(self):
        r = self.run_doc()
        self.assertIn(r.returncode, (0, 1))
        self.assertIn("python", r.stdout)
        self.assertRaises(ValueError, json.loads, r.stdout)

    def test_broken_settings(self):
        with open(os.path.join(self.cfg, "settings.json"), "w") as f:
            f.write("{nope")
        r = self.run_doc("--json")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.fails(r), ["claude.settings"])

    def test_absent_settings_skip(self):
        self.assertEqual(self.checks(self.run_doc("--json"))["claude.settings"]["status"], "skip")

    def test_blocking_artifact_key(self):
        with open(os.path.join(self.cfg, "settings.json"), "w") as f:
            json.dump({"disableArtifact": True, "env": {"CLAUDE_CODE_DISABLE_ARTIFACT": "1"}}, f)
        r = self.run_doc("--json")
        self.assertEqual(self.fails(r), [])
        c = self.checks(r)["claude.artifact_keys"]
        self.assertEqual(c["status"], "warn")
        self.assertIn("disableArtifact", c["detail"])

    def test_artifact_env(self):
        self.assertEqual(self.checks(self.run_doc("--json"))["claude.artifact_env"]["status"], "warn")
        r = self.run_doc("--json", env_extra={"CLAUDE_CODE_DISABLE_ARTIFACT": "1"})
        self.assertEqual(self.checks(r)["claude.artifact_env"]["status"], "ok")

    def test_api_key(self):
        r = self.run_doc("--json", env_extra={"ANTHROPIC_API_KEY": "sk-secret-value"})
        self.assertEqual(self.checks(r)["env.api_key"]["status"], "warn")
        self.assertNotIn("sk-secret-value", r.stdout)

    def test_clients_on_path_not_run(self):
        c = self.checks(self.run_doc("--json"))
        self.assertEqual(c["client.claude"]["status"], "skip")
        for n in ("claude", "codex", "kiro-cli", "opencode"):
            self.stub(n)
        c = self.checks(self.run_doc("--json"))
        for n in ("claude", "codex", "kiro-cli", "opencode"):
            self.assertEqual(c["client." + n]["status"], "ok")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "RAN")))

    def test_missing_tmux_warns(self):
        c = self.checks(self.run_doc("--json", path=self.bin))
        self.assertEqual(c["tool.tmux"]["status"], "warn")
        self.assertEqual(c["tool.git"]["status"], "warn")

    def test_sessions(self):
        self.assertEqual(self.checks(self.run_doc("--json"))["claude.sessions"]["status"], "warn")
        slug = __import__("re").sub(r"[^A-Za-z0-9]", "-", os.path.realpath(self.tmp))
        d = os.path.join(self.cfg, "projects", slug)
        os.makedirs(d)
        with open(os.path.join(d, "a.jsonl"), "w") as f:
            f.write("{}\n")
        self.assertEqual(self.checks(self.run_doc("--json"))["claude.sessions"]["status"], "ok")

    def test_codex(self):
        self.stub("codex")
        ch = os.path.join(self.tmp, "codexhome")
        os.makedirs(os.path.join(ch, "sessions", "2026"))
        open(os.path.join(ch, "sessions", "2026", "rollout-1.jsonl"), "w").close()
        c = self.checks(self.run_doc("--json", env_extra={"CODEX_HOME": ch}))
        self.assertEqual(c["codex.sessions"]["status"], "ok")
        c = self.checks(self.run_doc("--json"))
        self.assertEqual(c["codex.sessions"]["status"], "warn")

    def test_config_dir_flag(self):
        other = os.path.join(self.tmp, "other")
        r = self.run_doc("--json", "--config-dir", other, "--now", "2026-01-01T00:00:00Z")
        self.assertEqual(self.checks(r)["claude.config_dir"]["status"], "warn")

    def test_usage_error(self):
        self.assertEqual(self.run_doc("--bogus").returncode, 2)

    def test_read_only(self):
        for n in ("claude", "codex", "kiro-cli", "opencode"):
            self.stub(n)
        with open(os.path.join(self.cfg, "settings.json"), "w") as f:
            f.write('{"enableArtifact": true}')
        os.makedirs(os.path.join(self.home, ".codex", "sessions"))
        os.makedirs(os.path.join(self.home, ".kiro"))
        before = snapshot(self.tmp)
        for a in (False, True):
            self.run_doc("--json", cdiet=a)
            self.run_doc(cdiet=a)
        self.assertEqual(before, snapshot(self.tmp))


if __name__ == "__main__":
    unittest.main()
