"""Tests for measure/opencode_start.py on synthetic OpenCode data (no real session data)."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "measure", "opencode_start.py")
CDIET = os.path.join(ROOT, "cdiet")
DAY = 86400 * 1000
NOW_ISO = "2026-06-10T12:00:00Z"
NOW_MS = 1781092800000  # 2026-06-10T12:00:00Z


def est(text):
    return (len(text) + 3) // 4


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.data = os.path.join(self.tmp, "data")
        self.conf = os.path.join(self.tmp, "conf")
        self.home = os.path.join(self.tmp, "home")
        self.proj = os.path.join(self.tmp, "proj")
        self.other = os.path.join(self.tmp, "other")
        for d in (self.data, self.conf, self.home, self.proj, self.other):
            os.makedirs(d)
        self.db = os.path.join(self.data, "opencode.db")

    def env(self):
        e = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "OPENCODE_"))}
        e["HOME"] = self.home
        return e

    def run_cli(self, *args, cwd=None, script=SCRIPT, extra=()):
        argv = [sys.executable, script] if script == SCRIPT else [sys.executable, script, "measure", "opencode"]
        argv += ["--data-dir", self.data, "--config-dir", self.conf, "--now", NOW_ISO, *extra, *args]
        return subprocess.run(argv, cwd=cwd or self.proj, env=self.env(), capture_output=True,
                              text=True, timeout=60)

    def connect(self):
        return sqlite3.connect(self.db)

    def make_v2(self, con):
        con.executescript("""
            create table if not exists session_v2 (id text primary key, parent_id text, directory text,
                version text, time_created integer, tokens_input integer);
            create table if not exists session_message (id text primary key, session_id text, type text,
                seq integer, time_created integer, data text);""")

    def make_legacy(self, con):
        con.executescript("""
            create table if not exists session (id text primary key, parent_id text, directory text,
                version text, time_created integer);
            create table if not exists message (id text primary key, session_id text,
                time_created integer, data text);
            create table if not exists part (id text primary key, message_id text, session_id text,
                time_created integer, data text);""")

    def add_v2(self, sid, directory=None, created=NOW_MS - 1000, parent=None, version="1.19.0",
               text="hello world", tokens=(100, 900, 50), model="m-one", provider="prov",
               first_tokens_zero=False):
        con = self.connect()
        self.make_v2(con)
        con.execute("insert into session_v2 (id,parent_id,directory,version,time_created) values (?,?,?,?,?)",
                    (sid, parent, directory or self.proj, version, created))
        con.execute("insert into session_message values (?,?,?,?,?,?)",
                    (sid + "-u", sid, "user", 1, created, json.dumps({"text": text, "time": {"created": created}})))
        con.execute("insert into session_message values (?,?,?,?,?,?)",
                    (sid + "-s", sid, "system", 2, created, json.dumps({"text": "x" * 40})))
        if first_tokens_zero:
            tk = {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}}
        else:
            tk = {"input": tokens[0], "output": 7, "reasoning": 0, "cache": {"read": tokens[1], "write": tokens[2]}}
        con.execute("insert into session_message values (?,?,?,?,?,?)",
                    (sid + "-a", sid, "assistant", 3, created + 5, json.dumps(
                        {"model": {"id": model, "providerID": provider}, "content": [], "tokens": tk,
                         "time": {"created": created + 5}})))
        later = {"model": {"id": "later", "providerID": "later"}, "content": [],
                 "tokens": {"input": 9999, "cache": {"read": 9999, "write": 9999}}}
        con.execute("insert into session_message values (?,?,?,?,?,?)",
                    (sid + "-b", sid, "assistant", 4, created + 9, json.dumps(later)))
        con.commit()
        con.close()

    def add_legacy(self, sid, directory=None, created=NOW_MS - 1000, parent=None, version="1.18.0",
                   text="hello world", tokens=(100, 900, 50), model="m-one", provider="prov"):
        con = self.connect()
        self.make_legacy(con)
        con.execute("insert into session values (?,?,?,?,?)",
                    (sid, parent, directory or self.proj, version, created))
        con.execute("insert into message values (?,?,?,?)",
                    (sid + "-u", sid, created, json.dumps({"role": "user", "time": {"created": created},
                                                           "model": {"modelID": model, "providerID": provider}})))
        con.execute("insert into part values (?,?,?,?,?)",
                    (sid + "-p1", sid + "-u", sid, created, json.dumps({"type": "text", "text": text})))
        con.execute("insert into part values (?,?,?,?,?)",
                    (sid + "-p2", sid + "-u", sid, created + 1, json.dumps({"type": "tool", "text": "ignored" * 50})))
        con.execute("insert into message values (?,?,?,?)",
                    (sid + "-a", sid, created + 5, json.dumps({
                        "role": "assistant", "modelID": model, "providerID": provider,
                        "path": {"cwd": directory or self.proj, "root": "/"},
                        "time": {"created": created + 5, "completed": created + 8},
                        "tokens": {"total": 1, "input": tokens[0], "output": 3, "reasoning": 0,
                                   "cache": {"read": tokens[1], "write": tokens[2]}}})))
        con.commit()
        con.close()

    def add_storage(self, sid, directory=None, created=NOW_MS - 1000, parent=None, version="0.15.0",
                    text="hello world", tokens=(100, 900, 50), model="m-one", provider="prov"):
        s = os.path.join(self.data, "storage")
        for sub in ("session/proj1", "message/" + sid, "part/%s-u" % sid):
            os.makedirs(os.path.join(s, sub), exist_ok=True)
        with open(os.path.join(s, "session", "proj1", sid + ".json"), "w") as f:
            json.dump({"id": sid, "projectID": "proj1", "directory": directory or self.proj,
                       "parentID": parent, "version": version, "time": {"created": created}}, f)
        with open(os.path.join(s, "message", sid, sid + "-u.json"), "w") as f:
            json.dump({"id": sid + "-u", "sessionID": sid, "role": "user", "time": {"created": created}}, f)
        with open(os.path.join(s, "message", sid, sid + "-a.json"), "w") as f:
            json.dump({"id": sid + "-a", "sessionID": sid, "role": "assistant", "modelID": model,
                       "providerID": provider, "time": {"created": created + 5},
                       "tokens": {"input": tokens[0], "output": 3, "reasoning": 0,
                                  "cache": {"read": tokens[1], "write": tokens[2]}}}, f)
        with open(os.path.join(s, "part", sid + "-u", "p1.json"), "w") as f:
            json.dump({"id": "p1", "messageID": sid + "-u", "type": "text", "text": text}, f)

    def sessions(self, *args, **kw):
        r = self.run_cli("--json", *args, **kw)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)


class Layouts(Base):
    def check_row(self, row, version, layout):
        self.assertEqual(row["request"], 1050)
        self.assertEqual(row["prompt"], est("hello world"))
        self.assertEqual(row["start"], 1050 - est("hello world"))
        self.assertEqual(row["model"], "m-one")
        self.assertEqual(row["provider"], "prov")
        self.assertEqual(row["version"], version)
        self.assertEqual(row["layout"], layout)

    def test_v2(self):
        self.add_v2("s1")
        out = self.sessions()
        self.assertEqual(len(out["sessions"]), 1)
        self.check_row(out["sessions"][0], "1.19.0", "v2")

    def test_legacy_tables(self):
        self.add_legacy("s1")
        out = self.sessions()
        self.check_row(out["sessions"][0], "1.18.0", "legacy")

    def test_storage_json(self):
        self.add_storage("s1")
        out = self.sessions()
        self.check_row(out["sessions"][0], "0.15.0", "storage")

    def test_v2_preferred_when_in_both(self):
        self.add_v2("s1", tokens=(100, 900, 50))
        self.add_legacy("s1", tokens=(1, 2, 3))
        out = self.sessions()
        self.assertEqual(len(out["sessions"]), 1)
        self.assertEqual(out["sessions"][0]["layout"], "v2")
        self.assertEqual(out["sessions"][0]["request"], 1050)

    def test_layouts_mix(self):
        self.add_v2("a", created=NOW_MS - 1000)
        self.add_legacy("b", created=NOW_MS - 2000)
        self.add_storage("c", created=NOW_MS - 3000)
        out = self.sessions()
        self.assertEqual([r["layout"] for r in out["sessions"]], ["v2", "legacy", "storage"])

    def test_text_table(self):
        self.add_v2("s1")
        r = self.run_cli()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("| When (UTC) | Model | Provider | Version | Request | Prompt | Start |", r.stdout)
        self.assertIn("1,050", r.stdout)
        self.assertIn("estimate", r.stdout)


class Scope(Base):
    def test_default_is_cwd_and_project_flag(self):
        self.add_v2("mine", directory=self.proj)
        self.add_v2("theirs", directory=self.other, created=NOW_MS - 10)
        ids = lambda o: [r["id"] for r in o["sessions"]]  # noqa: E731
        self.assertEqual(ids(self.sessions()), ["mine"])
        self.assertEqual(ids(self.sessions("--project", self.other)), ["theirs"])
        self.assertEqual(ids(self.sessions("--all-projects")), ["theirs", "mine"])

    def test_symlinked_directory_matches_by_realpath(self):
        link = os.path.join(self.tmp, "link")
        os.symlink(self.proj, link)
        self.add_v2("viaLink", directory=link)
        self.assertEqual([r["id"] for r in self.sessions()["sessions"]], ["viaLink"])

    def test_last_and_since(self):
        for i in range(4):
            self.add_v2("s%d" % i, created=NOW_MS - i * DAY - 1000)
        self.assertEqual([r["id"] for r in self.sessions("--last", "2")["sessions"]], ["s0", "s1"])
        self.assertEqual([r["id"] for r in self.sessions("--since", "1.5")["sessions"]], ["s0", "s1"])
        self.assertEqual(len(self.sessions()["sessions"]), 4)

    def test_subagents(self):
        self.add_v2("main")
        self.add_v2("child", parent="main", created=NOW_MS - 10)
        self.assertEqual([r["id"] for r in self.sessions()["sessions"]], ["main"])
        both = self.sessions("--include-subagents")["sessions"]
        self.assertEqual([r["id"] for r in both], ["child", "main"])
        self.assertTrue(both[0]["subagent"])
        self.assertFalse(both[1]["subagent"])

    def test_zero_token_session_skipped(self):
        self.add_v2("empty", first_tokens_zero=True, created=NOW_MS - 10)
        self.add_v2("real")
        self.assertEqual([r["id"] for r in self.sessions()["sessions"]], ["real"])

    def test_model_filter(self):
        self.add_v2("a", model="m-one")
        self.add_v2("b", model="m-two", created=NOW_MS - 50)
        self.assertEqual([r["id"] for r in self.sessions("--model", "m-two")["sessions"]], ["b"])


class Exits(Base):
    def test_missing_data_dir(self):
        shutil.rmtree(self.data)
        r = self.run_cli()
        self.assertEqual(r.returncode, 3)
        self.assertIn("data dir", r.stderr)

    def test_no_database_and_no_storage(self):
        r = self.run_cli()
        self.assertEqual(r.returncode, 3)
        self.assertIn("opencode.db", r.stderr)

    def test_no_sessions_for_scope(self):
        self.add_v2("theirs", directory=self.other)
        r = self.run_cli()
        self.assertEqual(r.returncode, 3)
        self.assertIn("--all-projects", r.stderr)
        self.assertEqual(self.run_cli("--all-projects").returncode, 0)

    def test_usage(self):
        self.add_v2("s1")
        self.assertEqual(self.run_cli("--project", self.proj, "--all-projects").returncode, 2)
        self.assertEqual(self.run_cli("--last", "-1").returncode, 2)
        self.assertEqual(self.run_cli("--since", "-3").returncode, 2)

    def test_locked_db_exits_3_without_writing(self):
        self.add_v2("s1")
        locker = sqlite3.connect(self.db, isolation_level=None)
        locker.execute("begin exclusive")
        self.addCleanup(locker.close)
        r = self.run_cli()
        self.assertEqual(r.returncode, 3)
        self.assertIn("locked", r.stderr)


class ReadOnly(Base):
    def test_db_bytes_unchanged_and_no_sidecars(self):
        self.add_v2("s1")
        before = open(self.db, "rb").read()
        self.assertEqual(self.run_cli().returncode, 0)
        self.assertEqual(open(self.db, "rb").read(), before)
        self.assertEqual(sorted(os.listdir(self.data)), ["opencode.db"])

    def test_wal_database_is_read(self):
        con = sqlite3.connect(self.db)
        con.execute("pragma journal_mode=wal")
        con.commit()
        con.close()
        self.add_v2("s1")
        keep = sqlite3.connect(self.db)  # an open connection, like a running OpenCode
        self.addCleanup(keep.close)
        keep.execute("select count(*) from session_v2").fetchone()
        out = self.sessions()
        self.assertEqual(out["sessions"][0]["request"], 1050)


class AgentsChain(Base):
    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def test_chain(self):
        sub = os.path.join(self.proj, "pkg", "deep")
        os.makedirs(os.path.join(self.proj, ".git"))
        os.makedirs(sub)
        self.write(os.path.join(self.conf, "AGENTS.md"), "g" * 400)
        self.write(os.path.join(self.proj, "AGENTS.md"), "r" * 80)
        self.write(os.path.join(self.proj, "pkg", "CLAUDE.md"), "c" * 40)
        self.write(os.path.join(sub, "AGENTS.md"), "d" * 20)
        self.write(os.path.join(sub, "CLAUDE.md"), "ignored" * 100)  # AGENTS.md wins in a directory
        self.add_v2("s1", directory=sub)
        out = self.sessions("--project", sub)
        chain = out["agents_chain"]
        self.assertEqual([c["path"] for c in chain],
                         [os.path.join(self.conf, "AGENTS.md"), os.path.join(self.proj, "AGENTS.md"),
                          os.path.join(self.proj, "pkg", "CLAUDE.md"), os.path.join(sub, "AGENTS.md")])
        self.assertEqual([c["tokens"] for c in chain], [100, 20, 10, 5])
        self.assertTrue(all(c["estimate"] for c in chain))
        self.assertEqual(chain[0]["scope"], "global")
        self.assertEqual(chain[2]["file"], "CLAUDE.md")

    def test_global_claude_md_fallback(self):
        self.write(os.path.join(self.home, ".claude", "CLAUDE.md"), "h" * 40)
        self.add_v2("s1")
        chain = self.sessions()["agents_chain"]
        self.assertEqual([c["path"] for c in chain], [os.path.join(self.home, ".claude", "CLAUDE.md")])
        self.assertEqual(chain[0]["scope"], "global")

    def test_disable_claude_md_env(self):
        self.write(os.path.join(self.proj, "CLAUDE.md"), "c" * 40)
        self.add_v2("s1")
        r = self.run_cli("--json", extra=())
        self.assertEqual(len(json.loads(r.stdout)["agents_chain"]), 1)
        env = dict(self.env(), OPENCODE_DISABLE_CLAUDE_CODE_PROMPT="1")
        r = subprocess.run([sys.executable, SCRIPT, "--data-dir", self.data, "--config-dir", self.conf,
                            "--json"], cwd=self.proj, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(json.loads(r.stdout)["agents_chain"], [])

    def test_text_marks_estimate_and_unverified(self):
        self.write(os.path.join(self.proj, "AGENTS.md"), "r" * 80)
        self.add_v2("s1")
        r = self.run_cli()
        self.assertIn("AGENTS chain", r.stdout)
        self.assertIn("estimate", r.stdout)
        self.assertIn("UNVERIFIED", r.stdout)


class JsonShape(Base):
    def test_shape(self):
        self.add_v2("s1")
        out = self.sessions()
        self.assertEqual(out["command"], "measure opencode")
        self.assertEqual(set(out), {"command", "sessions", "agents_chain"})
        row = out["sessions"][0]
        for k in ("id", "when", "model", "provider", "version", "directory", "request", "prompt", "start",
                  "input", "cache_read", "cache_write", "layout", "subagent"):
            self.assertIn(k, row)
        self.assertEqual((row["input"], row["cache_read"], row["cache_write"]), (100, 900, 50))
        self.assertTrue(row["when"].startswith("2026-06-10T11:59"))


class Dispatcher(Base):
    def test_cdiet_equals_old_path(self):
        self.add_v2("s1")
        old = self.run_cli("--json")
        new = self.run_cli("--json", script=CDIET)
        self.assertEqual((old.returncode, old.stdout), (new.returncode, new.stdout))
        self.assertEqual(old.returncode, 0)
        old = self.run_cli(cwd=self.other)
        new = self.run_cli(cwd=self.other, script=CDIET)
        self.assertEqual((old.returncode, old.stdout), (new.returncode, new.stdout))
        self.assertEqual(old.returncode, 3)


if __name__ == "__main__":
    unittest.main()
