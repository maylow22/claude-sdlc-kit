#!/usr/bin/env python3
"""Merges a backlog by tickets instead of by lines, as a git merge driver: %O %A %B.

Every ticket is taken out of BACKLOG.md and put on top of BACKLOG.done.md, so any two that ran side
by side touch the same lines and git sees a conflict where nobody disagrees. Here only two different
changes of the same ticket are one; then the file gets the usual conflict marks for a person.
Which ticket of one section stands above another is not merged, the order of ours stays.
"""
import re
import subprocess
import sys
from pathlib import Path

START = re.compile(r"#{2,3}[ \t]")
TICKET = re.compile(r"###[ \t]+([A-Za-z][A-Za-z0-9]*-\d+)\b")
LAST = re.compile(r"[ \t]*<!--\s*last-id:\s*([A-Za-z][A-Za-z0-9]*)-(\d+)\s*-->[ \t]*\n?")
FENCE = re.compile(r" {0,3}(?:(`{3,})[^`]*|(~{3,}).*)$")


def rows(text):
    """(line, is it inside a block of code). A fence nobody closes is taken for a plain line."""
    lines, fence = text.splitlines(keepends=True), None
    for i, row in enumerate(lines):
        if fence:
            yield row, True
            if re.match(fence, row):
                fence = None
            continue
        found = FENCE.match(row.rstrip("\r\n"))
        mark = found and (found.group(1) or found.group(2))
        if mark:
            fence = r" {0,3}" + mark[0] + "{%d,}\\s*$" % len(mark)
            if not any(re.match(fence, later) for later in lines[i + 1:]):
                fence = None
        yield row, bool(fence)


def split(text, start=START):
    """At every heading, but not at a line of a block of code that only looks like one."""
    out = [""]
    for row, code in rows(text):
        if not code and start.match(row):
            out.append("")
        out[-1] += row
    return out


def header(text):
    """The labels of a ticket: from under its heading to the first empty line. The same words
    further down are its text, an example for instance."""
    out = []
    for row, code in list(rows(text))[1:]:
        if code or (not row.strip() and out):
            break
        if row.strip():
            out.append(row)
    return "".join(out)


class Conflict(Exception):
    pass


def parse(text):
    """The parts in their order, {key: (section, text)}, and the last ID. The marker stands at the
    end of the file, inside whatever ticket happens to be the last."""
    marks, rest = [], []
    for row, code in rows(text):
        found = None if code else LAST.match(row)
        marks += [found.groups()] if found else []
        rest += [] if found else [row]
    parts, section = {}, "top"
    for part in split("".join(rest)):
        found = TICKET.match(part)
        key = found.group(1) if found else "top" if not part.startswith("## ") else \
            part.splitlines()[0].strip()
        if not found and part.startswith("### "):
            key = section + "/" + part.splitlines()[0].strip()
        if key in parts:
            raise Conflict(f"{key} is there twice")
        if part.startswith("## "):
            section = key
        parts[key] = (section, part)
    return parts, marks[-1] if marks else None


def same(one, other):
    return one is other or bool(one and other) and one[0] == other[0] and \
        one[1].strip() == other[1].strip()


def merge(base, ours, theirs):
    (old, _), (mine, here), (other, there) = map(parse, (base, ours, theirs))
    out = dict(mine)
    for key in [*other, *(k for k in old if k not in other)]:
        before, a, b = old.get(key), mine.get(key), other.get(key)
        if same(a, b) or same(before, b):
            continue
        if not (before and before[1].strip()) and a and b and not TICKET.match(b[1]):
            # Both began the file or the section, each with its own words above it. The same choice
            # from either side, or the next merge of the two would call it a conflict.
            out[key] = max(a, b, key=lambda part: (len(part[1]), part[1]))
            continue
        if not same(before, a):
            raise Conflict(f"{key} was changed on both sides")
        if b is None:
            if not key.startswith("## ") or all(s != key or k == key for k, (s, _) in out.items()):
                del out[key]
            continue
        if a is not None and a[0] == b[0]:
            out[key] = b
            continue
        out.pop(key, None)
        # Behind the nearest part above it that is here too; its section is always above it.
        above = list(other)[:list(other).index(key)]
        if not TICKET.match(b[1]) and key.startswith("## "):
            above = [k for k in above if k in out]
            at = above[-1] if above else None
            inside = [k for k, (s, _) in out.items() if s == (out[at][0] if at else None)]
            at = inside[-1] if inside else at
        else:
            above = [k for k in above if k in out and (out[k][0] == b[0])]
            if not above:
                raise Conflict(f"the section of {key} is gone")
            at = above[-1]
        keys = list(out)
        place = keys.index(at) + 1 if at else 0
        out = dict([*((k, out[k]) for k in keys[:place]), (key, b), *((k, out[k]) for k in keys[place:])])
    # An empty line between the parts, wherever each of them stood before.
    text = "".join(t.rstrip("\n") + "\n\n" if t.strip() else "" for _, t in out.values())
    last = max(filter(None, (here, there)), key=lambda m: int(m[1]), default=None)
    if here and there and here[0] != there[0]:
        raise Conflict("two kinds of IDs")
    return text + f"<!-- last-id: {last[0]}-{last[1]} -->\n" if last else text.rstrip("\n") + "\n"


def main(base, ours, theirs):
    texts = [Path(p).read_text(encoding="utf-8") for p in (base, ours, theirs)]
    try:
        merged = merge(*texts)
    except Conflict as why:
        print(f"backlog: {why}", file=sys.stderr)
        return min(subprocess.run(["git", "merge-file", ours, base, theirs]).returncode, 1)
    Path(ours).write_text(merged, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))
