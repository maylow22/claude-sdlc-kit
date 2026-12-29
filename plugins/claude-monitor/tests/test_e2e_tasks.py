"""End to end: the card label and the tasks view of the running dashboard, from the outside only.
The server runs as its own process with HOME in a temporary directory."""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from transcripts import START, Transcript, flow, start  # noqa: E402

MONITOR = HERE.parent / "tools" / "claude_monitor.py"


class TasksEndToEnd(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.home, self.root = base / "home", base / "proj"
        (self.root / ".git").mkdir(parents=True)
        stub = base / "bin"
        stub.mkdir()
        (stub / "claude").write_text("#!/bin/sh\necho '[]'\n")
        (stub / "claude").chmod(0o755)
        sock_dir = tempfile.mkdtemp(prefix="cm", dir="/tmp")  # a socket path is capped at 104 bytes
        self.addCleanup(shutil.rmtree, sock_dir, True)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(os.path.join(sock_dir, "s"))
        self.sock.listen(64)
        self.addCleanup(self.sock.close)

        s = self.session(1, "typed").command(0, "feature:start", "BL-7").turn(1, flow("analyza", "Záložka"))
        s.turn(2, flow("plan")).worked(3, 120)
        s.agent("one", desc="Lint").turn(4)
        s.agent("two", desc="review:bugs", workflow="wf_x").turn(5)
        s.cost(opus=1.25)
        self.session(2, "called").prompt(0, "do it").turn(1, start("ABC-1940")).turn(2, flow("plan"))
        self.session(3, "plain").prompt(0, "<img src=x onerror=alert(1)>").turn(1)

        with socket.socket() as p:
            p.bind(("127.0.0.1", 0))
            self.port = p.getsockname()[1]
        env = {**os.environ, "HOME": str(self.home), "PATH": f"{stub}{os.pathsep}{os.environ.get('PATH', '')}",
               "CLAUDE_MONITOR_USAGE_REFRESH": "0", "CLAUDE_MONITOR_AUTOSTART": "0"}
        self.server = subprocess.Popen([sys.executable, str(MONITOR), "--port", str(self.port)], env=env,
                                       cwd=base, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.server.wait, 10)
        self.addCleanup(self.server.terminate)
        for _ in range(200):
            try:
                self.get("/api/whoami")
                break
            except OSError:
                time.sleep(0.05)

    def session(self, pid, sid, status="idle"):
        d = self.home / ".claude" / "sessions"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{pid}.json").write_text(json.dumps({
            "sessionId": sid, "pid": pid, "cwd": str(self.root), "status": status,
            "messagingSocketPath": self.sock.getsockname(), "updatedAt": 1}))
        return Transcript(self.home / ".claude" / "projects" / "p" / f"{sid}.jsonl", self.root)

    def get(self, path, host=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", headers={"Host": host} if host else {})
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.read().decode()

    def tasks(self, days=0):
        return {t["ticket"]: t for t in json.loads(self.get(f"/api/tasks?days={days}"))["tasks"]}

    def ticket(self, tid, title, status):
        d = self.root / "backlog"
        d.mkdir(exist_ok=True)
        (d / "README.md").write_text("# Backlog\n\n<!-- last-id: BL-99 -->\n")
        (d / f"{tid}.md").write_text(f"---\nid: {tid}\ntitle: {title}\nstatus: {status}\npriority: medium\n"
                                     f"area: test\nbranch:\nclosed: {'2026-12-02' if status == 'closed' else ''}\n"
                                     f"---\n\nText.\n\n## Done when\n\nit works\n")

    def status(self, path, host=None):
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.get(path, host)
        e.exception.close()
        return e.exception.code

    def test_ac01_ac02_card(self):
        got = {s["sessionId"]: s["task"] for s in json.loads(self.get("/api/state"))["sessions"]}
        self.assertEqual((got["typed"]["ticket"], got["typed"]["step"]), ("BL-7", "plan"))
        self.assertEqual((got["called"]["ticket"], got["called"]["step"]), ("ABC-1940", "plan"))
        self.assertIsNone(got["plain"])

    def test_card_and_tokens_follow_a_growing_transcript(self):
        self.test_ac01_ac02_card()
        before = self.tasks()["BL-7"]["tokens"]
        s = Transcript(self.home / ".claude" / "projects" / "p" / "typed.jsonl", self.root)
        s.turn(6, flow("implementace"))
        card = next(s for s in json.loads(self.get("/api/state"))["sessions"] if s["sessionId"] == "typed")
        self.assertEqual((card["task"]["ticket"], card["task"]["step"]), ("BL-7", "implementace"))
        row = self.tasks()["BL-7"]
        self.assertEqual(row["step"]["name"], "implementace")
        self.assertEqual([b - a for a, b in zip(before, row["tokens"])], [10, 100, 1000, 50])

    def test_ac10_ac19_list_and_detail(self):
        rows = {t["ticket"]: t for t in json.loads(self.get("/api/tasks?days=0"))["tasks"]}
        self.assertEqual(set(rows), {"BL-7", "ABC-1940", None})
        t = json.loads(self.get("/api/task?id=" + rows["BL-7"]["id"]))["task"]
        self.assertEqual(t["tokens"], [40, 400, 4000, 200])
        self.assertEqual((t["cost"]["usd"], t["work"], t["name"]), (1.25, 120, "proj"))
        self.assertEqual([p["name"] for p in t["runs"][0]["phases"]], ["analyza", "plan"])
        self.assertEqual({a["label"] for a in t["runs"][0]["agents"]}, {"Lint", "review:bugs"})
        for key in ("branches", "state", "buckets", "models", "log", "first", "last"):
            self.assertTrue(t[key], key)

    def test_two_sessions_of_a_ticket_are_one_row(self):
        s = self.session(4, "again")
        s.branch = "feature/BL-7-x"
        s.prompt(60, "go on").turn(61)
        row = self.tasks()["BL-7"]
        self.assertEqual((row["sessions"], row["tokens"]), (2, [50, 500, 5000, 250]))
        self.assertEqual((row["cost"]["usd"], row["cost"]["incomplete"]), (1.25, True))
        self.assertIn("1 of 2 sessions without a price", row["cost"]["notes"])
        t = json.loads(self.get("/api/task?id=" + row["id"]))["task"]
        self.assertEqual({r["session"] for r in t["runs"]}, {"typed", "again"})

    def test_state_follows_the_live_session(self):
        self.session(4, "busy", "busy").command(0, "feature:start", "BL-20").turn(1)
        self.session(5, "asks", "waiting").command(0, "feature:start", "BL-21").turn(1)
        rows = self.tasks()
        self.assertEqual({k: rows[k]["state"] for k in ("BL-20", "BL-21", "BL-7")},
                         {"BL-20": "running", "BL-21": "waiting", "BL-7": "idle"})

    def test_title_and_done_come_from_the_backlog(self):
        self.ticket("BL-7", "The tasks tab", "open")
        self.ticket("BL-30", "Closed one", "closed")
        self.session(4, "closed").command(0, "feature:start", "BL-30").turn(1)
        rows = self.tasks()
        self.assertEqual((rows["BL-7"]["title"], rows["BL-7"]["state"]), ("The tasks tab", "idle"))
        self.assertEqual((rows["BL-30"]["title"], rows["BL-30"]["state"]), ("Closed one", "done"))

    def test_range_hides_the_old_from_the_list_only(self):
        now = (time.time() - START.timestamp()) / 60
        self.session(4, "fresh").command(now - 5, "feature:start", "BL-40").turn(now - 4)
        self.session(5, "old").command(now - 60 * 24 * 10, "feature:start", "BL-41").turn(now - 60 * 24 * 10)
        week, month, whole = self.tasks(7), self.tasks(30), self.tasks(0)
        self.assertIn("BL-40", week)
        self.assertNotIn("BL-41", week)
        self.assertIn("BL-41", month)
        self.assertLessEqual({"BL-40", "BL-41", "BL-7"}, set(whole))
        t = json.loads(self.get("/api/task?id=" + whole["BL-41"]["id"]))["task"]
        self.assertEqual(t["ticket"], "BL-41")

    def test_ac20_refused(self):
        known = json.loads(self.get("/api/tasks?days=0"))["tasks"][0]["id"]  # the route is there and answers
        self.assertEqual(self.status("/api/task?id=" + known, host="evil.tld"), 403)
        self.assertEqual(self.status("/api/task?id=nope"), 404)
        self.assertEqual(self.status("/api/task?id=../../etc/passwd"), 404)
        self.assertEqual(self.status("/api/task"), 404)
        self.assertEqual(self.status("/api/tasksX"), 404)
        self.assertEqual(self.status("/api/tasks", host="evil.tld"), 403)

    def test_default_range_is_a_week(self):
        page = self.get("/")
        page = page.decode() if isinstance(page, bytes) else page
        self.assertIn('load("tk-days", 7)', page)
        self.assertEqual(self.status("/api/task?id=nope", host="evil.tld"), 403)


if __name__ == "__main__":
    unittest.main()
