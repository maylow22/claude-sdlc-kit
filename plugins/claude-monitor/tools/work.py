"""The tickets the `feature` plugin is working on, read out of its state database.

That database belongs to the `feature` plugin: only its `sdlc.py` and its hook ever write there.
This side opens it read-only, for as long as one read takes, and refuses a schema it does not
know - a guess at what a new column means would be shown as a fact.

The database cannot tell on its own whether a run is still being worked on: a killed session never
gets to write that it ended. So the caller hands in what it knows about sessions, and a run whose
session is gone is reported as interrupted whatever its row says.
"""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
from pathlib import Path
from urllib.parse import quote

SCHEMA = 1
# The order and the meaning of the steps are the plugin's (`state.py` there). They are repeated
# because the two plugins are installed separately and neither may import the other.
STEPS = ("requirements", "plan", "plan-review", "approval", "code", "e2e", "lint", "review", "docs",
         "security", "final", "consultation")
CHECKS = STEPS[STEPS.index("code") + 1:]
FINISHED = ("done", "skipped")
CLOSED = ("done", "dropped")
LOG_MAX = 200
CLOSED_MAX = 1000
OUTPUT_MAX = 6000  # the end of a test run is where it says what failed


class Unreadable(Exception):
    """The database is there and cannot be used; the message is for the page."""


def path() -> Path:
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return Path(os.environ.get("SDLC_DB") or base / "sdlc" / "sdlc.sqlite3")


@contextlib.contextmanager
def opened():
    """The database, or None when no run was ever recorded on this machine."""
    file = path()
    if not file.exists():
        yield None
        return
    db = None
    try:
        # `mode=ro` rather than a promise: whatever this file grows into, it cannot write
        db = sqlite3.connect(f"file:{quote(str(file))}?mode=ro", uri=True, timeout=2)
        db.row_factory = sqlite3.Row
        version = db.execute("pragma user_version").fetchone()[0]
        if version == 0:  # made a moment ago, its tables are still being written
            yield None
            return
        if version != SCHEMA:
            raise Unreadable(f"The run database has schema {version} and this Claudemon reads "
                             f"{SCHEMA}. Update the claude-monitor plugin.")
        # one snapshot: a ticket must not move between the query for it and for its steps
        db.execute("begin")
        yield db
    except sqlite3.Error as error:
        raise Unreadable(f"The run database cannot be read: {error}") from error
    finally:
        if db:
            db.close()


def loads(text, default):
    try:
        value = json.loads(text) if text else default
    except ValueError:
        return default
    return value if isinstance(value, type(default)) else default


def count() -> int:
    """How many runs there are to show - decides whether the page offers the view at all. An
    unreadable database counts as one, because the view is where the reason is given."""
    try:
        with opened() as db:
            return db.execute("select count(*) from run").fetchone()[0] if db else 0
    except Unreadable:
        return 1


def latest(attempts) -> dict:
    out = {}
    for a in attempts:
        out[a["step"]] = a
    return out


def outdated(attempts, last: dict) -> list[str]:
    """Steps whose result is about something that has changed since: made by a step before them, or
    by hand, which counts as code. `outdated` in state.py of the feature plugin decides the same;
    only the content right now is not known here."""
    code, changes, content = STEPS.index("code"), [], None
    for a in sorted(attempts, key=lambda a: a["id"]):
        if not a["diff_before"]:
            continue
        if content and a["diff_before"] != content:
            changes.append((a["id"] - 1, code))
        content = a["diff_before"]
        if a["diff_after"] and a["state"] != "running":
            if a["diff_after"] != content:
                changes.append((a["id"], STEPS.index(a["step"])))
            content = a["diff_after"]
    return [s for s in CHECKS if s in last and last[s]["state"] != "skipped"
            and any(at >= last[s]["id"] and who < STEPS.index(s) for at, who in changes)]


def where(attempts, last: dict) -> str | None:
    """The step a run is at: the one being worked on, else the first one without a result."""
    if attempts and attempts[-1]["state"] not in FINISHED:
        return attempts[-1]["step"]
    old = outdated(attempts, last)
    return next((s for s in STEPS if s not in last or last[s]["state"] not in FINISHED
                 or s in old), None)


def shown_state(run, session: dict | None) -> str:
    """run | ask | idle | interrupted | done | dropped - what the page paints."""
    if run["state"] in CLOSED:
        return run["state"]
    if run["state"] == "interrupted" or not session:
        return "interrupted"
    if run["state"] == "waiting" or session.get("attention"):
        return "ask"
    return "run" if session.get("working") else "idle"


def question(db, run) -> dict | None:
    row = db.execute("select * from decision where run=? and answered is null and withdrawn is null "
                     "order by id desc limit 1", (run["id"],)).fetchone()
    if not row or run["state"] in CLOSED:
        return None
    return {"text": row["text"], "options": [o for o in map(label, filter(None, loads(row["options"], []))) if o],
            "asked": row["asked"]}


def label(option) -> str:
    """An option is a string from an agent's report, or an object from the question dialog."""
    if isinstance(option, dict):
        name, about = option.get("label"), option.get("description")
        return " - ".join(str(t) for t in (name, about) if t)
    return str(option)


def head(db, run, session_of) -> dict:
    attempts = db.execute("select id, step, round, state, diff_before, diff_after from attempt where run=? order by id",
                          (run["id"],)).fetchall()
    last = latest(attempts)
    old = outdated(attempts, last)
    session = session_of(run["session"]) if run["session"] and run["state"] not in CLOSED else None
    state = shown_state(run, session)
    step = None if run["state"] in CLOSED else where(attempts, last)
    rounds = [a["round"] for a in attempts if a["step"] == step and a["state"] != "skipped"]
    asked = question(db, run)
    if state == "ask" and not asked:  # the session wants something the run knows nothing about
        a = session["attention"]
        if a:
            asked = {"text": a.get("detail") or a.get("label") or "", "options": [], "asked": None}
    return {
        "id": run["id"], "ticket": run["ticket"], "title": run["title"], "state": state,
        "step": step, "round": rounds[-1] if rounds else 1,
        "done": sum(1 for s, a in last.items() if a["state"] in FINISHED and s not in old),
        "steps": len(STEPS), "question": asked, "branch": run["branch"],
        "worktree": run["worktree"], "flags": run["flags"], "approvedBy": run["approved_by"],
        "created": run["created"], "updated": run["updated"], "finished": run["finished"],
        "session": {k: session.get(k) for k in ("pid", "cwd", "host")} if session else None,
    }


def log(db, project: int) -> list[dict]:
    """What happened in a project, newest first. Rows are cut per table before they are put
    together, so the last LOG_MAX events are always among them."""
    def rows(sql):
        return db.execute(f"{sql} limit {LOG_MAX}", (project,)).fetchall()

    out = []
    for r in rows("select run.ticket, run.id run, run.state, run.created, run.finished from run "
                  "where project=? order by run.updated desc"):
        out.append({"at": r["created"], "run": r["run"], "ticket": r["ticket"], "kind": "start",
                    "step": None, "text": "started", "seq": 0})
        if r["finished"]:
            out.append({"at": r["finished"], "run": r["run"], "ticket": r["ticket"],
                        "kind": r["state"], "step": None, "text": r["state"], "seq": 1 << 60})
    for r in rows("select a.*, run.ticket from attempt a join run on run.id=a.run "
                  "where project=? and a.finished is not null order by a.finished desc, a.id desc"):
        out.append({"at": r["finished"], "run": r["run"], "ticket": r["ticket"],
                    "kind": r["state"], "step": r["step"], "round": r["round"],
                    "verdict": r["verdict"], "text": r["summary"] or "", "seq": r["id"]})
        if r["return_to"]:
            out.append({"at": r["finished"], "run": r["run"], "ticket": r["ticket"],
                        "kind": "return", "step": r["step"], "to": r["return_to"],
                        "text": r["return_reason"] or "", "seq": r["id"] + .5})
    for r in rows("select d.*, run.ticket from decision d join run on run.id=d.run "
                  "where project=? and d.kind='question' and withdrawn is null order by d.id desc"):
        out.append({"at": r["asked"], "run": r["run"], "ticket": r["ticket"], "kind": "asked",
                    "step": None, "text": r["text"], "seq": (r["attempt"] or 0) - .5})
        if r["answered"]:
            out.append({"at": r["answered"], "run": r["run"], "ticket": r["ticket"],
                        "kind": "answered", "step": None, "text": r["answer"] or "",
                        "seq": (r["attempt"] or 0) - .4})
    # times are whole seconds and several things share one; `seq` keeps them in the right order
    out.sort(key=lambda e: (e["at"], e["seq"]), reverse=True)
    for e in out:
        del e["seq"]
    return out[:LOG_MAX]


def overview(session_of) -> dict:
    """Every project with a run. `session_of(id)` answers None for a session that is gone, else
    {working, attention, pid, cwd, host}."""
    try:
        with opened() as db:
            projects = []
            for p in db.execute("select * from project").fetchall() if db else []:
                runs = db.execute("select * from run where project=? and state not in "
                                  "('done','dropped') order by id", (p["id"],)).fetchall()
                closed = db.execute(
                    "select id, ticket, title, state, finished from run where project=? and state "
                    f"in ('done','dropped') order by finished desc limit {CLOSED_MAX}",
                    (p["id"],)).fetchall()
                if runs or closed:
                    projects.append({"root": p["root"], "name": p["name"],
                                     "runs": [head(db, r, session_of) for r in runs],
                                     "closed": [dict(r) for r in closed], "log": log(db, p["id"])})
            return {"projects": sorted(projects, key=lambda p: p["name"]), "problem": None}
    except Unreadable as error:
        return {"projects": [], "problem": str(error)}


def tokens(row) -> dict | None:
    """None when nobody measured it, which the page has to tell apart from zero."""
    names = ("tokens_in", "tokens_out", "cache_read", "cache_write")
    if all(row[k] is None for k in names):
        return None
    return {k: row[k] or 0 for k in names}


def detail(run_id: int, session_of) -> dict | None:
    """One run with everything its steps left behind; None when there is no such run."""
    try:
        with opened() as db:
            run = db.execute("select * from run where id=?", (run_id,)).fetchone() if db else None
            if not run:
                return None
            out = head(db, run, session_of)
            attempts = db.execute("select * from attempt where run=? order by id",
                                  (run_id,)).fetchall()
            reports: dict[int, list] = {}
            for r in db.execute("select report.* from report join attempt on attempt.id=attempt "
                                "where run=? order by report.id", (run_id,)):
                reports.setdefault(r["attempt"], []).append({
                    "type": r["type"].split(":")[-1], "state": r["state"],
                    "result": loads(r["result"], {}), "problem": r["problem"],
                    "rejected": r["rejected"], "model": r["model"], "tokens": tokens(r)})
            evidence: dict[int | None, list] = {}
            for e in db.execute("select * from evidence where run=? order by id", (run_id,)):
                evidence.setdefault(e["attempt"], []).append({
                    "command": e["command"], "exit": e["exit_code"], "seconds": e["seconds"],
                    "output": e["output"][-OUTPUT_MAX:], "scenarios": loads(e["scenarios"], []),
                    "at": e["finished"]})
            old = outdated(attempts, latest(attempts))
            gone = out["state"] == "interrupted"
            steps = []
            for name in STEPS:
                tries = [{
                    "round": a["round"], "verdict": a["verdict"], "summary": a["summary"],
                    # nobody is left to end what a dead session was doing
                    "state": "interrupted" if gone and a["state"] == "running" else a["state"],
                    "returnTo": a["return_to"], "returnReason": a["return_reason"],
                    "started": a["started"], "finished": a["finished"], "tokens": tokens(a),
                    "reports": reports.get(a["id"], []), "evidence": evidence.get(a["id"], []),
                } for a in attempts if a["step"] == name]
                steps.append({"step": name, "outdated": name in old, "attempts": tries})
            out["list"] = steps
            out["evidence"] = evidence.get(None, [])  # a test run outside any step
            out["decisions"] = [
                {"kind": d["kind"], "text": d["text"], "answer": d["answer"],
                 "by": d["answered_by"], "asked": d["asked"], "answered": d["answered"]}
                for d in db.execute("select * from decision where run=? and answered is not null "
                                    "order by id desc", (run_id,))]
            return out
    except Unreadable as error:
        return {"problem": str(error)}
