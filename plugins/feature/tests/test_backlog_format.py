"""The number script of `commands/backlog-add.md` and the merge property of both backlog formats.

The script is run exactly as the command file prints it - the test extracts the ```sh block -
so the instructions the model follows and the test cannot drift apart. Each branch gets its own
CLAUDE_CONFIG_DIR, as two clones on two machines would: the shared counter cannot help there,
only the scan of the branches can.
"""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

COMMAND = Path(__file__).resolve().parent.parent / "commands" / "backlog-add.md"
SCRIPT = re.search(r"```sh\n(.*?)```", COMMAND.read_text(encoding="utf-8"), re.S).group(1)

README = "# Backlog\n\n<!-- last-id: BL-0 -->\n"
OLD = """# Backlog

## High priority

## Medium priority

## Low priority

<!-- last-id: BL-{n} -->
"""


def ticket(n, status="open", closed=""):
    return (f"---\nid: BL-{n}\ntitle: Ticket {n}\nstatus: {status}\npriority: medium\n"
            f"area: test\nbranch:\nclosed: {closed}\n---\n\nText {n}.\n\n## Done when\n\nit works\n")


class Repo:
    def __init__(self, path: Path):
        self.path = path
        path.mkdir(parents=True)
        self.git("-c", "init.defaultBranch=main", "init", "-q")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args, check=True):
        return subprocess.run(["git", *args], cwd=self.path, capture_output=True, text=True,
                              check=check)

    def write(self, rel, text):
        p = self.path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def commit(self, msg):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)

    def next_id(self, config: Path) -> str:
        env = {**os.environ, "CLAUDE_CONFIG_DIR": str(config)}
        r = subprocess.run(["sh", "-c", SCRIPT], cwd=self.path, capture_output=True, text=True,
                           env=env)
        return r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""

    def merge(self, branch) -> bool:
        return self.git("merge", "-q", "--no-edit", branch, check=False).returncode == 0


class NumberAndMerge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.repo = Repo(base / "repo")
        self.cfg = [base / "cfg-a", base / "cfg-b"]

    def tearDown(self):
        self.tmp.cleanup()

    # AC-01
    def test_new_format_two_branches_add_and_close_merge_cleanly(self):
        r = self.repo
        r.write("backlog/README.md", README)
        r.commit("init")
        ids = []
        for name, cfg in zip("ab", self.cfg):
            r.git("checkout", "-q", "main")
            r.git("checkout", "-q", "-b", name)
            tid = r.next_id(cfg)
            ids.append(tid)
            n = tid.split("-")[1]
            r.write(f"backlog/{tid}.md", ticket(n))
            r.commit(f"add {tid}")
            r.write(f"backlog/{tid}.md", ticket(n, "closed", f"2026-12-28 · done · {name}"))
            r.commit(f"close {tid}")
        self.assertNotEqual(ids[0], ids[1], "two branches took the same number")
        r.git("checkout", "-q", "main")
        self.assertTrue(r.merge("a"))
        self.assertTrue(r.merge("b"), r.git("status", "--short").stdout)

    # AC-02 - why the new format: the old one cannot do this even with distinct numbers
    def test_old_format_two_branches_add_and_close_conflict(self):
        r = self.repo
        r.write("BACKLOG.md", OLD.format(n=0))
        r.write("BACKLOG.done.md", "# Backlog — closed\n")
        r.commit("init")
        for n, name in ((1, "a"), (2, "b")):
            r.git("checkout", "-q", "main")
            r.git("checkout", "-q", "-b", name)
            entry = f"### BL-{n} — Ticket {n}\n\nText.\n\n**Done when:** it works\n"
            r.write("BACKLOG.md", OLD.format(n=n).replace("## Medium priority\n",
                                                          "## Medium priority\n\n" + entry))
            r.commit(f"add BL-{n}")
            r.write("BACKLOG.md", OLD.format(n=n))
            r.write("BACKLOG.done.md", "# Backlog — closed\n\n" + entry.replace(
                "\n\nText", f"\n**Closed:** 2026-12-28 · done · {name}\n\nText"))
            r.commit(f"close BL-{n}")
        r.git("checkout", "-q", "main")
        self.assertTrue(r.merge("a"))
        self.assertFalse(r.merge("b"))

    # AC-03
    def test_new_format_number_sees_ticket_on_another_branch(self):
        r = self.repo
        r.write("backlog/README.md", README)
        r.commit("init")
        r.git("checkout", "-q", "-b", "other")
        r.write("backlog/BL-5.md", ticket(5, "closed", "2026-12-28 · done · x"))
        r.commit("BL-5")
        r.git("checkout", "-q", "main")
        self.assertEqual(r.next_id(self.cfg[0]), "BL-6")

    # AC-04
    def test_new_format_number_sees_old_backlog_on_unconverted_branch(self):
        r = self.repo
        r.write("backlog/README.md", README)
        r.commit("init")
        r.git("checkout", "-q", "-b", "old")
        r.git("rm", "-q", "-r", "backlog")
        r.write("BACKLOG.md", OLD.format(n=12).replace(
            "## Low priority\n", "## Low priority\n\n### BL-12 — Old\n\n**Done when:** x\n"))
        r.commit("old backlog")
        r.git("checkout", "-q", "main")
        self.assertEqual(r.next_id(self.cfg[0]), "BL-13")

    # AC-05 - a project that stayed on BACKLOG.md numbers the way it always has
    def test_old_format_number_unchanged(self):
        r = self.repo
        r.write("BACKLOG.md", OLD.format(n=4))
        r.commit("init")
        r.git("checkout", "-q", "-b", "other")
        r.write("BACKLOG.done.md", "# Backlog — closed\n\n### BL-9 — Done\n**Closed:** x\n")
        r.commit("BL-9")
        r.git("checkout", "-q", "main")
        self.assertEqual(r.next_id(self.cfg[0]), "BL-10")
        self.assertFalse((r.path / "backlog").exists())

    def test_readme_without_marker_is_not_the_new_format(self):  # a folder of somebody else's
        r = self.repo
        r.write("BACKLOG.md", OLD.format(n=4).replace("BL-4", "SD-4"))
        r.write("backlog/README.md", "# Notes about the backlog of orders\n")
        r.commit("init")
        self.assertEqual(r.next_id(self.cfg[0]), "SD-5")


if __name__ == "__main__":
    unittest.main()
