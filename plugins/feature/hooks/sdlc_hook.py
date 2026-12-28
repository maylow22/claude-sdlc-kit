#!/usr/bin/env python3
"""Records what the agents of a run do, and refuses a step out of order.

The only witness that does not depend on a model remembering to report. Outside a run it keeps to
the shape of the reports and saves nothing. Anything unexpected lets the session go on: a broken
hook must not stop somebody's work, and a missing record shows at the next step anyway.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import content  # noqa: E402
import report  # noqa: E402
import sdlc  # noqa: E402
import spend  # noqa: E402
import state  # noqa: E402

ATTEMPTS = 3
TOOL = Path(__file__).resolve().parent.parent / "tools" / "sdlc.py"
EDITS = ("Edit", "Write", "NotebookEdit")
# Tickets are the main agent's own work: it marks the branch, files a finding, closes the ticket.

def deny(why):
    print(why, file=sys.stderr)  # exit 2 refuses the call and hands the reason to the agent
    return 2


def add_report(db, attempt, event_agent, kind):
    db.execute("insert into report(attempt, agent, type, state, started) "
               "values(?,?,?,'running',?)", (attempt, event_agent, kind, state.now()))


def in_worktree(run, given):
    """The path of an edited file inside the worktree of the run, None for a file elsewhere."""
    named = given.get("file_path") or given.get("notebook_path")
    root = Path(run["worktree"]).resolve()
    file = named and (root / named).resolve()
    return file.relative_to(root) if file and root in file.parents else None


def before_edit(db, run, given):
    """Whose turn it is to change the product. A change after a check opens another round."""
    file = in_worktree(run, given)
    if file is None or file.parts[0] == ".sdlc":
        return
    if str(file) in ("BACKLOG.done.md", f"{content.FOLDER}/{run['ticket']}.md"):
        before_closing(db, run, given)
        return
    if content.is_backlog(file) or str(file) == tracker(run):
        return
    if not state.latest(db, run, "code"):
        raise state.Refused(f"{run['ticket']}: the code starts with the approval of the plan, "
                            f"until then {file} stays as it is")
    busy = db.execute("select step from attempt where run=? and state='running' and step not in "
                      "('code','consultation')", (run["id"],)).fetchone()
    if busy:
        raise state.Refused(f"{run['ticket']}: step {busy['step']} is running over these files, "
                            "wait for its result. When nobody works on it any more: "
                            f"`sdlc.py step interrupt {busy['step']}`")
    state.changed(db, run, True)


def before_closing(db, run, given):
    """The ticket moves to the archive only when it is proven; another ticket may go there freely."""
    text = given.get("new_string") or given.get("content") or ""
    own = given.get("file_path", "").endswith(f"{content.FOLDER}/{run['ticket']}.md")
    if re.search(r"^\*\*Closed:\*\*" if own else r"^###\s+" + re.escape(run["ticket"]) + r"(?![\w-])", text, re.M):
        problems = sdlc.unproven(db, run)
        if problems:
            raise state.Refused(f"{run['ticket']} cannot be closed: {'; '.join(problems)}")


def tracker(run):
    """The file the ticket came from, when the project keeps its backlog under another name."""
    try:
        doc = json.loads((Path(run["worktree"]) / ".sdlc" / run["ticket"] / "requirements.json")
                         .read_text(encoding="utf-8"))
        return doc["source"].get("file")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def before_run(wish, event):
    """The user asked for a ticket and no run is open yet, so its steps would leave no trace."""
    given = event.get("tool_input") or {}
    if event["tool_name"] in EDITS:
        try:
            _, worktree = state.place(event.get("cwd"))
        except state.Refused:
            return
        file = in_worktree({"worktree": worktree}, given)
        if file is None or file.parts[0] == ".sdlc" or content.is_backlog(file):
            return
    elif given.get("subagent_type") not in report.AGENTS and \
            given.get("name") not in report.WORKFLOWS:
        return
    raise state.Refused(
        f"/feature:start {state.line(wish['args'])} was asked for and its run is not open. Open it "
        f"first: `python3 \"{TOOL}\" start <ticket> …`, or `resume <ticket>` for an unfinished one. "
        "Only when the user has given the task up: `drop` without a ticket")


def asked_for(event):
    """The arguments of /feature:start when this event is somebody launching it, else None."""
    if event["hook_event_name"] == "UserPromptSubmit":
        typed = re.match(r"\s*/feature:start(?:\s+(.*))?$", event.get("prompt") or "", re.S)
        return typed and (typed.group(1) or "")
    given = event.get("tool_input") or {}
    if event.get("tool_name") == "Skill" and given.get("skill") == "feature:start":
        return str(given.get("args") or "")
    return None


def launches(given):
    """Is this the start of a step, or of another round of one?"""
    return given.get("subagent_type") in report.AGENTS or given.get("name") in report.WORKFLOWS


def before_tool(db, run, event):
    given = event.get("tool_input") or {}
    if event["tool_name"] in EDITS:
        before_edit(db, run, given)
        return
    if event["tool_name"] == "AskUserQuestion":
        for i, item in enumerate(given.get("questions") or []):
            options = [o.get("label") for o in item.get("options") or []]
            if i == 0:
                state.ask(db, run, item["question"], options, event.get("tool_use_id"))
            else:  # several questions of one dialog wait together
                db.execute("insert into decision(run, kind, call, text, options, asked, seen) "
                           "values(?,'question',?,?,?,?,?)",
                           (run["id"], event.get("tool_use_id"), item["question"],
                            json.dumps(options, ensure_ascii=False), state.now(),
                            state.seen(db, run)))
        return
    if event["tool_name"] == "Workflow":
        step = report.WORKFLOWS.get(given.get("name"))
    else:
        step = report.AGENTS.get(given.get("subagent_type"), (None,))[0]
    if step:
        state.begin(db, run, step, "hook")


def after_tool(db, run, event):
    if event["tool_name"] != "AskUserQuestion":  # the author worked, maybe through the shell
        state.planned(db, run)
        files = state.changed(db, run)
        if files:
            # Said at once: a report or a screenshot left behind would send every check around again.
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "PostToolUse", "additionalContext":
                    f"{run['ticket']}: {', '.join(files[:5])} changed after the checks, so another "
                    "round of the code is open and they run again. A file that does not belong to "
                    "the change: remove it before the next step"}}))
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
    db.execute("delete from report where agent=?", (event["agent_id"],))
    add_report(db, attempt, event["agent_id"], event["agent_type"])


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
        state.settle(db, run, row["attempt"])
        if result and result["status"] == "question":
            state.ask(db, run, result["question"], result.get("options", []), event["agent_id"])
    return None


def session_start(db, run, event):
    if event.get("source") not in ("startup", "resume"):  # compaction happens mid-work
        return
    state.interrupt(db, run)
    state.carry_on(db, run)
    state.touch(db, run, state="waiting" if state.open_question(db, run) else "running")
    print(f"This session has an unfinished /feature:start run of {run['ticket']}, next step: "
          f"{state.next_step(db, run)}. Before continuing it, read `python3 \"{TOOL}\" status`.")


def session_end(db, run, event):
    state.interrupt(db, run)
    spend.update(db, run, event["session_id"], event.get("transcript_path"))
    if run["state"] != "waiting":  # a question outlives the process that asked it
        state.touch(db, run, state="interrupted")


def turn_end(db, run, event):
    state.consult(db, run)


def over_limit(db, run, event):
    """Returned, not raised: that the limit was reached has to stay written down."""
    spend.update(db, run, event["session_id"], event.get("transcript_path"))
    return spend.over(db, run)


def handle(event):
    name = event["hook_event_name"]
    ours = event.get("agent_type") in report.AGENTS
    if name in ("SubagentStart", "SubagentStop") and not ours:
        return 0
    wish = asked_for(event)
    if wish is not None and not event.get("agent_id"):
        with state.opened() as db:
            state.intend(db, event["session_id"], wish)
        return 0
    if name == "UserPromptSubmit" or event.get("tool_name") == "Skill":
        return 0
    refusal, nested = None, name.endswith("ToolUse") and event.get("agent_id")
    with state.opened(create=False) as db:
        run = db and state.by_session(db, event.get("session_id"))
        if nested:  # what a subagent does is a part of its own step
            pass
        elif name == "SubagentStop":
            refusal = agent_stop(db, run, event)
        elif db and name == "PreToolUse" and \
                state.intended(db, event.get("session_id")):
            before_run(state.intended(db, event["session_id"]), event)
        elif run and name == "PreToolUse" and event["tool_name"] not in EDITS and \
                launches(event.get("tool_input") or {}):
            refusal = over_limit(db, run, event)
            if not refusal:
                before_tool(db, run, event)
        elif run:
            {"PreToolUse": before_tool, "PostToolUse": after_tool,
             "Stop": turn_end, "SubagentStart": agent_start,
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
