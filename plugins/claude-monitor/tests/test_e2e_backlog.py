"""End to end: the backlog board of the running dashboard, before and after the conversion.

The path the user walks, from the outside only: a project keeps BACKLOG.md, a Claude session sits
in it, the dashboard shows its board; `backlog_convert.py` is run dry, then with --write; the same
running server shows the same board from backlog/; two branches each file and close a ticket,
merge, and the board shows the result. The server and the script run as their own processes with
HOME pointed at a temporary directory, so nothing of the real ~/.claude or any project is read.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
MONITOR = HERE.parent / "tools" / "claude_monitor.py"
CONVERT = HERE.parent.parent / "feature" / "tools" / "backlog_convert.py"
BRANCH = "feature/BL-33-x"
AREA = "**Oblast:** backlog · plugins/feature, plugins/claude-monitor\n"


def ticket(n, title, priority, status="open", closed=""):
    return (f"---\nid: BL-{n}\ntitle: {title}\nstatus: {status}\npriority: {priority}\n"
            f"area: test\nbranch:\nclosed: {closed}\n---\n\nText of {n}.\n\n## Done when\n\nit works\n")


def board_of(project):
    """id -> (title, index of the priority section) for the open tickets, ids of the closed."""
    open_ = {t["id"]: (t["title"], i) for i, s in enumerate(project["open"]["sections"])
             for t in s["tickets"]}
    done = [t["id"] for s in project["done"]["sections"] for t in s["tickets"]]
    return open_, done


class BacklogBoardEndToEnd(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.home, self.root, self.other = base / "home", base / "proj", base / "other"
        # /api/state asks `claude agents --json`; a stub answers instead, so the test never runs the CLI
        stub = base / "bin"
        stub.mkdir()
        (stub / "claude").write_text("#!/bin/sh\necho '[]'\n")
        (stub / "claude").chmod(0o755)
        self.env = {**os.environ, "HOME": str(self.home), "CLAUDE_CONFIG_DIR": str(self.home / ".claude"),
                    "PATH": f"{stub}{os.pathsep}{os.environ.get('PATH', '')}",
                    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                    "CLAUDE_MONITOR_USAGE_REFRESH": "0", "CLAUDE_MONITOR_AUTOSTART": "0"}

        # the project, still on BACKLOG.md, and on the branch one of its tickets names
        self.root.mkdir()
        self.git("-c", "init.defaultBranch=main", "init", "-q")
        text = (FIXTURES / "BACKLOG.md").read_text(encoding="utf-8")
        (self.root / "BACKLOG.md").write_text(text.replace(AREA, AREA + f"**Větev:** {BRANCH}\n"),
                                              encoding="utf-8")
        shutil.copy(FIXTURES / "BACKLOG.done.md", self.root / "BACKLOG.done.md")
        (self.root / "src").mkdir()
        (self.root / "src" / "app.py").write_text("print('x')\n", encoding="utf-8")
        self.commit("start")
        self.git("checkout", "-q", "-b", BRANCH)

        # a project with a backlog nobody has a session in - it must stay off the board
        (self.other / "backlog").mkdir(parents=True)
        (self.other / ".git").mkdir()
        (self.other / "backlog" / "README.md").write_text("# Backlog\n\n<!-- last-id: BL-0 -->\n")

        # one live session sitting in a subdirectory of the project: a registry file and a
        # socket that answers, which is all the dashboard asks of a session. macOS caps a socket
        # path at 104 bytes, so it lives in a short directory of its own.
        sock_dir = tempfile.mkdtemp(prefix="cm", dir="/tmp")
        self.addCleanup(shutil.rmtree, sock_dir, True)
        sock_path = os.path.join(sock_dir, "s")
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(sock_path)
        self.sock.listen(16)
        self.addCleanup(self.sock.close)
        sessions = self.home / ".claude" / "sessions"
        sessions.mkdir(parents=True)
        (sessions / "4242.json").write_text(json.dumps({
            "sessionId": "e2e-session", "pid": 4242, "cwd": str(self.root / "src"),
            "status": "idle", "messagingSocketPath": sock_path, "updatedAt": 1}))

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.server = subprocess.Popen([sys.executable, str(MONITOR), "--port", str(self.port)],
                                       env=self.env, cwd=base, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.PIPE)
        self.addCleanup(self.stop_server)
        self.wait_for_server()

    def stop_server(self):
        self.server.terminate()
        self.server.wait(timeout=10)
        self.server.stderr.close()

    def wait_for_server(self):
        deadline = time.monotonic() + 15
        while True:
            if self.server.poll() is not None:
                self.fail(f"the dashboard exited: {self.server.stderr.read().decode()}")
            try:
                self.get("/api/whoami")
                return
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.05)

    def get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10) as r:
            return r.read().decode()

    def board(self):
        return json.loads(self.get("/api/backlog"))

    def backlog_tab(self):
        """What the sessions view, where the page opens, counts to decide whether the Backlog tab
        is there at all - without it the user never reaches the board."""
        return json.loads(self.get("/api/state"))["totals"]["backlogs"]

    def git(self, *args, cwd=None, check=True):
        return subprocess.run(["git", "-c", "user.name=E2E", "-c", "user.email=e2e@example.com",
                               "-c", "commit.gpgsign=false", *args], cwd=cwd or self.root,
                              env=self.env, capture_output=True, text=True, check=check)

    def commit(self, msg):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)

    def convert(self, *args):
        return subprocess.run([sys.executable, str(CONVERT), *args, str(self.root)], env=self.env,
                              cwd=self.home.parent, capture_output=True, text=True)

    def put_ticket(self, n, text):
        (self.root / "backlog" / f"BL-{n}.md").write_text(text, encoding="utf-8")

    def test_old_board_convert_and_merge(self):
        # 1. the project as it is today: BACKLOG.md on the board, unchanged
        self.assertIn("fetch(\"/api/backlog\")", self.get("/"))  # the page that draws the board
        [p] = self.board()["projects"]
        self.assertEqual(p["root"], str(self.root))
        self.assertEqual([s["title"] for s in p["open"]["sections"]],
                         ["Vysoká priorita", "Střední priorita", "Nízká priorita"])
        old_open, old_done = board_of(p)
        self.assertEqual(sorted(old_open), ["BL-32", "BL-33", "BL-34", "BL-35", "BL-36"])
        self.assertEqual(sorted(old_done), sorted(["BL-1", "BL-2", "BL-3", "BL-4", "BL-6", "BL-7",
                                                   "BL-8", "BL-31"]))
        self.assertEqual(p["open"]["lastId"], "BL-36")
        self.assertEqual(p["live"], ["BL-33"])
        self.assertEqual(self.backlog_tab(), 1)

        # 2. the conversion run dry says what it would do and writes nothing
        r = self.convert()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("13 tickets", r.stdout)
        self.assertIn("Dry run", r.stdout)
        self.assertFalse((self.root / "backlog").exists())
        self.assertTrue((self.root / "BACKLOG.md").is_file())
        self.assertEqual(board_of(self.board()["projects"][0]), (old_open, old_done))

        # 3. --write: one file per ticket, the old files gone, nothing committed
        r = self.convert("--write")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.root / "BACKLOG.md").exists())
        self.assertFalse((self.root / "BACKLOG.done.md").exists())
        readme = (self.root / "backlog" / "README.md").read_text(encoding="utf-8")
        self.assertIn("<!-- last-id: BL-36 -->", readme)
        self.assertEqual(sorted(p.stem for p in (self.root / "backlog").glob("BL-*.md")),
                         sorted([*old_open, *old_done]))
        self.assertEqual(self.git("log", "--oneline").stdout.count("\n"), 1)

        # 4. the same running dashboard shows the same board, now read from backlog/
        [p] = self.board()["projects"]
        self.assertEqual([s["title"] for s in p["open"]["sections"]], ["high", "medium", "low"])
        new_open, new_done = board_of(p)
        self.assertEqual(new_open, old_open)
        self.assertEqual(sorted(new_done), sorted(old_done))
        self.assertEqual(p["open"]["lastId"], "BL-36")
        self.assertEqual(p["live"], ["BL-33"])
        self.assertIsNone(p["open"]["note"])
        bl33 = next(t for s in p["open"]["sections"] for t in s["tickets"] if t["id"] == "BL-33")
        self.assertIn("## Done when", bl33["body"])
        self.assertEqual(self.backlog_tab(), 1)

        # 5. two branches, each filing one ticket and closing another, merge without conflict
        self.commit("backlog: one file per ticket")
        # the second title is written the way the skill says: in double quotes, `\"` inside
        for branch, new, title, prio, done in (("a", 37, "From a", "high", 34),
                                               ("b", 38, r'"Quoted: \"b\""', "low", 35)):
            self.git("checkout", "-q", "-b", branch, BRANCH)
            self.put_ticket(new, ticket(new, title, prio))
            self.commit(f"file BL-{new}")
            path = self.root / "backlog" / f"BL-{done}.md"
            path.write_text(path.read_text(encoding="utf-8")
                            .replace("status: open", "status: closed", 1)
                            .replace("closed:", f"closed: 2026-12-29 · done · branch {branch}", 1), encoding="utf-8")
            self.commit(f"close BL-{done}")
        self.git("checkout", "-q", BRANCH)
        for branch in ("a", "b"):
            m = self.git("merge", "-q", "--no-edit", branch, check=False)
            self.assertEqual(m.returncode, 0, f"merge of {branch}: {m.stdout}{m.stderr}")
        self.assertEqual(self.git("status", "--porcelain").stdout, "")

        [p] = self.board()["projects"]
        merged_open, merged_done = board_of(p)
        self.assertEqual(merged_open["BL-37"], ("From a", 0))
        self.assertEqual(merged_open["BL-38"], ('Quoted: "b"', 2))
        self.assertNotIn("BL-34", merged_open)
        self.assertNotIn("BL-35", merged_open)
        self.assertEqual(sorted(merged_done[:2]), ["BL-34", "BL-35"])  # newest closed first
        self.assertEqual(p["open"]["lastId"], "BL-38")
        self.assertEqual(p["live"], ["BL-33"])

        # nobody sits in the other project, so the board knows nothing of it
        self.assertEqual([x["root"] for x in self.board()["projects"]], [str(self.root)])


if __name__ == "__main__":
    unittest.main()
