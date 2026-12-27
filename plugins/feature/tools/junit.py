"""Results of tests as the runner wrote them (JUnit XML), and why a test failed.

pytest, Vitest, Playwright and node:test can all write the file; unittest cannot, `unittest_junit.py`
does it for it. A command asks for the file with `{report}` in it.
"""
import re
import shlex
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import NamedTuple

UNITTEST = Path(__file__).resolve().parent / "unittest_junit.py"
# What a failed expectation looks like. Anything else is a test that did not get to its expectation.
ASSERTION = re.compile(r"(?:[\w.]*\.)?Assertion(?:Failed)?Error|assert\b|Failed: DID NOT|"
                       r"(?:Error: )?expect\(")
CAUSE = re.compile(r"^\s*cause: (.*)$", re.M)  # node:test wraps the real error


class Case(NamedTuple):
    name: str
    place: str     # the class, the module or the file, as the runner calls it
    state: str     # passed | failed | skipped
    asserted: bool  # it failed on an expectation, not on the way to it
    message: str


def fill(command, report):
    return (command.replace("{report}", shlex.quote(str(report)))
            .replace("{unittest}", shlex.quote(str(UNITTEST))))


def read(report):
    """The test cases, or None when the runner left nothing that can be read."""
    try:
        root = ET.parse(report).getroot()
    except (OSError, ET.ParseError):
        return None
    return [case(node) for node in root.iter("testcase")]


def case(node):
    problem = next((n for n in node if n.tag in ("failure", "error")), None)
    place = " ".join(filter(None, (node.get("file"), node.get("classname"))))
    name = node.get("name") or ""
    if problem is None:
        skipped = node.find("skipped") is not None
        return Case(name, place, "skipped" if skipped else "passed", False, "")
    text = problem.text or ""
    heads = [problem.get("type") or "", problem.get("message") or "", *CAUSE.findall(text)[:1]]
    # The text quotes the source of the test, so an `assert` in it says nothing; Playwright has the
    # error only there.
    asserted = any(ASSERTION.match(head.strip()) for head in heads) or bool(
        re.search(r"^\s*Error: expect\(", text, re.M))
    cause = CAUSE.search(text)
    # pytest says only "collection failure" and keeps the reason on the last line marked with E.
    marked = re.findall(r"^E\s+(.*)$", text, re.M) if heads[1] == "collection failure" else []
    message = (cause and cause.group(1)) or "".join(marked[-1:]) or heads[1] or text.strip()
    return Case(name, place, "failed", asserted, " ".join(message.split())[:300])


def named(cases, link):
    """(the cases a link means, True when only its whole file failed to load)

    A link is `path/to/file::name of the test`. Runners add the group before the name and the
    parameters after it, and call the file by its path or as a module.
    """
    file, sep, name = link.partition("::")
    name = name.rpartition("::")[2].strip() if sep else ""
    ours = [c for c in cases if name and same(c.name, name)]
    if len({c.place for c in ours}) > 1:  # the same name in two files
        ours = [c for c in ours if at(c.place, file)] or ours
    if ours:
        return ours, False
    return [c for c in cases if c.state == "failed" and at(c.name, file)], True


def unmatched(cases, scenarios):
    """What to tell when a link of a scenario found no test: how to write it, and what there is."""
    lost = [link for s in scenarios for link in s.get("tests", []) if not named(cases, link)[0]]
    if not lost:
        return []
    wanted = [link.rpartition("::")[2].strip() for link in lost]
    near = sorted(cases, key=lambda c: not any(name and name in c.name for name in wanted))
    return ["a link in `tests` is <file>::<the whole name of the test>; the runner reported:",
            *(f"  {c.name}" for c in near[:20]),
            *([f"  and {len(near) - 20} more"] if len(near) > 20 else [])]


def same(shown, name):
    plain = re.sub(r"\[.*\]$", "", shown)
    return any(s == name or re.search(r"(?:>|›|\s)\s*" + re.escape(name) + "$", s)
               for s in (shown, plain))


def at(shown, file):
    stem = re.sub(r"\.\w+$", "", file)
    ways = {file, stem.replace("/", "."), stem.rpartition("/")[2], file.rpartition("/")[2]}
    return any(re.search(r"(?:^|[\s/.])" + re.escape(way) + r"(?:$|[\s.:])", shown) for way in ways)
