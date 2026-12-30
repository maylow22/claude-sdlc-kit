"""What the sessions on this machine worked on, read out of their transcripts.

A session is not a unit of work: one can go through several tickets and one ticket takes several
sessions. So each transcript is cut into segments - a stretch spent on one thing - and the
segments are put together into tasks. Nothing is stored; the transcripts are the only source,
and they are not a public format, so a field that is missing means "unknown", never a crash.

The monitor hands in what only it knows (the repository of a directory, the backlog, which
sessions are alive); this module does not import it.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from bisect import bisect_right
from datetime import datetime
from pathlib import Path

# The steps of /feature:start and what gives them away, the same as in the `flow-status` plugin
# (hooks/register.js). The two are installed separately, so the table is a copy - a test compares it.
PHASES = ("analyza", "plan", "plan-review", "implementace", "e2e", "lint", "code-review", "opravy",
          "dokumentace", "security", "konzultace", "commit")
DONE = "hotovo"
AUTO = [(re.compile(p), name) for p, name in (
    (r"^feature:start$", "analyza"),
    (r"plan-review", "plan-review"),
    (r"e2e-tester", "e2e"),
    (r"linter", "lint"),
    (r"code-review|feature:reviewer$", "code-review"),
    (r"doc-writer", "dokumentace"),
    (r"security-review", "security"),
)]
FLOW = "mcp__flow-status__update"
START = "feature:start"
ASK = "AskUserQuestion"  # the turn goes on while the question waits for the user, the work does not
# the input that names what a tool launches
LAUNCH = {"Agent": "subagent_type", "Task": "subagent_type", "Skill": "skill", "Workflow": "name"}

KEY = r"[A-Za-z][A-Za-z0-9]*-\d+"
KEY_RE = re.compile(KEY + r"[.,;:]?")
URL_RE = re.compile(r"https?://\S+/browse/(" + KEY + r")\b")
BRANCH_RE = re.compile(r"(?:^|/)(" + KEY + r")(?=$|[-_/])")
COMMAND_RE = re.compile(r"<command-name>/?([^<\s]+)</command-name>")
ARGS_RE = re.compile(r"<command-args>(.*?)</command-args>", re.S)
COMMAND_ONLY_RE = re.compile(r"/\S+\s*")
TOPIC_RE = re.compile("(" + KEY + r")(?=$|[\s:,.\u2013\u2014-])[\s:,.\u2013\u2014-]*(.*)")
# what is written in the user's name without the user: notifications, output of a `!` command
HARNESS_RE = re.compile(r"\s*(<(system-reminder|task-notification|local-command|bash-)|\[Request interrupted)")
COMMIT_RE = re.compile(r"\bgit\b[^|;&\n]*\scommit\b")

TITLE_MAX = 120
REPLY_MAX = 8000  # characters of an agent's answer; one in a hundred is longer
PAUSE = 30 * 60  # a longer silence is not work
SYNTHETIC = "<synthetic>"  # Claude Code's own lines written in the model's name, no request behind them
# How a price is divided between two tasks of one session: input, output, cache read, cache write.
# A ratio of the kinds of tokens to each other, not a price list - the sum comes from Claude Code.
WEIGHTS = (1, 5, 0.1, 2)


def ticket_of_args(args: str) -> str | None:
    """The ticket `/feature:start` was given - an ID or a Jira address, with nothing but flags and
    their values before it. Further on it is a description that happens to mention one."""
    flag = False
    for word in args.split():
        url = URL_RE.match(word)
        if url:
            return url.group(1).upper()
        if KEY_RE.fullmatch(word):
            return word.rstrip(".,;:").upper()
        if not word.startswith("--") and not flag:
            return None
        flag = word.startswith("--")
    return None


def ticket_of_branch(branch: str) -> str | None:
    m = BRANCH_RE.search(branch or "")
    return m.group(1).upper() if m else None


def seconds(ts) -> float:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return 0.0


def one_line(text: str) -> str:
    line = next((x.strip() for x in text.splitlines() if x.strip()), "")
    return line[:TITLE_MAX] + ("\u2026" if len(line) > TITLE_MAX else "")


def text_of(content) -> str | None:
    """What the user typed; None when the line carries a tool result instead."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list) or any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
        return None
    return "\n".join(b.get("text") or "" for b in content if isinstance(b, dict) and b.get("type") == "text")


# --- reading one file ---

def said(msg) -> tuple[str | None, bool]:
    """What a line of an agent answers with - its text, or what it hands over through a tool - and
    whether it was the tool."""
    out, handed = None, False
    content = msg.get("content") if isinstance(msg, dict) else None
    for b in content if isinstance(content, list) else []:
        if not isinstance(b, dict):
            continue
        given = b.get("input")
        tool = b.get("type") == "tool_use"
        if b.get("type") == "text":
            text = b.get("text")
        elif b.get("name") == "SubagentHandback" and isinstance(given, dict):
            text = given.get("message")
        elif b.get("name") == "StructuredOutput":
            text = json.dumps(given, ensure_ascii=False, indent=2)
        else:
            continue
        text = str(text or "").strip()[:REPLY_MAX + 1]  # one more tells that it was cut
        if text and (tool or not handed):
            out, handed = text, tool
    return out, handed


class Reader:
    """Reads a growing .jsonl from where the last pass stopped. Everything read is kept in memory
    and `snapshot()` is what leaves it, so a reader in one thread never sees another one's half-done
    pass."""

    def __init__(self, path: Path):
        self.path, self.lock = path, threading.Lock()
        self.clear()

    def clear(self):
        self.offset, self.request, self.shot = 0, None, None

    def read(self):
        with self.lock:
            try:
                size = self.path.stat().st_size
                if size < self.offset:  # rewritten from the start
                    self.clear()
                if size > self.offset:
                    with open(self.path, "rb") as f:
                        f.seek(self.offset)
                        for raw in f:
                            if not raw.endswith(b"\n"):  # still being written
                                break
                            self.offset += len(raw)
                            self.feed(raw)
                            self.shot = None
            except OSError:
                pass
            if self.shot is None:
                self.shot = self.snapshot()
            return self.shot

    def usage(self, e: dict, at: float) -> tuple | None:
        """(request, time, model, input, output, cache read, cache write), once per request: it is
        written as a line per content block, always in a row, each repeating the whole `usage`."""
        msg = e.get("message")
        u = msg.get("usage") if isinstance(msg, dict) else None
        req = e.get("requestId")
        if not isinstance(u, dict) or msg.get("model") == SYNTHETIC or (req and req == self.request):
            return None
        self.request = req
        return (req, at, msg.get("model") or "?", u.get("input_tokens") or 0, u.get("output_tokens") or 0,
                u.get("cache_read_input_tokens") or 0, u.get("cache_creation_input_tokens") or 0)


def parsed(raw: bytes) -> dict:
    try:
        e = json.loads(raw)
    except ValueError:
        return {}
    return e if isinstance(e, dict) else {}


class AgentReader(Reader):
    def clear(self):
        super().clear()
        self.first = self.last = 0.0
        self.replied = False
        self.gaps = []           # (from, to) of each silence longer than PAUSE
        self.reply = None        # what its launcher got: the last thing handed over, or said
        self.handed = False      # through a tool; what it says after that is not the answer
        self.reqs = []

    def feed(self, raw):
        if b'"timestamp"' not in raw:
            return
        e = parsed(raw)
        at = seconds(e.get("timestamp"))
        if not at:
            return
        # the file can open with lines copied from the session, carrying their old times, so the
        # agent starts at the line its first reply answers
        if not self.replied:
            self.replied = e.get("type") == "assistant"
            self.first = self.first if self.replied and self.first else at
        if self.last and at - self.last > PAUSE:
            self.gaps.append((self.last, at))
        self.last = max(self.last, at)
        r = self.usage(e, at)
        if r:
            self.reqs.append(r)
        if e.get("type") == "assistant":
            text, handed = said(e.get("message"))
            if text and (handed or not self.handed):
                self.reply, self.handed = text, handed

    def snapshot(self):
        try:
            meta = json.loads(self.path.with_suffix(".meta.json").read_text())
        except (OSError, ValueError):
            meta = {}
        kind = str(meta.get("agentType") or "")
        return {"start": self.first, "end": self.last, "reqs": tuple(self.reqs), "gaps": tuple(self.gaps), "type": kind,
                "reply": self.reply,
                "label": str(meta.get("description") or meta.get("workflowPhase") or kind or "agent")}


class Segment:
    """A stretch of a session spent on one thing: a ticket, or a topic, or not known yet."""

    def __init__(self, at: float, cwd: str, prompts: int = 0):
        self.start = self.end = at
        self.cwd = cwd
        self.ticket = self.topic = self.prompt = None
        self.started = False   # by /feature:start, which outweighs the branch it was typed on
        self.over = None       # why the ticket ended ("done", "left"), so the next topic is something else
        self.prompts = prompts
        self.mark = (0, 0, at)  # where the last prompt stood: requests, log, time
        self.known_at = None   # the number of prompts when it became known what this is
        self.reqs, self.phases, self.log, self.branches = [], [], [], []

    def copy(self) -> dict:
        d = {k: (tuple(v) if isinstance(v, list) else v) for k, v in vars(self).items()}
        d["phases"] = tuple(dict(p) for p in self.phases)
        return d


class SessionReader(Reader):
    def clear(self):
        super().clear()
        self.segs: list[Segment] = []
        self.branch = self.cwd = ""
        self.work = []           # (from, to) of each turn; it can span a change of the ticket
        self.off = []            # (from, to) when a turn was not work: a silence longer than PAUSE, or a wait
        self.waits = []          # (from, to) of each wait for the user's answer
        self.asked = {}          # id of a question -> when it was asked; it can be answered in a later read
        self.began = 0.0         # when the request being read started, or the time of a line without one
        self.last = 0.0
        self.flow = False        # flow-status reports in this session, so nothing has to be guessed
        self.cost = None         # {"models": {model: usd}, "unknown": bool} of the last cost-state
        self.cost_at = 0.0       # the line has no time of its own; the one before it stands in
        self.unpriced = False    # requests after the last cost-state

    def snapshot(self):
        return {"id": self.path.stem, "segments": tuple(s.copy() for s in self.segs), "work": tuple(self.work),
                "off": tuple(self.off), "waits": tuple(self.waits), "cost": self.cost,
                "cost_at": self.cost_at, "unpriced": self.unpriced}

    def feed(self, raw):
        # tool results are most of the archive and say nothing here beyond the branch, so only
        # the kinds of line that are used get decoded; 0.0 is "no time", kept out of the axis
        if b'"cost-state"' in raw[:200]:
            e = parsed(raw)
            if e.get("type") == "cost-state":
                models: dict[str, float] = {}
                for m, v in (e.get("modelUsage") or {}).items():
                    if isinstance(v, dict):
                        models[normal(m)] = models.get(normal(m), 0.0) + float(v.get("costUSD") or 0)
                self.cost = {"models": models, "unknown": bool(e.get("hasUnknownModelCost"))}
                self.cost_at, self.unpriced = self.last, False
            return
        if b'"timestamp"' not in raw:
            return
        e = parsed(raw)
        kind, at = e.get("type"), seconds(e.get("timestamp"))
        if not at or e.get("isSidechain") or kind not in ("user", "assistant", "system"):
            return
        # other kinds of line do not break a silence: a sleeping laptop wakes up for a second now and
        # then and writes `api-request` retries through the night
        if self.last and at - self.last > PAUSE:
            self.off.append((self.last, at))
        self.last = max(self.last, at)
        self.cwd = e.get("cwd") or self.cwd
        msg = e.get("message") if isinstance(e.get("message"), dict) else {}
        if kind == "system":
            if e.get("subtype") == "turn_duration":
                try:
                    self.work.append((at - float(e["durationMs"]) / 1000, at))
                except (KeyError, TypeError, ValueError):
                    pass
            return
        if not self.segs:
            self.segs.append(Segment(at, self.cwd))
        if kind == "user" and not e.get("isMeta") and not e.get("isCompactSummary"):
            self.typed(text_of(msg.get("content")), at)
        self.on_branch(e.get("gitBranch") or "", at)
        self.segs[-1].end = max(self.segs[-1].end, at)
        blocks = [b for b in msg["content"] if isinstance(b, dict)] if isinstance(msg.get("content"), list) else []
        for b in blocks:
            if b.get("type") == "tool_use" and b.get("name") == ASK:
                self.asked[b.get("id")] = at
            elif b.get("type") == "tool_result" and b.get("tool_use_id") in self.asked:
                self.waits.append((self.asked.pop(b["tool_use_id"]), at))
                self.off.append(self.waits[-1])
        self.began = at
        if kind == "assistant":
            r = self.usage(e, at)
            if r:
                self.segs[-1].reqs.append(r)
                self.unpriced = True
            reqs = self.segs[-1].reqs
            if reqs and reqs[-1][0] and reqs[-1][0] == e.get("requestId"):
                self.began = reqs[-1][1]
            for b in blocks:
                if b.get("type") == "tool_use":
                    self.tool(str(b.get("name")), b.get("input") if isinstance(b.get("input"), dict) else {}, at)

    # --- what a line says about the work ---

    def typed(self, text, at):
        if not text:
            return
        cmd = COMMAND_RE.search(text) if text.lstrip().startswith("<command-") else None
        if cmd:
            args = ARGS_RE.search(text)
            name, args = cmd.group(1), args.group(1).strip() if args else ""
        elif text.startswith("/" + START):
            name, args = START, text[len(START) + 1:].strip()
        elif HARNESS_RE.match(text):
            return
        else:
            name = None
        said = one_line(f"/{name} {args}" if name else text)
        s = self.segs[-1]
        s.prompts += 1
        s.mark = (len(s.reqs), len(s.log), at)
        if not s.prompt or COMMAND_ONLY_RE.fullmatch(s.prompt):  # `/clear` names nothing
            s.prompt = said
        s.log.append((at, "prompt", said))
        if name:
            self.launched(name, args, at)

    def tool(self, name, inp, at):
        if name == FLOW:
            self.flow = True
            topic, phase = str(inp.get("topic") or "").strip(), inp.get("phase")
            if topic:
                self.on_topic(one_line(topic), at)
            if phase in PHASES or phase == DONE:
                self.phase(phase, at, False)
        elif name in LAUNCH:
            what = str(inp.get(LAUNCH[name]) or "")
            if what:
                note = what + (": " + str(inp["description"]) if inp.get("description") else "")
                self.segs[-1].log.append((at, name.lower(), one_line(note)))
                self.launched(what, str(inp.get("args") or ""), at)
        elif not self.flow:
            self.guess(name, inp, at)

    def launched(self, name, args, at):
        if name == START:
            self.on_start(ticket_of_args(args), at)
        step = next((step for p, step in AUTO if p.search(name)), None)
        if step:
            self.phase(step, at, False)

    def guess(self, name, inp, at):
        """Without flow-status the plan, the code and the commit leave only traces."""
        if name in ("Write", "Edit", "NotebookEdit"):
            path = str(inp.get("file_path") or inp.get("notebook_path") or "")
            reviewed = any(p["name"] in ("code-review", "security") for p in self.segs[-1].phases)
            self.phase("plan" if "/.claude/plans/" in path else "opravy" if reviewed else "implementace", at, True)
        elif name == "Bash" and COMMIT_RE.search(str(inp.get("command") or "")):
            self.phase("commit", at, True)

    def phase(self, name, at, estimated):
        s = self.segs[-1]
        if name == DONE:
            s.over = "done"
        elif s.over == "done":  # work went on after all
            s.over = None
        last = s.phases[-1] if s.phases else None
        if last and last["name"] == name:
            last["estimated"] = last["estimated"] and estimated
            return
        s.phases.append({"name": name, "at": at, "began": self.began or at, "estimated": estimated})
        s.log.append((at, "step", ("~" if estimated else "") + name))

    # --- what the work is ---

    def on_start(self, ticket, at):
        s = self.segs[-1]
        # with no ID in it, it is about the branch it was typed on, if that has one
        ticket = ticket or ticket_of_branch(self.branch)
        if ticket and s.ticket == ticket:
            s.started, s.over = True, None
            return
        # the prompt that led here belongs to the ticket, and so does whatever little the session
        # was taken for before - the branch it was opened on, a topic reported a moment earlier
        if s.started or s.prompts > 1 and s.known_at is not None:
            s = self.split(at)
        s.ticket, s.topic, s.started, s.over = ticket, None, True, None
        s.known_at, s.cwd = s.prompts, self.cwd
        self.seen_kind(ticket)

    def on_branch(self, branch, at):
        if not branch or branch == "HEAD" or branch == self.branch:
            return
        before, self.branch = ticket_of_branch(self.branch), branch
        ticket, s = ticket_of_branch(branch), self.segs[-1]
        if ticket and ticket != s.ticket:
            # a topic reported before its branch existed is the same work, unless it is finished
            if s.ticket or s.over:
                # the very first line: /feature:start typed while still on another ticket's branch
                if s.started and not before and len(s.branches) == 0:
                    s.branches.append(branch)
                    return
                s = self.split(at, here=True)
            s.ticket, s.known_at, s.cwd = ticket, s.prompts, self.cwd
            self.seen_kind(ticket)
        elif ticket:
            s.over = s.over if s.over == "done" else None  # back on it
        elif not ticket and before and before == s.ticket:
            s.over = "left"
        if branch not in s.branches:
            s.branches.append(branch)

    def on_topic(self, topic, at):
        s = self.segs[-1]
        if s.ticket and not s.over:
            s.topic = s.topic or topic
            return
        if topic == s.topic:
            return
        if s.ticket or s.topic:
            s = self.split(at)
        s.topic, s.known_at, s.cwd = topic, s.prompts, self.cwd

    @staticmethod
    def seen_kind(ticket):
        if ticket:
            _kinds.add(ticket.rpartition("-")[0])

    def split(self, at, here=False) -> Segment:
        """Opens a new segment. It starts with the prompt that led to it, unless what the old one
        is became known only after that prompt - then with the request at hand."""
        old = self.segs[-1]
        reqs, log, start = len(old.reqs), len(old.log), at
        if here:
            if old.prompts > 1 and old.mark[2] == at:  # the prompt came with the new branch
                reqs, log, start = old.mark
        else:
            if old.known_at is not None and old.known_at < old.prompts:
                reqs, log, start = old.mark
            elif old.reqs and old.reqs[-1][0] and old.reqs[-1][0] == self.request:
                reqs -= 1
        new = Segment(start, self.cwd, 1)
        new.reqs, old.reqs = old.reqs[reqs:], old.reqs[:reqs]
        new.log, old.log = old.log[log:], old.log[:log]
        new.phases = [p for p in old.phases if p["at"] >= start and not here]
        old.phases = [p for p in old.phases if p not in new.phases]
        new.prompt = next((text for _, kind, text in new.log if kind == "prompt"), None)
        if self.branch:
            new.branches.append(self.branch)
        old.end = min(old.end, start)
        self.segs.append(new)
        return new


_readers: dict[str, Reader] = {}
_readers_lock = threading.Lock()
_kinds: set[str] = set()  # `BL`, `ABC` - prefixes of the tickets started or branched for so far


def reader(cls, path: Path) -> Reader:
    with _readers_lock:
        r = _readers.get(str(path))
        if r is None:
            r = _readers[str(path)] = cls(path)
        return r


def reset():
    with _readers_lock:
        _readers.clear()
        _kinds.clear()


def identity(seg: dict) -> tuple[str | None, str | None]:
    """(ticket, topic) of a segment. A topic such as `ABC-1868 Export` names a ticket when some start
    or branch has a `ABC-` one; without that check `UTF-8 in the export` would be one too."""
    m = TOPIC_RE.fullmatch(seg["topic"] or "")
    ticket = m.group(1).upper() if m else None
    if not m or seg["ticket"] not in (None, ticket) or ticket.rpartition("-")[0] not in _kinds:
        return seg["ticket"], seg["topic"]
    return ticket, m.group(2) or None


def scan_session(path) -> dict:
    return reader(SessionReader, Path(path)).read()


def scan_agent(path) -> dict:
    return reader(AgentReader, Path(path)).read()


def current(path) -> dict | None:
    """What a session is on right now, for its card: the last step that is documented, no guesses."""
    segs = scan_session(path)["segments"]
    s = segs[-1] if segs else None
    ticket, topic = identity(s) if s else (None, None)
    if not ticket:
        return None
    step = next((p["name"] for p in reversed(s["phases"]) if not p["estimated"]), None)
    return {"ticket": ticket, "title": topic, "step": step}


# --- putting tasks together ---

def normal(model: str) -> str:
    """`claude-x-20260101` and `claude-x[1m]` are the model the transcript calls `claude-x`."""
    return re.sub(r"(\[.*\]|-\d{8})+$", "", model)


def agent_files(path: Path) -> list[Path]:
    """The transcripts of a session's agents, those of its workflows included."""
    nested = path.with_suffix("") / "subagents"
    return sorted(nested.rglob("agent-*.jsonl")) if nested.is_dir() else []


def idle(path: Path) -> list[tuple[float, float]]:
    """When the turns of a session went on and nobody worked: the question waited for the user or
    the laptop slept, and no agent was running either."""
    s = scan_session(path)
    off = merged(x for turn in s["work"] for x in clip(s["off"], *turn))
    busy = []
    for p in agent_files(path) if off else []:
        # most agents ran at another time; the first line and the last write tell without reading it all
        try:
            with open(p, "rb") as f:
                ran = seconds(parsed(f.readline()).get("timestamp")), p.stat().st_mtime
        except OSError:
            continue
        if not clip(off, *ran):
            continue
        a = scan_agent(p)
        busy += without([(a["start"], a["end"])], a["gaps"])
    return without(off, busy)


def collect(projects: Path) -> list[dict]:
    """Every session under ~/.claude/projects with its agents."""
    out = []
    for path in sorted(projects.glob("*/*.jsonl")):
        s = scan_session(path)
        if not s["segments"]:
            continue
        agents = [scan_agent(p) for p in agent_files(path)]
        out.append({**s, "agents": [a for a in agents if a["start"]]})
    return out


def weigh(reqs) -> dict[str, float]:
    out: dict[str, float] = {}
    for r in reqs:
        m = normal(r[2])
        out[m] = out.get(m, 0.0) + sum(w * v for w, v in zip(WEIGHTS, r[3:]))
    return out


def shares(cost: dict, weights: list[dict[str, float]]) -> list[float]:
    """The price of a session divided between its segments, model by model. Helper calls (titles,
    summaries) are in the price and not in the transcript, so a model nobody is seen using is
    divided by everything the segments used."""
    whole = [sum(w.values()) for w in weights]
    out = [0.0] * len(weights)
    for model, usd in cost["models"].items():
        part = [w.get(model, 0.0) for w in weights]
        if not sum(part):
            part = whole if sum(whole) else [1.0] + [0.0] * (len(weights) - 1)
        for i, p in enumerate(part):
            out[i] += usd * p / sum(part)
    return out


def build(sessions: list[dict], root_of, backlog=lambda root: {}, live=None) -> list[dict]:
    """The tasks, the most recently worked on first.

    root_of(cwd) -> (repository root, name), backlog(root) -> {id: (title, closed)},
    live -> {session id: "running" | "waiting"}
    """
    live, tasks = live or {}, {}
    for s in sessions:
        segs = s["segments"]
        starts = [g["start"] for g in segs]
        agents: list[list[dict]] = [[] for _ in segs]
        for a in s["agents"]:  # an agent belongs whole to what the session was on when it started
            agents[max(0, bisect_right(starts, a["start"]) - 1)].append(a)
        prices = [None] * len(segs)
        if s["cost"]:  # it covers what came before it; a ticket taken up later has no price yet
            until = s["cost_at"]
            paid = [i for i, g in enumerate(segs) if g["start"] <= until]
            if paid:
                part = shares(s["cost"], [weigh(r for r in (*segs[i]["reqs"], *(r for a in agents[i] for r in a["reqs"]))
                                                if r[1] <= until) for i in paid])
                for i, usd in zip(paid, part):
                    prices[i] = usd
        in_session = set()
        for i, (g, ag) in enumerate(zip(segs, agents)):
            root, name = root_of(g["cwd"])
            end = starts[i + 1] if i + 1 < len(segs) else float("inf")
            ticket, topic = identity(g)
            key = ticket or topic and "topic " + topic or f"session {s['id']} {i}"
            t = tasks.setdefault((root, key), {
                "id": hashlib.sha1(f"{root}\0{key}".encode()).hexdigest()[:16], "ticket": ticket,
                "root": root, "name": name, "topics": [], "prompts": [], "parts": []})
            t["topics"] += [topic] if topic else []
            t["prompts"] += [g["prompt"]] if g["prompt"] else []
            t["parts"].append({"session": s, "seg": g, "agents": ag, "usd": prices[i],
                               "work": without(clip(s["work"], g["start"], end), s["off"]),
                               "waits": clip(s["waits"], g["start"], end),
                               "now": live.get(s["id"]) if i == len(segs) - 1 else None})
            in_session.add((root, key))
        for k in in_session:
            tasks[k].setdefault("shared", []).append(len(in_session) > 1)
    out = [finish(t, backlog) for t in tasks.values()]
    return sorted((t for t in out if sum(t["tokens"]) or t["state"] in ("running", "waiting")),
                  key=lambda t: -t["last"])


def clip(spans, start: float, end: float) -> list[tuple[float, float]]:
    return [(max(a, start), min(b, end)) for a, b in spans if b > start and a < end]


def merged(spans) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def without(spans, holes) -> list[tuple[float, float]]:
    for a, b in holes:
        spans = [x for s, e in spans for x in ((s, min(e, a)), (max(s, b), e)) if x[1] > x[0]]
    return spans


def length(spans) -> int:
    return round(sum(b - a for a, b in spans))


def finish(t: dict, backlog) -> dict:
    title, closed = (backlog(t["root"]).get(t["ticket"]) if t["ticket"] else None) or (None, False)
    parts = sorted(t["parts"], key=lambda p: p["seg"]["start"])
    seen: dict[str, str] = {}   # request -> the session it was counted in; a forked session repeats some
    copied = False
    tokens, models, minutes = [0, 0, 0, 0], {}, {}

    def count(reqs, sid, agent):
        nonlocal copied
        total = [0, 0, 0, 0]
        for r in reqs:
            if r[0]:
                if r[0] in seen:
                    copied = copied or seen[r[0]] != sid
                    continue
                seen[r[0]] = sid
            for i in range(4):
                tokens[i] += r[3 + i]
                total[i] += r[3 + i]
            n = sum(r[3:])
            models[normal(r[2])] = models.get(normal(r[2]), 0) + n
            minutes.setdefault(int(r[1] // 60) * 60, [0, 0])[agent] += n
        return total

    runs: list[dict] = []
    log = []
    rows: list[tuple[dict, list, list]] = []  # (step, its work, its waits), still overlapping
    for p in parts:
        g, s = p["seg"], p["session"]
        # a step starts with the request that reported it, not with the line of the call: the text
        # before the call is a line of its own, and by its time the request would be the step before
        steps = [{"name": x["name"], "estimated": x["estimated"], "from": max(x["began"], g["start"])} for x in g["phases"]]
        if not steps or steps[0]["from"] > g["start"]:
            steps.insert(0, {"name": None, "estimated": False, "from": g["start"]})
        starts = [x["from"] for x in steps]

        def step_of(at):
            return max(0, bisect_right(starts, at) - 1)

        own: list[list] = [[] for _ in steps]
        agents: list[list[dict]] = [[] for _ in steps]
        for r in g["reqs"]:
            own[step_of(r[1])].append(r)
        busy = list(p["work"])
        for a in sorted(p["agents"], key=lambda a: a["start"]):
            spans = without([(a["start"], a["end"])], a["gaps"])
            busy += spans
            agents[step_of(a["start"])].append({**a, "spans": spans})
        end = max([g["end"], *(a["end"] for a in p["agents"])])
        for i, x in enumerate(steps):
            last = i + 1 == len(steps)
            x["to"] = end if last else starts[i + 1]
            until = float("inf") if last else x["to"]
            rows.append((x, clip(busy, x["from"], until), clip(p["waits"], x["from"], until)))
            x["own"] = count(own[i], s["id"], 0)
            x["agents"] = [{"label": a["label"], "type": a["type"], "from": a["start"], "to": a["end"],
                            "work": length(a["spans"]), "tokens": count(a["reqs"], s["id"], 1),
                            "reply": a["reply"] and a["reply"][:REPLY_MAX],
                            "cut": len(a["reply"] or "") > REPLY_MAX} for a in agents[i]]
        runs.append({"session": s["id"], "from": g["start"], "to": end, "steps": steps})
        log += [{"at": at, "kind": kind, "text": text} for at, kind, text in g["log"]]
    # two sessions at once are one hour, not two: the row that started first has it
    worked: list[tuple[float, float]] = []
    waited: list[tuple[float, float]] = []
    for x, work, waits in sorted(rows, key=lambda r: r[0]["from"]):
        work, waits = without(merged(work), worked), without(merged(waits), waited)
        x["work"], x["wait"] = length(work), length(waits)
        worked, waited = merged(worked + work), merged(waited + waits)
    for r in runs:
        r["steps"] = [x for x in r["steps"] if x["name"] == DONE or x["agents"] or x["work"] or x["wait"] or sum(x["own"])]
    phases = sorted((x for p in parts for x in p["seg"]["phases"]), key=lambda x: x["at"])
    step = phases[-1] if phases else None
    branches = list(dict.fromkeys(b for p in parts for b in p["seg"]["branches"]))
    now = {p["now"] for p in parts}
    state = ("running" if "running" in now else "waiting" if "waiting" in now
             else "done" if closed or step and step["name"] == DONE else "idle")
    return {
        "id": t["id"], "ticket": t["ticket"], "title": title or (t["topics"] + t["prompts"] + [""])[0],
        "root": t["root"], "name": t["name"], "state": state,
        "step": {"name": step["name"], "estimated": step["estimated"]} if step else None,
        # the branch a ticket was started from is not its own, unless it never got one
        "branches": [b for b in branches if ticket_of_branch(b) == t["ticket"]] or branches,
        "sessions": len({p["session"]["id"] for p in parts}),
        "first": runs[0]["from"], "last": max(r["to"] for r in runs),
        "tokens": tokens, "models": models, "cost": price(parts, any(t["shared"]) or copied),
        "work": sum(x["work"] for r in runs for x in r["steps"]),
        "buckets": [[m, *v] for m, v in sorted(minutes.items())],
        "runs": [r for r in runs if r["steps"]], "log": sorted(log, key=lambda x: x["at"]),
    }


def price(parts: list[dict], estimated: bool) -> dict:
    """What Claude Code itself counted. It writes that down when a session ends, so a running one
    has no price yet, or only that of the part before it was resumed."""
    sessions = {p["session"]["id"]: p["session"] for p in parts}
    missing = sum(1 for s in sessions.values() if not s["cost"])
    late = any(s["cost"] and (s["unpriced"] or s["cost"]["unknown"]
                              or any(r[1] > s["cost_at"] for a in s["agents"] for r in a["reqs"]))
               for s in sessions.values())
    known = [p["usd"] for p in parts if p["usd"] is not None]
    notes = []
    if missing and known:
        notes.append(f"{missing} of {len(sessions)} sessions without a price")
    if late:
        notes.append("work after the last recorded price is not in it")
    if known and estimated:
        notes.append("divided between tasks by tokens")
    return {"usd": sum(known) if known else None, "estimated": bool(known) and estimated,
            "incomplete": bool(known) and (bool(missing) or late), "notes": notes}


def summary(t: dict) -> dict:
    """A row of the list: the task without what only its detail draws."""
    return {k: v for k, v in t.items() if k not in ("runs", "log", "buckets", "models")}
