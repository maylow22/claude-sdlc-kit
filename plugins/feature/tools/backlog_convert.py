"""Turns a BACKLOG.md with its BACKLOG.done.md into one file per ticket, once.

Nothing else reads the old shape: open tickets as `### BL-7 — title` under a heading per priority,
closed ones in the other file. When no project has it any more, this file can go.
"""
import re

import backlog
import content
import state as runs
import ticket
from state import Refused, line, squash

RANKS, FOLDER = ticket.RANKS, content.FOLDER
OLD, ARCHIVE = content.OLD
WORDS = {"high": r"high|vysok\w*", "medium": r"medium|st[řr]edn\w*", "low": r"low|n[íi]zk\w*"}
CUT = re.compile(r"#{2,3}[ \t]|[ \t]*<!--\s*last-id:")
TICKET = re.compile(r"###[ \t]+([A-Za-z][A-Za-z0-9]*-\d+)\b[ \t]*(?:[:\u2013\u2014-][ \t]+)?(.*)")
LAST = re.compile(r"[ \t]*<!--\s*last-id:\s*([A-Za-z][A-Za-z0-9]*)-(\d+)\s*-->[ \t]*\n?")
LABEL = re.compile(r"\*\*([^*\n]+?):\*\*[ \t]*(.*)")
NAMES = {"area": "area", "oblast": "area", "branch": "branch", "větev": "branch", "closed": "closed",
         "uzavřeno": "closed", "done when": "done", "hotovo když": "done"}


def pieces(path):
    """The file in pieces that make it up again when joined: tickets, sections, the marker."""
    return ticket.split(backlog.text_of(path) or "", CUT)


def ranked(section):
    """The priority behind a heading, which is written in the language of the project."""
    name = section.removeprefix("## ").strip()
    return next((rank for rank, words in WORDS.items() if re.search(rf"\b(?:{words})\b", name, re.I)), name)


def taken_apart(text):
    """(fields, text) of an old ticket. The labels become fields, `Done when` a heading; what stood
    behind it, how the thing was solved for instance, goes under a heading of its own."""
    fields, before, done, after = {}, [], [], []
    into, field = before, None
    for row, code in list(ticket.rows(text))[1:]:
        row = row.rstrip("\n")
        found = None if code else LABEL.match(row)
        name = found and NAMES.get(found.group(1).strip().lower())
        if name == "done" and not done:
            into, field = done, None
            row = found.group(2)
        elif name in ("area", "branch", "closed") and name not in fields:
            field = name
            fields[name] = found.group(2)
            continue
        elif found and into is done:
            into, field = after, None
            after += [f"## {found.group(1).strip()}", ""]
            row = found.group(2)
        elif found or code or not row.strip():
            field = None
        elif field == "area":  # it went on on the next line
            fields[field] += " " + row.strip()
            continue
        into.append(row)
    fields = {k: v.strip().strip("`") if k == "branch" else v.strip() for k, v in fields.items()}
    parts = ["\n".join(before), f"## {ticket.DONE}\n\n" + "\n".join(done).strip() if done else "", "\n".join(after)]
    return fields, "\n\n".join(p.strip("\n") for p in parts if p.strip())


def leftover(path):
    """What of the old file belongs to no ticket: its introduction, and words under a section."""
    out = []
    for i, part in enumerate(pieces(path)):
        if TICKET.match(part):
            continue
        part = LAST.sub("", part, count=1) if LAST.match(part) else part
        head, _, rest = part.partition("\n")
        if i == 0:
            out.append((rest if head.startswith("# ") else part).strip())
        elif not part.startswith("## ") or not re.fullmatch(r"\s*(_\w+\.?_)?\s*", rest):  # `_Nothing._`
            out.append(part.strip())
    return "\n\n".join(filter(None, out))


def others(root, names):
    """Branches with a backlog of their own that is not in this one yet: after the conversion each
    of them ends in a conflict over a file that is gone."""
    out = []
    for ref in (runs.git("for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes", cwd=root) or "").split():
        base = runs.git("merge-base", "HEAD", ref, cwd=root)
        if base and runs.git("diff", "--name-only", base, ref, "--", *names, cwd=root):
            out.append(ref.removeprefix("refs/heads/").removeprefix("refs/remotes/"))
    return out


def convert(root, sure, sections, file):
    olds = [n for n in (file or OLD, ARCHIVE) if (root / n).is_file()]
    if not olds:
        raise Refused(f"there is no {file or OLD} to convert"
                      + (", tickets are files already" if backlog.active(root) else ""))
    if not backlog.active(root) and (root / FOLDER).exists():
        raise Refused(f"{FOLDER}/ is there already and belongs to something else")
    if runs.git("status", "--porcelain", "--", *olds, FOLDER, cwd=root) != "" or \
            runs.git("ls-files", "--error-unmatch", "--", *olds, cwd=root) is None:
        raise Refused("the backlog has changes that are not committed, or git ignores it; commit it, the old shape is "
                      "then one `git checkout` away")
    tickets, prefix = [], None  # (file name, section, ID, title, text)
    for name in olds:
        section = ""
        for part in pieces(root / name):
            found, mark = TICKET.match(part), LAST.match(part)
            if part.startswith("## "):
                section = ranked(part.partition("\n")[0])
            elif found:
                tickets.append((name, section, found.group(1), found.group(2).strip(), part))
            elif mark:
                prefix = mark.group(1)
    if not tickets:
        raise Refused("no ticket of the shape `### BL-1 — title` is there, this has to be done by hand")
    prefix = prefix or tickets[0][2].rpartition("-")[0]
    examples = []
    for name in olds:
        for row, code in ticket.rows(backlog.text_of(root / name)):
            if re.match(r"#{1,6}[ \t]*\W*" + re.escape(prefix) + r"-\d", row):
                if code:
                    examples.append(row.strip())
                elif not TICKET.match(row):
                    raise Refused(f"{name}: `{row.strip()}` looks like a ticket and has another shape than "
                                  "`### BL-1 — title`; correct it first")
    given = {}
    for one in sections or ():
        name, _, rank = one.rpartition("=")
        if rank not in RANKS:
            raise Refused(f"--section is \"<name>=<{'|'.join(RANKS)}>\"")
        given[name.strip()] = rank
    unknown = {s or "(none)" for n, s, *_ in tickets if n != ARCHIVE} - {*RANKS, *given}
    if unknown:
        raise Refused("which priority is it? Say it for each: " + " ".join(
            f"--section \"{u}=medium\"" for u in sorted(unknown)))
    files, by, vague = {}, {}, []
    for name, section, key, title, text in tickets:
        path = root / FOLDER / f"{key}.md"
        if path in files:
            raise Refused(f"{key} is both open and closed, or there twice; settle that first")
        fields, body = taken_apart(text)
        shut = name == ARCHIVE
        if fields.get("closed") and not shut:
            raise Refused(f"{key} is among the open ones and has a `Closed` line; settle that first")
        fields |= {"id": key, "title": title or key, "status": "closed" if shut else "open",
                   "priority": "" if shut else given.get(section or "(none)", section)}
        if shut and not fields.get("closed"):
            fields["closed"] = "before the backlog was split into files"
        files[path] = ticket.render(fields, body)
        by.setdefault("closed" if shut else fields["priority"], []).append(key)
        if not shut and not ticket.done_when(body):
            vague.append(key)
        # Nothing may get lost, so what will be read back is looked at and not believed.
        again, below = ticket.parse(files[path])
        ticket.check(again, key)
        now = squash(" ".join(again.values()) + " " + below)
        for row in text.splitlines()[1:]:
            found = LABEL.match(row)
            for words in (found.groups() if found and found.group(1).lower() not in NAMES else
                          (found.group(2).strip("` ") if found else row,)):
                if squash(words) not in now:
                    raise Refused(f"{key}: `{row.strip()[:80]}` would get lost")
    clash = [p.stem for p, text in files.items() if p.exists() and backlog.text_of(p) != text]
    if clash:
        raise Refused(f"{', '.join(clash)}: the file in {FOLDER}/ says something else than the old backlog")
    about = "\n\n".join(filter(None, (leftover(root / n) for n in olds)))
    for name in (*RANKS, "closed"):
        if name in by:
            print(f"{name}: {', '.join(by[name])}")
    if vague:
        print(f"Open without a condition `Done when`, write it afterwards: {', '.join(vague)}")
    if examples:
        print("In a block of code, so not a ticket: " + line(" · ".join(examples)))
    if about:
        print(f"Belongs to no ticket, goes to {FOLDER}/README.md:\n  " + "\n  ".join(map(line, about.splitlines())))
    waiting = others(root, olds)
    if waiting:
        print("These branches changed the old backlog and are not merged here. Each will conflict in it, merge them "
              f"first when you can: {line(', '.join(waiting[:20]))}" + (" …" if len(waiting) > 20 else ""))
    if not sure:
        print(f"\nNothing has changed. With --yes these {len(files)} tickets become files in {FOLDER}/ and "
              f"{' and '.join(olds)} go away. The order of tickets of one priority is not kept, they stand by number.")
        return 1
    (root / FOLDER).mkdir(exist_ok=True)
    guide = root / FOLDER / "README.md"
    if not backlog.active(root):
        backlog.write(guide, backlog.readme(prefix, about))
    elif about and about not in backlog.text_of(guide):
        backlog.write(guide, backlog.text_of(guide).rstrip("\n") + f"\n\n{about}\n")
    for path, text in files.items():
        backlog.write(path, text)
    for name in olds:
        (root / name).unlink()
    print(f"{len(files)} tickets are in {FOLDER}/. Not committed. Look for {olds[0]} in CLAUDE.md and in the docs.")
    return 0
