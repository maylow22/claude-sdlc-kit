"""The tasks view: what a set of transcripts is read as. The scenarios (AC-..) are listed in
backlog/BL-92.md."""
import importlib.util
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
import tasks  # noqa: E402
from transcripts import Transcript, flow, start, use  # noqa: E402

spec = importlib.util.spec_from_file_location("claude_monitor", HERE.parent / "tools" / "claude_monitor.py")
cm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cm)

TURN = [10, 100, 1000, 50]


def times(k):
    return [k * v for v in TURN]


def steps(t):
    return [x for r in t["runs"] for x in r["steps"]]


def agents(t):
    return [a for x in steps(t) for a in x["agents"]]


def spent(x):
    """Every token of a step, its agents' included, by kind."""
    return [sum(v) for v in zip(x["own"], *(a["tokens"] for a in x["agents"]))]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.projects = self.base / "projects"
        tasks.reset()

    def session(self, sid, cwd="/w/proj", branch="main"):
        return Transcript(self.projects / "p" / f"{sid}.jsonl", cwd, branch)

    def build(self, **kw):
        kw.setdefault("root_of", lambda cwd: (cwd, Path(cwd).name))
        return tasks.build(tasks.collect(self.projects), **kw)

    def one(self, **kw):
        got = self.build(**kw)
        self.assertEqual(len(got), 1, [(t["ticket"], t["title"]) for t in got])
        return got[0]

    def by_ticket(self, **kw):
        return {t["ticket"]: t for t in self.build(**kw)}


class Tickets(Base):
    def test_ac04_ticket_sources(self):
        for i, (args, want) in enumerate([
                ("BL-7", "BL-7"), ("https://x.atlassian.net/browse/ABC-1940 --yolo", "ABC-1940"),
                ("--here --base develop BL-320", "BL-320"), ("bl-290", "BL-290"), ("BL-90.", "BL-90"),
                ("PROJ2-199", "PROJ2-199"), ("BL-11 jako BL-12", "BL-11")]):
            for form in ("command", "skill"):
                with self.subTest(args=args, form=form):
                    s = self.session(f"s{i}{form}", cwd=f"/w/{i}{form}")
                    if form == "command":
                        s.command(0, "feature:start", args).turn(1)
                    else:
                        s.prompt(0, "do it").turn(1, start(args))
                    got = [t["ticket"] for t in self.build() if t["root"] == f"/w/{i}{form}"]
                    self.assertEqual(got, [want])

    def test_ac04_branch_topic_prompt(self):
        self.session("a", "/w/a", "feature/BL-3-x").prompt(0, "go on").turn(1)
        self.session("b", "/w/b").prompt(0, "hi").turn(1, flow("analyza", "Rozbité testy"))
        self.session("c", "/w/c").prompt(0, "What does this do?\nmore").turn(1)
        got = {t["name"]: (t["ticket"], t["title"]) for t in self.build()}
        self.assertEqual(got["a"][0], "BL-3")
        self.assertEqual(got["b"], (None, "Rozbité testy"))
        self.assertEqual(got["c"], (None, "What does this do?"))

    def test_topic_that_opens_with_a_known_kind_of_id(self):
        self.session("a", "/w/a").command(0, "feature:start", "ABC-1").turn(1)
        self.session("b", "/w/b").prompt(0, "x").turn(1, flow("plan", "ABC-1868 Nový export"))
        self.session("c", "/w/c").prompt(0, "x").turn(1, flow("plan", "UTF-8 v exportu"))
        got = {t["name"]: (t["ticket"], t["title"]) for t in self.build()}
        self.assertEqual(got["b"], ("ABC-1868", "Nový export"))
        self.assertEqual(got["c"], (None, "UTF-8 v exportu"))
        card = tasks.current(self.projects / "p" / "b.jsonl")  # the card and the list agree
        self.assertEqual((card["ticket"], card["title"], card["step"]), ("ABC-1868", "Nový export", "plan"))
        self.assertIsNone(tasks.current(self.projects / "p" / "c.jsonl"))

    def test_id_inside_a_description_is_not_the_ticket(self):
        self.session("a").command(0, "feature:start", "oprav UTF-8 v exportu").turn(1)
        self.assertIsNone(self.one()["ticket"])

    def test_compaction_summary_is_not_a_prompt(self):
        s = self.session("a")
        s.line("user", 0, isCompactSummary=True, message={"role": "user", "content": "This session is being continued"})
        s.prompt(1, "Fix the export").turn(2)
        t = self.one()
        self.assertEqual((t["title"], [x["text"] for x in t["log"]]), ("Fix the export", ["Fix the export"]))

    def test_title(self):
        self.session("a", "/w/a").command(0, "clear", "").prompt(1, "Fix the export").turn(2)
        self.session("b", "/w/b", "feature/BL-3-x").prompt(0, "go on").turn(1).turn(2, flow("plan", "Export"))
        self.assertEqual({t["title"] for t in self.build()}, {"Fix the export", "Export"})

    def test_ac05_lookalikes(self):
        self.session("a", branch="night/2026-12-04").prompt(0, "FR-01 and UTF-8, see /feature:start BL-9") \
            .turn(1, flow("analyza", "UTF-8 v exportu"))
        self.assertIsNone(self.one()["ticket"])


class Identity(Base):
    def test_ac06_two_sessions_one_task(self):
        self.session("a", "/w/proj").command(0, "feature:start", "BL-7").turn(1, req="shared")
        self.session("b", "/w/tree").command(9, "feature:start", "BL-7").turn(1, req="shared").turn(10)
        t = self.one(root_of=lambda cwd: ("/w/proj", "proj"))
        self.assertEqual((t["ticket"], t["sessions"], t["tokens"]), ("BL-7", 2, times(2)))

    def test_ac07_same_id_in_two_projects(self):
        self.session("a", "/w/a").command(0, "feature:start", "BL-7").turn(1)
        self.session("b", "/w/b").command(0, "feature:start", "BL-7").turn(1)
        got = self.build()
        self.assertEqual([t["ticket"] for t in got], ["BL-7", "BL-7"])
        self.assertNotEqual(got[0]["id"], got[1]["id"])

    def test_ac08_one_session_two_tickets(self):
        s = self.session("a").command(0, "feature:start", "BL-7").turn(1).turn(2)
        s.branch = "feature/BL-8-y"
        s.prompt(3, "next").turn(4)
        got = self.by_ticket()
        self.assertEqual({k: t["tokens"] for k, t in got.items()}, {"BL-7": times(2), "BL-8": times(1)})

    def test_ac09_topic_names_the_ticket(self):
        s = self.session("a").command(0, "feature:start", "BL-7").turn(1, flow("analyza", "Nová záložka"))
        s.branch = "feature/BL-7-x"
        s.turn(2, flow("plan"))
        t = self.one()
        self.assertEqual((t["ticket"], t["title"]), ("BL-7", "Nová záložka"))

    def test_topic_after_the_ticket_ended(self):
        s = self.session("a").command(0, "feature:start", "BL-7").turn(1, flow("hotovo"))
        s.prompt(2, "something else").turn(3, flow("analyza", "Jiná věc"))
        got = self.by_ticket()
        self.assertEqual({k: t["tokens"] for k, t in got.items()}, {"BL-7": times(1), None: times(1)})

    def test_ac23_prompt_then_skill_is_one_task(self):
        self.session("a").prompt(0, "do BL-7 please").turn(1).turn(2, start("BL-7")).turn(3).cost(opus=2.0)
        t = self.one()
        self.assertEqual((t["ticket"], t["tokens"]), ("BL-7", times(3)))
        self.assertEqual((t["cost"]["usd"], t["cost"]["estimated"]), (2.0, False))

    def test_start_beats_the_branch_the_session_opened_on(self):
        self.session("a", branch="feature/BL-3-old").prompt(0, "do BL-7").turn(1, start("BL-7")).turn(2)
        self.assertEqual(self.one()["ticket"], "BL-7")

    def test_start_without_a_ticket(self):
        s = self.session("a").command(0, "feature:start", "a new export").turn(1).turn(2)
        s.command(3, "feature:start", "BL-8").turn(4)
        got = self.by_ticket()
        self.assertEqual({k: t["tokens"] for k, t in got.items()}, {None: times(2), "BL-8": times(1)})
        self.assertEqual(got["BL-8"]["title"], "/feature:start BL-8")

    def test_start_without_a_ticket_on_its_branch(self):
        self.session("a", branch="feature/BL-7-x").prompt(0, "hi").turn(1).command(2, "feature:start", "--yolo").turn(3)
        self.assertEqual(self.one()["ticket"], "BL-7")

    def test_back_on_the_branch(self):
        s = self.session("a", branch="feature/BL-7-x").prompt(0, "go").turn(1)
        s.branch = "main"
        s.turn(2)
        s.branch = "feature/BL-7-x"
        s.turn(3, flow("opravy", "Detaily"))
        self.assertEqual(self.one()["ticket"], "BL-7")

    def test_project_is_where_the_ticket_was_started(self):
        s = self.session("a", "/w").prompt(0, "hi").turn(1)
        s.cwd = "/w/repo"
        s.command(2, "feature:start", "BL-7").turn(3)
        self.assertEqual(self.one()["root"], "/w/repo")

    def test_time_of_a_turn_that_changed_the_ticket(self):
        s = self.session("a").command(0, "feature:start", "BL-7").turn(0)
        s.turn(30, start("BL-8")).turn(59).worked(60, 3600)
        self.assertEqual({k: t["work"] for k, t in self.by_ticket().items()}, {"BL-7": 1800, "BL-8": 1800})

    def test_ac24_two_topics(self):
        self.session("a").prompt(0, "a").turn(1, flow("analyza", "Jedna")).prompt(2, "b") \
            .turn(3, flow("analyza", "Dvě")).turn(4)
        self.assertEqual({t["title"]: t["tokens"] for t in self.build()}, {"Jedna": times(1), "Dvě": times(2)})

    def test_ac25_deleted_worktree(self):
        for repo in ("repo", "repo-web"):
            (self.base / repo / ".git").mkdir(parents=True)

        def root(rel):
            return cm.task_root(str(self.base / rel), {})[0]
        repo = str(self.base / "repo")
        self.assertEqual(root("repo/.claude/worktrees/BL-24"), repo)
        self.assertEqual(root("repo/.claude/worktrees/BL-24/src"), repo)
        self.assertEqual(root("repo-night"), repo)
        self.assertEqual(root("repo-night-2"), repo)
        self.assertEqual(root("other-night"), str(self.base / "other-night"))
        self.assertNotEqual(root("repo-web"), repo)


class Tokens(Base):
    def fill(self):
        s = self.session("a").command(0, "feature:start", "BL-7").turn(1, use("Bash", command="ls"), use("Read"))
        s.agent("one", desc="Lint").turn(2).turn(3)
        s.agent("two", "workflow-subagent", "review:bugs", "wf_x", "Review").turn(4)
        s.agent("two", "workflow-subagent", "review:bugs", "wf_x").path.with_name("journal.jsonl") \
            .write_text(json.dumps({"type": "result", "requestId": "j", "message": {"usage": {"input_tokens": 9}}}) + "\n")
        return s

    def test_ac10_agents_and_workflows(self):
        self.fill()
        t = self.one()
        self.assertEqual(t["tokens"], times(4))
        self.assertEqual(sorted(a["label"] for a in agents(t)), ["Lint", "review:bugs"])
        self.assertEqual(sum(b[1] + b[2] for b in t["buckets"]), sum(times(4)))

    def test_agent_without_meta(self):
        s = self.session("a").command(0, "feature:start", "BL-7").turn(1)
        a = s.agent("x").turn(2)
        a.path.with_suffix(".meta.json").unlink()
        t = self.one()
        self.assertEqual((t["tokens"], agents(t)[0]["label"]), (times(2), "agent"))

    def test_agent_starts_when_it_starts(self):
        """Its file can open with lines copied from the session, older than the agent itself."""
        s = self.session("a").command(0, "feature:start", "BL-7").turn(1)
        s.command(5, "feature:start", "BL-8").turn(6)
        s.agent("x").prompt(0, "copied").prompt(7, "do it").turn(8).turn(9)
        got = self.by_ticket()
        self.assertEqual({k: t["tokens"] for k, t in got.items()}, {"BL-7": times(1), "BL-8": times(3)})
        [bar] = agents(got["BL-8"])
        self.assertEqual(bar["to"] - bar["from"], 120)

    def test_ac11_incremental(self):
        s = self.session("a").command(0, "feature:start", "BL-7").turn(1, req="r")
        line = s.path.read_text().splitlines()[-1]
        s.raw(line.replace('"r"', '"half"')[:80], end="")  # a line still being written
        self.assertEqual(self.one()["tokens"], times(1))
        s.raw(line.replace('"r"', '"half"')[80:])
        s.raw(line.replace('"r"', '"half"'))  # the same request, read in a later pass
        s.turn(2, flow("plan"))
        warm = self.one()
        tasks.reset()
        self.assertEqual(warm["tokens"], times(3))
        self.assertEqual(warm, self.one())


class Cost(Base):
    def test_ac12_last_cost_is_the_whole_session(self):
        self.session("a").command(0, "feature:start", "BL-7").turn(1).cost(opus=1.0).turn(2).cost(opus=3.0)
        c = self.one()["cost"]
        self.assertEqual((c["usd"], c["estimated"], c["notes"]), (3.0, False, []))

    def test_ac13_session_without_a_price(self):
        self.session("a").command(0, "feature:start", "BL-7").turn(1).cost(opus=1.5)
        self.session("b").command(5, "feature:start", "BL-7").turn(6)
        c = self.one()["cost"]
        self.assertEqual((c["usd"], c["notes"]), (1.5, ["1 of 2 sessions without a price"]))

    def test_no_price_at_all(self):
        self.session("a").command(0, "feature:start", "BL-7").turn(1)
        self.assertIsNone(self.one()["cost"]["usd"])

    def test_ac14_work_after_the_last_price(self):
        self.session("a", "/w/main").command(0, "feature:start", "BL-7").turn(1).cost(opus=1.0).turn(2)
        s = self.session("b", "/w/agent").command(0, "feature:start", "BL-7").turn(1)
        s.agent("late").turn(9)
        s.cost(opus=1.0)
        s = self.session("c", "/w/done").command(0, "feature:start", "BL-7").turn(1)
        s.agent("early").turn(2)
        s.turn(3).cost(opus=1.0)
        got = {t["name"]: t["cost"]["incomplete"] for t in self.build()}
        self.assertEqual(got, {"main": True, "agent": True, "done": False})

    def test_ac15_split(self):
        s = self.session("a").command(0, "feature:start", "BL-7").turn(1).turn(2).turn(3)
        s.command(4, "feature:start", "BL-8").turn(5).cost(opus=4.0, haiku=0.4)
        got = self.by_ticket()
        self.assertAlmostEqual(got["BL-7"]["cost"]["usd"], 3.3)
        self.assertAlmostEqual(got["BL-8"]["cost"]["usd"], 1.1)
        self.assertTrue(got["BL-7"]["cost"]["estimated"] and got["BL-8"]["cost"]["estimated"])


    def test_price_covers_only_the_work_before_it(self):
        s = self.session("a").command(0, "feature:start", "BL-7").turn(1).cost(opus=4.0)
        s.command(5, "feature:start", "BL-8").turn(6)
        got = self.by_ticket()
        self.assertEqual((got["BL-7"]["cost"]["usd"], got["BL-8"]["cost"]["usd"]), (4.0, None))

    def test_two_names_of_one_model(self):
        s = self.session("a").command(0, "feature:start", "BL-7").turn(1)
        s.raw({"type": "cost-state", "modelUsage": {"claude-x": {"costUSD": 2}, "claude-x[1m]": {"costUSD": 3}}})
        self.assertEqual(self.one()["cost"]["usd"], 5)


class Phases(Base):
    def phases(self, t):
        return [(p["name"], p["estimated"]) for p in steps(t) if p["name"]]

    def test_ac03_card_shows_only_a_documented_step(self):
        s = self.session("a", branch="feature/BL-7-x").prompt(0, "go").turn(1, use("Edit", file_path="/w/proj/a.py"))
        self.assertEqual(tasks.current(s.path)["ticket"], "BL-7")
        self.assertIsNone(tasks.current(s.path)["step"])
        s.turn(2, flow("lint"))
        self.assertEqual(tasks.current(s.path)["step"], "lint")

    def test_ac16_estimated(self):
        self.session("a", branch="feature/BL-7-x").prompt(0, "go") \
            .turn(1, use("Write", file_path="/w/proj/.claude/plans/x.md")) \
            .turn(2, use("Edit", file_path="/w/proj/a.py"))
        self.assertEqual(self.phases(self.one()), [("plan", True), ("implementace", True)])

    def test_ac17_documented(self):
        self.session("a").command(0, "feature:start", "BL-7").turn(0).turn(1, flow("plan")) \
            .turn(2, use("Edit", file_path="/w/proj/a.py")).turn(3, use("Agent", subagent_type="feature:linter")) \
            .turn(4, use("Workflow", name="feature:code-review"))
        self.assertEqual(self.phases(self.one()),
                         [("analyza", False), ("plan", False), ("lint", False), ("code-review", False)])

    def test_ac18_same_steps_as_flow_status(self):
        js = (HERE.parent.parent / "flow-status" / "hooks" / "register.js").read_text()
        names = re.findall(r"'([^']+)'", re.search(r"const PHASES = \[(.*?)\]", js, re.S)[1])
        auto = re.findall(r"\[/(.+?)/, '([^']+)'\]", re.search(r"const AUTO = \[(.*?)\n\]", js, re.S)[1])
        self.assertEqual(list(tasks.PHASES), names)
        self.assertEqual([(p.pattern, n) for p, n in tasks.AUTO], auto)
        self.assertEqual(tasks.DONE, re.search(r"const DONE = '(.+?)'", js)[1])


class Steps(Base):
    """The rows of the timeline. The scenarios here are those of backlog/BL-96.md."""

    def assertAddsUp(self, t):
        self.assertEqual([sum(v) for v in zip(*map(spent, steps(t)))], t["tokens"])
        self.assertEqual(sum(x["work"] for x in steps(t)), t["work"])

    def test_ac01_tokens_of_a_step(self):
        s = self.session("a").command(0, "feature:start", "BL-7").turn(1, flow("plan")).turn(2, flow("lint"))
        s.agent("x", desc="Lint").turn(3).turn(6)  # still running when the next step starts
        s.turn(5, flow("konzultace"))
        t = self.one()
        self.assertEqual([(x["name"], x["own"], len(x["agents"])) for x in steps(t)],
                         [("plan", times(1), 0), ("lint", times(1), 1),
                          ("konzultace", times(1), 0)])
        [a] = agents(t)
        self.assertEqual((a["label"], a["type"], a["tokens"]), ("Lint", "feature:linter", times(2)))
        self.assertAddsUp(t)

    def test_ac01_request_that_opens_a_step_is_in_it(self):
        """Its text is in the transcript a moment before the call that reports the step."""
        self.session("a").command(0, "feature:start", "BL-7").turn(1, flow("plan"), late=.5) \
            .turn(3, use("Read"), flow("lint"), late=.5).turn(6, flow("commit"), late=.5)
        t = self.one()
        self.assertEqual([(x["name"], x["own"]) for x in steps(t)],
                         [("plan", times(1)), ("lint", times(1)), ("commit", times(1))])

    def test_ac03_done_and_then_on(self):
        self.session("a").command(0, "feature:start", "BL-7").turn(1, flow("hotovo")).turn(2) \
            .turn(5, flow("opravy")).worked(9, 540)
        t = self.one()
        self.assertEqual([(x["name"], x["own"], x["work"]) for x in steps(t)],
                         [("analyza", times(0), 60), ("hotovo", times(2), 240), ("opravy", times(1), 240)])
        self.assertEqual((t["step"]["name"], t["state"]), ("opravy", "idle"))

    def test_ac02_forked_session(self):
        for sid in "ab":
            self.session(sid).command(0, "feature:start", "BL-7").turn(1, flow("plan"), req="same").worked(2, 120)
        t = self.one()
        self.assertEqual((t["tokens"], t["work"]), (times(1), 120))
        self.assertAddsUp(t)

    def test_ac03_work_outside_the_steps(self):
        s = self.session("a", branch="feature/BL-7-x").prompt(0, "go").turn(1).turn(2, flow("plan")).turn(10, flow("hotovo"))
        s.agent("late", "Explore").turn(20).turn(23)
        s.prompt(30, "one more thing").turn(31).worked(32, 120)
        t = self.one()
        self.assertEqual([(x["name"], spent(x), x["work"]) for x in steps(t)],
                         [(None, times(1), 0), ("plan", times(1), 0), ("hotovo", times(4), 300)])
        self.assertEqual((t["step"]["name"], t["state"]), ("hotovo", "done"))
        self.assertAddsUp(t)

    def test_ac03_session_without_a_step_keeps_the_last_one(self):
        self.session("a").command(0, "feature:start", "BL-7").turn(1, flow("plan")).turn(2, flow("hotovo"))
        self.session("b", branch="feature/BL-7-x").prompt(60, "one more thing").turn(61)
        t = self.one()
        self.assertEqual((t["step"]["name"], t["state"]), ("hotovo", "done"))
        self.assertIsNone(steps(t)[-1]["name"])

    def test_ac03_step_with_time_and_no_tokens_is_a_row(self):
        self.session("a").command(0, "feature:start", "BL-7").turn(5, flow("plan")).worked(6, 360)
        t = self.one()
        self.assertEqual([(x["name"], x["work"]) for x in steps(t)], [("analyza", 300), ("plan", 60)])
        self.assertAddsUp(t)

    def test_ac04_turns_that_overlap(self):
        self.session("a").command(0, "feature:start", "BL-7").turn(1).worked(10, 600).worked(12, 300)
        self.assertEqual(self.one()["work"], 720)

    def test_ac05_waiting_for_an_answer(self):
        ask = use("AskUserQuestion", questions=[])
        s = self.session("a").command(0, "feature:start", "BL-7").turn(5, ask)
        self.one()  # the question and its answer come in two reads
        s.result(25, ask).turn(26).worked(30, 1800)
        t = self.one()
        [x] = steps(t)
        self.assertEqual((x["work"], x["wait"], t["work"]), (600, 1200, 600))

    def test_ac05_wait_is_counted_once_and_where_it_was(self):
        ask = use("AskUserQuestion", questions=[])
        s = self.session("a").command(0, "feature:start", "BL-7").turn(1)
        s.agent("x").turn(1).turn(20)  # outlives its ticket
        s.command(5, "feature:start", "BL-8").turn(6, ask).result(16, ask)
        self.session("b").command(5, "feature:start", "BL-8").turn(6, ask, req="copy").result(16, ask)
        got = self.by_ticket()
        self.assertEqual({k: sum(x["wait"] for x in steps(t)) for k, t in got.items()}, {"BL-7": 0, "BL-8": 600})

    def test_ac05_another_tool_is_not_waiting(self):
        call = use("Bash", command="make")
        self.session("a").command(0, "feature:start", "BL-7").turn(5, call).result(25, call).worked(30, 1800)
        [x] = steps(self.one())
        self.assertEqual((x["work"], x["wait"]), (1800, 0))

    def test_ac06_silence(self):
        s = self.session("a").command(0, "feature:start", "BL-7").turn(5).line("api-request", 60).line("api-request", 90).turn(125).worked(130, 7800)
        self.assertEqual(self.one()["work"], 600)
        # Claude Code retrying on a laptop that wakes up for a second is still a silence
        s.turn(135).turn(155).worked(160, 1500)
        self.assertEqual(self.one()["work"], 600 + 1500)

    def test_ac07_agents_in_the_background(self):
        s = self.session("a").command(0, "feature:start", "BL-7").turn(1).worked(2, 120)
        s.agent("x").turn(1).turn(11)
        s.agent("y").turn(6).turn(16)
        t = self.one()
        self.assertEqual((t["work"], [a["work"] for a in agents(t)]), (960, [600, 600]))

    def test_ac08_turn_without_its_length(self):
        self.session("a").command(0, "feature:start", "BL-7").turn(1).turn(5)
        t = self.one()
        self.assertEqual((t["work"], t["tokens"]), (0, times(2)))
        self.assertAddsUp(t)

    def test_ac12_silence_of_an_agent(self):
        s = self.session("a").command(0, "feature:start", "BL-7").turn(1).worked(1, 60)
        a = s.agent("x").turn(1).turn(6)
        self.one()  # the silence falls between two reads
        a.turn(126).turn(130)
        t = self.one()
        self.assertEqual((t["work"], agents(t)[0]["work"]), (600, 540))

    def test_ac15_reply_of_an_agent(self):
        s = self.session("a").command(0, "feature:start", "BL-7").turn(1)
        s.agent("text").turn(2).turn(3, {"type": "text", "text": "VERDICT: PASS"})
        s.agent("tool").turn(4, {"type": "text", "text": "almost"}, use("SubagentHandback", message="handed back"))
        s.agent("json").turn(5, use("StructuredOutput", verdicts=[{"why": "ověřeno"}]))
        s.agent("long").turn(6, {"type": "text", "text": "x" * (tasks.REPLY_MAX + 1)})
        s.agent("tail").turn(6.5, use("SubagentHandback", message="the report")).turn(6.6, {"type": "text", "text": "Done."})
        a = s.agent("none").turn(7, {"type": "text", "text": "  "})
        a.path.write_text(a.path.read_text().replace('"ok"', '""'))
        got = [(a["reply"], a["cut"]) for a in agents(self.one())]
        self.assertEqual(got, [("VERDICT: PASS", False), ("handed back", False),
                               ('{\n  "verdicts": [\n    {\n      "why": "ověřeno"\n    }\n  ]\n}', False),
                               ("x" * tasks.REPLY_MAX, True), ("the report", False), (None, False)])

    def test_ac13_sessions_side_by_side(self):
        self.session("a").command(0, "feature:start", "BL-7").turn(1).worked(10, 600)
        self.session("b", branch="feature/BL-7-x").prompt(5, "go").turn(6).worked(15, 600)
        t = self.one()
        self.assertEqual([x["work"] for x in steps(t)], [600, 300])
        self.assertAddsUp(t)

    def test_ac13_the_row_that_started_first_takes_the_time(self):
        self.session("a").command(0, "feature:start", "BL-7").turn(1).turn(20, flow("lint")).turn(39).worked(40, 2400)
        self.session("b", branch="feature/BL-7-x").prompt(10, "go").turn(11).turn(29).worked(30, 1200)
        self.assertEqual([(x["name"], x["work"]) for x in steps(self.one())],
                         [("analyza", 1200), ("lint", 600), (None, 600)])

    def test_ac14_agent_that_outlives_its_ticket(self):
        s = self.session("a").command(0, "feature:start", "BL-7").turn(1).worked(2, 120)
        s.agent("x").turn(1).turn(20)
        s.command(5, "feature:start", "BL-8").turn(6).worked(30, 1500)
        got = self.by_ticket()
        self.assertEqual({k: t["work"] for k, t in got.items()}, {"BL-7": 1200, "BL-8": 1500})


class State(Base):
    def test_ac26_states(self):
        for i in range(5):
            s = self.session(f"s{i}").command(i, "feature:start", f"BL-{i}").turn(i)
            if i == 2:
                s.turn(i, flow("hotovo"))
        got = self.by_ticket(live={"s0": "running", "s1": "waiting"},
                             backlog=lambda root: {"BL-3": ("Closed one", True), "BL-4": ("Open one", False)})
        self.assertEqual([got[f"BL-{i}"]["state"] for i in range(5)],
                         ["running", "waiting", "done", "done", "idle"])
        self.assertEqual(got["BL-4"]["title"], "Open one")

    def test_live_session_that_moved_on(self):
        self.session("a").command(0, "feature:start", "BL-7").turn(1).command(2, "feature:start", "BL-8").turn(3)
        got = self.by_ticket(live={"a": "running"})
        self.assertEqual((got["BL-7"]["state"], got["BL-8"]["state"]), ("idle", "running"))

    def test_ac28_detail_of_a_task_out_of_range(self):
        self.session("old").command(0, "feature:start", "BL-7").turn(1)
        with mock.patch.object(cm, "PROJECTS", self.projects), mock.patch.object(cm, "SESSIONS", self.base), \
                mock.patch.object(cm.time, "time", lambda: 4e9):
            self.assertEqual(cm.build_tasks(30)["tasks"], [])
            [t] = cm.build_tasks(0)["tasks"]
            self.assertEqual(cm.task_detail(t["id"])["task"]["ticket"], "BL-7")
            self.assertIsNone(cm.task_detail("nope"))


if __name__ == "__main__":
    unittest.main()
