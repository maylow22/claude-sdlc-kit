"""The backlog board's reading of both formats: BACKLOG.md (+ .done.md) and backlog/<ID>.md.

The fixtures are copies of this repository's own backlog as it stood before the new format, so
the old reading is pinned to a real file that no later ticket can change under the test.
"""
import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
spec = importlib.util.spec_from_file_location("claude_monitor", HERE.parent / "tools" / "claude_monitor.py")
cm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cm)

README = "# Backlog\n\nOne file per ticket.\n\n<!-- last-id: BL-{n} -->\n"


def ticket(n, title, priority="medium", status="open", branch="", closed=""):
    return (f"---\nid: BL-{n}\ntitle: {title}\nstatus: {status}\npriority: {priority}\n"
            f"area: test · x.py\nbranch: {branch}\nclosed: {closed}\n---\n\nText of {n}.\n\n"
            f"## Done when\n\nit works\n")


def ids(data):
    return [t["id"] for s in data["sections"] for t in s["tickets"]]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "proj"
        (self.root / ".git").mkdir(parents=True)
        (self.root / "sub").mkdir()
        cm._backlog_cache.clear()

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def board(self, branch):
        """build_backlog with one session sitting in the project, nothing else on the machine."""
        saved = cm.registry, cm.proc_table, cm.git_branch, cm.waiting_count
        cm.registry = lambda: [{"cwd": str(self.root / "sub"), "pid": 1}]
        cm.proc_table = lambda: {}
        cm.git_branch = lambda cwd, cache: branch
        cm.waiting_count = lambda sessions: 0
        try:
            return cm.build_backlog()
        finally:
            cm.registry, cm.proc_table, cm.git_branch, cm.waiting_count = saved


class OldFormat(Base):
    # AC-06
    def setUp(self):
        super().setUp()
        text = (FIXTURES / "BACKLOG.md").read_text(encoding="utf-8")
        self.put("BACKLOG.md", text.replace(
            "**Oblast:** backlog · plugins/feature, plugins/claude-monitor\n",
            "**Oblast:** backlog · plugins/feature, plugins/claude-monitor\n"
            "**Větev:** feature/BL-33-x\n"))
        shutil.copy(FIXTURES / "BACKLOG.done.md", self.root / "BACKLOG.done.md")

    def test_reads_as_before(self):
        self.assertEqual(cm.backlog_root(str(self.root / "sub"), {}), str(self.root))
        open_, done = cm.load_backlog(str(self.root))
        self.assertEqual([s["title"] for s in open_["sections"]],
                         ["Vysoká priorita", "Střední priorita", "Nízká priorita"])
        self.assertEqual(ids(open_), ["BL-32", "BL-33", "BL-36", "BL-34", "BL-35"])
        self.assertEqual(open_["lastId"], "BL-36")
        self.assertEqual(ids(done), ["BL-31", "BL-1", "BL-6", "BL-4", "BL-7", "BL-8", "BL-3", "BL-2"])
        bl33 = open_["sections"][1]["tickets"][1]
        self.assertIn(["Hotovo když", "dvě větve, z nichž každá založí a uzavře jiný ticket, se sloučí bez konfliktu"],
                      bl33["fields"])
        self.assertEqual(open_, cm.parse_backlog((self.root / "BACKLOG.md").read_text(encoding="utf-8"))
                         | {"mtime": open_["mtime"]})
        self.assertTrue(cm.has_backlog(str(self.root)))

    def test_marker_quoted_in_a_ticket_does_not_count(self):
        text = (self.root / "BACKLOG.md").read_text(encoding="utf-8").replace(
            "## Vysoká priorita", "```\nAC-09 · s <!-- last-id: BL-0 -->\n```\n\n## Vysoká priorita")
        self.assertEqual(cm.parse_backlog(text)["lastId"], "BL-36")

    def test_board(self):
        d = self.board("feature/BL-33-x")
        [p] = d["projects"]
        self.assertEqual(p["live"], ["BL-33"])
        self.assertEqual(p["open"]["count"], 5)
        self.assertEqual(p["done"]["count"], 8)


class NewFormat(Base):
    def setUp(self):
        super().setUp()
        self.put("backlog/README.md", README.format(n=0))

    # AC-08
    def test_folder(self):
        self.put("backlog/BL-1.md", ticket(1, "First", "high"))
        self.put("backlog/BL-2.md", ticket(2, "Second", "low"))
        self.put("backlog/BL-3.md", ticket(3, "Closed one", "", "closed", "", "2026-12-28 · done · x"))
        self.put("backlog/BL-4.md", ticket(4, "Running", branch="feature/BL-4-x"))
        self.put("backlog/BL-5.md", ticket(5, '"A: \\"b\\" \\\\ c"'))
        self.put("backlog/BL-6.md", "no fields here\n")
        self.assertEqual(cm.backlog_root(str(self.root / "sub"), {}), str(self.root))
        open_, done = cm.load_backlog(str(self.root))
        secs = {s["title"]: [t["id"] for t in s["tickets"]] for s in open_["sections"]}
        self.assertEqual(secs["high"], ["BL-1"])
        self.assertEqual(secs["medium"], ["BL-4", "BL-5"])
        self.assertEqual(secs["low"], ["BL-2"])
        self.assertEqual([s["title"] for s in open_["sections"]][:3], ["high", "medium", "low"])
        self.assertEqual(ids(done), ["BL-3"])
        self.assertEqual(open_["count"], 5)
        self.assertEqual(open_["lastId"], "BL-6")
        tickets = {t["id"]: t for s in open_["sections"] for t in s["tickets"]}
        self.assertEqual(tickets["BL-5"]["title"], 'A: "b" \\ c')
        self.assertIn(["area", "test · x.py"], tickets["BL-1"]["fields"])
        self.assertIn("## Done when", tickets["BL-1"]["body"])
        self.assertTrue(tickets["BL-1"]["body"].startswith("Text of 1."))
        broken = tickets["BL-6"]
        self.assertEqual(broken["title"], "BL-6.md")
        self.assertTrue(any(k == "error" for k, _ in broken["fields"]))
        self.assertIsNone(open_.get("note"))

        d = self.board("feature/BL-4-x")
        [p] = d["projects"]
        self.assertEqual(p["live"], ["BL-4"])
        self.assertEqual(p["done"]["count"], 1)

    def test_an_id_is_only_an_id(self):  # it ends up in the copied `/feature:start <id>`
        self.put("backlog/BL-1.md", ticket(1, "First").replace("id: BL-1", "id: BL-1 --yolo --codex"))
        self.put("backlog/BL-2 --yolo.md", "no fields here\n")
        open_, _ = cm.load_backlog(str(self.root))
        tickets = [t for s in open_["sections"] for t in s["tickets"]]
        self.assertEqual(len(tickets), 2)
        for t in tickets:
            self.assertNotIn(" ", t["id"])
            self.assertTrue(any(k == "error" for k, _ in t["fields"]), t)

    def test_edit_and_delete_are_seen(self):
        self.put("backlog/BL-1.md", ticket(1, "First"))
        self.assertEqual(ids(cm.load_backlog(str(self.root))[0]), ["BL-1"])
        (self.root / "backlog" / "BL-1.md").unlink()
        self.put("backlog/BL-2.md", ticket(2, "Second"))
        self.assertEqual(ids(cm.load_backlog(str(self.root))[0]), ["BL-2"])

    # AC-09
    def test_readme_only_is_an_empty_backlog(self):
        open_, done = cm.load_backlog(str(self.root))
        self.assertEqual(open_["count"], 0)
        self.assertEqual(open_["lastId"], "BL-0")
        self.assertTrue(cm.has_backlog(str(self.root)))
        self.assertEqual(len(self.board(None)["projects"]), 1)

    # AC-07
    def test_both_formats_new_wins_and_says_so(self):
        self.put("backlog/BL-1.md", ticket(1, "First"))
        shutil.copy(FIXTURES / "BACKLOG.md", self.root / "BACKLOG.md")
        open_, _ = cm.load_backlog(str(self.root))
        self.assertEqual(ids(open_), ["BL-1"])
        self.assertIn("BACKLOG.md", open_["note"])

    def test_readme_without_marker_is_not_a_backlog(self):
        self.put("backlog/README.md", "# Something else\n")
        self.assertEqual(cm.load_backlog(str(self.root)), (None, None))
        self.assertFalse(cm.has_backlog(str(self.root)))


class StrayReadme(Base):
    def test_folder_without_marker_does_not_hide_the_backlog_above(self):
        shutil.copy(FIXTURES / "BACKLOG.md", self.root / "BACKLOG.md")
        self.put("sub/backlog/README.md", "# Something else\n")
        (self.root / "sub" / "backlog" / "x").mkdir()
        self.assertEqual(cm.backlog_root(str(self.root / "sub" / "backlog" / "x"), {}), str(self.root))

    def test_marker_quoted_in_the_readme_does_not_count(self):
        self.put("backlog/README.md", "Init writes `<!-- last-id: BL-0 -->`.\n\n<!-- last-id: BL-40 -->\n")
        self.assertEqual(cm.load_backlog(str(self.root))[0]["lastId"], "BL-40")


class NoBacklog(Base):
    def test_nothing(self):
        self.assertIsNone(cm.backlog_root(str(self.root / "sub"), {}))
        self.assertEqual(cm.load_backlog(str(self.root)), (None, None))


if __name__ == "__main__":
    unittest.main()
