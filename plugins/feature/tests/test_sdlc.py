"""Run from the repository root: python3 -m unittest discover plugins/feature/tests"""
import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import sdlc  # noqa: E402

BACKLOG = """# Backlog

### BL-70 — Another ticket
**Done when:** something else

### BL-7 — Export invoices
**Done when:** the export respects the period
and only an administrator gets it

<!-- last-id: BL-70 -->
"""


def scenario(number, **extra):
    return {"id": f"AC-{number:02}", "given": "g", "when": "w", "then": "t",
            "check": {"level": "unit", "how": "a test"}, "new_behavior": False, **extra}


DOC = {
    "schema": 1, "ticket": "BL-7", "title": "Export invoices",
    "source": {"kind": "backlog", "ref": "BL-7",
               "text": "the export respects the period and only an administrator gets it"},
    "clauses": [
        {"id": "S-01", "kind": "done_when", "text": "the export respects the period"},
        {"id": "S-02", "kind": "done_when", "text": "and only an administrator gets it"}],
    "requirements": [
        {"id": "FR-01", "text": "period", "from": ["S-01"], "scenarios": [scenario(1)]},
        {"id": "FR-02", "text": "access", "from": ["S-02"], "scenarios": [scenario(2)]}],
}


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = mock.patch.dict("os.environ", {"SDLC_DB": str(self.root / "none.sqlite3")})
        env.start()
        self.addCleanup(env.stop)
        (self.root / "BACKLOG.md").write_text(BACKLOG, encoding="utf-8")
        self.folder = self.root / ".sdlc" / "BL-7"
        self.folder.mkdir(parents=True)
        self.doc = copy.deepcopy(DOC)

    def run_tool(self, *args, write=True):
        if write:
            (self.folder / "requirements.json").write_text(json.dumps(self.doc), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = sdlc.main([args[0], str(self.folder), *args[1:]])
        return code, out.getvalue()

    def saved(self):
        return json.loads((self.folder / "requirements.json").read_text(encoding="utf-8"))

    def fails(self, text):
        code, out = self.run_tool("check")
        self.assertEqual(code, 1, out)
        self.assertIn(text, out)

    def test_valid(self):
        code, out = self.run_tool("check")
        self.assertEqual(code, 0, out)
        self.assertIn("DRAFT · requirements 2 · scenarios 2", out)

    def test_part_of_done_when_in_no_clause(self):
        self.doc["clauses"].pop()
        self.doc["requirements"].pop()
        self.fails("in no clause: “and only an administrator gets it”")

    def test_single_dropped_word_is_reported(self):
        self.doc["clauses"][1]["text"] = "an administrator gets it"
        self.fails("in no clause: “and only”")

    def test_clause_without_requirement(self):
        self.doc["requirements"].pop()
        self.fails("no requirement: S-02")

    def test_repeated_words_need_two_quotes(self):
        self.assertEqual(sdlc.unclaimed("a b, a b", ["a b"]), ([", a b"], []))
        self.assertEqual(sdlc.unclaimed("a b, a b", ["a b", "a b"]), ([], []))

    def test_paraphrased_clause(self):
        self.doc["clauses"][0]["text"] = "export respects a period"
        self.fails("not a verbatim quote")

    def test_source_differs_from_backlog(self):
        self.doc["requirements"].pop()
        self.doc["clauses"].pop()
        self.doc["source"]["text"] = "the export respects the period"
        self.fails("not the whole Done when of BL-7")
        self.doc["source"]["text"] = self.doc["clauses"][0]["text"] = "the export works"
        self.fails("not the whole Done when of BL-7")

    def test_tracker_without_labels(self):
        (self.root / "BACKLOG.md").write_text(
            "### BL-7 Export\n" + DOC["source"]["text"] + "\n", encoding="utf-8")
        self.assertEqual(self.run_tool("check")[0], 0)

    def test_closed_ticket_is_compared_with_the_archive(self):
        (self.root / "BACKLOG.md").rename(self.root / "BACKLOG.done.md")
        code, out = self.run_tool("check")
        self.assertEqual(code, 0, out)
        self.assertNotIn("not compared", out)

    def test_ticket_with_a_file_of_its_own(self):
        (self.root / "BACKLOG.md").unlink()
        (self.root / "backlog").mkdir()
        file = self.root / "backlog" / "BL-7.md"
        file.write_text(f"# BL-7 — Export\n**Priority:** low\n\nWhy.\n\n**Done when:** {DOC['source']['text']}\n",
                        encoding="utf-8")
        code, out = self.run_tool("check")
        self.assertEqual(code, 0, out)
        self.assertNotIn("not compared", out)
        file.write_text("# BL-7 — Export\n**Done when:** something else\n", encoding="utf-8")
        self.fails("not the whole Done when of BL-7")

    def test_ticket_missing_in_backlog_is_a_note(self):
        (self.root / "BACKLOG.md").unlink()
        code, out = self.run_tool("check")
        self.assertEqual(code, 0, out)
        self.assertIn("not compared", out)

    def test_requirement_without_scenario(self):
        self.doc["requirements"][0]["scenarios"] = []
        self.fails("FR-01: no scenario")

    def test_no_requirement(self):
        self.doc["requirements"] = []
        self.fails("at least one")

    def test_requirement_without_support(self):
        self.doc["requirements"][0]["from"] = []
        self.fails("'from' is empty")
        self.doc["requirements"][0]["from"] = ["S-09"]
        self.fails("unknown S-09")

    def test_duplicate_id(self):
        self.doc["requirements"][1]["scenarios"][0]["id"] = "AC-01"
        self.fails("AC-01 is used twice")

    def test_malformed_input_is_an_error_not_a_crash(self):
        for key, value in (("clauses", [1]), ("requirements", [{"id": 5}]), ("source", []),
                           ("schema", True), ("approved", {}), ("requirments", [])):
            with self.subTest(key=key):
                self.doc = {**copy.deepcopy(DOC), key: value}
                self.assertEqual(self.run_tool("check")[0], 1)
        self.doc = []
        self.assertEqual(self.run_tool("check")[0], 1)

    def test_escape_sequences_do_not_reach_the_terminal(self):
        self.doc["title"] = "a\x1b[2Jb"
        self.assertNotIn("\x1b", self.run_tool("check")[1])

    def test_assumption_is_visible_until_the_user_approves(self):
        self.doc["assumptions"] = [{"id": "A-01", "text": "both days count"}]
        self.doc["requirements"][0]["scenarios"][0]["from"] = ["A-01"]
        self.assertIn("NOT CONFIRMED", self.run_tool("check")[1])
        self.assertEqual(self.run_tool("approve", "--by", "yolo")[0], 0)
        self.assertIn("NOT CONFIRMED", self.run_tool("check", write=False)[1])
        self.run_tool("approve", "--by", "user", write=False)
        out = self.run_tool("check", write=False)[1]
        self.assertIn("(confirmed)", out)
        self.assertIn("both days count", out)
        self.assertEqual(self.saved()["approved"]["revision"], 1)

    def test_change_after_approval_needs_a_new_one(self):
        self.assertEqual(self.run_tool("check", "--approved")[0], 1)
        self.run_tool("approve", "--by", "user")
        self.assertEqual(self.run_tool("check", "--approved", write=False)[0], 0)
        self.doc = self.saved()
        self.doc["requirements"][0]["scenarios"][0]["tests"] = ["test_x.py::BL-7 AC-01"]
        self.assertEqual(self.run_tool("check", "--approved")[0], 0)
        self.doc["requirements"][0]["scenarios"][0]["then"] = "something weaker"
        code, out = self.run_tool("check", "--approved")
        self.assertEqual(code, 1)
        self.assertIn("CHANGED since revision 1", out)
        self.assertEqual(self.run_tool("approve", "--by", "yolo")[0], 1)
        self.assertEqual(self.run_tool("approve", "--by", "user")[0], 0)
        self.assertEqual(self.saved()["approved"]["revision"], 2)

    def test_out_of_scope(self):
        self.doc["requirements"].pop()
        self.doc["out_of_scope"] = [{"clause": "S-02", "reason": "later"}]
        code, out = self.run_tool("check")
        self.assertEqual(code, 0, out)
        self.assertIn("will NOT be done", out)
        self.assertEqual(self.run_tool("approve", "--by", "yolo")[0], 1)
        self.assertEqual(self.run_tool("approve", "--by", "user")[0], 0)

    def test_invalid_cannot_be_approved(self):
        self.doc["requirements"].pop()
        self.assertEqual(self.run_tool("approve", "--by", "user")[0], 1)
        self.assertNotIn("approved", self.saved())

    def test_no_scenarios(self):
        self.assertEqual(self.run_tool("check", write=False)[0], 1)
        (self.folder / "decisions.md").write_text(
            "# Decisions\n\nScenarios: none — a typo in a label\n", encoding="utf-8")
        code, out = self.run_tool("check", "--approved", write=False)
        self.assertEqual(code, 0, out)
        self.assertIn("NO SCENARIOS — a typo", out)
        self.assertEqual(self.run_tool("approve", "--by", "user", write=False)[0], 0)

    def test_folder_outside_sdlc(self):
        self.folder = self.root / "BL-7"
        self.assertEqual(self.run_tool("check", write=False)[0], 1)


if __name__ == "__main__":
    unittest.main()
