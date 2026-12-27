"""Writes down what happens; decides nothing except that an author has to say how it ended."""
import json, os, re, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import content
e = json.load(sys.stdin)
log = os.environ.get("PROBE_LOG")
if not log: sys.exit()
g = e.get("tool_input") or {}; name = e["hook_event_name"]; tool = e.get("tool_name")
row = {"t": time.time(), "e": name, "agent": e.get("agent_id"), "type": e.get("agent_type"), "tool": tool}
if tool in ("Agent", "SendMessage", "Workflow", "Skill", "AskUserQuestion"):
    text = g.get("prompt") or g.get("message") or ""
    row.update(target=g.get("subagent_type") or g.get("name") or g.get("to") or g.get("skill"), first=str(text).strip()[:90])
if name == "PostToolUse" and tool in ("Bash", "Edit", "Write", "NotebookEdit"): row["tree"] = content.tree(__import__("subprocess").run(["git","rev-parse","--show-toplevel"],cwd=e["cwd"],capture_output=True,text=True).stdout.strip() or e["cwd"])
if name == "SubagentStop":
    last = (e.get("last_assistant_message") or "").strip(); row["last"] = last[-60:]
with open(log, "a") as f: f.write(json.dumps(row) + "\n")
if name == "SubagentStop" and e.get("agent_type") in ("fork", "feature:author") and not e.get("stop_hook_active") \
        and not re.search(r"STATUS: (done|question|failed)\W*$", last):
    print("End your last message with the line STATUS: done, STATUS: question or STATUS: failed.", file=sys.stderr); sys.exit(2)
