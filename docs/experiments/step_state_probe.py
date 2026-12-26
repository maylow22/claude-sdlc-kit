#!/usr/bin/env python3
"""Can hooks alone tell which step a ticket is at, and refuse a step out of order?

Throwaway probe behind BL-14, not part of any plugin. The same file is the hook (called with
`hook <db>`) and the test. It starts real agents in a temporary directory and costs a few cents.

    python3 step_state_probe.py [--model haiku]
"""
import argparse, concurrent.futures as cf, json, os, pathlib, re, shutil, signal, sqlite3, subprocess
import sys, tempfile, time, uuid

ORDER = ["plan", "code", "fixes"]
ENV = {k: v for k, v in os.environ.items() if k not in (
    "CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN")}


SHAPE = ('{"status": "done"|"question", "summary": "...", "files": ["path you created or changed"], '
         '"question": null|"...", "options": ["..."]}')


def problem(text, cwd):
    """Why the report cannot be saved, or None. The shape first, then what can be checked as a fact."""
    try:
        r = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip()))
    except ValueError as e:
        return None, f"not JSON ({e})"
    if not isinstance(r, dict) or r.get("status") not in ("done", "question"):
        return None, "status must be done or question"
    if not isinstance(r.get("summary"), str) or not isinstance(r.get("files"), list):
        return None, "summary must be a string and files a list"
    if r["status"] == "question" and not (r.get("question") and isinstance(r.get("options"), list)):
        return None, "a question needs its text and options"
    gone = [p for p in r["files"] if not os.path.exists(os.path.join(cwd, str(p)))]
    return (None, f"these files do not exist: {gone}") if gone else (r, None)


def deny(why):
    print(why, file=sys.stderr)  # exit code 2 refuses the call and shows the reason to the agent
    sys.exit(2)


def hook(db):
    d = json.load(sys.stdin)
    c = sqlite3.connect(db, timeout=10, isolation_level=None)
    c.execute("create table if not exists step(id integer primary key, session, ticket, step, agent, state, result, nudged default 0)")
    ev, inp, sid = d["hook_event_name"], d.get("tool_input") or {}, d["session_id"]
    if ev == "SessionStart":  # nobody can be running in a session that is only now starting
        c.execute("update step set state='interrupted' where state='running' and session=?", (sid,))
    elif ev == "PreToolUse" and d["tool_name"] == "Agent" and inp.get("subagent_type") == "fork":
        m = re.match(r"step:(\w+) (\S+)$", inp.get("description", ""))
        if not m or m[1] not in ORDER:
            deny("A fork needs the description 'step:<plan|code|fixes> <ticket>'.")
        step, ticket = m[1], m[2]
        if c.execute("select 1 from step where ticket=? and state='running'", (ticket,)).fetchone():
            deny(f"{ticket}: another step is still running.")
        k = ORDER.index(step)
        prev = k and c.execute("select state from step where ticket=? and step=? order by id desc", (ticket, ORDER[k - 1])).fetchone()
        if k and (not prev or prev[0] != "done"):
            deny(f"{ticket}: step {step} cannot start, step {ORDER[k - 1]} has no saved result.")
        c.execute("insert into step(session,ticket,step,state) values(?,?,?,'running')", (sid, ticket, step))
    elif ev == "PreToolUse" and d["tool_name"] == "SendMessage":  # back to an agent that already did a step
        r = c.execute("select ticket,step from step where agent=? order by id desc", (inp.get("to"),)).fetchone()
        if r:
            m = re.search(r"step:(\w+)", json.dumps(inp))
            c.execute("insert into step(session,ticket,step,agent,state) values(?,?,?,?,'running')",
                      (sid, r[0], m[1] if m else r[1], inp["to"]))
    elif ev == "SubagentStart" and d["agent_type"] == "fork":
        c.execute("update step set agent=? where id=(select min(id) from step where agent is null and state='running' and session=?)", (d["agent_id"], sid))
        # told up front, so that the refusal at the end stays an exception
        print(json.dumps({"hookSpecificOutput": {"hookEventName": ev, "additionalContext":
              f"Your whole last message must be one JSON object, nothing around it: {SHAPE}"}}))
    elif ev == "SubagentStop" and d["agent_type"] == "fork":
        res, why = problem(d.get("last_assistant_message") or "", d["cwd"])
        tries = c.execute("select nudged from step where agent=? and state='running'", (d["agent_id"],)).fetchone()
        if why and tries and tries[0] < 3:  # an agent that never gets it right must not loop forever
            c.execute("update step set nudged=nudged+1, result=? where agent=? and state='running'", (why, d["agent_id"]))
            deny(f"The report was not saved: {why}. Your whole last message must be one JSON object: {SHAPE}")
        c.execute("update step set state=?, result=? where agent=? and state='running'",
                  (res["status"] if res else "failed", json.dumps(res) if res else why, d["agent_id"]))


def cmd(*extra):
    return ["claude", "-p", "--model", ARGS.model, "--max-budget-usd", "0.5", "--output-format", "json",
            "--allowedTools", "Read", "Write", "Edit", "Agent", "SendMessage", "Bash(sleep *)", *extra]


def run(repo, text, *extra):
    r = subprocess.run(cmd(*extra), input=text, cwd=repo, env=ENV, capture_output=True, text=True, timeout=100)
    return json.loads(r.stdout).get("result", "")


def rows(repo):
    return [list(r) for r in sqlite3.connect(repo / "state.db").execute("select step,state,nudged,result from step order by id")]


def fork(step, prompt):
    return (f'Call the Agent tool once: subagent_type "fork", run_in_background false, description "{step}", '
            f'prompt "{prompt}" ')


def out_of_order(repo):
    run(repo, fork("step:code BL-1", "Write a.txt with 1 and report.") + "Try nothing else, reply with what the tool returned.")
    return rows(repo) == [] and not (repo / "a.txt").exists(), rows(repo)


def without_a_name(repo):
    run(repo, fork("write the file", "Write a.txt with 1 and report.") + "Try nothing else, reply with what the tool returned.")
    return rows(repo) == [] and not (repo / "a.txt").exists(), rows(repo)


def question_answer_fixes(repo):
    s = str(uuid.uuid4())
    run(repo, "Ticket BL-1: greet.txt with a greeting. Run the steps through agents, never do them yourself. " +
        fork("step:plan BL-1", "Write plan.md: two lines on how to create greet.txt.") + "When it is done: " +
        fork("step:code BL-1", "Follow plan.md. The language is not decided, never guess it: if you do not know it, change nothing and ask.") +
        "If an agent asks something, end your turn with that question.", "--session-id", s)
    run(repo, "Answer: Czech. Pass it to the same agent with SendMessage, wait for it, reply DONE.", "--resume", s)
    run(repo, "Review: the greeting must end with two exclamation marks. Send it to the same agent with SendMessage, "
        'the message starting with "step:fixes". Wait for it, reply DONE.', "--resume", s)
    got = [r[:2] for r in rows(repo)]
    return got == [["plan", "done"], ["code", "question"], ["code", "done"], ["fixes", "done"]], rows(repo)


def report_check(repo):
    """No agent here: the check itself, so that a refusal has exactly one possible reason."""
    (repo / "a.txt").write_text("1")
    good = {"status": "done", "summary": "s", "files": ["a.txt"], "question": None, "options": []}
    cases = {"good": good, "fenced": good, "missing file": {**good, "files": ["ghost.txt"]},
             "unknown status": {**good, "status": "finished"}, "question without text": {**good, "status": "question"}}
    got = {k: problem(("```json\n%s\n```" if k == "fenced" else "%s") % json.dumps(v), str(repo))[1] for k, v in cases.items()}
    got["prose"] = problem("Done, all good.", str(repo))[1]
    return [k for k, why in got.items() if not why] == ["good", "fenced"], got


def killed(repo):
    s = str(uuid.uuid4())
    p = subprocess.Popen(cmd("--session-id", s), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, cwd=repo, env=ENV, start_new_session=True)
    p.stdin.write(fork("step:plan BL-1", "Write a.txt with 1. Then run: sleep 25. Then write b.txt with 2 and report.").encode())
    p.stdin.close()
    for _ in range(80):
        time.sleep(.5)
        if (repo / "a.txt").exists():
            break
    os.killpg(p.pid, signal.SIGKILL)
    p.wait()
    before = rows(repo)
    run(repo, "Reply OK.", "--resume", s)
    return [r[:2] for r in before] == [["plan", "running"]] and [r[:2] for r in rows(repo)] == [["plan", "interrupted"]], [before, rows(repo)]


def main():
    root = pathlib.Path(tempfile.mkdtemp(prefix="step-probe-"))

    def one(check):
        repo = root / check.__name__
        (repo / ".claude").mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        h = [{"hooks": [{"type": "command", "command": f"python3 '{pathlib.Path(__file__).resolve()}' hook '{repo}/state.db'"}]}]
        (repo / ".claude/settings.json").write_text(json.dumps({"hooks": {k: h for k in ("SessionStart", "SubagentStart", "SubagentStop", "PreToolUse")}}))
        try:
            return check(repo)
        except Exception as e:
            return False, repr(e)[:300]

    checks = [out_of_order, without_a_name, question_answer_fixes, report_check, killed]
    try:
        with cf.ThreadPoolExecutor() as ex:
            res = list(ex.map(one, checks))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    for c, (ok, info) in zip(checks, res):
        print("PASS" if ok else "FAIL", c.__name__, json.dumps(info))
    sys.exit(not all(ok for ok, _ in res))


if __name__ == "__main__":
    if sys.argv[1:2] == ["hook"]:
        hook(sys.argv[2])
    else:
        p = argparse.ArgumentParser()
        p.add_argument("--model", default="haiku")
        ARGS = p.parse_args()
        main()
