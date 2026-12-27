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
BACKLOGS = content.BACKLOGS
# A hook cannot see which step a fork is for, so the first line of its prompt has to say it.
TAG = re.compile(r"step:(\w+)(?: +from +([\w-]+) *: *(\S.*))?")
FORMAT = ("The first line of its prompt or message must be `step:<plan|code>`, and when a check "
          "sent the work back `step:<plan|code> from <that step>: <what is being fixed>`")


def deny(why):
    print(why, file=sys.stderr)  # exit 2 refuses the call and hands the reason to the agent
    return 2


def tag(text):
    """(step, the step that sent it back, why), or None when the text does not name one."""
    found = TAG.fullmatch((text or "").lstrip().partition("\n")[0].strip())
    return found.groups() if found and found[1] in state.FORKS else None


def fork_begin(db, run, named):
    step, source, reason = named
    last = state.latest(db, run, step)
    if last and last["state"] == "done" and not source:
        raise state.Refused(f"{run['ticket']}: {step} already has a saved result. {FORMAT}")
    return state.enter(db, run, step, "hook", source, reason, sdlc.validate,
                       "when nobody works on it any more: "
                       f"`sdlc.py step interrupt {step}`")


def add_report(db, attempt, event_agent, kind):
    db.execute("insert into report(attempt, agent, type, state, started) "
               "values(?,?,?,'running',?)", (attempt, event_agent, kind, state.now()))


def before_message(db, run, given):
    """A message to an agent that wrote a step continues that step, or starts another round."""
    agent, text = given.get("to"), given.get("message")
    text = text if isinstance(text, str) else ""
    row = db.execute("select report.*, attempt.step from report join attempt on "
                     "attempt.id=report.attempt where agent=? and run=? order by report.id desc",
                     (agent, run["id"])).fetchone()
    named = tag(text)
    if not row or row["type"] != report.FORK:
        if named:
            raise state.Refused(f"{agent} wrote no step of {run['ticket']}. Address the agent by "
                                "its ID, or launch a new fork")
        return
    if row["state"] == "running":
        return
    if row["transcript"] and f"/{run['session']}/" not in row["transcript"]:
        raise state.Refused(f"{agent} belonged to a session that is gone, launch a new fork")
    attempt = db.execute("select * from attempt where id=?", (row["attempt"],)).fetchone()
    if attempt["state"] == "question" and \
            state.latest(db, run, attempt["step"])["id"] == attempt["id"]:
        state.need_answer(db, run, attempt)
        busy = db.execute("select step from attempt where run=? and state='running'",
                          (run["id"],)).fetchone()
        if busy:
            raise state.Refused(f"{run['ticket']}: step {busy['step']} is still running")
        # The same work goes on, so it stays one attempt; the question is kept as a decision.
        db.execute("update attempt set state='running', finished=null where id=?", (attempt["id"],))
        db.execute("update report set state='running', finished=null, rejected=0, problem=null "
                   "where id=?", (row["id"],))
        state.touch(db, run, state="running")
        return
    if not named:
        raise state.Refused(f"{agent} has finished its step, the message starts another round. "
                            f"{FORMAT}")
    add_report(db, fork_begin(db, run, named), agent, report.FORK)


def inside_fork(event):
    """A fork inherits the instructions of the whole workflow and may want to carry on with them."""
    given = event.get("tool_input") or {}
    if event["tool_name"] == "AskUserQuestion":
        raise state.Refused("This step does not talk to the user. End with status question, the "
                            "main agent asks and comes back to you with the answer")
    if given.get("subagent_type") in report.AGENTS or given.get("name") in report.WORKFLOWS:
        raise state.Refused("Do only your own step. The checks are launched by the main agent, "
                            "after you return")


def in_worktree(run, given):
    """The path of an edited file inside the worktree of the run, None for a file elsewhere."""
    named = given.get("file_path") or given.get("notebook_path")
    root = Path(run["worktree"]).resolve()
    file = named and (root / named).resolve()
    return file.relative_to(root) if file and root in file.parents else None


def before_edit(db, run, given):
    """The code of a run is written by its fork. Anything else would be a step nobody recorded."""
    file = in_worktree(run, given)
    if file is None or state.by_hand(run, "code") or file.parts[0] == ".sdlc":
        return
    if str(file) == "BACKLOG.done.md":
        before_closing(db, run, given)
        return
    if str(file) in BACKLOGS or str(file) == tracker(run):
        return
    raise state.Refused(f"{file} belongs to {run['ticket']} and its files are changed only by the "
                        f"fork that writes the code. {FORMAT}")


def before_closing(db, run, given):
    """The ticket moves to the archive only when it is proven; another ticket may go there freely."""
    text = given.get("new_string") or given.get("content") or ""
    if re.search(r"^###\s+" + re.escape(run["ticket"]) + r"(?![\w-])", text, re.M):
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
        if file is None or file.parts[0] == ".sdlc" or str(file) in BACKLOGS:
            return
    elif given.get("subagent_type") not in (report.FORK, *report.AGENTS) and \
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
    return given.get("subagent_type") in (report.FORK, *report.AGENTS) or \
        given.get("name") in report.WORKFLOWS or bool(tag(given.get("message")
                                                          if isinstance(given.get("message"), str)
                                                          else ""))


def before_tool(db, run, event):
    given = event.get("tool_input") or {}
    if event["tool_name"] in EDITS:
        before_edit(db, run, given)
        return
    if event["tool_name"] == "SendMessage":
        before_message(db, run, given)
        return
    if event["tool_name"] == "Agent" and given.get("subagent_type") == report.FORK:
        named = tag(given.get("prompt"))
        if not named:
            raise state.Refused(f"A fork inside a run writes one of its steps. {FORMAT}")
        fork_begin(db, run, named)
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


def tool_failed(db, run, event):
    """The agent never started, or could not be reached: nobody is going to end that step."""
    given = event.get("tool_input") or {}
    if event["tool_name"] == "Agent" and given.get("subagent_type") == report.FORK:
        lost = waiting_for_fork(db, run)
    elif event["tool_name"] == "SendMessage":
        lost = db.execute("select attempt.* from attempt join report on report.attempt=attempt.id "
                          "where run=? and agent=? and type=? and report.state='running'",
                          (run["id"], given.get("to"), report.FORK)).fetchone()
    else:
        return
    if lost:
        state.interrupt(db, run, lost["step"])


def waiting_for_fork(db, run):
    """A step that was let through and whose agent has not reported in yet."""
    return db.execute("select * from attempt where run=? and state='running' and source='hook' and "
                      "step in ('plan','code') and not exists (select 1 from report where "
                      "attempt=attempt.id)", (run["id"],)).fetchone()


def fork_start(db, run, event):
    known = db.execute("select 1 from report where agent=? and state='running'",
                       (event["agent_id"],)).fetchone()
    attempt = None if known else waiting_for_fork(db, run)
    if attempt:
        add_report(db, attempt["id"], event["agent_id"], report.FORK)
        # told up front, so that the refusal at the end stays an exception
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "SubagentStart", "additionalContext":
                f"You do the step {attempt['step']} of {run['ticket']} and nothing after it: no "
                "checks, no commit, no reporting of steps. A decision that is not yours you do not "
                "guess, you end with it as a question. Your whole last message must be one JSON "
                f"object with nothing around it: {report.shape(report.FORK)}"}}))


def after_tool(db, run, event):
    if event["tool_name"] == "SendMessage":
        # An agent that cannot be reached is not a failed call, the tool only says so in its answer.
        response = event.get("tool_response")
        if isinstance(response, dict) and response.get("success") is False:
            tool_failed(db, run, event)
        return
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
    if event["agent_type"] == report.FORK:
        fork_start(db, run, event)
        return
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
    if kind == report.FORK and not row:
        return None  # somebody's own fork, not a step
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
    state.touch(db, run, state="waiting" if state.open_question(db, run) else "running")
    print(f"This session has an unfinished /feature:start run of {run['ticket']}, next step: "
          f"{state.next_step(db, run)}. Before continuing it, read `python3 \"{TOOL}\" status`.")


def session_end(db, run, event):
    state.interrupt(db, run)
    spend.update(db, run, event["session_id"], event.get("transcript_path"))
    if run["state"] != "waiting":  # a question outlives the process that asked it
        state.touch(db, run, state="interrupted")


def over_limit(db, run, event):
    """Returned, not raised: that the limit was reached has to stay written down."""
    spend.update(db, run, event["session_id"], event.get("transcript_path"))
    return spend.over(db, run)


def handle(event):
    name = event["hook_event_name"]
    ours = event.get("agent_type") in (report.FORK, *report.AGENTS)
    if name in ("SubagentStart", "SubagentStop") and not ours:
        return 0
    wish = asked_for(event)
    if wish is not None and not event.get("agent_id"):
        with state.opened() as db:
            state.intend(db, event["session_id"], wish)
        return 0
    if name == "UserPromptSubmit" or event.get("tool_name") == "Skill":
        return 0
    refusal, nested = None, name.endswith(("ToolUse", "Failure")) and event.get("agent_id")
    with state.opened(create=False) as db:
        run = db and state.by_session(db, event.get("session_id"))
        if nested:  # what a subagent launches is a part of its own step
            if run and name == "PreToolUse" and db.execute(
                    "select 1 from report where agent=? and type=? and state='running'",
                    (nested, report.FORK)).fetchone():
                inside_fork(event)
        elif name == "SubagentStop":
            refusal = agent_stop(db, run, event)
        elif db and name == "PreToolUse" and event["tool_name"] != "SendMessage" and \
                state.intended(db, event.get("session_id")):
            before_run(state.intended(db, event["session_id"]), event)
        elif run and name == "PreToolUse" and event["tool_name"] not in EDITS and \
                launches(event.get("tool_input") or {}):
            refusal = over_limit(db, run, event)
            if not refusal:
                before_tool(db, run, event)
        elif run:
            {"PreToolUse": before_tool, "PostToolUse": after_tool,
             "PostToolUseFailure": tool_failed, "SubagentStart": agent_start,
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
