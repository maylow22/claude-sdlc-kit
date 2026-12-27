"""The state of runs: SQLite outside git, written only by sdlc.py and the plugin's hook.

A conversation is a bad place for state: it dies with the session, and nothing outside can read
it. Here every attempt at a step has a row with its result, so a killed run can be picked up and a
step whose predecessor has no saved result is refused. claude-monitor only ever reads this file.
"""
import contextlib
import datetime
import json
import os
import socket
import sqlite3
import subprocess
from pathlib import Path

import content
import report

VERSION = 1
STEPS = ("requirements", "plan", "plan-review", "approval", "code", "e2e", "lint", "review", "docs",
         "security", "final", "consultation")
# Done by the main agent in one context. It never reports them: where one ends shows in what happens.
AUTHOR = ("requirements", "plan", "code", "consultation")
CHECKS = ("e2e", "lint", "review", "docs", "security")
OPTIONAL = CHECKS
FINISHED = ("done", "skipped")
ROUNDS = 2  # how many times one check may send the work back before a person decides
validate = None  # set by sdlc.py, which knows the format: why a run cannot be worked from
OPEN = "('running','waiting','interrupted')"

# Columns nobody fills yet (tokens, the fingerprints of the diff) are here so that BL-20 does not
# have to migrate every database: readers check user_version and refuse what they do not know.
SCHEMA = """
create table project(id integer primary key, root text not null unique, name text not null);
create table run(id integer primary key, project integer not null references project,
  ticket text not null, title text, state text not null, session text, worktree text not null,
  branch text, base_branch text, base_commit text, flags text, revision integer, approved_by text,
  cap integer, capped integer, created text not null, updated text not null, finished text);
create unique index one_open_run on run(project, ticket) where state in {open};
create unique index one_run_of_a_session on run(session) where state in {open};
create table attempt(id integer primary key, run integer not null references run,
  step text not null, round integer not null, state text not null, source text not null,
  verdict text, summary text, revision integer, return_to text, return_reason text,
  diff_before text, diff_after text, model text, tokens_in integer, tokens_out integer,
  cache_read integer, cache_write integer, started text not null, finished text);
create index attempt_run on attempt(run, step);
create table report(id integer primary key, attempt integer not null references attempt,
  agent text, type text not null, state text not null, result text, problem text,
  rejected integer not null default 0, transcript text, model text, tokens_in integer,
  tokens_out integer, cache_read integer, cache_write integer, started text not null,
  finished text);
create index report_agent on report(agent);
create table decision(id integer primary key, run integer not null references run,
  attempt integer references attempt, kind text not null, call text, text text not null,
  options text, answer text, answered_by text, revision integer, asked text not null,
  answered text, withdrawn text, seen integer not null default 0);
create table evidence(id integer primary key, run integer not null references run,
  attempt integer references attempt, command text not null, exit_code integer not null,
  seconds real not null, output text not null, scenarios text, diff text, finished text not null);
create table outcome(id integer primary key, run integer not null references run,
  phase text not null, scenario text not null, state text not null, reason text not null, note text,
  tests text, command text, extra text, digest text not null, revision integer,
  finished text not null);
create index outcome_run on outcome(run, phase, scenario);
create table spent(run integer not null references run, session text not null,
  tokens integer not null, primary key(run, session));
create table intent(session text primary key, args text not null, created text not null);
create table trial(id integer primary key, root text not null, commit_id text not null,
  kind text not null, prepare text not null, command text not null, exit_code integer not null,
  seconds real not null, output text not null, finished text not null);
create index trial_command on trial(root, command);
create table audit(id integer primary key, root text not null, commit_id text not null,
  result text not null, finished text not null);
""".replace("{open}", OPEN)


class Refused(Exception):
    """The state does not allow this; the message says what to do instead."""


def squash(text):
    return " ".join(text.split())


def line(text):
    """One printable line: the texts come from tickets, a terminal must not obey them."""
    return "".join(c for c in squash(str(text)) if c.isprintable())


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def config_dir():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def path():
    return Path(os.environ.get("SDLC_DB") or config_dir() / "sdlc" / "sdlc.sqlite3")


@contextlib.contextmanager
def opened(create=True):
    """One transaction. Yields None when there is no database and none is to be made."""
    file = path()
    if not create and not file.exists():
        yield None
        return
    file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not file.exists():
        # Outputs of commands end up here, so nobody else on the machine gets to read them.
        os.close(os.open(file, os.O_CREAT | os.O_RDWR, 0o600))
    db = sqlite3.connect(str(file), timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("pragma foreign_keys=on")
        db.execute("begin immediate")
        version = db.execute("pragma user_version").fetchone()[0]
        if version == 0:
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
            db.execute(f"pragma user_version={VERSION}")
        elif version != VERSION:
            raise Refused(f"{file} has schema {version}, this version of the plugin knows "
                          f"{VERSION}; update the plugin")
        yield db
        db.execute("commit")
    except BaseException:
        if db.in_transaction:
            db.execute("rollback")
        raise
    finally:
        db.close()


def git(*args, cwd=None):
    if cwd and not os.path.isdir(cwd):
        return None  # a worktree somebody deleted
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else None


def place(cwd=None):
    """(root of the project shared by its worktrees, this worktree)"""
    worktree = git("rev-parse", "--show-toplevel", cwd=cwd)
    common = git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=cwd)
    if not worktree or not common:
        raise Refused("not inside a git repository")
    return (common[:-5] if common.endswith("/.git") else common), worktree


def session():
    return os.environ.get("CLAUDE_CODE_SESSION_ID") or None


def alive(sid):
    """Does a process hold this session? A killed one leaves its file behind, not its socket."""
    if not sid:
        return False
    for file in (config_dir() / "sessions").glob("*.json"):
        try:
            entry = json.loads(file.read_text(encoding="utf-8"))
            if entry.get("sessionId") != sid:
                continue
            if entry.get("messagingSocketPath"):
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                    probe.settimeout(1)
                    probe.connect(entry["messagingSocketPath"])
            else:
                os.kill(int(entry["pid"]), 0)
            return True
        except PermissionError:  # it exists, we just may not talk to it
            return True
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return False


def touch(db, run, **fields):
    fields["updated"] = now()
    db.execute(f"update run set {', '.join(k + '=?' for k in fields)} where id=?",
               (*fields.values(), run["id"]))


def by_session(db, sid):
    return sid and db.execute(
        f"select * from run where session=? and state in {OPEN}", (sid,)).fetchone()


def by_ticket(db, root, ticket):
    return db.execute(
        f"select run.* from run join project on project.id=run.project where root=? and ticket=? "
        f"and state in {OPEN}", (root, ticket)).fetchone()


def current(db, ticket=None):
    """The open run a command is about; a run held by another living session is not ours."""
    root, worktree = place()
    if ticket:
        run = by_ticket(db, root, ticket)
    else:
        run = by_session(db, session())
        if not run:
            found = db.execute(f"select * from run where worktree=? and state in {OPEN}",
                               (worktree,)).fetchall()
            run = found[0] if len(found) == 1 else None
    if not run:
        raise Refused("no open run here; begin with `sdlc.py start <ticket>`")
    return run


def mine(db, ticket=None):
    run = current(db, ticket)
    if run["session"] != session():
        raise Refused(f"{run['ticket']} belongs to another session; take it over with "
                      f"`sdlc.py resume {run['ticket']}`")
    return run


def latest(db, run, step):
    return db.execute("select * from attempt where run=? and step=? order by id desc limit 1",
                      (run["id"], step)).fetchone()


def interrupt(db, run, step=None):
    """What runs has nobody left to finish it. The rows stay: an attempt is never rewritten."""
    where, args = "run=? and state='running'", [run["id"]]
    if step:
        where, args = where + " and step=?", args + [step]
    ids = [r["id"] for r in db.execute(f"select id from attempt where {where}", args)]
    for attempt in ids:
        db.execute("update report set state='interrupted', finished=? "
                   "where attempt=? and state='running'", (now(), attempt))
        db.execute("update attempt set state='interrupted', finished=? where id=?", (now(), attempt))
    return len(ids)


def carry_on(db, run):
    """What the author had open is still the same work after a restart; only a check starts anew."""
    last = db.execute("select * from attempt where run=? and state!='skipped' order by id desc "
                      "limit 1", (run["id"],)).fetchone()
    if last["state"] == "interrupted" and last["step"] in AUTHOR:
        db.execute("update attempt set state='running', finished=null where id=?", (last["id"],))


def add_attempt(db, run, step, source, state="running", **fields):
    rounds = db.execute("select count(*) from attempt where run=? and step=? and state!='skipped'",
                        (run["id"], step)).fetchone()[0]
    fields = {"run": run["id"], "step": step, "source": source, "state": state,
              "round": rounds + 1, "revision": run["revision"], "started": now(), **fields}
    if "diff_before" not in fields:
        fields["diff_before"] = content.tree(run["worktree"])
    if state != "running":
        fields.update(finished=now(), diff_after=fields["diff_before"])
    cursor = db.execute(f"insert into attempt({', '.join(fields)}) "
                        f"values({', '.join('?' * len(fields))})", tuple(fields.values()))
    return cursor.lastrowid


def end(db, run, attempt, verdict, summary, state="done"):
    db.execute("update attempt set state=?, verdict=?, summary=?, diff_after=?, finished=? where id=?",
               (state, verdict, summary, content.tree(run["worktree"]), now(), attempt))


def outdated(db, run, current=None):
    """Steps that have not seen what is there now: something changed after them, made by a step
    before them. A change nobody announced (by hand, by a merge) counts as one of the code."""
    code = STEPS.index("code")
    rows = db.execute("select * from attempt where run=? and diff_before is not null order by id",
                      (run["id"],)).fetchall()
    changes, last = [], None  # (after which attempt, the rank of who made it)
    for row in rows:
        if last and row["diff_before"] != last:
            changes.append((row["id"] - 1, code))
        last = row["diff_before"]
        if row["diff_after"] and row["state"] != "running":
            if row["diff_after"] != row["diff_before"]:
                changes.append((row["id"], STEPS.index(row["step"])))
            last = row["diff_after"]
    if rows and rows[-1]["state"] != "running":
        current = current or content.tree(run["worktree"])
        if current and current != last:
            changes.append((rows[-1]["id"], code))
    out = []
    for rank in range(code + 1, len(STEPS)):
        seen = latest(db, run, STEPS[rank])
        # An attempt's own changes have its own ID and its own rank, so they never count against it.
        if seen and seen["state"] != "skipped" and any(
                at >= seen["id"] and who < rank for at, who in changes):
            out.append(STEPS[rank])
    return out


def decided(db, run, attempt):
    """Did the user answer a question asked after this attempt? One that came up while
    a step was being worked on is about that step and decides nothing about the run."""
    return db.execute("select 1 from decision left join attempt on attempt.id=attempt where "
                      "decision.run=? and kind='question' and answered_by='user' and seen>=? and "
                      "(attempt is null or step='consultation')",
                      (run["id"], attempt)).fetchone() is not None


def may_return(db, run, back):
    """Automatic rounds end by themselves only when somebody counts them."""
    if back["step"] == "consultation":  # that is the user speaking
        return
    earlier = [a for a in db.execute(
        "select * from attempt where run=? and step=? and return_to is not null and id<? "
        "order by id desc", (run["id"], back["step"], back["id"]))
        if not decided(db, run, a["id"]) and not db.execute(
            "select 1 from attempt where run=? and step='consultation' and return_to is not null "
            "and id>?", (run["id"], a["id"])).fetchone()]
    if decided(db, run, back["id"]) or not earlier:
        return
    ask_them = ("Ask the user: one more round, or leave the finding and write it into the summary? "
                "Their answer opens the way")
    if len(earlier) >= ROUNDS:
        raise Refused(f"{run['ticket']}: {back['step']} has sent the work back {len(earlier)} times "
                      f"already. {ask_them}")
    same = report.repeated(findings(db, earlier[0]), findings(db, back))
    if same:
        raise Refused(f"{run['ticket']}: {back['step']} found the same thing again after it was "
                      f"fixed: {same}. {ask_them}")


def findings(db, attempt, all_of_them=False):
    """The findings of a check, the serious ones or all."""
    out = []
    for r in db.execute("select type, result from report where attempt=? and result is not null",
                        (attempt["id"],)):
        if r["type"] in report.AGENTS:
            serious = report.AGENTS[r["type"]][2]
            out += [f for f in json.loads(r["result"]).get("findings", [])
                    if all_of_them or f["severity"] in serious]
    return out


def open_question(db, run):
    return db.execute("select * from decision where run=? and answered is null and withdrawn is "
                      "null order by id desc limit 1", (run["id"],)).fetchone()


def need_answer(db, run, attempt):
    """An agent that ended with a question goes on only with the user's answer. The open question
    can be its own, or the dialog the main agent opened over it."""
    asked = attempt and attempt["state"] == "question" and open_question(db, run)
    if asked:
        raise Refused(f"{run['ticket']}: {attempt['step']} waits for the user's answer to "
                      f"\"{asked['text']}\". Ask them, never answer it yourself. A dialog records "
                      f"the answer on its own, one given in plain text you record with "
                      f"`sdlc.py answer \"<reply>\"`")


def withdraw(db, run):
    """A dialog closed without an answer sends no event; the next move is what tells."""
    db.execute("update decision set withdrawn=? where run=? and answered is null "
               "and withdrawn is null", (now(), run["id"]))


def doing(db, run):
    """The step of the author that is open now."""
    return db.execute("select * from attempt where run=? and state='running' and step in "
                      f"({','.join('?' * len(AUTHOR))})", (run["id"], *AUTHOR)).fetchone()


def hold(run, approved):
    problems = validate(run, approved)
    if problems:
        raise Refused(f"{run['ticket']}: the requirements do not hold: {'; '.join(problems)}")


def planned(db, run):
    """The requirements are complete once they are valid; from then on the plan is being written."""
    now_doing = doing(db, run)
    if now_doing and now_doing["step"] == "requirements" and not validate(run, False):
        end(db, run, now_doing["id"], None, None)
        add_attempt(db, run, "plan", "hook")


def changed(db, run, before_it=False):
    """Opens another round of the code when somebody changes the product after it was handed over.
    `before_it`: the change is about to happen, otherwise it is looked for in the content.
    Returns the files when it found one there."""
    busy = db.execute("select * from attempt where run=? and state='running'",
                      (run["id"],)).fetchone()
    if busy and busy["step"] != "consultation":
        return
    if not latest(db, run, "code"):
        return
    last = db.execute("select * from attempt where run=? and diff_before is not null "
                      "order by id desc limit 1", (run["id"],)).fetchone()
    known = last["diff_after"] or last["diff_before"]
    current = None if before_it else content.tree(run["worktree"])
    if not before_it and current in (known, None):
        return
    if busy:
        end(db, run, busy["id"], None, busy["summary"])
    back = db.execute("select * from attempt where run=? and state!='skipped' and step!='approval' "
                      "order by id desc limit 1", (run["id"],)).fetchone()
    if back["state"] == "done" and STEPS.index(back["step"]) > STEPS.index("code"):
        may_return(db, run, back)
        found = findings(db, back, True)
        reason = f"{found[0]['where']} — {found[0]['what']}" if found else \
            "the user's comment" if back["step"] == "consultation" else f"a change after {back['step']}"
        db.execute("update attempt set return_to='code', return_reason=? where id=?",
                   (reason, back["id"]))
    withdraw(db, run)
    touch(db, run, state="running")
    add_attempt(db, run, "code", "hook", diff_before=known)
    return current and (git("diff", "--name-only", known, current, cwd=run["worktree"]) or
                        "").splitlines()


def handed_over(db, run, step):
    """The author is done with a step when the next one, somebody else's, starts."""
    if step == "plan-review":
        planned(db, run)
        now_doing = doing(db, run)
        if now_doing and now_doing["step"] == "requirements":
            hold(run, False)
        if now_doing and now_doing["step"] == "plan":
            end(db, run, now_doing["id"], None, None)
    elif STEPS.index(step) > STEPS.index("code"):
        changed(db, run)
        now_doing = doing(db, run)
        if now_doing and now_doing["step"] == "code":
            hold(run, True)
            end(db, run, now_doing["id"], None, None)


def consult(db, run):
    """The turn ended and everything has run: what comes now is up to the user."""
    last, held = latest(db, run, "final"), latest(db, run, "consultation")
    if last and last["state"] == "done" and (not held or held["id"] < last["id"]) and not db.execute(
            "select 1 from attempt where run=? and (state='running' or id>?)",
            (run["id"], last["id"])).fetchone() and not set(outdated(db, run)) - {"consultation"}:
        add_attempt(db, run, "consultation", "hook")


def begin(db, run, step, source):
    """Opens an attempt, or refuses with the reason."""
    handed_over(db, run, step)
    running = db.execute("select * from attempt where run=? and state='running'",
                         (run["id"],)).fetchall()
    for other in running:
        if other["step"] == step:
            return other["id"], False
        raise Refused(f"{run['ticket']}: step {other['step']} is still running. When nobody works "
                      f"on it any more: `sdlc.py step interrupt {other['step']}`")
    need_answer(db, run, latest(db, run, step))
    old = outdated(db, run) if STEPS.index(step) > STEPS.index("code") else ()
    for previous in STEPS[:STEPS.index(step)]:
        last = latest(db, run, previous)
        if not last or last["state"] not in FINISHED:
            what = f"ended as {last['state']}" if last else "has not run"
            hint = " or was dropped at the approval" if previous in OPTIONAL else ""
            raise Refused(f"{run['ticket']}: step {step} cannot start, step {previous} {what}. "
                          f"It starts once {previous} has a saved result{hint}.")
        if previous in old:
            raise Refused(f"{run['ticket']}: step {step} cannot start, something has changed since "
                          f"{previous} ran. Run {previous} again first")
    withdraw(db, run)
    touch(db, run, state="running")
    return add_attempt(db, run, step, source), True


def settle(db, run, attempt):
    """A step that several agents worked on ends with the last of them."""
    reports = db.execute("select * from report where attempt=?", (attempt,)).fetchall()
    states = [r["state"] for r in reports]
    if not reports or "running" in states:
        return
    state = next((s for s in ("failed", "interrupted", "question") if s in states), "done")
    results = [json.loads(r["result"]) for r in reports if r["result"]]
    end(db, run, attempt, report.worst([r["verdict"] for r in results if r.get("verdict")]),
        " · ".join(r["summary"] for r in results) or None, state)


def intend(db, sid, args):
    """The user asked for a ticket. Until its run is open, there is nothing to hold steps against."""
    db.execute("insert or replace into intent values(?,?,?)", (sid, args, now()))


def intended(db, sid):
    return sid and db.execute("select * from intent where session=?", (sid,)).fetchone()


def fulfil(db):
    return db.execute("delete from intent where session=?", (session(),)).rowcount


def start(db, ticket, title, base, flags):
    root, worktree = place()
    db.execute("insert or ignore into project(root, name) values(?,?)", (root, Path(root).name))
    run = by_ticket(db, root, ticket)
    if run:
        raise Refused(f"{ticket} already has an unfinished run in {run['worktree']}: "
                      f"`sdlc.py resume {ticket}` continues it, `sdlc.py drop {ticket}` ends it")
    other = by_session(db, session())
    if other:  # its state stays, only this session stops answering for it
        interrupt(db, other)
        touch(db, other, session=None, state="interrupted")
    project = db.execute("select id from project where root=?", (root,)).fetchone()["id"]
    base_commit = base and (git("merge-base", base, "HEAD") or
                            git("merge-base", f"origin/{base}", "HEAD"))
    cursor = db.execute(
        "insert into run(project, ticket, title, state, session, worktree, branch, base_branch, "
        "base_commit, flags, created, updated) values(?,?,?,'running',?,?,?,?,?,?,?,?)",
        (project, ticket, title, session(), worktree, git("branch", "--show-current"), base,
         base_commit, flags, now(), now()))
    run = db.execute("select * from run where id=?", (cursor.lastrowid,)).fetchone()
    fulfil(db)
    add_attempt(db, run, "requirements", "agent")
    return run, other


def take(db, ticket, verb):
    root, _ = place()
    run = by_ticket(db, root, ticket)
    if not run:
        raise Refused(f"{ticket} has no unfinished run in this project")
    if run["session"] != session() and alive(run["session"]):
        raise Refused(f"cannot {verb} {ticket}: another session is working on it in "
                      f"{run['worktree']}")
    return run


def resume(db, ticket):
    run = take(db, ticket, "resume")
    _, worktree = place()
    if worktree != run["worktree"] and os.path.isdir(run["worktree"]):
        raise Refused(f"{ticket} is worked on in {run['worktree']}, resume it from there")
    branch = git("branch", "--show-current")
    if branch != run["branch"]:
        raise Refused(f"{ticket} is on the branch {run['branch']}, this checkout is on {branch}")
    other = by_session(db, session())
    if other and other["id"] != run["id"]:
        interrupt(db, other)
        touch(db, other, session=None, state="interrupted")
    interrupt(db, run)
    carry_on(db, run)
    fulfil(db)
    touch(db, run, session=session(), worktree=worktree,
          state="waiting" if open_question(db, run) else "running")


def drop(db, ticket):
    run = take(db, ticket, "drop")
    interrupt(db, run)
    withdraw(db, run)
    touch(db, run, state="dropped", finished=now())


def finish(db, check):
    run = mine(db)
    if not run["session"]:
        consult(db, run)  # no hook saw the turn end (Codex)
    held = doing(db, run)
    if held and held["step"] == "consultation":
        end(db, run, held["id"], None, held["summary"])
    last = latest(db, run, "consultation")
    if not last or last["state"] != "done":
        raise Refused(f"{run['ticket']}: the user has not seen the result yet. The consultation "
                      "starts when your turn ends after the final run")
    busy = db.execute("select step from attempt where run=? and state='running'",
                      (run["id"],)).fetchone()
    if busy:
        raise Refused(f"{run['ticket']}: step {busy['step']} is still running")
    problems = check(db, run)
    if problems:
        raise Refused(f"{run['ticket']} is not proven: {'; '.join(problems)}. The user can end it "
                      f"without that by `sdlc.py drop {run['ticket']}`")
    withdraw(db, run)
    touch(db, run, state="done", finished=now())
    return run


def step_start(db, step):
    """Only where no hook sees the agents (Codex): there a check is reported by the main agent."""
    run = mine(db)
    if step not in report.STEP_AGENT:
        raise Refused(f"step {step} is recorded by itself, there is nothing to report")
    if run["session"]:
        raise Refused(f"step {step} is recorded by the hook when its agent starts; launch the agent")
    if not begin(db, run, step, "agent")[1]:
        raise Refused(f"step {step} is already running; end it with `sdlc.py step end {step}`")


def step_end(db, step, message):
    run = mine(db)
    attempt = latest(db, run, step)
    if step not in report.STEP_AGENT or run["session"]:
        raise Refused(f"step {step} is not yours to end, its result is saved by the tool")
    if not attempt or attempt["state"] != "running":
        raise Refused(f"step {step} is not running")
    agent = report.STEP_AGENT[step]
    result, why = report.parse(agent, message, run["worktree"])
    if why:
        raise Refused(f"the report of {step} was not saved: {why}. Expected: {report.shape(agent)}")
    db.execute("insert into report(attempt, type, state, result, started, finished) "
               "values(?,?,?,?,?,?)", (attempt["id"], agent, result["status"],
                                      json.dumps(result, ensure_ascii=False), attempt["started"],
                                      now()))
    settle(db, run, attempt["id"])
    touch(db, run)


def skip(db, run, step, reason, by_user=False):
    if step not in OPTIONAL:
        raise Refused(f"step {step} always runs")
    if not reason.strip():
        raise Refused(f"dropping {step} needs a reason")
    if step == "security" and run["approved_by"] != "user":
        raise Refused("only the user can drop the security review")
    last = latest(db, run, step)
    if last and last["state"] == "running":
        raise Refused(f"step {step} is running")
    if last and last["state"] == "done" and not by_user:
        raise Refused(f"step {step} has run in this ticket, so it has to see the change too; "
                      "run it again")
    add_attempt(db, run, step, "agent", "skipped", summary=reason)


def approved(db, run, who, revision, skips):
    """The gate of step 3: what was approved, by whom, and which steps are dropped with it."""
    last = latest(db, run, "plan-review")
    if not last or last["state"] != "done":
        raise Refused(f"{run['ticket']}: the plan has no saved review yet")
    touch(db, run, revision=revision, approved_by=who, state="running")
    run = db.execute("select * from run where id=?", (run["id"],)).fetchone()
    attempt = add_attempt(db, run, "approval", "tool", "done", summary=f"approved by {who}")
    withdraw(db, run)
    db.execute("insert into decision(run, attempt, kind, text, answer, answered_by, revision, "
               "asked, answered) values(?,?,'approval','requirements, plan and steps',"
               "'approved',?,?,?,?)", (run["id"], attempt, who, revision, now(), now()))
    for step, reason in skips:
        skip(db, run, step, reason, who == "user")
    if not latest(db, run, "code"):
        add_attempt(db, run, "code", "tool")


def seen(db, run):
    return db.execute("select coalesce(max(id), 0) from attempt where run=?",
                      (run["id"],)).fetchone()[0]


def ask(db, run, text, options, call=None):
    withdraw(db, run)
    attempt = db.execute("select id from attempt where run=? and state in ('running','question') "
                         "order by id desc limit 1", (run["id"],)).fetchone()
    db.execute("insert into decision(run, attempt, kind, call, text, options, asked, seen) "
               "values(?,?,'question',?,?,?,?,?)",
               (run["id"], attempt and attempt["id"], call, text,
                json.dumps(options, ensure_ascii=False), now(), seen(db, run)))
    touch(db, run, state="waiting")


def answer(db, run, text, who="user", call=None, question=None):
    where, args = "run=? and answered is null and withdrawn is null", [run["id"]]
    for column, value in (("call", call), ("text", question)):
        if value:
            where, args = f"{where} and {column}=?", args + [value]
    row = db.execute(f"select id from decision where {where} order by id desc limit 1",
                     args).fetchone()
    if not row:
        raise Refused("there is no open question")
    db.execute("update decision set answer=?, answered_by=?, answered=? where id=?",
               (text, who, now(), row["id"]))
    touch(db, run, state="running")


def next_step(db, run):
    old = outdated(db, run)
    for step in STEPS:
        last = latest(db, run, step)
        if not last or last["state"] not in FINISHED or step in old:
            return step
    return None
