#!/usr/bin/env python3
"""The software factory: runs tickets side by side, each in its own session and worktree.

A plain program, no LLM. Which ticket may start is a rule, and a model would pay for it with tokens
and get it wrong now and then; models work inside the tickets. The commands only write down what a
person wants. One process per project, started by `on`, compares that with what is really there
every second and makes up the difference, so it carries on from the same rows after it was
switched off or killed.

A ticket is one conversation. Its process ends whenever it needs a person, and the next message
resumes it, so nothing hangs waiting and there is no terminal to type into.
"""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import unicodedata
import uuid
from pathlib import Path

import content
import project
import state as runs
from state import Refused, git, line, now

PARALLEL = 4
CRASHES = 2  # a ticket whose process keeps dying without a result is for a person to look at
FETCH = 300  # seconds
PATIENCE = 6600  # seconds of `questions --wait`; a command in the background of Claude Code gets two hours
WIP = "factory: work in progress, not a commit of the ticket"
KEY = re.compile(r"[A-Z][A-Z0-9]*-\d+")
INSIDE, OPEN = "inside", "('ready','inside')"
SDLC = Path(__file__).resolve().parent / "sdlc.py"

# Added to the database next to the runs. `state` is what a person asked for: ready (added, waits
# for a start), inside, done, dropped. `turn` is what the last process did: running, ended (it had
# its say and waits for a person) or stopped. Everything else that is shown is worked out.
SCHEMA = """
create table if not exists factory(project integer primary key references project,
  state text not null, base text not null, parallel integer not null, args text not null,
  commands text);
create table if not exists job(id integer primary key, project integer not null references project,
  ticket text not null, task text not null, flags text not null default '', state text not null,
  turn text, run integer references run, session text, worktree text, branch text, base text,
  base_commit text, onto integer references job, pid integer, born text,
  crashes integer not null default 0, error text, said text, created text not null,
  updated text not null);
create unique index if not exists one_open_job on job(project, ticket) where state in {open};
create table if not exists need(job integer not null references job,
  needs integer not null references job, primary key(job, needs));
create table if not exists mail(id integer primary key, job integer not null references job,
  text text not null, quiet integer not null default 0, sent text);
create table if not exists shown(job integer not null references job, what text not null,
  primary key(job, what));
""".replace("{open}", OPEN)

RULES = f"""You work on one ticket inside a software factory. A program started you in the ticket's own git
worktree, on its own branch, and nobody is watching.
- There are no dialogs. When a person has to decide (an approval gate, a question, the consultation), write
  everything they need for it into your last message, record it with `python3 {SDLC} ask "<question>"
  --option "<a>"` and end your turn. One `ask` holds everything you want to know, the next one replaces it.
  Their reply is the next message. Record it with `answer`, unless it says that it is recorded.
- The task was handed in by the person, so when it is clear do not stop to have your summary of it confirmed: it
  belongs above the plan and is approved with it. Stop earlier only for something you cannot find out.
- Nothing is installed in a fresh worktree. `python3 {SDLC} project show` says how to prepare it.
- Stay in this worktree and on this branch, other tickets are being worked on next to you.
- When the person approves the commit, close the ticket, commit the way /feature:commit describes and run
  `python3 {SDLC} finish`, all of it yourself. Only that makes the ticket done and lets the tickets that
  depend on it start. Push only when told to."""

GO_ON = (f"Go on with the ticket where it stopped. `python3 {SDLC} status` says where that is; a step "
         "that was cut off may have left half of its work in the files.")


# --- the database -----------------------------------------------------------------------------

@contextlib.contextmanager
def opened():
    with runs.opened() as db:
        for statement in SCHEMA.split(";"):
            if statement.strip():
                db.execute(statement)
        yield db


def home(root):
    folder = runs.path().parent / "factory" / re.sub(r"[^A-Za-z0-9]", "-", root)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder


def factory(db, root):
    row = db.execute("select factory.*, root, name from factory join project on "
                     "project.id=factory.project where root=?", (root,)).fetchone()
    if not row:
        raise Refused("there is no factory in this folder yet, `on` starts one")
    return row


def jobs(db, fab, where="1", *args):
    return db.execute(f"select * from job where project=? and {where} order by id",
                      (fab["project"], *args)).fetchall()


def put(db, job, **fields):
    fields["updated"] = now()
    db.execute(f"update job set {', '.join(k + '=?' for k in fields)} where id=?",
               (*fields.values(), job["id"]))


def find(db, fab, ticket, closed=False):
    found = jobs(db, fab, "ticket=?", ticket)
    found = [j for j in found if j["state"] != "dropped" and (closed or j["state"] != "done")]
    if not found:
        raise Refused(f"{line(ticket)} is not in the factory")
    return found[-1]


def needs(db, job):
    return db.execute("select job.* from need join job on job.id=needs where need.job=? "
                      "order by job.id", (job["id"],)).fetchall()


def mailed(db, job, loud=False):
    return db.execute("select * from mail where job=? and sent is null and quiet<=? order by id",
                      (job["id"], 0 if loud else 1)).fetchall()


def tell(db, job, text, quiet=False):
    db.execute("insert into mail(job, text, quiet) values(?,?,?)", (job["id"], text, quiet))


def run_of(db, fab, job):
    """The run of the ticket, whoever opened it; a person may have gone on in another session."""
    if job["run"]:
        return db.execute("select * from run where id=?", (job["run"],)).fetchone()
    return runs.by_session(db, job["session"]) or runs.by_ticket(db, fab["root"], job["ticket"])


# --- processes --------------------------------------------------------------------------------

def born(pid):
    """When the process started, None when it is gone. A number alone gets reused."""
    # On Linux `ps` works the time out from the uptime and is a second off now and then.
    with contextlib.suppress(OSError, IndexError):
        fields = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
        return None if fields[0] == "Z" else fields[19]
    done = subprocess.run(["ps", "-o", "stat=,lstart=", "-p", str(pid)], capture_output=True,
                          text=True, env={**os.environ, "LC_ALL": "C"})
    stat, _, start = done.stdout.strip().partition(" ")
    return start.strip() if start and not stat.startswith("Z") else None


def works(job):
    return bool(job["pid"] and job["born"]) and born(job["pid"]) == job["born"]


def mark(root, job):
    return f"{home(root)}/{job['id']}"


def left(root, job):
    """Everything a ticket has started that still runs. Claude Code gives its commands groups of
    their own, so they are told by a variable they inherit, never by a number that may be reused."""
    sign, out = f"SDLC_FACTORY_JOB={mark(root, job)}", []
    if os.path.isdir("/proc/self"):
        for entry in os.listdir("/proc"):
            with contextlib.suppress(OSError):
                if entry.isdigit() and sign.encode() in Path("/proc", entry, "environ").read_bytes().split(b"\0"):
                    out.append(int(entry))
        return out
    listed = subprocess.run(["ps", "-E", "-ww", "-x", "-o", "pid=,command="], capture_output=True, text=True,
                            errors="replace").stdout
    return [int(row.split()[0]) for row in listed.splitlines() if f" {sign} " in row + " "]


def kill(root, job):
    """The agent first, it ends its commands by itself, then whatever has stayed."""
    if works(job):
        with contextlib.suppress(OSError):
            os.killpg(job["pid"], signal.SIGTERM)
        until = time.monotonic() + 5
        while time.monotonic() < until and works(job):
            reap()
            time.sleep(0.1)
    for sign in (signal.SIGTERM, signal.SIGKILL, signal.SIGKILL):
        reap()
        rest = left(root, job)
        for pid in rest:
            with contextlib.suppress(OSError):
                os.kill(pid, sign)
        until = time.monotonic() + 2
        while rest and time.monotonic() < until and left(root, job):
            reap()
            time.sleep(0.1)


CHILDREN = []


def reap():
    CHILDREN[:] = [c for c in CHILDREN if c.poll() is None]


def environment(**more):
    # Switched on from inside a session, it must not look like a part of that session.
    return {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "SDLC_FACTORY_JOB") and
            not re.fullmatch(r"CLAUDE_CODE_(SESSION_ID|CHILD_SESSION|MESSAGING_\w+)", k)} | more


@contextlib.contextmanager
def lock(root):
    """Yields whether this process is now the only one that moves the tickets of the project."""
    with open(home(root) / "lock", "w") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def is_on(root):
    with lock(root) as free:
        return not free


# --- git ----------------------------------------------------------------------------------------

def must(*args, cwd):
    done = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=cwd,
                          capture_output=True, text=True)
    if done.returncode:
        verb = next(a for n, a in enumerate(args) if a != "-c" and (not n or args[n - 1] != "-c"))
        raise Refused(f"git {verb}: {line(done.stderr or done.stdout)[:300]}")
    return done.stdout.strip()


def merging(root):
    """Git options that make it merge backlogs by tickets. Nothing is written into the repository;
    the attributes of the user come along, because git reads one such file."""
    file = home(root) / "attributes"
    theirs = git("config", "--path", "core.attributesFile", cwd=root) or \
        Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config", "git", "attributes")
    text = ""
    with contextlib.suppress(OSError):
        text = Path(theirs).read_text(encoding="utf-8") + "\n"
    text += "".join(f"{name} merge=sdlc-backlog\n" for name in content.BACKLOGS)
    if not file.exists() or file.read_text(encoding="utf-8") != text:
        file.write_text(text, encoding="utf-8")
    driver = " ".join(map(shlex.quote, (sys.executable, str(SDLC.with_name("backlog_merge.py")))))
    return ("-c", f"core.attributesFile={file}", "-c", f"merge.sdlc-backlog.driver={driver} %O %A %B")


def fetch(root):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": "ssh -oBatchMode=yes"}
    with contextlib.suppress(subprocess.TimeoutExpired):
        subprocess.run(["git", "fetch", "-q", "origin"], cwd=root, env=env, capture_output=True,
                       timeout=60)


def commit_of(root, ref):
    return git("rev-parse", "-q", "--verify", ref + "^{commit}", cwd=root)


def ancestor(root, old, new):
    return git("merge-base", "--is-ancestor", old, new, cwd=root) is not None


def newest(root, branch):
    """The branch as the server has it, unless this clone has something more."""
    here, there = (commit_of(root, r + branch) for r in ("refs/heads/", "refs/remotes/origin/"))
    if here and there:
        return there if ancestor(root, here, there) else here
    return here or there


MERGED = {}  # asked every second, and about two commits the answer never changes


def merged(root, commit, base):
    """The top of the base branch when the work is in it already, else None. A squashed one is not
    an ancestor of anything, but merging it into the commit that brought it changes nothing. Only
    commits that touch one of its files are tried, which mostly is that single one."""
    for ref in ("refs/heads/", "refs/remotes/origin/"):
        tip = commit_of(root, ref + base)
        if tip and (commit, tip) not in MERGED:
            MERGED[commit, tip] = ancestor(root, commit, tip) or squashed(root, commit, tip)
        if tip and MERGED[commit, tip]:
            return tip
    return None


def squashed(root, commit, tip):
    fork = git("merge-base", commit, tip, cwd=root)
    files = fork and git("diff", "--name-only", "-z", fork, commit, "--", ".",
                         *(f":(exclude,{'glob' if '(glob)' in name else 'literal'}){name.removeprefix(':(glob)')}"
                           for name in content.APART[1:]), cwd=root)
    if not files:
        return False
    brought = git("rev-list", "--first-parent", "-n", "100", f"{fork}..{tip}", "--",
                  ":(literal)" + files.split("\0")[0], cwd=root) or ""
    return any(git(*merging(root), "merge-tree", "--write-tree", c, commit, cwd=root)
               == git("rev-parse", c + "^{tree}", cwd=root) for c in brought.split())


def clash(root, one, other, base=None, cwd=None):
    """The files two branches cannot be merged in. Free to ask: nothing is checked out."""
    done = subprocess.run(["git", *merging(root), "merge-tree", "--write-tree", "--name-only",
                           "--no-messages", *([f"--merge-base={base}"] if base else []), one, other],
                          cwd=cwd or root, capture_output=True, text=True)
    return done.stdout.split("\n\n")[0].splitlines()[1:] if done.returncode == 1 else []


def default_base(root):
    if commit_of(root, "refs/heads/develop") or commit_of(root, "refs/remotes/origin/develop"):
        return "develop"
    head = git("symbolic-ref", "--short", "refs/remotes/origin/HEAD", cwd=root)
    if head:
        return head.partition("/")[2]
    # Not the current one if it can be helped: it may be that of a ticket begun by hand.
    return next((b for b in ("main", "master") if commit_of(root, "refs/heads/" + b)), None) or \
        git("branch", "--show-current", cwd=root)


def tidy(worktree):
    """What a killed factory left half done."""
    if any(os.path.exists(git("rev-parse", "--path-format=absolute", "--git-path", p, cwd=worktree)
                          or "/nowhere/") for p in ("rebase-merge", "rebase-apply")) and \
            git("log", "-1", "--format=%s", "ORIG_HEAD", cwd=worktree) == WIP:
        must("rebase", "--abort", cwd=worktree)
    if git("log", "-1", "--format=%s", cwd=worktree) == WIP:
        must("reset", "-q", "HEAD~1", cwd=worktree)


def pack(worktree):
    """Everything not committed yet as one temporary commit. A stash is shared by all worktrees
    and by the user, so another one could pick it up."""
    must("add", "-A", cwd=worktree)
    must("-c", "user.name=factory", "-c", "user.email=factory@localhost", "commit", "-q",
         "--allow-empty", "--no-gpg-sign", "-m", WIP, cwd=worktree)


def rebase(root, worktree, old, new):
    """Moves the work onto another base, or leaves everything as it was and says why not."""
    if git("status", "--porcelain", "--ignore-submodules=none", cwd=worktree) is None:
        raise Refused(f"git does not work in {worktree}")
    if ancestor(worktree, new, "HEAD"):  # a person has done it
        return
    pack(worktree)
    try:
        must(*merging(root), "-c", "commit.gpgsign=false", "rebase", "-q", "--onto", new, old, cwd=worktree)
    except Refused:
        files = git("diff", "--name-only", "--diff-filter=U", cwd=worktree) or "its files"
        with contextlib.suppress(Refused):
            must("rebase", "--abort", cwd=worktree)
        must("reset", "-q", "HEAD~1", cwd=worktree)
        raise Refused(f"what it builds on has changed and does not fit in {line(files)}; rebase it "
                      f"by hand in {worktree} onto {new[:8]}, then start it again") from None
    tidy(worktree)  # not a plain reset: git drops the commit when the new base has all of it already


# --- a ticket and its worktree ------------------------------------------------------------------

def slug(text, words=6):
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return "-".join(re.findall(r"[a-z0-9]+", plain)[:words])[:48].strip("-")


def heading(text, key):
    found = re.search(r"^#{1,4}\s+" + re.escape(key) + r"\b[\s:—–-]*(.*)$", text or "", re.M)
    return found and found.group(1).strip()


def title_of(root, commit, key):
    """The title of a backlog ticket, None when the key belongs to another tracker."""
    for name in (f"{content.FOLDER}/{key}.md", *content.BACKLOGS):
        title = heading(git("show", f"{commit}:{name}", cwd=root), key)
        if title is not None:
            return title
        with contextlib.suppress(OSError, UnicodeDecodeError):
            if heading(Path(root, name).read_text(encoding="utf-8"), key) is not None:
                raise Refused(f"{key} is in {name} of this folder, but not in the commit the worktree "
                              f"is made of; commit {name} first")
    return None


def folder_for(root, ticket):
    return Path(root).parent / f"{Path(root).name}.factory" / ticket


def base_for(db, fab, job):
    """(branch, commit, the ticket it is the branch of) or why it has to wait."""
    root, left = fab["root"], []
    for other in needs(db, job):
        if other["state"] == "done" and not other["worktree"]:
            continue  # merged, `sweep` took it away
        tip = other["branch"] and commit_of(root, "refs/heads/" + other["branch"])
        if not tip:
            raise Refused(f"the branch of {other['ticket']} is gone and it is not known to be merged; "
                          f"`needs {job['ticket']}` without it lets the ticket start from {fab['base']}")
        if not merged(root, tip, fab["base"]):
            left.append((other, tip))
    if len(left) > 1:
        return None, f"at most one of {', '.join(o['ticket'] for o, _ in left)} may be unmerged"
    if left:
        return (left[0][0]["branch"], left[0][1], left[0][0]["id"]), None
    commit = newest(root, fab["base"])
    if not commit:
        raise Refused(f"there is no branch {fab['base']}")
    return (fab["base"], commit, None), None


def make_worktree(fab, job, base, intend):
    root, (branch_from, commit, onto) = fab["root"], base
    title = title_of(root, commit, job["ticket"]) if KEY.fullmatch(job["ticket"]) else None
    name = job["branch"] or "feature/" + "-".join(filter(None, (job["ticket"], slug(title or ""))))
    target = folder_for(root, job["ticket"])
    again = job["worktree"] == str(target)  # the factory died while it was making it
    made = {"worktree": str(target), "branch": name, "base": branch_from, "onto": onto}
    if again and git("branch", "--show-current", cwd=target) == name:
        return {**made, "base_commit": git("merge-base", commit, name, cwd=root) or commit}
    if target.exists():
        raise Refused(f"{target} is in the way, look at what is in it and remove it")
    must("worktree", "prune", cwd=root)
    there = commit_of(root, "refs/remotes/origin/" + name) if job["branch"] else None
    if there and not commit_of(root, "refs/heads/" + name):
        intend(target, name)
        must("worktree", "add", "-q", "--no-track", "-b", name, str(target), "origin/" + name, cwd=root)
        commit = git("merge-base", commit, name, cwd=root) or commit
    elif commit_of(root, "refs/heads/" + name):
        if name != job["branch"]:
            raise Refused(f"the branch {name} is there already; `start {job['ticket']} --branch {name}` "
                          "goes on with it")
        intend(target, name)
        must("worktree", "add", "-q", str(target), name, cwd=root)
        commit = git("merge-base", commit, name, cwd=root) or commit
    else:
        intend(target, name)
        must("worktree", "add", "-q", "--no-track", "-b", name, str(target), commit, cwd=root)
    return {**made, "base_commit": commit}


def take_over(fab, job, run, intend):
    """A ticket begun by hand. From the main folder its branch moves into a worktree with
    everything that is not committed; when that cannot be done whole, nothing changes."""
    root, old = fab["root"], run["worktree"]
    known = {"branch": run["branch"], "base": run["base_branch"], "base_commit": run["base_commit"]}
    if not os.path.isdir(old):
        raise Refused(f"its worktree {old} is gone")
    target, branch = folder_for(root, job["ticket"]), run["branch"]
    if job["worktree"] == str(target) and git("branch", "--show-current", cwd=root) != branch:
        # The factory died in the middle: the branch has left the main folder with all the work.
        if not target.exists():
            must("worktree", "add", "-q", str(target), branch, cwd=root)
        tidy(target)
        return {**known, "worktree": str(target)}
    if job["worktree"] == str(target):
        tidy(root)
    if git("branch", "--show-current", cwd=old) != run["branch"]:
        raise Refused(f"{old} is not on its branch {run['branch']} any more")
    if os.path.realpath(old) != os.path.realpath(root):
        return {**known, "worktree": old}
    for mark in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"):
        if os.path.exists(must("rev-parse", "--path-format=absolute", "--git-path", mark, cwd=root)):
            raise Refused(f"a merge or a rebase is not finished in {root}, finish it first")
    if re.search(r"^(U.|.U|AA|DD) ", git("status", "--porcelain", cwd=root) or "", re.M):
        raise Refused(f"there are conflicts in {root}")
    if target.exists():
        raise Refused(f"{target} is in the way")
    index = Path(must("rev-parse", "--path-format=absolute", "--git-path", "index", cwd=root))
    kept = index.read_bytes()
    intend(target, branch)
    try:
        pack(root)
        try:
            must("checkout", "-q", run["base_branch"], cwd=root)
        except Refused:  # that branch is checked out in another worktree
            must("checkout", "-q", "--detach", run["base_commit"], cwd=root)
        must("worktree", "add", "-q", str(target), branch, cwd=root)
    except Refused as why:
        git("checkout", "-q", branch, cwd=root)
        tidy(root)
        index.write_bytes(kept)
        raise Refused(f"it stays in {root}: {why}") from None
    tidy(target)
    return {**known, "worktree": str(target)}


def remains(job):
    """What discarding takes away, as (what, path)."""
    out = []
    if job["worktree"] and os.path.isdir(job["worktree"]):
        dirty = git("status", "--porcelain", cwd=job["worktree"])
        out.append((f"worktree{', with uncommitted work' if dirty else ''}", job["worktree"]))
        out.append(("local branch", job["branch"]))
    if job["session"] and job["worktree"]:  # else it is still the person's own
        out += [("session", str(p)) for p in
                (runs.config_dir() / "projects").glob(f"*/{job['session']}*")]
    return out


def clean(job, fab):
    root = fab["root"]
    if job["worktree"] and os.path.realpath(job["worktree"]) != os.path.realpath(root):
        if os.path.isdir(job["worktree"]):
            git("worktree", "remove", "--force", "--force", job["worktree"], cwd=root)
            shutil.rmtree(job["worktree"], ignore_errors=True)
        git("worktree", "prune", cwd=root)
        if job["branch"] and job["branch"] not in (fab["base"], job["base"]):
            git("branch", "-D", "--", job["branch"], cwd=root)
        with contextlib.suppress(OSError):
            Path(job["worktree"]).parent.rmdir()  # only when nothing else is in it
    for what, path in remains(job):
        if what == "session":
            shutil.rmtree(path, ignore_errors=True) if os.path.isdir(path) else os.unlink(path)
    for file in home(root).glob(f"{job['id']}.*"):
        file.unlink()


# --- one round of the factory -------------------------------------------------------------------

def adopt(fab, job):
    """The process of a turn whose number was never saved, because the factory died just then."""
    with contextlib.suppress(OSError, ValueError):
        pid = int((home(fab["root"]) / f"{job['id']}.pid").read_text())
        if pid in left(fab["root"], job):
            with opened() as db:
                put(db, job, pid=pid, born=born(pid))
            return True
    # It may be only starting.
    return runs.datetime.datetime.now(runs.datetime.timezone.utc) - \
        runs.datetime.datetime.fromisoformat(job["updated"]) < runs.datetime.timedelta(seconds=5)


def collect(fab, job):
    """The process is gone; what did it leave? A result means it had its say. What it started may
    run on, the person may want to try it out; it ends with the ticket or when that is stopped."""
    out = home(fab["root"]) / f"{job['id']}.json"
    try:
        result = json.loads(out.read_text(encoding="utf-8"))
        said = str(result.get("result") or "")
    except (OSError, ValueError, AttributeError):
        crashes, error = job["crashes"] + 1, None
        if crashes > CRASHES:
            with contextlib.suppress(OSError):
                error = line(out.with_suffix(".err").read_text(errors="replace")[-300:])
            error = error or "its process keeps ending without a result"
        kill(fab["root"], job)  # nobody waits for its commands any more
        fields = {"turn": "stopped", "pid": None, "crashes": crashes, "error": error}
    else:
        fields = {"turn": "stopped", "error": line(said or result.get("subtype"))[:300]} \
            if result.get("is_error") else {"turn": "ended", "crashes": 0, "said": said}
    with opened() as db:
        put(db, job, **fields)


def learn(db, fab):
    """The commands of the project, found by the first ticket. The others get them with their
    worktree, so that they neither look again nor clash over the file when they are merged."""
    for job in jobs(db, fab, "worktree is not null and state!='dropped'") if not fab["commands"] else ():
        with contextlib.suppress(OSError, ValueError, TypeError, KeyError):
            text = Path(job["worktree"], ".sdlc", "project.json").read_text(encoding="utf-8")
            if project.known(json.loads(text)):
                db.execute("update factory set commands=? where project=?", (text, fab["project"]))
                return


def knows(fab, commit):
    if fab["commands"]:
        return True
    with contextlib.suppress(ValueError, TypeError, KeyError):
        return project.known(json.loads(git("show", f"{commit}:.sdlc/project.json", cwd=fab["root"])
                                        or "{}"))
    return False


def moved(db, fab, job):
    """The new place of a ticket whose predecessor was merged or changed, else None."""
    if not job["onto"] or not job["worktree"]:
        return None
    root, before = fab["root"], db.execute("select * from job where id=?", (job["onto"],)).fetchone()
    tip = commit_of(root, "refs/heads/" + before["branch"]) or job["base_commit"]
    base = merged(root, tip, fab["base"])
    if not base and before["state"] == "done" and not before["worktree"]:
        base = newest(root, fab["base"])  # `sweep` saw it merged, the base has moved on since
    if base:
        return {"base": fab["base"], "base_commit": base, "onto": None}
    return {"base": before["branch"], "base_commit": tip, "onto": job["onto"]} \
        if tip != job["base_commit"] else None


def why_not(db, fab, job, working):
    """What the ticket inside is waiting for, None when it can go now. `person` = for the user."""
    waits = [o["ticket"] for o in needs(db, job) if o["state"] != "done"]
    if job["error"]:
        return "person", job["error"]
    if waits:
        return "waits", f"for {', '.join(waits)}"
    if runs.alive(job["session"]):
        return "held", "open in a terminal"
    if job["turn"] == "ended" and not mailed(db, job, loud=True):
        return "person", job["said"] or ""
    if len(working) >= fab["parallel"]:
        return "waits", "for a free place"
    if not job["base"] and not run_of(db, fab, job):
        try:
            base, why = base_for(db, fab, job)
        except Refused as refusal:
            return "person", str(refusal)
        if why:
            return "waits", why
        if not knows(fab, base[1]) and any(not j["said"] for j in working):
            return "waits", "for the first ticket to find the commands of the project"
    return None


def first(job):
    """The flags stand before the task: behind a free text they would read as a part of it."""
    return " ".join(filter(None, ("/feature:start", job["flags"], "--here", "--base", job["base"], job["task"])))


def message(db, fab, job, fresh):
    text = "\n\n".join(m["text"] for m in mailed(db, job))
    if fresh:
        return first(job) + (f"\n\n{text}" if text else "")
    if text:
        return text
    text = GO_ON
    with contextlib.suppress(OSError):  # the process may have died before it read what it was told
        last = (home(fab["root"]) / f"{job['id']}.in").read_text(encoding="utf-8")
        if job["turn"] == "stopped" and last.startswith(GO_ON):
            return last
        if job["turn"] == "stopped" and not last.startswith("/feature:start"):
            text += f" The last message to you, in case it did not arrive:\n\n{last}"
    return text


def launch(fab, job):
    """Everything slow happens outside a transaction: other sessions write to the database too."""
    root = fab["root"]
    with opened() as db:
        run = run_of(db, fab, job)
        base = None if job["base"] or run else base_for(db, fab, job)[0]
    if run and runs.alive(run["session"]):
        return  # handed over a moment ago, and its terminal is still open

    def intend(target, branch):
        """Said before git is touched, so that a killed factory finds what it had begun."""
        with opened() as db:
            put(db, job, worktree=str(target), branch=branch)

    place = {}
    if not job["base"]:
        try:
            place = take_over(fab, job, run, intend) if run else make_worktree(fab, job, base, intend)
        except Refused:
            if not job["worktree"]:
                with opened() as db:
                    put(db, job, worktree=None, branch=job["branch"])
            raise
    fresh = not run and not job["session"]
    session = run and run["session"] or job["session"] or str(uuid.uuid4())
    if not fresh and not list((runs.config_dir() / "projects").glob(f"*/{session}.jsonl")):
        fresh, session = not run, str(uuid.uuid4())  # it never got to say anything
    with opened() as db:
        put(db, job, session=session, run=run and run["id"], **place)
        if run and place and place["worktree"] != run["worktree"]:
            runs.touch(db, run, worktree=place["worktree"])
        job = db.execute("select * from job where id=?", (job["id"],)).fetchone()
        letters = mailed(db, job)
        text = message(db, fab, job, fresh)
    saved = Path(job["worktree"], ".sdlc", "project.json")
    if fab["commands"] and not saved.exists():
        saved.parent.mkdir(exist_ok=True)
        saved.write_text(fab["commands"], encoding="utf-8")
    known = list((runs.config_dir() / "projects").glob(f"*/{session}.jsonl"))
    if run and not known:
        text = f"{first(job)}\n\n{text}"
    command = ["claude", "-p", "--output-format", "json", "-n", job["ticket"],
               *(["--resume", session] if known else ["--session-id", session]),
               "--append-system-prompt", RULES, *json.loads(fab["args"])]
    out = home(root) / f"{job['id']}.json"
    number = out.with_suffix(".pid")
    for old in (out, number):
        old.unlink(missing_ok=True)
    out.with_suffix(".in").write_text(text, encoding="utf-8")
    with opened() as db:
        # Paused or discarded meanwhile?
        if db.execute("select state from job where id=?", (job["id"],)).fetchone()[0] not in (INSIDE, "done"):
            return
        put(db, job, turn="running", pid=None)
        db.executemany("update mail set sent=? where id=?", [(now(), m["id"]) for m in letters])
    with open(out.with_suffix(".in"), "rb") as given, open(out, "wb") as said, \
            open(out.with_suffix(".err"), "wb") as wrong:
        # The shell writes its number down and becomes `claude`: known even if the factory dies now.
        child = subprocess.Popen(["/bin/sh", "-c", 'echo $$ > "$0"; exec "$@"', str(number), *command],
                                 cwd=job["worktree"], stdin=given, stdout=said, stderr=wrong,
                                 env=environment(SDLC_FACTORY_JOB=mark(root, job)), start_new_session=True)
    CHILDREN.append(child)
    with opened() as db:
        put(db, job, pid=child.pid, born=born(child.pid))


def move(fab, job, to):
    """Puts the work of a waiting ticket on the changed base and lets it check itself again."""
    before = content.tree(job["worktree"])
    if to["base_commit"] != job["base_commit"]:
        rebase(fab["root"], job["worktree"], job["base_commit"], to["base_commit"])
    with opened() as db:
        put(db, job, **to)
        run = run_of(db, fab, job)
        if run:
            runs.touch(db, run, base_branch=to["base"], base_commit=to["base_commit"])
        changed = content.tree(job["worktree"]) != before
        if run and changed:
            runs.withdraw(db, run)  # it was asked about something else than what is there now
        tell(db, job, f"What this ticket builds on has changed. The base branch is {to['base']} now, commit "
             f"{to['base_commit'][:12]}, and your work has been moved onto it."
             + (" Look at what is new there, adjust the plan or the code when it no longer fits, and run "
                "`baseline` and the checks that `status` asks for again. When you were waiting for an "
                "answer, ask again." if changed else " The files are the same."), quiet=not changed)


def tick(fab, on):
    """Compares what is wanted with what is there. Returns nothing: the next round looks again."""
    root = fab["root"]
    reap()
    with opened() as db:
        everyone = jobs(db, fab, "worktree is not null or pid is not null")
    for job in everyone:
        if job["turn"] == "running" and not job["pid"] and adopt(fab, job):
            with opened() as db:
                job = db.execute("select * from job where id=?", (job["id"],)).fetchone()
            if not job["pid"] and job["state"] != "dropped":
                continue
        working = works(job)
        if not working and job["turn"] == "running" and not runs.alive(job["session"]):
            collect(fab, job)
        if (job["pid"] or job["state"] == "dropped") and (
                not on or job["state"] not in (INSIDE, "done") or job["state"] == "done" and not working):
            kill(fab["root"], job)
            with opened() as db:
                put(db, job, pid=None, **({"turn": "stopped"} if working else {}))
        if job["state"] == "dropped":
            with opened() as db:  # it may have opened its run after it was discarded
                abandon(db, job["worktree"] and job["session"] and runs.by_session(db, job["session"]))
            clean(job, fab)
            with opened() as db:
                put(db, job, worktree=None, pid=None)
    with opened() as db:
        learn(db, fab)
        for job in jobs(db, fab, f"state='{INSIDE}'"):
            run = run_of(db, fab, job)
            if not run:
                continue
            fields = {"run": run["id"]} if not job["run"] else {}
            if run["session"] and run["session"] != job["session"]:
                fields["session"] = run["session"]
            if run["state"] == "done" and not works(job):
                fields["state"] = "done"
            if run["state"] == "dropped" and not job["error"]:
                fields["error"] = "its run was dropped; `discard` takes the rest away"
            if fields:
                put(db, job, **fields)
    if not on:
        return
    with opened() as db:
        fab = factory(db, root)
        idle = [j for j in jobs(db, fab, f"state='{INSIDE}' and onto is not null and error is null")
                if j["turn"] != "running" and not runs.alive(j["session"])]
        moves = [(j, to) for j in idle for to in [moved(db, fab, j)] if to]
    sweep(fab)
    for job, to in moves:
        attempt(fab, job, lambda: move(fab, job, to))
    tried = set()  # each once in a round, one that did not start must not hold the round up
    while True:
        with opened() as db:
            inside = jobs(db, factory(db, root), f"state='{INSIDE}' or state='done' and turn='running' or "
                          "state='done' and exists(select 1 from mail where job=job.id and sent is null)")
            working = [j for j in inside if j["turn"] == "running"]
            free = next((j for j in inside if j not in working and j["id"] not in tried and
                         not why_not(db, fab, j, working)), None)
        if not free:
            return
        tried.add(free["id"])
        attempt(fab, free, lambda: launch(fab, free))


def sweep(fab):
    """A done ticket that was merged needs its worktree no more. Only one the factory made, with
    nothing uncommitted in it; git itself decides whether the branch may go."""
    root = fab["root"]
    with opened() as db:
        found = [j for j in jobs(db, fab, "state='done' and turn!='running' and worktree is not null and "
                                          "not exists(select 1 from job b where b.onto=job.id and b.state in "
                                          f"{OPEN}) and not exists(select 1 from mail where job=job.id "
                                          "and sent is null)")
                 if not runs.alive(j["session"])]
    for job in found:
        tip = commit_of(root, "refs/heads/" + job["branch"])
        if job["worktree"] != str(folder_for(root, job["ticket"])) or not tip or \
                not merged(root, tip, fab["base"]):
            continue
        if os.path.isdir(job["worktree"]) and (
                git("status", "--porcelain", cwd=job["worktree"]) != "" or
                git("worktree", "remove", job["worktree"], cwd=root) is None):
            continue
        git("branch", "-d", "--", job["branch"], cwd=root)
        with contextlib.suppress(OSError):
            Path(job["worktree"]).parent.rmdir()
        with opened() as db:
            put(db, job, worktree=None)


def refresh(fab, job):
    """Brings what was merged meanwhile into the branch of a done ticket, so that its PR can be
    merged. By a merge, not a rebase: the branch may have been pushed."""
    root, place = fab["root"], job["worktree"]
    if works(job) or runs.alive(job["session"]):
        raise Refused(f"{job['ticket']} is open, wait until its session ends")
    if git("status", "--porcelain", cwd=place) != "":
        raise Refused(f"there is uncommitted work in {place}")
    with opened() as db:
        to = moved(db, fab, job) or {}
        onto = to.get("onto", job["onto"])
        base = to.get("base", job["base"])
        tip = to.get("base_commit") if onto else newest(root, fab["base"])
        tip = tip or commit_of(root, "refs/heads/" + base)
    fresh = not ancestor(place, tip, "HEAD")
    if fresh:
        # A squashed predecessor shares no commit with this branch. Its last commit under this ticket
        # is what tells the work of the two apart, so it stands as the base of the merge.
        shared = job["base_commit"] if job["onto"] else must("merge-base", "HEAD", tip, cwd=place)
        files = clash(root, "HEAD", tip, shared, place)
        if files:
            raise Refused(f"it and {base} disagree in {line(', '.join(files))}")
        tree = must(*merging(root), "merge-tree", "--write-tree", f"--merge-base={shared}", "HEAD", tip,
                    cwd=place)
        done = must("commit-tree", tree, "-p", "HEAD", "-p", tip, "-m",
                    f"Merge {base} into {job['branch']}", cwd=place)
        must("merge", "-q", "--ff-only", done, cwd=place)
    with opened() as db:
        put(db, job, base=base, onto=onto, base_commit=tip)
    return fresh


def attempt(fab, job, what):
    """One ticket that cannot go on does not stop the others."""
    try:
        what()
        return True
    except (Refused, OSError, ValueError) as why:
        with opened() as db:
            put(db, job, error=line(why), turn="stopped", pid=None)
        return False


def serve(root):
    stop = []
    for sign in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sign, lambda *_: stop.append(1))
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    with lock(root) as mine:
        if not mine:
            return 1
        fetched = 0
        with opened() as db:
            for job in jobs(db, factory(db, root), "worktree is not null and state='inside'"):
                if not works(job) and not runs.alive(job["session"]):
                    # Only a handover that was not finished can have left something in the main folder.
                    for place in (job["worktree"], *([root] if not job["base"] else [])):
                        with contextlib.suppress(Refused):
                            tidy(place)
        while True:
            with opened() as db:
                fab = factory(db, root)
                linked = jobs(db, fab, 
                              f"state='{INSIDE}' and (onto is not null or worktree is null) or "
                              "state='done' and worktree is not null")
            leaving = bool(stop) or fab["state"] == "off"
            if linked and not leaving and time.monotonic() - fetched > FETCH or not fetched:
                fetch(root)
                fetched = time.monotonic()
            try:
                tick(fab, fab["state"] == "on" and not leaving)
            except Exception as error:  # noqa: BLE001 — one bad round must not end the factory
                print(f"{now()} {error!r}", file=sys.stderr, flush=True)
            if leaving:
                return 0
            time.sleep(1)


# --- what a person asks for -----------------------------------------------------------------------

def switch_on(root, parallel, base, args):
    if not git("rev-parse", "HEAD", cwd=root):
        raise Refused("the repository has no commit yet, a worktree cannot be made")
    if not shutil.which("claude"):
        raise Refused("there is no `claude` command in PATH")
    asked, base = base, base or default_base(root)
    with opened() as db:
        leaving = db.execute("select 1 from factory join project on project.id=project where root=? and "
                             "state='off'", (root,)).fetchone()
    if leaving:
        wait(lambda: not is_on(root), "it is still ending its tickets, try again in a while", 60)
    with opened() as db:
        db.execute("insert or ignore into project(root, name) values(?,?)", (root, Path(root).name))
        key = db.execute("select id from project where root=?", (root,)).fetchone()[0]
        old = db.execute("select * from factory where project=?", (key,)).fetchone()
        if (asked or not old) and not newest(root, base or ""):
            raise Refused(f"there is no branch {line(base)}, name one with --base")
        db.execute("insert or ignore into factory(project, state, base, parallel, args) "
                   "values(?,'on',?,?,?)",
                   (key, base, PARALLEL, json.dumps(["--permission-mode", "auto"])))
        db.execute("update factory set state='on' where project=?", (key,))
        if asked:
            db.execute("update factory set base=? where project=?", (base, key))
        if parallel:
            db.execute("update factory set parallel=? where project=?", (parallel, key))
        if args:
            db.execute("update factory set args=? where project=?", (json.dumps(args), key))
    if not is_on(root):
        with open(home(root) / "log", "ab") as log:
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "serve"], cwd=root,
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=environment(),
                             start_new_session=True)
        wait(lambda: is_on(root), "the factory did not start, see " + str(home(root) / "log"))


def wait(what, otherwise, seconds=20):
    until = time.monotonic() + seconds
    while not what():
        if time.monotonic() > until:
            raise Refused(otherwise)
        time.sleep(0.1)


def add(db, fab, texts, flags="", after=(), branch=None):
    """New tickets into Ready. Only keys are recognized, any other text is one task as it is."""
    made = []
    for text in texts:
        keys = [k for k in re.split(r"[\s,]+", text.strip()) if k]
        if not keys:
            raise Refused("an empty task")
        for task in keys if all(KEY.fullmatch(k) for k in keys) else [text.strip()]:
            ticket = task if KEY.fullmatch(task) else slug(task)
            if not ticket:
                raise Refused(f"no name can be made of {line(task)!r}")
            if jobs(db, fab, f"ticket=? and state in {OPEN}", ticket):
                raise Refused(f"{ticket} is in the factory already")
            db.execute("insert into job(project, ticket, task, flags, state, branch, created, updated) "
                       "values(?,?,?,?,'ready',?,?,?)",
                       (fab["project"], ticket, task, flags, branch, now(), now()))
            made.append(ticket)
    if branch and len(made) > 1:
        raise Refused("--branch belongs to one ticket")
    for ticket in made:
        if after:
            depend(db, fab, ticket, after)
    return made


def depend(db, fab, ticket, others):
    job = find(db, fab, ticket)
    if job["worktree"]:
        raise Refused(f"{ticket} has started, what it depends on cannot change any more")
    db.execute("delete from need where job=?", (job["id"],))
    for other in others:
        before = find(db, fab, other, closed=True)
        seen, queue = set(), [before["id"]]
        while queue:
            at = queue.pop()
            if at == job["id"]:
                raise Refused(f"{ticket} and {other} would wait for each other")
            if at not in seen:
                seen.add(at)
                queue += [r[0] for r in db.execute("select needs from need where job=?", (at,))]
        db.execute("insert or ignore into need values(?,?)", (job["id"], before["id"]))


def start(db, fab, tickets):
    """Lets tickets in, together with everything they wait for: alone they would wait for ever."""
    out = []
    queue = [find(db, fab, t) for t in tickets] if tickets else jobs(db, fab, "state='ready'")
    asked, seen = {j["id"] for j in queue}, set()
    while queue:
        job = queue.pop(0)
        if job["id"] in seen:
            continue
        seen.add(job["id"])
        if job["state"] in ("done", "dropped"):
            continue
        if job["state"] == INSIDE and job["id"] not in asked:
            continue
        if job["state"] == INSIDE and job["turn"] != "ended" and not job["error"]:
            raise Refused(f"{job['ticket']} is started already")
        # Started again by a person, it goes on even when it had its say.
        again = {"turn": "stopped"} if job["turn"] == "ended" else {}
        put(db, job, state=INSIDE, error=None, crashes=0, **again)
        out.append(job["ticket"] + ("" if job["id"] in asked else " (something waits for it)"))
        queue += [j for j in needs(db, job) if j["id"] not in asked or j["state"] == "ready"]
    return out


def abandon(db, run):
    if run and run["state"] not in ("done", "dropped"):
        runs.interrupt(db, run)
        runs.withdraw(db, run)
        runs.touch(db, run, state="dropped", finished=now())


def discard(db, fab, picked):
    for job in picked:
        if runs.alive(job["session"]) and not works(job):
            raise Refused(f"{job['ticket']} is open in a terminal, close that session first")
        for r in db.execute("select job.* from need join job on job.id=need.job where needs=? and "
                            f"job.state in {OPEN}", (job["id"],)).fetchall():
            db.execute("delete from need where job=? and needs=?", (r["id"], job["id"]))
            if r["id"] not in [j["id"] for j in picked]:
                put(db, r, state="ready")
                print(f"{r['ticket']} waited for it and is in Ready again")
        # A run begun by hand that the factory has not taken over yet stays with its person.
        abandon(db, run_of(db, fab, job) if job["worktree"] else None)
        put(db, job, state="dropped", error=None, worktree=job["worktree"] or "")


def describe(db, fab, job, working, on):
    if job["state"] == "done":
        return "running after it was done" if works(job) else f"FAILED · {job['error']}"
    if job["state"] != INSIDE:
        return job["state"]
    run = run_of(db, fab, job)
    step = run and runs.next_step(db, run)
    if job["turn"] == "running" and works(job):
        return "running" + (f" · {step}" if step else "")
    if job["error"]:
        return "FAILED · " + line(job["error"])[:200]
    if not on:
        return "stopped" + (f" · {step}" if step else "")
    reason = why_not(db, fab, job, working)
    if not reason:
        return "starting"
    kind, why = reason
    if kind == "person":
        asked = run and runs.open_question(db, run)
        return "NEEDS YOU · " + (f"question {asked['id']} · {line(asked['text'])[:200]}" if asked else last_line(why))
    return f"{kind} {why}"


def show(root):
    alive = is_on(root)
    with opened() as db:
        fab = factory(db, root)
        everyone = jobs(db, fab, "state in ('ready','inside') or "
                                 "state='done' and (error is not null or turn='running')")
        inside = [j for j in everyone if j["state"] == INSIDE]
        working = [j for j in everyone if j["turn"] == "running" and works(j)]
        on = alive and fab["state"] == "on"
        rows = [(j, describe(db, fab, j, working, on)) for j in everyone]
        state = "paused" if alive and fab["state"] == "paused" else "off" if not alive else \
            "running" if working else "needs you" if any("NEEDS" in t or "FAILED" in t for _, t in rows) \
            else "idle" if not inside else "waiting"
        lost = " (it ended by itself, `on` goes on)" if not alive and fab["state"] != "off" else ""
        print(f"factory of {line(fab['name'])}: {state}{lost} · base {line(fab['base'])} · "
              f"{len(working)} of {fab['parallel']} places")
        for name in ("ready", INSIDE, "done"):
            for job, text in rows:
                if job["state"] == name:
                    after = [o["ticket"] for o in needs(db, job)]
                    print(f"  {job['ticket']}: {text}" + (f" · after {', '.join(after)}" if after else ""))
        done = jobs(db, fab, "state='done'")
        behind = [j["id"] for j in done if moved(db, fab, j)]
        if done:
            print(f"done: {', '.join(j['ticket'] for j in done[-10:])}"
                  + (f" and {len(done) - 10} more" if len(done) > 10 else ""))
    # What is approved and waits to be merged. The later one of such a pair will need a person.
    for job in done:
        if job["id"] in behind:
            print(f"{job['ticket']} was built on something that has been merged or changed, `refresh` it")
    waiting = [j for j in done if j["worktree"] and j["id"] not in behind and
               commit_of(root, "refs/heads/" + j["branch"])]
    for n, one in enumerate(waiting):
        for other in waiting[n + 1:]:
            files = clash(root, one["branch"], other["branch"])
            if files:
                print(f"{one['ticket']} and {other['ticket']} will not merge together: {line(', '.join(files))}")
    return 0


def waiting(db, fab):
    """What is for the person, the longest waiting first: (job, open question or None, its words).
    A finished ticket is told once and waits for nothing."""
    out = []
    for job in jobs(db, fab, f"state in ('{INSIDE}','done')"):
        if job["turn"] == "running" and works(job):
            continue
        run = run_of(db, fab, job)
        if job["state"] == "done":
            kind, why = "done", job["error"] or job["said"] or ""
        else:
            kind, why = why_not(db, fab, job, ()) or ("", "")
        if kind not in ("person", "done"):
            continue
        asked = runs.open_question(db, run) if run and kind == "person" and not job["error"] else None
        key = f"question {asked['id']}" if asked else hashlib.sha256(f"{kind} {why}".encode()).hexdigest()
        new = not db.execute("select 1 from shown where job=? and what=?", (job["id"], key)).fetchone()
        if new or kind == "person":
            out.append((asked["asked"] if asked else job["updated"], job, asked, why, key, new))
    return [row[1:] for row in sorted(out, key=lambda row: row[0])]


def options(asked):
    return [str(o.get("label") if isinstance(o, dict) else o) for o in json.loads(asked["options"] or "[]")]


def questions(root, wait_for_new):
    """Everything that waits for the person in one place. With `wait_for_new` it returns when there
    is something that was not shown yet, so that a session can leave it running and be woken."""
    until = time.monotonic() + PATIENCE
    while True:
        alive = is_on(root)
        with opened() as db:
            fab = factory(db, root)
            found = waiting(db, fab)
            busy = alive and fab["state"] == "on" and any(
                j["turn"] == "running" or (why_not(db, fab, j, ()) or ("",))[0] != "person"
                for j in jobs(db, fab, f"state='{INSIDE}' or state='done' and turn='running'"))
            if not wait_for_new or any(new for *_, new in found) or not busy or time.monotonic() > until:
                db.executemany("insert or ignore into shown values(?,?)", [(j["id"], key) for j, _, _, key, _ in found])
                break
        time.sleep(2)
    for job, asked, why, _, new in found:
        mark_new = " · NEW" if new else ""
        if asked:
            run_step = f" · {asked['asked'][:16].replace('T', ' ')} UTC"
            print(f"question {asked['id']} · {job['ticket']}{run_step}{mark_new}\n  {line(asked['text'])}")
            for n, option in enumerate(options(asked), 1):
                print(f"  {n}. {line(option)}")
        elif job["state"] == "done":
            print(f"{job['ticket']} is done{mark_new}\n  {last_line(why)}")
        elif job["error"] or not job["said"]:
            print(f"{job['ticket']} cannot go on{mark_new}\n  {line(why)}\n  `start {job['ticket']}` tries again")
        else:
            print(f"{job['ticket']} waits without a recorded question{mark_new}\n  {last_line(why)}\n"
                  f"  `say {job['ticket']} \"…\"` replies")
    if not found:
        print("nothing waits for you")
    if not busy:
        print("nothing is running" + ("" if alive else ", the factory is off"))
    return 0


def last_line(text):
    return line((text.strip().splitlines() or [""])[-1])[:200]


def reply(db, fab, number, text, note):
    """Goes to the question the person saw, not to whatever the ticket asks by now. The factory
    records it itself: word for word, and before the agent has a chance to retell it."""
    row = db.execute("select decision.*, session, ticket from decision join run on run.id=run where "
                     "decision.id=? and project=? and kind='question'", (number, fab["project"])).fetchone()
    if not row:
        raise Refused(f"there is no question {number}")
    found = next((j for j, asked, *_ in waiting(db, fab) if asked and asked["id"] == number), None)
    if not found:
        raise Refused(f"question {number} of {row['ticket']} " + (
            f"has been answered: {line(row['answer'])}" if row["answered"] else
            "does not hold any more, see `questions`"))
    offered = options(row)
    if text.isdigit() and offered:
        if not 0 < int(text) <= len(offered):
            raise Refused(f"question {number} has options 1 to {len(offered)}")
        text = offered[int(text) - 1]
    text = text.strip() + (f" — {note.strip()}" if note and note.strip() else "")
    if not text:
        raise Refused("an empty answer")
    runs.answer(db, run_of(db, fab, found), text)
    tell(db, found, f"The person has answered your question \"{row['text']}\":\n\n{text}\n\n"
                    "(It is recorded already, do not run `answer`.)")
    put(db, found, crashes=0)
    print(f"{found['ticket']} goes on with: {line(text)}")


def read(root, ticket):
    with opened() as db:
        fab = factory(db, root)
        job = find(db, fab, ticket, closed=True)
        print(f"{job['ticket']} · {line(job['branch'] or 'no branch yet')} · "
              f"{line(job['worktree'] or 'no worktree yet')}")
        if job["error"]:
            print(f"failed: {line(job['error'])}")
        print("\n" + "".join(c for c in job["said"] or "nothing said yet" if c.isprintable() or c == "\n"))
        if job["worktree"] and job["session"]:
            print(f"\nto step in yourself: cd '{job['worktree']}' && claude --resume {job['session']}")
    return 0


def settle(root, what, otherwise):
    """With the factory off nobody else would carry it out."""
    with lock(root) as mine:
        if mine:
            with opened() as db:
                fab = factory(db, root)
            tick(fab, False)
    wait(what, otherwise, 40)


def gone(root, picked):
    with opened() as db:
        return not db.execute(f"select 1 from job where id in ({','.join('?' * len(picked))}) and "
                              "(worktree is not null or pid is not null)",
                              [j["id"] for j in picked]).fetchone()


def act(args, root):
    if args.command == "serve":
        return serve(root)
    if args.command == "on":
        switch_on(root, args.parallel, args.base, args.args)
        return show(root)
    if args.command == "status":
        return show(root)
    if args.command == "read":
        return read(root, args.ticket)
    if args.command == "questions":
        return questions(root, args.wait)
    if args.command == "refresh":
        with opened() as db:
            fab = factory(db, root)
            picked = [find(db, fab, t, closed=True) for t in args.tickets] or jobs(db, fab, "state='done'")
        failed = 0
        for job in picked:
            if job["state"] != "done":
                raise Refused(f"{job['ticket']} is not done; the ones inside are moved by themselves")
            if not job["worktree"]:
                continue
            try:
                print(f"{job['ticket']}: " + (
                    f"merged, its checks did not run again. To send it: git -C {shlex.quote(job['worktree'])} "
                    "push" if refresh(fab, job) else "nothing new"))
            except Refused as why:
                failed = 1
                print(f"{job['ticket']}: REFUSED: {why}")
        return failed
    with opened() as db:
        fab = factory(db, root)
        if args.command in ("off", "pause", "resume") and not getattr(args, "tickets", None):
            to = {"off": "off", "pause": "paused", "resume": "on"}[args.command]
            if args.command != "resume" or fab["state"] != "off":  # then it is switched on below
                db.execute("update factory set state=? where project=?", (to, fab["project"]))
        elif args.command == "pause":
            for ticket in args.tickets:
                job = find(db, fab, ticket)
                if job["state"] != INSIDE:
                    raise Refused(f"{ticket} is not running")
                put(db, job, state="ready")
        elif args.command in ("add", "start"):
            new = [t for t in args.tasks if not KEY.fullmatch(t.strip()) or
                   not jobs(db, fab, f"ticket=? and state in {OPEN}", t.strip())]
            old = [t.strip() for t in args.tasks if t not in new]
            if args.command == "add" and old:
                raise Refused(f"{', '.join(old)}: in the factory already")
            flags = " ".join(f"--{f}" for f in ("yolo", "fast", "full", "codex") if getattr(args, f))
            made = add(db, fab, new, flags, args.after, args.branch)
            for ticket in old:
                if args.after:
                    depend(db, fab, ticket, args.after)
                if args.branch or flags:
                    job = find(db, fab, ticket)
                    put(db, job, **({"branch": args.branch} if args.branch and not job["worktree"] else {}),
                        **({"flags": flags} if flags else {}))
            if args.command == "start":
                started = start(db, fab, made + old)
                print(f"started: {', '.join(started) or 'nothing, Ready is empty'}")
            else:
                print(f"in Ready: {', '.join(made)}")
        elif args.command == "needs":
            depend(db, fab, args.ticket, args.others)
        elif args.command == "answer":
            reply(db, fab, args.question, args.text, args.note)
        elif args.command == "say":
            job = find(db, fab, args.ticket, closed=True)
            if job["state"] == "done" and not job["worktree"]:
                raise Refused(f"{args.ticket} is merged and its worktree is gone")
            if job["state"] == "ready":
                raise Refused(f"{args.ticket} is not started")
            tell(db, job, args.text)
            if works(job):
                print(f"{args.ticket} is working, it gets this when its turn ends")
            put(db, job, error=None, crashes=0)
        elif args.command in ("discard", "empty"):
            picked = [find(db, fab, t) for t in args.tickets] if args.command == "discard" else \
                jobs(db, fab, f"state='{INSIDE}'")
            for job in picked:
                print(f"{job['ticket']}:" + "".join(f"\n  {w}: {p}" for w, p in remains(job)))
            if not picked:
                print("there is nothing inside")
                return 0
            if not args.yes:
                print("\nAll of this would be deleted for good. The task in its tracker and what was pushed stay. "
                      "Repeat with --yes")
                return 1
            discard(db, fab, picked)
    if args.command == "off":
        wait(lambda: not is_on(root), "it is still ending its tickets", 60)
    elif args.command == "resume" and (fab["state"] == "off" or not is_on(root)):
        switch_on(root, None, fab["base"], None)
    elif args.command in ("discard", "empty"):
        settle(root, lambda: gone(root, picked), "not everything is gone yet, see `status`")
        print("gone")
        return 0
    if args.command in ("start", "say", "answer") and not is_on(root):
        print("the factory is off, `on` lets it work")
    if args.command == "answer":
        return 0
    return show(root)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    on = commands.add_parser("on", help="switch the factory of this project on")
    on.add_argument("--parallel", type=int, help=f"tickets at once, {PARALLEL} at first")
    on.add_argument("--base", help="the branch tickets start from")
    on.add_argument("args", nargs="*", help="after --: what every `claude` gets, instead of "
                                            "`--permission-mode auto`")
    commands.add_parser("off", help="stop everything and end the program")
    commands.add_parser("serve")
    commands.add_parser("status")
    for name, about in (("add", "put tickets into Ready"), ("start", "let tickets in; without any, all of Ready")):
        adding = commands.add_parser(name, help=about)
        adding.add_argument("tasks", nargs="*" if name == "start" else "+", metavar="KEY or TASK")
        adding.add_argument("--after", nargs="+", default=[], metavar="KEY", help="starts when these are done")
        adding.add_argument("--branch", help="go on with this branch")
        for flag in ("yolo", "fast", "full", "codex"):
            adding.add_argument(f"--{flag}", action="store_true")
    needing = commands.add_parser("needs", help="what a ticket that has not started waits for")
    needing.add_argument("ticket")
    needing.add_argument("others", nargs="*")
    commands.add_parser("pause", help="stop tickets, or the whole factory").add_argument("tickets", nargs="*")
    commands.add_parser("resume", help="the whole factory works again")
    commands.add_parser("read", help="what a ticket said last").add_argument("ticket")
    asking = commands.add_parser("questions", help="everything that waits for you, in one place")
    asking.add_argument("--wait", action="store_true", help="return when there is something new")
    answering = commands.add_parser("answer", help="answer one of them")
    answering.add_argument("question", type=int, help="its number in `questions`")
    answering.add_argument("text", help="the number of an option, or your own words")
    answering.add_argument("note", nargs="?", help="something to add to the option")
    saying = commands.add_parser("say", help="tell a ticket something, or ask it back")
    saying.add_argument("ticket")
    saying.add_argument("text")
    commands.add_parser("refresh", help="merge what is new in the base branch into done tickets"
                        ).add_argument("tickets", nargs="*")
    for name in ("discard", "empty"):
        ending = commands.add_parser(name, help="delete the work on tickets" if name == "discard"
                                     else "the same with everything inside")
        if name == "discard":
            ending.add_argument("tickets", nargs="+")
        ending.add_argument("--yes", action="store_true")
    args = parser.parse_args(argv)
    if args.command != "serve" and argv is None:
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # `status | head` is no error
    try:
        return act(args, runs.place()[0])
    except Refused as why:
        print(f"REFUSED: {line(why)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
