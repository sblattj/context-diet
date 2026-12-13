"""cdiet snapshot, compare and measure all: read-only, run as subprocesses with temp dirs."""
import hashlib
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

PY = sys.executable
CMD = os.path.join(ROOT, "context_diet", "commands")
SNAP = os.path.join(CMD, "snapshot.py")
COMP = os.path.join(CMD, "compare.py")
ALL = os.path.join(CMD, "measure_all.py")
CDIET = os.path.join(ROOT, "cdiet")


def tree_hash(top):
    out = {}
    for dp, _, fns in os.walk(top):
        for n in fns:
            p = os.path.join(dp, n)
            with open(p, "rb") as f:
                out[p] = hashlib.sha256(f.read()).hexdigest()
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="cdsn-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.cfg = os.path.join(self.tmp, "cfg")
        self.work = os.path.join(self.tmp, "work", "proj")
        self.out = os.path.join(self.tmp, "out")
        for d in (self.home, self.cfg, self.work, self.out):
            os.makedirs(d)
        with open(os.path.join(self.cfg, "CLAUDE.md"), "w") as f:
            f.write("rule one\n" * 10)
        with open(os.path.join(self.cfg, "settings.json"), "w") as f:
            json.dump({"skillOverrides": {"foo": "off"}, "deniedMcpServers": [{"serverName": "x"}],
                       "env": {"CLAUDE_CODE_DISABLE_ARTIFACT": "1"}}, f)

    def env(self):
        e = dict(os.environ, HOME=self.home, CLAUDE_CONFIG_DIR=self.cfg,
                 CODEX_HOME=os.path.join(self.tmp, "codex-none"),
                 XDG_DATA_HOME=os.path.join(self.tmp, "xdg-data"),
                 XDG_CONFIG_HOME=os.path.join(self.tmp, "xdg-conf"))
        e.pop("ANTHROPIC_API_KEY", None)
        return e

    def run_py(self, script, *args, cdiet=None):
        cmd = [PY, CDIET] + cdiet + list(args) if cdiet else [PY, script] + list(args)
        return subprocess.run(cmd, cwd=self.work, env=self.env(), capture_output=True,
                              text=True, timeout=120)

    def add_claude_sessions(self, n=3, tokens=1000):
        d = os.path.join(self.cfg, "projects", ccpaths.project_slug(self.work))
        os.makedirs(d, exist_ok=True)
        for i in range(n):
            fx.write_jsonl(os.path.join(d, "s%d.jsonl" % i), [
                {"type": "user", "entrypoint": "cli", "timestamp": "2026-01-0%dT10:00:00Z" % (i + 1),
                 "message": {"role": "user", "content": "hi"}},
                {"type": "assistant", "message": {"model": "m", "usage": {"input_tokens": tokens + i}}}])

    def snap(self, name, *args):
        p = os.path.join(self.out, name)
        r = self.run_py(SNAP, "--out", p, "--no-measure", *args)
        self.assertEqual(r.returncode, 0, r.stderr)
        return p


class MeasureAll(Base):
    def test_only_claude_has_data(self):
        self.add_claude_sessions()
        r = self.run_py(ALL, "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(d["command"], "measure all")
        self.assertEqual(d["clients"]["claude"]["exit"], 0)
        self.assertIn("data", d["clients"]["claude"])
        for k in ("codex", "opencode", "kiro"):
            self.assertIn(k, d["clients"])
            self.assertNotEqual(d["clients"][k]["exit"], 0)
            self.assertIn("error", d["clients"][k])

    def test_text_summary(self):
        self.add_claude_sessions()
        r = self.run_py(ALL)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("claude", r.stdout)
        self.assertIn("no data", r.stdout)

    def test_nothing_is_exit_3(self):
        r = self.run_py(ALL, "--json")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual(json.loads(r.stdout)["command"], "measure all")

    def test_usage_is_exit_2(self):
        self.assertEqual(self.run_py(ALL, "--bogus").returncode, 2)

    def test_via_cdiet(self):
        self.add_claude_sessions()
        a = self.run_py(ALL, "--json")
        b = self.run_py(None, "--json", cdiet=["measure", "all"])
        self.assertEqual((a.returncode, a.stdout), (b.returncode, b.stdout))


class Snapshot(Base):
    def test_snapshot_shape_and_read_only(self):
        self.add_claude_sessions()
        before = tree_hash(self.cfg)
        p = os.path.join(self.out, "a.json")
        r = self.run_py(SNAP, "--out", p, "--last", "3")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(tree_hash(self.cfg), before)
        d = json.load(open(p))
        self.assertEqual((d["kind"], d["version"]), ("context-diet-snapshot", 1))
        self.assertTrue(d["created"])
        self.assertTrue(any(k.startswith("claude-md ") for k in d["sizes"]))
        s = d["settings"]
        self.assertEqual(len(s["sha256"]), 64)
        self.assertEqual(s["skillOverrides"], {"foo": "off"})
        self.assertEqual(s["env_disable_artifact"], "1")
        self.assertEqual(d["start"]["claude"], 1001)
        self.assertIsNone(d["start"]["codex"])

    def test_no_measure_and_stdout(self):
        self.add_claude_sessions()
        r = self.run_py(SNAP, "--no-measure")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(d["start"], {"claude": None, "codex": None, "opencode": None})

    def test_refuses_out_in_config_dir(self):
        r = self.run_py(SNAP, "--out", os.path.join(self.cfg, "snap.json"), "--no-measure")
        self.assertEqual(r.returncode, 2)
        self.assertFalse(os.path.exists(os.path.join(self.cfg, "snap.json")))

    def test_via_cdiet(self):
        r = self.run_py(None, "--no-measure", cdiet=["snapshot"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["kind"], "context-diet-snapshot")


class Compare(Base):
    def test_identical_is_zero(self):
        a = self.snap("a.json")
        b = self.snap("b.json")
        r = self.run_py(COMP, a, b)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_growth_is_exit_1_and_listed(self):
        a = self.snap("a.json")
        with open(os.path.join(self.cfg, "CLAUDE.md"), "a") as f:
            f.write("more rules\n" * 10)
        b = self.snap("b.json")
        r = self.run_py(COMP, a, b)
        self.assertEqual(r.returncode, 1)
        self.assertIn("CLAUDE.md", r.stdout)
        j = json.loads(self.run_py(COMP, a, b, "--json").stdout)
        self.assertEqual(j["command"], "compare")
        self.assertGreaterEqual(j["grew"], 1)
        e = [x for x in j["sizes"] if "CLAUDE.md" in x["entry"]][0]
        self.assertEqual(e["status"], "grew")
        self.assertEqual(e["delta"], 110)
        self.assertEqual(self.run_py(COMP, a, b, "--allow-growth").returncode, 0)

    def test_shrink_and_settings_changes(self):
        with open(os.path.join(self.cfg, "CLAUDE.md"), "a") as f:
            f.write("more rules\n" * 10)
        a = self.snap("a.json")
        with open(os.path.join(self.cfg, "CLAUDE.md"), "w") as f:
            f.write("x\n")
        with open(os.path.join(self.cfg, "settings.json"), "w") as f:
            json.dump({"skillOverrides": {"bar": "name-only"}, "deniedMcpServers": []}, f)
        b = self.snap("b.json")
        r = self.run_py(COMP, a, b, "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        j = json.loads(r.stdout)
        self.assertEqual(j["sizes"][0]["status"], "shrank")
        st = j["settings"]
        self.assertTrue(st["sha_changed"])
        self.assertEqual(st["skillOverrides"]["added"], ["bar"])
        self.assertEqual(st["skillOverrides"]["removed"], ["foo"])
        self.assertEqual(len(st["deniedMcpServers"]["removed"]), 1)

    def test_start_growth(self):
        a = self.snap("a.json")
        b = self.snap("b.json")
        for p, v in ((a, 1000), (b, 1500)):
            d = json.load(open(p))
            d["start"]["claude"] = v
            json.dump(d, open(p, "w"))
        r = self.run_py(COMP, a, b, "--json")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)["start"]["claude"]["delta"], 500)

    def test_bad_inputs(self):
        a = self.snap("a.json")
        self.assertEqual(self.run_py(COMP, a, os.path.join(self.out, "none.json")).returncode, 3)
        bad = os.path.join(self.out, "bad.json")
        open(bad, "w").write("{not json")
        self.assertEqual(self.run_py(COMP, a, bad).returncode, 2)
        d = json.load(open(a))
        d["version"] = 9
        wrong = os.path.join(self.out, "wrong.json")
        json.dump(d, open(wrong, "w"))
        self.assertEqual(self.run_py(COMP, a, wrong).returncode, 2)
        d["version"] = 1
        d["kind"] = "other"
        json.dump(d, open(wrong, "w"))
        self.assertEqual(self.run_py(COMP, wrong, a).returncode, 2)

    def test_via_cdiet(self):
        a = self.snap("a.json")
        r = self.run_py(None, a, a, cdiet=["compare"])
        self.assertEqual(r.returncode, 0, r.stderr)



class MeasureAllFlags(unittest.TestCase):
    def test_flag_table_matches_each_measurer(self):
        sys.path.insert(0, os.path.join(ROOT, "context_diet", "commands"))
        import measure_all
        for name, rel in measure_all.SCRIPTS:
            h = subprocess.run([sys.executable, os.path.join(ROOT, rel), "--help"],
                               capture_output=True, text=True).stdout
            for flag in ("--last", "--since", "--project", "--all-projects", "--now", "--quiet"):
                with self.subTest(name=name, flag=flag):
                    self.assertEqual(measure_all._supports(name, flag), (flag + " ") in h or (flag + "\n") in h
                                     or (flag + ",") in h or (flag + "]") in h)


if __name__ == "__main__":
    unittest.main()
