"""Run from the repository root: python3 -m unittest discover plugins/feature/tests"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from backlog_merge import Conflict, merge  # noqa: E402


def ticket(n, text="text"):
    return f"### BL-{n} — t{n}\n{text}\n\n"


def backlog(high, low="", last=9):
    return f"# Backlog\n\nWords.\n\n## High\n\n{high}## Low\n\n{low}<!-- last-id: BL-{last} -->\n"


class Merge(unittest.TestCase):
    base = backlog(ticket(1) + ticket(2) + ticket(3), ticket(4))

    def test_neighbours_closed_on_both_sides(self):
        self.assertEqual(merge(self.base, backlog(ticket(2) + ticket(3), ticket(4)),
                               backlog(ticket(1) + ticket(3), ticket(4))),
                         backlog(ticket(3), ticket(4)))

    def test_the_last_one_closed_and_the_marker_raised(self):
        self.assertEqual(merge(self.base, backlog(ticket(1) + ticket(2) + ticket(3), "", 9),
                               backlog(ticket(1) + ticket(2), ticket(4) + ticket(10), 10)),
                         backlog(ticket(1) + ticket(2), ticket(10), 10))

    def test_both_on_top_of_the_closed_ones(self):
        top = "# Closed\n\n"
        self.assertEqual(merge(top + ticket(0), top + ticket(1) + ticket(0), top + ticket(2) + ticket(0)),
                         top + ticket(2) + (ticket(1) + ticket(0)).rstrip() + "\n")

    def test_both_began_the_file_with_the_closed_ones(self):
        one, two = "# Closed\n\n" + ticket(1), "# Done\n\nx\n\n" + ticket(2)
        self.assertEqual(merge("", one, two), "# Done\n\nx\n\n" + ticket(2) + ticket(1).rstrip() + "\n")
        self.assertEqual(merge("", two, one), "# Done\n\nx\n\n" + ticket(1) + ticket(2).rstrip() + "\n")

    def test_moved_to_another_section_and_edited(self):
        self.assertEqual(merge(self.base, self.base, backlog(ticket(1) + ticket(3), ticket(2, "new") + ticket(4))),
                         backlog(ticket(1) + ticket(3), ticket(2, "new") + ticket(4)))

    def test_a_new_section_with_a_ticket(self):
        theirs = self.base.replace("## Low", "## Middle\n\n" + ticket(10) + "## Low")
        self.assertEqual(merge(self.base, self.base, theirs), theirs)

    def test_the_same_change_twice(self):
        one = backlog(ticket(2) + ticket(3), ticket(4))
        self.assertEqual(merge(self.base, one, one), one)

    def test_two_changes_of_one_ticket_are_for_a_person(self):
        for ours, theirs in ((ticket(1, "a"), ticket(1, "b")), ("", ticket(1, "b")), (ticket(1, "a"), "")):
            with self.assertRaises(Conflict):
                merge(self.base, *(backlog(t + ticket(2) + ticket(3), ticket(4)) for t in (ours, theirs)))
        with self.assertRaises(Conflict):  # two new tickets got the same number
            merge(self.base, self.base + ticket(10, "a"), self.base + ticket(10, "b"))


if __name__ == "__main__":
    unittest.main()
