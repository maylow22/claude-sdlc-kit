#!/usr/bin/env python3
"""Can a step run as a fork: warm context, and a start and an end a hook can see?

Throwaway probe behind BL-14, not part of any plugin. It creates its own git repository in a
temporary directory and starts real agents there, so it costs a few cents.

    python3 fork_probe.py [--model haiku]
"""
import argparse, concurrent.futures as cf, json, os, pathlib, random, shutil, subprocess, sys, tempfile, uuid

ASK = ("What is the project code word? If the spec is not already in your context, read spec.md "
       "first. Reply with the word only.")
AGENT = ('Read spec.md completely. Then call the Agent tool once with subagent_type "fork", '
         'run_in_background false and this prompt: "Without reading any file, write the project '
         'code word to out.txt and report the word." Reply with what it reported or the exact error.')
# A probe started from inside a session must not look like a part of that session.
ENV = {k: v for k, v in os.environ.items() if k not in (
    "CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN")}


def run(cwd, text, *extra):
    cmd = ["claude", "-p", "--model", ARGS.model, "--max-budget-usd", "0.5", "--output-format", "json",
           "--allowedTools", "Read", "Write", "Agent", *extra]
    r = subprocess.run(cmd, input=text, cwd=cwd, env=ENV, capture_output=True, text=True, timeout=100)
    d = json.loads(r.stdout)
    u = d["usage"]
    return d, {"answer": d.get("result", "")[:80], "turns": d["num_turns"],
               "cache read": u["cache_read_input_tokens"], "cache write": u["cache_creation_input_tokens"]}


def agent_usage(transcript):
    """First request of the fork itself. The transcript opens with the inherited call that started it."""
    seen = {}
    for line in open(transcript):
        m = json.loads(line).get("message")
        if isinstance(m, dict) and m.get("usage"):
            seen.setdefault(m["id"], m["usage"])
    u = list(seen.values())[1]
    return {"cache read": u["cache_read_input_tokens"], "cache write": u["cache_creation_input_tokens"]}


def main():
    root = pathlib.Path(tempfile.mkdtemp(prefix="fork-probe-"))
    repo, wt, log = root / "repo", root / "wt", root / "hooks.jsonl"
    try:
        (repo / ".claude").mkdir(parents=True)
        rnd, words = random.Random(1), "invoice supplier export period filter admin ledger audit token batch".split()
        lines = [f"{i}. " + " ".join(rnd.choices(words, k=14)) for i in range(450)]
        (repo / "spec.md").write_text("\n".join(lines) + "\nThe project code word is MARIGOLD.\n")
        hook = [{"hooks": [{"type": "command", "command": f"cat >> {log}; echo >> {log}"}]}]
        (repo / ".claude/settings.json").write_text(json.dumps({"hooks": {"SubagentStart": hook, "SubagentStop": hook}}))
        for a in (["init", "-q"], ["add", "spec.md", ".claude"],
                  ["-c", "user.name=probe", "-c", "user.email=probe@localhost", "-c", "commit.gpgsign=false",
                   "commit", "-q", "-m", "start"], ["worktree", "add", "-q", str(wt)]):
            subprocess.run(["git", *a], cwd=repo, check=True)
        base, info = run(repo, "Read spec.md completely, then reply only OK.", "--session-id", str(uuid.uuid4()))
        res = {"base": info}
        fork = ["--resume", base["session_id"], "--fork-session"]
        jobs = {"fork session": (repo, ASK, *fork), "fork session in a worktree": (wt, ASK, *fork),
                "cold session": (repo, ASK, "--session-id", str(uuid.uuid4())),
                "fork agent": (repo, AGENT, "--session-id", str(uuid.uuid4()))}
        with cf.ThreadPoolExecutor() as ex:
            res.update(zip(jobs, (i for _, i in ex.map(lambda j: run(*j), jobs.values()))))
        ev = [json.loads(x) for x in log.read_text().splitlines() if x.strip()] if log.exists() else []
        res["hooks"] = [f"{e['hook_event_name']} {e['agent_type']}" for e in ev]
        stop = next((e for e in ev if e["hook_event_name"] == "SubagentStop"), None)
        res["fork agent, its first request"] = agent_usage(stop["agent_transcript_path"]) if stop else None
        out = repo / "out.txt"
        ok = (all("MARIGOLD" in res[k]["answer"] and res[k]["turns"] == 1 for k in list(jobs)[:2])
              and out.exists() and "MARIGOLD" in out.read_text()
              and res["hooks"] == ["SubagentStart fork", "SubagentStop fork"])
        print("PASS" if ok else "FAIL", json.dumps(res, indent=1))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    sys.exit(not ok)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--model", default="haiku")
    ARGS = p.parse_args()
    main()
