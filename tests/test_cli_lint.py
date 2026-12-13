"""CLI contract for the lint and ratchet scripts: shared flags, exit codes, JSON, aliases."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
CDIET = os.path.join(ROOT, "cdiet")
SKILL = os.path.join(ROOT, "audit", "skill-lint.py")
MEMORY = os.path.join(ROOT, "audit", "memory-lint.py")
HANDOFF = os.path.join(ROOT, "audit", "handoff-lint.py")
RATCHET = os.path.join(ROOT, "audit", "size-ratchet.py")


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="cdiet-lint-")
        self.addCleanup(self._td.cleanup)
        self.tmp = self._td.name
        self.cfg = os.path.join(self.tmp, "cfg")
        os.makedirs(self.cfg)

    def w(self, rel, text, base=None):
        p = os.path.join(base or self.tmp, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def run_py(self, script, *args):
        env = dict(os.environ, HOME=self.tmp, CLAUDE_CONFIG_DIR=self.cfg)
        return subprocess.run([sys.executable, script] + list(args), capture_output=True,
                              text=True, env=env)

    def run_cd(self, *args):
        env = dict(os.environ, HOME=self.tmp, CLAUDE_CONFIG_DIR=self.cfg)
        return subprocess.run([sys.executable, CDIET] + list(args), capture_output=True,
                              text=True, env=env)

    def skill(self, name, desc):
        return self.w("skills/%s/SKILL.md" % name,
                      "---\nname: %s\ndescription: %s\n---\nbody\n" % (name, desc))


class SkillLintCli(Base):
    def test_json_shape_and_exit(self):
        self.skill("fat", "x" * 700)
        self.skill("ok", "short")
        r = self.run_py(SKILL, os.path.join(self.tmp, "skills"), "--json")
        self.assertEqual(r.returncode, 1)
        d = json.loads(r.stdout)
        self.assertEqual(d["command"], "lint skills")
        self.assertEqual(d["cap"], 600)
        self.assertEqual(d["checked"], 2)
        self.assertEqual(len(d["findings"]), 1)
        f = d["findings"][0]
        self.assertEqual(f["name"], "fat")
        self.assertEqual(f["chars"], 700)
        self.assertTrue(f["path"].endswith("SKILL.md"))

    def test_json_clean(self):
        self.skill("ok", "short")
        r = self.run_py(SKILL, os.path.join(self.tmp, "skills"), "--json")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["findings"], [])

    def test_no_files_is_env_3(self):
        r = self.run_py(SKILL, self.tmp)
        self.assertEqual(r.returncode, 3)
        self.assertIn("no SKILL.md files found", r.stderr)

    def test_shared_flags_accepted(self):
        self.skill("ok", "short")
        r = self.run_py(SKILL, os.path.join(self.tmp, "skills"), "--quiet", "--now",
                        "2026-01-01", "--config-dir", self.cfg)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_cdiet_matches_old_path(self):
        self.skill("fat", "x" * 700)
        a = self.run_py(SKILL, os.path.join(self.tmp, "skills"), "--json")
        b = self.run_cd("lint", "skills", os.path.join(self.tmp, "skills"), "--json")
        self.assertEqual((a.returncode, a.stdout), (b.returncode, b.stdout))


class MemoryLintCli(Base):
    def test_json_has_command(self):
        p = self.w("bad.md", "@nope.md\n")
        r = self.run_py(MEMORY, "--json", p)
        self.assertEqual(r.returncode, 1)
        d = json.loads(r.stdout)
        self.assertEqual(d["command"], "lint memory")
        self.assertEqual(d["findings"][0]["rule"], "ML001")
        self.assertIn("files", d)

    def test_missing_file_is_3(self):
        r = self.run_py(MEMORY, os.path.join(self.tmp, "none.md"))
        self.assertEqual(r.returncode, 3)

    def test_no_instruction_files_is_3(self):
        r = self.run_py(MEMORY)
        self.assertEqual(r.returncode, 3)

    def test_with_project_md_and_deprecated_project(self):
        proj = os.path.join(self.tmp, "proj")
        self.w("CLAUDE.md", "global\n", self.cfg)
        self.w("CLAUDE.md", "@missing.md\n", proj)
        r = self.run_py(MEMORY, "--with-project-md", proj)
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("deprecated", r.stderr)
        r = self.run_py(MEMORY, "--project", proj)
        self.assertEqual(r.returncode, 1)
        self.assertIn("note: --project is deprecated; use --with-project-md", r.stderr)

    def test_config_dir_flag(self):
        other = os.path.join(self.tmp, "other")
        self.w("CLAUDE.md", "@missing.md\n", other)
        r = self.run_py(MEMORY, "--config-dir", other)
        self.assertEqual(r.returncode, 1)

    def test_cdiet_matches_old_path(self):
        p = self.w("bad.md", "@nope.md\n")
        a = self.run_py(MEMORY, "--json", p)
        b = self.run_cd("lint", "memory", "--json", p)
        self.assertEqual((a.returncode, a.stdout), (b.returncode, b.stdout))


class HandoffLintCli(Base):
    def setUp(self):
        super().setUp()
        self.proj = os.path.join(self.tmp, "proj")
        os.makedirs(self.proj)

    def test_json_has_command(self):
        self.w(".claude/commands/ops/deploy.md", "---\ndisable-model-invocation: true\n---\nx\n",
               self.proj)
        self.w(".claude/agents/a.md", "call /ops:deploy\n", self.proj)
        r = self.run_py(HANDOFF, "--root", self.proj, "--json")
        self.assertEqual(r.returncode, 1)
        d = json.loads(r.stdout)
        self.assertEqual(d["command"], "lint handoffs")
        self.assertEqual(d["hidden"], ["ops:deploy"])
        self.assertEqual(len(d["findings"]), 1)

    def test_bad_hidden_format_is_2(self):
        lst = self.w("h.json", '{"a":1}')
        self.assertEqual(self.run_py(HANDOFF, "--root", self.proj, "--hidden", lst).returncode, 2)

    def test_missing_hidden_file_is_3(self):
        r = self.run_py(HANDOFF, "--root", self.proj, "--hidden", os.path.join(self.tmp, "no.json"))
        self.assertEqual(r.returncode, 3)

    def test_missing_settings_file_is_3(self):
        r = self.run_py(HANDOFF, "--root", self.proj, "--settings", os.path.join(self.tmp, "no.json"))
        self.assertEqual(r.returncode, 3)

    def test_missing_root_is_3(self):
        r = self.run_py(HANDOFF, "--root", os.path.join(self.tmp, "nodir"))
        self.assertEqual(r.returncode, 3)

    def test_empty_prefix_is_2(self):
        self.assertEqual(self.run_py(HANDOFF, "--root", self.proj, "--prefix", "").returncode, 2)

    def test_shared_flags(self):
        r = self.run_py(HANDOFF, "--root", self.proj, "--quiet", "--now", "2026-01-01",
                        "--config-dir", self.cfg)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_cdiet_matches_old_path(self):
        self.w("CLAUDE.md", "see /ops:rollback\n", self.proj)
        lst = self.w("h.json", json.dumps(["ops/rollback"]))
        a = self.run_py(HANDOFF, "--root", self.proj, "--hidden", lst, "--json")
        b = self.run_cd("lint", "handoffs", "--root", self.proj, "--hidden", lst, "--json")
        self.assertEqual((a.returncode, a.stdout), (b.returncode, b.stdout))


class RatchetCli(Base):
    def setUp(self):
        super().setUp()
        self.base = os.path.join(self.tmp, "base.json")
        self.agent = self.w("agents/a.md", "x" * 10, self.cfg)

    def test_missing_project_dir_is_3(self):
        r = self.run_py(RATCHET, "--baseline", self.base, "--with-project-md",
                        os.path.join(self.tmp, "nodir"))
        self.assertEqual(r.returncode, 3)

    def test_unreadable_baseline_is_3(self):
        self.w("base.json", "not json")
        r = self.run_py(RATCHET, "--baseline", self.base)
        self.assertEqual(r.returncode, 3)

    def test_with_project_md_and_deprecated_project(self):
        proj = os.path.join(self.tmp, "proj")
        self.w("CLAUDE.md", "p" * 7, proj)
        r = self.run_py(RATCHET, "--baseline", self.base, "--with-project-md", proj)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.load(open(self.base))["claude-md project:CLAUDE.md"], 7)
        self.assertNotIn("deprecated", r.stderr)
        r = self.run_py(RATCHET, "--baseline", self.base, "--project", proj)
        self.assertIn("note: --project is deprecated; use --with-project-md", r.stderr)

    def test_json_has_command_and_growth_is_1(self):
        self.run_py(RATCHET, "--baseline", self.base)
        self.w("agents/a.md", "x" * 30, self.cfg)
        r = self.run_py(RATCHET, "--baseline", self.base, "--json")
        self.assertEqual(r.returncode, 1)
        d = json.loads(r.stdout)
        self.assertEqual(d["command"], "ratchet check")
        self.assertFalse(d["ok"])

    def test_json_update_has_command(self):
        r = self.run_py(RATCHET, "--baseline", self.base, "--update", "--json")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["command"], "ratchet update")

    def test_ci_annotation_on_growth(self):
        self.run_py(RATCHET, "--baseline", self.base)
        before = open(self.base).read()
        self.w("agents/a.md", "x" * 30, self.cfg)
        r = self.run_py(RATCHET, "--baseline", self.base, "--ci")
        self.assertEqual(r.returncode, 1)
        self.assertIn("::error title=size-ratchet::agent a.md grew from 10 to 30 (limit 10)",
                      r.stdout)
        self.assertIn("entries checked", r.stdout)
        self.assertEqual(open(self.base).read(), before)

    def test_ci_json_keeps_stdout_one_document(self):
        self.run_py(RATCHET, "--baseline", self.base)
        self.w("agents/a.md", "x" * 30, self.cfg)
        r = self.run_py(RATCHET, "--baseline", self.base, "--ci", "--json")
        self.assertEqual(r.returncode, 1)
        self.assertIn("::error title=size-ratchet::", r.stderr)
        self.assertEqual(json.loads(r.stdout)["command"], "ratchet check")

    def test_ci_new_entry_annotation(self):
        self.run_py(RATCHET, "--baseline", self.base)
        self.w("agents/b.md", "y" * 5, self.cfg)
        r = self.run_py(RATCHET, "--baseline", self.base, "--ci")
        self.assertEqual(r.returncode, 1)
        self.assertIn("::error title=size-ratchet::agent b.md", r.stdout)

    def test_ci_clean_is_0(self):
        self.run_py(RATCHET, "--baseline", self.base)
        r = self.run_py(RATCHET, "--baseline", self.base, "--ci")
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("::error", r.stdout)

    def test_ci_missing_baseline_is_3_and_not_written(self):
        r = self.run_py(RATCHET, "--baseline", self.base, "--ci")
        self.assertEqual(r.returncode, 3)
        self.assertIn("cdiet ratchet update", r.stderr)
        self.assertFalse(os.path.exists(self.base))

    def test_ci_with_update_is_2(self):
        r = self.run_py(RATCHET, "--baseline", self.base, "--ci", "--update")
        self.assertEqual(r.returncode, 2)
        self.assertFalse(os.path.exists(self.base))

    def test_cdiet_update_then_check_and_ci(self):
        r = self.run_cd("ratchet", "update", "--baseline", self.base)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.exists(self.base))
        self.w("agents/a.md", "x" * 30, self.cfg)
        a = self.run_py(RATCHET, "--baseline", self.base, "--ci")
        b = self.run_cd("ratchet", "--ci", "--baseline", self.base)
        self.assertEqual((a.returncode, a.stdout), (b.returncode, b.stdout))
        c = self.run_cd("ratchet", "check", "--baseline", self.base, "--json")
        self.assertEqual(c.returncode, 1)


if __name__ == "__main__":
    unittest.main()
