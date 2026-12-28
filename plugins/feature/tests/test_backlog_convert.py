"""`tools/backlog_convert.py`: BACKLOG.md + BACKLOG.done.md -> backlog/<ID>.md, once."""
import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent / "tools"
MONITOR = HERE.parent.parent / "claude-monitor" / "tools" / "claude_monitor.py"
sys.path.insert(0, str(TOOLS))


def load_monitor():
    spec = importlib.util.spec_from_file_location("claude_monitor", MONITOR)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FENCE = "```"
OPEN = f"""# Backlog

Práce, která se zrovna nedělá.

## Vysoká priorita

### BL-3 — Monitor: přepnout "polling" na SSE
**Oblast:** výkon · plugins/claude-monitor

Dashboard polluje každou sekundu.

**Pozor:** roste s počtem sessions
**Hotovo když:** dashboard se obnovuje bez pollingu
a v klidu bere pod 1 % CPU

Požadavky schválené s plánem 2026-12-01 (user):

{FENCE}
FR-01 · něco
## tohle není nadpis
**Tohle:** není pole
{FENCE}

## Medium priority

### BL-5 — Second
**Area:** docs
**Branch:** `feature/BL-5-second`

Text.

**Done when:** docs match

## Nízká priorita

_Nic._

<!-- last-id: BL-7 -->
"""

DONE = """# Backlog — uzavřené

Tickety, které opustily BACKLOG.md.

### BL-2 — Old one
**Uzavřeno:** 2026-11-01 · done · commit abc
**Oblast:** x

Was done.
"""

BL3 = f"""---
id: BL-3
title: "Monitor: přepnout \\"polling\\" na SSE"
status: open
priority: high
area: výkon · plugins/claude-monitor
branch:
closed:
---

Dashboard polluje každou sekundu.

**Pozor:** roste s počtem sessions

## Done when

dashboard se obnovuje bez pollingu
a v klidu bere pod 1 % CPU

Požadavky schválené s plánem 2026-12-01 (user):

{FENCE}
FR-01 · něco
## tohle není nadpis
**Tohle:** není pole
{FENCE}
"""

BL5 = """---
id: BL-5
title: Second
status: open
priority: medium
area: docs
branch: feature/BL-5-second
closed:
---

Text.

## Done when

docs match
"""

BL2 = """---
id: BL-2
title: Old one
status: closed
priority:
area: x
branch:
closed: 2026-11-01 · done · commit abc
---

Was done.
"""


class Convert(unittest.TestCase):
    def setUp(self):
        import backlog_convert
        self.bc = backlog_convert
        quiet = contextlib.ExitStack()  # main() reports on stdout and stderr; the test reads its result
        quiet.enter_context(contextlib.redirect_stdout(io.StringIO()))
        quiet.enter_context(contextlib.redirect_stderr(io.StringIO()))
        self.addCleanup(quiet.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, open_=OPEN, done=DONE):
        (self.root / "BACKLOG.md").write_text(open_, encoding="utf-8")
        if done is not None:
            (self.root / "BACKLOG.done.md").write_text(done, encoding="utf-8")

    # AC-10
    def test_every_ticket_becomes_a_file(self):
        self.put()
        res = self.bc.convert(self.root)
        self.assertEqual(sorted(res.files),
                         ["backlog/BL-2.md", "backlog/BL-3.md", "backlog/BL-5.md", "backlog/README.md"])
        self.assertEqual(res.files["backlog/BL-3.md"], BL3)
        self.assertEqual(res.files["backlog/BL-5.md"], BL5)
        self.assertEqual(res.files["backlog/BL-2.md"], BL2)
        self.assertIn("<!-- last-id: BL-7 -->", res.files["backlog/README.md"])
        self.assertTrue(any("Práce, která se zrovna nedělá." in x for x in res.leftovers))
        self.assertFalse(any("_Nic._" in x for x in res.leftovers))

    def test_label_with_a_comma(self):  # "Hotovo, když" is how most of the real backlogs write it
        self.put(OPEN.replace("**Hotovo když:**", "**Hotovo, když:**"))
        self.assertEqual(self.bc.convert(self.root).files["backlog/BL-3.md"], BL3)

    def test_marker_quoted_in_a_ticket_is_text(self):  # only the marker line itself belongs to the file
        line = "AC-09 · jen backlog/README.md s <!-- last-id: BL-0 --> · prázdný backlog"
        self.put(OPEN.replace("FR-01 · něco\n", f"FR-01 · něco\n{line}\n"))
        res = self.bc.convert(self.root)
        self.assertIn(line, res.files["backlog/BL-3.md"])
        self.assertIn("<!-- last-id: BL-7 -->", res.files["backlog/README.md"])

    def test_dry_run_writes_nothing_and_write_replaces_the_old_files(self):
        self.put()
        self.assertEqual(self.bc.main([str(self.root)]), 0)
        self.assertFalse((self.root / "backlog").exists())
        self.assertEqual(self.bc.main(["--write", str(self.root)]), 0)
        self.assertEqual((self.root / "backlog" / "BL-3.md").read_text(encoding="utf-8"), BL3)
        self.assertFalse((self.root / "BACKLOG.md").exists())
        self.assertFalse((self.root / "BACKLOG.done.md").exists())

    def test_without_archive(self):
        self.put(done=None)
        self.assertEqual(sorted(self.bc.convert(self.root).files),
                         ["backlog/BL-3.md", "backlog/BL-5.md", "backlog/README.md"])

    # AC-10, the monitor's half: it reads back what the converter wrote
    def test_monitor_reads_the_result(self):
        self.put()
        self.assertEqual(self.bc.main(["--write", str(self.root)]), 0)
        open_, done = load_monitor().load_backlog(str(self.root))
        got = {t["id"]: (t["title"], sec["title"]) for sec in open_["sections"] for t in sec["tickets"]}
        self.assertEqual(got, {"BL-3": ('Monitor: přepnout "polling" na SSE', "high"),
                               "BL-5": ("Second", "medium")})
        self.assertEqual([t["id"] for s in done["sections"] for t in s["tickets"]], ["BL-2"])

    # AC-11
    def refused(self, open_=OPEN, done=DONE, word=""):
        self.put(open_, done)
        with self.assertRaises(self.bc.ConvertError) as cm:
            self.bc.convert(self.root)
        self.assertIn(word, str(cm.exception))
        self.assertNotEqual(self.bc.main(["--write", str(self.root)]), 0)
        self.assertTrue((self.root / "BACKLOG.md").exists())
        self.assertFalse((self.root / "backlog" / "BL-3.md").exists())

    def test_unknown_priority_heading(self):
        self.refused(OPEN.replace("## Medium priority", "## Někdy"), word="Někdy")

    def test_unreadable_ticket_heading(self):
        self.refused(OPEN.replace("### BL-5 — Second", "### Bez čísla"), word="Bez čísla")

    def test_duplicate_id(self):
        self.refused(done=DONE.replace("BL-2 — Old one", "BL-5 — Old one"), word="BL-5")

    def test_archive_with_level_two_headings(self):  # how gemchat2 keeps its 161 closed tickets
        self.put(done=DONE.replace("### BL-2 — Old one", "## BL-2 — Old one"))
        self.assertEqual(self.bc.convert(self.root).files["backlog/BL-2.md"], BL2)

    def test_other_heading_in_the_archive(self):
        self.refused(done=DONE + "\n## Poznámky\n\nDůležitý detail.\n", word="Poznámky")

    def test_heading_inside_a_ticket(self):
        self.refused(OPEN.replace("**Pozor:** roste", "## Poznámky\n\n**Pozor:** roste"), word="Poznámky")

    def test_priority_word_only_at_the_start_of_a_heading(self):
        self.refused(OPEN.replace("### BL-5 — Second", "## Low-level notes\n\n### BL-5 — Second"),
                     word="Low-level notes")

    def test_unclosed_fence(self):  # a prose line starting with ``` would swallow every ticket after it
        self.refused(done=DONE.replace("Was done.", "```text jde do souboru sám\n\n### BL-1 — Další\n\nText."),
                     word="```")

    def test_existing_backlog_folder(self):
        (self.root / "backlog").mkdir()
        (self.root / "backlog" / "README.md").write_text("x", encoding="utf-8")
        self.refused(word="backlog/")


if __name__ == "__main__":
    unittest.main()
