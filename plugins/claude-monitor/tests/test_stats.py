"""Worked time in the statistics and on the cards. The scenarios (AC-..) are listed in backlog/BL-97.md."""
import importlib.util
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tools")]
import tasks  # noqa: E402
import transcripts  # noqa: E402
from transcripts import Transcript, use  # noqa: E402

spec = importlib.util.spec_from_file_location("claude_monitor", HERE.parent / "tools" / "claude_monitor.py")
cm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cm)


class WorkedTime(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.projects = Path(tmp.name).resolve()
        for name, value in (("PROJECTS", self.projects), ("_stats", {})):
            p = mock.patch.object(cm, name, value)
            p.start()
            self.addCleanup(p.stop)
        tasks.reset()
        self.ask = use("AskUserQuestion", questions=[])

    def session(self, sid="a"):
        return Transcript(self.projects / "p" / f"{sid}.jsonl")

    def worked(self):
        """[work, netto] in minutes: the statistics of the project and of everything have to agree."""
        got = cm.build_stats()
        whole, project = ([sum(v) / 60 for v in zip(*w.values())] for w in (got["work"], got["projects"][0]["work"]))
        self.assertEqual(whole, project)
        return whole

    def test_ac01_wait_for_an_answer(self):
        self.session().prompt(0, "go").turn(5, self.ask).result(15, self.ask).turn(19).worked(20, 1200)
        self.assertEqual(self.worked(), [10, 10])

    def test_ac01_wait_that_is_also_a_silence(self):
        self.session().prompt(0, "go").turn(5, self.ask).result(45, self.ask).turn(59).worked(60, 3600)
        self.assertEqual(self.worked(), [20, 20])

    def test_ac02_silence(self):
        self.session().prompt(0, "go").turn(5).turn(125).worked(130, 7800)
        self.assertEqual(self.worked(), [10, 10])

    def test_ac03_silence_of_just_half_an_hour_counts(self):
        self.session().prompt(0, "go").turn(5).turn(35).worked(40, 2400)
        self.assertEqual(self.worked(), [40, 40])

    def test_ac04_agent_works_while_the_session_is_silent(self):
        s = self.session().prompt(0, "go").turn(5)
        s.agent("x").turn(5).turn(25).turn(45).turn(55)
        s.turn(55).worked(60, 3600)
        self.assertEqual(self.worked(), [60, 60])

    def test_ac05_agent_is_silent_too(self):
        s = self.session().prompt(0, "go").turn(5)
        s.agent("x").turn(5).turn(15).turn(75).turn(85)
        s.turn(85).worked(90, 5400)
        self.assertEqual(self.worked(), [30, 30])

    def test_ac06_worked_today(self):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        with mock.patch.object(transcripts, "START", now - timedelta(minutes=20)):
            self.session().prompt(0, "go").turn(5, self.ask).result(15, self.ask).turn(19).worked(20, 1200)
        with mock.patch.object(cm.time, "strftime", side_effect=self.today(now)):
            self.assertEqual(cm.work_today(), [600, 600])

    @staticmethod
    def today(now):
        """`today` stays the day the turn ended on, should midnight pass during the test."""
        real, day = time.strftime, now.astimezone().strftime("%Y-%m-%d")
        return lambda fmt, *when: real(fmt, *when) if when else day

    def test_ac07_answer_comes_in_a_later_read(self):
        s = self.session().prompt(0, "go").turn(5, self.ask)
        cm.build_stats()
        s.result(15, self.ask).turn(19).worked(20, 1200)
        self.assertEqual(self.worked(), [10, 10])


if __name__ == "__main__":
    unittest.main()
