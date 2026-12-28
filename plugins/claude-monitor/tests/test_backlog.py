"""The backlog board: `backlog/BL-7.md`, a file per ticket."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import claude_monitor as monitor  # noqa: E402


class Backlog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / ".git").mkdir()
        (self.root / "deep").mkdir()

    def write(self, name, text):
        file = self.root / name
        file.parent.mkdir(exist_ok=True)
        file.write_text(text, encoding="utf-8")
        return file

    def ids(self, part):
        return [(s["title"], [t["id"] for t in s["tickets"]]) for s in part["sections"]]

    def find(self):
        return monitor.backlog_root(str(self.root / "deep"), {})

    def ticket(self, key, body="Why.", **fields):
        fields = {"id": key, "title": "T", "status": "open", "priority": "high", "branch": "", "closed": "", **fields}
        return self.write(f"backlog/{key}.md", "---\n" + "".join(f"{k}: {v}\n" for k, v in fields.items())
                          + f"---\n\n{body}\n")

    def test_open_by_priority_and_closed_by_date(self):
        self.ticket("BL-1", priority="low")
        self.assertIsNone(self.find())  # a folder of the product until the marker says otherwise
        self.write("backlog/README.md", "# Backlog\n<!-- sdlc-backlog: BL -->\n")
        self.assertEqual(self.find(), str(self.root))
        self.ticket("BL-10", branch="feature/BL-10-x")
        self.ticket("BL-9", title='"Nine: \\"9\\""', area="a · b")
        self.ticket("BL-2", status="closed", closed="2026-01-01 · done", branch="feature/BL-2-x")
        self.ticket("BL-3", status="closed", closed="2026-01-02 · done")
        self.write("backlog/BL-4.md", "no fields\n")
        self.write("backlog/BL-5.md", "")
        open_, done = monitor.read_backlog(self.root)
        self.assertEqual(self.ids(open_), [("high priority", ["BL-9", "BL-10"]), ("low priority", ["BL-1"])])
        self.assertEqual((open_["count"], open_["lastId"]), (3, "BL-10"))
        self.assertEqual(self.ids(done), [("", ["BL-3", "BL-2"])])
        nine = open_["sections"][0]["tickets"][0]
        self.assertEqual((nine["title"], nine["fields"], nine["body"]), ('Nine: "9"', [["area", "a · b"]], "Why."))
        self.assertEqual(monitor.live_tickets(open_, "feature/BL-10-x"), ["BL-10"])
        self.assertEqual(monitor.live_tickets(open_, "feature/BL-2-x"), [])

    def test_an_example_in_a_ticket_is_its_text(self):
        self.write("backlog/README.md", "<!-- sdlc-backlog: P2 -->\n")
        body = "x\n\n```\n---\nstatus: closed\n---\n```\n\n## Done when\n\nend"
        self.ticket("P2-1", body)
        open_, done = monitor.read_backlog(self.root)
        self.assertIsNone(done)
        self.assertEqual(open_["sections"][0]["tickets"][0]["body"], body)

    def test_it_reads_what_the_feature_plugin_writes(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "feature" / "tools"))
        import ticket
        for title in ('Monitor: a "b"', "`x` # y", "--yolo", "'a'", "key: 'v'", "plain ř"):
            text = ticket.render({"id": "BL-1", "title": title, "status": "open"}, "x")
            self.assertEqual(monitor.parse_ticket(text)["title"], title)

    def test_a_change_shows_up(self):
        self.write("backlog/README.md", "<!-- sdlc-backlog: BL -->\n")
        self.ticket("BL-1")
        self.assertEqual(monitor.read_backlog(self.root)[0]["count"], 1)
        os.utime(self.ticket("BL-1", status="closed", closed="2026-01-01 · done"), (1, 1))
        open_, done = monitor.read_backlog(self.root)
        self.assertEqual((open_["count"], done["count"]), (0, 1))


if __name__ == "__main__":
    unittest.main()
