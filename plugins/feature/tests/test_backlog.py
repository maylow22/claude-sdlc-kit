"""Run from the repository root: python3 -m unittest discover plugins/feature/tests"""
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import backlog  # noqa: E402
import content  # noqa: E402
import ticket  # noqa: E402

OLD = """# Backlog

Jira has the rest.

## Vysoká priorita

### BL-3 — Three
**Oblast:** a

Text three.

```md
### BL-99 — an example, not a ticket
```

**Hotovo když:** x

### BL-5 — Five
Text five.

## Střední priorita

_Nic._

## Nízká priorita

### BL-1 — One
Text one.

<!-- last-id: BL-6 -->
"""
DONE = "# Closed\n\n### BL-4 — Four\n**Closed:** 2026-01-02 · done · abc\nText four.\n\n### BL-2 — Two\nText two.\n"


TEXT = "Why.\n\n## Done when\n\nx"


def bare(key, title="x", **fields):
    return ticket.render({"id": key, "title": title, "status": "open", "priority": "low", **fields}, TEXT)


class Case(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name).resolve()
        self.repo = self.home / "repo"
        self.repo.mkdir()
        env = {"CLAUDE_CONFIG_DIR": str(self.home / "claude"), "SDLC_DB": str(self.home / "db")}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@t")

    def git(self, *args, code=0):
        done = subprocess.run(["git", *args], capture_output=True, text=True)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done.stdout

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "x")

    def do(self, *args, code=0, text=""):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch("sys.stdin", io.StringIO(text)):
            got = backlog.main(list(args))
        self.assertEqual(got, code, out.getvalue())
        return out.getvalue()

    def add(self, title="T", priority="medium"):
        return self.do("add", "--title", title, "--priority", priority, text=TEXT).split()[0]

    def old(self):
        Path("BACKLOG.md").write_text(OLD)
        Path("BACKLOG.done.md").write_text(DONE)
        self.commit()


class Files(Case):
    def setUp(self):
        super().setUp()
        self.do("init")

    def test_life_of_a_ticket(self):
        self.assertEqual((self.add("Low one", "low"), self.add("High one", "high")), ("BL-1", "BL-2"))
        self.commit()
        self.do("branch", "bl-1", "feature/BL-1-x")
        self.do("branch", "BL-1", "feature/BL-1-y")
        out = self.do("list")
        self.assertLess(out.index("BL-2 — High one"), out.index("BL-1 — Low one · on feature/BL-1-y"))
        self.do("close", "BL-1", "--as", "done", "--why", "abc")
        self.assertNotIn("BL-1", self.do("list"))
        self.assertIn("BL-1", self.do("list", "--closed"))
        self.assertRegex(Path("backlog/BL-1.md").read_text(), r"\A---\nid: BL-1\ntitle: Low one\nstatus: closed\n"
                         r"priority: low\narea:\nbranch: feature/BL-1-y\nclosed: [\d-]{10} · done · abc\n---\n\nWhy.\n\n"
                         r"## Done when\n\nx\n\Z")
        self.assertEqual(self.git("status", "--porcelain").split(), ["M", "backlog/BL-1.md"])
        self.do("close", "BL-1", "--as", "done", code=1)

    def test_finished_side_by_side_they_merge(self):
        keys = [self.add() for _ in range(3)]
        self.commit()
        for key in keys:
            self.git("checkout", "-qb", key, "main")
            self.do("close", key, "--as", "done")
            self.add("Found on the way")
            self.commit()
        self.git("checkout", "-q", "main")
        for key in keys:
            self.git("merge", "-q", "--no-edit", key)
        self.assertIn("3 closed", self.do("list", "--closed"))
        self.assertIn("3 open", self.do("list"))

    def test_one_number_from_two_machines_is_a_conflict(self):
        self.commit()
        for name in "ab":
            self.git("checkout", "-qb", name, "main")
            Path("backlog/BL-9.md").write_text(bare("BL-9", name))
            self.commit()
        self.git("merge", "-q", "a", code=1)
        self.assertEqual(self.add(), "BL-10")

    def test_number_seen_only_on_another_branch(self):
        self.commit()
        self.git("checkout", "-qb", "other")
        Path("backlog/BL-41.md").write_text(bare("BL-41"))
        self.commit()
        self.git("checkout", "-q", "main")
        self.assertEqual(self.add(), "BL-42")

    def test_content_of_the_product_does_not_change_with_tickets(self):
        self.commit()
        before = content.tree(str(self.repo))
        self.add()
        self.assertEqual(content.tree(str(self.repo)), before)
        Path("backlog/engine.py").write_text("x")
        self.assertNotEqual(content.tree(str(self.repo)), before)

    def test_an_example_is_no_field(self):
        text = "Why.\n\n```\n---\nstatus: closed\nbranch: a\n---\n# a comment\n## Done when\nnever\n```\n\n## Done when\n\nx"
        self.do("add", "--title", "x", "--priority", "low", "--area", " a  b ", text=text)
        self.do("branch", "BL-1", "b")
        self.assertIn("BL-1 — x · on b", self.do("list"))
        self.do("branch", "BL-1")
        fields, body = ticket.parse(Path("backlog/BL-1.md").read_text())
        self.assertEqual((fields["status"], fields["branch"], fields["area"]), ("open", "", "a b"))
        self.assertEqual(body.strip(), text)
        self.assertEqual(ticket.done_when(body), "x")

    def test_any_value_comes_back(self):
        for title in ('Monitor: a "b"', "`x` # y", "--yolo", "'a'", '"', "- [ ] c:", "\\n ř", "key: 'v'"):
            self.assertEqual(ticket.parse(ticket.render({"title": title}, "x"))[0]["title"], title)
        by_hand = "---\r\ntitle: Monitor: a # b\r\nmine: 'it''s'\r\n\r\n---\r\nx".replace("\r", "")
        self.assertEqual(ticket.parse(by_hand), ({"title": "Monitor: a # b", "mine": "it's"}, "x"))

    def test_fields_of_a_person_and_ends_of_lines_stay(self):
        text = bare("BL-1", mine="1").replace("\n", "\r\n")
        Path("backlog/BL-1.md").write_bytes(text.encode())
        self.do("set", "BL-1", "priority", "high")
        self.assertEqual(Path("backlog/BL-1.md").read_bytes().decode(), text.replace(": low", ": high"))
        self.do("set", "BL-1", "priority", "urgent", code=1)
        self.do("set", "BL-1", "title", " ", code=1)

    def test_one_bad_file_does_not_stop_the_others(self):
        self.add()
        good = bare("BL-9")
        bad = {2: "# BL-2\n", 4: good, 5: good.replace("BL-9", "BL-5").replace("low", "soon"),
               6: good.replace("BL-9", "BL-6").replace("status: open", "status: closed"),
               7: good.replace("BL-9", "BL-7").replace("area:", "area: a\n  b")}
        for n, text in bad.items():
            Path(f"backlog/BL-{n}.md").write_text(text)
        Path("backlog/BL-3.md").write_text("\ufeff" + bare("BL-3", "bom"))
        out = self.do("list")
        for n in bad:
            self.assertIn(f"BL-{n}.md left out", out)
        self.assertIn("BL-3 — bom", out)
        self.assertIn("2 open", out)
        self.do("close", "BL-1", "--as", "done")

    def test_side_by_side_each_gets_its_number(self):
        tool = [sys.executable, backlog.__file__, "add", "--title", "T", "--priority", "low"]
        running = [subprocess.Popen(tool, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for _ in range(6)]
        for one in running:
            one.stdin.write(TEXT)
            one.stdin.close()
        for one in running:
            one.stdout.read()
            one.stdout.close()
            self.assertEqual(one.wait(), 0)
        self.assertIn("6 open", self.do("list"))

    def test_refused(self):
        self.do("add", "--title", "x", "--priority", "low", text="", code=1)
        self.do("add", "--title", "x", "--priority", "low", text="a, without a condition", code=1)
        self.do("show", "BL-7", code=1)
        self.do("init", code=1)


class Old(Case):
    def test_nothing_but_the_conversion_works_with_it(self):
        self.old()
        for args in (("list",), ("show", "BL-3"), ("close", "BL-3", "--as", "done"),
                     ("add", "--title", "x", "--priority", "low")):
            self.assertIn("converted first", self.do(*args, code=1, text=TEXT))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_conversion_keeps_everything(self):
        self.old()
        self.assertIn("Nothing has changed", self.do("convert", code=1))
        self.assertFalse(Path("backlog").exists())
        self.do("convert", "--yes")
        self.assertFalse(Path("BACKLOG.md").exists() or Path("BACKLOG.done.md").exists())
        got = {p.stem: p.read_text() for p in Path("backlog").glob("BL-*.md")}
        self.assertEqual(sorted(got), ["BL-1", "BL-2", "BL-3", "BL-4", "BL-5"])
        self.assertEqual(got["BL-3"], "---\nid: BL-3\ntitle: Three\nstatus: open\npriority: high\narea: a\nbranch:\nclosed:\n---\n\n"
                         "Text three.\n\n```md\n### BL-99 — an example, not a ticket\n```\n\n## Done when\n\nx\n")
        self.assertIn("priority: low", got["BL-1"])
        self.assertIn("closed: 2026-01-02 · done · abc\n---\n\nText four.\n", got["BL-4"])
        self.assertIn("status: closed", got["BL-2"])
        about = Path("backlog/README.md").read_text()
        self.assertIn("Jira has the rest.", about)
        self.assertNotIn("Nic", about)
        self.assertIn("3 open", self.do("list"))

    def test_labels_become_fields_and_headings(self):
        self.lay("## High\n\n### BL-1 — a\n**Area:** b\n  c\n**Branch:** `x/y`\n\nWhy.\n\n**Watch out:** w\n**Done when:** one\ntwo\n\n"
                 "- three\n\n**Solution:** s\n\n- t\n**Verified:** v\n")
        self.do("convert", "--yes")
        fields, body = ticket.parse(Path("backlog/BL-1.md").read_text())
        self.assertEqual((fields["area"], fields["branch"]), ("b c", "x/y"))
        self.assertEqual(ticket.done_when(body), "one\ntwo\n\n- three")
        self.assertEqual(body.strip(), "Why.\n\n**Watch out:** w\n\n## Done when\n\none\ntwo\n\n- three\n\n## Solution\n\ns\n\n- t\n"
                                       "**Verified:** v")

    def test_another_file(self):
        Path("serviceDesk.md").write_text("## High\n\n### SD-18 — x\ny\n")
        self.commit()
        self.assertIn("read it yourself", self.do("list", code=1))
        self.assertIn("`Done when`, write it afterwards: SD-18", self.do("convert", "--file", "serviceDesk.md", "--yes"))
        self.assertEqual(self.add(), "SD-19")

    def test_conversion_refused_and_warned(self):
        self.old()
        self.git("checkout", "-qb", "other")
        Path("BACKLOG.md").write_text(OLD.replace("five", "5"))
        self.do("convert", "--yes", code=1)  # not committed
        self.commit()
        self.git("checkout", "-q", "main")
        self.assertIn("other", self.do("convert", code=1))
        Path("BACKLOG.done.md").write_text(DONE + "\n### BL-1 — One\nagain\n")
        self.commit()
        self.assertIn("BL-1 is both", self.do("convert", "--yes", code=1))
        self.assertTrue(Path("BACKLOG.md").exists())

    def lay(self, text):
        Path("BACKLOG.md").write_text(text)
        self.commit()

    def test_a_fence_nobody_closes_swallows_nothing(self):
        self.lay("## High\n\n### BL-1 — --yolo skips\n```foo``` is broken\n\n```\n\n## Low\n\n### BL-2 — t\nx\n")
        self.do("convert", "--yes")
        self.assertIn('title: "--yolo skips"\n', Path("backlog/BL-1.md").read_text())
        self.assertIn("low (1)\n  BL-2", self.do("list"))

    def test_what_it_does_not_understand_stays_as_it_is(self):
        for text, said in (("# B\n\n- [ ] do a\n", "by hand"), ("## BL-1 — One\nx\n", "by hand"),
                           ("## High\n\n### BL-1 — a\n\n### [BL-3] three\n", "another shape"),
                           ("## Bugs\n\n### BL-1 — a\n\n## Follow-ups\n\n### BL-2 — a\n", '--section "Bugs=')):
            self.lay(text)
            self.assertIn(said, self.do("convert", "--yes", code=1))
            self.assertEqual(Path("BACKLOG.md").read_text(), text)
        self.do("convert", "--yes", "--section", "Bugs=high", "--section", "Follow-ups=low")
        self.assertIn("priority: low", Path("backlog/BL-2.md").read_text())

    def test_words_of_no_ticket_are_kept_each_time(self):
        self.lay("# B\n\n## High\n\n_Waiting for legal, do not start._\n\n### BL-1 — a\n```\n**Priority:** low\n```\n")
        self.assertIn("Waiting for legal", self.do("convert", code=1))
        self.do("convert", "--yes")
        self.assertIn("Waiting for legal", Path("backlog/README.md").read_text())
        self.assertIn("high (1)", self.do("list"))
        self.lay("# B\n\nNew words.\n\n## High\n\n### BL-7 — b\nx\n")  # an old branch was merged
        self.assertIn("here again", self.do("list"))
        self.do("convert", "--yes")
        self.assertIn("New words.", Path("backlog/README.md").read_text())
        self.assertIn("2 open", self.do("list"))

    def test_closed_below_a_remark(self):
        self.old()
        Path("BACKLOG.done.md").write_text("### BL-4 — Four\n> a remark\n\n**Closed:** 2026 · done\nText.\n")
        self.commit()
        self.do("convert", "--yes")
        self.assertIn("closed: 2026 · done\n---\n\n> a remark\n\nText.\n", Path("backlog/BL-4.md").read_text())

    def test_an_ignored_backlog_is_not_deleted(self):
        Path(".gitignore").write_text("BACKLOG*\n")
        self.lay(OLD)
        self.assertIn("ignores it", self.do("convert", "--yes", code=1))
        self.assertTrue(Path("BACKLOG.md").exists())

    def test_no_backlog_or_one_of_another_shape(self):
        self.assertIn("backlog-init", self.do("list", code=1))
        Path("backlog").mkdir()
        self.assertIn("backlog-init", self.do("list", code=1))
        Path("TODO.md").write_text("- buy milk\n")
        self.assertIn("TODO.md", self.do("list", code=1))


if __name__ == "__main__":
    unittest.main()
