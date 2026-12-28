#!/usr/bin/env python3
"""Turns BACKLOG.md with its BACKLOG.done.md into backlog/<ID>.md, one file per ticket, once.

The `backlog` skill describes both shapes. Run by `/feature:backlog-init` on a project that asks
for it: without --write it only says what it would do. It stops on anything it does not
understand and then writes nothing - a backlog half converted is worse than one not converted.
The text of a ticket is copied, never rewritten: every line of the old ticket has to turn up in
its new file, or the conversion is refused.

    python3 backlog_convert.py [--write] [repository root]
"""
from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

OLD, ARCHIVE, FOLDER = "BACKLOG.md", "BACKLOG.done.md", "backlog"
# the file is written in the language of the repo, so the headings and labels it uses are
# matched in the two languages this kit's projects are written in
PRIORITY = {"high": r"high|vysok[áa]", "medium": r"medium|st[řr]edn[íi]", "low": r"low|n[íi]zk[áa]"}
LABELS = {"area": "area", "oblast": "area", "branch": "branch", "větev": "branch",
          "closed": "closed", "uzavřeno": "closed", "done when": "done", "hotovo když": "done"}
HEADING = re.compile(r"#{2,3}[ \t]+([A-Za-z][A-Za-z0-9]*-\d+)[ \t]*(?:[\u2014\u2013:-][ \t]*)?(.*?)[ \t]*$")
FIELD = re.compile(r"\*\*([^*\n]+?):\*\*[ \t]*(.*)$")
# the marker is a line of its own; the same words quoted inside a ticket are the ticket's text
LAST_ID = re.compile(r"[ \t]*<!--\s*last-id:\s*([A-Za-z][A-Za-z0-9]*-\d+)\s*-->[ \t]*")
NOTHING = re.compile(r"_[^_\n]+_\.?")  # `_Nic._` under an empty section
FIELDS = ("id", "title", "status", "priority", "area", "branch", "closed")

README = """# Backlog

One file per ticket, `<ID>.md`: its fields stand between the `---` lines at the top, the text
below them. `/feature:backlog-list` shows the open tickets by priority; a closed ticket stays
where it is with `status: closed`.

<!-- last-id: {last} -->
"""


class ConvertError(Exception):
    pass


@dataclass
class Result:
    files: dict[str, str] = field(default_factory=dict)  # path relative to the root -> text
    leftovers: list[str] = field(default_factory=list)  # text that belongs to no ticket


def label(text: str) -> str:
    """`Hotovo, když` and `Hotovo když` are the same label - most real backlogs use the comma."""
    return " ".join(text.replace(",", " ").lower().split())


def quoted(value: str) -> str:
    """GitHub reads the fields as YAML: a value that YAML would read as something else goes in
    double quotes. The same rule the skill gives the model."""
    if value and (": " in value or " #" in value or value.endswith(":") or not value[0].isalnum()):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return value


def chunks(text: str, archive: bool = False):
    """(kind, heading, lines) - the file cut at `##` and `###` headings outside ``` fences. The
    archive has no sections, and some projects head its tickets with `##`."""
    kind, head, lines, fence = "intro", "", [], 0
    for n, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            fence = 0 if fence else n
        if not fence and line.startswith("## ") and not archive:
            yield kind, head, lines
            kind, head, lines = "section", line[3:].strip(), []
        elif not fence and (line.startswith("### ") or line.startswith("## ")):
            yield kind, head, lines
            kind, head, lines = "ticket", line, []
        else:
            lines.append(line)
    if fence:  # everything after it would land in one ticket as code
        raise ConvertError(f"the ``` on line {fence} is never closed - close it, or if it is prose, "
                           f"rewrap the line so that it does not start with ```")
    yield kind, head, lines


def rank_of(section: str) -> str | None:
    """The priority a section heading names - the whole heading, so that `Low-level notes` is
    not a low priority."""
    for rank, words in PRIORITY.items():
        if re.fullmatch(rf"(?:priorit[ay]:?\s+)?(?:{words})(?:\s+priorit[ay])?", section.strip(), re.I):
            return rank
    return None


def priority_of(section: str) -> str:
    if rank := rank_of(section):
        return rank
    raise ConvertError(f'no priority in the section heading "## {section}" - rename it to one that '
                       f"says high, medium or low and run again")


def ticket(head: str, lines: list[str], priority: str, closed: bool) -> tuple[str, str]:
    """(id, the new file) of one old ticket."""
    m = HEADING.match(head)
    if not m or not m.group(2):
        raise ConvertError(f'a ticket heading this cannot read: "{head}" - it has to be "### <ID> — <title>"')
    tid, title = m.group(1), m.group(2)
    fields = {"id": tid, "title": title, "status": "closed" if closed else "open",
              "priority": "" if closed else priority, "area": "", "branch": "", "closed": ""}
    body, done, fence, into_done = [], [], False, False
    for line in lines:
        if line.lstrip().startswith("```"):
            fence = not fence
        f = None if fence else FIELD.match(line)
        name = f and LABELS.get(label(f.group(1)))
        if into_done:  # `Done when` runs on until the paragraph ends
            if line.strip() and not f and not fence:
                done.append(line)
                continue
            into_done = False
            body.append(None)  # where the Done when section goes
        if name == "done" and not done:
            done, into_done = [f.group(2)], True
        elif name in ("area", "branch", "closed") and not fields[name]:
            fields[name] = f.group(2).strip().strip("`") if name == "branch" else f.group(2).strip()
        else:
            body.append(line)
    if into_done:
        body.append(None)
    out, after_done = [], False
    for line in body:
        if line is None:
            while out and not out[-1].strip():
                out.pop()
            out += ["", "## Done when", "", *done]
            after_done = True
            continue
        if after_done and line.strip():  # a field right under the paragraph would join it
            out.append("")
        after_done = False
        out.append(line)
    text = "\n".join(out).strip("\n")
    head_lines = ["---", *(f"{k}: {quoted(fields[k])}".rstrip() for k in FIELDS), "---"]
    new = "\n".join(head_lines) + "\n\n" + (text + "\n" if text else "")
    converted = {ln for ln in lines if (f := FIELD.match(ln)) and label(f.group(1)) in LABELS}
    kept = set(new.splitlines())
    missing = [ln for ln in lines if ln.strip() and ln not in converted and ln not in kept]
    if missing:  # the guarantee: nothing of the old ticket is lost on the way
        raise ConvertError(f"{tid}: these lines would be lost: {missing[:3]}")
    return tid, new


def convert(root: Path) -> Result:
    root = Path(root)
    if (root / FOLDER).exists():
        raise ConvertError(f"{FOLDER}/ already exists in {root} - nothing to convert into")
    old = root / OLD
    if not old.is_file():
        raise ConvertError(f"no {OLD} in {root}")
    res, seen = Result(), set()

    def add(tid, text):
        if tid in seen:
            raise ConvertError(f"{tid} is in the backlog twice - one of them needs another number")
        seen.add(tid)
        res.files[f"{FOLDER}/{tid}.md"] = text

    text = old.read_text(encoding="utf-8")
    section, tickets_seen = None, False
    for kind, head, lines in chunks(text):
        rest = "\n".join(ln for ln in lines if not LAST_ID.fullmatch(ln)).strip()
        if kind == "intro":
            rest = "\n".join(ln for ln in rest.splitlines() if not ln.startswith("# ")).strip()
        if kind == "ticket":
            if section is None:
                raise ConvertError(f'"{head}" stands above every priority section')
            add(*ticket(head, [ln for ln in lines if not LAST_ID.fullmatch(ln)], priority_of(section), False))
            tickets_seen = True
            continue
        if kind == "section":
            # once the tickets have begun, a heading that names no priority either cuts a ticket
            # in two or opens a section nothing knows the priority of
            if tickets_seen and not rank_of(head):
                raise ConvertError(f'"## {head}" stands among the tickets but is no priority section - '
                                   f"make it a ### heading inside its ticket, or move it above the tickets")
            section = head
        if rest and not NOTHING.fullmatch(rest):
            res.leftovers.append((f"## {head}\n\n" if kind == "section" else "") + rest)
    archive = root / ARCHIVE
    if archive.is_file():
        for kind, head, lines in chunks(archive.read_text(encoding="utf-8"), archive=True):
            if kind == "ticket":
                add(*ticket(head, lines, "", True))
    last = next((m for m in map(LAST_ID.fullmatch, reversed(text.splitlines())) if m), None)
    prefix = (last.group(1) if last else next(iter(sorted(seen)), "BL-0")).split("-")[0]
    numbers = [int(t.split("-")[1]) for t in seen] + ([int(last.group(1).split("-")[1])] if last else [])
    res.files[f"{FOLDER}/README.md"] = README.format(last=f"{prefix}-{max(numbers, default=0)}")
    return res


def write(root: Path, res: Result) -> None:
    root = Path(root)
    (root / FOLDER).mkdir()
    for rel, text in res.files.items():
        (root / rel).write_text(text, encoding="utf-8")
    for name in (OLD, ARCHIVE):
        (root / name).unlink(missing_ok=True)


def stranded(root: Path, ids: set[str]) -> list[str]:
    """Branches whose old backlog has a ticket the converted one does not: they will meet a
    delete/modify conflict over BACKLOG.md, and their tickets have to be carried over by hand."""
    try:
        refs = subprocess.run(["git", "-C", str(root), "for-each-ref", "--format=%(refname:short)",
                               "refs/heads", "refs/remotes"], capture_output=True, text=True,
                              check=True).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        return []
    out = []
    for ref in refs:
        found = set()
        for name in (OLD, ARCHIVE):
            r = subprocess.run(["git", "-C", str(root), "show", f"{ref}:{name}"],
                               capture_output=True, text=True)
            found |= {m.group(1) for m in map(HEADING.match, r.stdout.splitlines()) if m}
        if found - ids:
            out.append(f"{ref}: {', '.join(sorted(found - ids))}")
    return out


def main(argv: list[str]) -> int:
    args = [a for a in argv if a != "--write"]
    root = Path(args[0] if args else ".")
    try:
        res = convert(root)
    except (ConvertError, OSError) as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 1
    tickets = sorted(p for p in res.files if not p.endswith("README.md"))
    print(f"{len(tickets)} tickets -> {FOLDER}/ ({', '.join(Path(p).stem for p in tickets)})")
    for part in res.leftovers:
        print(f"\nLEFTOVER, not part of any ticket:\n{part}")
    ids = {Path(p).stem for p in tickets}
    for line in stranded(root, ids):
        print(f"\nBRANCH WITH TICKETS NOT HERE: {line}")
    if "--write" not in argv:
        print("\nDry run - nothing written. Run again with --write.")
        return 0
    write(root, res)
    print(f"\nWritten {FOLDER}/, removed {OLD} and {ARCHIVE}. Nothing committed.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
