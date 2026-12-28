"""Run from the repository root: python3 -m unittest discover plugins/feature/tests

No model runs here. `claude` is a small script that opens a run, writes a file and ends its turn
the way a ticket does; what is tested is the program around it.
"""
import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_state  # noqa: E402

import factory  # noqa: E402
import state  # noqa: E402

CLAUDE = r'''#!%s
import json, os, re, subprocess, sys, time
from pathlib import Path
argv, text = sys.argv[1:], sys.stdin.read()
sid = argv[argv.index("--resume" if "--resume" in argv else "--session-id") + 1]
name, config = argv[argv.index("-n") + 1], Path(os.environ["CLAUDE_CONFIG_DIR"])
for folder in ("sessions", "projects/p"):
    (config / folder).mkdir(parents=True, exist_ok=True)
(config / "sessions" / f"{os.getpid()}.json").write_text(json.dumps({"sessionId": sid, "pid": os.getpid()}))
talk = config / "projects/p" / f"{sid}.jsonl"
if "--resume" in argv and not talk.exists():
    sys.exit("no such session")
if "broken" in text:
    sys.exit("out of memory")
with talk.open("a") as f:
    f.write(json.dumps({"cwd": os.getcwd(), "text": text, "argv": argv}) + "\n")
os.environ["CLAUDE_CODE_SESSION_ID"] = sid
import sqlite3
def sql(*a):
    with sqlite3.connect(os.environ["SDLC_DB"], timeout=20) as db:
        db.execute(*a)
if text.startswith("/feature:start"):
    base = re.search(r"--base (\S+)", text).group(1)
    subprocess.run([sys.executable, %r, "start", name, "--title", "t", "--base", base], check=True,
                   stdout=subprocess.DEVNULL)
    Path(name + ".txt").write_text("work")
if "ask " in text:
    subprocess.run([sys.executable, %r, "ask", "Which colour for " + name + "?", "--option", "red", "--option",
                    "the blue one"], check=True, stdout=subprocess.DEVNULL)
if "slowly" in text:
    time.sleep(60)
if "commit it" in text:
    subprocess.run(["git", "add", "-A"], check=True)
    subprocess.run(["git", "commit", "-qm", name], check=True)
    sql("update run set state='done' where session=?", (sid,))
print(json.dumps({"is_error": "limit" in text, "result": f"{name} heard: {text[-60:]}"}))
''' % (sys.executable, str(factory.SDLC), str(factory.SDLC))


class FactoryCase(unittest.TestCase):
    git = test_state.Case.git

    def setUp(self):
        test_state.Case.setUp(self)
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@t")
        self.root = str(self.repo)
        tool = self.home / "bin" / "claude"
        tool.parent.mkdir()
        tool.write_text(CLAUDE)
        tool.chmod(0o755)
        os.environ["PATH"] = f"{tool.parent}:{os.environ['PATH']}"
        os.environ.pop("CLAUDE_CODE_SESSION_ID")
        self.addCleanup(self.end)
        with factory.opened() as db:
            db.execute("insert into project(root, name) values(?, 'repo')", (self.root,))
            db.execute("insert into factory values(1, 'on', 'main', 4, '[]', ?)",
                       ('{"schema": 1, "commands": {}, "searched": "none"}',))

    def end(self):
        with contextlib.suppress(state.Refused):
            self.tick(False)

    def do(self, *args, code=0):
        """A command of a person; the factory itself is moved by hand."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            got = factory.main(list(args))
        self.assertEqual(got, code, out.getvalue())
        return out.getvalue()

    def tick(self, on=True):
        with factory.opened() as db:
            fab = factory.factory(db, self.root)
        factory.tick(fab, on)

    def until(self, what, seconds=20):
        end = time.monotonic() + seconds
        while not what():
            self.assertLess(time.monotonic(), end, [dict(j) for j in self.jobs()])
            self.tick()
            time.sleep(0.05)

    def jobs(self):
        with factory.opened() as db:
            return db.execute("select * from job order by id").fetchall()

    def job(self, ticket):
        return [j for j in self.jobs() if j["ticket"] == ticket][-1]

    def turn(self, *tickets, turn="ended"):
        self.until(lambda: all(self.job(t)["turn"] == turn for t in tickets))

    def text(self, ticket):
        job = self.job(ticket)
        with factory.opened() as db:
            fab = factory.factory(db, self.root)
            working = [j for j in self.inside(db, fab) if j["turn"] == "running"]
            return factory.describe(db, fab, job, working, True)

    def inside(self, db, fab):
        return factory.jobs(db, fab, "state='inside'")

    def heard(self, ticket):
        file = Path(os.environ["CLAUDE_CONFIG_DIR"], "projects/p", self.job(ticket)["session"] + ".jsonl")
        return [json.loads(row) for row in file.read_text().splitlines()]

    def finish(self, *tickets):
        for t in tickets:
            self.do("say", t, "commit it")
        self.until(lambda: all(self.job(t)["state"] == "done" for t in tickets))


class Order(FactoryCase):
    def test_four_run_at_once_and_the_fifth_after_the_one_it_waits_for(self):
        self.do("start", "BL-1, BL-2 BL-3", "BL-5 slowly")
        self.do("start", "BL-4", "--after", "BL-3")
        self.tick()
        self.assertEqual([j["turn"] for j in self.jobs()], ["running"] * 4 + [None])
        self.turn("BL-1", "BL-2", "BL-3")
        self.assertEqual(len({(j["session"], j["worktree"]) for j in self.jobs()[:4]}), 4)
        self.assertEqual(self.text("BL-4"), "waits for BL-3")
        self.assertIn("NEEDS YOU", self.text("BL-1"))
        self.finish("BL-3")
        self.turn("BL-4")
        four = self.job("BL-4")
        self.assertEqual((four["base"], four["branch"]), ("feature/BL-3", "feature/BL-4"))
        self.assertTrue(Path(four["worktree"], "BL-3.txt").exists())
        self.assertIn("--here --base feature/BL-3", self.heard("BL-4")[0]["text"])

    def test_places_and_a_circle(self):
        with factory.opened() as db:
            db.execute("update factory set parallel=1")
        self.do("start", "BL-1", "BL-2")
        self.tick()
        self.assertEqual(self.text("BL-2"), "waits for a free place")
        self.do("add", "BL-3", "--after", "BL-2")
        self.do("add", "BL-4", "--after", "BL-3")
        self.assertIn("wait for each other", self.do("needs", "BL-3", "BL-4", code=1))
        self.assertIn("wait for each other", self.do("needs", "BL-3", "BL-3", code=1))
        self.assertIn("has started", self.do("needs", "BL-1", "BL-3", code=1))

    def test_added_waits_in_ready_and_brings_along_what_it_needs(self):
        self.do("add", "BL-1", "Fix the café list, please")
        self.do("add", "BL-2", "--after", "BL-1")
        self.tick()
        self.assertEqual([j["turn"] for j in self.jobs()], [None] * 3)
        self.assertIn("BL-1 (something waits for it)", self.do("start", "BL-2"))
        self.assertEqual(self.job("fix-the-cafe-list-please")["state"], "ready")
        self.assertIn("in the factory already", self.do("add", "BL-1", code=1))
        self.assertIn("started already", self.do("start", "BL-1", code=1))

    def test_the_others_get_the_commands_the_first_one_found(self):
        with factory.opened() as db:
            db.execute("update factory set commands=null")
        self.do("start", "BL-1 slowly", "BL-2")
        self.tick()
        self.assertIn("commands of the project", self.text("BL-2"))
        found = Path(self.jobs()[0]["worktree"], ".sdlc", "project.json")
        found.parent.mkdir(exist_ok=True)
        found.write_text(json.dumps({"schema": 1, "commands": {}, "searched": "none"}))
        self.turn("BL-2")
        copied = Path(self.job("BL-2")["worktree"], ".sdlc", "project.json")
        self.assertEqual(copied.read_text(), found.read_text())

    def test_a_ticket_nobody_committed_is_not_sent_off(self):
        (self.repo / "TODO.md").write_text("### BL-1 — Žlutý kůň\ntext\n")
        self.do("start", "BL-1")
        self.tick()
        self.assertIn("commit TODO.md first", self.text("BL-1"))
        self.git("add", "-A")
        self.git("commit", "-qm", "b")
        self.do("start", "BL-1")
        self.turn("BL-1")
        self.assertEqual(self.job("BL-1")["branch"], "feature/BL-1-zluty-kun")
        (self.repo / "backlog").mkdir()
        (self.repo / "backlog" / "BL-2.md").write_text("---\nid: BL-2\ntitle: Second one\nstatus: open\n---\n")
        self.do("start", "BL-2")
        self.tick()
        self.assertIn("commit backlog/BL-2.md first", self.text("BL-2"))
        self.git("add", "-A")
        self.git("commit", "-qm", "b")
        self.do("start", "BL-2")
        self.turn("BL-2")
        self.assertEqual(self.job("BL-2")["branch"], "feature/BL-2-second-one")

    def test_a_backlog_of_the_old_shape_is_converted_first(self):
        (self.repo / "BACKLOG.md").write_text("### BL-1 — One\ntext\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "b")
        self.do("start", "BL-1")
        self.tick()
        self.assertIn("converted first", self.text("BL-1"))


class Turns(FactoryCase):
    def test_an_answer_goes_on_in_the_same_conversation(self):
        self.do("start", "BL-1")
        self.turn("BL-1")
        self.assertIn("BL-1 heard", self.do("read", "BL-1"))
        self.do("say", "BL-1", "the blue one")
        self.until(lambda: "blue" in self.job("BL-1")["said"])
        self.assertEqual([h["text"] for h in self.heard("BL-1")][1:], ["the blue one"])

    def test_paused_and_started_again(self):
        self.do("start", "BL-1", "BL-2")
        self.turn("BL-1", "BL-2")
        self.do("say", "BL-1", "slowly")
        self.turn("BL-1", turn="running")
        pid = self.job("BL-1")["pid"]
        self.do("say", "BL-1", "later")
        self.do("pause", "BL-1")
        self.tick()
        self.assertIsNone(factory.born(pid))
        self.assertEqual((self.job("BL-1")["state"], self.job("BL-2")["state"]), ("ready", "inside"))
        self.do("start", "BL-1")
        self.until(lambda: "later" in (self.job("BL-1")["said"] or ""))
        self.assertTrue(Path(self.job("BL-1")["worktree"], "BL-1.txt").exists())

    def test_what_was_running_goes_on_after_the_whole_factory_stood(self):
        self.do("start", "BL-1")
        self.turn("BL-1")
        self.do("say", "BL-1", "slowly")
        self.until(lambda: len(self.heard("BL-1")) == 2)
        self.tick(False)
        self.assertEqual(self.job("BL-1")["turn"], "stopped")
        self.until(lambda: len(self.heard("BL-1")) == 3)
        self.assertIn("did not arrive:\n\nslowly", self.heard("BL-1")[2]["text"])

    def test_a_process_that_keeps_dying_is_left_to_a_person(self):
        self.do("start", "BL-1")
        self.turn("BL-1")
        self.do("say", "BL-1", "broken")
        self.until(lambda: self.job("BL-1")["error"])
        self.assertEqual(self.job("BL-1")["crashes"], factory.CRASHES + 1)
        self.assertIn("FAILED · out of memory", self.text("BL-1"))
        self.do("say", "BL-1", "usage limit")
        self.until(lambda: "limit" in (self.job("BL-1")["error"] or ""))

    def test_a_person_in_the_session_holds_it(self):
        self.do("start", "BL-1")
        self.turn("BL-1")
        sessions = Path(os.environ["CLAUDE_CONFIG_DIR"], "sessions")
        held = sessions / "person.json"
        held.write_text(json.dumps({"sessionId": self.job("BL-1")["session"], "pid": os.getpid()}))
        self.do("say", "BL-1", "hello")
        self.tick()
        self.assertEqual((self.job("BL-1")["turn"], self.text("BL-1")), ("ended", "held open in a terminal"))
        self.assertIn("close that session", self.do("discard", "BL-1", "--yes", code=1))
        held.unlink()
        self.until(lambda: "hello" in self.job("BL-1")["said"])


class Ends(FactoryCase):
    def test_discarded_leaves_nothing_behind(self):
        self.do("start", "BL-1")
        self.do("start", "BL-2", "--after", "BL-1")
        self.turn("BL-1")
        job = self.job("BL-1")
        out = self.do("discard", "BL-1", code=1)
        self.assertIn("with uncommitted work", out)
        self.assertTrue(Path(job["worktree"]).exists())
        self.do("say", "BL-1", "slowly")
        self.turn("BL-1", turn="running")
        pid = self.job("BL-1")["pid"]
        self.assertIn("BL-2 waited for it", self.do("discard", "BL-1", "--yes"))
        self.assertIsNone(factory.born(pid))
        self.assertFalse(Path(job["worktree"]).parent.exists())
        self.assertIsNone(state.git("rev-parse", "-q", "--verify", job["branch"]))
        self.assertEqual(state.git("worktree", "list", "--porcelain").count("worktree "), 1)
        self.assertEqual(list(Path(os.environ["CLAUDE_CONFIG_DIR"]).glob(f"projects/*/{job['session']}*")), [])
        self.assertEqual(self.job("BL-2")["state"], "ready")
        self.do("start", "BL-1")  # the same ticket may come again
        self.turn("BL-1")

    def test_empty_takes_only_what_is_inside(self):
        self.do("start", "BL-1", "BL-2")
        self.turn("BL-1", "BL-2")
        self.finish("BL-1")
        self.do("add", "BL-3")
        self.do("empty", "--yes")
        self.assertEqual([(j["ticket"], j["state"]) for j in self.jobs()],
                         [("BL-1", "done"), ("BL-2", "dropped"), ("BL-3", "ready")])
        self.assertTrue(state.git("rev-parse", "-q", "--verify", "feature/BL-1"))


    def test_a_run_begun_by_hand_is_not_dropped_with_a_ticket_that_never_ran(self):
        self.git("checkout", "-qb", "feature/BL-7")
        subprocess.run([str(self.home / "bin/claude"), "--session-id", "mine", "-n", "BL-7"],
                       input="/feature:start --base main", text=True, check=True, capture_output=True)
        self.do("add", "BL-7")
        self.do("discard", "BL-7", "--yes")
        with factory.opened() as db:
            self.assertEqual(db.execute("select state from run").fetchone()[0], "running")

    def merge(self, branch):
        self.git("merge", "-q", "--squash", branch)
        self.git("commit", "-qm", "squashed " + branch)

    def test_a_merged_one_is_tidied_up_even_when_noticed_late(self):
        self.do("start", "BL-1", "BL-2")
        self.turn("BL-1", "BL-2")
        self.finish("BL-1", "BL-2")
        one, two = (Path(self.job(t)["worktree"]) for t in ("BL-1", "BL-2"))
        (two / "left.txt").write_text("not committed")
        for t in ("BL-1", "BL-2"):
            self.merge("feature/" + t)
        (self.repo / "BL-1.txt").write_text("changed since")
        self.git("commit", "-qam", "later")
        self.tick()
        self.assertFalse(one.exists())
        self.assertIsNone(self.job("BL-1")["worktree"])
        self.assertTrue(two.exists())
        self.assertIn("worktree is gone", self.do("say", "BL-1", "push", code=1))
        self.do("start", "BL-3", "--after", "BL-1")
        self.turn("BL-3")
        self.assertEqual(self.job("BL-3")["base"], "main")

    def test_a_worktree_somebody_deleted_goes_to_a_person(self):
        self.do("start", "BL-1")
        self.turn("BL-1")
        self.git("worktree", "remove", "--force", self.job("BL-1")["worktree"])
        self.do("say", "BL-1", "go on")
        self.tick()
        self.assertIn("FAILED", self.do("status"))
        self.do("discard", "BL-1", "--yes")
        self.assertIsNone(state.git("rev-parse", "-q", "--verify", "feature/BL-1"))

    def test_a_done_one_still_listens(self):
        self.do("start", "BL-1")
        self.turn("BL-1")
        self.finish("BL-1")
        self.do("say", "BL-1", "push it")
        self.until(lambda: "push it" in self.job("BL-1")["said"])
        self.assertEqual(self.job("BL-1")["state"], "done")


class Bases(FactoryCase):
    def setUp(self):
        super().setUp()
        self.do("start", "BL-1")
        self.do("start", "BL-2", "--after", "BL-1")
        self.turn("BL-1")
        self.finish("BL-1")
        self.turn("BL-2")
        self.one, self.two = self.job("BL-1")["worktree"], self.job("BL-2")["worktree"]

    def commit(self, where, name, text):
        Path(where, name).write_text(text)
        for args in (["add", name], ["commit", "-qm", name]):
            subprocess.run(["git", *args], cwd=where, check=True)

    def base(self):
        with factory.opened() as db:
            return tuple(db.execute("select base_branch, base_commit from run where ticket='BL-2'"
                                    ).fetchone())

    def test_a_changed_predecessor_moves_the_ticket_and_wakes_it(self):
        self.commit(self.two, "own.txt", "own")
        self.commit(self.one, "more.txt", "more")
        self.until(lambda: "BL-1" in self.heard("BL-2")[-1]["text"] and len(self.heard("BL-2")) == 2)
        self.turn("BL-2")
        self.assertEqual({p.name for p in Path(self.two).glob("*.txt")},
                         {"BL-1.txt", "BL-2.txt", "more.txt", "own.txt"})
        self.assertEqual(self.base(), ("feature/BL-1", state.git("rev-parse", "feature/BL-1")))
        self.assertIn("?? BL-2.txt", state.git("status", "--porcelain", cwd=self.two))
        self.assertEqual(state.git("log", "--format=%s", "-3", cwd=self.two), "own.txt\nmore.txt\nBL-1")

    def test_a_squashed_predecessor_leaves_the_ticket_on_the_base_branch(self):
        self.git("merge", "-q", "--squash", "feature/BL-1")
        self.git("commit", "-qm", "squashed")
        self.until(lambda: self.job("BL-2")["base"] == "main")
        self.tick()
        self.assertEqual(self.base(), ("main", state.git("rev-parse", "main")))
        self.assertEqual(state.git("log", "--format=%s", "-1", cwd=self.two), "squashed")
        self.assertEqual(self.job("BL-2")["turn"], "ended")  # the same files, nothing to look at
        self.do("say", "BL-2", "go")
        self.until(lambda: "base branch is main" in self.heard("BL-2")[-1]["text"])

    def test_a_conflict_changes_nothing_and_goes_to_a_person(self):
        Path(self.two, "same.txt").write_text("two")
        self.commit(self.one, "same.txt", "one")
        head = state.git("rev-parse", "HEAD", cwd=self.two)
        self.until(lambda: self.job("BL-2")["error"])
        self.assertIn("does not fit in same.txt", self.job("BL-2")["error"])
        self.assertEqual(state.git("rev-parse", "HEAD", cwd=self.two), head)
        self.assertEqual(Path(self.two, "same.txt").read_text(), "two")

    def test_a_done_ticket_is_refreshed_without_rewriting_its_branch(self):
        self.finish("BL-2")
        before = state.git("rev-parse", "feature/BL-2")
        self.commit(self.root, "BL-1.txt", "work and more")
        self.git("reset", "-q", "--hard", "HEAD~1")
        self.git("merge", "-q", "--squash", "feature/BL-1")
        self.git("commit", "-qm", "squashed")
        self.commit(self.root, "BL-1.txt", "changed since")
        self.assertIn("`refresh` it", self.do("status"))
        self.assertIn("To send it", self.do("refresh", "BL-2"))
        self.assertIsNotNone(state.git("merge-base", "--is-ancestor", before, "feature/BL-2"))
        self.assertEqual(Path(self.two, "BL-1.txt").read_text(), "changed since")
        self.assertEqual(state.git("diff", "--name-only", "main...feature/BL-2"), "BL-2.txt")
        self.assertEqual((self.job("BL-2")["base"], self.job("BL-2")["onto"]), ("main", None))
        self.assertIn("nothing new", self.do("refresh", "BL-2"))
        self.commit(self.root, "BL-2.txt", "another")
        head = state.git("rev-parse", "feature/BL-2")
        self.assertIn("disagree in BL-2.txt", self.do("refresh", code=1))
        self.assertEqual(state.git("rev-parse", "feature/BL-2"), head)
        self.assertEqual(state.git("status", "--porcelain", cwd=self.two), "")

    def test_what_will_not_merge_together_is_said_before_anybody_tries(self):
        self.do("start", "BL-3")
        self.turn("BL-3")
        for place, n in ((self.one, 1), (self.job("BL-3")["worktree"], 3)):
            self.commit(place, f"new-{n}.txt", str(n))
        self.finish("BL-3")
        self.assertNotIn("will not merge", self.do("status"))
        self.commit(self.one, "same.txt", "one")
        self.commit(self.job("BL-3")["worktree"], "same.txt", "three")
        self.assertIn("BL-1 and BL-3 will not merge together: same.txt", self.do("status"))

    def test_two_unmerged_predecessors_are_one_too_many(self):
        self.do("start", "BL-3")
        self.turn("BL-3")
        self.finish("BL-3")
        self.do("start", "BL-4", "--after", "BL-1", "BL-3")
        self.tick()
        self.assertIn("at most one of BL-1, BL-3", self.text("BL-4"))
        self.git("merge", "-q", "feature/BL-1")
        self.turn("BL-4")
        self.assertEqual(self.job("BL-4")["base"], "feature/BL-3")

    def test_a_half_done_move_is_put_back(self):
        head = state.git("rev-parse", "HEAD", cwd=self.two)
        factory.pack(self.two)
        factory.tidy(self.two)
        self.assertEqual(state.git("rev-parse", "HEAD", cwd=self.two), head)
        self.assertTrue(Path(self.two, "BL-2.txt").exists())


class Handover(FactoryCase):
    def begin(self):
        """A run opened by hand in the main folder, its session closed since."""
        self.git("checkout", "-qb", "feature/BL-9")
        (self.repo / "tracked.txt").write_text("1")
        self.git("add", "-A")
        self.git("commit", "-qm", "one")
        (self.repo / "tracked.txt").write_text("2")
        (self.repo / "new.txt").write_text("new")
        subprocess.run([str(self.home / "bin/claude"), "--session-id", "mine", "-n", "BL-9"],
                       input="/feature:start --base main", text=True, check=True, capture_output=True)

    def test_a_ticket_begun_by_hand_moves_with_all_its_work(self):
        self.begin()
        self.do("start", "BL-9")
        self.turn("BL-9")
        job = self.job("BL-9")
        self.assertEqual((job["session"], job["branch"]), ("mine", "feature/BL-9"))
        self.assertEqual(state.git("branch", "--show-current"), "main")
        self.assertEqual(state.git("status", "--porcelain"), "")
        self.assertEqual(Path(job["worktree"], "tracked.txt").read_text(), "2")
        self.assertIn("?? new.txt", state.git("status", "--porcelain", cwd=job["worktree"]))
        self.assertEqual(self.heard("BL-9")[-1]["cwd"], job["worktree"])
        self.assertIn("Go on", self.heard("BL-9")[-1]["text"])
        with factory.opened() as db:
            self.assertEqual(db.execute("select worktree from run").fetchone()[0], job["worktree"])

    def test_when_it_cannot_be_moved_nothing_changes(self):
        self.begin()
        self.git("add", "new.txt")
        before = state.git("status", "--porcelain")
        in_the_way = factory.folder_for(self.root, "BL-9").parent
        in_the_way.write_text("a file")
        self.do("start", "BL-9")
        self.until(lambda: self.job("BL-9")["error"])
        self.assertIn("it stays in", self.job("BL-9")["error"])
        self.assertEqual(state.git("status", "--porcelain"), before)
        self.assertEqual(state.git("branch", "--show-current"), "feature/BL-9")
        self.assertEqual(state.git("log", "-1", "--format=%s"), "one")
        in_the_way.unlink()


class Died(BaseException):
    """The factory killed at one exact place."""


class Questions(FactoryCase):
    def setUp(self):
        super().setUp()
        self.do("start", "BL-1", "BL-2")
        self.turn("BL-1", "BL-2")
        for t in ("BL-1", "BL-2"):
            self.do("say", t, "ask me")
            self.until(lambda: self.question(t) and self.job(t)["turn"] == "ended")
        self.one, self.two = self.question("BL-1"), self.question("BL-2")

    def question(self, ticket):
        with factory.opened() as db:
            row = db.execute("select decision.id from decision join run on run.id=run where ticket=? and answered "
                             "is null and withdrawn is null", (ticket,)).fetchone()
            return row and str(row[0])

    def decision(self, number):
        with factory.opened() as db:
            return db.execute("select * from decision where id=?", (number,)).fetchone()

    def test_all_in_one_place_and_each_answer_to_its_ticket(self):
        out = self.do("questions")
        self.assertLess(out.index(f"question {self.one} · BL-1"), out.index(f"question {self.two} · BL-2"))
        self.assertIn("  2. the blue one", out)
        self.do("answer", self.two, "2", "but darker")
        self.assertEqual(self.decision(self.two)["answer"], "the blue one — but darker")
        self.assertEqual(self.decision(self.two)["answered_by"], "user")
        self.assertIsNone(self.decision(self.one)["answer"])
        self.assertNotIn("BL-2", self.do("questions"))
        session = self.job("BL-2")["session"]
        self.until(lambda: len(self.heard("BL-2")) == 3)
        self.turn("BL-2")
        self.assertIn("Which colour for BL-2?\":\n\nthe blue one — but darker", self.heard("BL-2")[-1]["text"])
        self.assertEqual((self.job("BL-2")["session"], len(self.heard("BL-1"))), (session, 2))

    def test_an_answer_to_something_else_is_refused(self):
        self.do("answer", self.one, "green")
        self.assertIn("has been answered: green", self.do("answer", self.one, "red", code=1))
        self.assertIn("options 1 to 2", self.do("answer", self.two, "3", code=1))
        self.assertIn("no question 999", self.do("answer", "999", "1", code=1))
        self.do("say", "BL-2", "ask again")
        self.until(lambda: self.question("BL-2") != self.two)
        self.turn("BL-2")
        self.assertIn("does not hold any more", self.do("answer", self.two, "1", code=1))

    def test_answered_while_the_factory_is_off(self):
        self.tick(False)
        self.assertIn("is off", self.do("answer", self.one, "1"))
        self.until(lambda: len(self.heard("BL-1")) == 3)

    def test_waiting_returns_with_what_is_new(self):
        self.do("questions")
        self.do("start", "BL-3 slowly")
        self.tick()
        naps = []

        def nap(_):
            naps.append(1)
            if len(naps) == 3:  # meanwhile another ticket comes with something
                self.do("say", "BL-1", "ask once more")
                self.until(lambda: self.question("BL-1") not in (None, self.one))
                self.turn("BL-1")
        real = time.sleep
        with mock.patch.object(factory, "is_on", lambda _: True), \
                mock.patch.object(factory.time, "sleep", lambda s: nap(s) if s == 2 else real(s)):
            out = self.do("questions", "--wait")
            self.assertEqual(len(naps), 3)
            self.assertEqual(out.count("NEW"), 1)
            self.assertIn(f"question {self.question('BL-1')} · BL-1", out)

    def test_a_finished_one_is_told_once_and_the_wait_ends_with_the_work(self):
        self.do("questions")
        self.finish("BL-1", "BL-2")
        self.turn("BL-1", "BL-2")  # nobody moves the factory during the wait below
        with mock.patch.object(factory, "is_on", lambda _: True):
            self.assertIn("BL-1 is done · NEW", self.do("questions", "--wait"))
            self.assertIn("nothing waits for you\nnothing is running", self.do("questions", "--wait"))


class Accidents(FactoryCase):
    begin = Handover.begin

    def die(self, name, after=None):
        """One round that ends in the middle of the function, or right after it did its work."""
        real = getattr(factory, name)

        def dying(*args, **more):
            if after is None or after(*args):
                if after:
                    real(*args, **more)
                raise Died
            return real(*args, **more)
        with mock.patch.object(factory, name, dying), self.assertRaises(Died):
            self.tick()

    def test_a_worktree_it_had_begun_is_found_again(self):
        self.do("start", "BL-1", "BL-2")
        self.die("make_worktree", lambda *_: True)
        self.assertIn("worktree", self.do("discard", "BL-1", code=1))
        self.turn("BL-1", "BL-2")
        self.assertEqual(self.job("BL-1")["base_commit"], state.git("rev-parse", "main"))

    def test_a_handover_cut_off_is_finished(self):
        for name, after in (("pack", lambda *_: True), ("must", lambda *a: a[:2] == ("worktree", "add"))):
            with self.subTest(name):
                self.begin()
                self.do("start", "BL-9")
                self.die(name, after)
                self.turn("BL-9")
                place = self.job("BL-9")["worktree"]
                self.assertEqual(state.git("log", "-1", "--format=%s", "feature/BL-9"), "one")
                self.assertEqual(Path(place, "tracked.txt").read_text(), "2")
                self.assertEqual(state.git("branch", "--show-current"), "main")
                self.do("discard", "BL-9", "--yes")

    def test_a_process_without_a_number_is_not_started_twice(self):
        self.do("start", "BL-1")
        self.turn("BL-1")
        self.do("say", "BL-1", "slowly")
        before = self.job("BL-1")["pid"]
        self.die("born", lambda pid: pid != before)
        self.assertIsNone(self.job("BL-1")["pid"])
        self.until(lambda: factory.works(self.job("BL-1")))
        with factory.opened() as db:
            fab = factory.factory(db, self.root)
        self.assertEqual(factory.left(self.root, self.job("BL-1")), [self.job("BL-1")["pid"]])
        self.assertEqual(fab["state"], "on")

    def test_an_answer_is_not_lost(self):
        self.do("start", "BL-1")
        self.turn("BL-1")
        self.do("say", "BL-1", "the blue one")
        self.die("message", lambda *_: True)
        self.until(lambda: "blue" in self.job("BL-1")["said"])

    def test_a_process_gone_before_it_was_looked_at_is_no_live_one(self):
        self.assertFalse(factory.works({"pid": 2 ** 22 + 1, "born": None}))

    def test_what_an_agent_left_running_ends_with_the_ticket(self):
        server = "import signal,time; signal.signal(15, signal.SIG_IGN); time.sleep(60)"
        self.do("start", "BL-1")
        self.turn("BL-1")
        for own_group in (True, False):
            child = subprocess.Popen([sys.executable, "-c", server], start_new_session=own_group, env={
                **os.environ, "SDLC_FACTORY_JOB": factory.mark(self.root, self.job("BL-1"))})
            self.addCleanup(child.wait)
            time.sleep(0.3)
        self.assertEqual(len(factory.left(self.root, self.job("BL-1"))), 2)
        self.do("discard", "BL-1", "--yes")
        self.assertEqual(factory.left(self.root, self.job("BL-1")), [])

    def test_a_run_opened_after_the_discard_does_not_stay(self):
        self.do("start", "BL-1")
        self.turn("BL-1")
        with factory.opened() as db:
            fab, job = factory.factory(db, self.root), db.execute("select * from job").fetchone()
            with mock.patch.object(factory, "run_of", lambda *_: None):
                factory.discard(db, fab, [job])
        self.tick()
        self.do("start", "BL-1")
        self.turn("BL-1")

    def test_a_conversation_not_taken_over_yet_stays_with_its_person(self):
        self.begin()
        with factory.opened() as db:
            db.execute("update factory set parallel=0")
        self.do("start", "BL-9")
        self.tick()
        self.assertEqual(self.job("BL-9")["session"], "mine")
        self.do("discard", "BL-9", "--yes")
        self.assertTrue(Path(os.environ["CLAUDE_CONFIG_DIR"], "projects/p/mine.jsonl").exists())

    def test_handed_over_in_the_middle_of_a_round_with_its_terminal_open(self):
        self.begin()
        Path(os.environ["CLAUDE_CONFIG_DIR"], "sessions", "person.json").write_text(
            json.dumps({"sessionId": "mine", "pid": os.getpid()}))
        real = factory.sweep

        def late(fab):
            self.do("start", "BL-9")
            real(fab)
        # The round must not spin over a ticket it cannot start either.
        with mock.patch.object(factory, "sweep", late):
            self.tick()
        self.assertEqual(state.git("branch", "--show-current"), "feature/BL-9")
        self.assertIsNone(self.job("BL-9")["turn"])

    def test_work_the_new_base_already_has_takes_no_commit_with_it(self):
        self.do("start", "BL-1")
        self.do("start", "BL-2", "--after", "BL-1")
        self.turn("BL-1")
        self.finish("BL-1")
        self.turn("BL-2")
        one, two = self.job("BL-1")["worktree"], self.job("BL-2")["worktree"]
        Bases.commit(self, two, "own.txt", "own")
        Bases.commit(self, one, "BL-2.txt", "work")
        self.tick()
        self.assertEqual(state.git("log", "--format=%s", "-2", cwd=two), "own.txt\nBL-2.txt")

    def test_a_branch_only_the_server_has(self):
        self.git("checkout", "-qb", "feature/x")
        Bases.commit(self, self.root, "x.txt", "x")
        self.git("update-ref", "refs/remotes/origin/feature/x", "HEAD")
        self.git("checkout", "-q", "main")
        self.git("branch", "-qD", "feature/x")
        self.do("start", "BL-1", "--branch", "feature/x")
        self.turn("BL-1")
        self.assertTrue(Path(self.job("BL-1")["worktree"], "x.txt").exists())


class Program(FactoryCase):
    def test_on_killed_on_again_and_off(self):
        self.addCleanup(self.do, "off")
        with factory.opened() as db:
            db.execute("delete from factory")
        self.assertIn("no factory", self.do("status", code=1))
        self.git("checkout", "-qb", "feature/by-hand")
        self.do("on", "--parallel", "2")
        self.assertIn("base main", self.do("status"))
        self.do("on")
        self.do("start", "BL-1")
        self.wait(lambda: self.job("BL-1")["turn"] == "ended")
        self.do("say", "BL-1", "slowly")
        self.wait(lambda: factory.works(self.job("BL-1")))
        ticket = self.job("BL-1")["pid"]
        found = subprocess.run(["pgrep", "-f", "factory.py serve"], capture_output=True, text=True)
        ours = [int(p) for p in found.stdout.split()
                if os.path.realpath(f"/proc/{p}/cwd") == self.root]
        self.assertEqual(len(ours), 1)  # switched on twice, there is one
        os.kill(ours[0], signal.SIGKILL)
        self.wait(lambda: not factory.is_on(self.root))
        self.assertIn("ended by itself", self.do("status"))
        self.do("on")
        time.sleep(1.5)
        self.assertEqual(self.job("BL-1")["pid"], ticket)  # it was left alone and taken back
        self.assertIn("running", self.do("status"))
        self.do("pause")
        self.wait(lambda: not factory.works(self.job("BL-1")))
        self.assertIn("paused", self.do("status"))
        self.do("off")
        self.assertIn(": off", self.do("status"))

    def wait(self, what):
        end = time.monotonic() + 20
        while not what():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.1)


if __name__ == "__main__":
    unittest.main()
