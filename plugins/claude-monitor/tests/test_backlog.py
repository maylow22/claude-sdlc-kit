"""Both shapes of a backlog: a file per ticket, and BACKLOG.md with its archive."""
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

    def test_a_file_per_ticket(self):
        self.write("backlog/BL-1.md", "# BL-1 — One\n**Priority:** low\n\nx\n")
        self.assertIsNone(self.find())  # a folder of the product until the marker says otherwise
        self.write("backlog/README.md", "# Backlog\n<!-- sdlc-backlog: BL -->\n")
        self.assertEqual(self.find(), str(self.root))
        self.write("backlog/BL-10.md", "# BL-10 — Ten\n**Priority:** high\n**Branch:** feature/BL-10-x\n\nWhy.\n")
        self.write("backlog/BL-9.md", "# BL-9 — Nine\n**Priority:** high\n**Oblast:** a\n\nWhy.\n")
        self.write("backlog/BL-2.md", "# BL-2 — Two\n**Closed:** 2026-01-01 · done\n")
        self.write("backlog/BL-3.md", "# BL-3 — Three\n**Closed:** 2026-01-02 · done\n")
        self.write("backlog/BL-4.md", "no heading\n")
        open_, done = monitor.project_backlog(self.root)
        self.assertEqual(self.ids(open_), [("high priority", ["BL-9", "BL-10"]), ("low priority", ["BL-1"])])
        self.assertEqual((open_["count"], open_["lastId"]), (3, "BL-10"))
        self.assertEqual(self.ids(done), [("", ["BL-3", "BL-2"])])
        nine = open_["sections"][0]["tickets"][0]
        self.assertEqual((nine["title"], nine["fields"], nine["body"]), ("Nine", [["Oblast", "a"]], "Why."))
        self.assertEqual(monitor.live_tickets(open_, "feature/BL-10-x"), ["BL-10"])

    def test_an_example_in_a_ticket_is_its_text(self):
        self.write("backlog/README.md", "<!-- sdlc-backlog: P2 -->\n")
        body = "x\n\n```\n**Closed:** 2026\n## a\n### P2-9 — b\n```\n\n## c\n\nend"
        self.write("backlog/P2-1.md", f"# P2-1: no dash\n**Priority:** low\n\n{body}\n")
        open_, done = monitor.project_backlog(self.root)
        self.assertIsNone(done)
        ticket = open_["sections"][0]["tickets"][0]
        self.assertEqual((ticket["title"], ticket["body"]), ("no dash", body))
        old = monitor.parse_backlog("## High\n### BL-1 — a\n```foo``` is\n```\n### BL-2 — b\n")
        self.assertEqual(old["count"], 2)

    def test_a_change_shows_up(self):
        self.write("backlog/README.md", "<!-- sdlc-backlog: BL -->\n")
        file = self.write("backlog/BL-1.md", "# BL-1 — One\n**Priority:** low\n")
        self.assertEqual(monitor.project_backlog(self.root)[0]["count"], 1)
        file.write_text("# BL-1 — One\n**Closed:** 2026-01-01 · done\n", encoding="utf-8")
        os.utime(file, (1, 1))
        open_, done = monitor.project_backlog(self.root)
        self.assertEqual((open_["count"], done["count"]), (0, 1))

    def test_the_older_shape(self):
        self.write("BACKLOG.md", "# B\n\n## Vysoká\n\n### BL-1 — One\nx\n\n<!-- last-id: BL-2 -->\n")
        self.write("BACKLOG.done.md", "# D\n\n### BL-2 — Two\nx\n")
        self.assertEqual(self.find(), str(self.root))
        open_, done = monitor.project_backlog(self.root)
        self.assertEqual((self.ids(open_), open_["lastId"]), ([("Vysoká", ["BL-1"])], "BL-2"))
        self.assertEqual(done["count"], 1)


if __name__ == "__main__":
    unittest.main()
