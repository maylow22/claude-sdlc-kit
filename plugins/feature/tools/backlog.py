#!/usr/bin/env python3
"""The backlog of a project, in either of its two shapes.

files   backlog/BL-7.md, one ticket each. Its priority and whether it is closed are lines in it.
file    BACKLOG.md with the open tickets under a heading per priority, BACKLOG.done.md with the
        closed ones. Any two tickets that ran side by side touch the same lines of both, so their
        branches do not merge. It stays supported, nothing is converted without being asked for.

The commands and the agents go through here, so that none of them has to know which one it is.
"""
import argparse
import contextlib
import datetime
import fcntl
import os
import re
import signal
import sys
from pathlib import Path

import backlog_merge
import content
import state as runs
from state import Refused, line

FOLDER = content.FOLDER
MARK = re.compile(r"<!--\s*sdlc-backlog:\s*([A-Za-z][A-Za-z0-9]*)\s*-->")
KEY = re.compile(r"[A-Za-z][A-Za-z0-9]*-\d{1,6}")
TITLE = re.compile(r"\A#{1,3}[ \t]+([A-Za-z][A-Za-z0-9]*-\d+)\b[ \t]*(?:[:\u2013\u2014-][ \t]+)?(.*)")
# The only labels a program reads, so they are the same in every language.
PRIORITY, CLOSED, BRANCH = (re.compile(r"^\*\*" + name + r":\*\*[ \t]*(.*?)[ \t]*$", re.M)
                            for name in ("Priority", "Closed", "Branch"))
RANKS = ("high", "medium", "low")
WORDS = {"high": r"high|vysok\w*", "medium": r"medium|st[řr]edn\w*", "low": r"low|n[íi]zk\w*"}
CUT = re.compile(r"#{2,3}[ \t]|[ \t]*<!--\s*last-id:")
ARCHIVE = "BACKLOG.done.md"


class Ticket:
    def __init__(self, text, path, priority=None, closed=None, at=None):
        found = TITLE.match(text)
        self.id, self.title = found.group(1), found.group(2).strip()
        self.text, self.path, self.at = text.rstrip() + "\n", path, at
        labels = backlog_merge.header(self.text)
        own = PRIORITY.search(labels)
        self.priority = (own.group(1).lower() if own else "") if priority is None else priority
        self.note = (CLOSED.search(labels) or [None, None])[1]
        self.closed = self.note is not None if closed is None else closed
        self.branch = (BRANCH.search(labels) or [None, ""])[1].strip("` ")

    @property
    def rank(self):
        order = RANKS.index(self.priority) if self.priority in RANKS else len(RANKS)
        return order, self.priority, int(self.id.rpartition("-")[2])

    def labelled(self, label, value):
        """The text with this line under the heading, in place of the one that was there."""
        head, _, rest = self.text.partition("\n")
        labels = backlog_merge.header(self.text)
        at = rest.index(labels) + len(labels)
        top = re.sub(label.pattern + r"\n?", "", rest[:at], flags=re.M)
        name = re.search(r"\w+", label.pattern).group()
        return f"{head}\n" + (f"**{name}:** {value}\n" if value else "") + top + rest[at:]


def write(path, text):
    """Whole or not at all: a killed command must not leave half a backlog. Ends of lines stay as they were."""
    with contextlib.suppress(OSError):
        if b"\r\n" in path.read_bytes():
            text = text.replace("\n", "\r\n")
    aside = path.with_name(f".{path.name}.{os.getpid()}")
    aside.write_bytes(text.encode("utf-8"))
    os.replace(aside, path)


def text_of(path):
    try:
        return path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as why:
        raise Refused(f"{path.name} cannot be read: {why}") from None


def ranked(section):
    """The priority behind a heading, which is written in the language of the project."""
    name = section.removeprefix("## ").strip()
    return next((rank for rank, words in WORDS.items() if re.search(rf"\b(?:{words})\b", name, re.I)), name)


class Files:
    kind = "files"

    def __init__(self, root):
        self.root, self.folder = root, root / FOLDER
        self.prefix = MARK.search(text_of(self.folder / "README.md")).group(1)

    def tickets(self):
        out = []
        for path in sorted(self.folder.glob("*.md")):
            if KEY.fullmatch(path.stem):
                try:
                    text = text_of(path)
                    found = TITLE.match(text)
                    if not found or found.group(1) != path.stem:
                        raise Refused(f"it does not begin with `# {path.stem} — <title>`")
                    out.append(Ticket(text, path))
                except Refused as why:  # one bad file does not take the others along
                    print(f"{FOLDER}/{line(path.name)} left out: {line(why)}", file=sys.stderr)
        return out

    def add(self, key, title, priority, body):
        if priority not in RANKS:
            raise Refused(f"a priority is one of {', '.join(RANKS)}")
        path = self.folder / f"{key}.md"
        with open(path, "x", encoding="utf-8") as file:
            file.write(f"# {key} — {title}\n**Priority:** {priority}\n{body}\n")
        return path

    def rewrite(self, ticket, text):
        write(ticket.path, text)

    def close(self, ticket, note):
        write(ticket.path, ticket.labelled(CLOSED, note))
        return [ticket.path]


class File:
    kind = "file"

    def __init__(self, root, name):
        self.root, self.path, self.archive = root, root / name, root / ARCHIVE
        parts = self.parts(self.path)
        keys = [m.group(1) for m in map(backlog_merge.LAST.match, parts) if m] or \
            [m.group(1).rpartition("-")[0] for m in map(backlog_merge.TICKET.match, parts) if m]
        self.prefix = keys[-1] if keys else "BL"

    @staticmethod
    def parts(path):
        """The file in pieces that make it up again when joined: tickets, sections, the marker."""
        return backlog_merge.split(text_of(path) or "", CUT)

    def tickets(self):
        out = []
        for path in (self.path, self.archive):
            section = ""
            for at, part in enumerate(self.parts(path)):
                if part.startswith("## "):
                    section = ranked(part.partition("\n")[0])
                elif backlog_merge.TICKET.match(part):
                    shut = path == self.archive
                    out.append(Ticket(part, path, "" if shut else section, shut, at))
        return out

    def add(self, key, title, priority, body):
        parts, homes = self.parts(self.path), []
        for at, part in enumerate(parts):
            if part.startswith("## ") and priority in (ranked(name := part.partition("\n")[0]), name[3:].strip()):
                homes.append(at)
        if not homes:
            names = [p.partition("\n")[0][3:].strip() for p in parts if p.startswith("## ")]
            raise Refused(f"{self.path.name} has no section {priority}, it has: {', '.join(names) or 'none'}")
        at = homes[0]
        while at + 1 < len(parts) and backlog_merge.TICKET.match(parts[at + 1]):
            at += 1
        parts[at] = parts[at].rstrip("\n") + "\n\n"
        parts.insert(at + 1, f"### {key} — {title}\n{body}\n\n")
        marks = [i for i, p in enumerate(parts) if backlog_merge.LAST.match(p)]
        for i in marks:
            parts[i] = backlog_merge.LAST.sub(f"<!-- last-id: {key} -->\n", parts[i], count=1)
        text = "".join(parts)
        write(self.path, text if marks else text.rstrip("\n") + f"\n\n<!-- last-id: {key} -->\n")
        return self.path

    def rewrite(self, ticket, text):
        parts = self.parts(ticket.path)
        parts[ticket.at] = text.rstrip("\n") + "\n\n"
        write(ticket.path, "".join(parts).rstrip("\n") + "\n")

    def close(self, ticket, note):
        done, parts = self.parts(self.archive), self.parts(self.path)
        if not "".join(done).strip():
            done = [f"# Backlog — closed\n\nTickets that have left {self.path.name}. Newest first. Nothing here is "
                    "work waiting to be done.\n"]
        at = next((i for i, p in enumerate(done) if backlog_merge.TICKET.match(p)), len(done))
        done[at - 1] = done[at - 1].rstrip("\n") + "\n\n" if at else ""
        done.insert(at, ticket.labelled(CLOSED, note) + "\n")
        del parts[ticket.at]
        # The archive first: killed in between, the ticket is there twice, not nowhere.
        write(self.archive, "".join(done).rstrip("\n") + "\n")
        write(self.path, "".join(parts).rstrip("\n") + "\n")
        return [self.archive, self.path]


def active(root):
    """Whether tickets are files here. The folder alone does not say it, a product may have one too."""
    with contextlib.suppress(OSError, UnicodeDecodeError):
        return bool(MARK.search((root / FOLDER / "README.md").read_text(encoding="utf-8")))
    return False


def load(root):
    if active(root):
        return Files(root)
    odd = []
    for name in content.BACKLOGS:
        if name != ARCHIVE and (root / name).is_file():
            if any(backlog_merge.TICKET.match(p) or backlog_merge.LAST.match(p) for p in File.parts(root / name)):
                return File(root, name)
            odd.append(name)
    if odd:
        raise Refused(f"the project keeps its work in {', '.join(odd)}, in a shape of its own; read it yourself")
    raise Refused("the project has no backlog; `/feature:backlog-init` sets one up")


def find(log, key):
    found = [t for t in log.tickets() if t.id.lower() == key.lower()]
    if not found:
        raise Refused(f"{line(key)} is not in the backlog")
    if len(found) > 1:
        raise Refused(f"{found[0].id} is there twice, open and closed; look which one holds")
    return found[0]


# --- the number of a new ticket -----------------------------------------------------------------

def counter(root):
    """Outside git, in the Claude Code project folder of the main checkout: all worktrees share it."""
    main = runs.place(root)[0]
    return runs.config_dir() / "projects" / re.sub(r"[^A-Za-z0-9]", "-", main) / "backlog-max-id"


def highest(log):
    """Every number of any branch and worktree, mentions included. What the counter missed was
    filed by hand, by an older version or on another machine."""
    names = [FOLDER, "BACKLOG.md", ARCHIVE] + ([log.path.name] if log.kind == "file" else [])
    pattern = re.escape(log.prefix) + r"-([0-9]{1,6})(?![0-9])"
    seen = []
    refs = (runs.git("for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes", cwd=log.root)
            or "").split()
    if refs:
        out = runs.git("grep", "-hoE", re.escape(log.prefix) + "-[0-9]+", *refs, "--", *names, cwd=log.root)
        seen += re.findall(pattern, out or "")
    trees = (runs.git("worktree", "list", "--porcelain", cwd=log.root) or "").splitlines()
    for tree in {str(log.root), *(t[9:] for t in trees if t.startswith("worktree "))}:
        for path in [Path(tree, n) for n in names[1:]] + list(Path(tree, FOLDER).glob("*.md")):
            with contextlib.suppress(OSError):
                seen += re.findall(pattern, path.name + "\n" + path.read_text(encoding="utf-8", errors="replace"))
    return max(map(int, seen), default=0)


@contextlib.contextmanager
def alone(root):
    """Nobody else writes the backlog of this repository in the meantime. Yields the counter, None when it
    cannot be written: a sandbox is no reason to lose a ticket."""
    try:
        file = counter(root)
        file.parent.mkdir(parents=True, exist_ok=True)
        shared = open(file, "a+", encoding="utf-8")
    except OSError as why:
        print(f"SHARED COUNTER NOT WRITTEN: {why}. Tell the user, another branch may take the same number",
              file=sys.stderr)
        yield None
        return
    with shared:
        fcntl.flock(shared, fcntl.LOCK_EX)
        yield shared


def number(log, shared):
    """Taken before the ticket is written: a gap is harmless, the same number twice is not."""
    n = highest(log)
    if shared:
        shared.seek(0)
        n = max(n, int(re.sub(r"\D", "", shared.readline()) or 0))
        shared.truncate(0)
        shared.write(f"{n + 1}\n")
        shared.flush()
    return f"{log.prefix}-{n + 1}"


# --- one file into many ---------------------------------------------------------------------------

def leftover(path):
    """What of the old file belongs to no ticket: its introduction, and words under a section."""
    out = []
    for i, part in enumerate(File.parts(path)):
        if backlog_merge.TICKET.match(part):
            continue
        part = backlog_merge.LAST.sub("", part, count=1) if backlog_merge.LAST.match(part) else part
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


def convert(root, sure, sections):
    olds = [n for n in ("BACKLOG.md", ARCHIVE) if (root / n).is_file()]
    if not olds:
        raise Refused("there is no BACKLOG.md to convert" + (", tickets are files already" if active(root) else ""))
    if not active(root) and (root / FOLDER).exists():
        raise Refused(f"{FOLDER}/ is there already and belongs to something else")
    if runs.git("status", "--porcelain", "--", *olds, FOLDER, cwd=root) != "" or \
            runs.git("ls-files", "--error-unmatch", "--", *olds, cwd=root) is None:
        raise Refused("the backlog has changes that are not committed, or git ignores it; commit it, the old shape is "
                      "then one `git checkout` away")
    old = File(root, "BACKLOG.md")
    tickets, files, seen, examples = old.tickets(), {}, {}, []
    if not tickets:
        raise Refused("no ticket of the shape `### BL-1 — title` is there, this has to be done by hand")
    for name in olds:
        for row, code in backlog_merge.rows(text_of(root / name)):
            if re.match(r"#{1,6}[ \t]*\W*" + re.escape(old.prefix) + r"-\d", row):
                if code:
                    examples.append(row.strip())
                elif not backlog_merge.TICKET.match(row):
                    raise Refused(f"{name}: `{row.strip()}` looks like a ticket and has another shape than "
                                  "`### BL-1 — title`; correct it first")
    given = {}
    for one in sections or ():
        name, _, rank = one.rpartition("=")
        if rank not in RANKS:
            raise Refused(f"--section is \"<name>=<{'|'.join(RANKS)}>\"")
        given[name.strip()] = rank
    unknown = {t.priority for t in tickets if not t.closed} - {*RANKS, *given}
    if unknown:
        raise Refused("which priority is it? Say it for each: " + " ".join(
            f"--section \"{u}=medium\"" for u in sorted(unknown)))
    for t in tickets:
        if t.id in seen:
            raise Refused(f"{t.id} is both open and closed, or there twice; settle that first")
        seen[t.id] = t
        rest = t.text.partition("\n")[2]
        lines = [f"# {t.id} — {t.title}"]
        if t.closed and t.note is None:  # below a remark somebody wrote on top, or not said at all
            below = [r for r, code in backlog_merge.rows(rest) if not code and CLOSED.match(r)]
            rest = rest.replace(below[0], "", 1) if below else rest
            lines.append(below[0].rstrip() if below else "**Closed:** before the backlog was split into files")
        if not t.closed:
            if t.note is not None:
                raise Refused(f"{t.id} is among the open ones and has a `Closed` line; settle that first")
            t.priority = given.get(t.priority, t.priority)
            lines.append(f"**Priority:** {t.priority}")
        files[root / FOLDER / f"{t.id}.md"] = "\n".join(lines) + "\n" + rest
    clash = [p.stem for p, text in files.items() if p.exists() and text_of(p) != text]
    if clash:
        raise Refused(f"{', '.join(clash)}: the file in {FOLDER}/ says something else than the old backlog")
    about = "\n\n".join(filter(None, (leftover(root / n) for n in olds)))
    # Nothing may get lost, so it is looked at and not believed. By lines, unlike everything above.
    now = {row.strip() for text in (*files.values(), about) for row in text.splitlines()}
    for name in olds:
        for row in text_of(root / name).splitlines():
            if row.strip() and row.strip() not in now and not re.match(r"#{1,3}\s|_\w+\.?_\s*$|\s*<!--\s*last-id:", row):
                raise Refused(f"{name}: `{row.strip()[:80]}` would get lost")
    by = {}
    for t in tickets:
        by.setdefault("closed" if t.closed else t.priority, []).append(t.id)
    for name in (*RANKS, "closed"):
        if name in by:
            print(f"{name}: {', '.join(by[name])}")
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
    if not active(root):
        write(guide, readme(old.prefix, about))
    elif about and about not in text_of(guide):
        write(guide, text_of(guide).rstrip("\n") + f"\n\n{about}\n")
    for path, text in files.items():
        write(path, text)
    for name in olds:
        (root / name).unlink()
    print(f"{len(files)} tickets are in {FOLDER}/. Not committed. Look for BACKLOG.md in CLAUDE.md and in the docs.")
    return 0


def readme(prefix, about):
    return (f"# Backlog\n\nOne file per ticket, so that branches do not meet in one. `**Priority:**` is high, medium or "
            f"low; a ticket with a\n`**Closed:**` line is finished and waits for nobody. `/feature:backlog-list` shows "
            f"them in order.\n\n<!-- sdlc-backlog: {prefix} -->\n" + (f"\n{about}\n" if about else ""))


# --- commands -------------------------------------------------------------------------------------

def show_list(log, words, closed):
    every = log.tickets()
    tickets = [t for t in every if t.closed == closed and
               all(w.lower() in t.text.lower() for w in words)]
    tickets.sort(key=(lambda t: (t.note or "")[:10]) if closed else lambda t: t.rank,
                 reverse=closed)
    section = None
    for t in tickets:
        if not closed and t.priority != section:
            section = t.priority
            print(f"\n{line(section) or 'no priority'}" + f" ({sum(o.priority == section for o in tickets)})")
        print(f"  {t.id} — {line(t.title)}" + (f" · on {line(t.branch)}" if t.branch and not closed else ""))
        if closed:
            print(f"      {line(t.note or '')}")
            continue
        first = next((p for p in re.split(r"\n\s*\n", t.text)[1:] if not p.lstrip().startswith("**")), "")
        if first:
            print(f"      {line(' '.join(first.split()))[:240]}")
    if not tickets:
        print("nothing" + (" matches" if words else " is waiting") if not closed else "nothing is closed")
    print(f"\n{len(tickets)} {'closed' if closed else 'open'}" + (
        f" of {sum(t.closed == closed for t in every)}" if words else ""))
    return 0


def unproven(root, key):
    """The ticket of an open run is done when that is proven, whoever says so."""
    import sdlc  # it takes a while and only this needs it
    with runs.opened(create=False) as db:
        run = db and runs.by_ticket(db, runs.place(root)[0], key)
        return sdlc.unproven(db, run) if run else []


def close(log, ticket, how, why, problems):
    if ticket.closed:
        raise Refused(f"{ticket.id} is closed already")
    if problems:
        raise Refused(f"{ticket.id} cannot be closed: {'; '.join(problems)}")
    note = " · ".join(filter(None, (datetime.date.today().isoformat(), how, line(why or "").strip())))
    return log.close(ticket, note)


def act(args):
    root = Path(runs.place()[1])
    if args.command in ("list", "show"):
        return work(args, root, None)
    # Before the lock: this one waits for the database, which the hooks of every session use.
    args.problems = unproven(root, args.ticket.upper()) if args.command == "close" and args.how == "done" else []
    with alone(root) as shared:
        return work(args, root, shared)


def work(args, root, shared):
    if args.command == "convert":
        return convert(root, args.yes, args.section)
    if args.command == "init":
        if active(root) or (root / FOLDER).exists() or any((root / n).exists() for n in content.BACKLOGS):
            raise Refused("there is a backlog, or something in its place, already")
        (root / FOLDER).mkdir()
        write(root / FOLDER / "README.md", readme(args.prefix, args.about.strip()))
        print(f"{FOLDER}/README.md")
        return 0
    log = load(root)
    if log.kind == "files" and (root / "BACKLOG.md").exists():  # a branch from before the conversion brought it
        print("BACKLOG.md is here again and nobody reads it; see `backlog.py convert`", file=sys.stderr)
    if args.command == "list":
        return show_list(log, args.words, args.closed)
    if args.command == "add":
        body = sys.stdin.read().strip()
        title = " ".join(args.title.split())
        if not title or not body:
            raise Refused("a ticket has a title and, on the standard input, a text")
        labels = backlog_merge.header(f"#\n{body}")
        if len(backlog_merge.split("\n" + body, re.compile(r"#{1,3}\s"))) > 1 or \
                PRIORITY.search(labels) or CLOSED.search(labels):
            raise Refused("outside blocks of code the text of a ticket has no headings up to ###, and no `Priority` or "
                          "`Closed` line of its own")
        key = number(log, shared)
        print(f"{key} · {log.add(key, title, args.priority, body).relative_to(root)}")
        return 0
    ticket = find(log, args.ticket)
    if args.command == "show":
        print(f"{ticket.path.relative_to(root)} · " + ("CLOSED" if ticket.closed else
                                                       f"open · {line(ticket.priority)}") + f"\n\n{ticket.text}")
    elif args.command == "branch":
        if ticket.closed:
            raise Refused(f"{ticket.id} is closed")
        if args.name and not re.fullmatch(r"[A-Za-z0-9._][A-Za-z0-9._/-]*", args.name):
            raise Refused("that is no name of a branch")
        log.rewrite(ticket, ticket.labelled(BRANCH, args.name))
        print(f"{ticket.id}: {args.name or 'no branch'} · {ticket.path.relative_to(root)}")
    elif args.command == "close":
        paths = close(log, ticket, args.how, args.why, args.problems)
        print(f"{ticket.id} is closed · " + ", ".join(str(p.relative_to(root)) for p in paths))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="open tickets by priority")
    listing.add_argument("words", nargs="*", help="only those with all of these words")
    listing.add_argument("--closed", action="store_true")
    commands.add_parser("show").add_argument("ticket")
    adding = commands.add_parser("add", help="a new ticket, its text on the standard input")
    adding.add_argument("--title", required=True)
    adding.add_argument("--priority", required=True, help="high, medium, low; in a BACKLOG.md also the name of a section")
    branching = commands.add_parser("branch", help="the ticket is being worked on there")
    branching.add_argument("ticket")
    branching.add_argument("name", nargs="?", help="without it the line goes away")
    closing = commands.add_parser("close")
    closing.add_argument("ticket")
    closing.add_argument("--as", dest="how", required=True, metavar="done|stale|dropped|\"duplicate of BL-4\"")
    closing.add_argument("--why", help="the branch or commit, or the reason")
    starting = commands.add_parser("init", help="an empty backlog; only /feature:backlog-init runs this")
    starting.add_argument("--prefix", default="BL")
    starting.add_argument("--about", default="", help="what belongs here and what elsewhere")
    converting = commands.add_parser("convert", help="BACKLOG.md into one file per ticket")
    converting.add_argument("--yes", action="store_true")
    converting.add_argument("--section", action="append", metavar="\"<name>=<priority>\"",
                            help="the priority of a section whose name does not say it")
    args = parser.parse_args(argv)
    if argv is None:
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # `list | head` is no error
    try:
        if args.command == "close" and not re.fullmatch(r"done|stale|dropped|duplicate of " + KEY.pattern, args.how):
            raise Refused("--as is done, stale, dropped or \"duplicate of <ID>\"")
        if args.command == "init" and not re.fullmatch(r"[A-Z][A-Z0-9]{0,7}", args.prefix):
            raise Refused("a prefix is a few capital letters")
        return act(args)
    except (Refused, backlog_merge.Conflict, OSError) as why:
        print(f"REFUSED: {line(why)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
