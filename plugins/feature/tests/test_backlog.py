"""Run from the repository root: python3 -m unittest discover plugins/feature/tests"""
import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import backlog  # noqa: E402
import content  # noqa: E402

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
        return self.do("add", "--title", title, "--priority", priority, text="Why.\n\n**Done when:** x").split()[0]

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
        self.assertRegex(Path("backlog/BL-1.md").read_text(),
                         r"\A# BL-1 — Low one\n\*\*Closed:\*\* [\d-]{10} · done · abc\n\*\*Branch:\*\* feature/BL-1-y\n")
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
            Path("backlog/BL-9.md").write_text(f"# BL-9 — {name}\n**Priority:** low\n")
            self.commit()
        self.git("merge", "-q", "a", code=1)
        self.assertEqual(self.add(), "BL-10")

    def test_number_seen_only_on_another_branch(self):
        self.commit()
        self.git("checkout", "-qb", "other")
        Path("backlog/BL-41.md").write_text("# BL-41 — x\n")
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

    def test_an_example_is_no_label(self):
        text = "Why.\n\n```\n# a comment\n**Closed:** 2026\n**Branch:** a\n```"
        self.do("add", "--title", "x", "--priority", "low", text=text)
        self.do("branch", "BL-1", "b")
        self.assertIn("BL-1 — x · on b", self.do("list"))
        self.do("branch", "BL-1")
        self.assertEqual(Path("backlog/BL-1.md").read_text(), f"# BL-1 — x\n**Priority:** low\n{text}\n")

    def test_one_bad_file_does_not_stop_the_others(self):
        self.add()
        Path("backlog/BL-2.md").write_text("no heading\n")
        Path("backlog/BL-3.md").write_text("\ufeff# BL-3 — bom\n**Priority:** low\n")
        out = self.do("list")
        self.assertIn("BL-2.md left out", out)
        self.assertIn("BL-3 — bom", out)
        self.do("close", "BL-1", "--as", "done")

    def test_refused(self):
        self.do("add", "--title", "x", "--priority", "low", text="", code=1)
        self.do("add", "--title", "x", "--priority", "low", text="a\n# BL-1 — b", code=1)
        self.do("show", "BL-7", code=1)
        self.do("init", code=1)


class Old(Case):
    def test_life_of_a_ticket(self):
        self.old()
        self.assertEqual(self.add("New", "medium"), "BL-100")  # an example counts too, a gap is harmless
        self.assertIn("medium (1)\n  BL-100 — New", self.do("list"))
        self.do("branch", "BL-3", "feature/BL-3-x")
        text = Path("BACKLOG.md").read_text()
        self.assertIn("### BL-3 — Three\n**Branch:** feature/BL-3-x\n**Oblast:** a\n", text)
        self.assertTrue(text.endswith("\n\n<!-- last-id: BL-100 -->\n"))
        self.do("close", "BL-3", "--as", "stale")
        self.assertNotIn("Text three", Path("BACKLOG.md").read_text())
        done = Path("BACKLOG.done.md").read_text()
        self.assertRegex(done, r"\A# Closed\n\n### BL-3 — Three\n\*\*Closed:\*\* [\d-]{10} · stale\n")
        self.assertIn("BL-99 — an example", done)
        self.assertIn("**Hotovo když:** x\n\n### BL-4 — Four", done)

    def test_conversion_keeps_everything(self):
        self.old()
        self.assertIn("Nothing has changed", self.do("convert", code=1))
        self.assertFalse(Path("backlog").exists())
        self.do("convert", "--yes")
        self.assertFalse(Path("BACKLOG.md").exists() or Path("BACKLOG.done.md").exists())
        got = {p.stem: p.read_text() for p in Path("backlog").glob("BL-*.md")}
        self.assertEqual(sorted(got), ["BL-1", "BL-2", "BL-3", "BL-4", "BL-5"])
        self.assertTrue(got["BL-3"].startswith("# BL-3 — Three\n**Priority:** high\n**Oblast:** a\n\nText three."))
        self.assertIn("BL-99 — an example", got["BL-3"])
        self.assertIn("**Priority:** low", got["BL-1"])
        self.assertEqual(got["BL-4"], "# BL-4 — Four\n**Closed:** 2026-01-02 · done · abc\nText four.\n")
        self.assertIn("**Closed:**", got["BL-2"])
        about = Path("backlog/README.md").read_text()
        self.assertIn("Jira has the rest.", about)
        self.assertNotIn("Nic", about)
        self.assertIn("3 open", self.do("list"))

    def test_conversion_of_our_own_backlog(self):
        here = Path(__file__).resolve().parents[3]
        if not (here / "BACKLOG.md").is_file():
            self.skipTest("converted already")
        lines = []
        for name in ("BACKLOG.md", "BACKLOG.done.md"):
            text = (here / name).read_text()
            Path(name).write_text(text)
            lines += [r for r in text.splitlines() if r.strip() and not re.match(r"#|_|<!--", r)]
        self.commit()
        self.do("convert", "--yes")
        now = "\n".join(p.read_text() for p in Path("backlog").glob("*.md")).splitlines()
        self.assertEqual([r for r in lines if r not in now], [])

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

    def test_side_by_side_nothing_is_lost(self):
        self.old()
        tool = [sys.executable, backlog.__file__]
        running = [subprocess.Popen([*tool, "add", "--title", f"T{i}", "--priority", ("high", "low")[i % 2]],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for i in range(6)]
        for one in running:
            one.stdin.write("Why.\n")
            one.stdin.close()
        keys = set()
        for one in running:
            keys.add(one.stdout.read().split()[0])
            one.stdout.close()
            self.assertEqual(one.wait(), 0)
        self.assertEqual(len(keys), 6)
        self.assertIn("9 open", self.do("list"))

    def test_only_its_own_piece_of_the_file_changes(self):
        for end in ("\n", ""):
            two = "### BL-2 — Two\n```\na\n\n\n\nb\n<!-- last-id: BL-1 -->\n```\nlast  "
            self.lay("# B\n\n## High\n\n### BL-1 — One\n\n**Done when:** x  \n\n" + two + end)
            Path("BACKLOG.done.md").unlink(missing_ok=True)
            self.do("close", "BL-1", "--as", "done")
            self.assertEqual(Path("BACKLOG.md").read_text(), "# B\n\n## High\n\n" + two + "\n")
            key = self.add("New", "high")
            self.assertTrue(Path("BACKLOG.md").read_text().endswith(
                f"{two}\n\n### {key} — New\nWhy.\n\n**Done when:** x\n\n<!-- last-id: {key} -->\n"))
            self.do("close", "BL-2", "--as", "done")
            self.assertIn(two.partition("\n")[2].rstrip(), Path("BACKLOG.done.md").read_text())

    def test_the_marker_gets_a_line_of_its_own(self):
        self.lay("## High\n\n### BL-1 — a\nx\n\n## Low\n\n### BL-2 — b\nlast")
        self.add("New", "high")
        self.assertTrue(Path("BACKLOG.md").read_text().endswith("last\n\n<!-- last-id: BL-3 -->\n"))

    def test_ends_of_lines_stay(self):
        Path("BACKLOG.md").write_bytes(OLD.replace("\n", "\r\n").encode())
        self.do("branch", "BL-3", "x")
        got = Path("BACKLOG.md").read_bytes()
        self.assertEqual(got.count(b"\n"), got.count(b"\r\n"))
        self.assertIn("**Branch:** x\r\n**Oblast:**".encode(), got)

    def test_a_fence_nobody_closes_swallows_nothing(self):
        self.lay("## High\n\n### BL-1 — --yolo skips\n```foo``` is broken\n\n```\n\n## Low\n\n### BL-2 — t\nx\n")
        self.assertIn("low (1)\n  BL-2", self.do("list"))
        self.do("convert", "--yes")
        self.assertTrue(Path("backlog/BL-1.md").read_text().startswith("# BL-1 — --yolo skips\n"))
        self.assertTrue(Path("backlog/BL-2.md").exists())

    def test_what_it_does_not_understand_stays_as_it_is(self):
        for text, said in (("# B\n\n- [ ] do a\n", "shape of its own"), ("## BL-1 — One\nx\n", "shape of its own"),
                           ("## High\n\n### BL-1 — a\n\n### [BL-3] three\n", "another shape"),
                           ("## Bugs\n\n### BL-1 — a\n\n## Follow-ups\n\n### BL-2 — a\n", '--section "Bugs=')):
            self.lay(text)
            self.assertIn(said, self.do("list", code=1) if "own" in said else self.do("convert", "--yes", code=1))
            self.do("convert", "--yes", code=1)
            self.assertEqual(Path("BACKLOG.md").read_text(), text)
        self.assertIn("it has: Bugs, Follow-ups", self.do("add", "--title", "x", "--priority", "low", text="x", code=1))
        self.do("add", "--title", "x", "--priority", "Bugs", text="x")
        self.commit()
        self.do("convert", "--yes", "--section", "Bugs=high", "--section", "Follow-ups=low")
        self.assertIn("**Priority:** low", Path("backlog/BL-2.md").read_text())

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
        self.assertEqual(Path("backlog/BL-4.md").read_text(),
                         "# BL-4 — Four\n**Closed:** 2026 · done\n> a remark\n\nText.\n")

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
        Path("serviceDesk.md").write_text("## High\n\n### SD-18 — x\ny\n")
        self.assertEqual(self.add("New", "high"), "SD-19")


if __name__ == "__main__":
    unittest.main()
