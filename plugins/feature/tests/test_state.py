"""Run from the repository root: python3 -m unittest discover plugins/feature/tests"""
import concurrent.futures
import contextlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PLUGIN = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(PLUGIN / "tools"), str(PLUGIN / "hooks")]
import report  # noqa: E402
import sdlc  # noqa: E402
import sdlc_hook  # noqa: E402

PASS = {
    "feature:plan-reviewer": "PASS", "feature:e2e-tester": "SKIPPED", "feature:linter": "CLEAN",
    "feature:reviewer": "PASS", "feature:doc-writer": "NOTHING",
    "feature:security-reviewer": "PASS"}


def good(agent, **extra):
    return json.dumps({"status": "done", "verdict": PASS[agent], "summary": "fine", **extra})


def author(**result):
    return json.dumps({"status": "done", "summary": "written", **result})


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.repo = self.home / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty",
                 "-m", "init")
        env = mock.patch.dict(os.environ, {
            "SDLC_DB": str(self.home / "s.sqlite3"), "CLAUDE_CONFIG_DIR": str(self.home / "c"),
            "CLAUDE_CODE_SESSION_ID": "one"})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)

    def tool(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = sdlc.main(list(args))
        return code, out.getvalue()

    def ok(self, *args):
        code, out = self.tool(*args)
        self.assertEqual(code, 0, out)
        return out

    def refused(self, text, *args):
        code, out = self.tool(*args)
        self.assertEqual(code, 1, out)
        self.assertIn(text, out)

    def hook(self, name, session=None, **event):
        event = {"hook_event_name": name, "session_id": session or os.environ.get(
            "CLAUDE_CODE_SESSION_ID"), "cwd": str(self.repo), **event}
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(event))), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = sdlc_hook.main()
        return code, out.getvalue()

    def launch(self, agent):
        return self.hook("PreToolUse", tool_name="Agent", tool_input={"subagent_type": agent})

    def stop(self, agent, name, message, **extra):
        return self.hook("SubagentStop", agent_type=agent, agent_id=name,
                         last_assistant_message=message, **extra)

    def agent(self, agent, name, message=None):
        self.assertEqual(self.launch(agent)[0], 0)
        self.hook("SubagentStart", agent_type=agent, agent_id=name)
        self.assertEqual(self.stop(agent, name, message or good(agent))[0], 0)

    def launch_fork(self, first_line):
        return self.hook("PreToolUse", tool_name="Agent", tool_input={
            "subagent_type": "fork", "prompt": first_line + "\nDo it."})

    def tell(self, agent, text, **extra):
        return self.hook("PreToolUse", tool_name="SendMessage",
                         tool_input={"to": agent, "message": text}, **extra)

    def fork(self, step, name, **result):
        code, out = self.launch_fork(f"step:{step}")
        self.assertEqual(code, 0, out)
        self.assertIn("one JSON object", self.hook("SubagentStart", agent_type="fork",
                                                   agent_id=name)[1])
        self.assertEqual(self.stop("fork", name, author(**result)), (0, ""))

    def rows(self, sql, *args):
        with contextlib.closing(sqlite3.connect(os.environ["SDLC_DB"])) as db:
            return db.execute(sql, args).fetchall()

    def steps(self):
        return self.rows("select step, round, state from attempt order by id")

    def exempt(self, ticket="BL-7"):
        folder = self.repo / ".sdlc" / ticket
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "decisions.md").write_text("Scenarios: none — a text\n", encoding="utf-8")

    def to_plan_review(self):
        self.ok("start", "BL-7", "--title", "T", "--base", "main")
        self.exempt()
        self.fork("plan", "plan1")
        self.agent("feature:plan-reviewer", "p1")

    def to_code(self, *skips, by="user"):
        self.to_plan_review()
        self.ok("approve", ".sdlc/BL-7", "--by", by, *skips)
        self.fork("code", "code1")


class Run(Case):
    def test_whole_run(self):
        self.to_code("--skip", "e2e=no UI", "--skip", "docs=nothing to say")
        for name, agent in (("l", "feature:linter"), ("r", "feature:reviewer"),
                            ("s", "feature:security-reviewer")):
            self.agent(agent, name)
        self.refused("consultation has no saved result", "finish")
        self.ok("final")
        self.ok("step", "start", "consultation")
        self.ok("step", "end", "consultation", "--summary", "ok")
        self.ok("finish")
        self.assertEqual(self.rows("select state from run"), [("done",)])
        self.ok("start", "BL-7", "--title", "again", "--base", "main")

    def test_plan_waits_for_valid_requirements(self):
        self.ok("start", "BL-7", "--title", "T", "--base", "main")
        self.assertIn("requirements do not hold", self.launch_fork("step:plan")[1])
        self.assertEqual(self.steps(), [("requirements", 1, "running")])

    def test_step_out_of_order_is_refused_in_both_ways(self):
        self.to_plan_review()
        self.assertIn("step approval has not run", self.launch_fork("step:code")[1])
        code, out = self.launch("feature:linter")
        self.assertEqual(code, 2)
        self.assertIn("step approval has not run", out)
        code, _ = self.hook("PreToolUse", tool_name="Workflow",
                            tool_input={"name": "feature:code-review"})
        self.assertEqual(code, 2)
        self.assertEqual(self.launch("Explore")[0], 0)

    def test_step_without_a_result_stops_the_next_one(self):
        self.to_code()
        self.assertEqual(self.launch_fork("step:code from consultation: x")[0], 2)
        self.agent("feature:e2e-tester", "e")
        self.assertEqual(self.launch_fork("step:code from e2e: x")[0], 0)
        self.assertIn("step code is still running", self.launch("feature:e2e-tester")[1])
        self.ok("step", "interrupt", "code")
        self.assertIn("code ended as interrupted", self.launch("feature:e2e-tester")[1])

    def test_agent_cannot_report_a_checking_step(self):
        self.to_code()
        self.refused("recorded by the hook", "step", "start", "e2e")
        self.refused("not running", "step", "end", "e2e", "--summary", "fine")
        self.launch("feature:e2e-tester")
        self.refused("not yours to end", "step", "end", "e2e", "--summary", "fine")

    def test_return_keeps_the_reason_and_starts_a_round(self):
        self.to_code("--skip", "e2e=x")
        self.agent("feature:linter", "l", good("feature:linter", verdict="HANDBACK", findings=[
            {"severity": "handback", "where": "a:1", "what": "type"}]))
        self.assertIn("already has a saved result", self.launch_fork("step:code")[1])
        self.assertEqual(self.launch_fork("step:code from lint: a type error")[0], 0)
        self.assertEqual(self.rows("select verdict, return_to, return_reason from attempt "
                                   "where step='lint'"), [("HANDBACK", "code", "a type error")])
        self.assertEqual(self.steps()[-1], ("code", 2, "running"))
        self.assertIn("[handback] a:1 — type", self.ok("status"))

    def test_dropping_steps(self):
        self.to_plan_review()
        self.refused("only the user can drop the security", "approve", ".sdlc/BL-7", "--by",
                     "yolo", "--skip", "security=trivial")
        self.assertEqual(self.steps()[-1][0], "plan-review")  # nothing of the approval is left
        self.ok("approve", ".sdlc/BL-7", "--by", "user", "--skip", "security=trivial")
        self.refused("always runs", "step", "skip", "code", "--reason", "x")

    def test_refused_approval_leaves_the_requirements_untouched(self):
        self.ok("start", "X-1", "--title", "T", "--base", "main")
        folder = self.repo / ".sdlc" / "X-1"
        folder.mkdir(parents=True)
        (folder / "requirements.json").write_text(json.dumps({
            "schema": 1, "ticket": "X-1", "title": "T",
            "source": {"kind": "text", "ref": "X-1", "text": "it works"},
            "clauses": [{"id": "S-01", "kind": "done_when", "text": "it works"}],
            "requirements": [{"id": "FR-01", "text": "works", "from": ["S-01"], "scenarios": [
                {"id": "AC-01", "given": "g", "when": "w", "then": "t", "new_behavior": True,
                 "check": {"level": "unit", "how": "h"}}]}]}), encoding="utf-8")
        self.refused("no saved review", "approve", ".sdlc/X-1", "--by", "user")
        self.assertNotIn("approved", json.loads((folder / "requirements.json").read_text()))
        self.fork("plan", "plan1")
        self.agent("feature:plan-reviewer", "p")
        self.ok("approve", ".sdlc/X-1", "--by", "user")
        self.assertEqual(self.rows("select revision, approved_by from run"), [(1, "user")])
        doc = json.loads((folder / "requirements.json").read_text())
        doc["title"] = "other"
        (folder / "requirements.json").write_text(json.dumps(doc))
        self.assertIn("CHANGED since revision 1", self.launch_fork("step:code")[1])

    def test_test_result_comes_from_the_command(self):
        self.to_code()
        script = "import sys; print('three failed'); sys.exit(3)"
        code, out = self.tool("test", "--scenario", "AC-01", "--", sys.executable, "-c", script)
        self.assertEqual(code, 3)
        self.assertIn("three failed", out)
        self.assertEqual(self.tool("test", "--", "/does/not/exist")[0], 127)
        self.assertEqual(self.rows("select exit_code, output, scenarios from evidence")[0],
                         (3, "three failed\n", '["AC-01"]'))

    def test_database_is_private(self):
        self.ok("start", "BL-7", "--title", "T", "--base", "main")
        self.assertEqual(os.stat(os.environ["SDLC_DB"]).st_mode & 0o077, 0)

    def test_unknown_schema_is_refused(self):
        self.ok("start", "BL-7", "--title", "T", "--base", "main")
        with contextlib.closing(sqlite3.connect(os.environ["SDLC_DB"])) as db:
            db.execute("pragma user_version=99")
        self.refused("update the plugin", "status")


class Guard(Case):
    """What the main agent may not do on its own while a ticket is open or about to be."""

    def edit(self, path, tool="Edit", key="file_path", **extra):
        return self.hook("PreToolUse", tool_name=tool, tool_input={key: str(path)}, **extra)

    def ask_for(self, args="BL-7 --fast"):
        self.assertEqual(self.hook("UserPromptSubmit", prompt=f"/feature:start {args}"), (0, ""))

    def test_code_is_changed_only_by_an_agent_of_the_run(self):
        self.to_code()
        for call in (("a.py",), (self.repo / "b" / "a.py", "Write"),
                     ("a.ipynb", "NotebookEdit", "notebook_path"), (".sdlc/../a.py",)):
            code, out = self.edit(*call)
            self.assertEqual(code, 2, call)
            self.assertIn("step:<plan|code>", out)
        for path in (".sdlc/BL-7/plan.md", "BACKLOG.md", "BACKLOG.done.md", self.home / "x.txt"):
            self.assertEqual(self.edit(path)[0], 0, path)
        self.assertEqual(self.edit("a.py", agent_id="f1", agent_type="fork")[0], 0)
        self.assertEqual(self.edit("a.py", session="other")[0], 0)

    def test_without_forks_the_main_agent_writes_the_code(self):
        self.to_code()
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_FORK_SUBAGENT": "0"}):
            self.assertEqual(self.edit("a.py")[0], 0)

    def test_nothing_of_the_workflow_starts_before_the_run_is_open(self):
        self.ask_for()
        for code, out in (self.edit("a.py"), self.launch("feature:reviewer"),
                          self.launch_fork("step:plan"),
                          self.hook("PreToolUse", tool_name="Workflow",
                                    tool_input={"name": "feature:plan-review"})):
            self.assertEqual(code, 2)
            self.assertIn("BL-7 --fast", out)
        self.assertEqual(self.launch("Explore")[0], 0)
        self.assertEqual(self.edit("BACKLOG.md")[0], 0)
        self.ok("start", "BL-7", "--title", "t", "--base", "main")
        self.assertIn("step:<plan|code>", self.edit("a.py")[1])

    def test_the_skill_started_by_the_model_counts_the_same(self):
        self.hook("PreToolUse", tool_name="Skill",
                  tool_input={"skill": "feature:start", "args": "BL-7"})
        self.assertEqual(self.edit("a.py")[0], 2)

    def test_other_prompts_and_commands_leave_no_trace(self):
        for prompt in ("read /feature:start for me", "/feature:startle x", "/feature:commit"):
            self.hook("UserPromptSubmit", prompt=prompt)
        self.hook("PreToolUse", tool_name="Skill", tool_input={"skill": "feature:wiki"})
        self.assertFalse(Path(os.environ["SDLC_DB"]).exists())
        self.assertEqual(self.edit("a.py")[0], 0)

    def test_a_task_given_up_frees_the_session(self):
        self.refused("no ticket is waiting", "drop")
        self.ask_for()
        self.ok("drop")
        self.assertEqual(self.edit("a.py")[0], 0)

    def test_the_next_ticket_does_not_write_into_the_run_of_the_last_one(self):
        self.to_plan_review()
        self.ask_for("BL-8")
        self.assertIn("BL-8", self.launch("feature:plan-reviewer")[1])
        self.ok("resume", "BL-7")
        self.assertEqual(self.launch("feature:plan-reviewer")[0], 0)


class Sessions(Case):
    def living(self, *sessions):
        return mock.patch("state.alive", lambda sid: sid in sessions)

    def be(self, sid):
        os.environ["CLAUDE_CODE_SESSION_ID"] = sid

    def test_two_worktrees_do_not_mix(self):
        self.ok("start", "BL-7", "--title", "T", "--base", "main")
        self.git("worktree", "add", "-q", "-b", "feature/BL-8", str(self.home / "second"))
        os.chdir(self.home / "second")
        self.be("two")
        self.ok("start", "BL-8", "--title", "U", "--base", "main")
        self.assertEqual(self.rows("select count(*) from project"), [(1,)])
        self.assertIn("BL-8 · U", self.ok("status"))
        os.chdir(self.repo)
        self.be("one")
        self.assertIn("BL-7 · T", self.ok("status"))

    def test_ticket_is_locked_while_its_session_lives(self):
        self.ok("start", "BL-7", "--title", "T", "--base", "main")
        self.be("two")
        with self.living("one"):
            self.refused("unfinished run", "start", "BL-7", "--title", "T", "--base", "main")
            self.refused("another session is working", "resume", "BL-7")
            self.refused("another session is working", "drop", "BL-7")
        self.refused("belongs to another session", "step", "start", "consultation")

    def test_killed_run_is_picked_up_by_another_session(self):
        self.to_code()
        self.launch("feature:e2e-tester")
        self.hook("SubagentStart", agent_type="feature:e2e-tester", agent_id="e")
        self.be("two")
        out = self.ok("status", "BL-7")
        self.assertIn("its session is gone", out)
        self.assertIn("e2e 1: interrupted", out)
        self.assertIn("next: e2e", self.ok("resume", "BL-7"))
        self.agent("feature:e2e-tester", "e-again")
        self.assertEqual(self.steps()[-2:], [("e2e", 1, "interrupted"), ("e2e", 2, "done")])

    def test_resume_on_another_branch_is_refused(self):
        self.ok("start", "BL-7", "--title", "T", "--base", "main")
        self.git("checkout", "-q", "-b", "other")
        self.refused("is on the branch main", "resume", "BL-7")

    def test_end_and_return_of_the_session(self):
        self.ok("start", "BL-7", "--title", "T", "--base", "main")
        self.assertEqual(self.hook("SessionStart", source="compact")[1], "")
        self.assertEqual(self.steps()[-1][2], "running")
        self.hook("SessionEnd", reason="other")
        self.assertEqual(self.rows("select state from run"), [("interrupted",)])
        self.assertEqual(self.steps()[-1][2], "interrupted")
        self.assertIn("next step: requirements", self.hook("SessionStart", source="resume")[1])
        self.exempt()
        self.assertEqual(self.launch_fork("step:plan")[0], 0)

    def test_second_ticket_in_one_session_leaves_the_first_resumable(self):
        self.ok("start", "BL-7", "--title", "T", "--base", "main")
        self.assertIn("BL-7 was left unfinished",
                      self.ok("start", "BL-8", "--title", "U", "--base", "main"))
        self.assertIn("BL-7 · T", self.ok("resume", "BL-7"))

    def test_registry_tells_a_living_session(self):
        folder = self.home / "c" / "sessions"
        folder.mkdir(parents=True)
        (folder / "1.json").write_text(json.dumps({"sessionId": "x", "pid": os.getpid()}))
        (folder / "2.json").write_text(json.dumps(
            {"sessionId": "y", "pid": os.getpid(), "messagingSocketPath": "/nowhere.sock"}))
        (folder / "3.json").write_text("[")
        import state
        self.assertEqual([state.alive(s) for s in ("x", "y", "z", None)],
                         [True, False, False, False])

    def test_without_a_session_the_report_is_handed_over_and_checked(self):
        del os.environ["CLAUDE_CODE_SESSION_ID"]
        self.assertIn("no hook", self.ok("start", "BL-7", "--title", "T", "--base", "main"))
        self.exempt()
        self.ok("step", "start", "plan")
        self.ok("step", "end", "plan", "--summary", "p")
        self.ok("step", "start", "plan-review")
        self.refused("was not saved", "step", "end", "plan-review")
        file = self.home / "r.json"
        file.write_text(good("feature:plan-reviewer"))
        self.ok("step", "end", "plan-review", "--report", str(file))
        self.ok("approve", ".sdlc/BL-7", "--by", "user")


class Hook(Case):
    def test_nothing_is_written_outside_a_run(self):
        self.assertEqual(self.launch("feature:linter")[0], 0)
        self.hook("SubagentStart", agent_type="feature:linter", agent_id="l")
        self.assertEqual(self.stop("feature:linter", "l", "prose")[0], 2)
        self.assertEqual(self.stop("feature:linter", "l", "prose", stop_hook_active=True)[0], 0)
        self.assertFalse(Path(os.environ["SDLC_DB"]).exists())

    def test_invalid_report_is_returned_three_times_and_then_fails(self):
        self.to_code()
        self.launch("feature:e2e-tester")
        self.hook("SubagentStart", agent_type="feature:e2e-tester", agent_id="e")
        codes = [self.stop("feature:e2e-tester", "e", "All good!")[0] for _ in range(4)]
        self.assertEqual(codes, [2, 2, 2, 0])
        self.assertEqual(self.rows("select state, result from report where agent='e'"),
                         [("failed", None)])
        self.assertIn("e2e ended as failed", self.launch("feature:linter")[1])
        self.agent("feature:e2e-tester", "e2")

    def test_three_lenses_are_one_attempt_with_the_worst_verdict(self):
        self.to_code("--skip", "e2e=x")
        self.agent("feature:linter", "l")
        self.hook("PreToolUse", tool_name="Workflow", tool_input={"name": "feature:code-review"})
        kind = "feature:reviewer"
        for name in ("a", "b"):
            self.hook("SubagentStart", agent_type=kind, agent_id=name)
        self.stop(kind, "a", good(kind))
        self.assertEqual(self.steps()[-1], ("review", 1, "running"))
        self.stop(kind, "b", good(kind, verdict="CHANGES", findings=[
            {"severity": "major", "where": "a:1", "what": "w"}]))
        self.assertEqual(self.steps()[-1], ("review", 1, "done"))
        self.hook("SubagentStart", agent_type=kind, agent_id="late")
        self.assertEqual(self.steps()[-1], ("review", 1, "running"))
        self.stop(kind, "late", good(kind))
        self.assertEqual(self.rows("select verdict from attempt where step='review'"),
                         [("CHANGES",)])

    def test_parallel_launches_join_one_attempt(self):
        self.to_plan_review()
        event = json.dumps({"hook_event_name": "PreToolUse", "session_id": "one",
                            "tool_name": "Agent",
                            "tool_input": {"subagent_type": "feature:plan-reviewer"}})
        command = [sys.executable, str(PLUGIN / "hooks" / "sdlc_hook.py")]
        with concurrent.futures.ThreadPoolExecutor() as pool:
            done = list(pool.map(lambda _: subprocess.run(
                command, input=event, text=True, capture_output=True), range(6)))
        self.assertEqual([d.returncode for d in done], [0] * 6)
        self.assertEqual(self.steps()[-2:], [("plan-review", 1, "done"),
                                             ("plan-review", 2, "running")])

    def test_dialog_is_saved_with_options_and_answer(self):
        self.ok("start", "BL-7", "--title", "T", "--base", "main")
        ask = {"questions": [{"question": "Which?", "options": [{"label": "A"}, {"label": "B"}]},
                             {"question": "When?", "options": []}]}
        self.hook("PreToolUse", tool_name="AskUserQuestion", tool_input=ask, tool_use_id="t")
        self.assertEqual(self.rows("select state from run"), [("waiting",)])
        self.assertIn("WAITING FOR AN ANSWER", self.ok("status"))
        self.hook("SessionEnd")
        self.assertEqual(self.rows("select state from run"), [("waiting",)])
        self.hook("PostToolUse", tool_name="AskUserQuestion", tool_input=ask, tool_use_id="t",
                  tool_response={"answers": {"Which?": "B", "When?": "now"}})
        self.assertEqual(self.rows("select options, answer from decision"),
                         [('["A", "B"]', "B"), ("[]", "now")])
        self.ok("ask", "Really?", "--option", "yes")
        self.ok("answer", "yes")
        self.refused("no open question", "answer", "yes")

    def test_broken_input_never_blocks(self):
        for text in ("", "[]", "{}", '{"hook_event_name": "PreToolUse"}'):
            with mock.patch("sys.stdin", io.StringIO(text)), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertNotEqual(sdlc_hook.main(), 2)


class Fork(Case):
    def test_a_fork_has_to_say_its_step_and_report_nothing_itself(self):
        self.ok("start", "BL-7", "--title", "T", "--base", "main")
        self.exempt()
        for line in ("write the plan", "step:review", "step:plan from review", "step:plan BL-7",
                     "please\nstep:plan"):
            code, out = self.launch_fork(line)
            self.assertEqual((code, "first line" in out), (2, True), line)
        self.refused("launch the fork", "step", "start", "plan")
        self.assertEqual(self.launch_fork("step:plan")[0], 0)
        self.assertIn("already running", self.launch_fork("step:plan")[1])
        self.refused("not yours to end", "step", "end", "plan", "--summary", "p")

    def test_forks_outside_a_run_and_below_a_step_are_left_alone(self):
        self.assertEqual(self.launch_fork("anything"), (0, ""))
        self.assertEqual(self.hook("SubagentStart", agent_type="fork", agent_id="x"), (0, ""))
        self.assertEqual(self.stop("fork", "x", "prose"), (0, ""))
        self.assertFalse(Path(os.environ["SDLC_DB"]).exists())
        self.ok("start", "BL-7", "--title", "T", "--base", "main")
        self.exempt()
        self.launch_fork("step:plan")
        self.hook("SubagentStart", agent_type="fork", agent_id="mine")
        self.assertEqual(self.hook("SubagentStart", agent_type="fork", agent_id="its"), (0, ""))
        self.assertEqual(self.stop("fork", "its", "prose"), (0, ""))
        self.assertEqual(self.rows("select agent, state from report"), [("mine", "running")])

    def test_a_fork_does_only_its_own_step(self):
        self.to_plan_review()
        self.ok("approve", ".sdlc/BL-7", "--by", "user")
        self.launch_fork("step:code")
        self.hook("SubagentStart", agent_type="fork", agent_id="c")
        for tool, given in (("Agent", {"subagent_type": "feature:reviewer"}),
                            ("Workflow", {"name": "feature:code-review"}),
                            ("AskUserQuestion", {"questions": [{"question": "?"}]})):
            self.assertEqual(self.hook("PreToolUse", tool_name=tool, tool_input=given,
                                       agent_id="c")[0], 2, tool)
        self.assertEqual(self.hook("PreToolUse", tool_name="Agent", agent_id="c",
                                   tool_input={"subagent_type": "Explore"})[0], 0)
        self.assertEqual(self.steps()[-1], ("code", 1, "running"))

    def test_report_of_a_fork_is_checked(self):
        self.ok("start", "BL-7", "--title", "T", "--base", "main")
        self.exempt()
        self.launch_fork("step:plan")
        self.hook("SubagentStart", agent_type="fork", agent_id="p")
        self.assertIn("not one JSON object", self.stop("fork", "p", "Done!")[1])
        self.assertIn("do not exist", self.stop("fork", "p", author(files=["ghost.md"]))[1])
        self.assertIn("belong to the checks", self.stop("fork", "p", author(verdict="PASS"))[1])
        self.assertEqual(self.stop("fork", "p", author(files=[".sdlc/BL-7/decisions.md"])), (0, ""))
        self.assertEqual(self.steps()[-1], ("plan", 1, "done"))

    def question(self):
        self.to_plan_review()
        self.ok("approve", ".sdlc/BL-7", "--by", "user", "--skip", "e2e=x")
        self.fork("code", "c", status="question", question="Which language?",
                  options=["Czech", "English"])

    def test_question_waits_for_the_user_and_goes_back_to_the_same_agent(self):
        self.question()
        self.assertEqual(self.rows("select state from run"), [("waiting",)])
        self.assertEqual(self.steps()[-1], ("code", 1, "question"))
        for refusal in (self.tell("c", "Czech"), self.launch_fork("step:code")):
            self.assertEqual(refusal[0], 2)
            self.assertIn("Which language?", refusal[1])
        self.hook("SessionStart", source="resume")  # every `claude -p --resume` is one
        self.assertEqual(self.rows("select state from run"), [("waiting",)])
        self.ok("answer", "Czech")
        self.assertEqual(self.tell("c", "The user says Czech"), (0, ""))
        self.hook("SubagentStart", agent_type="fork", agent_id="c")  # if a continuation sends it
        self.assertEqual(self.stop("fork", "c", author()), (0, ""))
        self.assertEqual(self.steps()[-1], ("code", 1, "done"))
        self.assertEqual(self.rows("select text, answer from decision where kind='question'"),
                         [("Which language?", "Czech")])

    def test_answer_from_a_dialog_over_the_question_counts(self):
        self.question()
        dialog = {"tool_name": "AskUserQuestion", "tool_use_id": "t", "tool_input": {
            "questions": [{"question": "Jazyk?", "options": [{"label": "Czech"}]}]}}
        self.hook("PreToolUse", **dialog)
        self.assertEqual(self.tell("c", "Czech")[0], 2)
        self.hook("PostToolUse", **dialog, tool_response={"answers": {"Jazyk?": "Czech"}})
        self.assertEqual(self.tell("c", "Czech")[0], 0)

    def test_question_of_a_check_waits_for_the_user_too(self):
        self.to_code()
        self.launch("feature:e2e-tester")
        self.hook("SubagentStart", agent_type="feature:e2e-tester", agent_id="e")
        self.stop("feature:e2e-tester", "e", author(status="question", question="Which env?"))
        self.assertIn("Which env?", self.launch("feature:e2e-tester")[1])
        self.ok("answer", "staging")
        self.agent("feature:e2e-tester", "e2")

    def test_fixes_go_to_the_agent_that_wrote_the_code(self):
        self.to_code("--skip", "e2e=x")
        self.agent("feature:linter", "l")
        self.assertIn("starts another round", self.tell("code1", "fix it")[1])
        self.assertIn("wrote no step", self.tell("l", "step:code from lint: a type")[1])
        self.assertEqual(self.tell("somebody", "hello")[0], 0)
        self.assertEqual(self.tell("code1", "step:code from lint: a type\nFix a.py:1.")[0], 0)
        self.assertEqual(self.stop("fork", "code1", author(summary="fixed")), (0, ""))
        self.assertEqual(self.steps()[-1], ("code", 2, "done"))
        self.assertEqual(self.rows("select return_reason from attempt where step='lint'"),
                         [("a type",)])
        self.assertEqual(self.rows("select count(*) from report where agent='code1'"), [(2,)])

    def test_killed_fork_is_replaced_in_another_session(self):
        self.to_code("--skip", "e2e=x")
        self.agent("feature:linter", "l")
        with contextlib.closing(sqlite3.connect(os.environ["SDLC_DB"])) as db, db:
            db.execute("update report set transcript='/p/one/subagents/agent-code1.jsonl'")
        self.tell("code1", "step:code from lint: a type")
        os.environ["CLAUDE_CODE_SESSION_ID"] = "two"
        self.assertIn("next: code", self.ok("resume", "BL-7"))
        with contextlib.closing(sqlite3.connect(os.environ["SDLC_DB"])) as db, db:
            db.execute("update report set transcript='/p/one/subagents/agent-code1.jsonl'")
        self.assertIn("launch a new fork", self.tell("code1", "step:code from lint: a type")[1])
        self.fork("code", "code2")
        self.assertEqual(self.steps()[-2:], [("code", 2, "interrupted"), ("code", 3, "done")])

    def test_a_fork_that_never_started_does_not_block_the_run(self):
        self.ok("start", "BL-7", "--title", "T", "--base", "main")
        self.exempt()
        self.launch_fork("step:plan")
        self.hook("PostToolUseFailure", tool_name="Agent", tool_input={"subagent_type": "fork"})
        self.assertEqual(self.steps()[-1], ("plan", 1, "interrupted"))
        self.fork("plan", "p")
        self.agent("feature:plan-reviewer", "r")
        self.assertEqual(self.tell("p", "step:plan from plan-review: a gap")[0], 0)
        self.hook("PostToolUse", tool_name="SendMessage", tool_input={"to": "p"},
                  tool_response={"success": True})
        self.assertEqual(self.steps()[-1], ("plan", 3, "running"))
        self.hook("PostToolUse", tool_name="SendMessage", tool_input={"to": "p"},
                  tool_response={"success": False, "message": "No transcript found"})
        self.assertEqual(self.steps()[-1], ("plan", 3, "interrupted"))

    def test_with_forks_switched_off_the_main_agent_reports(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_FORK_SUBAGENT": "0"}):
            self.assertIn("forks are switched off",
                          self.ok("start", "BL-7", "--title", "T", "--base", "main"))
            self.exempt()
            self.ok("step", "start", "plan")
            self.ok("step", "end", "plan", "--summary", "p")
            self.agent("feature:plan-reviewer", "r")
            self.ok("step", "start", "plan", "--from", "plan-review", "--reason", "a gap")


class Report(unittest.TestCase):
    def why(self, agent, **fields):
        return report.parse(agent, good(agent, **fields), "/")[1]

    def test_verdict_has_to_agree_with_the_findings(self):
        minor = {"severity": "minor", "where": "a", "what": "w"}
        kind = "feature:reviewer"
        self.assertIsNone(self.why(kind, findings=[minor]))
        self.assertIn("contradicts", self.why(kind, findings=[{**minor, "severity": "blocker"}]))
        self.assertIn("needs a finding", self.why(kind, verdict="CHANGES", findings=[minor]))
        self.assertIn("severity must be", self.why(kind, findings=[{**minor, "severity": "x"}]))

    def test_facts_and_types(self):
        kind = "feature:doc-writer"
        self.assertIn("do not exist", self.why(kind, verdict="WRITTEN", files=["ghost.md"]))
        self.assertIn("does not agree", self.why(kind, verdict="WRITTEN"))
        for fields in ({"verdict": []}, {"findings": {}}, {"findings": [1]}, {"files": [1]},
                       {"status": "finished"}, {"summary": ""}, {"extra": 1},
                       {"findings": [{"severity": [], "where": "a", "what": "b"}]}):
            with self.subTest(fields=fields):
                self.assertTrue(self.why(kind, **fields))
        self.assertIsNone(report.parse(kind, f"```json\n{good(kind)}\n```", "/")[1])
        self.assertIn("question", self.why(kind, status="question"))

    def test_every_agent_file_describes_what_the_check_accepts(self):
        for kind in report.AGENTS:
            text = (PLUGIN / "agents" / f"{kind.split(':')[1]}.md").read_text(encoding="utf-8")
            with self.subTest(agent=kind):
                self.assertTrue(report.shape(kind) in text, "the shape differs from report.py")


if __name__ == "__main__":
    unittest.main()
