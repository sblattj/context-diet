"""cdiet dispatcher and the shared lib/cli.py conventions."""
import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
CDIET = os.path.join(ROOT, "cdiet")
sys.path.insert(0, os.path.join(ROOT, "lib"))
sys.path.insert(0, ROOT)

import cli  # noqa: E402
from context_diet import cli as dispatch  # noqa: E402


def run(*args, env=None):
    e = dict(os.environ)
    if env:
        e.update(env)
    return subprocess.run([sys.executable, CDIET] + list(args), capture_output=True, text=True,
                          env=e, cwd=ROOT)


class Dispatcher(unittest.TestCase):
    def test_no_args_is_usage_error(self):
        r = run()
        self.assertEqual(r.returncode, 2)
        self.assertIn("usage: cdiet", r.stderr)

    def test_help_lists_every_group(self):
        r = run("--help")
        self.assertEqual(r.returncode, 0)
        for name in dispatch.COMMANDS:
            self.assertIn(name, r.stdout)

    def test_version(self):
        r = run("--version")
        self.assertEqual(r.returncode, 0)
        self.assertRegex(r.stdout.strip(), r"^cdiet \d+\.\d+\.\d+$")

    def test_unknown_group_and_command(self):
        self.assertEqual(run("nope").returncode, 2)
        r = run("measure", "nope")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown command 'nope'", r.stderr)

    def test_group_without_command(self):
        self.assertEqual(run("lint").returncode, 2)
        r = run("lint", "--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("handoffs", r.stdout)

    def test_every_command_resolves_to_a_file(self):
        for name, spec in dispatch.COMMANDS.items():
            items = spec.items() if isinstance(spec, dict) else [(None, spec)]
            for cmd, (rel, _, _) in items:
                with self.subTest(name=name, cmd=cmd):
                    self.assertTrue(os.path.isfile(os.path.join(ROOT, rel)), rel)

    def test_passes_args_through_and_keeps_exit_code(self):
        # lint skills on an empty dir: same code and stderr as the old path
        with tempfile.TemporaryDirectory() as d:
            new = run("lint", "skills", d)
            old = subprocess.run([sys.executable, os.path.join(ROOT, "audit/skill-lint.py"), d],
                                 capture_output=True, text=True)
        self.assertEqual(new.returncode, old.returncode)
        self.assertEqual(new.stdout, old.stdout)

    def test_ratchet_ci_maps_to_check(self):
        path, args = dispatch.resolve(["ratchet", "--ci", "--baseline", "b.json"])
        self.assertTrue(path.endswith("audit/size-ratchet.py"))
        self.assertEqual(args, ["--ci", "--baseline", "b.json"])
        path, args = dispatch.resolve(["ratchet", "update", "--baseline", "b.json"])
        self.assertEqual(args, ["--update", "--baseline", "b.json"])

    def test_artifact_prefix_args(self):
        path, args = dispatch.resolve(["artifact", "fix", "--dry-run"])
        self.assertTrue(path.endswith("tools/artifacts.sh"))
        self.assertEqual(args, ["fix", "--dry-run"])
        self.assertEqual(dispatch.command_line(path, args)[0], "bash")

    def test_tree_root_is_the_checkout(self):
        self.assertEqual(os.path.realpath(dispatch.tree_root()), os.path.realpath(ROOT))


class SharedFlags(unittest.TestCase):
    def parser(self):
        ap = argparse.ArgumentParser(prog="t")
        cli.add_common(ap)
        cli.add_window_args(ap, last=5, since=None, legacy_since=("--window-days",))
        cli.add_entrypoint_args(ap)
        return ap

    def tearDown(self):
        cli._state["quiet"] = False

    def test_deprecated_alias_stores_and_notes(self):
        err = io.StringIO()
        with redirect_stderr(err):
            a = self.parser().parse_args(["--window-days", "7", "--include-headless"])
        self.assertEqual(a.since, 7.0)
        self.assertTrue(a.all_entrypoints)
        self.assertIn("--window-days is deprecated; use --since", err.getvalue())
        self.assertIn("--include-headless is deprecated; use --all-entrypoints", err.getvalue())

    def test_quiet_drops_notes_but_not_warnings(self):
        err = io.StringIO()
        with redirect_stderr(err):
            self.parser().parse_args(["--quiet", "--window-days", "7"])
            cli.note("informational")
            cli.warn("warning")
        self.assertNotIn("deprecated", err.getvalue())
        self.assertNotIn("informational", err.getvalue())
        self.assertIn("warning", err.getvalue())

    def test_defaults_without_old_names(self):
        a = self.parser().parse_args([])
        self.assertEqual(a.last, 5)
        self.assertIsNone(a.since)
        self.assertFalse(a.all_entrypoints)
        self.assertFalse(a.json)

    def test_config_dir_exports_env(self):
        old = os.environ.get("CLAUDE_CONFIG_DIR")
        try:
            a = self.parser().parse_args(["--config-dir", "/tmp/cfg-x"])
            self.assertEqual(a.config_dir, "/tmp/cfg-x")
            self.assertEqual(os.environ["CLAUDE_CONFIG_DIR"], "/tmp/cfg-x")
        finally:
            if old is None:
                os.environ.pop("CLAUDE_CONFIG_DIR", None)
            else:
                os.environ["CLAUDE_CONFIG_DIR"] = old

    def test_now_parses_iso(self):
        a = self.parser().parse_args(["--now", "2026-01-02T03:04:05Z"])
        self.assertEqual(a.now.year, 2026)
        self.assertIsNotNone(a.now.tzinfo)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            self.parser().parse_args(["--now", "yesterday"])
        self.assertEqual(cm.exception.code, 2)

    def test_model_args(self):
        ap = argparse.ArgumentParser(prog="m")
        cli.add_model_args(ap, deadline=60)
        with redirect_stderr(io.StringIO()):
            for bad in ([], ["--model", "haiku"], ["--model", " "], ["--model", "x", "--deadline", "0"]):
                with self.subTest(bad=bad), self.assertRaises(SystemExit) as cm:
                    ap.parse_args(bad)
                self.assertEqual(cm.exception.code, 2)
        a = ap.parse_args(["--model", "some-model-id"])
        self.assertEqual((a.model, a.deadline, a.keep_api_key, a.dry_run),
                         ("some-model-id", 60, False, False))

    def test_run_maps_errors(self):
        def env_fail(argv):
            raise cli.EnvError("missing thing")

        def usage_fail(argv):
            raise cli.UsageError("bad arg")

        with redirect_stderr(io.StringIO()):
            self.assertEqual(cli.run(env_fail), 3)
            self.assertEqual(cli.run(usage_fail), 2)
        self.assertEqual(cli.run(lambda argv: None), 0)
        self.assertEqual(cli.run(lambda argv: 1), 1)


class InstalledLayout(unittest.TestCase):
    """The wheel copies measure/ audit/ ab/ lib/ tools/ INTO the context_diet package
    (pyproject package-dir). Every COMMANDS entry must resolve there too."""

    def test_every_command_resolves_in_the_installed_layout(self):
        import shutil
        with tempfile.TemporaryDirectory() as d:
            pkg = os.path.join(d, "context_diet")
            shutil.copytree(os.path.join(ROOT, "context_diet"), pkg,
                            ignore=shutil.ignore_patterns("__pycache__"))
            for sub in ("measure", "audit", "ab", "lib", "tools"):
                shutil.copytree(os.path.join(ROOT, sub), os.path.join(pkg, sub),
                                ignore=shutil.ignore_patterns("__pycache__", "tests"))
            code = ("import json, os; from context_diet import cli; "
                    "paths = [cli.resolve([g] + ([c] if c else []))[0] "
                    "for g, spec in cli.COMMANDS.items() "
                    "for c in (spec if isinstance(spec, dict) else [None])]; "
                    "print(json.dumps([cli.tree_root()] + [p for p in paths if not os.path.isfile(p)]))")
            r = subprocess.run([sys.executable, "-c", code], cwd=d, capture_output=True, text=True,
                               env=dict(os.environ, PYTHONPATH=d, PYTHONDONTWRITEBYTECODE="1"))
            self.assertEqual(r.returncode, 0, r.stderr)
            out = json.loads(r.stdout)
            self.assertEqual(os.path.realpath(out[0]), os.path.realpath(pkg))
            self.assertEqual(out[1:], [])
            r = subprocess.run([sys.executable, "-m", "context_diet", "doctor", "--json"], cwd=d,
                               capture_output=True, text=True,
                               env=dict(os.environ, PYTHONPATH=d, PYTHONDONTWRITEBYTECODE="1",
                                        HOME=d, CLAUDE_CONFIG_DIR=os.path.join(d, "cfg")))
            tree = [c for c in json.loads(r.stdout)["checks"] if c["id"] == "tree"][0]
            self.assertEqual(tree["status"], "ok", tree)


if __name__ == "__main__":
    unittest.main()
