"""The file of one ticket: `key: value` lines between two `---`, below them the text.

A program reads its fields from there alone, so an example in the text cannot be taken for one. It
is the plain part of what is called front matter: a value has one line. Anything longer is text, the
condition of being done too, under a heading that is the same in every language.
"""
import json
import re

FIELDS = ("id", "title", "status", "priority", "area", "branch", "closed")
RANKS = ("high", "medium", "low")
DONE = "Done when"
HEADING = re.compile(r"#{1,2}[ \t]")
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


def split(text, start=HEADING):
    """At every heading, but not at a line of a block of code that only looks like one."""
    out = [""]
    for row, code in rows(text):
        if not code and start.match(row):
            out.append("")
        out[-1] += row
    return out


class Bad(Exception):
    pass


def value_of(raw):
    raw = raw.strip()
    if len(raw) > 1 and raw[0] == raw[-1] == "'":
        return raw[1:-1].replace("''", "'")
    if raw.startswith('"'):
        try:
            return str(json.loads(raw))
        except ValueError:
            pass
    return raw


def written(value):
    """GitHub shows the fields as a table and reads them as YAML, which some values would break."""
    value = " ".join(str(value or "").split())
    if value and (not value[0].isalnum() or ": " in value or " #" in value or value.endswith(":")):
        return json.dumps(value, ensure_ascii=False)
    return value


def parse(text):
    """(fields, text below them)"""
    head, *rest = text.split("\n")
    if head.strip() != "---" or not any(row.strip() == "---" for row in rest):
        raise Bad("it does not begin with fields between two lines of ---")
    end = next(i for i, row in enumerate(rest) if row.strip() == "---")
    fields = {}
    for row in rest[:end]:
        found = re.match(r"([a-z][a-z0-9_-]*):(?:\s+(.*))?$", row.rstrip())
        if not row.strip():
            continue
        if not found:
            raise Bad(f"`{row.strip()[:60]}` is no `key: value`, a value has one line")
        if found.group(1) in fields:
            raise Bad(f"{found.group(1)} is there twice")
        fields[found.group(1)] = value_of(found.group(2) or "")
    return fields, "\n".join(rest[end + 1:])


def render(fields, body):
    names = [*FIELDS, *(k for k in fields if k not in FIELDS)]
    return "---\n" + "".join(f"{k}: {written(fields.get(k))}".rstrip() + "\n" for k in names) + \
        "---\n\n" + body.strip("\n") + "\n"


def check(fields, key):
    if fields.get("id") != key:
        raise Bad(f"its id is not {key}")
    if not fields.get("title"):
        raise Bad("it has no title")
    if fields.get("status") not in ("open", "closed"):
        raise Bad("its status is not open or closed")
    if bool(fields.get("closed")) != (fields["status"] == "closed"):
        raise Bad("`closed` says when and why, exactly when the status is closed")
    if fields["status"] == "open" and fields.get("priority") not in RANKS:
        raise Bad(f"its priority is not one of {', '.join(RANKS)}")


def done_when(body):
    """The text under that heading, None when it is not there."""
    for part in split(body):
        head, _, rest = part.partition("\n")
        if re.fullmatch(r"##[ \t]+" + DONE + r"[ \t]*", head, re.I):
            return rest.strip()
    return None
