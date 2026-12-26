#!/usr/bin/env python3
"""Records what the checking agents do, and refuses a step out of order.

The only witness that does not depend on a model remembering to report. Outside a run it keeps to
the shape of the reports and saves nothing. Anything unexpected lets the session go on: a broken
hook must not stop somebody's work, and a missing record shows at the next step anyway.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import report  # noqa: E402
import state  # noqa: E402

ATTEMPTS = 3


def deny(why):
    print(why, file=sys.stderr)  # exit 2 refuses the call and hands the reason to the agent
    return 2


def before_tool(db, run, event):
    given = event.get("tool_input") or {}
    if event["tool_name"] == "AskUserQuestion":
        for i, item in enumerate(given.get("questions") or []):
            options = [o.get("label") for o in item.get("options") or []]
            if i == 0:
                state.ask(db, run, item["question"], options, event.get("tool_use_id"))
            else:  # several questions of one dialog wait together
                db.execute("insert into decision(run, kind, call, text, options, asked) "
                           "values(?,'question',?,?,?,?)",
                           (run["id"], event.get("tool_use_id"), item["question"],
                            json.dumps(options, ensure_ascii=False), state.now()))
        return
    if event["tool_name"] == "Workflow":
        step = report.WORKFLOWS.get(given.get("name"))
    else:
        step = report.AGENTS.get(given.get("subagent_type"), (None,))[0]
    if step:
        state.begin(db, run, step, "hook")


def after_tool(db, run, event):
    if event["tool_name"] != "AskUserQuestion":
        return
    answers = (event.get("tool_response") or {}).get("answers") or {}
    for question, reply in answers.items():
        try:
            text = reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
            state.answer(db, run, text, call=event.get("tool_use_id"), question=question)
        except state.Refused:
            continue


def agent_start(db, run, event):
    step = report.AGENTS[event["agent_type"]][0]
    last = state.latest(db, run, step)
    if last and last["state"] == "done":
        # A workflow can start a lens after the others finished. That is the same attempt, unless
        # the run has moved on since.
        newest = db.execute("select max(id) from attempt where run=?", (run["id"],)).fetchone()[0]
        if newest == last["id"]:
            db.execute("update attempt set state='running', finished=null where id=?", (newest,))
            last = state.latest(db, run, step)
    attempt = last["id"] if last and last["state"] == "running" else \
        state.add_attempt(db, run, step, "hook")
    db.execute("insert or replace into report(attempt, agent, type, state, started) "
               "values(?,?,?,'running',?)",
               (attempt, event["agent_id"], event["agent_type"], state.now()))


def agent_stop(db, run, event):
    kind = event["agent_type"]
    row = run and db.execute("select * from report where agent=? and state='running'",
                             (event["agent_id"],)).fetchone()
    root = run["worktree"] if run else event.get("cwd", ".")
    result, why = report.parse(kind, event.get("last_assistant_message"), root)
    again = row["rejected"] < ATTEMPTS if row else not event.get("stop_hook_active")
    if why and again:
        if row:
            db.execute("update report set rejected=rejected+1, problem=? where id=?",
                       (why, row["id"]))
        return (f"Your report was not saved: {why}. Your whole last message must be one JSON "
                f"object with nothing around it: {report.shape(kind)}")
    if row:
        db.execute("update report set state=?, result=?, problem=?, transcript=?, model=?, "
                   "finished=? where id=?",
                   (result["status"] if result else "failed",
                    json.dumps(result, ensure_ascii=False) if result else None, why,
                    event.get("agent_transcript_path"), event.get("model"), state.now(),
                    row["id"]))
        state.settle(db, row["attempt"])
    return None


def session_start(db, run, event):
    if event.get("source") not in ("startup", "resume"):  # compaction happens mid-work
        return
    state.interrupt(db, run)
    state.touch(db, run, state="running")
    tool = Path(__file__).resolve().parent.parent / "tools" / "sdlc.py"
    print(f"This session has an unfinished /feature:start run of {run['ticket']}, next step: "
          f"{state.next_step(db, run)}. Before continuing it, read `python3 \"{tool}\" status`.")


def session_end(db, run, event):
    state.interrupt(db, run)
    if run["state"] != "waiting":  # a question outlives the process that asked it
        state.touch(db, run, state="interrupted")


def handle(event):
    name = event["hook_event_name"]
    ours = event.get("agent_type") in report.AGENTS
    if name in ("SubagentStart", "SubagentStop") and not ours:
        return 0
    if name in ("PreToolUse", "PostToolUse") and event.get("agent_id"):
        return 0  # what a subagent launches is a part of its own step
    refusal = None
    with state.opened(create=False) as db:
        run = db and state.by_session(db, event.get("session_id"))
        if name == "SubagentStop":
            refusal = agent_stop(db, run, event)
        elif run:
            {"PreToolUse": before_tool, "PostToolUse": after_tool, "SubagentStart": agent_start,
             "SessionStart": session_start, "SessionEnd": session_end}[name](db, run, event)
    return deny(refusal) if refusal else 0


def main():
    try:
        return handle(json.load(sys.stdin))
    except state.Refused as refusal:
        return deny(str(refusal))
    except Exception as error:  # noqa: BLE001 — see the module docstring
        print(f"feature hook: {error!r}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
