#!/usr/bin/env python3
"""The backlog of a project: `backlog/BL-7.md`, one file per ticket, so that branches of tickets
that ran side by side never meet in one. `ticket.py` says what such a file looks like. The commands and
the agents go through here, and the list by priority is put together when somebody asks.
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

import content
import state as runs
import ticket as shape
from state import Refused, line

FOLDER = content.FOLDER
MARK = re.compile(r"<!--\s*sdlc-backlog:\s*([A-Za-z][A-Za-z0-9]*)\s*-->")
KEY = re.compile(r"[A-Za-z][A-Za-z0-9]*-\d{1,6}")


class Ticket:
    def __init__(self, path):
        self.path = path
        self.fields, self.body = shape.parse(text_of(path))
        shape.check(self.fields, path.stem)
        self.id, self.title = path.stem, self.fields["title"]
        self.priority, self.branch = self.fields.get("priority", ""), self.fields.get("branch", "")
        self.closed, self.note = self.fields["status"] == "closed", self.fields.get("closed", "")

    @property
    def rank(self):
        return shape.RANKS.index(self.priority), int(self.id.rpartition("-")[2])

    def save(self, **fields):
        self.fields |= fields
        shape.check(self.fields, self.id)
        write(self.path, shape.render(self.fields, self.body))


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


class Backlog:
    def __init__(self, root):
        self.root, self.folder = root, root / FOLDER
        self.prefix = MARK.search(text_of(self.folder / "README.md")).group(1)

    def tickets(self):
        out = []
        for path in sorted(self.folder.glob("*.md")):
            if KEY.fullmatch(path.stem):
                try:
                    out.append(Ticket(path))
                except (Refused, shape.Bad) as why:  # one bad file does not take the others along
                    print(f"{FOLDER}/{line(path.name)} left out: {line(why)}", file=sys.stderr)
        return out


def active(root):
    """Whether tickets are files here. The folder alone does not say it, a product may have one too."""
    with contextlib.suppress(OSError, UnicodeDecodeError):
        return bool(MARK.search((root / FOLDER / "README.md").read_text(encoding="utf-8")))
    return False


def load(root):
    if active(root):
        return Backlog(root)
    if (root / content.OLD[0]).is_file():
        raise Refused(f"{content.OLD[0]} has to be converted first, one file per ticket; `/feature:backlog-init` does it "
                      "when the user agrees")
    there = [n for n in content.TRACKERS if (root / n).is_file()]
    if there:
        raise Refused(f"the project keeps its work in {', '.join(there)}, which has a shape of its own; read it yourself")
    raise Refused("the project has no backlog; `/feature:backlog-init` sets one up")


def find(log, key):
    found = [t for t in log.tickets() if t.id.lower() == key.lower()]
    if not found:
        raise Refused(f"{line(key)} is not in the backlog")
    return found[0]


# --- the number of a new ticket -----------------------------------------------------------------

def counter(root):
    """Outside git, in the Claude Code project folder of the main checkout: all worktrees share it."""
    main = runs.place(root)[0]
    return runs.config_dir() / "projects" / re.sub(r"[^A-Za-z0-9]", "-", main) / "backlog-max-id"


def highest(log):
    """Every number of any branch and worktree, mentions included. What the counter missed was
    filed by hand, by an older version or on another machine."""
    names = [FOLDER, *content.OLD]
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


def readme(prefix, about):
    return (f"# Backlog\n\nOne file per ticket, so that branches do not meet in one. Its fields stand between the lines of "
            f"`---`:\n`priority` is high, medium or low, `status` is open or closed. `/feature:backlog-list` shows them in "
            f"order.\n\n<!-- sdlc-backlog: {prefix} -->\n" + (f"\n{about}\n" if about else ""))


# --- commands -------------------------------------------------------------------------------------

def show_list(log, words, closed):
    every = log.tickets()
    tickets = [t for t in every if t.closed == closed and
               all(w.lower() in f"{' '.join(t.fields.values())}\n{t.body}".lower() for w in words)]
    tickets.sort(key=(lambda t: t.note[:10]) if closed else lambda t: t.rank,
                 reverse=closed)
    section = None
    for t in tickets:
        if not closed and t.priority != section:
            section = t.priority
            print(f"\n{section}" + f" ({sum(o.priority == section for o in tickets)})")
        print(f"  {t.id} — {line(t.title)}" + (f" · on {line(t.branch)}" if t.branch and not closed else ""))
        if closed:
            print(f"      {line(t.note)}")
            continue
        first = next((p for p in re.split(r"\n\s*\n", t.body.strip()) if not p.startswith("#")), "")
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


def close(ticket, how, why, problems):
    if problems:
        raise Refused(f"{ticket.id} cannot be closed: {'; '.join(problems)}")
    note = " · ".join(filter(None, (datetime.date.today().isoformat(), how, line(why or "").strip())))
    ticket.save(status="closed", closed=note)


def act(args):
    root = Path(runs.place()[1])
    if args.command in ("list", "show"):
        return work(args, root, None)
    # Before the lock: this one waits for the database, which the hooks of every session use.
    args.problems = unproven(root, args.ticket.upper()) if args.command == "close" and args.how == "done" else []
    with alone(root) as shared:
        return work(args, root, shared)


def one_line(name, value):
    value = " ".join(value.split())
    if not value and name != "area":
        raise Refused(f"the {name} is empty")
    return value


def work(args, root, shared):
    if args.command == "convert":
        import backlog_convert
        return backlog_convert.convert(root, args.yes, args.section, args.file)
    if args.command == "init":
        if active(root) or (root / FOLDER).exists() or any((root / n).exists() for n in content.BACKLOGS):
            raise Refused("there is a backlog, or something in its place, already")
        (root / FOLDER).mkdir()
        write(root / FOLDER / "README.md", readme(args.prefix, args.about.strip()))
        print(f"{FOLDER}/README.md")
        return 0
    log = load(root)
    if (root / content.OLD[0]).exists():  # a branch from before the conversion brought it
        print(f"{content.OLD[0]} is here again and nobody reads it; see `backlog.py convert`", file=sys.stderr)
    if args.command == "list":
        return show_list(log, args.words, args.closed)
    if args.command == "add":
        body = sys.stdin.read().strip()
        if not shape.done_when(body):
            raise Refused(f"the text on the standard input has to end with `## {shape.DONE}` and the condition under it")
        fields = {"title": one_line("title", args.title), "status": "open", "priority": args.priority,
                  "area": one_line("area", args.area)}
        key = number(log, shared)
        with open(log.folder / f"{key}.md", "x", encoding="utf-8") as file:
            file.write(shape.render({"id": key, **fields}, body))
        print(f"{key} · {FOLDER}/{key}.md")
        return 0
    ticket = find(log, args.ticket)
    name = f"{FOLDER}/{ticket.id}.md"
    if args.command == "show":
        print(f"{name}\n\n{text_of(ticket.path)}")
        return 0
    if args.command == "set":
        ticket.save(**{args.field: one_line(args.field, args.value)})
        print(f"{ticket.id}: {args.field} · {name}")
        return 0
    if ticket.closed:
        raise Refused(f"{ticket.id} is closed")
    if args.command == "branch":
        if args.name and not re.fullmatch(r"[A-Za-z0-9._][A-Za-z0-9._/-]*", args.name):
            raise Refused("that is no name of a branch")
        ticket.save(branch=args.name or "")
        print(f"{ticket.id}: {args.name or 'no branch'} · {name}")
    elif args.command == "close":
        close(ticket, args.how, args.why, args.problems)
        print(f"{ticket.id} is closed · {name}")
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
    adding.add_argument("--priority", choices=shape.RANKS, required=True)
    adding.add_argument("--area", default="", help="what kind of work · where")
    setting = commands.add_parser("set", help="another value of a field")
    setting.add_argument("ticket")
    setting.add_argument("field", choices=("title", "priority", "area"))
    setting.add_argument("value")
    branching = commands.add_parser("branch", help="the ticket is being worked on there")
    branching.add_argument("ticket")
    branching.add_argument("name", nargs="?", help="without it the ticket has none")
    closing = commands.add_parser("close")
    closing.add_argument("ticket")
    closing.add_argument("--as", dest="how", required=True, metavar="done|stale|dropped|\"duplicate of BL-4\"")
    closing.add_argument("--why", help="the branch or commit, or the reason")
    starting = commands.add_parser("init", help="an empty backlog; only /feature:backlog-init runs this")
    starting.add_argument("--prefix", default="BL")
    starting.add_argument("--about", default="", help="what belongs here and what elsewhere")
    converting = commands.add_parser("convert", help="an old BACKLOG.md into one file per ticket")
    converting.add_argument("--file", help="the old backlog when it has another name")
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
    except (Refused, shape.Bad, OSError) as why:
        print(f"REFUSED: {line(why)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
