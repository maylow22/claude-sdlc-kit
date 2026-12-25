#!/usr/bin/env python3
"""Can a plain program run tickets in the background, ask a person and carry on?

Throwaway probe behind BL-14 and BL-17, not part of any plugin. It creates its own git
repository in a temporary directory and starts real agents there, so it costs a few cents.

    python3 factory_probe.py [--model haiku] [--keep] [check ...]
"""
import argparse, concurrent.futures as cf, json, os, pathlib, pty, select, shutil, signal
import sqlite3, subprocess, sys, tempfile, threading, time, uuid

# What a ticket session hands back. Validated by Claude Code, so the program parses no prose.
SCHEMA = {"type": "object", "required": ["status", "text"], "properties": {
    "status": {"enum": ["question", "done"]}, "text": {"type": "string"},
    "options": {"type": "array", "items": {"type": "string"}}}}
RULES = ("You work on one ticket with nobody watching. Never guess a decision that belongs to a "
         "person: end your turn with status=question, the question in text and 2-3 options. "
         "The answer arrives as the next message. When finished, end with status=done.")
TICKET = ("Ticket {id}. Code word: {word}. Create greet.py with greet(name) returning a greeting. "
          "The ticket does not say which language the greeting is in: ask before writing code. "
          "Then write the file and check it with python3.")
TOOLS = ["Read", "Write", "Edit", "Bash(python3 *)"]
# A probe started from inside a session must not look like a part of that session.
ENV = {k: v for k, v in os.environ.items() if k not in (
    "CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN")}
COST, LOCK = [0.0], threading.Lock()


def base(*extra, schema=True):
    cmd = ["claude", "-p", "--model", ARGS.model, "--append-system-prompt", RULES,
           "--max-budget-usd", "0.5", "--allowedTools", *TOOLS]
    return cmd + (["--json-schema", json.dumps(SCHEMA)] if schema else []) + list(extra)


def turn(cwd, text, *extra, timeout=100):
    """One background run. It ends by itself, whether with a question or with the result."""
    r = subprocess.run(base("--output-format", "json", *extra), input=text, cwd=cwd, env=ENV,
                       capture_output=True, text=True, timeout=timeout)
    try:
        d = json.loads(r.stdout)
    except ValueError:
        return {"error": (r.stderr or r.stdout).strip()[:300], "code": r.returncode}
    with LOCK:
        COST[0] += d.get("total_cost_usd") or 0
    return d


def worktree(repo, name):
    path = repo.parent / name
    subprocess.run(["git", "worktree", "add", "-q", "-b", "feature/" + name, str(path)],
                   cwd=repo, check=True)
    return path


def ask_and_resume(repo):
    """Two tickets side by side: each asks, its process ends, the answer resumes it."""
    db = repo.parent / "state.sqlite3"
    with sqlite3.connect(db) as c:
        c.execute("create table t(id text primary key, sid text, cwd text, ask text, options text)")

    def first(id, word):
        sid, cwd = str(uuid.uuid4()), worktree(repo, id)
        d = turn(cwd, TICKET.format(id=id, word=word), "--session-id", sid, "-n", id)
        out = d.get("structured_output") or {}
        with LOCK, sqlite3.connect(db) as c:
            c.execute("insert into t values(?,?,?,?,?)",
                      (id, sid, str(cwd), out.get("text"), json.dumps(out.get("options"))))
        return out.get("status"), (cwd / "greet.py").exists()

    def second(row, answer, word):
        id, sid, cwd, ask, options = row
        d = turn(cwd, f"Answer to your question: {answer}. Put the code word in the final text.",
                 "--resume", sid)
        out, f = d.get("structured_output") or {}, pathlib.Path(cwd, "greet.py")
        code = f.read_text() if f.exists() else ""
        return {"status": out.get("status"), "same_session": d.get("session_id") == sid,
                "remembers": word in out.get("text", ""), "answer_used": answer[1] in code,
                "code": code.strip()[-90:]}

    with cf.ThreadPoolExecutor() as ex:
        t0 = time.time()
        a = [f.result() for f in [ex.submit(first, "BL-1", "walnut"), ex.submit(first, "BL-2", "cobalt")]]
        with sqlite3.connect(db) as c:  # all that is left: no process holds the question
            rows = c.execute("select * from t order by id").fetchall()
        pairs = [("Czech, use exactly this word", "Ahoj"), ("Spanish, use exactly this word", "Hola")]
        b = [f.result() for f in [ex.submit(second, r, p, w) for r, p, w in zip(rows, pairs, ["walnut", "cobalt"])]]
    ok = all(s == "question" and not early for s, early in a) and all(
        r["status"] == "done" and r["same_session"] and r["remembers"] and r["answer_used"] for r in b)
    return ok, {"asked": [(r[0], r[3], r[4]) for r in rows], "finished": b, "seconds": round(time.time() - t0)}


SLOW = ("Run these one at a time, each as its own Bash call: " +
        ", ".join(f"`python3 -c 'import time; time.sleep(4); print({i})'`" for i in range(1, 6)) +
        ". Then finish with status=done; text = the printed numbers, plus the code word if anyone told you one.")


def message_while_running(repo):
    """The program keeps stdin open and drops a message in while the agent works."""
    cwd = worktree(repo, "BL-3")
    p = subprocess.Popen(base("--input-format", "stream-json", "--output-format", "stream-json", "--verbose"),
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=cwd, env=ENV, text=True)
    guard = threading.Timer(100, p.kill)
    guard.start()

    def put(text):
        p.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n")
        p.stdin.flush()

    put(SLOW)
    tools, sent, results, out = 0, None, 0, {}
    for line in p.stdout:
        e = json.loads(line)
        if e["type"] == "assistant":
            n = sum(b["type"] == "tool_use" and b["name"] == "Bash" for b in e["message"]["content"])
            tools += n
            if n and tools >= 2 and sent is None:
                sent = tools
                put("The code word is saffron. Also skip every number above 3.")
        if e["type"] == "result":
            results += 1
            out = e.get("structured_output") or {}
            with LOCK:
                COST[0] += e.get("total_cost_usd") or 0
            if "saffron" in out.get("text", "") or results == 2:
                break
    p.stdin.close(); p.wait(10); guard.cancel()
    return "saffron" in out.get("text", ""), {
        "sent_during_command": sent, "commands_run": tools, "turns": results, "text": out.get("text")}


def crash_and_resume(repo):
    """Killed in the middle of a step, then resumed from what is on disk."""
    cwd, sid = worktree(repo, "BL-4"), str(uuid.uuid4())
    p = subprocess.Popen(base("--output-format", "json", "--session-id", sid), stdin=subprocess.PIPE,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=cwd, env=ENV, text=True)
    p.stdin.write("The code word is indigo. " + SLOW); p.stdin.close()
    time.sleep(12)
    twice = turn(cwd, "Say done.", "--session-id", sid)  # the same ticket started a second time
    p.send_signal(signal.SIGKILL); p.wait()
    d = turn(cwd, "You were interrupted. Carry on where you stopped.", "--resume", sid)
    out = d.get("structured_output") or {}
    return out.get("status") == "done" and "indigo" in out.get("text", ""), {
        "started_twice": twice.get("error") or "ALLOWED", "after_resume": out, "error": d.get("error")}


def denied_permission(repo):
    """A command outside the allowed list must end up in the result, not in a hung prompt."""
    cwd = worktree(repo, "BL-5")
    d = turn(cwd, "Run exactly `curl -s https://example.com` with Bash once. If it is not allowed, "
                  "end with status=question and say what you need.")
    out = d.get("structured_output") or {}
    return bool(d.get("permission_denials")), {
        "denials": [x.get("tool_input", {}).get("command") for x in d.get("permission_denials", [])], "out": out}


def in_terminal(cmd, cwd, seconds):
    """Some commands insist on a terminal, so give them one."""
    pid, fd = pty.fork()
    if not pid:
        os.chdir(cwd)
        os.execvpe(cmd[0], cmd, {**ENV, "TERM": "xterm-256color"})
    out, end = b"", time.time() + seconds
    while time.time() < end:
        if select.select([fd], [], [], 0.3)[0]:
            try:
                out += os.read(fd, 65536)
            except OSError:
                break
    try:
        os.kill(pid, signal.SIGTERM)
        os.waitpid(pid, 0)
    except (ProcessLookupError, ChildProcessError):
        pass
    return out.decode(errors="replace")


def background_session(repo):
    """The other way: a session Claude Code itself keeps in the background."""
    cwd, name = worktree(repo, "BL-6"), "probe-" + uuid.uuid4().hex[:6]
    run = lambda *a: subprocess.run(["claude", *a], cwd=cwd, env=ENV, capture_output=True, text=True, timeout=40)
    r = run("--bg", "-n", name, "--model", ARGS.model, "--allowedTools", *TOOLS, "--", SLOW.replace("status=done; text =", "a message with"))
    if "not trusted" in r.stderr + r.stdout:  # trust is for a person to give, not for a probe to work around
        return None, {"skipped": "the folder has to be trusted by hand first"}
    if r.returncode:
        return False, {"start": (r.stderr or r.stdout).strip()[:300]}
    try:
        time.sleep(10)
        sent = in_terminal(["claude", "--resume", name, "The code word is umber."], cwd, 8)
        time.sleep(26)
        logs = run("logs", name)
        return "Sent your prompt" in sent and "umber" in logs.stdout.split("Sent", 1)[-1], {
            "start": r.stdout.strip()[:200], "sent": "Sent your prompt" in sent, "log_tail": logs.stdout[-700:]}
    finally:
        run("stop", name)


def two_resumes(repo):
    """Nothing stops a second process on the same conversation, so the factory needs its own lock."""
    cwd, sid = worktree(repo, "BL-7"), str(uuid.uuid4())
    turn(cwd, "Say ready and finish.", "--session-id", sid)
    with cf.ThreadPoolExecutor() as ex:
        a = ex.submit(turn, cwd, "Run `python3 -c 'import time; time.sleep(8)'` with Bash, then finish.", "--resume", sid)
        time.sleep(4)
        b, overlap = turn(cwd, "Say second and finish.", "--resume", sid), not a.done()
        a = a.result()
    return overlap and not a.get("error") and not b.get("error"), {
        "both_ran_at_once": overlap, "first": a.get("structured_output"), "second": b.get("structured_output")}


CHECKS = [ask_and_resume, message_while_running, crash_and_resume, denied_permission, two_resumes, background_session]


def main():
    global ARGS
    ap = argparse.ArgumentParser()
    ap.add_argument("checks", nargs="*", help=", ".join(c.__name__ for c in CHECKS))
    ap.add_argument("--model", default="haiku")
    ap.add_argument("--keep", action="store_true", help="keep the temporary repository")
    ARGS = ap.parse_args()
    root = pathlib.Path(tempfile.mkdtemp(prefix="factory-probe-"))

    def one(check):
        repo = root / check.__name__ / "repo"  # own repository each, git worktree add does not like company
        repo.mkdir(parents=True)
        for a in (["init", "-q"], ["-c", "user.name=probe", "-c", "user.email=probe@localhost",
                                  "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", *a], cwd=repo, check=True)
        try:
            return check(repo)
        except Exception as e:
            return False, {"exception": repr(e)[:400]}

    todo = [c for c in CHECKS if not ARGS.checks or c.__name__ in ARGS.checks]
    with cf.ThreadPoolExecutor() as ex:
        res = list(ex.map(one, todo))
    for c, (ok, info) in zip(todo, res):
        print(("SKIP " if ok is None else "PASS " if ok else "FAIL ") + c.__name__, json.dumps(info, indent=1, ensure_ascii=False), sep="\n")
    print(f"cost without the background session: ${COST[0]:.3f}")
    if not ARGS.keep:
        shutil.rmtree(root, ignore_errors=True)
    sys.exit(any(ok is False for ok, _ in res))


if __name__ == "__main__":
    main()
