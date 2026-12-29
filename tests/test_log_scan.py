"""lib/log_scan.py and the three readers on it: same answers with and without workers, and the
slow way (parent reads every file, every line decoded) does not come back."""
import contextlib
import importlib.util
import io
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(KIT, "lib"))
sys.path.insert(0, HERE)

import fixtures_helper as fx  # noqa: E402
import log_scan  # noqa: E402

NOW = "2026-10-11T00:00:00Z"
WORKER = '''
import os, time
def who(path):
    return os.getpid(), os.path.basename(path)
def slow_first(path):
    time.sleep(0.3 if path.endswith("00.jsonl") else 0)
    return os.path.basename(path)
def fail_on(path, name):
    if path.endswith(name):
        raise PermissionError("cannot read " + name)
    return path
def die_outside(path, pid, name):
    if os.getpid() != pid and path.endswith(name):
        os._exit(9)
    return os.path.basename(path)
def leave_pid(path, folder):
    open(os.path.join(folder, "pid%d" % os.getpid()), "w").close()
    time.sleep(0.5)
def big(path):
    return "y" * 300000
'''


def load(name, *parts):
    spec = importlib.util.spec_from_file_location(name, os.path.join(KIT, *parts))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


usage = load("log_scan_usage", "audit", "skill-usage.py")
mcp = load("log_scan_mcp", "audit", "mcp-usage.py")
mine = load("log_scan_mine", "ab", "mine.py")


class Lines(unittest.TestCase):
    NEEDLES = (b"Skill", b"command-name")

    def old_way(self, path):
        with open(path, encoding="utf-8", errors="replace") as f:
            return [x.rstrip("\n") for x in f if "Skill" in x or "command-name" in x]

    def test_same_lines_as_text_mode(self):
        parts = [b"Skill", b"command-name", b"\n", b"\n", b"\r\n", b"\r", b"plain ", b"\xff", b"\xe2\x82",
                 "\u20ac\u2028\x85".encode(), b"x" * 40, b"Ski", b"ll"]
        rng = random.Random(1)
        fd, path = tempfile.mkstemp()
        os.close(fd)
        self.addCleanup(os.remove, path)
        for _ in range(400):
            with open(path, "wb") as f:
                f.write(b"".join(rng.choice(parts) for _ in range(rng.randint(0, 60))))
            for size in (1, 7, 64, 1 << 20):
                with mock.patch.object(log_scan, "BLOCK_BYTES", size), open(path, "rb") as f:
                    self.assertEqual(list(log_scan.matching_lines(f, self.NEEDLES)), self.old_way(path))

    def test_only_lines_with_a_hit_are_decoded(self):
        data = b"no hit here\n" * 5000 + b"a Skill and a command-name\n" + b"nothing\n" * 5000 + b"Skill"
        with mock.patch.object(log_scan, "_decoded", wraps=log_scan._decoded) as dec:
            self.assertEqual(len(list(log_scan.matching_lines(io.BytesIO(data), self.NEEDLES))), 2)
        self.assertEqual(dec.call_count, 2)


class Pool(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.script = os.path.join(self.tmp, "a-worker.py")  # a name that cannot be imported
        with open(self.script, "w") as f:
            f.write(WORKER)
        self.mod = load("a_worker", self.script)
        self.files = [os.path.join(self.tmp, "%02d.jsonl" % i) for i in range(12)]
        for p in self.files:
            with open(p, "w") as f:
                f.write("x" * 100)
        for name, value in (("CHUNK_BYTES", 200), ("_cpus", lambda: 4)):
            p = mock.patch.object(log_scan, name, value)
            p.start()
            self.addCleanup(p.stop)

    def scan(self, fn, *args, pool_bytes=0):
        return list(log_scan.scan_files(getattr(self.mod, fn), self.script, self.files, args, pool_bytes))

    def names(self):
        return [os.path.basename(p) for p in self.files]

    def test_large_set_is_read_by_workers_in_file_order(self):
        got = self.scan("who", pool_bytes=1200)
        self.assertEqual([n for _, n in got], self.names())
        self.assertNotIn(os.getpid(), {pid for pid, _ in got})
        self.assertEqual(self.scan("slow_first"), self.names())

    def test_small_set_or_one_cpu_stays_in_this_process(self):
        with mock.patch.object(log_scan, "_pooled", side_effect=AssertionError("pool started")):
            got = self.scan("who", pool_bytes=1201)
            self.assertEqual(got, [(os.getpid(), n) for n in self.names()])
            with mock.patch.object(log_scan, "_cpus", lambda: 1):
                self.assertEqual(self.scan("who"), got)
            self.files = self.files[:1]
            self.assertEqual(self.scan("who"), got[:1])

    def test_worker_count_is_bounded(self):
        with mock.patch.object(log_scan, "_cpus", lambda: 500), \
                mock.patch.object(log_scan, "CHUNK_BYTES", 1), \
                mock.patch.object(log_scan, "_pooled", return_value=iter(())) as pooled:
            self.scan("who")
        self.assertEqual(pooled.call_args[0][-1], log_scan.MAX_WORKERS)

    def test_an_error_in_a_worker_is_raised_here(self):
        with self.assertRaisesRegex(PermissionError, "cannot read 07.jsonl"):
            self.scan("fail_on", "07.jsonl")

    def test_files_of_a_dead_worker_are_read_here(self):
        for name in (".jsonl", "00.jsonl", "05.jsonl", "11.jsonl"):
            self.assertEqual(self.scan("die_outside", os.getpid(), name), self.names())

    def test_no_process_can_be_started(self):
        with mock.patch("subprocess.Popen", side_effect=BlockingIOError):
            self.assertEqual(self.scan("who"), [(os.getpid(), n) for n in self.names()])

    def test_answers_larger_than_a_pipe(self):
        self.assertEqual([len(x) for x in self.scan("big")], [300000] * 12)

    def test_chunks_in_flight_are_bounded(self):
        done = os.path.join(self.tmp, "done")
        os.mkdir(done)
        script = os.path.join(self.tmp, "b.py")
        with open(script, "w") as f:
            f.write("import os\ndef mark(path, d):\n    open(os.path.join(d, os.path.basename(path)), 'w').close()\n")
        with mock.patch.object(log_scan, "_cpus", lambda: 2), mock.patch.object(log_scan, "CHUNK_BYTES", 1):
            it = log_scan.scan_files(load("b", script).mark, script, self.files, (done,), 0)
            next(it)
            time.sleep(0.5)
            self.assertLessEqual(len(os.listdir(done)), 4)  # 2 per worker, not all 12
            it.close()

    def driver(self, fn, *args):
        """A separate process that scans self.files with workers; returns its Popen."""
        path = os.path.join(self.tmp, "driver.py")
        with open(path, "w") as f:
            f.write("import sys\nif 'ctrl-c' in sys.argv:\n    import signal\n"
                    "    signal.signal(signal.SIGINT, signal.default_int_handler)\n"
                    "sys.path[:0] = [%r, %r]\nimport log_scan\nlog_scan.CHUNK_BYTES = 1\n"
                    "log_scan._cpus = lambda: 3\nmod = __import__('a-worker')\n"
                    "print(len(list(log_scan.scan_files(mod.%s, mod.__file__, %r, %r, 0))))\n"
                    % (os.path.join(KIT, "lib"), self.tmp, fn, self.files, args))
        return path

    def test_python_files_in_the_current_directory_are_not_run(self):
        cwd = os.path.join(self.tmp, "project")
        os.mkdir(cwd)
        for name in ("signal", "pickle", "struct", "selectors", "threading", "subprocess", "importlib", "warnings",
                     "_compat_pickle", "log_scan"):
            with open(os.path.join(cwd, name + ".py"), "w") as f:
                f.write("open(%r, 'w').close()\n" % os.path.join(self.tmp, "ran-" + name))
        for path in (None, "", ":/nonexistent", ".", cwd):
            env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            if path is not None:
                env["PYTHONPATH"] = path
            r = subprocess.run([sys.executable, self.driver("who")], cwd=cwd, env=env, capture_output=True,
                               text=True, timeout=60)
            self.assertEqual((r.stdout, r.stderr, r.returncode), ("12\n", "", 0))
            self.assertEqual([n for n in os.listdir(self.tmp) if n.startswith("ran-")], [], repr(path))

    def test_workers_get_the_interpreter_flags(self):
        code = "import sys; sys.path.insert(0, %r); import log_scan; print(log_scan._worker_command('s', 'f'))" % (
            os.path.join(KIT, "lib"))
        r = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code], capture_output=True, text=True,
                           timeout=60)
        for flag in ("'-I'", "'-B'", "'utf8=1'"):
            self.assertIn(flag, r.stdout, r.stderr)
        r = subprocess.run([sys.executable, "-I", "-S", "-B", "-X", "utf8", self.driver("leave_pid", self.tmp)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual((r.stdout, r.stderr, r.returncode), ("12\n", "", 0))
        self.assertGreaterEqual(len([n for n in os.listdir(self.tmp) if n.startswith("pid")]), 2)

    def test_workers_start_from_inside_the_standard_library(self):
        r = subprocess.run([sys.executable, self.driver("leave_pid", self.tmp)], cwd=os.path.dirname(os.__file__),
                           env=dict(os.environ, PYTHONPATH=""), capture_output=True, text=True, timeout=60)
        self.assertEqual((r.stdout, r.stderr, r.returncode), ("12\n", "", 0))
        self.assertGreaterEqual(len([n for n in os.listdir(self.tmp) if n.startswith("pid")]), 2)

    def test_pool_modules_cannot_be_imported(self):
        with mock.patch.object(log_scan, "_import", side_effect=ImportError):
            self.assertEqual(self.scan("who"), [(os.getpid(), n) for n in self.names()])

    def test_workers_end_with_a_killed_or_interrupted_parent(self):
        for sig in (signal.SIGKILL, signal.SIGTERM, signal.SIGINT):
            pids = tempfile.mkdtemp(dir=self.tmp)
            p = subprocess.Popen([sys.executable, self.driver("leave_pid", pids), "ctrl-c"], stderr=subprocess.PIPE,
                                 stdout=subprocess.DEVNULL, text=True)
            self.wait_for(lambda: len(os.listdir(pids)) >= 2)
            p.send_signal(sig)
            err = p.communicate(timeout=30)[1]  # returns once the workers, which share stderr, are gone too
            self.assertEqual(err.count("Traceback"), 1 if sig == signal.SIGINT else 0, err)

    def wait_for(self, ready):
        end = time.monotonic() + 30
        while not ready():
            self.assertLess(time.monotonic(), end, "timed out")
            time.sleep(0.05)


class Readers(unittest.TestCase):
    """Each reader over many files whose answer depends on file order."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.sess = os.path.join(self.tmp, "projects")
        for i in range(9):
            day = "2026-%02d-0%dT00:00:00Z" % (7 if i % 2 else 10, i + 1)
            prompt = {"type": "user", "timestamp": day, "message": {"content": "the same prompt"}}
            call = {"type": "assistant", "timestamp": day, "message": {"id": "m", "content": [
                {"type": "tool_use", "id": "shared%d" % (i // 2), "name": "mcp__srv__do", "input": {}},
                {"type": "tool_use", "name": "mcp__noid__do", "input": {}}]}}
            own = {"type": "user", "timestamp": day, "message": {"content": "own prompt %d" % i}}
            fx.write_jsonl(os.path.join(self.sess, "-p%d" % i, "s.jsonl"),
                           [prompt, fx.skill_call("skill%d" % (i % 3), day), call, own,
                            fx.typed("typed%d" % (i % 2), day)])
        self.cfg = os.path.join(self.tmp, "claude.json")
        with open(self.cfg, "w") as f:
            json.dump({"mcpServers": {"srv": {}, "idle": {}}}, f)
        self.out = os.path.join(self.tmp, "mined.jsonl")

    def answers(self, mod, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(mod.main([self.sess, "--all-projects", *args]), 0)
        text = out.getvalue()
        if mod is mine:
            with open(self.out) as f:
                text += f.read()
        self.assertTrue(text)
        return text, err.getvalue()

    def check(self, mod, fn, *args):
        alone = self.answers(mod, args)

        def not_here(*_a):
            raise AssertionError("the parent read a log file")
        not_here.__name__ = fn  # workers look the real one up by name
        with mock.patch.object(mod, "POOL_BYTES", 0), mock.patch.object(mod, fn, not_here), \
                mock.patch.object(log_scan, "CHUNK_FILES", 2), mock.patch.object(log_scan, "_cpus", lambda: 3):
            self.assertEqual(self.answers(mod, args), alone)
        return alone[0]

    def test_skill_usage(self):
        text = self.check(usage, "scan_one", "--now", NOW, "--skills-dir", self.tmp)
        self.assertIn("skill0,3,0,3,2026-10-07", text)

    def test_mcp_usage_first_file_wins_a_shared_id(self):
        text = self.check(mcp, "scan_calls", "--now", NOW, "--config", self.cfg, "--json")
        srv = [r for r in json.loads(text)["servers"] if r["server"] == "srv"][0]
        self.assertEqual((srv["calls"], srv["last_used"]), (5, "2026-10-09"))

    def test_mine_first_file_wins_a_shared_prompt(self):
        text = self.check(mine, "mine_list", "--since", "0", "--out", self.out)
        rows = [json.loads(x) for x in text.splitlines()]
        first = next(iter(mine.iter_files([self.sess])))  # folders come in file system order
        want = "skill%d" % (int(os.path.basename(os.path.dirname(first))[2:]) % 3)
        self.assertEqual([r["skills"] for r in rows if r["prompt"] == "the same prompt"], [[want]])
        self.assertEqual(len(rows), 10)


if __name__ == "__main__":
    unittest.main()
