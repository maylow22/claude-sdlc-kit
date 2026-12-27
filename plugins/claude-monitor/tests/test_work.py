"""The work view against a database made by the `feature` plugin's own schema, so a change there
that this side does not know about fails here and not on somebody's dashboard."""
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[1] / "tools"), str(HERE.parents[2] / "feature" / "tools")]
import claude_monitor  # noqa: E402
import state  # noqa: E402
import work  # noqa: E402

BUSY = {"working": True, "attention": None, "pid": 1, "cwd": "/p", "host": "iTerm"}


def at(minute):
    return f"2026-01-01T10:{minute:02}:00+00:00"


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "a dir?#" / "sdlc.sqlite3"
        self.file.parent.mkdir()
        env = mock.patch.dict(os.environ, {"SDLC_DB": str(self.file)})
        env.start()
        self.addCleanup(env.stop)

    def make(self):
        self.db = sqlite3.connect(self.file, isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.executescript(state.SCHEMA)
        self.db.execute(f"pragma user_version={state.VERSION}")
        self.add("project", root="/p", name="p")

    def add(self, table, **row):
        return self.db.execute(f"insert into {table}({','.join(row)}) values"
                               f"({','.join('?' * len(row))})", tuple(row.values())).lastrowid

    def run_(self, ticket="BL-1", state="running", session="s1", **row):
        return self.add("run", **{"project": 1, "ticket": ticket, "title": "T", "state": state,
                                  "session": session, "worktree": "/p", "created": at(0),
                                  "updated": at(0), **row})

    def step(self, run, step, minute, state="done", round=1, **row):
        return self.add("attempt", **{
            "run": run, "step": step, "round": round, "state": state, "source": "hook",
            "started": at(minute), "finished": None if state == "running" else at(minute + 1),
            **row})

    def one(self, session=BUSY):
        return work.overview(lambda sid: session)["projects"][0]["runs"][0]


class Overview(Case):
    def test_same_steps_and_schema_as_the_feature_plugin(self):
        self.assertEqual((work.STEPS, work.SCHEMA), (state.STEPS, state.VERSION))

    def test_no_database(self):
        self.assertEqual(work.overview(lambda sid: None), {"projects": [], "problem": None})
        self.assertEqual(work.count(), 0)
        self.assertIsNone(work.detail(1, lambda sid: None))
        self.assertFalse(self.file.exists())

    def test_unknown_schema_and_a_broken_file_say_so(self):
        self.make()
        self.db.execute("pragma user_version=99")
        self.assertIn("schema 99", work.overview(lambda sid: None)["problem"])
        self.assertEqual(work.count(), 1)
        self.db.close()
        self.file.write_text("this is not a database, not even remotely " * 40)
        self.assertIn("cannot be read", work.overview(lambda sid: None)["problem"])

    def test_it_cannot_write(self):
        self.make()
        with self.assertRaises(work.Unreadable), work.opened() as db:
            db.execute("delete from project")

    def test_a_run_is_only_working_while_its_session_is(self):
        self.make()
        run = self.run_()
        self.step(run, "requirements", 0)
        self.step(run, "plan", 1, "running")
        self.assertEqual(self.one()["state"], "run")
        self.assertEqual(self.one({**BUSY, "working": False})["state"], "idle")
        self.assertEqual(self.one(None)["state"], "interrupted")
        seen = work.detail(run, lambda sid: None)["list"][1]["attempts"][0]
        self.assertEqual(seen["state"], "interrupted")

    def test_question(self):
        self.make()
        run = self.run_(state="waiting")
        self.add("decision", run=run, kind="question", text="old", asked=at(1), withdrawn=at(2))
        self.add("decision", run=run, kind="question", text="Which one?", asked=at(3),
                 options=json.dumps(["A", {"label": "B", "description": "why"}, None]))
        got = self.one()
        self.assertEqual((got["state"], got["question"]["text"]), ("ask", "Which one?"))
        self.assertEqual(got["question"]["options"], ["A", "B - why"])
        # the dialog outlives its session as a question nobody can answer there any more
        self.assertEqual(self.one(None)["state"], "interrupted")
        self.assertEqual(self.one(None)["question"]["text"], "Which one?")

    def test_a_permission_prompt_is_a_question_too(self):
        self.make()
        self.run_()
        got = self.one({**BUSY, "attention": {"label": "permission", "detail": "wants Bash"}})
        self.assertEqual((got["state"], got["question"]["text"]), ("ask", "wants Bash"))

    def test_checks_from_before_the_last_change_do_not_count(self):
        self.make()
        run = self.run_()
        for i, name in enumerate(work.STEPS[:8]):
            self.step(run, name, i, "skipped" if name == "e2e" else "done",
                      diff_before="a", diff_after="a")
        self.assertEqual((self.one()["step"], self.one()["done"]), ("docs", 8))
        self.step(run, "code", 20, "running", 2, diff_before="a")
        self.assertEqual((self.one()["step"], self.one()["round"]), ("code", 2))
        self.db.execute("update attempt set state='done', diff_after='b' where round=2")
        got = self.one()
        self.assertEqual((got["step"], got["done"]), ("lint", 6))  # e2e was dropped, not run
        old = [s["step"] for s in work.detail(run, lambda sid: BUSY)["list"] if s["outdated"]]
        self.assertEqual(old, ["lint", "review"])

    def test_the_plugin_that_writes_them_agrees_on_which_checks_count(self):
        self.make()
        self.db.row_factory = sqlite3.Row
        run = self.run_()
        content = "a"
        for i, (name, after) in enumerate((
                ("code", "b"), ("e2e", "c"), ("lint", "c"), ("review", "c"), ("docs", "d"),
                ("security", "d"), ("docs", "e"), ("security", "e"), ("lint", "f"))):
            self.step(run, name, i, diff_before=content, diff_after=after)
            content = after
            rows = self.db.execute("select * from attempt order by id").fetchall()
            mine = work.outdated(rows, work.latest(rows))
            self.assertEqual(mine, state.outdated(self.db, {"id": run}, content), name)
        self.assertEqual(mine, ["review", "docs", "security"])
        self.step(run, "e2e", 20, diff_before="by hand", diff_after="by hand")
        rows = self.db.execute("select * from attempt order by id").fetchall()
        self.assertEqual(work.outdated(rows, work.latest(rows)),
                         ["lint", "review", "docs", "security"])

    def test_log_is_newest_first_and_a_return_follows_its_step(self):
        self.make()
        run = self.run_()
        self.step(run, "code", 1)
        self.step(run, "review", 2, verdict="CHANGES", return_to="code", return_reason="off by one")
        self.run_("BL-2", "done", None, created=at(5), finished=at(9))
        project = work.overview(lambda sid: BUSY)["projects"][0]
        self.assertEqual([(e["ticket"], e["kind"]) for e in project["log"]],
                         [("BL-2", "done"), ("BL-2", "start"), ("BL-1", "return"),
                          ("BL-1", "done"), ("BL-1", "done"), ("BL-1", "start")])
        self.assertEqual([r["ticket"] for r in project["closed"]], ["BL-2"])


class Detail(Case):
    def test_everything_a_step_left_behind(self):
        self.make()
        run = self.run_()
        a = self.step(run, "review", 1, verdict="CHANGES", summary="s")
        finding = {"severity": "major", "where": "a.py:1", "what": "w", "fix": "f"}
        self.add("report", attempt=a, agent="x", type="feature:reviewer", state="done",
                 started=at(1), result=json.dumps({"summary": "s", "findings": [finding]}))
        self.add("report", attempt=a, agent="y", type="feature:reviewer", state="failed",
                 started=at(1), problem="not JSON", tokens_in=5)
        self.add("evidence", run=run, attempt=a, command="pytest", exit_code=1, seconds=2.5,
                 output="x" * 9000 + "END", scenarios='["AC-01"]', finished=at(2))
        self.add("evidence", run=run, command="true", exit_code=0, seconds=0, output="",
                 finished=at(2))
        got = work.detail(run, lambda sid: BUSY)
        first, second = got["list"][7]["attempts"][0]["reports"]
        self.assertEqual((first["type"], first["result"]["findings"]), ("reviewer", [finding]))
        self.assertIsNone(first["tokens"])  # not measured is not zero
        self.assertEqual((second["problem"], second["tokens"]["tokens_in"]), ("not JSON", 5))
        proof = got["list"][7]["attempts"][0]["evidence"][0]
        self.assertEqual((proof["exit"], proof["scenarios"]), (1, ["AC-01"]))
        self.assertTrue(proof["output"].endswith("END") and len(proof["output"]) < 9000)
        self.assertEqual(got["evidence"][0]["command"], "true")
        self.assertIsNone(work.detail(run + 1, lambda sid: BUSY))


class Routes(Case):
    def setUp(self):
        super().setUp()
        self.make()
        self.id = self.run_(session="nobody-has-this-session")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), claude_monitor.Handler)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        host = f"127.0.0.1:{self.server.server_port}"
        origins = mock.patch.object(claude_monitor, "_ORIGINS", {host})
        origins.start()
        self.addCleanup(origins.stop)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://{host}"

    def get(self, path, **headers):
        request = urllib.request.Request(self.url + path, headers=headers)
        with urllib.request.urlopen(request) as answer:
            return json.load(answer)

    def test_overview_and_detail(self):
        self.assertEqual(self.get("/api/work")["projects"][0]["runs"][0]["state"], "interrupted")
        self.assertEqual(self.get(f"/api/work/run?id={self.id}")["ticket"], "BL-1")
        for bad in ("id=99", "id=x", ""):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.get("/api/work/run?" + bad)
            self.assertEqual(error.exception.code, 404)
            error.exception.close()

    def test_a_foreign_host_gets_nothing(self):
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.get("/api/work", Host="evil.tld")
        self.assertEqual(error.exception.code, 403)
        error.exception.close()


if __name__ == "__main__":
    unittest.main()
