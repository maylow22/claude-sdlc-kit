"""Run from the repository root: python3 -m unittest discover plugins/feature/tests"""
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_state  # noqa: E402

import project  # noqa: E402


class ProjectCase(unittest.TestCase):
    git, tool = test_state.Case.git, test_state.Case.tool
    ok, refused = test_state.Case.ok, test_state.Case.refused

    def setUp(self):
        test_state.Case.setUp(self)
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@t")
        self.commit("check.sh", "exit 0\n")

    def commit(self, name, content):
        (self.repo / name).write_text(content, encoding="utf-8")
        self.git("add", name)
        self.git("commit", "-q", "-m", name)

    def worktrees(self):
        return project.runs.git("worktree", "list", "--porcelain").count("worktree ")

    def audit(self, commands=None, **items):
        """Everything not named is a gap nobody proved anything about."""
        rows = [{"id": name, "state": "missing", "evidence": [], "finding": "none", "impact": "bad",
                 "fix": "ticket", "proposal": "add it", **items.get(name, {})}
                for name in project.ITEMS]
        text = json.dumps({"summary": "s", "items": rows, "commands": commands or {}})
        with mock.patch("sys.stdin", io.StringIO(text)):
            return self.tool("project", "audit")

    def item(self, name):
        return next(i for i in project.last_audit()[0]["items"] if i["id"] == name)

    def settings(self):
        return json.loads((self.repo / ".sdlc" / "project.json").read_text(encoding="utf-8"))


class Commands(ProjectCase):
    def start(self, ticket):
        return self.ok("start", ticket, "--title", "t", "--base", "main")

    def test_a_ticket_has_the_commands_looked_for_only_once(self):
        self.assertIn("commands only", self.start("BL-1"))
        self.ok("drop", "BL-1")
        self.refused("one sentence", "project", "searched", " ")
        self.ok("project", "searched", "no tests here")
        self.assertIn("searched: no tests here", self.ok("project", "show"))
        self.assertNotIn("commands only", self.start("BL-2"))

    def test_a_repository_without_a_commit_is_refused(self):
        self.git("checkout", "-q", "--orphan", "new")
        self.refused("no commit yet", "start", "BL-1", "--title", "t", "--base", "main")

    def test_saved_commands_need_no_search(self):
        self.ok("project", "set", "prepare", "")
        self.assertIn("commands only", self.start("BL-1"))
        self.ok("drop", "BL-1")
        self.ok("project", "try", "sh check.sh")
        self.ok("project", "set", "junit", "sh check.sh")
        self.assertNotIn("commands only", self.start("BL-2"))


class Trial(ProjectCase):
    def test_commands_run_in_a_clean_copy_of_the_commit(self):
        (self.repo / "local.txt").write_text("only here", encoding="utf-8")
        code, out = self.tool("project", "try", "--prepare", "touch ready",
                              "test -e ready && ! test -e local.txt && sh check.sh")
        self.assertEqual(code, 0, out)
        self.assertFalse((self.repo / "ready").exists())
        self.assertEqual(self.worktrees(), 1)

    def test_a_failed_prepare_stops_the_rest(self):
        code, out = self.tool("project", "try", "--prepare", "exit 3", "sh check.sh")
        self.assertEqual(code, 3)
        self.assertNotIn("$ sh check.sh", out)

    def test_a_failure_is_returned_even_when_the_last_command_passes(self):
        self.assertEqual(self.tool("project", "try", "exit 4", "true")[0], 4)

    def test_time_runs_out_and_a_server_left_behind_does_not_hang_it(self):
        self.assertEqual(self.tool("project", "try", "--timeout", "0.3", "sleep 30")[0], 124)
        self.assertEqual(self.tool("project", "try", "sleep 30 & echo up")[0], 0)
        self.assertEqual(self.worktrees(), 1)

    def test_the_worktree_of_a_killed_run_is_tidied_by_the_next_one(self):
        folder = Path(tempfile.gettempdir()).resolve() / f"{project.PREFIX}999999999-x"
        self.git("worktree", "add", "-q", "--detach", str(folder / "tree"))
        self.assertEqual(self.worktrees(), 2)
        self.ok("project", "try", "true")
        self.assertEqual(self.worktrees(), 1)
        self.assertFalse(folder.exists())

    def test_without_commands_it_proves_the_saved_ones(self):
        self.refused("no `test`", "project", "try")
        self.ok("project", "try", "--prepare", "touch ready", "test -e ready")
        self.ok("project", "set", "prepare", "touch ready")
        self.ok("project", "set", "test", "test -e ready")
        self.assertIn("run: exit 0", self.ok("project", "try"))


class Audit(ProjectCase):
    def test_ok_needs_a_command_that_ran_here_and_passed(self):
        passing = {"state": "ok", "evidence": [{"command": "sh check.sh"}], "fix": "none"}
        self.audit(tests=passing)
        self.assertEqual(self.item("tests")["state"], "unknown")
        self.ok("project", "try", "sh check.sh")
        self.audit(tests=passing)
        self.assertEqual(self.item("tests")["state"], "ok")

        self.commit("check.sh", "exit 1\n")  # the old result says nothing about this commit
        self.audit(tests=passing)
        self.assertEqual(self.item("tests")["state"], "unknown")
        self.tool("project", "try", "sh check.sh")
        self.audit(tests=passing)
        self.assertEqual(self.item("tests")["why"], "a command in its evidence failed")

    def test_a_file_proves_documentation_but_not_tests(self):
        proof = {"state": "ok", "evidence": [{"path": "check.sh:1"}], "fix": "none"}
        self.audit(docs=proof, tests=proof, rules={**proof, "evidence": [{"path": "../s.sqlite3"}]})
        self.assertEqual([self.item(i)["state"] for i in ("docs", "tests", "rules")],
                         ["ok", "unknown", "unknown"])

    def test_no_tests_and_broken_tests_are_told_apart(self):
        self.tool("project", "try", "exit 1")
        broken = {"state": "broken", "evidence": [{"command": "exit 1"}]}
        out = self.audit(tests=broken)[1]
        self.assertIn("tests: broken", out)
        self.assertIn("exit 1 · exit 1", out)
        self.assertIn("tests: missing", self.audit()[1])
        self.audit(tests={"state": "broken"})
        self.assertEqual(self.item("tests")["state"], "unknown")

    def test_a_malformed_one_is_refused_with_the_reason(self):
        for change, reason in (({"state": "fine"}, "state must be"), ({"fix": "none"}, "needs an"),
                               ({"evidence": ["x"]}, "evidence is"), ({"extra": 1}, "exactly")):
            with self.subTest(reason=reason):
                code, out = self.audit(tests=change)
                self.assertEqual(code, 1)
                self.assertIn(reason, out)
        code, out = self.audit(tests={"id": "docs"})
        self.assertIn("exactly once", out)
        self.assertIsNone(project.last_audit())


class Settled(ProjectCase):
    def test_a_filed_gap_is_not_filed_again(self):
        self.audit()
        self.ok("project", "link", "tests", "BL-7")
        out = self.audit()[1]
        self.assertIn("filed as BL-7", out)
        self.assertNotIn("tests", out.split("to settle:")[1])
        self.refused("already filed as BL-7", "project", "link", "tests", "BL-8")

        (self.repo / "BACKLOG.done.md").write_text("### BL-7 — Tests\n", encoding="utf-8")
        out = self.ok("project", "show")
        self.assertIn("BL-7 was closed and the gap is still here", out)
        self.ok("project", "link", "tests", "BL-8")

        (self.repo / "backlog").mkdir()
        file = self.repo / "backlog" / "BL-8.md"
        file.write_text("# BL-8 — Tests\n**Priority:** low\n", encoding="utf-8")
        self.assertNotIn("BL-8 was closed", self.ok("project", "show"))
        file.write_text("# BL-8 — Tests\n**Closed:** today\n", encoding="utf-8")
        self.assertIn("BL-8 was closed", self.ok("project", "show"))

    def test_a_decision_holds_until_the_state_changes(self):
        self.audit()
        self.ok("project", "decide", "e2e", "a library")
        self.assertIn("decided: a library", self.audit()[1])
        self.tool("project", "try", "exit 1")
        out = self.audit(e2e={"state": "broken", "evidence": [{"command": "exit 1"}]})[1]
        self.assertIn("decided while it was missing", out)
        self.assertIn("e2e", out.split("to settle:")[1])

    def test_a_command_set_by_hand_stays(self):
        self.ok("project", "try", "sh check.sh")
        self.ok("project", "set", "test", "sh check.sh")
        data = self.settings()
        data["commands"]["test"], data["mine"] = "sh check.sh --all", {"x": 1}
        (self.repo / ".sdlc" / "project.json").write_text(json.dumps(data), encoding="utf-8")
        self.assertIn("SET BY HAND", self.audit(commands={"test": "sh check.sh"})[1])
        self.refused("already set", "project", "set", "test", "sh check.sh")
        self.ok("project", "set", "prepare", "")
        self.assertEqual(self.settings()["commands"],
                         {"test": "sh check.sh --all", "prepare": ""})
        self.assertEqual(self.settings()["mine"], {"x": 1})
        self.ok("project", "set", "test", "sh check.sh", "--replace")

    def test_a_command_that_never_worked_cannot_be_set(self):
        self.refused("never ran", "project", "set", "test", "sh check.sh")
        self.tool("project", "try", "--prepare", "exit 1", "true")
        self.refused("exit 1", "project", "set", "prepare", "exit 1")
        self.tool("project", "try", "no-such-tool-here")
        self.refused("exit 127", "project", "set", "test", "no-such-tool-here")


class Agent(unittest.TestCase):
    def test_the_agent_knows_every_item_and_value(self):
        text = (test_state.PLUGIN / "agents" / "auditor.md").read_text(encoding="utf-8")
        for word in (*project.ITEMS, *project.STATES, *project.FIXES):
            with self.subTest(word=word):
                self.assertIn(f"`{word}`", text)


if __name__ == "__main__":
    unittest.main()
