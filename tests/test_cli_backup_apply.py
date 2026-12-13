"""cdiet backup / rollback / apply: every run uses temp HOME and client dirs, never the live ones."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
CMD = os.path.join(ROOT, "context_diet", "commands")


def sha(p):
    with open(p, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as fh:
        fh.write(text)


class Env(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = os.path.realpath(self._td.name)
        self.home = os.path.join(self.tmp, "home")
        self.claude = os.path.join(self.tmp, "claude")
        self.codex = os.path.join(self.tmp, "codex")
        self.xdg = os.path.join(self.tmp, "xdg")
        self.xdgdata = os.path.join(self.tmp, "xdgdata")
        os.makedirs(self.home)
        self.env = dict(os.environ, HOME=self.home, CLAUDE_CONFIG_DIR=self.claude,
                        CODEX_HOME=self.codex, XDG_CONFIG_HOME=self.xdg, XDG_DATA_HOME=self.xdgdata)
        write(os.path.join(self.claude, "settings.json"), '{"a": 1, "list": ["x"]}\n')
        write(os.path.join(self.claude, "CLAUDE.md"), "memory\n")
        write(os.path.join(self.codex, "config.toml"), "model = 'x'\n")
        write(os.path.join(self.home, ".kiro", "steering", "s.md"), "steer\n")
        write(os.path.join(self.xdg, "opencode", "opencode.json"), "{}\n")

    def run_cmd(self, script, *args, cwd=None):
        p = subprocess.run([sys.executable, os.path.join(CMD, script)] + list(args),
                           env=self.env, capture_output=True, text=True, cwd=cwd or self.tmp)
        return p

    def live_state(self):
        out = {}
        for d in (self.claude, self.codex, self.xdg, os.path.join(self.home, ".kiro")):
            for r, _, fs in os.walk(d):
                for f in fs:
                    p = os.path.join(r, f)
                    st = os.stat(p)
                    out[p] = (sha(p), st.st_mtime_ns)
        return out


class BackupTests(Env):
    def test_backup_copies_and_manifest(self):
        before = self.live_state()
        out = os.path.join(self.tmp, "bk")
        p = self.run_cmd("backup.py", "--out", out)
        self.assertEqual(p.returncode, 0, p.stderr)
        m = json.load(open(os.path.join(out, "manifest.json")))
        self.assertEqual((m["kind"], m["version"]), ("context-diet-backup", 1))
        clients = {f["client"] for f in m["files"]}
        self.assertEqual(clients, {"claude", "codex", "kiro", "opencode"})
        for f in m["files"]:
            self.assertEqual(sha(os.path.join(out, f["client"], f["path"])), f["sha256"])
            self.assertTrue(os.path.isabs(f["source"]))
        self.assertEqual(before, self.live_state())

    def test_client_filter_and_json(self):
        out = os.path.join(self.tmp, "bk")
        p = self.run_cmd("backup.py", "--client", "codex", "--out", out, "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        d = json.loads(p.stdout)
        self.assertEqual(d["command"], "backup")
        self.assertEqual({f["client"] for f in d["files"]}, {"codex"})

    def test_dry_run_writes_nothing(self):
        out = os.path.join(self.tmp, "bk")
        p = self.run_cmd("backup.py", "--out", out, "--dry-run")
        self.assertEqual(p.returncode, 0)
        self.assertFalse(os.path.exists(out))
        self.assertIn("settings.json", p.stdout)

    def test_out_inside_config_dir_refused(self):
        before = self.live_state()
        p = self.run_cmd("backup.py", "--out", os.path.join(self.claude, "bk"))
        self.assertEqual(p.returncode, 2)
        link = os.path.join(self.tmp, "lnk")
        os.symlink(self.codex, link)
        p = self.run_cmd("backup.py", "--out", os.path.join(link, "bk"))
        self.assertEqual(p.returncode, 2)
        self.assertEqual(before, self.live_state())

    def test_nothing_found_exit_3(self):
        self.env["CLAUDE_CONFIG_DIR"] = os.path.join(self.tmp, "none")
        self.env["CODEX_HOME"] = os.path.join(self.tmp, "none2")
        self.env["XDG_CONFIG_HOME"] = os.path.join(self.tmp, "none3")
        self.env["HOME"] = os.path.join(self.tmp, "emptyhome")
        os.makedirs(self.env["HOME"])
        p = self.run_cmd("backup.py", "--out", os.path.join(self.tmp, "bk"))
        self.assertEqual(p.returncode, 3)

    def test_default_out_under_home(self):
        p = self.run_cmd("backup.py", "--client", "claude")
        self.assertEqual(p.returncode, 0, p.stderr)
        base = os.path.join(self.home, ".context-diet", "backups")
        self.assertEqual(len(os.listdir(base)), 1)
        self.assertIn(base, p.stdout)

    def test_dispatcher_same_result(self):
        p = subprocess.run([sys.executable, os.path.join(ROOT, "cdiet"), "backup", "--client", "codex",
                            "--out", os.path.join(self.tmp, "bk2"), "--json"],
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["command"], "backup")


class RollbackTests(Env):
    def setUp(self):
        super().setUp()
        self.bk = os.path.join(self.tmp, "bk")
        self.assertEqual(self.run_cmd("backup.py", "--out", self.bk).returncode, 0)
        self.settings = os.path.join(self.claude, "settings.json")

    def pre_dirs(self):
        return [d for d in os.listdir(self.tmp) if d.startswith("bk.pre-rollback-")]

    def test_no_yes_exit_2_and_nothing_changes(self):
        write(self.settings, "changed\n")
        p = self.run_cmd("rollback.py", self.bk)
        self.assertEqual(p.returncode, 2)
        self.assertIn("--yes", p.stdout + p.stderr)
        self.assertEqual(open(self.settings).read(), "changed\n")
        self.assertEqual(self.pre_dirs(), [])

    def test_dry_run_exit_0_reports_difference(self):
        write(self.settings, "changed\n")
        p = self.run_cmd("rollback.py", self.bk, "--dry-run", "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        d = json.loads(p.stdout)
        diff = {f["source"]: f["differs"] for f in d["files"]}
        self.assertTrue(diff[self.settings])
        self.assertEqual(open(self.settings).read(), "changed\n")

    def test_tampered_backup_exit_3_nothing_restored(self):
        write(self.settings, "changed\n")
        write(os.path.join(self.bk, "claude", "settings.json"), "tampered\n")
        p = self.run_cmd("rollback.py", self.bk, "--yes")
        self.assertEqual(p.returncode, 3)
        self.assertEqual(open(self.settings).read(), "changed\n")
        self.assertEqual(self.pre_dirs(), [])

    def test_missing_backup_copy_exit_3(self):
        os.remove(os.path.join(self.bk, "codex", "config.toml"))
        p = self.run_cmd("rollback.py", self.bk, "--yes")
        self.assertEqual(p.returncode, 3)

    def test_yes_restores_and_writes_pre_rollback(self):
        write(self.settings, "changed\n")
        p = self.run_cmd("rollback.py", self.bk, "--yes")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(open(self.settings).read(), '{"a": 1, "list": ["x"]}\n')
        pre = self.pre_dirs()
        self.assertEqual(len(pre), 1)
        pm = json.load(open(os.path.join(self.tmp, pre[0], "manifest.json")))
        self.assertEqual(pm["kind"], "context-diet-backup")
        self.assertEqual(open(os.path.join(self.tmp, pre[0], "claude", "settings.json")).read(),
                         "changed\n")
        self.assertIn(pre[0], p.stdout)

    def test_only_filter(self):
        write(self.settings, "changed\n")
        write(os.path.join(self.codex, "config.toml"), "changed\n")
        p = self.run_cmd("rollback.py", self.bk, "--yes", "--only", "codex")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(open(self.settings).read(), "changed\n")
        self.assertEqual(open(os.path.join(self.codex, "config.toml")).read(), "model = 'x'\n")

    def test_missing_dir_exit_3(self):
        p = self.run_cmd("rollback.py", os.path.join(self.tmp, "nope"), "--yes")
        self.assertEqual(p.returncode, 3)


PLAN = {
    "kind": "context-diet-plan", "version": 1, "created": "2026-12-13T00:00:00+00:00",
    "configDir": "/tmp/x",
    "changes": [
        {"id": "c1", "client": "claude", "file": "settings.json", "op": "set",
         "path": ["skillOverrides", "s"], "value": "name-only"},
        {"id": "c2", "client": "claude", "file": "settings.json", "op": "append-unique",
         "path": ["list"], "value": "x"},
        {"id": "c3", "client": "claude", "file": "settings.json", "op": "append-unique",
         "path": ["denied"], "value": {"serverName": "u"}},
        {"id": "c4", "client": "claude", "file": "settings.json", "op": "delete", "path": ["a"]},
        {"id": "c5", "client": "codex", "file": "config.toml", "op": "set", "path": ["m"], "value": 1},
    ],
}


class ApplyTests(Env):
    def setUp(self):
        super().setUp()
        self.settings = os.path.join(self.claude, "settings.json")
        self.plan = os.path.join(self.tmp, "plan.json")
        self.save_plan(PLAN)
        self.arms = os.path.join(self.tmp, "arms")

    def save_plan(self, plan):
        with open(self.plan, "w") as fh:
            json.dump(plan, fh)

    def apply(self, *args):
        return self.run_cmd("apply.py", self.plan, *args)

    def test_goal_gate_live_file_untouched(self):
        before = (sha(self.settings), os.stat(self.settings).st_mtime_ns)
        snap = self.live_state()
        p = self.apply("--arm", "cand", "--out", self.claude)
        self.assertEqual(p.returncode, 2, p.stderr)
        link = os.path.join(self.tmp, "linkout")
        os.symlink(self.claude, link)
        p = self.apply("--arm", "cand", "--out", link)
        self.assertEqual(p.returncode, 2, p.stderr)
        p = self.apply("--arm", "settings", "--out", self.claude, "--force")
        self.assertEqual(p.returncode, 2, p.stderr)
        # a symlinked candidate pointing at the live file, with --force
        os.makedirs(self.arms)
        os.symlink(self.settings, os.path.join(self.arms, "sneaky.json"))
        p = self.apply("--arm", "sneaky", "--out", self.arms, "--force")
        self.assertEqual(p.returncode, 2, p.stderr)
        # a not-yet-existing subdir reached through the symlink
        p = self.apply("--arm", "cand", "--out", os.path.join(link, "sub"))
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.claude, "sub")))
        p = self.apply("--arm", "good", "--out", self.arms)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(before, (sha(self.settings), os.stat(self.settings).st_mtime_ns))
        self.assertEqual(snap, self.live_state())
        cand = json.load(open(os.path.join(self.arms, "good.json")))
        self.assertEqual(cand["skillOverrides"], {"s": "name-only"})
        self.assertEqual(cand["list"], ["x"])
        self.assertEqual(cand["denied"], [{"serverName": "u"}])
        self.assertNotIn("a", cand)

    def test_json_output_and_skipped(self):
        p = self.apply("--arm", "j", "--out", self.arms, "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        d = json.loads(p.stdout)
        self.assertEqual(d["command"], "apply")
        st = {c["id"]: c["status"] for c in d["changes"]}
        self.assertEqual(st["c1"], "applied")
        self.assertEqual(st["c2"], "unchanged")
        self.assertEqual(st["c5"], "skipped")
        self.assertTrue(d["out"].endswith("j.json"))

    def test_existing_candidate_needs_force(self):
        self.assertEqual(self.apply("--arm", "e", "--out", self.arms).returncode, 0)
        self.assertEqual(self.apply("--arm", "e", "--out", self.arms).returncode, 2)
        self.assertEqual(self.apply("--arm", "e", "--out", self.arms, "--force").returncode, 0)

    def test_dry_run_writes_nothing(self):
        p = self.apply("--arm", "d", "--out", self.arms, "--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(os.path.exists(self.arms))

    def test_only_and_skip(self):
        p = self.apply("--arm", "o", "--out", self.arms, "--only", "c1")
        self.assertEqual(p.returncode, 0, p.stderr)
        cand = json.load(open(os.path.join(self.arms, "o.json")))
        self.assertIn("skillOverrides", cand)
        self.assertIn("a", cand)
        p = self.apply("--arm", "s", "--out", self.arms, "--skip", "c1")
        cand = json.load(open(os.path.join(self.arms, "s.json")))
        self.assertNotIn("skillOverrides", cand)
        self.assertEqual(self.apply("--arm", "z", "--out", self.arms, "--only", "nope").returncode, 2)

    def test_custom_base_and_missing_base(self):
        base = os.path.join(self.tmp, "base.json")
        write(base, '{"k": 1}')
        self.assertEqual(self.apply("--arm", "b", "--out", self.arms, "--base", base).returncode, 0)
        cand = json.load(open(os.path.join(self.arms, "b.json")))
        self.assertEqual(cand["k"], 1)
        p = self.apply("--arm", "m", "--out", self.arms, "--base", os.path.join(self.tmp, "absent.json"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("k", json.load(open(os.path.join(self.arms, "m.json"))))
        # the base itself is never a valid output
        p = self.apply("--arm", "base", "--out", self.tmp, "--base", base, "--force")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(open(base).read(), '{"k": 1}')

    def test_malformed_plans_exit_2(self):
        bad = []
        bad.append(dict(PLAN, kind="nope"))
        bad.append(dict(PLAN, version=2))
        bad.append(dict(PLAN, changes=[dict(PLAN["changes"][0], op="explode")]))
        bad.append(dict(PLAN, changes=[dict(PLAN["changes"][0], path="skillOverrides")]))
        bad.append(dict(PLAN, changes="x"))
        for i, plan in enumerate(bad):
            self.save_plan(plan)
            p = self.apply("--arm", "m%d" % i, "--out", self.arms)
            self.assertEqual(p.returncode, 2, (i, p.stderr))
        write(self.plan, "not json")
        self.assertEqual(self.apply("--arm", "mx", "--out", self.arms).returncode, 2)

    def test_missing_plan_exit_3(self):
        p = self.run_cmd("apply.py", os.path.join(self.tmp, "none.json"), "--arm", "x", "--out", self.arms)
        self.assertEqual(p.returncode, 3)

    def test_dispatcher(self):
        p = subprocess.run([sys.executable, os.path.join(ROOT, "cdiet"), "apply", self.plan, "--arm", "dd",
                            "--out", self.arms], env=self.env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.arms, "dd.json")))


if __name__ == "__main__":
    unittest.main()
