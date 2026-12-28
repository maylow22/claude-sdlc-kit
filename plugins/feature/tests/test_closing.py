"""Run from the repository root: python3 -m unittest discover plugins/feature/tests"""
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_baseline  # noqa: E402
import test_sdlc  # noqa: E402
import test_state  # noqa: E402

import closing  # noqa: E402
import content  # noqa: E402
import spend  # noqa: E402

LINT, REVIEW, SECURITY, DOCS, E2E = (f"feature:{n}" for n in (
    "linter", "reviewer", "security-reviewer", "doc-writer", "e2e-tester"))


BACKLOG = Path(__file__).resolve().parent.parent / "tools" / "backlog.py"


def found(what="x is wrong", where="shop.py:3", agent=REVIEW):
    severity = {REVIEW: "blocker", SECURITY: "critical", LINT: "handback"}[agent]
    return json.dumps({"status": "done", "verdict": "HANDBACK" if agent == LINT else "CHANGES",
                       "summary": "no", "findings": [
                           {"severity": severity, "where": where, "what": what, "fix": "f"}]})


class ClosingCase(test_state.Case):
    commit = test_baseline.Baseline.commit
    write, settings_file = test_baseline.Baseline.write, test_baseline.Baseline.settings_file
    scenarios = test_baseline.Baseline.scenarios

    def setUp(self):
        super().setUp()
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@t")
        self.commit(".gitignore", "__pycache__\n")
        self.commit("shop.py", test_baseline.CODE)
        (self.repo / "tests").mkdir()
        self.commit("tests/__init__.py", "")
        self.commit("tests/test_old.py", test_baseline.OLD)

    def agree(self, *skips, by="user"):
        """Up to the approval, with three scenarios whose tests pass over FIXED."""
        self.settings_file(prepare="", junit=test_baseline.UNIT)
        self.ok("start", "BL-7", "--title", "T", "--base", "main")
        self.scenarios({"AC-01": False, "AC-02": True, "AC-03": False})
        self.agent("feature:plan-reviewer", "p1")
        self.ok("approve", ".sdlc/BL-7", "--by", by, *skips)

    def implement(self):
        self.write("shop.py", test_baseline.FIXED)
        self.write("tests/test_new.py", test_baseline.NEW)

    def checks(self, tag="1", agents=(E2E, LINT, REVIEW, DOCS, SECURITY)):
        for agent in agents:
            self.agent(agent, agent + tag)

    def fix(self, source, text="fixed\n"):
        """The author changes a file; returns what the hook said to it."""
        code, out = self.edit("notes.py")
        if code == 0:
            self.assertEqual(self.rows("select step from attempt where return_to='code' "
                                       "order by id desc limit 1"), [(source,)])
            file = self.repo / "notes.py"
            self.write("notes.py", (file.read_text(encoding="utf-8") if file.exists() else "") + text)
        return code, out

    def consult(self):
        self.hook("Stop")
        self.assertEqual(self.steps()[-1][::2], ("consultation", "running"))

    def done(self):
        self.agree()
        self.implement()
        self.checks()
        self.ok("final")

    def ask(self, reply="one more round"):
        self.ok("ask", "What now?")
        self.ok("answer", reply)


class Close(ClosingCase):
    def test_a_proven_ticket_closes_before_and_after_the_commit(self):
        self.done()
        self.assertIn("1/1 requirements · 3/3 scenarios", self.ok("close"))
        self.consult()
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "done")
        self.ok("finish")

    def test_one_failing_or_skipped_or_unlinked_scenario_stops_it(self):
        self.agree(by="yolo")
        self.implement()
        bad = {
            "AC-02 RED": test_baseline.NEW.replace("[1, 3]), 2", "[1, 3]), 5"),
            "AC-01 NOT RUN": test_baseline.NEW.replace(
                "    def test_bl7_ac01", "    @unittest.skip('later')\n    def test_bl7_ac01"),
            "AC-03 NOT RUN": test_baseline.NEW.replace("ac03", "gone")}
        for n, (what, tests) in enumerate(bad.items()):
            with self.subTest(what=what):
                self.write("tests/test_new.py", tests)
                self.checks(str(n))
                self.assertEqual(self.tool("final")[0], 1)
                self.refused(what, "close")
                self.assertIn("2/3 scenarios", self.tool("close")[1])
                self.consult()  # the result is shown even when it is not good enough
                self.refused("is not proven", "finish")

    def test_a_change_after_the_final_run_takes_its_results_back(self):
        self.done()
        self.write("shop.py", test_baseline.FIXED + "\n")
        out = self.tool("close")[1]
        self.assertIn("AC-01 STALE", out)
        self.assertIn("step security ran before the last change", out)

    def test_paperwork_changes_nothing(self):
        self.done()
        self.write(".sdlc/BL-7/summary.md", "s")
        self.write("BACKLOG.done.md", "### BL-7 — T\n")
        self.ok("close")

    def test_a_broken_test_of_somebody_else_does_not_count_but_a_new_one_does(self):
        self.commit("tests/test_sick.py", test_baseline.OLD.replace("import shop", "assert False"))
        self.done()
        self.assertIn("1 failed", self.ok("status"))
        self.write("tests/test_other.py", test_baseline.OLD.replace("import shop", "assert False"))
        self.checks("2")
        code, out = self.tool("final")
        self.assertEqual(code, 1)
        self.assertIn("failed before the change too: test_sick", out.replace("tests.", ""))
        self.assertIn("FAILING tests.test_other.Old", out)

    def test_without_a_runner_only_a_person_can_confirm(self):
        self.agree()
        self.implement()
        self.settings_file(prepare="")
        self.checks()
        self.assertEqual(self.tool("final")[0], 1)
        self.refused("no `junit` command", "close")
        self.refused("verified by a test", "observed", "AC-01", "pass", "I saw it")
        out = self.ok("final", "--junit", test_baseline.UNIT)  # a ticket that brought the first tests
        self.assertIn("never ran in a clean worktree", out)
        self.ok("close")

    def test_commands_a_ticket_had_to_name_are_there_for_the_next_one(self):
        self.agree()
        self.implement()
        self.settings_file()
        self.ok("project", "searched", "no tests")
        named = ("--junit", test_baseline.UNIT, "--prepare", "true")
        self.ok("baseline", *named)
        self.checks()
        self.ok("final", *named)
        self.assertEqual(json.loads((self.repo / ".sdlc/project.json").read_text())["commands"],
                         {"prepare": "true", "junit": test_baseline.UNIT})
        self.assertNotIn("searched", self.ok("project", "show"))
        self.ok("close")

    def test_a_manual_scenario_needs_what_the_user_saw_over_this_content(self):
        self.agree()
        self.scenarios({"AC-01": False}, level="manual")
        self.ok("approve", ".sdlc/BL-7", "--by", "user")
        self.implement()
        self.checks()
        self.ok("final")
        self.refused("not observed it yet", "close")
        self.ok("observed", "AC-01", "fail", "nothing happened")
        self.refused("AC-01 REJECTED", "close")
        self.ok("observed", "AC-01", "pass", "works")
        self.ok("close")
        self.write("shop.py", "")
        self.refused("AC-01 STALE", "close")

    def test_a_new_revision_needs_a_new_final_run(self):
        self.done()
        file = self.repo / ".sdlc" / "BL-7" / "requirements.json"
        doc = json.loads(file.read_text(encoding="utf-8"))
        doc["requirements"][0]["text"] = "another"
        file.write_text(json.dumps(doc), encoding="utf-8")
        self.refused("needs a new approval", "close")
        self.ok("approve", ".sdlc/BL-7", "--by", "user")
        self.refused("STALE", "close")

    def test_an_unanswered_security_hole_stops_it(self):
        self.agree()
        self.implement()
        self.checks(agents=(E2E, LINT, REVIEW, DOCS))
        self.agent(SECURITY, "s1", found(agent=SECURITY))
        self.ok("final")
        self.refused("critical or high", "close")
        self.consult()
        self.ask("it does not hold, the input is ours")
        self.ok("close")

    def test_the_archive_takes_the_ticket_only_when_it_is_proven(self):
        def move(ticket):
            return self.hook("PreToolUse", tool_name="Edit", tool_input={
                "file_path": "BACKLOG.done.md", "new_string": f"### {ticket} — T\n"})

        self.agree()
        self.implement()
        self.assertEqual(move("BL-7")[0], 2)
        self.assertEqual(move("BL-70")[0], 0)
        own = {"file_path": "backlog/BL-7.md", "new_string": "# BL-7 — T\n**Closed:** today\n"}
        self.assertEqual(self.hook("PreToolUse", tool_name="Edit", tool_input=own)[0], 2)
        own["new_string"] = "**Branch:** x"
        self.assertEqual(self.hook("PreToolUse", tool_name="Edit", tool_input=own)[0], 0)
        self.checks()
        self.ok("final")
        self.assertEqual(move("BL-7")[0], 0)

    def test_the_backlog_tool_closes_it_only_when_it_is_proven(self):
        def close(how):
            return subprocess.run([sys.executable, str(BACKLOG), "close", "BL-7", "--as", how],
                                  cwd=self.repo, capture_output=True, text=True)

        self.write("backlog/README.md", "<!-- sdlc-backlog: BL -->\n")
        self.write("backlog/BL-7.md", "# BL-7 — T\n**Priority:** low\n")
        self.agree()
        self.implement()
        done = close("done")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("BL-7 cannot be closed", done.stderr)
        self.checks()
        self.ok("final")
        done = close("done")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.ok("close")  # the closing itself is no change that would outdate the checks

    def test_doubts_about_the_original_code_are_said_and_do_not_stop_it(self):
        self.done()
        self.assertIn("nobody knows what its test says", self.ok("close"))
        self.ok("baseline")
        self.assertNotIn("note:", self.ok("close"))


class Partly(ClosingCase):
    """The acceptance of the whole redesign: a part that is missing cannot be overlooked."""
    CODE = """def export(user, month):
    if user != "admin":
        raise PermissionError
    return "id,name\\n" + "".join(f'{i},"{n}"\\n' for d, i, n in ROWS if d.startswith(month))


ROWS = [("2026-01-01", 1, "Žižka, a.s."), ("2026-01-31", 2, "Novak"), ("2026-02-01", 3, "B")]
"""
    TESTS = """import unittest

import invoices


class Export(unittest.TestCase):
    def test_bl9_ac01(self):
        self.assertIn('1,"', invoices.export("admin", "2026-01"))

    def test_bl9_ac02(self):
        self.assertNotIn("3,", invoices.export("admin", "2026-01"))

    def test_bl9_ac03(self):
        self.assertRaises(PermissionError, invoices.export, "guest", "2026-01")

    def test_bl9_ac04(self):
        self.assertIn("Žižka, a.s.", invoices.export("admin", "2026-01"))
"""

    def test_a_part_is_counted_and_does_not_close(self):
        self.settings_file(prepare="", junit=test_baseline.UNIT)
        self.ok("start", "BL-9", "--title", "Export", "--base", "main")
        doc = self.doc()
        for i, key in enumerate(("AC-01", "AC-02", "AC-03", "AC-04"), 1):
            link = f"tests/test_invoices.py::Export::test_bl9_ac0{i}"
            next(s for r in doc["requirements"] for s in r["scenarios"]
                 if s["id"] == key)["tests"] = [link]
        folder = self.repo / ".sdlc" / "BL-9"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "requirements.json").write_text(json.dumps(doc), encoding="utf-8")
        self.agent("feature:plan-reviewer", "p1")
        self.ok("approve", ".sdlc/BL-9", "--by", "user")
        self.write("invoices.py", self.CODE.replace("Žižka", "Zizka"))
        self.write("tests/test_invoices.py", self.TESTS)
        self.checks()
        self.assertEqual(self.tool("final")[0], 1)
        out = self.tool("close")[1]
        self.assertIn("2/3 requirements · 3/4 scenarios", out)
        self.assertIn("CANNOT BE CLOSED", out)
        self.assertEqual(self.edit("invoices.py")[0], 0)
        self.write("invoices.py", self.CODE)
        self.checks("2")
        self.ok("final")
        self.assertIn("3/3 requirements · 4/4 scenarios", self.ok("close"))

    def doc(self):
        def requirement(number, *keys):
            return {"id": f"FR-0{number}", "text": f"part {number}", "from": ["S-01"], "scenarios": [
                {**test_sdlc.scenario(1), "id": key, "new_behavior": True,
                 "check": {"level": "unit", "how": "h"}} for key in keys]}

        return {"schema": 1, "ticket": "BL-9", "title": "Export",
                "source": {"kind": "text", "ref": "x", "text": "export"},
                "clauses": [{"id": "S-01", "kind": "done_when", "text": "export"}],
                "requirements": [requirement(1, "AC-01", "AC-02"), requirement(2, "AC-03"),
                                 requirement(3, "AC-04")]}


class Returns(ClosingCase):
    def test_a_fix_runs_everything_after_it_again(self):
        self.done()
        self.consult()
        self.assertEqual(self.fix("consultation")[0], 0)
        self.assertEqual(self.launch(REVIEW)[0], 2)
        self.refused("something has changed since e2e", "final")
        self.refused("has run in this ticket", "step", "skip", "e2e", "--reason", "small")
        self.checks("2")
        self.ok("final")
        self.ok("close")

    def test_documentation_sends_only_security_around_again(self):
        self.done()
        self.assertEqual(self.launch(DOCS)[0], 0)
        self.hook("SubagentStart", agent_type=DOCS, agent_id="d2")
        self.write("README.md", "docs")
        self.stop(DOCS, "d2", json.dumps({"status": "done", "verdict": "WRITTEN", "summary": "s",
                                          "files": ["README.md"]}))
        self.refused("something has changed since security", "final")
        self.agent(SECURITY, "s2")
        self.ok("final")

    def test_a_check_that_changed_nothing_sends_nobody_around(self):
        self.done()
        self.agent(DOCS, "d2")
        self.assertEqual(self.launch(SECURITY)[0], 0)
        self.hook("SubagentStart", agent_type=SECURITY, agent_id="s2")
        self.stop(SECURITY, "s2", test_state.good(SECURITY))
        self.ok("final")

    def test_a_change_by_hand_counts_as_one_of_the_code(self):
        self.agree()
        self.implement()
        self.checks(agents=(E2E, LINT))
        self.write("shop.py", test_baseline.FIXED + "\n")
        self.assertIn("since e2e", self.launch(REVIEW)[1])

    def rounds(self, source, agent, count, what):
        for n in range(count):
            self.checks(f"{what}{n}", (E2E, LINT))
            self.agent(agent, f"{agent}{what}{n}", found(f"{what} {n} {'qwertyuiop'[n] * 40}"))
            yield self.fix(source)

    def test_after_two_rounds_a_person_decides(self):
        self.agree()
        self.implement()
        codes = [code for code, _ in self.rounds("review", REVIEW, 3, "a")]
        self.assertEqual(codes, [0, 0, 2])
        self.assertIn("2 times already", self.fix("review")[1])
        self.ask()
        self.assertEqual(self.fix("review")[0], 0)
        codes = [code for code, _ in self.rounds("review", REVIEW, 3, "b")]
        self.assertEqual(codes, [0, 0, 2])

    def test_a_question_from_the_middle_of_the_code_is_not_that_decision(self):
        self.agree()
        self.implement()
        list(self.rounds("review", REVIEW, 1, "a"))
        with closing.runs.opened() as db:
            run = closing.runs.mine(db)
            code = closing.runs.latest(db, run, "code")["id"]
            db.execute("insert into decision(run, attempt, kind, text, answer, answered_by, asked, "
                       "answered, seen) values(?,?,'question','q','a','user','x','x',?)",
                       (run["id"], code, code))
        self.checks("z", (E2E, LINT))
        self.agent(REVIEW, "rz", found("second"))
        self.assertEqual(self.fix("review")[0], 0)
        self.checks("y", (E2E, LINT))
        self.agent(REVIEW, "ry", found("third time something else"))
        self.assertEqual(self.fix("review")[0], 2)

    def test_the_same_finding_twice_goes_to_a_person_at_once(self):
        self.agree()
        self.implement()
        self.checks(agents=(E2E, LINT))
        self.agent(REVIEW, "r1", found("total forgets the first order", "shop.py:3"))
        self.assertEqual(self.fix("review")[0], 0)
        self.checks("2", (E2E, LINT))
        self.agent(REVIEW, "r2", found("total still forgets the first order", "shop.py:9"))
        self.assertIn("the same thing again", self.fix("review")[1])

    def test_another_round_gets_the_difference_and_the_old_findings(self):
        self.agree()
        self.implement()
        self.assertIn("first round", self.ok("again", "review"))
        self.checks(agents=(E2E, LINT))
        self.agent(REVIEW, "r1", found("total is wrong"))
        self.fix("review", "only this\n")
        out = self.ok("again", "review")
        self.assertIn("[blocker] shop.py:3 — total is wrong", out)
        command = next(t.split() for t in out.splitlines() if "git diff" in t)
        diff = closing.runs.git(*command[1:], cwd=self.repo)
        self.assertIn("+only this", diff)
        self.assertNotIn("shop.py", diff)


class Tree(ClosingCase):
    def test_it_covers_new_files_and_leaves_the_index_alone(self):
        first = content.tree(self.repo)
        self.write("new.py", "1")
        second = content.tree(self.repo)
        self.assertNotEqual(first, second)
        self.assertIn("?? new.py", closing.runs.git("status", "--porcelain", cwd=self.repo))
        self.write("BACKLOG.md", "1")
        self.write(".sdlc/x", "1")
        self.write("__pycache__/x", "1")
        self.assertEqual(content.tree(self.repo), second)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")
        self.assertEqual(content.tree(self.repo), second)


class Limit(ClosingCase):
    def transcript(self, *rows):
        folder = self.home / "log"
        (folder / "one" / "subagents").mkdir(parents=True, exist_ok=True)
        for name, tokens, key, when in rows:
            with open(folder / name, "a", encoding="utf-8") as file:
                file.write(json.dumps({"type": "assistant", "timestamp": when, "message": {
                    "id": key, "usage": {"input_tokens": tokens, "output_tokens": 0}}}) + "\n")
        return str(folder / "one.jsonl")

    def test_each_answer_is_counted_once_and_only_since_the_start(self):
        log = self.transcript(("one.jsonl", 9, "old", "2020-01-01T00:00:00Z"),
                              ("one.jsonl", 10, "a", "2030-01-01T00:00:00Z"),
                              ("one.jsonl", 10, "a", "2030-01-01T00:00:00Z"),
                              ("one/subagents/f.jsonl", 10, "a", "2030-01-01T00:00:00Z"),
                              ("one/subagents/f.jsonl", 5, "b", "2030-01-01T00:00:00Z"))
        self.assertEqual(spend.measure(log, "2025-01-01T00:00:00+00:00"), 15)

    def test_the_limit_stops_the_next_step_until_the_user_says_so(self):
        self.agree()
        self.implement()
        self.write(".sdlc/project.json", json.dumps({"schema": 1, "limits": {"tokens": 100}}))
        log = self.transcript(("one.jsonl", 101, "a", "2030-01-01T00:00:00Z"))

        def launch():
            return self.hook("PreToolUse", tool_name="Agent", transcript_path=log,
                             tool_input={"subagent_type": E2E})

        for _ in range(2):
            code, out = launch()
            self.assertEqual(code, 2)
            self.assertIn("its limit is", out)
        self.ask("go on")
        self.assertEqual(launch()[0], 0)
        self.assertEqual(self.rows("select cap, capped from run"), [(201, None)])


if __name__ == "__main__":
    unittest.main()
