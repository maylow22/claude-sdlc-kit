#!/usr/bin/env python3
"""Live dashboard of every Claude Code session running on this machine.

Data sources:
  - ~/.claude/sessions/<pid>.json    -> sessions, pid/cwd/kind/status (liveness: the
                                       session's unix socket accepts a connection)
  - `claude agents --json`           -> waitingFor, for this server's own session
  - ~/.claude/projects/*/<sid>.jsonl -> tokens, model, effort, git branch, activity
  - .../<sid>/subagents/agent-*      -> subagent tree (agentType, spawnDepth, tokens)
  - ~/.claude/monitor/notify/*.json  -> Notification hook: session is waiting on the user
  - every transcript under projects/  -> the statistics view: tokens per project per day,
                                       and the tasks view (tools/tasks.py)

Nothing is registered at start-up and no state is kept between requests: every /api/state
re-reads all of the above, so a session older than the server appears on the next poll
like any other. That the session list is read from the registry rather than taken from
`claude agents --json` is what makes this true at all - see registry().

Run:  python3 claude_monitor.py [--port 8787] [--open]
"""

from __future__ import annotations

import argparse
import calendar
import glob
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))  # the tests load this file by its path
import tasks  # noqa: E402

PROJECTS = Path.home() / ".claude" / "projects"
SESSIONS = Path.home() / ".claude" / "sessions"
CONFIG = Path.home() / ".claude.json"
NOTIFY = Path.home() / ".claude" / "monitor" / "notify"
# A subagent that has not finished and has not written for this long is taken for
# stopped - interrupted, or its session gone. It is not 60 s: a foreground Bash call can
# legitimately run for ten minutes without a line reaching the transcript.
SUBAGENT_STALE_SEC = 15 * 60

# Safari's "Add to Dock" turns the dashboard into a standalone app, and takes its name
# and its icon from the manifest below - the <title> is no good for the name, it carries
# the count of sessions waiting on you. The artwork lives next to this script; see
# tools/make_icon.py.
APP_NAME = "Claudemon"
ASSETS = Path(__file__).resolve().parent.parent / "assets"
STATIC = {
    "/icon.svg": ("icon.svg", "image/svg+xml"),
    "/icon-32.png": ("icon-32.png", "image/png"),
    "/icon-180.png": ("icon-180.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
    "/icon-1024.png": ("icon-1024.png", "image/png"),
}

# `claude agents --json` -> waitingFor
WAITING_LABELS = {"input needed": "waiting for your input"}
# Notification hook matchers (see hooks/notification.py)
NOTIFY_LABELS = {
    "permission_prompt": "waiting for tool permission",
    "idle_prompt": "waiting for a prompt",
    "elicitation_dialog": "MCP dialog waiting for input",
}

# Context window sizes (source: claude-api skill). The whole Claude 5 family is
# 1M, Haiku 4.5 only 200K. Careful: the transcript's `message.model` does NOT carry
# the [1m] suffix, so the 1M tier cannot be told apart from the log - hence 1M as
# the default for the 5 family. Claude Code may auto-compact earlier (see
# `claude --autocompact`).
CONTEXT_LIMITS = {
    "claude-haiku-4-5": 200_000,
}
DEFAULT_LIMIT = 1_000_000

# Fields from ~/.claude.json -> cachedUsageUtilization.utilization.limits
LIMIT_LABELS = {"session": "session (5 h)", "weekly_all": "week, all models",
                "weekly_scoped": "week"}
# the tile carries the reset time, so the label only has to tell the three limits apart -
# what each window is: the 5 h block, the week, or the week of one model
LIMIT_TAGS = {"session": "5 h", "weekly_all": "week"}

_ORIGINS: set[str] = set()  # the `Host` values the page may carry, filled in by main()
_cache: dict[str, dict] = {}
_usage: dict = {"mtime": 0.0, "data": None}
# Nothing but `/usage` refreshes that cache, so the server runs it itself once the cache
# is this many seconds old (0 turns it off). Claude Code refetches only when its copy is
# over about a minute old, so a shorter interval buys nothing.
USAGE_REFRESH = int(os.environ.get("CLAUDE_MONITOR_USAGE_REFRESH") or 300)
# its own cwd, so the empty project folder Claude Code makes for it is one and stays one
USAGE_CWD = Path.home() / ".claude" / "monitor" / "usage"
_lock = threading.Lock()


def _fresh() -> dict:
    return {
        "offset": 0,
        "input": 0,
        "output": 0,
        "cache_read": 0,
        "cache_write": 0,
        "thinking": 0,
        "turns": 0,
        "context": 0,
        "model": None,
        "effort": None,
        "branch": None,
        "last_active": None,
        "last_agent": None,
        "phase": None,
        "tool": None,
        "req": None,
    }


AGENT_TEXT_MAX = 800


def agent_text(content) -> str:
    """Visible text of an assistant turn - thinking and tool_use blocks skipped."""
    if not isinstance(content, list):
        return ""
    txt = "\n".join(
        b.get("text", "")
        for b in content
        if isinstance(b, dict) and b.get("type") == "text"
    ).strip()
    return (txt[:AGENT_TEXT_MAX] + "\u2026") if len(txt) > AGENT_TEXT_MAX else txt


def epoch(ts: str | None) -> float:
    """A transcript timestamp (ISO 8601, UTC) in epoch seconds; 0 when there is none."""
    try:
        return float(calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")))
    except (TypeError, ValueError):
        return 0.0


def scan(path: str) -> dict:
    """Read only the lines added since the last call and update the aggregates."""
    try:
        size = os.stat(path).st_size
    except OSError:
        return _fresh()

    c = _cache.get(path)
    if c is None or size < c["offset"]:  # new file or truncation
        c = _cache[path] = _fresh()
    if size == c["offset"]:
        return c

    with open(path, "rb") as f:
        f.seek(c["offset"])
        data = f.read()
    cut = data.rfind(b"\n")
    if cut == -1:
        return c
    c["offset"] += cut + 1

    for raw in data[:cut].split(b"\n"):
        if not raw:
            continue
        try:
            e = json.loads(raw)
        except ValueError:
            continue
        # Only a prompt, a tool result or a reply is somebody working in the session. Claude
        # Code writes lines of its own too - an `away_summary` minutes after a turn, a
        # `bridge_status` on a reconnect, untimestamped titles and modes rewritten into many
        # idle transcripts at once - so neither the file's mtime nor its last timestamp says
        # when the session was last active.
        if e.get("type") in ("user", "assistant") and e.get("timestamp"):
            c["last_active"] = e["timestamp"]
        if e.get("gitBranch"):
            c["branch"] = e["gitBranch"]
        if e.get("effort"):
            c["effort"] = e["effort"]
        msg = e.get("message")
        if not isinstance(msg, dict):
            continue
        if e.get("type") == "assistant":
            # Turns that only think or call tools keep the previous reply. A subagent
            # transcript is all sidechain - its last reply is the report the
            # orchestrator gets, and that is where the verdict is read from.
            said = agent_text(msg.get("content"))
            if said:
                c["last_agent"] = {"text": said, "ts": e.get("timestamp")}
            # one line per content block, so a turn that ends in a tool call is still
            # "thinking" on its first blocks - the last line decides
            content = msg.get("content")
            tools = [b.get("name") for b in content if isinstance(b, dict)
                     and b.get("type") == "tool_use"] if isinstance(content, list) else []
            if tools:
                c["phase"], c["tool"] = "tool", tools[-1]
            elif msg.get("stop_reason") == "end_turn":
                c["phase"] = "done"
            else:
                c["phase"] = "thinking"
        elif e.get("type") == "user":
            c["phase"] = "thinking"  # a tool result or a prompt - the model's turn again
        u = msg.get("usage")
        if not isinstance(u, dict):
            continue
        # one request, one line per content block, each repeating the whole `usage` - see
        # stats_scan(), which reads the archive the same way
        req = e.get("requestId")
        if req and req == c["req"]:
            continue
        c["req"] = req
        inp = u.get("input_tokens", 0)
        cr = u.get("cache_read_input_tokens", 0)
        cw = u.get("cache_creation_input_tokens", 0)
        c["input"] += inp
        c["output"] += u.get("output_tokens", 0)
        c["cache_read"] += cr
        c["cache_write"] += cw
        c["thinking"] += (u.get("output_tokens_details") or {}).get("thinking_tokens", 0)
        c["turns"] += 1
        c["context"] = inp + cr + cw  # last turn = current window occupancy
        if msg.get("model"):
            c["model"] = msg["model"]
    return c


def read_notify(session_id: str, mtime: float) -> dict | None:
    """Notification hook record. Valid until the transcript moves past it - once the
    user answers, the transcript gets written to and the record goes stale."""
    try:
        rec = json.loads((NOTIFY / f"{session_id}.json").read_text())
    except (OSError, ValueError):
        return None
    return rec if rec.get("ts", 0) > mtime else None


def attention(session: dict, session_id: str, mtime: float) -> dict | None:
    """Is the session waiting on the user, and why? The Notification hook knows the
    reason more precisely (which tool wants permission); the CLI status works even
    without the hook."""
    rec = read_notify(session_id, mtime)
    # `idle_prompt` fires 60 s after the last transcript write - which a session busy
    # with its own subagents reaches without the user being asked anything (nothing is
    # written to the main transcript while a subagent runs, so the record never goes
    # stale either). The CLI knows the session is working; a permission or MCP dialog
    # happens mid-turn and stays valid while busy.
    if rec and rec.get("kind") == "idle_prompt" and session.get("status") == "busy":
        rec = None
    if rec:
        kind = rec.get("kind") or "?"
        return {
            "kind": kind,
            "label": NOTIFY_LABELS.get(kind, kind),
            "detail": rec.get("message") or "",
            "since": rec["ts"],
        }
    if session.get("status") == "waiting":
        wf = session.get("waitingFor") or ""
        return {
            "kind": "waiting",
            "label": WAITING_LABELS.get(wf, wf or "waiting for the user"),
            "detail": "",
            "since": mtime,
        }
    return None


def transcript(session_id: str) -> str | None:
    hits = glob.glob(str(PROJECTS / "*" / f"{session_id}.jsonl"))
    return hits[0] if hits else None


def subagents(transcript_path: str, session_id: str) -> list[dict]:
    d = Path(transcript_path).parent / session_id / "subagents"
    if not d.is_dir():
        return []
    now = time.time()
    out = []
    for meta_path in d.glob("agent-*.meta.json"):
        try:
            meta = json.loads(meta_path.read_text())
        except (OSError, ValueError):
            continue
        jsonl = str(meta_path).replace(".meta.json", ".jsonl")
        t = scan(jsonl) if os.path.exists(jsonl) else _fresh()
        try:
            mtime = os.stat(jsonl).st_mtime
        except OSError:
            mtime = meta_path.stat().st_mtime
        out.append(
            {
                "id": meta_path.name[len("agent-") : -len(".meta.json")],
                "type": meta.get("agentType") or "?",
                "desc": meta.get("description") or "",
                "depth": meta.get("spawnDepth", 1),
                "model": t["model"],
                "turns": t["turns"],
                "tokens": {k: t[k] for k in ("input", "output", "cache_read", "cache_write")},
                "context": t["context"],
                "contextLimit": CONTEXT_LIMITS.get(t["model"] or "", DEFAULT_LIMIT),
                "mtime": mtime,
                "state": "stopped" if t["phase"] != "done" and now - mtime > SUBAGENT_STALE_SEC
                else t["phase"] or "thinking",
                "tool": t["tool"],
            }
        )
    out.sort(key=lambda a: a["mtime"], reverse=True)
    return out


def _parse_usage() -> dict | None:
    try:
        raw = json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        return None
    cu = raw.get("cachedUsageUtilization") or {}
    limits = []
    for lim in (cu.get("utilization") or {}).get("limits") or []:
        if not isinstance(lim, dict):
            continue
        kind = str(lim.get("kind") or "?")
        label = LIMIT_LABELS.get(kind, kind)
        model = ((lim.get("scope") or {}).get("model") or {}).get("display_name")
        limits.append(
            {
                "label": f"{label} {model}" if model else label,
                "tag": model or LIMIT_TAGS.get(kind, ""),
                "percent": lim.get("percent") or 0,
                "severity": lim.get("severity") or "normal",
                "resetsAt": lim.get("resets_at"),
                "active": bool(lim.get("is_active")),
            }
        )
    if not limits:
        return None
    tier = (raw.get("oauthAccount") or {}).get("userRateLimitTier") or ""
    return {
        "plan": tier.replace("default_", "").replace("claude_", "").replace("_", " "),
        "fetchedAt": (cu.get("fetchedAtMs") or 0) / 1000,
        "limits": limits,
    }


def read_usage() -> dict | None:
    """Plan utilization (what /usage shows). Claude Code caches it in ~/.claude.json;
    we never query the API ourselves, so the number is only as fresh as the cache -
    which is why fetchedAt travels with it.

    Claude Code rewrites that file in place, so a read can land on a half-written one
    and parse to nothing. That must not blank the three plan tiles: a failed read keeps
    the last good snapshot and leaves mtime untouched, so the next tick tries again."""
    try:
        mtime = os.stat(CONFIG).st_mtime
    except OSError:
        return _usage["data"]
    if _usage["mtime"] != mtime:
        data = _parse_usage()
        if data is None:
            return _usage["data"]
        _usage["mtime"] = mtime
        _usage["data"] = data
    return _usage["data"]


def refresh_usage() -> None:
    """Keep the plan tiles fresh by running `/usage` headless whenever the cache is older
    than USAGE_REFRESH - a `/usage` typed in any session resets the clock as well.

    No session persistence, so no transcript lands in the statistics. And
    CLAUDE_MONITOR_AUTOSTART=0, because the SessionStart hook of that headless session
    would otherwise restart this very server."""
    claude = shutil.which("claude")
    if not claude or USAGE_REFRESH <= 0:
        return
    env = {**os.environ, "CLAUDE_MONITOR_AUTOSTART": "0"}
    while True:
        u = read_usage()
        age = time.time() - (u["fetchedAt"] if u else 0)
        if age < USAGE_REFRESH:
            time.sleep(USAGE_REFRESH - age)
            continue
        try:
            USAGE_CWD.mkdir(parents=True, exist_ok=True)
            subprocess.run([claude, "-p", "--no-session-persistence", "/usage"],
                           cwd=USAGE_CWD, env=env, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            pass  # logged out, offline - the tiles keep the old cache and say how old
        # a run that did not move the cache must not turn into a busy loop
        time.sleep(USAGE_REFRESH)


def code_version() -> str:
    """vYYYYMMDD-commit of the checkout this script runs from - the date is the
    commit's, not today's, so the same code always reports the same version. The
    plugin can be installed outside git, then only the file date is known."""
    here = Path(__file__).resolve()
    try:
        r = subprocess.run(
            ["git", "-C", str(here.parent), "log", "-1",
             "--format=v%cd-%h", "--date=format:%Y%m%d"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return time.strftime("v%Y%m%d", time.localtime(here.stat().st_mtime))


def plugin_version() -> str | None:
    """The version in plugin.json - what `claude plugin update` compares, and so what tells
    an install apart where the commit cannot: the plugin cache is not a git checkout."""
    try:
        return json.loads((ASSETS.parent / ".claude-plugin" / "plugin.json").read_text())["version"]
    except (OSError, ValueError, KeyError):
        return None


def git_branch(cwd: str, cache: dict[str, str | None]) -> str | None:
    """Live branch of the working directory. A branch belongs to the worktree, not
    the session - the one recorded in the transcript is stale for idle sessions."""
    if cwd in cache:
        return cache[cwd]
    b = None
    try:
        r = subprocess.run(
            ["git", "-C", cwd, "branch", "--show-current"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if r.returncode == 0:
            b = r.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        pass
    cache[cwd] = b
    return b


# The hosts whose web address is a plain https://<host>/<owner>/<repo> of the remote, in
# every form git writes one. Nothing is guessed for a host that is not listed - a link that
# opens the wrong page is worse than a repository name that is not a link at all.
WEB_HOSTS = ("github.com", "bitbucket.org")
REMOTE_RE = re.compile(r"^(?:(?:https|ssh|git)://)?(?:[^@/]+@)?([^/:]+)[:/](.+?)(?:\.git)?/?$")
OWNER_REPO_RE = re.compile(r"[\w.-]+/[\w.-]+")


def web_url(remote: str) -> str | None:
    """https://<host>/<owner>/<repo> out of `git@github.com:owner/repo.git`,
    `https://bitbucket.org/team/repo.git` or `ssh://git@github.com/owner/repo`. The
    address is built from the host and the path, never passed through from the remote:
    whatever the config holds, what reaches the page is a URL this function composed."""
    m = REMOTE_RE.match(remote.strip())
    if not m:
        return None
    host, path = m.group(1).lower(), m.group(2)
    if host not in WEB_HOSTS or not OWNER_REPO_RE.fullmatch(path):
        return None
    return f"https://{host}/{path}"


def git_repo(
    cwd: str, cache: dict[str, tuple[str, str | None, str | None]]
) -> tuple[str, str | None, str | None]:
    """(repository, worktree) of the working directory. A linked worktree is a directory of
    its own - `claude-sdlc-kit-BL-11` beside `claude-sdlc-kit` - so the basename of the cwd
    names the checkout, not the repository; what the two share is the common git dir.

    That dir only names the repository when it is the repository's own `.git`: a submodule
    and a bare repo keep theirs elsewhere, and those are repositories in their own right, so
    their toplevel is the answer. Outside a repository there is only the directory.

    The third value is the web address of `origin`, where the host has one this knows."""
    if cwd in cache:
        return cache[cwd]
    repo, wt, url = os.path.basename(cwd) or "?", None, None
    try:
        r = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--path-format=absolute",
             "--show-toplevel", "--git-common-dir"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if r.returncode == 0:
            top, _, common = r.stdout.strip().partition("\n")
            root = os.path.dirname(common) if common.endswith("/.git") else top
            if root:
                repo = os.path.basename(root) or repo
                if os.path.realpath(top) != os.path.realpath(root):
                    wt = os.path.basename(top)
            # a worktree shares the config, so origin is the repository's either way
            r = subprocess.run(
                ["git", "-C", cwd, "config", "--get", "remote.origin.url"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if r.returncode == 0:
                url = web_url(r.stdout)
    except (OSError, subprocess.SubprocessError):
        pass
    cache[cwd] = (repo, wt, url)
    return repo, wt, url


# --- The pull request the branch has open, through `gh` ---
# Asking is a network call, and a tick must never wait on one: build_state() reads the
# cache and a worker fills it behind the answer it already gave. A branch therefore has
# no badge on the tick it first appears on, and one on the next.
PR_TTL = 180  # a PR is opened once - re-asking about a branch that has one is a formality
PR_MISS_TTL = 900  # most branches never get one, and that answer is the expensive one
_pr: dict[tuple[str, str], dict | None] = {}
_pr_at: dict[tuple[str, str], float] = {}
_pr_busy: set[tuple[str, str]] = set()
_pr_lock = threading.Lock()
_gh_ok = True  # a machine without `gh` says so once, and is not asked again


def _pr_fetch(key: tuple[str, str], cwd: str, branch: str) -> None:
    global _gh_ok
    pr = None
    try:
        r = subprocess.run(
            ["gh", "pr", "list", "--head", branch, "--state", "open",
             "--json", "number,url", "--limit", "1"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=20,
        )
        if r.returncode == 0:
            for got in json.loads(r.stdout or "[]")[:1]:
                pr = {"number": got["number"], "url": got["url"]}
    except FileNotFoundError:
        _gh_ok = False
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        pass  # not logged in, no remote access, a repo gh does not host - all the same here
    with _pr_lock:
        _pr[key] = pr
        _pr_at[key] = time.time()
        _pr_busy.discard(key)


def pull_request(cwd: str, branch: str | None, url: str | None) -> dict | None:
    """The open PR of the branch, from a cache the worker above keeps warm. Only for a
    github.com remote: `gh` is the one forge CLI that may be lying around, and asking it
    about a repository it does not host is a slow way to be told no."""
    if not (_gh_ok and branch and url and url.startswith("https://github.com/")):
        return None
    key = (cwd, branch)
    with _pr_lock:
        pr = _pr.get(key)
        if time.time() - _pr_at.get(key, 0) > (PR_TTL if pr else PR_MISS_TTL) \
                and key not in _pr_busy:
            _pr_busy.add(key)
            threading.Thread(target=_pr_fetch, args=(key, cwd, branch), daemon=True).start()
        return pr


# The .app that a process ultimately belongs to - "Cursor" out of
# /Applications/Cursor.app/Contents/MacOS/Cursor.
APP_RE = re.compile(r"/([^/]+)\.app/Contents/MacOS/")
MAX_ANCESTRY = 12


def proc_table() -> dict[int, tuple[int, str, str]]:
    """pid -> (ppid, tty, command) for every process; one ps call per tick."""
    try:
        r = subprocess.run(
            ["ps", "-Ao", "pid=,ppid=,tty=,command="],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    out: dict[int, tuple[int, str, str]] = {}
    for line in r.stdout.splitlines():
        f = line.split(None, 3)
        if len(f) < 4:
            continue
        try:
            out[int(f[0])] = (int(f[1]), f[2], f[3])
        except ValueError:
            continue
    return out


def host(pid: int | None, procs: dict) -> dict | None:
    """Which terminal window is this session sitting in? Walk the parent chain
    (claude -> zsh -> pty-host -> Cursor.app) until an .app turns up. Under tmux or
    over ssh nothing owns the session any more and there is nothing to focus."""
    if not pid:
        return None
    tty = (procs.get(pid) or (0, "", ""))[1]
    seen = 0
    while pid > 1 and seen < MAX_ANCESTRY:
        e = procs.get(pid)
        if not e:
            return None
        m = APP_RE.search(e[2])
        if m:
            return {"app": m.group(1), "tty": tty if tty not in ("??", "-") else ""}
        pid, seen = e[0], seen + 1
    return None


def _q(s: str) -> str:
    """AppleScript string literal."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


# An editor keeps one window per open folder, so `open -a <editor> <cwd>` lands on
# the very window the session runs in - and unlike System Events it needs no
# Accessibility grant. A terminal emulator would just open a new window instead.
EDITORS = {"Cursor", "Code", "VSCodium", "Windsurf", "Zed", "Positron"}


def tab_script(app: str, dev: str) -> str | None:
    """Terminal and iTerm publish the tty of every tab, so the exact tab can be
    raised - the only two apps where focus is precise rather than approximate."""
    if app == "Terminal":
        return f'''tell application "Terminal"
  activate
  repeat with w in windows
    repeat with t in tabs of w
      if tty of t is {_q(dev)} then
        set selected of t to true
        set index of w to 1
        return "tab"
      end if
    end repeat
  end repeat
end tell
return "app"'''
    if app.startswith("iTerm"):
        return f'''tell application {_q(app)}
  activate
  repeat with w in windows
    repeat with t in tabs of w
      repeat with s in sessions of t
        if tty of s is {_q(dev)} then
          select w
          select t
          select s
          return "tab"
        end if
      end repeat
    end repeat
  end repeat
end tell
return "app"'''
    return None


def _run(cmd: list[str]) -> tuple[bool, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    if r.returncode == 0:
        return True, r.stdout.strip()
    err = r.stderr.strip().splitlines()
    return False, err[-1] if err else "failed"


def focus(pid: int, cwd: str) -> dict:
    """Bring the terminal window this session runs in to the front."""
    h = host(pid, proc_table())
    if not h:
        return {"ok": False, "error": "no terminal app owns this session"}
    app = h["app"]
    script = tab_script(app, f"/dev/{h['tty']}") if h["tty"] else None
    if script:
        ok, out = _run(["osascript", "-e", script])
        scope = out or "app"
    elif app in EDITORS and cwd:
        # The only value from the request that ends up used as a path. No shell is
        # involved, but `open` reads an argument starting with a dash as a switch, so
        # it is matched against the directories the server itself listed as sessions.
        if cwd not in {s.get("cwd", "") for s in registry()}:
            return {"ok": False, "error": "unknown session directory"}
        ok, out = _run(["open", "-a", app, cwd])
        scope = "window"
    else:
        ok, out = _run(["osascript", "-e", f"tell application {_q(app)} to activate"])
        scope = "app"
    return {"ok": True, "app": app, "scope": scope} if ok else {"ok": False, "error": out}


def agents_json() -> list[dict]:
    """`claude agents --json`, which answers for the caller's own session only - see
    registry(). Kept for `waitingFor`, which the registry files do not carry."""
    try:
        raw = subprocess.run(
            ["claude", "agents", "--json"], capture_output=True, text=True, timeout=20
        )
        return json.loads(raw.stdout) if raw.returncode == 0 else []
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


SOCKET_TIMEOUT = 0.25


def alive(path: str) -> bool:
    """Is a session still behind its messaging socket? A live one listens; a session that
    died leaves the socket file behind and it refuses the connection. Nothing about the
    process is asked, which is the point - see registry()."""
    if not path or not os.path.exists(path):
        return False
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(SOCKET_TIMEOUT)
    try:
        s.connect(path)
        return True
    except OSError:
        return False
    finally:
        s.close()


def registry() -> list[dict]:
    """Every session on the machine, read from ~/.claude/sessions/<pid>.json.

    `claude agents --json` is the obvious source and used to be the only one, but it
    answers with the caller's own session and nothing else: Claude Code confines a session
    to its own process tree, so the liveness check behind that listing comes back EPERM
    for every *other* session - live or not - and they are all pruned away. A dashboard
    started by a SessionStart hook therefore showed exactly one card, its own, while half
    a dozen sessions were running.

    The registry files are readable and the sockets accept a connection from inside that
    confinement, so this reads the one and tests the other. `waitingFor` is the single
    field the files do not carry; build_state() overlays it from the CLI where it can.
    """
    out = []
    for f in SESSIONS.glob("*.json"):
        try:
            s = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if s.get("sessionId") and alive(s.get("messagingSocketPath") or ""):
            out.append(s)
    # one pid, one session: a recycled pid can leave two files behind, and the fresher
    # record is the one that still means something
    best: dict[int, dict] = {}
    for s in out:
        cur = best.get(s.get("pid"))
        if not cur or s.get("updatedAt", 0) > cur.get("updatedAt", 0):
            best[s.get("pid")] = s
    return list(best.values())


# `shell` is the user in the session's shell mode, not the agent computing - and the
# session stays on it until something else happens, so counting it as work leaves a
# spinner on a card that has been sitting at the prompt for hours.
IDLE_STATUS = {"idle", "waiting", "shell", None}


def working(status: str | None) -> bool:
    """The status vocabulary is open-ended - `busy`, `idle`, `waiting` and `shell` have all
    turned up - so a session is working unless it is plainly not, and a status nobody here
    has seen yet still lands on the right side of the sort and of the count."""
    return status not in IDLE_STATUS


def build_state() -> dict:
    sessions = []
    branches: dict[str, str | None] = {}
    repos: dict[str, tuple[str, str | None, str | None]] = {}
    roots: dict[str, str | None] = {}  # cwd -> the backlog's repository root, if any
    procs = proc_table()
    # `waitingFor` is the one field the registry files do not carry, so the CLI listing is
    # an overlay for that field and for nothing else. It used to be merged whole, which
    # silently handed the CLI the `status` too - and the CLI reports a coarser vocabulary
    # than the files do (a session sitting in `shell` comes back as `busy`), so a session
    # nobody was working in spun the busy spinner for as long as it stayed open.
    waiting = {a.get("sessionId"): a for a in agents_json()}
    for s in registry():
        sid = s.get("sessionId", "")
        wf = (waiting.get(sid) or {}).get("waitingFor")
        if wf is not None:
            s = {**s, "waitingFor": wf}
        path = transcript(sid)
        t = scan(path) if path else _fresh()
        limit = CONTEXT_LIMITS.get(t["model"] or "", DEFAULT_LIMIT)
        try:
            mtime = os.stat(path).st_mtime if path else 0
        except OSError:
            mtime = 0
        active = epoch(t["last_active"]) or mtime  # mtime only before the first prompt
        subs = subagents(path, sid) if path else []
        backlog_root(s.get("cwd", ""), roots)  # for the tab count below; walks up, reads only a backlog/README.md
        branch = git_branch(s.get("cwd", ""), branches) or t["branch"]
        repo, worktree, repo_url = git_repo(s.get("cwd", ""), repos)
        pr = pull_request(s.get("cwd", ""), branch, repo_url)
        att = attention(s, sid, mtime)
        if att:  # only a waiting session shows what it last said
            att["lastAgent"] = t["last_agent"]
        sessions.append(
            {
                "name": s.get("name") or sid[:8],
                "sessionId": sid,
                "pid": s.get("pid"),
                "kind": s.get("kind"),
                "status": s.get("status"),
                "working": working(s.get("status")),
                "attention": att,
                "cwd": s.get("cwd", ""),
                "repo": repo,
                "repoUrl": repo_url,
                "worktree": worktree,
                "startedAt": s.get("startedAt"),
                "branch": branch,
                "pr": pr,
                "model": t["model"],
                "effort": t["effort"],
                "task": tasks.current(path) if path else None,
                "turns": t["turns"],
                "context": t["context"],
                "contextLimit": limit,
                "tokens": {
                    k: t[k]
                    for k in ("input", "output", "cache_read", "cache_write", "thinking")
                },
                "active": active,
                "host": (host(s.get("pid"), procs) or {}).get("app"),
                "subagents": subs,
            }
        )

    sessions.sort(key=lambda s: (not s["attention"], not working(s["status"]), -s["active"]))
    totals = {
        "sessions": len(sessions),
        "waiting": sum(1 for s in sessions if s["attention"]),
        "busy": sum(1 for s in sessions if working(s["status"])),
        "subagents": sum(len(s["subagents"]) for s in sessions),
        "output": sum(s["tokens"]["output"] for s in sessions),
        "input": sum(s["tokens"]["input"] for s in sessions),
        "cache_read": sum(s["tokens"]["cache_read"] for s in sessions),
        "cache_write": sum(s["tokens"]["cache_write"] for s in sessions),
        "thinking": sum(s["tokens"]["thinking"] for s in sessions),
        "turns": sum(s["turns"] for s in sessions),
        "context": sum(s["context"] for s in sessions),
        "work": work_today(),
        # how many open projects have a backlog at all - on a machine with none the board
        # would be an empty page behind a tab, so the page leaves the tab out. The same
        # test the board itself uses: a file that parses to nothing is not a backlog.
        "backlogs": sum(
            1 for r in {r for r in roots.values() if r}
            if has_backlog(r)
        ),
    }
    return {
        "now": time.time(),
        "usage": read_usage(),
        "sessions": sessions,
        "totals": totals,
    }


# --- Per-project token statistics, over the whole archive ---
# Everything else the dashboard shows is about now; this reads every transcript ever
# written under ~/.claude/projects, the subagent and workflow ones nested under a session
# included - those tokens were spent on the project like any other.
#
# The archive can run to gigabytes and a cold pass over it takes seconds, which is why the
# aggregate per file is kept: a transcript only ever grows, so every later pass reads the
# tail that arrived since. What is kept per file is small - one row per calendar day.
_stats: dict[str, dict] = {}  # transcript path -> {offset, req, cwd, days, work, asks}
_stats_proj: dict[str, tuple[str, str]] = {}  # cwd -> (repository root, name)
_day_of: dict[str, str] = {}  # timestamp hour -> local calendar day


def day_of(ts: str) -> str:
    """The local day a turn happened on; transcripts timestamp in UTC. Cached by the hour,
    so a day of work resolves in a couple of dozen conversions instead of thousands."""
    key = ts[:13]
    day = _day_of.get(key)
    if day is None:
        try:
            t = time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            return ""
        day = _day_of[key] = time.strftime("%Y-%m-%d", time.localtime(calendar.timegm(t)))
    return day


def project_of(cwd: str, cache: dict[str, tuple[str, str]]) -> tuple[str, str]:
    """(root, name) of the repository the session ran in - a linked worktree and a
    subdirectory of the same checkout are one project, which is what makes "per project"
    mean anything. The same reading as git_repo(), without asking for `origin`: statistics
    have no use for a web address, and the archive is full of directories that are gone."""
    if cwd in cache:
        return cache[cwd]
    root = cwd
    try:
        r = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--path-format=absolute",
             "--show-toplevel", "--git-common-dir"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if r.returncode == 0:
            top, _, common = r.stdout.strip().partition("\n")
            root = (os.path.dirname(common) if common.endswith("/.git") else top) or cwd
    except (OSError, subprocess.SubprocessError):
        pass
    out = cache[cwd] = (root, os.path.basename(root) or root or "?")
    return out


# a call of the question dialog as it stands in a transcript; the bare name is also in the lists
# of tools, which nearly every transcript has
ASKS = f'"name":"{tasks.ASK}","input"'.encode()


def stats_scan(path: Path) -> dict:
    """Tokens per calendar day in one transcript, read forward from where the last call
    stopped.

    One API request is written as one line per content block - the reply's text, then a
    line per tool call - and every one of those lines repeats the request's whole `usage`.
    Adding them up counts a turn with ten tool calls eleven times. `requestId` is what
    tells the copies apart, and they are always consecutive, so the last one seen is all
    that has to be remembered - across reads too, hence it lives in the record."""
    key = str(path)
    c = _stats.get(key)
    try:
        size = path.stat().st_size
    except OSError:
        return c or {"offset": 0, "req": None, "cwd": "", "days": {}, "work": {}, "asks": False}
    if c is None or size < c["offset"]:  # new file or truncation
        c = _stats[key] = {"offset": 0, "req": None, "cwd": "", "days": {}, "work": {}, "asks": False}
    if size == c["offset"]:
        return c

    with open(path, "rb") as f:
        f.seek(c["offset"])
        data = f.read()
    cut = data.rfind(b"\n")
    if cut == -1:
        return c
    c["offset"] += cut + 1

    for raw in data[:cut].split(b"\n"):
        if not raw:
            continue
        # the cwd is on every line, but only the first one that has it gets parsed - the
        # test below is what keeps the other 99% of the archive from being decoded twice
        if not c["cwd"] and b'"cwd"' in raw:
            try:
                c["cwd"] = json.loads(raw).get("cwd") or ""
            except ValueError:
                pass
        if b'"turn_duration"' in raw:
            span = turn_span(raw)
            if span:
                c["work"].setdefault(span[0], []).append(span[1:])
            continue
        if b'"usage"' not in raw:  # most lines are prompts and tool results
            continue
        if not c["asks"] and ASKS in raw:
            c["asks"] = True
        # a copy; the check below would drop it too, this one saves decoding it first
        if c["req"] and f'"requestId":"{c["req"]}"'.encode() in raw:
            continue
        try:
            e = json.loads(raw)
        except ValueError:
            continue
        msg = e.get("message")
        if not isinstance(msg, dict):
            continue
        u = msg.get("usage")
        if not isinstance(u, dict):
            continue
        req = e.get("requestId")
        if req and req == c["req"]:
            continue
        c["req"] = req
        day = day_of(e.get("timestamp") or "")
        if not day:
            continue
        d = c["days"].get(day)
        if d is None:
            d = c["days"][day] = [0, 0, 0, 0, 0]
        d[0] += u.get("input_tokens") or 0
        d[1] += u.get("output_tokens") or 0
        d[2] += u.get("cache_read_input_tokens") or 0
        d[3] += u.get("cache_creation_input_tokens") or 0
        d[4] += 1
    return c


def turn_span(raw: bytes) -> tuple[str, float, float] | None:
    """(local day, start, end) of one turn, from the `turn_duration` line Claude Code
    writes when the turn ends - which is what makes the time an agent actually worked
    readable at all: the time between prompts, spent waiting on the user, is not in it. The
    waiting and the silence inside a turn are, and worked() takes them out."""
    try:
        e = json.loads(raw)
        ts = e["timestamp"]
        end = calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))
        ms = float(e["durationMs"])
    except (ValueError, KeyError, TypeError):
        return None
    day = day_of(ts)
    return (day, end - ms / 1000, end) if day else None


def worked(path: Path) -> dict[str, list]:
    """day -> spans of the turns in one session, without the time nobody worked. That takes
    decoding the whole transcript, so it is done only where there can be any: a question was
    asked, or a turn is long enough to hold a silence."""
    c = stats_scan(path)
    if not c["asks"] and all(b - a <= tasks.PAUSE for v in c["work"].values() for a, b in v):
        return c["work"]
    idle = tasks.idle(path)
    return {day: tasks.without(v, idle) for day, v in c["work"].items()}


def work_of(spans: list) -> list[int]:
    """[agent seconds, wall seconds] of a set of turns. Three sessions working through the
    same hour are three hours of agent time and one of the clock - the union of the spans,
    which is the number that says how long somebody had agents running at all."""
    busy = sum(b - a for a, b in spans)
    wall, reach = 0.0, None
    for a, b in sorted(spans):
        if reach is None or a > reach:
            wall += b - a
            reach = b
        elif b > reach:
            wall += b - reach
            reach = b
    return [round(busy), round(wall)]


def work_today() -> list[int]:
    """Today's work across every session - main transcripts only: a subagent runs inside
    its parent's turn, which already holds its time. Only what was written to today can
    have a turn that ended today, so the rest of the archive is not even opened."""
    today = time.strftime("%Y-%m-%d")
    midnight = time.mktime(time.strptime(today, "%Y-%m-%d"))
    spans: list = []
    for path in PROJECTS.glob("*/*.jsonl"):
        try:
            if path.stat().st_mtime < midnight:
                continue
        except OSError:
            continue
        spans += worked(path).get(today, [])
    return work_of(spans)


def build_stats() -> dict:
    projects: dict[str, dict] = {}
    work: dict[str, list] = {}  # day -> spans of every project, for the wall clock
    for path in PROJECTS.rglob("*.jsonl"):
        c = stats_scan(path)
        if not c["days"]:
            continue
        root, name = project_of(c["cwd"] or str(path.parent), _stats_proj)
        p = projects.get(root)
        if p is None:
            p = projects[root] = {"name": name, "path": root, "sessions": 0, "days": {},
                                  "work": {}}
        # a transcript directly under the project directory is a session; anything deeper
        # is a subagent or a workflow of one, and would count the same session again
        if path.parent.parent == PROJECTS:
            p["sessions"] += 1
            for day, spans in worked(path).items():
                p["work"].setdefault(day, []).extend(spans)
                work.setdefault(day, []).extend(spans)
        for day, v in c["days"].items():
            d = p["days"].get(day)
            if d is None:
                d = p["days"][day] = [0, 0, 0, 0, 0]
            for i in range(5):
                d[i] += v[i]

    out = []
    for p in projects.values():
        tot = [0, 0, 0, 0, 0]
        for v in p["days"].values():
            for i in range(5):
                tot[i] += v[i]
        out.append(
            {
                "name": p["name"],
                "path": p["path"],
                "sessions": p["sessions"],
                "input": tot[0],
                "output": tot[1],
                "cache_read": tot[2],
                "cache_write": tot[3],
                "turns": tot[4],
                "total": sum(tot[:4]),
                # day -> [input, output, cache read, cache write, turns], so the page
                # can filter every number it shows by the range the reader picked. The
                # axis is the page's to build: the archive has gaps, and a gap is a day
                # with no work, not a day to leave out
                "days": {d: v for d, v in sorted(p["days"].items())},
                # day -> [agent seconds, wall seconds]; see work_of()
                "work": {d: work_of(v) for d, v in p["work"].items()},
            }
        )
    out.sort(key=lambda p: -p["total"])
    return {
        "now": time.time(),
        "projects": out,
        # the wall clock across projects is not the sum of theirs - two projects worked on
        # at once are one hour, not two - so it is measured over all the spans together
        "work": {d: work_of(v) for d, v in sorted(work.items())},
    }


# --- The project backlog (the `feature` plugin's `backlog` skill describes the file) ---
# BACKLOG.md is prose, written for a human and for the model; the dashboard only reads
# it. The structure is small and fixed - `##` is the priority, `###` a ticket - but the
# words are not: the file is written in the language of the repo, so nothing here
# matches on a label. `**Foo:** bar` is a field whatever `Foo` happens to say.
TICKET_RE = re.compile(r"^###\s+([A-Za-z]{1,8}-\d+)\s*[-\u2013\u2014]\s*(.+?)\s*$")
FIELD_RE = re.compile(r"^\*\*(.+?):\*\*\s*(.*)$")
LAST_ID_RE = re.compile(r"<!--\s*last-id:\s*([^\s>]+)\s*-->")
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
RULE_RE = re.compile(r"^-{3,}$")
_backlog_cache: dict[str, tuple[float, dict]] = {}


def parse_backlog(text: str) -> dict:
    sections: list[dict] = []
    ticket: dict | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            sections.append({"title": line[3:].strip(), "tickets": []})
            ticket = None
            continue
        m = TICKET_RE.match(line)
        if m:
            if not sections:  # a ticket above any priority heading still has to land
                sections.append({"title": "", "tickets": []})
            ticket = {"id": m.group(1), "title": m.group(2), "fields": [], "body": []}
            sections[-1]["tickets"].append(ticket)
            continue
        if ticket is None:
            continue
        f = FIELD_RE.match(line.strip())
        if f:  # a field is a field wherever it sits - `Branch` is appended later
            ticket["fields"].append([f.group(1), f.group(2)])
            continue
        # `<!-- last-id -->` and a `---` rule belong to the file, not to the last
        # ticket that happens to stand above them. Blank lines stay - they are what
        # separates the paragraphs.
        line = COMMENT_RE.sub("", line)
        if not RULE_RE.match(line.strip()):
            ticket["body"].append(line)
    count = 0
    for sec in sections:
        for t in sec["tickets"]:
            t["body"] = "\n".join(t["body"]).strip()
            count += 1
    # the last one: the marker closes the file, and a ticket may quote the same words before it
    last = LAST_ID_RE.findall(text)
    return {"sections": sections, "count": count,
            "lastId": last[-1] if last else None}


def read_backlog(path: Path, parse=parse_backlog) -> dict | None:
    """Parsed only when the file has changed - the view is repainted every tick."""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    hit = _backlog_cache.get(str(path))
    if not hit or hit[0] != mtime:
        try:
            data = parse(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            return None
        data["mtime"] = mtime
        hit = _backlog_cache[str(path)] = (mtime, data)
    return hit[1]


# --- The backlog as one file per ticket: backlog/<ID>.md ---
# Unlike BACKLOG.md, a ticket here carries its state in fields - `key: value` lines between
# the `---` at the top - so the order of the board comes from them and not from the file.
# Only that leading block is read: a `---` further down, in the text or a fence, means nothing.
BACKLOG_DIR = "backlog"
PRIORITIES = ("high", "medium", "low")
FRONT_RE = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.S)
SHOWN_APART = ("id", "title", "status", "priority")  # in the heading and the grouping, not as fields
# a ticket's id is pasted as `/feature:start <id>` from the copy button, so it is held to the shape
# BACKLOG.md always had - free text there would carry flags like `--yolo` into the command
TICKET_ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*-\d+")


def unquote(value: str) -> str:
    """A value YAML would misread is written in double quotes, `\\"` and `\\\\` inside."""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return re.sub(r"\\(.)", r"\1", value[1:-1])
    return value


def parse_ticket(text: str, name: str) -> dict:
    """One ticket in the shape `parse_backlog` gives its tickets, plus the state the board
    groups by. A file without its fields is still shown, under its own name, with the reason -
    a ticket that silently drops off the board is worse than an ugly one."""
    text = text.replace("\r\n", "\n")
    m = FRONT_RE.match(text)
    fields: dict[str, str] = {}
    for line in (m.group(1).splitlines() if m else []):
        key, sep, value = line.partition(":")
        if sep and key.strip():
            fields[key.strip()] = unquote(value)
    if not TICKET_ID_RE.fullmatch(fields.get("id", "")):
        why = ("no fields between --- lines at the top" if not m else
               "no id: field" if not fields.get("id") else "id: is not of the form BL-7")
        stem = name.rsplit(".", 1)[0]
        return {"id": stem if TICKET_ID_RE.fullmatch(stem) else "?" + re.sub(r"[^A-Za-z0-9-]", "", stem),
                "title": name, "status": "open", "priority": "", "closed": "",
                "fields": [["error", why]], "body": text.strip()}
    return {
        "id": fields["id"],
        "title": fields.get("title") or name,
        "status": fields.get("status", "open"),
        "priority": fields.get("priority", ""),
        "closed": fields.get("closed", ""),
        "fields": [[k, v] for k, v in fields.items() if v and k not in SHOWN_APART],
        "body": text[m.end():].strip(),
    }


def _number(tid: str | None) -> int:
    m = re.search(r"(\d+)$", tid or "")
    return int(m.group(1)) if m else -1


def readme_marker(path: Path) -> str | None:
    """The `last-id` of backlog/README.md - the last one, as in BACKLOG.md, since the README
    may quote the marker in its text. None: no README, or somebody else's without a marker."""
    head = read_backlog(path, lambda t: {"lastId": (LAST_ID_RE.findall(t) or [None])[-1]})
    return head["lastId"] if head else None


def load_backlog(root: str) -> tuple[dict | None, dict | None]:
    """(open, closed) of a project in the shape `parse_backlog` gives, whichever format it keeps.
    backlog/README.md with its `last-id` marker is the new format and wins; BACKLOG.md beside it
    is a leftover of the conversion, and the board says so instead of hiding either. A README
    without the marker is somebody else's folder, not a backlog."""
    folder = Path(root) / BACKLOG_DIR
    marker = readme_marker(folder / "README.md")
    if not marker:
        open_ = read_backlog(Path(root) / "BACKLOG.md")
        return (open_, read_backlog(Path(root) / "BACKLOG.done.md")) if open_ else (None, None)
    tickets = [t for p in sorted(folder.glob("*.md")) if p.name != "README.md"
               if (t := read_backlog(p, lambda text, n=p.name: parse_ticket(text, n)))]
    tickets.sort(key=lambda t: _number(t["id"]))
    live = [t for t in tickets if t["status"] != "closed"]
    closed = sorted((t for t in tickets if t["status"] == "closed"),
                    key=lambda t: (t["closed"], _number(t["id"])), reverse=True)  # newest first
    sections = [{"title": p, "tickets": [t for t in live if t["priority"] == p]} for p in PRIORITIES]
    if other := [t for t in live if t["priority"] not in PRIORITIES]:
        sections.append({"title": "no priority", "tickets": other})
    left = (Path(root) / "BACKLOG.md").is_file()
    return ({"sections": sections, "count": len(live),
             "lastId": max([marker, *(t["id"] for t in tickets)], key=_number),
             "note": "BACKLOG.md is left over beside backlog/ - its tickets are not shown" if left else None},
            {"sections": [{"title": "closed", "tickets": closed}], "count": len(closed), "lastId": None})


def has_backlog(root: str) -> bool:
    """Whether the board has the project - asked on every poll, so without reading a ticket."""
    return bool(readme_marker(Path(root) / BACKLOG_DIR / "README.md")) or (Path(root) / "BACKLOG.md").is_file()


def backlog_root(cwd: str, cache: dict[str, str | None]) -> str | None:
    """The backlog lives in the repository root, which is not always the session's
    cwd - so walk up for it, but never out of the repository."""
    if cwd in cache:
        return cache[cwd]
    root, p = None, Path(cwd) if cwd else None
    while p and p != p.parent:
        if readme_marker(p / BACKLOG_DIR / "README.md") or (p / "BACKLOG.md").is_file():
            root = str(p)
            break
        if (p / ".git").exists():
            break
        p = p.parent
    cache[cwd] = root
    return root


def live_tickets(open_: dict, branch: str | None) -> list[str]:
    """Ids of the open tickets somebody is sitting on right now - the ones carrying a field
    whose value *is* the branch the worktree is on (`**Branch:** feature/BL-7-x`, backticks
    allowed). Not a field that merely mentions it: `parse_backlog` calls every `**Foo:** bar`
    line a field, prose included, so a ticket warning that "merge do `main` must stay green"
    would otherwise claim to be in progress the moment anybody sits on `main`.

    The flag is returned beside the tickets, never written into them: `read_backlog` hands
    out the very dict it keeps in `_backlog_cache`, so a flag set once would outlive the
    branch - and mutating it would race the `json.dumps` the GET path runs under the lock.

    `BACKLOG.done.md` is deliberately not searched: a closed ticket cannot be in progress,
    and it keeps its `Branch` field when it moves to the archive - so a merged branch nobody
    has deleted yet would light up the ticket it finished."""
    if not branch:
        return []
    return [t["id"] for sec in open_["sections"] for t in sec["tickets"]
            if any(v.replace("`", "").strip() == branch for _, v in t["fields"])]


def build_backlog() -> dict:
    """Only projects that some open session is sitting in - the monitor knows nothing
    about a repository nobody has a session in, and does not go looking for one."""
    sessions = registry()
    cache: dict[str, str | None] = {}
    groups: dict[str, list[dict]] = {}
    for s in sessions:
        root = backlog_root(s.get("cwd", ""), cache)
        if root:  # grouped, not first-wins - a repo often has more than one session
            groups.setdefault(root, []).append(s)

    procs = proc_table() if groups else {}
    projects = []
    for root, group in groups.items():
        open_, done = load_backlog(root)
        if not open_:
            continue
        # one branch per project, not per session: the sessions of a group share a root,
        # a root sits in one worktree, and a branch belongs to the worktree
        branch = git_branch(root, {})
        live = live_tickets(open_, branch)
        # any session a terminal app owns will do for the focus button - they are all in
        # the same directory. Under tmux or over ssh no app owns one, and there is none.
        pick = next(((s, h) for s in group if (h := host(s.get("pid"), procs))), None)
        projects.append({
            "name": os.path.basename(root) or root,
            "root": root,
            "open": open_,
            "done": done,
            "live": live,
            "session": {"pid": pick[0].get("pid"), "cwd": pick[0].get("cwd", ""),
                        "host": pick[1]["app"]} if pick else None,
        })
    return {
        "now": time.time(),
        "waiting": waiting_count(sessions),
        "projects": sorted(projects, key=lambda p: p["name"]),
    }


def waiting_count(sessions: list[dict]) -> int:
    """The `needs you` count without scanning a single transcript - the backlog view
    has no session cards, but the tab title still has to warn."""
    return sum(1 for s in sessions if waits(s))


def waits(s: dict) -> bool:
    sid = s.get("sessionId", "")
    path = transcript(sid)
    try:
        mtime = os.stat(path).st_mtime if path else 0
    except OSError:
        mtime = 0
    return attention(s, sid, mtime) is not None


# --- The tasks view: what the sessions worked on (tools/tasks.py reads the transcripts) ---
_task_roots: dict[str, tuple[str, str]] = {}


def task_root(cwd: str, cache: dict[str, tuple[str, str]]) -> tuple[str, str]:
    """project_of() for a directory that may be gone. Worktrees are deleted once their branch is
    merged and the transcripts stay, so a ticket done half in one and half in the checkout would
    fall apart. What is left to go by is the path: Claude Code's own `.claude/worktrees/`, or
    a sibling named after the repository (`repo-night` beside `repo`)."""
    if cwd in cache:
        return cache[cwd]
    found, p = None, Path(cwd or "/")
    if not p.is_dir():
        inside, sep, _ = cwd.partition("/.claude/worktrees/")
        if sep and Path(inside).is_dir():
            found = inside
        else:
            while not p.parent.is_dir():
                p = p.parent
            name = p.name
            while found is None and "-" in name:
                name = name.rpartition("-")[0]
                if name and (p.parent / name / ".git").exists():
                    found = str(p.parent / name)
    out = cache[cwd] = project_of(found or cwd, {})
    return out


def task_backlog(root: str) -> dict[str, tuple[str, bool]]:
    """id -> (title, closed) of the project's own tickets."""
    with _lock:  # the backlog cache is shared with the board
        open_, done = load_backlog(root)
    out = {}
    for data, closed in ((open_, False), (done, True)):
        for sec in (data or {}).get("sections", ()):
            for t in sec["tickets"]:
                out[t["id"].upper()] = (t["title"], closed)
    return out


def all_tasks() -> tuple[list[dict], int]:
    """Not under `_lock`: the first pass reads the whole archive, and the session cards must not
    wait for it. Each transcript has a lock of its own. Returned with the number of sessions that
    wait on the user, for the tab title."""
    live = {}
    for s in registry():
        if waits(s):
            live[s["sessionId"]] = "waiting"
        elif working(s.get("status")):
            live[s["sessionId"]] = "running"
    known: dict[str, dict] = {}

    def backlog(root: str) -> dict:
        if root not in known:
            known[root] = task_backlog(root)
        return known[root]

    found = tasks.build(tasks.collect(PROJECTS), lambda cwd: task_root(cwd, _task_roots), backlog, live)
    return found, sum(1 for v in live.values() if v == "waiting")


def build_tasks(days: int) -> dict:
    found, waiting = all_tasks()
    now = time.time()
    return {
        "now": now,
        "waiting": waiting,
        "since": min((t["first"] for t in found), default=None),
        "tasks": [tasks.summary(t) for t in found
                  if not days or t["last"] >= now - days * 86400 or t["state"] in ("running", "waiting")],
    }


def task_detail(tid: str) -> dict | None:
    """Looked up among the tasks there are, whatever range the list shows - never used as a path."""
    return next(({"now": time.time(), "task": t} for t in all_tasks()[0] if t["id"] == tid), None)


PAGE = r"""<!doctype html>
<meta charset="utf-8"><title>Claudemon</title>
<link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" href="/icon.svg" type="image/svg+xml">
<link rel="icon" href="/icon-32.png" sizes="32x32" type="image/png">
<link rel="apple-touch-icon" href="/icon-180.png">
<meta name="application-name" content="Claudemon">
<meta name="apple-mobile-web-app-title" content="Claudemon">
<meta name="theme-color" media="(prefers-color-scheme: dark)" content="#191817">
<meta name="theme-color" media="(prefers-color-scheme: light)" content="#f7f5f1">
<style>
/* Two palettes, one set of names. `data-theme` on the root always names the theme that
   is actually painted - "dark" or "light", never "system" - so which of the two the system
   asks for gets resolved once in JS instead of every palette being repeated here under a
   `prefers-color-scheme` block. Amber is the one color that needs two entries: `--att` is
   the fill and the border, `--att-ink` the same signal as text, which on a light card has
   to be dark enough to read. */
:root,:root[data-theme="dark"]{color-scheme:dark;
      --bg:#191817;--card:#232120;--fg:#f0eee9;--dim:#9a938a;--line:#35322f;
      --busy:#f0906a;--idle:#7cc292;--warn:#e0a94a;--bar:#d97757;--bar2:#3d3936;
      --max:#f2776b;--idle-bg:#1d1b1a;--idle-line:#2b2927;--idle-fg:#c9c2b8;
      --rest:#746d64;--busy-line:rgba(240,144,106,.45);
      --att:#ffb02e;--att-ink:#ffb02e;--att-fg:#191817;--att-bg:#3a2c12;
      --att-soft:rgba(255,176,46,.16);--att-soft2:rgba(255,176,46,.04)}
:root[data-theme="light"]{color-scheme:light;
      --bg:#f7f5f1;--card:#fff;--fg:#1f1d1b;--dim:#6b635a;--line:#e2ddd5;
      --busy:#c2410c;--idle:#2f7d54;--warn:#b07712;--bar:#b4451f;--bar2:#e8e2d9;
      --max:#d63f22;--idle-bg:#f2efe9;--idle-line:#e6e1d8;--idle-fg:#4b453d;
      --rest:#948d84;--busy-line:rgba(194,65,12,.45);
      --att:#e08600;--att-ink:#8a5200;--att-fg:#191817;--att-bg:#fdf1dc;
      --att-soft:rgba(224,134,0,.20);--att-soft2:rgba(224,134,0,.06)}
*{box-sizing:border-box}
[hidden]{display:none!important}  /* .kpis/.grid set display, which beats the UA rule */
body{margin:0;padding:18px 18px 52px;background:var(--bg);color:var(--fg);
     font:14px/1.45 ui-sans-serif,-apple-system,system-ui,sans-serif}
h1{font-size:16px;margin:0 0 16px;font-weight:650}
.sub{color:var(--dim);font-size:12px}
.iv{background:none;border:1px solid var(--line);border-radius:5px;color:var(--dim);
    font:inherit;padding:0 6px;cursor:pointer;font-variant-numeric:tabular-nums}
.iv:hover{border-color:var(--dim);color:var(--fg)}
.kpis{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px}
.kpi.plan{min-width:86px}
.kpi.plan.on{border-color:var(--busy)}
.kpi .bar{margin:6px 0 0}
.kpi.hot .bar>i{background:var(--warn)}
.kpi.max .bar>i{background:var(--max)}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 12px}
.kpis:not(.all) .kpi.more-only{display:none}
.more{background:none;border:1px dashed var(--line);border-radius:8px;color:var(--dim);
      padding:8px 12px;font:inherit;font-size:11px;text-transform:uppercase;
      letter-spacing:.04em;cursor:pointer;text-align:center}
.more i{display:block;font-size:19px;font-style:normal;line-height:1}
.more:hover{border-color:var(--dim);color:var(--fg)}
.kpi b{display:block;font-size:19px;font-variant-numeric:tabular-nums}
.kpi span{font-size:11px;color:var(--dim);text-transform:uppercase;letter-spacing:.04em}
.grid{display:grid;gap:10px;grid-template-columns:repeat(auto-fill,minmax(340px,1fr))}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.card.busy{border-color:var(--busy-line)}
.card.idle{background:var(--idle-bg);border-color:var(--idle-line);color:var(--dim)}
.card.idle .toks b,.card.idle h2{color:var(--idle-fg)}
.card.att{border:2px solid var(--att);padding:11px 13px;
          box-shadow:0 0 0 3px var(--att-soft),0 0 30px -6px var(--att);
          animation:pulse 1.8s ease-in-out infinite}
@keyframes pulse{50%{box-shadow:0 0 0 3px var(--att-soft2),0 0 8px -4px var(--att)}}
@media (prefers-reduced-motion:reduce){
  .card.att{animation:none}
  .spin{animation:none;border-top-color:currentColor}
}
.head{display:flex;align-items:baseline;gap:8px;margin-bottom:2px;flex-wrap:wrap}
.head h2{font-size:14px;margin:0;font-weight:620;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.go{font-size:10px;padding:2px 7px;border-radius:99px;border:1px solid var(--line);
    background:none;color:var(--dim);font:inherit;font-size:10px;text-transform:uppercase;
    letter-spacing:.05em;font-weight:600;cursor:pointer;flex:none}
.go:hover{border-color:var(--busy);color:var(--busy)}
.go:disabled{opacity:.4;cursor:default}
.card.att .go{border-color:var(--att);color:var(--att-ink)}
.pill{font-size:10px;padding:2px 7px;border-radius:99px;border:1px solid currentColor;
      text-transform:uppercase;letter-spacing:.05em;font-weight:600}
.det-only{display:none}
.card.det .det-only{display:revert}
.i{border:none;background:none;padding:0;line-height:1;font-size:14px;
   color:var(--dim);cursor:pointer;opacity:.7;flex:none;align-self:center;
   margin-left:-2px;margin-right:-2px}
.i:hover,.card.det .i{color:var(--busy);opacity:1}
.card.att .i{color:var(--att-ink)}
.pill.busy{color:var(--busy)}.pill.idle{color:var(--idle)}
.pill.pr{color:var(--bar);text-decoration:none;white-space:nowrap;
         font-variant-numeric:tabular-nums}
.pill.pr:hover{background:var(--bar);border-color:var(--bar);color:var(--card)}
.spin{display:inline-block;vertical-align:-1px;width:8px;height:8px;margin-right:5px;
      border:1.5px solid currentColor;border-top-color:transparent;border-radius:99px;
      animation:spin .8s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
.pill.att{color:var(--att-fg);background:var(--att);border-color:var(--att)}
.att-row{background:var(--att-bg);border:1px solid var(--att);border-radius:7px;
         padding:6px 9px;margin:0 0 9px;font-size:12.5px;line-height:1.4}
.att-row b{color:var(--att-ink)}
.att-row .d{color:var(--dim);display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.att-row .say{margin-top:4px;color:var(--dim);cursor:pointer;overflow:hidden;position:relative;
              padding-left:11px;max-height:5.6em}
.att-row .say::before{content:"\25be";color:var(--att-ink);position:absolute;left:0;top:0}
.att-row .say.open{max-height:none}
.att-row .say.open::before{content:"\25b4"}
.att-row .say p,.att-row .say ul,.att-row .say pre{margin:0 0 3px}
.att-row .say ul{padding-left:14px}
.att-row .say pre{white-space:pre-wrap;font-size:11.5px}
.att-row .say b{color:var(--fg)}
.kpi.att b{color:var(--att-ink)}
.repo,.branch,.wt{font-size:12px;margin-bottom:1px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.repo,.branch{color:var(--fg);opacity:.75}
.repo{font-weight:460}
.repo a{color:inherit;text-decoration:none;border-bottom:1px dotted currentColor}
.repo a:hover{color:var(--busy);border-bottom-style:solid}
.branch{font-weight:620}
.wt{font-size:11.5px;color:var(--dim)}
.meta{color:var(--dim);font-size:12px;margin-bottom:9px}
.bar{height:5px;background:var(--bar2);border-radius:99px;overflow:hidden;margin:3px 0 5px}
.bar>i{display:block;height:100%;background:var(--bar)}
.toks{display:grid;grid-template-columns:1fr;gap:1px 12px;font-size:12px;color:var(--dim)}
.card.det .toks{grid-template-columns:1fr 1fr}
.toks b{color:var(--fg);font-weight:550;font-variant-numeric:tabular-nums;float:right}
.subs{margin-top:10px;border-top:1px solid var(--line);padding-top:8px}
.subs>div{display:flex;gap:7px;align-items:baseline;font-size:12px;padding:2px 0}
.sa-st{flex:none;width:10px;font-style:normal;font-size:10px;text-align:center;color:var(--busy)}
.sa-st .spin{margin:0}
.sa-st.done{color:var(--idle)}
.sa-st.stopped{color:var(--dim)}
.sa-pie{flex:none;width:11px;height:11px;border-radius:99px;align-self:center;
        background:conic-gradient(var(--bar) calc(var(--p)*1%),var(--bar2) 0)}
.sa-pie.hi{background:conic-gradient(var(--warn) calc(var(--p)*1%),var(--bar2) 0)}
.sa-name{font-weight:550;white-space:nowrap}
.sa-desc{color:var(--dim);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1}
.sa-tok{color:var(--dim);font-variant-numeric:tabular-nums;flex:none}
/* pinned to the bottom of the window - the header row it used to be fought the tabs for the
   width, and a status line is read last, not first */
.foot{position:fixed;left:0;right:0;bottom:0;z-index:5;display:flex;align-items:center;gap:8px;
      justify-content:flex-end;flex-wrap:wrap;padding:6px 18px;background:var(--bg);
      border-top:1px solid var(--line)}
.ver{color:var(--dim);font-size:11px;font-variant-numeric:tabular-nums}
.th{background:none;border:1px solid var(--line);border-radius:5px;color:var(--dim);
    font:inherit;font-size:13px;line-height:1.3;padding:0 7px;cursor:pointer}
.th:hover{border-color:var(--dim);color:var(--fg)}
.tabs{display:inline-flex;gap:6px;margin-bottom:14px}
.tab{background:none;border:1px solid var(--line);border-radius:6px;color:var(--dim);
     font:inherit;font-size:12px;padding:3px 10px;cursor:pointer;
     display:inline-flex;align-items:center;gap:6px}
.tab svg{width:11px;height:11px;flex:none;opacity:.8}
.tab.on svg{opacity:1;color:var(--bar)}
.tab:hover{border-color:var(--dim);color:var(--fg)}
.tab.on{border-color:var(--bar);color:var(--fg)}
/* the backlog: a list to scan on the left, one ticket open on the right - a ticket is
   several paragraphs of prose, so cards side by side turn into a wall of text */
.bl{display:grid;gap:16px;grid-template-columns:minmax(260px,360px) 1fr;align-items:start}
@media (max-width:820px){.bl{grid-template-columns:1fr}}
.bl .meta{margin-bottom:8px}
.grp{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--dim);
     font-weight:600;margin:12px 0 4px}
.grp:first-child{margin-top:0}
.tr{display:flex;gap:8px;padding:3px 7px;border-radius:6px;cursor:pointer;
    border:1px solid transparent}
.tr:hover{background:var(--card)}
.tr.on{background:var(--card);border-color:var(--bar)}
.tr.done{opacity:.5}
.tr .id{color:var(--bar);font-variant-numeric:tabular-nums;flex:none;font-size:12.5px}
.tr .ti{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:13px}
.tr .spin{color:var(--busy);flex:none;align-self:center;margin:0}
.tk{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;
    position:sticky;top:18px}
.tk-h{font-weight:600;font-size:15px;margin-bottom:6px;display:flex;align-items:baseline;gap:8px}
.tk-t{flex:1}
.tk-act{display:flex;gap:5px;flex:none}
.tk-id{color:var(--bar);font-variant-numeric:tabular-nums;margin-right:6px}
.tk-f{font-size:12.5px;color:var(--dim)}
.tk-f b{color:var(--fg);font-weight:550}
.tk-b{font-size:13px;color:var(--dim);margin-top:8px;max-width:78ch}
.tk-b p{margin:0 0 8px}
.tk-b pre{background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:8px 10px;
          overflow-x:auto;font-size:11.5px;margin:0 0 8px}
.tk-b code,.tk-f code{background:var(--bar2);border-radius:4px;padding:0 3px;font-size:11.5px}
.bl-none{color:var(--dim);font-size:13px}
.blq{display:block;width:100%;max-width:360px;margin-bottom:12px;background:var(--card);
     border:1px solid var(--line);border-radius:6px;color:var(--fg);font:inherit;font-size:13px;
     padding:4px 9px}
.blq:focus{outline:none;border-color:var(--bar)}
/* --- the statistics view: filters in one row, then the chart, then the table the chart
   is a picture of. A row of the table is the filter for the chart above it. --- */
.st-row{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:14px}
.st-lbl{font-size:10px;text-transform:uppercase;letter-spacing:.04em;color:var(--dim)}
/* the one control in the row that does something rather than filters something, so it sits
   apart from the two segmented pickers */
.rf{background:none;border:1px solid var(--line);border-radius:7px;color:var(--dim);
    font:inherit;font-size:12px;padding:3px 10px;cursor:pointer;margin-left:auto;
    display:inline-flex;align-items:center;gap:6px}
.rf:hover{border-color:var(--dim);color:var(--fg)}
.rf:disabled{cursor:default;opacity:.6}
.rf b{font-weight:inherit;font-size:13px;line-height:1}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:7px;overflow:hidden}
.seg button{background:none;border:none;border-right:1px solid var(--line);color:var(--dim);
            font:inherit;font-size:12px;padding:3px 10px;cursor:pointer}
.seg button:last-child{border-right:none}
.seg button:hover{color:var(--fg);background:var(--card)}
.seg button.on{background:var(--card);color:var(--fg);font-weight:550}
.pane{background:var(--card);border:1px solid var(--line);border-radius:10px;
      padding:14px 16px;margin-bottom:14px}
.pane h3{font-size:13px;margin:0;font-weight:620}
.pane .cap{color:var(--dim);font-size:12px;margin:2px 0 12px}
.lg{display:flex;gap:14px;flex-wrap:wrap;font-size:11.5px;color:var(--dim);margin-top:6px}
.lg i{display:inline-block;width:9px;height:9px;border-radius:3px;margin-right:5px;
      vertical-align:-1px}
.ch{display:block}
.ch .gl{stroke:var(--line)}
.ch .ax{fill:var(--dim);font-size:10px}
.ch .hit{fill:var(--fg);fill-opacity:0}
.ch .hit:hover{fill-opacity:.1}
/* one row per project: the name to read down, the numbers to compare down */
.pt-wrap{overflow-x:auto}
.pt{width:100%;border-collapse:collapse;font-size:12.5px}
.pt th{font-size:10px;text-transform:uppercase;letter-spacing:.04em;color:var(--dim);
       font-weight:600;text-align:right;padding:0 0 7px 10px;white-space:nowrap;
       border-bottom:1px solid var(--line)}
.pt th:first-child,.pt td:first-child{text-align:left;padding-left:0;width:99%}
.pt th:nth-child(2),.pt td:nth-child(2){width:64px;text-align:center}
.pt td{padding:7px 0 7px 10px;border-bottom:1px solid var(--line);text-align:right;
       font-variant-numeric:tabular-nums;white-space:nowrap}
.pt tbody tr:last-child td{border-bottom:none}
.pt tbody tr{cursor:pointer}
.pt tbody tr:hover td,.pt tr.on td{background:var(--bg)}
.pt tr.on td:first-child{box-shadow:inset 2px 0 0 var(--bar)}
.pt .nm{font-weight:550;color:var(--fg);display:block}
.pt .pa{color:var(--dim);font-size:11px;display:block;overflow:hidden;
        text-overflow:ellipsis;white-space:nowrap;max-width:40ch}
.pt .bar{margin:0;width:64px;display:inline-block;vertical-align:middle}
.pt .sp{vertical-align:middle}
.tip{position:fixed;z-index:9;pointer-events:none;background:var(--card);
     border:1px solid var(--line);border-radius:8px;padding:7px 10px;font-size:12px;
     box-shadow:0 10px 30px -10px rgba(0,0,0,.5)}
.tip b{display:block;font-size:10px;color:var(--dim);font-weight:600;margin-bottom:4px;
       text-transform:uppercase;letter-spacing:.04em}
.tip div{display:flex;justify-content:space-between;gap:16px;line-height:1.5}
.tip span{color:var(--dim)}
.desc{position:absolute;top:18px;right:18px;max-width:min(440px,55vw);text-align:right;
      font-size:12px;line-height:1.45;color:var(--dim)}
.tip em{font-style:normal;font-variant-numeric:tabular-nums}
.tip i{display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:5px}
.st-none{color:var(--dim);font-size:13px}
/* --- the tasks view: the list of the backlog board, with a second line of numbers --- */
.tkt{font-size:12px;margin-bottom:1px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--dim)}
.tkt b{color:var(--bar);font-variant-numeric:tabular-nums}
.bl>div{min-width:0}
.tkr{display:block}
.tkr-h{display:flex;gap:8px}
.tkr-h .ti{flex:1}
.tkr-m{font-size:11.5px;color:var(--dim);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
       font-variant-numeric:tabular-nums}
.tkr-w{color:var(--att-ink);font-size:11.5px;flex:none}
.tk-p{opacity:.8;font-size:11.5px}
.tk-ch{display:block;width:100%}
.tk-ch .hit{fill:var(--fg);fill-opacity:0}
.tk-ch .hit:hover{fill-opacity:.1}
.tk-ax{display:flex;justify-content:space-between;color:var(--dim);font-size:11px;margin-top:3px}
.tk-l{display:flex;gap:10px;font-size:12px;padding:1px 0}
.tk-l span:first-child,.tk-l i{flex:none;color:var(--dim);font-style:normal;font-variant-numeric:tabular-nums}
.tk-l i{width:58px}
.tk-l span:last-child{min-width:0;overflow-wrap:anywhere}
/* the timeline: a session, its steps and their agents as rows. Time and tokens are drawn in the
   cell itself, a full bar being the biggest step of the task (of the whole task on a session row) */
.tl-w{overflow-x:auto}
.tl{width:100%;min-width:560px;border-collapse:collapse;font-size:12.5px;font-variant-numeric:tabular-nums}
.tl th{font-size:10px;text-transform:uppercase;letter-spacing:.04em;color:var(--dim);font-weight:600;
       text-align:left;padding:0 10px 7px 0;border-bottom:1px solid var(--line);white-space:nowrap}
.tl td{padding:5px 10px 5px 0;border-bottom:1px solid var(--line);white-space:nowrap}
.tl tr:last-child td{border-bottom:none}
.tl th:nth-last-child(2){width:26%}
.tl th:last-child{width:31%}
.tl .d{color:var(--dim)}
.tl .o{display:inline-block;width:14px;color:var(--dim);font-weight:400}
.tl [data-tl]{cursor:pointer}
.tl .s td{background:var(--bg);font-weight:600;padding-top:7px;padding-bottom:7px}
.tl .s .d{font-weight:400}
.tl .st{font-weight:550}
.tl .fin{color:var(--idle)}
.tl .a td{color:var(--dim);font-size:11.5px;padding-top:3px;padding-bottom:3px}
.tl .a .nm{padding-left:14px;max-width:220px;overflow:hidden;text-overflow:ellipsis}
.tl .r td{white-space:normal;padding:4px 0 10px}
.tl pre{margin:0;padding:8px 10px;background:var(--bg);border-radius:5px;font-size:11.5px;white-space:pre-wrap;overflow-wrap:anywhere}
.tl-m{display:flex;align-items:center;gap:8px}
.tl-m span{flex:none;width:62px;text-align:right}
.tl-m div{flex:1;height:14px;display:flex;background:var(--bg);border-radius:3px;overflow:hidden}
.tl .s .tl-m div{height:8px;background:var(--card)}
.tl .a .tl-m div{height:7px}
.tl-m i{flex:none;min-width:2px;background:var(--bar)}
.tl-m i.ag{background:var(--rest)}
.tl-q{color:var(--att-ink);font-weight:400}
</style>
<script>
// The root has to carry the theme before the first paint, otherwise a light-mode reload
// flashes the dark palette. The main script below owns the switch; this only repeats the
// one read it needs to get ahead of the stylesheet.
var _th;
try { _th = JSON.parse(localStorage.getItem("claude-monitor:theme")); } catch (e) {}
document.documentElement.dataset.theme = _th === "light" || _th === "dark" ? _th
  : matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
</script>
<div class="foot">
  <span class="sub" id="usage-at"></span>
  <span class="sub" id="sub">loading…</span>
  <span class="ver">__VERSION__</span>
  <button class="th" onclick="cycleTheme()"></button>
</div>
<div class="desc" id="desc"></div>
<h1>Claudemon</h1>
<div class="tabs">
  <button class="tab on" data-v="sessions" onclick="setView('sessions')"><svg viewBox="0 0 12 12" fill="currentColor" aria-hidden="true"><rect width="5" height="5" rx="1.2"/><rect x="7" width="5" height="5" rx="1.2"/><rect y="7" width="5" height="5" rx="1.2"/><rect x="7" y="7" width="5" height="5" rx="1.2"/></svg>sessions</button>
  <button class="tab" data-v="tasks" onclick="setView('tasks')"><svg viewBox="0 0 12 12" fill="currentColor" aria-hidden="true"><rect width="7" height="3" rx="1"/><rect x="3" y="4.5" width="6" height="3" rx="1"/><rect x="6" y="9" width="6" height="3" rx="1"/></svg>tasks</button>
  <button class="tab" data-v="backlog" onclick="setView('backlog')"><svg viewBox="0 0 12 12" fill="currentColor" aria-hidden="true"><rect y="1" width="3" height="3" rx="1"/><rect x="4.7" y="2" width="7.3" height="1.4" rx=".7"/><rect y="8" width="3" height="3" rx="1"/><rect x="4.7" y="9" width="7.3" height="1.4" rx=".7"/></svg>backlog</button>
  <button class="tab" data-v="stats" onclick="setView('stats')"><svg viewBox="0 0 12 12" fill="currentColor" aria-hidden="true"><rect y="6" width="3" height="6" rx="1"/><rect x="4.5" y="2" width="3" height="10" rx="1"/><rect x="9" y="4" width="3" height="8" rx="1"/></svg>statistics</button>
</div>
<div class="kpis" id="kpis"></div>
<div class="grid" id="grid"></div>
<div id="backlog" hidden><div id="blPick"></div>
  <input id="blq" class="blq" type="search" autocomplete="off" spellcheck="false"
    placeholder="search id, title or text" title="every word has to occur in the ticket; Esc clears">
  <div id="blBoard"></div></div>
<div id="stats" hidden></div>
<div id="tasks" hidden></div>
<div class="tip" id="tip" hidden></div>
<script>
const n = v => v >= 1e6 ? (v/1e6).toFixed(2)+"M" : v >= 1e3 ? Math.round(v/1e3)+"k" : String(v||0);
const dur = s => s < 60 ? Math.round(s)+" s" : s < 3600 ? Math.round(s/60)+" min"
  : s < 86400 ? (s/3600).toFixed(1)+" h" : (s/86400).toFixed(1)+" d";
const ago = (t, now) => dur(Math.max(0, now - t));
// worked time stays in hours however long the range - "8.3 d" of work reads as days on end
const hrs = s => s < 3600 ? Math.round(s/60)+" min"
  : s < 360000 ? (s/3600).toFixed(1)+" h" : Math.round(s/3600)+" h";
// a day's work reads as a clock does - "6.5 h" takes a sum to turn into 6:30
const hm = s => { const m = Math.round(s/60); return Math.floor(m/60)+":"+String(m%60).padStart(2,"0"); };
// quotes included: most of what goes through esc() lands in an attribute, and a repository
// path or a ticket title is allowed to contain one
const esc = s => (s||"").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",
  '"':"&quot;","'":"&#39;"}[c]));

// what a tile means is said in the corner, not in a tooltip: Safari's Dock app shows no
// `title` at all, and a box over the tiles covers the very numbers being asked about
const descOf = d => `data-desc="${esc(d)}"`;
function kpi(v, l, c, d){
  return `<div class="kpi ${c||""}"${d ? " " + descOf(d) : ""}><b>${v}</b><span>${l}</span></div>`;
}
addEventListener("mouseover", e => {
  const t = e.target instanceof Element ? e.target.closest("[data-desc]") : null;
  document.getElementById("desc").textContent = t ? t.dataset.desc : "";
});

// Everything the user picks in the header or on the board lives in a plain variable,
// because both the grid and the board are rebuilt from `innerHTML` on every tick. That
// makes a reload - including the one the dashboard forces on itself after a server
// restart - throw the whole view away, so each of those variables is mirrored here.
// Storage can be denied outright (private windows, cookies off); a dashboard that
// forgets is better than one that does not paint.
const LS = "claude-monitor:";
function load(k, dflt){
  try { const v = localStorage.getItem(LS + k); return v === null ? dflt : JSON.parse(v); }
  catch (e) { return dflt; }
}
function save(k, v){ try { localStorage.setItem(LS + k, JSON.stringify(v)); } catch (e) {} }

// dark / light / by the system, cycled from the footer button. `data-theme` on the root
// is the theme being painted, the stored choice can also be "system" - so the media query
// is read here, and a system that flips while "system" is chosen repaints the page.
const THEMES = ["system", "light", "dark"];
const THEME_GLYPH = {system: "\u25d1", light: "\u2600", dark: "\u263d"};
let theme = load("theme", "system");
if(!THEMES.includes(theme)) theme = "system";  // an unknown value in storage
const sysLight = matchMedia("(prefers-color-scheme: light)");
function applyTheme(){
  const eff = theme === "system" ? (sysLight.matches ? "light" : "dark") : theme;
  document.documentElement.dataset.theme = eff;
  const b = document.querySelector(".th");
  b.textContent = THEME_GLYPH[theme];
  b.title = "theme: " + theme + (theme === "system" ? " (" + eff + ")" : "");
}
function cycleTheme(){
  theme = THEMES[(THEMES.indexOf(theme) + 1) % THEMES.length];
  save("theme", theme);
  applyTheme();
}
sysLight.addEventListener("change", () => { if(theme === "system") applyTheme(); });

// click the interval in the sub line to cycle it; like the KPI fold, the state has to
// live outside the DOM because the sub line is rewritten on every tick
const INTERVALS = [[3000, "3 s"], [10000, "10 s"], [60000, "1 min"], [0, "stop"]];
let ivIdx = load("iv", 0), timer = null;
if(!INTERVALS[ivIdx]) ivIdx = 0;  // the list may have been shorter when this was stored
function arm(){
  clearInterval(timer);
  const ms = INTERVALS[ivIdx][0];
  if(ms) timer = setInterval(tick, ms);  // "stop" is 0 - no timer, not a very long one
}
function cycleRefresh(){
  ivIdx = (ivIdx + 1) % INTERVALS.length;
  save("iv", ivIdx);
  arm();
  // tick() repaints the label too, but only once its fetch resolves - a click has to
  // answer immediately, so write it here as well
  document.querySelector(".iv").textContent = INTERVALS[ivIdx][1];
  tick();
}

// the KPI row is rebuilt every tick, so the fold state lives out here, not in the DOM
let kpisAll = load("kpis", false);
function toggleKpis(){
  kpisAll = !kpisAll;
  save("kpis", kpisAll);
  paintKpiFold();
}
function paintKpiFold(){
  const el = document.getElementById("kpis");
  el.classList.toggle("all", kpisAll);
  const b = el.querySelector(".more");
  if(b){
    b.querySelector("i").textContent = kpisAll ? "\u2190" : "\u2192";
    b.querySelector("span").textContent = kpisAll ? "show less" : "show more";
  }
}

// share of the input side served from the cache - what keeps a long session cheap
function hit(T){
  const all = T.cache_read + T.cache_write + T.input;
  return all ? Math.round(100 * T.cache_read / all) + "%" : "–";
}

// when the window opens again - a clock time for the 5 h block, which resets today, a
// date for a week that is days away. 24 h: every other number on the page is tabular too.
function resetAt(iso, now){
  const t = Date.parse(iso)/1000;
  if(!isFinite(t)) return "";
  const d = new Date(t*1000);
  return t - now > 86400
    ? d.toLocaleDateString([], {day:"numeric", month:"numeric"})
    : d.toLocaleTimeString([], {hour:"2-digit", minute:"2-digit", hour12:false});
}

// plan utilization as a KPI tile - the reset is the label, the long one is in the tooltip
function planKpis(u, now){
  if(!u) return "";
  // the numbers are only as fresh as the cache Claude Code fetched
  const got = u.fetchedAt ? new Date(u.fetchedAt*1000).toLocaleTimeString() : "never";
  return u.limits.map(l => {
    const p = Math.max(0, Math.min(100, l.percent));
    const cls = (p >= 90 || l.severity === "critical") ? "max"
              : (p >= 70 || l.severity === "warning") ? "hot" : "";
    const at = l.resetsAt ? resetAt(l.resetsAt, now) : "?";
    return `<div class="kpi plan ${cls}${l.active ? " on" : ""}" `
      + descOf(`${l.label}: how much of this plan limit is used; the window resets ${at}.`
        + ` Fetched ${got}.`) + `>`
      + `<b>${Math.round(p)} %</b><span>${esc(at)}`
      + `${l.tag ? " (" + esc(l.tag) + ")" : ""}</span>`
      + `<div class="bar"><i style="width:${p}%"></i></div></div>`;
  }).join("");
}

// same reason as the KPI fold: the cards are rebuilt every tick
const expanded = new Set();  // sessions whose last agent message is unfolded
const details = new Set();   // sessions whose card shows more than the headline
document.getElementById("grid").addEventListener("click", ev => {
  const go = ev.target.closest(".go");
  if(go){ focusSession(go); return; }
  const inf = ev.target.closest("[data-det]");
  if(inf){
    const sid = inf.dataset.det;
    details.has(sid) ? details.delete(sid) : details.add(sid);
    // the class right away, the set for the repaint a tick later
    inf.closest(".card").classList.toggle("det");
    return;
  }
  const el = ev.target.closest(".say");
  if(!el) return;
  const sid = el.dataset.sid;
  expanded.has(sid) ? expanded.delete(sid) : expanded.add(sid);
  el.classList.toggle("open");
});

// The page has no way to raise a native window, so the server does it over
// AppleScript; the button reports back in place because the window that comes
// forward is not this one - the user is looking elsewhere by then.
async function focusSession(btn){
  const label = btn.innerHTML;
  btn.disabled = true;
  try {
    const r = await (await fetch("/api/focus", {method: "POST", headers: {
      "Content-Type": "application/json"}, body: JSON.stringify({
        pid: Number(btn.dataset.pid), cwd: btn.dataset.cwd})})).json();
    if(!r.ok) throw new Error(r.error || "failed");
  } catch (e) {
    btn.innerHTML = "\u2717 " + esc(String(e.message || e).slice(0, 40));
    btn.title = String(e.message || e);
    setTimeout(() => { btn.innerHTML = label; btn.disabled = false; }, 4000);
    return;
  }
  btn.disabled = false;
}

function saState(a){
  if (a.state === "done") return `<i class="sa-st done" title="finished">&#10003;</i>`;
  if (a.state === "stopped")
    return `<i class="sa-st stopped" title="not finished, no activity for 15 min - interrupted?">&#9675;</i>`;
  const what = a.state === "tool" ? `running ${a.tool}` : "thinking";
  return `<i class="sa-st"><i class="spin" title="${esc(what)}"></i></i>`;
}

function card(s, now){
  const a = s.attention;
  // the card is painted by what the session is doing, the pill names the status itself -
  // `shell` and `waiting` are idle cards, though their pills keep saying which they are
  const st = a ? "att" : s.working ? "busy" : "idle";
  const pct = s.contextLimit ? Math.min(100, 100*s.context/s.contextLimit) : 0;
  const t = s.tokens;
  // what the whole session spent, its subagents included - each runs in a transcript of
  // its own, so the breakdown under the (i) is the main thread alone
  const spent = [t, ...s.subagents.map(a => a.tokens)];
  const tin = spent.reduce((x, k) => x + k.input + k.cache_read + k.cache_write, 0);
  const tout = spent.reduce((x, k) => x + k.output, 0);
  const subs = s.subagents.map(a => {
    const p = a.contextLimit ? Math.min(100, 100*a.context/a.contextLimit) : 0;
    const tip = `context ${n(a.context)} / ${n(a.contextLimit)} (${Math.round(p)} %)\n`
      + `in ${n(a.tokens.input)} · out ${n(a.tokens.output)} · `
      + `cache read ${n(a.tokens.cache_read)} · cache write ${n(a.tokens.cache_write)}\n`
      + `${a.turns} turns${a.model ? " · " + a.model : ""}`;
    return `<div title="${esc(tip)}">
      ${saState(a)}
      <span class="sa-name">${esc(a.type)}</span>
      <span class="sa-desc">${esc(a.desc)}</span>
      <span class="sa-tok">${ago(a.mtime, now)}</span>
      <i class="sa-pie${p >= 80 ? " hi" : ""}" style="--p:${p.toFixed(1)}"></i></div>`;
  }).join("");
  const said = a && a.lastAgent;
  const att = a ? `<div class="att-row">&#9203; <b>${esc(a.label)}</b> &middot; ${ago(a.since, now)}
      ${a.detail ? `<span class="d">${esc(a.detail)}</span>` : ""}
      ${said ? `<div class="say${expanded.has(s.sessionId) ? " open" : ""}"
        data-sid="${esc(s.sessionId)}" title="click to expand">${sayMd(said.text)}</div>` : ""
      }</div>` : "";
  return `<div class="card ${st}${details.has(s.sessionId) ? " det" : ""}">
    <div class="head"><h2>${esc(s.name)}</h2>
      <button class="i" data-det="${esc(s.sessionId)}"
        title="kind, pid, turns, when it was last active and the token breakdown"
        >&#9432;</button>
      ${s.host ? `<button class="go" data-pid="${s.pid}" data-cwd="${esc(s.cwd)}"
        title="bring the ${esc(s.host)} window running this session to the front"
        >&#8599; ${esc(s.host)}</button>` : ""}
      ${s.pr ? `<a class="pill pr" href="${esc(s.pr.url)}" target="_blank" rel="noreferrer"
        title="${esc(s.pr.url)}">PR #${esc(String(s.pr.number))}</a>` : ""}
      <span class="pill ${st}">${st === "busy" ? '<i class="spin"></i>' : ""}${
        a ? "needs you" : s.status || "idle"}</span></div>
    ${s.task ? `<div class="tkt" title="${esc(s.task.title || "")}"><b>${esc(s.task.ticket)}</b>${
      s.task.step ? " \u25b8 " + esc(s.task.step) : ""}</div>` : ""}
    <div class="repo">${s.repoUrl
      ? `<a href="${esc(s.repoUrl)}" target="_blank" rel="noreferrer"
          title="${esc(s.repoUrl)}">${esc(s.repo)}</a>` : esc(s.repo)}</div>
    ${s.branch ? `<div class="branch">${esc(s.branch)}</div>` : ""}
    ${s.worktree ? `<div class="wt">wt:${esc(s.worktree)}</div>` : ""}
    <div class="meta">${esc(s.model||"?")}${s.effort?" / "+esc(s.effort):""}
      <span class="det-only"> &middot; ${esc(s.kind)} &middot; pid ${s.pid}
      <br>${s.turns} turns &middot; active ${ago(s.active, now)} ago</span></div>
    ${att}
    <div class="bar"><i style="width:${pct}%"></i></div>
    <div class="toks">
      <div>context <b>${n(s.context)} / ${n(s.contextLimit)}</b></div>
      <div title="every token the session and its subagents sent (cache read and write included) and wrote"
        >in / out <b>${n(tin)} / ${n(tout)}</b></div>
      <div class="det-only">output <b>${n(t.output)}</b></div>
      <div class="det-only">cache read <b>${n(t.cache_read)}</b></div>
      <div class="det-only">cache write <b>${n(t.cache_write)}</b></div>
      <div class="det-only">input <b>${n(t.input)}</b></div>
      <div class="det-only">thinking <b>${n(t.thinking)}</b></div>
    </div>
    ${subs ? `<div class="subs">${subs}</div>` : ""}
  </div>`;
}

// The backlog is the same file the model reads - a ticket is prose, so render it as
// prose. No labels are hardcoded: whatever `**Foo:**` the file uses is what shows up.
const md = s => esc(s).replace(/`([^`]+)`/g, "<code>$1</code>")
                      .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");

// The last reply is markdown as the model wrote it - enough of it to read: paragraphs,
// bullets, headings as bold lines, fences. Folded it shows four lines, not two, because
// the first line is usually a greeting and the point is in the next ones.
function sayMd(text){
  const out = [];
  let para = [], list = [], pre = null;
  const endPara = () => { if(para.length){ out.push(`<p>${md(para.join(" "))}</p>`); para = []; } };
  const endList = () => {
    if(list.length){ out.push(`<ul>${list.map(l => `<li>${md(l)}</li>`).join("")}</ul>`); list = []; }
  };
  const flush = () => { endPara(); endList(); };
  for(const line of text.split("\n")){
    const t = line.trim();
    if(t.startsWith("```")){
      if(pre === null){ flush(); pre = []; }
      else { out.push(`<pre>${esc(pre.join("\n"))}</pre>`); pre = null; }
      continue;
    }
    if(pre !== null){ pre.push(line); continue; }
    const li = t.match(/^(?:[-*+]|\d+[.)])\s+(.*)/);
    const h = t.match(/^#{1,6}\s+(.*)/);
    if(li){ endPara(); list.push(li[1]); }
    else if(h){ flush(); out.push(`<p><b>${md(h[1])}</b></p>`); }
    else if(t){ endList(); para.push(t); }
    else flush();
  }
  if(pre !== null) out.push(`<pre>${esc(pre.join("\n"))}</pre>`);
  flush();
  return out.join("");
}

// Line by line, because a ``` fence is not always surrounded by blank lines - and an
// inline-code regex let loose across one swallows the rest of the ticket.
function body(t){
  const out = [];
  let para = [], pre = null;
  const flush = () => { if(para.length){ out.push(`<p>${md(para.join(" "))}</p>`); para = []; } };
  for(const line of t.body.split("\n")){
    if(line.trimStart().startsWith("```")){
      if(pre === null){ flush(); pre = []; }
      else { out.push(`<pre>${esc(pre.join("\n"))}</pre>`); pre = null; }
      continue;
    }
    const h = pre === null && line.match(/^#{1,6}\s+(.*)/);  // `## Done when` of a backlog/ ticket
    if(pre !== null) pre.push(line);
    else if(h){ flush(); out.push(`<p><b>${md(h[1])}</b></p>`); }
    else if(line.trim()) para.push(line.trim());
    else flush();
  }
  if(pre !== null) out.push(`<pre>${esc(pre.join("\n"))}</pre>`);  // unclosed fence
  flush();
  return out.join("");
}

// What a button last said - the board is repainted wholesale every tick, so a label
// written into the DOM would be gone before it is read. One slot: a second click replaces
// the message, and `key` (ticket+action) decides which button it is shown on.
let blFlash = null;  // {key, text, until}
async function flash(key, text, ms){
  const f = blFlash = {key, text, until: Infinity};
  await tick();  // the countdown starts when the label is painted, not when it is set -
  if(blFlash !== f) return;  // a slow /api/backlog would otherwise eat the whole message
  f.until = Date.now() + ms;
  setTimeout(tick, ms + 50);  // it has to expire even with auto-refresh stopped
}
const label = (key, dflt) =>
  blFlash && blFlash.key === key && Date.now() < blFlash.until ? esc(blFlash.text) : dflt;

function detail(t, p){
  const live = p.live.includes(t.id);
  const cmd = "/feature:start " + t.id;
  // every value an action needs rides on the button, the way the session cards carry
  // data-pid/data-cwd: a click is handled against the board that painted it, not against
  // whatever `blProj` has moved on to while a repaint was in flight
  const act = [`<button class="go" data-act="copy" data-id="${esc(t.id)}"
      data-cmd="${esc(cmd)}"
      title="copy ${esc(cmd)} to the clipboard">${label(t.id + ":copy", "copy")}</button>`];
  if(p.session) act.push(`<button class="go" data-act="focus" data-id="${esc(t.id)}"
      data-pid="${esc(String(p.session.pid))}" data-cwd="${esc(p.session.cwd)}"
      title="bring the ${esc(p.session.host)} window of this project to the front"
      >${label(t.id + ":focus", "\u2197 " + esc(p.session.host))}</button>`);
  return `<div class="tk"><div class="tk-h"><span class="tk-t">${
      live ? `<i class="spin" title="a session is running on this ticket"></i>` : ""}<span class="tk-id">${esc(t.id)}</span>${
      esc(t.title)}</span><span class="tk-act">${act.join("")}</span></div>`
    + t.fields.map(f => `<div class="tk-f"><b>${esc(f[0])}</b> ${md(f[1])}</div>`).join("")
    + (t.body ? `<div class="tk-b">${body(t)}</div>` : "")
    + `</div>`;
}

// which project and which ticket are open; the board is repainted on every tick, so
// neither can live in the DOM
let blProj = load("blProj", null), blSel = load("blSel", null);
// a stored project or ticket can be gone by the time it is read back - the session ended,
// the ticket was closed - so both are written through here and `board()` corrects them
function setProj(root){ blProj = root; save("blProj", root); setSel(null); }
function setSel(id){ blSel = id; save("blSel", id); }

// Diacritics folded away on both sides: the backlog is often Czech prose, the query is
// often typed without them.
const fold = s => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const matches = (t, words) => {
  const hay = fold([t.id, t.title, ...t.fields.flat(), t.body].join("\n"));
  return words.every(w => hay.includes(w));
};
let blQuery = "", blData = null;  // the last board, repainted as you type without a fetch
// `BL-24` also finds BL-240..249 and every ticket that mentions it, and the list is in the
// file's order - so a query that is exactly an id opens that ticket. Once per keystroke,
// not on every repaint, or a click on any other row would be undone three seconds later.
let blJump = false;

// [project picker, list + ticket] - two places, because the search box stands between them
function board(d){
  if(!d.projects.length) return ["", `<div class="bl-none">No open session sits in a project
    with a <code>backlog/</code> or a <code>BACKLOG.md</code>. <code>/feature:backlog-init</code> sets one up.</div>`];
  let p = d.projects.find(x => x.root === blProj);
  if(!p){ p = d.projects[0]; setProj(p.root); }
  const words = fold(blQuery).split(/\s+/).filter(Boolean);
  let groups = p.open.sections.map(s => [s.title, s.tickets, false]);
  if(p.done && p.done.count)  // closed tickets stay reachable, just dimmed and last
    groups.push(["closed", p.done.sections.flatMap(s => s.tickets), true]);
  if(words.length)
    groups = groups.map(([title, ts, done]) => [title, ts.filter(t => matches(t, words)), done])
                   .filter(g => g[1].length);
  const all = groups.flatMap(g => g[1]);
  const exact = blJump && words.length === 1 && all.find(t => fold(t.id) === words[0]);
  blJump = false;
  if(exact) setSel(exact.id);
  if(!all.some(t => t.id === blSel)) setSel(all.length ? all[0].id : null);
  const picker = d.projects.length > 1
    ? `<div class="tabs">` + d.projects.map(x => `<button class="tab${
        x.root === blProj ? " on" : ""}" data-root="${esc(x.root)}" title="${esc(x.root)}">${
        esc(x.name)} &middot; ${x.open.count}</button>`).join("") + `</div>`
    : "";
  const list = groups.map(([title, ts, done]) => `<div class="grp">${esc(title)} &middot; ${
    ts.length}</div>` + ts.map(t => `<div class="tr${t.id === blSel ? " on" : ""}${
      done ? " done" : ""}" data-id="${esc(t.id)}" title="${esc(t.title)}"><span class="id">${esc(t.id)}</span>
      <span class="ti">${esc(t.title)}</span>${p.live.includes(t.id)
        ? `<i class="spin" title="a session is running on this ticket"></i>` : ""}</div>`).join("")).join("");
  const sel = all.find(t => t.id === blSel);
  return [picker, `<div class="bl"><div><div class="meta">${p.open.count} open${
      words.length ? " &middot; " + all.length + " found" : ""}${
      p.open.lastId ? " &middot; last id " + esc(p.open.lastId) : ""} &middot; ${esc(p.root)}${
      p.open.note ? `<br>&#9888; ${esc(p.open.note)}` : ""}</div>
      ${list || `<div class="bl-none">nothing matches</div>`}</div><div>${
      sel ? detail(sel, p) : ""}</div></div>`];
}

function paintBoard(){
  const [pick, rest] = board(blData);
  document.getElementById("blPick").innerHTML = pick;
  document.getElementById("blBoard").innerHTML = rest;
}

const blq = document.getElementById("blq");
blq.addEventListener("input", () => { blQuery = blq.value; blJump = true; if(blData) paintBoard(); });
blq.addEventListener("keydown", ev => {
  if(ev.key === "Escape" && blq.value){ blq.value = ""; blq.dispatchEvent(new Event("input")); }
});

document.getElementById("backlog").addEventListener("click", ev => {
  const act = ev.target.closest("button[data-act]");
  if(act){ boardAction(act); return; }
  const proj = ev.target.closest("button[data-root]");
  if(proj){ setProj(proj.dataset.root); tick(); return; }
  const row = ev.target.closest(".tr");
  if(row){ setSel(row.dataset.id); tick(); }
});

// The board's own handler; `focusSession` stays with the grid, because it reports into
// `btn.innerHTML` with a 4 s timer and the board throws that node away every 3 s.
// Everything here - success and failure alike - goes through `blFlash` instead.
async function boardAction(btn){
  const d = btn.dataset, id = d.id, what = d.act, key = id + ":" + what;
  if(what === "copy"){
    try {
      await navigator.clipboard.writeText(d.cmd);
      flash(key, "\u2713 copied", 2500);
    } catch (e) { flash(key, "\u2717 " + String(e.message || e).slice(0, 30), 4000); }
    return;
  }
  if(blFlash && blFlash.key === key && blFlash.until === Infinity) return;  // still in flight
  flash(key, "\u2026", 30000);
  try {
    const r = await (await fetch("/api/focus", {method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({pid: Number(d.pid), cwd: d.cwd})})).json();
    if(!r.ok) throw new Error(r.error || "failed");
    flash(key, "\u2713", 3000);
  } catch (e) { flash(key, "\u2717 " + String(e.message || e).slice(0, 30), 5000); }
}

// --- the statistics view: where the tokens went, per project and over time ---
// The archive behind this goes back months and does not move while you look at it, so the
// view is deliberately not on the three-second tick: it is fetched when the tab opens and
// when it has gone stale, and every filter repaints from what is already here.
const DAY = 864e5;
const msOf = d => Date.parse(d + "T00:00:00Z");
const isoOf = ms => new Date(ms).toISOString().slice(0, 10);
const short = d => new Date(msOf(d)).toLocaleDateString(undefined, {month: "short", day: "numeric"});
const RANGES = [[30, "30 days"], [90, "90 days"], [0, "all"]];
// A month of transcripts does not change in a way anybody watches by the second, so the
// archive is read once an hour and the view sits still in between - no fetch, no repaint.
// `re-read now` in the sub line is there for the moment you do want it sooner.
const STATS_TTL = 36e5;
let stats = null, statsAt = 0, stPainted = false, stBusy = false;

// The payload outlives a reload in localStorage, so opening the tab does not have to wait on
// a read of the whole archive before it can show anything. It stays a cache and nothing more:
// the hourly rule above decides whether what came out of it is still good enough, and the
// stamp says when it was actually read, not when it was pulled out of storage.
const STATS_MAX = 2e6;  // a quota error would take the theme and the chosen view down with it

function stRestore(){
  const c = load("stats", null);
  // shape check, not paranoia - the payload's shape belongs to the version of the plugin
  // that wrote it, and a browser keeps storage across an update
  if(!c || !c.at || !c.data || !Array.isArray(c.data.projects)) return;
  stats = c.data;
  statsAt = c.at;
}

function stStore(){
  try {
    const raw = JSON.stringify({at: statsAt, data: stats});
    if(raw.length < STATS_MAX) localStorage.setItem(LS + "stats", raw);
  } catch (e) {}  // private windows, storage off, quota - none of it is worth a broken view
}

stRestore();
let stRange = load("st-range", 90);
let stMetric = load("st-metric", "total");  // everything sent and written, or the output alone
let stPick = load("st-pick", null);         // repository root; null is every project at once
if(!RANGES.some(r => r[0] === stRange)) stRange = 90;
if(stMetric !== "total" && stMetric !== "output") stMetric = "total";

function stSet(k, v){
  if(k === "range"){ stRange = v; save("st-range", v); }
  if(k === "metric"){ stMetric = v; save("st-metric", v); }
  if(k === "pick"){ stPick = stPick === v ? null : v; save("st-pick", stPick); }
  paintStats();
}

// the calendar day the machine is on - the archive is bucketed by local day, so the axis
// has to end on the same one
function stToday(now){
  const t = new Date(now * 1000), p = x => String(x).padStart(2, "0");
  return t.getFullYear() + "-" + p(t.getMonth() + 1) + "-" + p(t.getDate());
}

// The days the view covers, chunked into the columns of the chart. It starts at the first
// day with anything on it and never before - an axis of empty weeks in front of the
// archive would say "nothing happened" where the truth is "nothing was recorded".
function stBuckets(){
  let first = null;
  for(const p of stats.projects) for(const d in p.days) if(!first || d < first) first = d;
  if(!first) return null;
  const last = stToday(stats.now);
  if(stRange){
    const cut = isoOf(msOf(last) - (stRange - 1) * DAY);
    if(cut > first) first = cut;
  }
  if(first > last) return null;
  const days = [];
  for(let t = msOf(first); t <= msOf(last); t += DAY) days.push(isoOf(t));
  // a column per day reads up to about a quarter; past that it is a picket fence, so the
  // columns become weeks - counted back from today, so the last one ends on today
  const size = days.length > 92 ? 7 : 1;
  const out = [];
  for(let i = days.length; i > 0; i -= size) out.unshift(days.slice(Math.max(0, i - size), i));
  return {list: out, days, size};
}

// the five counters of a project over a set of days; the metric picks one number out of it
function stAgg(p, days){
  const a = [0, 0, 0, 0, 0];
  for(const d of days){ const r = p.days[d]; if(r) for(let i = 0; i < 5; i++) a[i] += r[i]; }
  return a;
}
const stTotal = a => a[0] + a[1] + a[2] + a[3];
// [agent seconds, wall seconds] over a set of days - of one project, or of `stats.work`
// for all of them. `|| {}`: a payload cached by a version without it is still served
function stWork(w, days){
  const a = [0, 0];
  for(const d of days){ const r = (w || {})[d]; if(r){ a[0] += r[0]; a[1] += r[1]; } }
  return a;
}
const stMetricOf = a => stMetric === "output" ? a[1] : stTotal(a);

// the axis wants a number to glance at; the exact one is a hover away, which is what
// keeps the gutter narrow enough for the chart to have the width
const nax = v => v >= 1e9 ? (v / 1e9).toFixed(1) + "B" : v >= 1e6 ? Math.round(v / 1e6) + "M"
  : v >= 1e3 ? Math.round(v / 1e3) + "k" : String(Math.round(v) || 0);
const CH = {h: 210, top: 10, right: 4, bottom: 22, left: 54};
// how far "every other project" sits back from the one that was picked. Deliberately under
// 3:1 against the card - the legend and the table carry the identity, the segment only has
// to give the accent something to be measured against
const REST_OP = ".6";
const REST_SWATCH = `background:var(--rest);opacity:${REST_OP}`;

// a column with its data end rounded and its foot square on the baseline
function col(x, y, w, h, r){
  if(h <= 0) return "";
  r = Math.min(r, w / 2, h);
  const f = v => v.toFixed(1);
  return `M${f(x)} ${f(y + h)}V${f(y + r)}A${f(r)} ${f(r)} 0 0 1 ${f(x + r)} ${f(y)}`
    + `H${f(x + w - r)}A${f(r)} ${f(r)} 0 0 1 ${f(x + w)} ${f(y + r)}V${f(y + h)}Z`;
}

function stTip(r){
  const head = r.from === r.to ? short(r.from) : short(r.from) + " – " + short(r.to);
  const unit = stMetric === "output" ? "output tokens" : "tokens";
  let s = `<b>${esc(head)}</b><div><span>${unit}</span><em>${n(r.all)}</em></div>`;
  if(stPick){
    const p = stats.projects.find(x => x.path === stPick);
    s += `<div><span><i style="background:var(--bar)"></i>${esc(p ? p.name : "picked")}</span>`
       + `<em>${n(r.pick)}</em></div>`
       + `<div><span><i style="${REST_SWATCH}"></i>other projects</span>`
       + `<em>${n(r.all - r.pick)}</em></div>`;
  }
  return s;
}

function chart(w, rows){
  const iw = Math.max(60, w - CH.left - CH.right), ih = CH.h - CH.top - CH.bottom;
  const base = CH.top + ih;
  const max = Math.max(1, ...rows.map(r => r.all));
  const step = iw / rows.length, bw = Math.max(1, Math.min(26, step - 2));
  let wk = "", g = "", b = "", hits = "", xl = "";
  rows.forEach((r, i) => {
    if(r.from !== r.to) return;  // a weekly column is part weekend by definition
    const d = new Date(msOf(r.from)).getUTCDay();
    if(d !== 0 && d !== 6) return;
    wk += `<rect x="${(CH.left + i * step).toFixed(1)}" y="${CH.top}"`
      + ` width="${step.toFixed(1)}" height="${ih}" fill="var(--fg)" fill-opacity=".045"/>`;
  });
  for(const f of [0, .5, 1]){
    const y = (base - f * ih).toFixed(1);
    g += `<line class="gl" x1="${CH.left}" x2="${CH.left + iw}" y1="${y}" y2="${y}"/>`
       + `<text class="ax" x="${CH.left - 8}" y="${y}" text-anchor="end"`
       + ` dominant-baseline="middle">${nax(max * f)}</text>`;
  }
  const every = Math.max(1, Math.ceil(rows.length / 6));
  rows.forEach((r, i) => {
    const x = CH.left + i * step + (step - bw) / 2;
    if(stPick){
      const hp = (r.pick / max) * ih, ho = ((r.all - r.pick) / max) * ih;
      const gap = hp > 0 && ho > 0 ? 2 : 0;  // the surface shows between two segments
      if(ho > gap) b += `<path d="${col(x, base - hp - ho, bw, ho - gap, 3)}"`
        + ` fill="var(--rest)" fill-opacity="${REST_OP}"/>`;
      if(hp > 0) b += `<path d="${col(x, base - hp, bw, hp, ho > 0 ? 0 : 3)}" fill="var(--bar)"/>`;
    } else if(r.all > 0){
      b += `<path d="${col(x, base - (r.all / max) * ih, bw, (r.all / max) * ih, 3)}" fill="var(--bar)"/>`;
    }
    hits += `<rect class="hit" x="${(CH.left + i * step).toFixed(1)}" y="${CH.top}"`
      + ` width="${step.toFixed(1)}" height="${ih}" rx="4" data-tip="${esc(stTip(r))}"/>`;
    if(i % every === 0)
      xl += `<text class="ax" x="${(x + bw / 2).toFixed(1)}" y="${CH.h - 6}"`
        + ` text-anchor="middle">${esc(short(r.from))}</text>`;
  });
  return `<svg class="ch" width="${w}" height="${CH.h}" viewBox="0 0 ${w} ${CH.h}">`
    + wk + g + b + hits + xl + `</svg>`;
}

function spark(vals){
  const max = Math.max(1, ...vals), w = 64, h = 18;
  const step = w / vals.length, bw = Math.max(1, step - 1);
  return `<svg class="sp" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">` + vals.map((v, i) => {
    const bh = v > 0 ? Math.max(1, (v / max) * h) : 0;
    return bh ? `<rect x="${(i * step).toFixed(1)}" y="${(h - bh).toFixed(1)}"`
      + ` width="${bw.toFixed(1)}" height="${bh.toFixed(1)}"`
      + ` rx="${Math.min(1.5, bw / 2).toFixed(1)}" fill="var(--bar)"/>` : "";
  }).join("") + `</svg>`;
}

// the value travels through an onclick attribute, so the quotes JSON.stringify writes have
// to become entities on the way - a bare `"project path"` ends the attribute at its own first
// quote, and the handler is cut in half
const arg = v => esc(JSON.stringify(v));

function seg(k, opts, cur){
  return `<div class="seg">` + opts.map(([v, l]) =>
    `<button class="${v === cur ? "on" : ""}" onclick="stSet('${k}',${arg(v)})">`
    + `${esc(l)}</button>`).join("") + `</div>`;
}

function paintStats(){
  const el = document.getElementById("stats");
  if(!stats){ el.innerHTML = `<div class="st-none">loading…</div>`; return; }
  const b = stBuckets();
  if(!b){ el.innerHTML = `<div class="st-none">no transcripts in this range.</div>`; return; }

  // every project, aggregated over the range; the chart, the tiles and the table are all
  // this one table of numbers seen from different sides
  const rows = stats.projects.map(p => {
    const a = stAgg(p, b.days);
    return {p, a, work: stWork(p.work, b.days)[0], total: stTotal(a), metric: stMetricOf(a),
            spark: b.list.map(ds => stMetricOf(stAgg(p, ds)))};
  }).filter(r => r.total > 0).sort((x, y) => y.metric - x.metric);
  if(!rows.length){ el.innerHTML = `<div class="st-none">no tokens in this range.</div>`; return; }
  if(!rows.some(r => r.p.path === stPick)) stPick = null;  // filtered out by the range

  const cols = b.list.map((ds, i) => ({
    from: ds[0], to: ds[ds.length - 1],
    all: rows.reduce((s, r) => s + r.spark[i], 0),
    pick: (rows.find(r => r.p.path === stPick) || {spark: []}).spark[i] || 0,
  }));
  const sum = [0, 0, 0, 0, 0];
  for(const r of rows) for(let i = 0; i < 5; i++) sum[i] += r.a[i];
  const T = {input: sum[0], cache_read: sum[2], cache_write: sum[3]};
  const W = stWork(stats.work, b.days);
  const top = cols.reduce((m, c) => c.all > m.all ? c : m, cols[0]);
  const pick = rows.find(r => r.p.path === stPick);
  const unit = stMetric === "output" ? "output tokens" : "tokens";

  el.innerHTML =
      `<div class="st-row">`
    + `<span class="st-lbl">range</span>${seg("range", RANGES, stRange)}`
    + `<span class="st-lbl">count</span>`
    + seg("metric", [["total", "all tokens"], ["output", "output only"]], stMetric)
    + `<button class="rf" onclick="refreshStats(this)" title="read the archive again now">`
    + `<b>\u21bb</b>refresh</button>`
    + `</div>`
    + `<div class="kpis">`
    + kpi(n(stTotal(sum)), "tokens total", "", "Every token in the range - input, output,"
      + " cache read and cache write.")
    + kpi(n(sum[1]), "output tokens", "", "Tokens the model wrote in the range.")
    + kpi(hit(T), "cache hit", "", "Share of the input side served from the prompt cache.")
    + kpi(n(sum[4]), "turns", "", "Requests made to the model in the range.")
    + kpi(hrs(W[0]), "work time", "", "How long agents worked in the range, every"
      + " session's turns added up - three sessions busy through one hour are three hours. Waiting"
      + " for your answer and silences over 30 minutes are not in it.")
    + kpi(hrs(W[1]), "work time netto", "", "How long in the range at least one agent was"
      + " working - the same hour with three sessions busy counts once.")
    + kpi(rows.length, "projects", "", "Projects with tokens in the range - a repository's"
      + " worktrees and subdirectories count as one.")
    + kpi(short(top.from), "busiest " + (b.size > 1 ? "week" : "day"), "", "The "
      + (b.size > 1 ? "week" : "day") + " with the most " + unit + " in the range.")
    + `</div>`
    + `<div class="pane">`
    + `<h3>${esc(pick ? pick.p.name : "All projects")} · ${unit} over time</h3>`
    + `<div class="cap">${b.size > 1 ? "per week" : "per day"}, `
    + `${esc(short(cols[0].from))} – ${esc(short(cols[cols.length - 1].to))}`
    + (pick ? ` · the rest of the bar is every other project` : ``)
    + (pick ? ` · <a href="#" onclick="stSet('pick',${arg(stPick)});return false">clear</a>` : ` · pick a project below to single it out`)
    + `</div><div id="ch"></div>`
    // the legend is there whether or not a project is picked - it names what the accent
    // means either way, and a line that comes and goes shoves the whole table up and down
    + `<div class="lg"><span><i style="background:var(--bar)"></i>`
    + `${pick ? esc(pick.p.name) : "all projects"}</span>`
    + (pick ? `<span><i style="${REST_SWATCH}"></i>other projects</span>` : ``)
    + `</div>`
    + `</div>`
    + `<div class="pane">`
    + `<div class="pt-wrap"><table class="pt"><thead><tr><th>project</th><th>trend</th><th>share</th>`
    + `<th>${esc(unit)}</th>`
    + (stMetric === "output" ? `` : `<th>output</th>`)  // the metric column already is it
    + `<th>cache hit</th><th>turns</th><th>work time</th>`
    + `<th>sessions</th></tr></thead><tbody>`
    + rows.map(r => {
        const share = stMetricOf(sum) ? r.metric / stMetricOf(sum) : 0;
        return `<tr class="${r.p.path === stPick ? "on" : ""}"`
          + ` onclick="stSet('pick',${arg(r.p.path)})">`
          + `<td><span class="nm">${esc(r.p.name)}</span>`
          + `<span class="pa">${esc(r.p.path)}</span></td>`
          + `<td>${spark(r.spark)}</td>`
          + `<td><span class="bar"><i style="width:${(share * 100).toFixed(1)}%"></i></span>`
          + ` ${Math.round(share * 100)}%</td>`
          + `<td>${n(r.metric)}</td>`
          + (stMetric === "output" ? `` : `<td>${n(r.a[1])}</td>`)
          + `<td>${hit({input: r.a[0], cache_read: r.a[2], cache_write: r.a[3]})}</td>`
          + `<td>${n(r.a[4])}</td><td>${hrs(r.work)}</td><td>${r.p.sessions}</td></tr>`;
      }).join("")
    + `</tbody></table></div>`
    + `<div class="cap" style="margin:10px 0 0">sessions is the whole archive; every other`
    + ` number follows the range.</div></div>`;
  stCols = cols;
  paintChart();
}

// the chart is the one thing that has to know how wide it ended up, so it is drawn after
// the pane around it is in the document - and again whenever that width changes
let stCols = null, stRaf = 0;
function paintChart(){
  const holder = document.getElementById("ch");
  if(!holder || !stCols) return;
  holder.innerHTML = chart(Math.max(280, holder.clientWidth), stCols);
}
addEventListener("resize", () => {
  cancelAnimationFrame(stRaf);
  stRaf = requestAnimationFrame(() => { if(view === "stats") paintChart(); });
});

// one tooltip for every mark on the page, found by delegation - the panes are rebuilt
// from innerHTML on every filter, and a listener per column would not survive that
addEventListener("mousemove", e => {
  const tip = document.getElementById("tip");
  const t = e.target instanceof Element ? e.target.closest("[data-tip]") : null;
  if(!t){ tip.hidden = true; return; }
  if(tip.dataset.for !== t.dataset.tip){ tip.innerHTML = t.dataset.tip; tip.dataset.for = t.dataset.tip; }
  tip.hidden = false;
  const r = tip.getBoundingClientRect();
  tip.style.left = Math.max(8, Math.min(innerWidth - r.width - 8, e.clientX + 14)) + "px";
  tip.style.top = Math.max(8, e.clientY - r.height - 12) + "px";
});

// the sub line on this view answers "how old is what I am looking at", which is a
// different question from the one the other two views ask their tick
function stampStats(){
  document.getElementById("sub").innerHTML =
    "archive read " + new Date(statsAt).toLocaleTimeString() + " \u00b7 re-read hourly";
}

// the row is rebuilt by the repaint that ends the read, so the button has no state to put
// back - it only has to say it heard the click
async function refreshStats(btn){
  btn.disabled = true;
  btn.innerHTML = `<i class="spin"></i>reading\u2026`;
  await tickStats(true);
}

async function tickStats(force){
  const stale = force || !stats || Date.now() - statsAt > STATS_TTL;
  if(!stale && stPainted) return;  // nothing has happened that the page does not already show
  if(stale){
    // a cold read takes over a second and `statsAt` only moves when it lands, so without
    // this the ticks that fall inside it would each start a read of their own
    if(stBusy) return;
    stBusy = true;
    try {
      stats = await (await fetch("/api/stats")).json();
      statsAt = Date.now();
      stStore();
    } finally { stBusy = false; }
  }
  stPainted = true;
  stampStats();
  paintStats();
}

// --- the tasks view: what the sessions worked on, whichever session it was in ---
// Read out of the whole archive, like the statistics, but somebody watches it while the work
// goes on - so it is re-read once a minute, not once an hour. The open task is fetched on its
// own: the timeline and the log of every task at once would be megabytes.
const TASKS_TTL = 6e4;
const TK_RANGES = [[7, "7 days"], [30, "30 days"], [0, "all"]];
const TK_LOG = 100;  // lines of the log shown before "show all"
let tkDays = load("tk-days", 7), tkSel = load("tk-sel", null);
if(!TK_RANGES.some(r => r[0] === tkDays)) tkDays = 7;
let tkList = null, tkOne = null, tkAt = 0, tkBusy = false, tkAgain = false, tkAll = false, tkErr = "";

// The last list outlives a reload, because the first read after a restart of the server takes
// seconds. It is only there to look at meanwhile: tkAt stays 0, so it is read again right away,
// and until then the page says how old it is. The detail is not kept - it has the answers of
// the agents, which can quote anything and would stay here after the transcripts are gone.
let tkOld = false;  // the list on the page is the stored one
{
  const c = load("tk-list", null);
  if(c && c.days === tkDays && c.data && Array.isArray(c.data.tasks)){ tkList = c.data; tkOld = true; }
}

const when = t => new Date(t*1000).toLocaleString([], {day:"numeric", month:"numeric",
  hour:"2-digit", minute:"2-digit", hour12:false});
const sum4 = a => a[0] + a[1] + a[2] + a[3];
function usd(c){
  if(c.usd === null) return "no price yet";
  return (c.estimated ? "~" : "") + "$" + c.usd.toFixed(2) + (c.incomplete ? " +" : "");
}
const tkStep = s => s ? (s.estimated ? "~" : "") + s.name : "";

function tkRow(t, now){
  return `<div class="tr tkr${t.id === tkSel ? " on" : ""}" data-id="${esc(t.id)}">
    <div class="tkr-h">${t.ticket ? `<span class="id">${esc(t.ticket)}</span>` : ""}<span class="ti"
      title="${esc(t.title)}">${esc(t.title)}</span>${t.state === "running" ? `<i class="spin"></i>`
        : t.state === "waiting" ? `<span class="tkr-w">needs you</span>` : ""}</div>
    <div class="tkr-m">${esc([t.name, t.state === "done" ? "done" : tkStep(t.step),
      n(sum4(t.tokens)) + " tokens", usd(t.cost), ago(t.last, now) + " ago"].filter(Boolean).join(" \u00b7 "))}</div></div>`;
}

// tokens over time: the smallest round step that keeps the columns countable
const TK_STEPS = [60, 300, 900, 1800, 3600, 10800, 21600, 43200, 86400, 604800];
function tkTokens(t){
  if(!t.buckets.length) return "";
  const from = t.buckets[0][0], to = t.buckets[t.buckets.length - 1][0];
  const step = TK_STEPS.find(s => (to - from) / s < 60) || TK_STEPS[TK_STEPS.length - 1];
  const base = Math.floor(from / step) * step, cols = [];
  for(let i = 0; i <= Math.max(11, Math.floor((to - base) / step)); i++) cols.push([0, 0]);  // 12: no column as wide as the page
  for(const [m, own, ag] of t.buckets){
    const c = cols[Math.floor((m - base) / step)];
    c[0] += own; c[1] += ag;
  }
  const max = Math.max(1, ...cols.map(c => c[0] + c[1])), H = 90, w = 100 / cols.length;
  return `<svg class="tk-ch" viewBox="0 0 100 ${H}" preserveAspectRatio="none" height="${H}">` + cols.map((c, i) => {
    const a = H * c[0] / max, b = H * c[1] / max, x = (i * w + w * .1).toFixed(2), W = (w * .8).toFixed(2);
    const tip = `<b>${esc(when(base + i * step))}</b><div><span>session</span><em>${n(c[0])}</em></div>`
      + `<div><span>agents</span><em>${n(c[1])}</em></div>`;
    return `<rect x="${x}" y="${(H - a).toFixed(1)}" width="${W}" height="${a.toFixed(1)}" fill="var(--bar)"/>`
      + `<rect x="${x}" y="${(H - a - b).toFixed(1)}" width="${W}" height="${b.toFixed(1)}" fill="var(--rest)"/>`
      + `<rect class="hit" x="${(i * w).toFixed(2)}" y="0" width="${w.toFixed(2)}" height="${H}" data-tip="${esc(tip)}"/>`;
  }).join("") + `</svg><div class="tk-ax"><span>${esc(when(base))}</span><span>one column is ${
    esc(dur(step))}</span><span>${esc(when(base + cols.length * step))}</span></div>`;
}

// The timeline as a table: a row per stretch of a session, under it a row per step and, once opened,
// a row per agent. What is open lives out here, keyed by times rather than by order - the detail is
// rebuilt every minute and a new row must not open a different one.
const tlOpen = new Set(), tlShut = new Set();
const tlSum = l => l.reduce((a, b) => a.map((v, i) => v + b[i]), [0, 0, 0, 0]);
function tkTimeline(t){
  const own = x => sum4(x.own), ag = x => sum4(tlSum(x.agents.map(a => a.tokens)));
  const steps = t.runs.flatMap(r => r.steps), total = sum4(t.tokens);
  const maxW = Math.max(1, ...steps.map(x => x.work)), maxT = Math.max(1, ...steps.map(x => own(x) + ag(x)));
  const cell = (text, a, b, max, tip) => `<td data-tip="${esc(tip)}"><div class="tl-m"><span>${text}</span><div>${
    [[a, ""], [b, ` class="ag"`]].map(([v, c]) => v ? `<i${c} style="width:${(100 * v / max).toFixed(2)}%"></i>` : "").join("")}</div></div></td>`;
  const line = (k, v) => `<div><span>${k}</span><em>${v}</em></div>`;
  const kinds = k => ["input", "output", "cache read", "cache write"].map((l, i) => line(l, n(k[i]))).join("");
  const time = (x, max) => cell((x.wait ? `<b class="tl-q">\u25d4</b> ` : "") + (x.work ? esc(dur(x.work)) : "\u2013"), x.work, 0, max,
    `<b>${esc(when(x.from))} \u2013 ${esc(when(x.to))}</b>` + (x.work ? line("work", esc(dur(x.work))) : line("no length recorded, or counted in another session", ""))
    + (x.wait ? line("waiting for your answer", esc(dur(x.wait))) : ""));
  const toks = (x, max) => cell(n(own(x) + ag(x)), own(x), ag(x), max,
    `<b>${total ? Math.round(100 * (own(x) + ag(x)) / total) : 0} % of the task</b>` + line("session", n(own(x))) + line("agents", n(ag(x)))
    + kinds(tlSum([x.own, ...x.agents.map(a => a.tokens)])));
  const arrow = (has, open) => `<span class="o">${has ? open ? "\u25be" : "\u25b8" : ""}</span>`;
  const agent = (a, key) => {
    const open = a.reply && tlOpen.has(key);
    return `<tr class="a"${a.reply ? ` data-tl="${esc(key)}"` : ""}><td>${esc(when(a.from))}</td><td class="nm" title="${
      esc(a.label + (a.type ? " \u00b7 " + a.type : ""))}">${arrow(a.reply, open)}${esc(a.label)}</td><td></td>${
      cell(esc(dur(a.work)), 0, Math.min(a.work, maxW), maxW, `<b>${esc(when(a.from))} \u2013 ${esc(when(a.to))}</b>` + line("work", esc(dur(a.work))))}${
      cell(n(sum4(a.tokens)), 0, sum4(a.tokens), maxT, `<b>${esc(a.label)}</b>` + kinds(a.tokens))}</tr>`
      + (open ? `<tr class="r"><td></td><td colspan="4"><pre>${esc(a.reply)}</pre>${
        a.cut ? `<div class="d">the rest is only in the transcript</div>` : ""}</td></tr>` : "");
  };
  const row = (r, x) => {
    const key = [t.id, r.session, r.from, x.from, x.name].join(" "), has = x.agents.length > 0, open = has && tlOpen.has(key);
    return `<tr${has ? ` data-tl="${esc(key)}"` : ""}><td class="d">${esc(when(x.from))}</td><td>${arrow(has, open)}${
      x.name === null ? `<span class="d">${r.steps.length > 1 ? "before the first step" : "no step recorded"}</span>` : x.name === "hotovo" ? `<span class="st fin">\u2713 ${esc(x.name)}</span>`
        : `<span class="${x.estimated ? "d" : "st"}">${esc(tkStep(x))}</span>`}</td><td class="d">${x.agents.length || ""}</td>${
      time(x, maxW)}${toks(x, maxT)}</tr>` + (open ? x.agents.map((a, i) => agent(a, key + " " + a.from + " " + i)).join("") : "");
  };
  const run = r => {
    const key = [t.id, r.session, r.from].join(" "), plain = r.steps.length === 1 && r.steps[0].name === null && !r.steps[0].agents.length;
    const all = {from: r.from, to: r.to, own: tlSum(r.steps.map(x => x.own)), agents: r.steps.flatMap(x => x.agents),
      work: r.steps.reduce((s, x) => s + x.work, 0), wait: r.steps.reduce((s, x) => s + x.wait, 0)};
    const open = !plain && !tlShut.has(key);
    return `<tr class="s"${plain ? "" : ` data-tl="${esc(key)}" data-run`}><td colspan="2">${arrow(!plain, open)}${esc(when(r.from))}
      <span class="d">\u00b7 session ${esc(r.session.slice(0, 8))} \u00b7 ${r.steps.length === 1 && r.steps[0].name === null ? "no step recorded"
        : r.steps.length + " step" + (r.steps.length > 1 ? "s" : "")}</span></td><td class="d">${all.agents.length || ""}</td>${
      time(all, Math.max(1, t.work))}${toks(all, Math.max(1, total))}</tr>` + (open ? r.steps.map(x => row(r, x)).join("") : "");
  };
  return `<div class="tl-w"><table class="tl"><thead><tr><th>started</th><th>step</th><th>agents</th><th>time</th><th>tokens</th></tr></thead>
    <tbody>${t.runs.map(run).join("")}</tbody></table></div>
    <div class="lg"><span><i style="background:var(--bar)"></i>session</span><span><i style="background:var(--rest)"></i>agents</span>
    <span><b class="tl-q">\u25d4</b> it also waited for your answer, not counted in the time</span></div>`;
}

function tkDetail(t, now){
  const f = (k, v) => v ? `<div class="tk-f"><b>${k}</b> ${v}</div>` : "";
  const total = sum4(t.tokens);
  const models = Object.entries(t.models).sort((a, b) => b[1] - a[1])
    .map(([m, v]) => `${esc(m)} ${total ? Math.round(100 * v / total) : 0} %`).join(" \u00b7 ");
  const log = tkAll ? t.log : t.log.slice(-TK_LOG);
  return `<div class="pane"><div class="tk-h"><span class="tk-t">${t.ticket
      ? `<span class="tk-id">${esc(t.ticket)}</span>` : ""}${esc(t.title)}</span><span class="pill ${
      {running: "busy", waiting: "att"}[t.state] || "idle"}">${esc(t.state === "waiting" ? "needs you" : t.state)}</span></div>
    ${f("project", `${esc(t.name)} <span class="tk-p">${esc(t.root)}</span>`)}
    ${f("branch", t.branches.map(esc).join(", "))}
    ${f("step", esc(tkStep(t.step)))}
    ${f("cost", esc(usd(t.cost)) + (t.cost.notes.length ? ` <span class="tk-p">${esc(t.cost.notes.join("; "))}</span>` : ""))}
    ${f("tokens", `${n(total)} <span class="tk-p">input ${n(t.tokens[0])} \u00b7 output ${n(t.tokens[1])} \u00b7 cache read ${
      n(t.tokens[2])} \u00b7 cache write ${n(t.tokens[3])}</span>`)}
    ${f("models", models)}
    ${f("time", `${esc(hrs(t.work))} of work <span class="tk-p">${esc(when(t.first))} \u2013 ${esc(when(t.last))}, ${
      t.sessions} session${t.sessions > 1 ? "s" : ""}</span>`)}</div>
    <div class="pane"><h3>Timeline</h3><div class="cap">a full bar is the biggest step of the task \u00b7 ~ is an estimate</div>${
      tkTimeline(t)}</div>
    <div class="pane"><h3>Tokens over time</h3><div class="cap">everything sent and written</div>${tkTokens(t)}
      <div class="lg"><span><i style="background:var(--bar)"></i>session</span><span><i
        style="background:var(--rest)"></i>agents</span></div></div>
    <div class="pane"><h3>Log</h3>${t.log.length > log.length
      ? `<div class="cap">the last ${log.length} of ${t.log.length} \u00b7 <a href="#" data-all>show all</a></div>` : `<div class="cap"></div>`}
      ${log.map(l => `<div class="tk-l"><span>${esc(when(l.at))}</span><i>${esc(l.kind)}</i><span>${esc(l.text)}</span></div>`).join("")}</div>`;
}

function paintTasks(){
  const el = document.getElementById("tasks");
  if(!tkList){ el.innerHTML = `<div class="st-none">${tkErr ? esc(tkErr) : "reading transcripts\u2026"}</div>`; return; }
  const now = tkOld ? Date.now()/1000 : tkList.now, live = tkList.tasks.filter(t => t.state === "running" || t.state === "waiting");
  const rest = tkList.tasks.filter(t => !live.includes(t));
  const grp = (name, ts) => ts.length ? `<div class="grp">${name} \u00b7 ${ts.length}</div>` + ts.map(t => tkRow(t, now)).join("") : "";
  el.innerHTML = `<div class="st-row"><span class="st-lbl">worked on in</span><div class="seg">${TK_RANGES.map(([v, l]) =>
      `<button data-days="${v}" class="${v === tkDays ? "on" : ""}">${l}</button>`).join("")}</div>
      <span class="sub">${tkOld ? esc(tkAge()) : tkList.since ? "transcripts go back to " + esc(when(tkList.since)) : ""}</span>
      <button class="rf" data-re title="read the transcripts again now"><b>\u21bb</b>refresh</button></div>`
    + (tkErr ? `<div class="st-none">${esc(tkErr)}</div>` : "")
    + `<div class="bl"><div>${grp("active", live) + grp("recent", rest) || `<div class="st-none">no tasks in this range.</div>`}</div>
      <div>${tkOne && tkOne.task.id === tkSel ? tkDetail(tkOne.task, now)
        : `<div class="st-none">${tkSel ? "reading\u2026" : "pick a task."}</div>`}</div></div>`;
}

async function tkFetch(){
  const id = tkSel;
  if(!id) return;
  const r = await fetch("/api/task?id=" + encodeURIComponent(id));
  if(id !== tkSel) return;  // another one was picked meanwhile
  // a task without a ticket is known by its topic, so it can turn into another one
  if(r.status === 404){ tkOne = null; tkPick(null); return; }
  if(!r.ok) throw new Error("HTTP " + r.status);
  tkOne = await r.json();
}
function tkPick(id){ tkSel = id; tkAll = false; save("tk-sel", id); }

const tkAge = () => "as of " + when(tkList.now) + (tkErr ? "" : " \u00b7 reading transcripts\u2026");
function stampTasks(){
  document.getElementById("sub").textContent = tkOld ? tkAge()
    : "transcripts read " + new Date(tkAt).toLocaleTimeString() + " \u00b7 re-read every minute";
}

async function tickTasks(force){
  if(tkBusy){ tkAgain = tkAgain || !!force; return; }  // another range was picked during a read
  if(!force && Date.now() - tkAt < TASKS_TTL) return;
  tkBusy = true;
  if(!tkAt){
    // another version of the plugin may have stored rows of another shape
    try { paintTasks(); if(tkOld) stampTasks(); }
    catch (e) { tkList = null; tkOld = false; paintTasks(); }
  }
  try {
    const days = tkDays, r = await fetch("/api/tasks?days=" + days);
    if(!r.ok) throw new Error("HTTP " + r.status);
    tkList = await r.json();
    tkOld = false;
    save("tk-list", {days, data: tkList});
    if(!tkSel && tkList.tasks.length) tkPick(tkList.tasks[0].id);
    await tkFetch();
    tkErr = "";
  } catch (e) { tkErr = "reading the tasks failed: " + (e.message || e); }
  finally { tkBusy = false; tkAt = Date.now(); }
  if(tkAgain){ tkAgain = false; return tickTasks(true); }
  if(view !== "tasks") return;
  stampTasks();
  if(tkList) document.title = (tkList.waiting ? `(${tkList.waiting}) ` : "") + "Claudemon";
  paintTasks();
}

document.getElementById("tasks").addEventListener("click", async ev => {
  const hit = s => ev.target.closest(s);
  if(hit("[data-days]")){ tkDays = Number(hit("[data-days]").dataset.days); save("tk-days", tkDays); paintTasks(); tickTasks(true); }
  else if(hit("[data-re]")){ hit("[data-re]").disabled = true; tickTasks(true); }
  else if(hit("[data-all]")){ ev.preventDefault(); tkAll = true; paintTasks(); }
  else if(hit("[data-tl]")){
    const {tl, run} = hit("[data-tl]").dataset, set = run === undefined ? tlOpen : tlShut;
    if(!set.delete(tl)) set.add(tl);
    paintTasks();
  }
  else if(hit(".tkr")){
    const id = hit(".tkr").dataset.id;
    tkPick(id);
    paintTasks();
    try { await tkFetch(); tkErr = ""; }
    catch (e) { if(id === tkSel) tkErr = "reading the task failed: " + (e.message || e); }
    paintTasks();
  }
});

// which view is painted; only one of them shows at a time - with eight sessions the
// board would be a scroll away, which is not a board
const VIEWS = ["sessions", "tasks", "backlog", "stats"];
let view = load("view", "sessions");
if(!VIEWS.includes(view)) view = "sessions";

// The board is only meaningful where an open project has a BACKLOG.md; on a machine with
// none the tab opens an empty page, so it is not shown at all. The answer arrives with the
// first poll, which is a tick away - so the last one is remembered, otherwise the tab would
// flicker in or out on every load.
let hasBacklog = load("has-backlog", true);
if(view === "backlog" && !hasBacklog) view = "sessions";

function paintBacklogTab(){
  document.querySelector('.tab[data-v="backlog"]').hidden = !hasBacklog;
}

function setBacklogTab(on){
  if(on === hasBacklog) return;
  hasBacklog = on;
  save("has-backlog", on);
  paintBacklogTab();
  if(!on && view === "backlog") setView("sessions");  // the board just went away under it
}
function setView(v){
  view = v;
  save("view", v);
  stPainted = false;  // whichever view is arrived at gets one paint
  // only the view tabs - the board's project picker shares the class and would lose its
  // own `on` until the next repaint three seconds later
  document.querySelectorAll(".tab[data-v]").forEach(b => b.classList.toggle("on", b.dataset.v === v));
  document.getElementById("kpis").hidden = v !== "sessions";
  document.getElementById("grid").hidden = v !== "sessions";
  document.getElementById("backlog").hidden = v !== "backlog";
  document.getElementById("stats").hidden = v !== "stats";
  document.getElementById("tasks").hidden = v !== "tasks";
  if(v === "tasks") tkAt = 0;  // the sub line and the numbers are due the moment it opens
  document.getElementById("tip").hidden = true;
  tick();
}

function stamp(){
  document.getElementById("sub").innerHTML =
    "updated " + new Date().toLocaleTimeString() + " · auto-refresh "
    + `<button class="iv" onclick="cycleRefresh()" title="click to change the interval">`
    + INTERVALS[ivIdx][1] + `</button>`;
}

async function tickBacklog(){
  const d = await (await fetch("/api/backlog")).json();
  setBacklogTab(d.projects.length > 0);
  stamp();
  blData = d;
  paintBoard();
  document.title = (d.waiting ? `(${d.waiting}) ` : "") + "Claudemon";
}

async function tick(){
  try {
    if(view === "backlog"){ await tickBacklog(); return; }
    if(view === "stats"){ await tickStats(); return; }
    if(view === "tasks"){ await tickTasks(); return; }
    const d = await (await fetch("/api/state")).json();
    const T = d.totals, now = d.now;
    setBacklogTab(T.backlogs > 0);
    const U = d.usage;
    stamp();
    // a tooltip is no use in the Dock app, which shows none - so it is said here as well
    document.getElementById("usage-at").textContent = U
      ? "usage fetched " + (U.fetchedAt ? new Date(U.fetchedAt*1000).toLocaleTimeString() : "never")
        + " \u00b7"
      : "";
    document.getElementById("kpis").innerHTML =
      planKpis(U, now)
      + kpi(hm(T.work[0]), "worked today", "", "How long agents worked today, every session's"
        + " turns added up - three sessions busy through one hour are three hours. Time spent"
        + " waiting on you and silences over 30 minutes are not in it.")
      + kpi(hm(T.work[1]), "worked today netto", "more-only", "How long today at least one agent"
        + " was working - the same hour with three sessions busy counts once.")
      + kpi(T.sessions, "sessions", "more-only", "Claude Code sessions open on this machine.")
      + kpi(T.busy, "busy", "more-only", "Sessions working on a turn right now.")
      + `<div class="kpi more-only${T.waiting ? " att" : ""}" `
      + descOf("Sessions waiting on you - a permission to grant or a prompt to answer.")
      + `><b>${T.waiting}</b><span>need you</span></div>`
      + kpi(n(T.context), "context total", "more-only",
        "Context window in use, summed over the open sessions.")
      + kpi(n(T.output), "output tokens", "more-only", "Tokens the model wrote in the open sessions.")
      + kpi(hit(T), "cache hit", "more-only", "Share of the input side served from the prompt"
        + " cache - what keeps a long session cheap.")
      + kpi(T.subagents, "subagents", "more-only", "Subagents spawned by the open sessions.")
      + kpi(T.turns, "turns", "more-only", "Requests made to the model by the open sessions.")
      + kpi(n(T.input), "input tokens", "more-only",
        "Input tokens sent to the model outside the cache.")
      + kpi(n(T.thinking), "thinking", "more-only", "Output tokens spent on extended thinking.")
      + kpi(n(T.cache_read), "cache read", "more-only", "Input tokens read from the prompt cache.")
      + kpi(n(T.cache_write), "cache write", "more-only",
        "Input tokens written to the prompt cache.")
      + (U ? kpi(esc(U.plan), "plan", "more-only", "The Claude plan this account is on.") : "")
      + `<button class="more" onclick="toggleKpis()"><i>\u2192</i><span>show more</span></button>`;
    paintKpiFold();
    document.getElementById("grid").innerHTML = d.sessions.map(s => card(s, now)).join("");
    document.title = (T.waiting ? `(${T.waiting}) ` : "") + "Claudemon";
  } catch (e) {
    document.getElementById("sub").textContent = "connection to the server failed: " + e;
  }
}
applyTheme();  // the early script set the palette, this puts the choice on the button
paintBacklogTab();
setView(view);  // the markup ships with sessions open; a restored view has to take over
arm();
</script>
"""
VERSION = code_version()
PLUGIN_VERSION = plugin_version()
PAGE = PAGE.replace("__VERSION__", f"{PLUGIN_VERSION} \u00b7 {VERSION}" if PLUGIN_VERSION else VERSION)

# Before a restart replaces whatever holds the port it has to know the process is ours, and
# `ps` cannot be relied on to say so - a process spawned by Claude Code can be refused the
# process table outright ("operation not permitted"), which used to read as "somebody
# else's server" and made the restart back off. So the dashboard introduces itself on a
# route nothing else answers; see tools/restart.sh.
WHOAMI = json.dumps({"app": "claude-monitor", "pid": os.getpid(), "version": VERSION})

MANIFEST = json.dumps({
    "id": "/",
    "name": APP_NAME,
    "short_name": APP_NAME,
    "description": "Live dashboard of every Claude Code session on this machine.",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "background_color": "#191817",
    "theme_color": "#191817",
    "icons": [
        {"src": "/icon-180.png", "sizes": "180x180", "type": "image/png"},
        {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"},
        {"src": "/icon-1024.png", "sizes": "1024x1024", "type": "image/png"},
    ],
})


class Handler(BaseHTTPRequestHandler):
    def host_ok(self) -> bool:
        """The dashboard is bound to the loopback, which stops everything except DNS
        rebinding: a page on `evil.tld` stays on its own origin, but a short-TTL record
        re-points that name at 127.0.0.1, so the browser calls a fetch to it same-origin
        and hands over the reply without any CORS header of ours being consulted. The one
        thing that gives it away is the `Host` the browser still sends, and checking it has
        to cover the reads - the backlog prose, project paths, the beginnings of
        prompts and the last thing an agent said are all on the GET side."""
        return self.headers.get("Host") in _ORIGINS

    def do_GET(self):  # noqa: N802
        if not self.host_ok():
            self.send_error(403)
            return
        cache = "no-store"
        if self.path.startswith("/api/state"):
            with _lock:
                body = json.dumps(build_state()).encode()
            ctype = "application/json"
        elif self.path.startswith("/api/backlog"):
            with _lock:
                body = json.dumps(build_backlog()).encode()
            ctype = "application/json"
        elif self.path.startswith("/api/stats"):
            with _lock:
                body = json.dumps(build_stats()).encode()
            ctype = "application/json"
        elif urlsplit(self.path).path == "/api/tasks":
            days = parse_qs(urlsplit(self.path).query).get("days", [""])[0]
            body = json.dumps(build_tasks(int(days) if days in ("0", "30") else 7)).encode()
            ctype = "application/json"
        elif urlsplit(self.path).path == "/api/task":
            found = task_detail(parse_qs(urlsplit(self.path).query).get("id", [""])[0])
            if not found:
                self.send_error(404)
                return
            body, ctype = json.dumps(found).encode(), "application/json"
        elif self.path in ("/", "/index.html"):
            body, ctype = PAGE.encode(), "text/html; charset=utf-8"
        elif self.path == "/api/whoami":
            # deliberately free of locks and subprocesses: a restart probes this while the
            # server may be busy building state, and a slow answer would look like a
            # foreign process
            body, ctype = WHOAMI.encode(), "application/json"
        elif self.path == "/manifest.webmanifest":
            body, ctype = MANIFEST.encode(), "application/manifest+json"
            cache = "max-age=3600"
        elif self.path in STATIC:
            # an exact route per file, so nothing here can be talked into walking the disk
            name, ctype = STATIC[self.path]
            try:
                body = (ASSETS / name).read_bytes()
            except OSError:  # the script was copied out of the plugin without its artwork
                self.send_error(404)
                return
            cache = "max-age=86400"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def same_origin(self) -> bool:
        """`/api/focus` acts on the machine rather than reporting on it, so a page on some
        other site must not be able to reach it. `host_ok` already ran on the way in and is
        what defeats DNS rebinding; an `Origin` check alone does not. On top of it a POST
        must be JSON, which makes the request non-simple, so a cross-origin attempt needs a
        preflight and this server answers none - and `Origin`/`Sec-Fetch-Site`, when the
        browser sends them, must say same-origin."""
        if not self.host_ok():
            return False
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            return False
        site = self.headers.get("Sec-Fetch-Site")
        if site and site != "same-origin":
            return False
        origin = self.headers.get("Origin")
        return not origin or origin in {f"http://{h}" for h in _ORIGINS}

    def do_POST(self):  # noqa: N802
        route = self.path.split("?")[0]
        if route not in ("/api/focus", "/api/quit"):
            self.send_error(404)
            return
        if not self.same_origin():
            self.send_error(403)
            return
        if route == "/api/quit":
            # A restart almost always runs from a different session than the one that
            # started the server, and Claude Code confines a session to its own process
            # tree - the same user gets "Operation not permitted" from kill() on a monitor
            # another session spawned. Serving its own stop is the way out: the process
            # that has to die is the one handling the request. The route is no wider than
            # /api/focus, which already drives AppleScript on the same guards.
            res = {"ok": True, "pid": os.getpid()}
        else:
            try:
                n = int(self.headers.get("Content-Length") or 0)
                req = json.loads(self.rfile.read(n) or b"{}")
                res = focus(int(req["pid"]), str(req.get("cwd") or ""))
            except (ValueError, KeyError, TypeError) as e:
                res = {"ok": False, "error": str(e)}
        body = json.dumps(res).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        if route == "/api/quit":
            # shutdown() blocks until serve_forever() has returned, so it can never run on
            # a thread that is still inside a request
            threading.Thread(target=self.server.shutdown, daemon=True).start()

    def log_message(self, *a):  # quiet
        pass


def main() -> None:
    ap = argparse.ArgumentParser(description="Live dashboard of Claude Code sessions")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--open", action="store_true", help="open a browser window")
    args = ap.parse_args()

    url = f"http://127.0.0.1:{args.port}/"
    _ORIGINS.update({f"127.0.0.1:{args.port}", f"localhost:{args.port}"})
    if args.port == 80:  # a browser leaves the port out when it is the scheme's default,
        _ORIGINS.update({"127.0.0.1", "localhost"})  # so `Host` arrives bare
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    threading.Thread(target=refresh_usage, daemon=True).start()
    # the first pass over the archive takes seconds, and the cards need the kinds of ticket it finds
    threading.Thread(target=all_tasks, daemon=True).start()
    print(f"Claude monitor: {url}  (Ctrl-C to quit)")
    if args.open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        srv.server_close()  # hand the port back at once, a restart is waiting on it


if __name__ == "__main__":
    main()
