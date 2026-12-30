"""Builds a ~/.claude/projects the way Claude Code writes it, for the tests of the tasks view."""
import json
from datetime import datetime, timedelta, timezone
from itertools import count
from pathlib import Path

START = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
OPUS, HAIKU = "claude-opus-5-5", "claude-haiku-5-5"


def stamp(minute):
    return (START + timedelta(minutes=minute)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


ids = count(1)


def use(name, /, **inp):
    return {"type": "tool_use", "id": f"toolu_{next(ids)}", "name": name, "input": inp}


def flow(phase=None, topic=None):
    return use("mcp__flow-status__update", **{k: v for k, v in (("phase", phase), ("topic", topic)) if v})


def start(args):
    return use("Skill", skill="feature:start", args=args)


class Transcript:
    """One .jsonl; every method appends lines and returns self."""
    count = 0

    def __init__(self, path, cwd="/w/proj", branch="main"):
        self.path, self.cwd, self.branch = Path(path), str(cwd), branch
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch()

    def raw(self, line, end="\n"):
        with open(self.path, "a", encoding="utf-8") as f:
            f.write((line if isinstance(line, str) else json.dumps(line, separators=(",", ":"))) + end)
        return self

    def line(self, kind, minute, **rest):
        return self.raw({"type": kind, "timestamp": stamp(minute), "cwd": self.cwd,
                         "gitBranch": self.branch, "sessionId": self.path.stem, **rest})

    def prompt(self, minute, text):
        return self.line("user", minute, message={"role": "user", "content": text})

    def command(self, minute, name, args):
        return self.prompt(minute, f"<command-message>{name}</command-message>\n<command-name>/{name}"
                                   f"</command-name>\n<command-args>{args}</command-args>")

    def turn(self, minute, *blocks, tokens=(10, 100, 1000, 50), model=OPUS, req=None, late=0):
        """One request: a line for its text and one more per tool call, `usage` repeated on each.
        The calls are written `late` minutes after the text."""
        Transcript.count += 1
        req = req or f"req_{Transcript.count}"
        u = dict(zip(("input_tokens", "output_tokens", "cache_read_input_tokens",
                      "cache_creation_input_tokens"), tokens))
        for i, b in enumerate(({"type": "text", "text": "ok"}, *blocks)):
            self.line("assistant", minute + (late if i else 0), requestId=req,
                      message={"role": "assistant", "model": model, "content": [b], "usage": u})
        return self

    def result(self, minute, call):
        """The answer to a tool call made with use()."""
        return self.line("user", minute, message={"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": call["id"], "content": "ok"}]})

    def worked(self, minute, seconds):
        return self.line("system", minute, subtype="turn_duration", durationMs=seconds * 1000)

    def cost(self, **models):
        """models: opus=…, haiku=… in dollars; the real line carries no timestamp"""
        names = {"opus": OPUS, "haiku": HAIKU}
        return self.raw({"type": "cost-state", "sessionId": self.path.stem,
                         "totalCostUSD": sum(models.values()), "hasUnknownModelCost": False,
                         "modelUsage": {names[k]: {"costUSD": v} for k, v in models.items()}})

    def agent(self, name, kind="feature:linter", desc="", workflow=None, phase=None):
        d = self.path.with_suffix("") / "subagents"
        if workflow:
            d = d / "workflows" / workflow
        a = Transcript(d / f"agent-{name}.jsonl", self.cwd, self.branch)
        meta = {"agentType": kind, "description": desc, **({"workflowPhase": phase} if phase else {})}
        a.path.with_suffix(".meta.json").write_text(json.dumps(meta))
        return a
