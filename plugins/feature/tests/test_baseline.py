"""Run from the repository root: python3 -m unittest discover plugins/feature/tests"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_project  # noqa: E402
import test_sdlc  # noqa: E402

import baseline  # noqa: E402
import junit  # noqa: E402

UNIT = "python3 {unittest} discover -s tests -t ."
CODE = "def total(items):\n    return sum(items) + 1\n"
FIXED = "def total(items):\n    return sum(items)\n\n\ndef mean(items):\n    return 2\n"
OLD = """import unittest
class Old(unittest.TestCase):
    def test_exists(self):
        import shop
"""
NEW = """import unittest
import shop
class New(unittest.TestCase):
    def test_bl7_ac01(self):
        self.assertEqual(shop.total([1, 2]), 3)
    def test_bl7_ac02(self):
        self.assertEqual(shop.mean([1, 3]), 2)
    def test_bl7_ac03(self):
        self.assertTrue(callable(shop.total))
"""


class Baseline(test_project.ProjectCase):
    def setUp(self):
        super().setUp()
        (self.repo / "tests").mkdir()
        self.commit("shop.py", CODE)
        self.commit("tests/__init__.py", "")
        self.commit("tests/test_old.py", OLD)
        self.git("checkout", "-q", "-b", "feature/BL-7")
        self.ok("start", "BL-7", "--title", "t", "--base", "main")
        self.settings_file(prepare="", junit=UNIT)
        self.scenarios({"AC-01": False, "AC-02": True, "AC-03": False})
        self.write("tests/test_new.py", NEW)

    def write(self, name, content):
        (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / name).write_text(content, encoding="utf-8")

    def settings_file(self, **commands):
        self.write(".sdlc/project.json", json.dumps({"schema": 1, "commands": commands}))

    def scenarios(self, new, file="tests/test_new.py", level="unit"):
        rows = [{**test_sdlc.scenario(1), "id": key, "new_behavior": value,
                 "check": {"level": level, "how": "h"},
                 "tests": [f"{file}::test_bl7_{key.lower().replace('-', '')}"]}
                for key, value in new.items()]
        doc = {"schema": 1, "ticket": "BL-7", "title": "t",
               "source": {"kind": "text", "ref": "x", "text": "it works"},
               "clauses": [{"id": "S-01", "kind": "done_when", "text": "it works"}],
               "requirements": [{"id": "FR-01", "text": "r", "from": ["S-01"], "scenarios": rows}]}
        self.write(".sdlc/BL-7/requirements.json", json.dumps(doc))

    def states(self, code=None, *args):
        got, out = self.tool("baseline", *args)
        if code is not None:
            self.assertEqual(got, code, out)
        with baseline.runs.opened() as db:
            rows = baseline.saved(db, baseline.runs.mine(db))
        return {r["scenario"]: r["state"] for r, _ in rows}, out

    def test_a_bug_is_red_a_missing_feature_missing_and_working_code_passes(self):
        expected = {"AC-01": "RED", "AC-02": "MISSING", "AC-03": "PASS"}
        self.assertEqual(self.states(0)[0], expected)
        self.write("shop.py", FIXED)  # the implementation changes nothing about it
        self.assertEqual(self.states(0)[0], expected)
        self.git("add", "shop.py", "tests")
        self.git("commit", "-q", "-m", "done")
        self.assertEqual(self.states(0)[0], expected)
        self.assertEqual(self.worktrees(), 1)

    def test_a_missing_name_is_blocked_when_nobody_said_it_is_new(self):
        self.scenarios({"AC-02": False})
        states, out = self.states(1)
        self.assertEqual(states, {"AC-02": "BLOCKED"})
        self.assertIn("not marked as new", out)

    def test_whatever_keeps_the_tests_from_running_is_blocked(self):
        self.settings_file()
        self.assertIn('--prepare ""', self.tool("baseline", "--junit", UNIT)[1])
        self.assertIn("AC-01 RED", self.tool("baseline", "--junit", UNIT, "--prepare", "")[1])
        for commands, why in (({}, "no `junit`"), ({"junit": UNIT}, "no `prepare`"),
                              ({"junit": UNIT, "prepare": "exit 4"}, "exit 4"),
                              ({"junit": "no-such-runner {report}", "prepare": ""}, "exit 127"),
                              ({"junit": "true {report}", "prepare": ""}, "no tests")):
            with self.subTest(why=why):
                self.settings_file(**commands)
                states, out = self.states(1)
                self.assertEqual(set(states.values()), {"BLOCKED"})
                self.assertIn(why, out)

    def test_a_link_that_found_nothing_is_told_what_there_is(self):
        self.write("tests/test_new.py", NEW.replace("ac01", "ac01_the_sum"))
        self.scenarios({"AC-01": False})
        states, out = self.states(1)
        self.assertEqual(states, {"AC-01": "BLOCKED"})
        self.assertIn("whole name of the test", out)
        self.assertLess(out.index("test_bl7_ac01_the_sum"), out.index("test_exists"))

    def test_a_file_that_does_not_load_speaks_for_its_tests(self):
        self.write("tests/test_new.py", "from shop import mean\n" + NEW)
        self.scenarios({"AC-02": True})
        states, out = self.states(0)
        self.assertEqual(states, {"AC-02": "MISSING"})
        self.assertIn("did not load", out)
        self.assertNotIn("note:", out)  # the old test passes, so the environment works

    def test_missing_carries_a_note_when_nothing_proves_the_environment(self):
        self.scenarios({"AC-02": True})
        self.write("tests/test_new.py", "from shop import mean\n" + NEW)
        self.write("tests/test_old.py", "from shop import mean\n" + OLD)
        self.assertNotIn("note:", self.states(0)[1])  # the original version of it passes
        (self.repo / "tests" / "test_old.py").unlink()
        self.git("add", "-A", "tests")
        self.git("commit", "-q", "-m", "x")
        with baseline.runs.opened() as db:
            db.execute("update run set base_commit=?", (self.without_tests(),))
        self.assertIn("environment is not proven", self.states(0)[1])

    def without_tests(self):
        return baseline.runs.git("rev-list", "--reverse", "HEAD").splitlines()[2]

    def test_only_tests_travel_and_the_rest_has_to_be_named(self):
        self.write("shop.py", FIXED)
        self.write("data.csv", "1")
        self.write("tests/fixtures/a.json", "{}")
        out = self.states()[1]
        self.assertIn("tests/fixtures/a.json", out)
        self.assertNotIn("shop.py", out)
        self.assertNotIn("data.csv", out)
        self.assertIn("data.csv", self.states(0, "--with", "data.csv")[1])
        self.refused("nothing to carry", "baseline", "--with", "check.sh")

    def test_manual_and_unlinked_scenarios(self):
        self.scenarios({"AC-01": False}, level="manual")
        self.assertEqual(self.states(0)[0], {"AC-01": "MANUAL"})
        self.scenarios({"AC-01": False}, file="tests/test_gone.py")
        self.write("tests/test_new.py", "")
        self.assertEqual(self.states(1)[0], {"AC-01": "BLOCKED"})

    def test_e2e_scenarios_are_run_on_request_with_their_own_command(self):
        self.scenarios({"AC-01": False}, level="e2e")
        states, out = self.states(0)
        self.assertEqual(states, {})
        self.assertIn("AC-01", out)
        self.assertEqual(self.states(0, "--scenario", "AC-01", "--junit", UNIT)[0],
                         {"AC-01": "RED"})
        self.refused("no scenario AC-09", "baseline", "--scenario", "AC-09")

    def test_status_says_when_the_tests_are_no_longer_the_same(self):
        self.states(0)
        self.write("shop.py", FIXED)
        out = self.ok("status")
        self.assertIn("before the change: AC-01 RED", out)
        self.assertNotIn("HAVE CHANGED", out)
        self.write("tests/test_new.py", NEW + "\n")
        self.assertIn("HAVE CHANGED", self.ok("status"))

    def test_the_command_is_tried_out_with_its_report(self):
        self.assertIn("report: 1 passed", self.ok("project", "try", "--prepare", "", UNIT))
        code, out = self.tool("project", "try", "--prepare", "", "true {report}")
        self.assertEqual(code, 125, out)
        self.refused("exit 125", "project", "set", "junit", "true {report}", "--replace")


class Reports(unittest.TestCase):
    def cases(self, body):
        with tempfile.NamedTemporaryFile("w", suffix=".xml") as file:
            file.write(f"<testsuites><testsuite>{body}</testsuite></testsuites>")
            file.flush()
            return junit.read(file.name)

    def test_an_expectation_is_told_from_an_accident(self):
        for body, asserted in (
                ('<failure message="assert 1 == 2">def test():\n&gt; assert</failure>', True),
                ('<failure message="AssertionError: x is not a function"/>', True),
                ('<failure message="Failed: DID NOT RAISE ValueError"/>', True),
                ('<failure type="AssertionError" message="expected 1 to be 2"/>', True),
                ('<failure message="a:1 opens" type="FAILURE">  a:1 ──\n\n    Error: expect(locator)</failure>', True),
                ('<failure message="f">[Error] {\n  cause: AssertionError [E]: 1\n</failure>', True),
                ('<failure message="TypeError: f()">    assert f(1)</failure>', False),
                ('<failure type="Error" message="Cannot find module">x</failure>', False)):
            with self.subTest(body=body):
                self.assertEqual(self.cases(f'<testcase name="t">{body}</testcase>')[0].asserted,
                                 asserted)

    def test_a_link_finds_its_test_the_way_runners_name_it(self):
        cases = self.cases(
            '<testcase classname="tests.test_a.New" name="test_ac01[x]"/>'
            '<testcase classname="tests.test_b.New" name="test_ac01"><failure/></testcase>'
            '<testcase classname="web/a.test.ts" name="export &gt; BL-7 AC-02 sorts"/>'
            '<testcase classname="web/a.test.ts" name="export &gt; BL-7 AC-021 sorts"/>')
        for link, count in (("tests/test_a.py::New::test_ac01", 1), ("tests/test_a.py::test_ac01", 1),
                            ("web/a.test.ts::BL-7 AC-02 sorts", 1), ("web/a.test.ts::AC-02", 0),
                            ("web/a.test.ts", 0)):
            with self.subTest(link=link):
                self.assertEqual(len(junit.named(cases, link)[0]), count)

    def test_unittest_reports_the_worst_of_a_test(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "test_x.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n"
                "    def test_sub(self):\n        for i in 1, 2:\n"
                "            with self.subTest(i=i): self.assertEqual(i, 1)\n"
                "    def test_error(self): None.x\n"
                "    @unittest.skip('no')\n    def test_skip(self): pass\n"
                "    def test_ok(self): pass\n", encoding="utf-8")
            report = Path(folder, "r.xml")
            subprocess.run([sys.executable, str(junit.UNITTEST), "discover"], cwd=folder,
                           env={"SDLC_REPORT": str(report)}, capture_output=True)
            got = {c.name: (c.state, c.asserted) for c in junit.read(report)}
        self.assertEqual(got, {"test_sub": ("failed", True), "test_error": ("failed", False),
                               "test_skip": ("skipped", False), "test_ok": ("passed", False)})


if __name__ == "__main__":
    unittest.main()
