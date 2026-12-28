#!/usr/bin/env python3
"""Live dashboard of every Claude Code session running on this machine.

Data sources:
  - ~/.claude/sessions/<pid>.json    -> sessions, pid/cwd/kind/status (liveness: the
                                       session's unix socket accepts a connection)
  - `claude agents --json`           -> waitingFor, for this server's own session
  - ~/.claude/projects/*/<sid>.jsonl -> tokens, model, effort, git branch, activity
  - .../<sid>/subagents/agent-*      -> subagent tree (agentType, spawnDepth, tokens)
  - ~/.claude/monitor/notify/*.json  -> Notification hook: session is waiting on the user
  - every transcript under projects/  -> the statistics view: tokens per project per day
  - ~/.claude/sdlc/sdlc.sqlite3      -> the work view: runs of the `feature` plugin, see work.py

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
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import work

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
        backlog_root(s.get("cwd", ""), roots)  # for the tab count below; walks up, no reads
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
            if project_backlog(Path(r))[0]
        ),
        # the same question for the work view: did the `feature` plugin ever run here
        "runs": work.count(),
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
# The archive is ~500 MB and a cold pass over it takes about a second, which is why the
# aggregate per file is kept: a transcript only ever grows, so every later pass reads the
# tail that arrived since. What is kept per file is small - one row per calendar day.
_stats: dict[str, dict] = {}  # transcript path -> {offset, req, cwd, days, work}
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
        return c or {"offset": 0, "req": None, "cwd": "", "days": {}, "work": {}}
    if c is None or size < c["offset"]:  # new file or truncation
        c = _stats[key] = {"offset": 0, "req": None, "cwd": "", "days": {}, "work": {}}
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
    readable at all: the time between prompts, spent waiting on the user, is not in it."""
    try:
        e = json.loads(raw)
        ts = e["timestamp"]
        end = calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))
        ms = float(e["durationMs"])
    except (ValueError, KeyError, TypeError):
        return None
    day = day_of(ts)
    return (day, end - ms / 1000, end) if day else None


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
        spans += stats_scan(path)["work"].get(today, [])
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
            for day, spans in c["work"].items():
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
TICKET_RE = re.compile(r"^###\s+([A-Za-z][A-Za-z0-9]{0,7}-\d+)\b\s*(?:[:\u2013\u2014-]\s+)?(.*?)\s*$")
FIELD_RE = re.compile(r"^\*\*(.+?):\*\*\s*(.*)$")
LAST_ID_RE = re.compile(r"<!--\s*last-id:\s*([^\s>]+)\s*-->")
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
FENCE_RE = re.compile(r" {0,3}(?:(`{3,})[^`]*|(~{3,}).*)$")
RULE_RE = re.compile(r"^-{3,}$")
_backlog_cache: dict[str, tuple[float, dict]] = {}


def rows(text: str):
    """(line, is it inside a block of code) - an example of a ticket is not a ticket. A fence
    nobody closes is a plain line, or it would swallow every ticket below it."""
    lines, fence = text.splitlines(), None
    for i, line in enumerate(lines):
        if fence:
            yield line, True
            if re.match(fence, line):
                fence = None
            continue
        m = FENCE_RE.match(line)
        if m:
            mark = m.group(1) or m.group(2)
            fence = r" {0,3}" + mark[0] + "{%d,}\\s*$" % len(mark)
            if not any(re.match(fence, later) for later in lines[i + 1:]):
                fence = None
        yield line, bool(fence)


def parse_backlog(text: str, one: bool = False) -> dict:
    """`one`: a single ticket, so another heading in it is a part of its text."""
    sections: list[dict] = []
    ticket: dict | None = None
    for line, code in rows(text):
        if code:
            if ticket:
                ticket["body"].append(line)
            continue
        inside = one and ticket is not None
        if line.startswith("## ") and not inside:
            sections.append({"title": line[3:].strip(), "tickets": []})
            ticket = None
            continue
        m = None if inside else TICKET_RE.match(line)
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
    last = LAST_ID_RE.search(text)
    return {"sections": sections, "count": count,
            "lastId": last.group(1) if last else None}


# The other shape of a backlog: `backlog/BL-7.md`, a file per ticket. Two labels in it are fixed
# in every language, because a program reads them: `Priority`, and `Closed` on a finished one.
# The marker in its README tells it from a folder of the product that happens to be called so.
FOLDER_MARK_RE = re.compile(r"<!--\s*sdlc-backlog:\s*([A-Za-z][A-Za-z0-9]*)\s*-->")
FILE_TICKET_RE = re.compile(r"^#\s+([A-Za-z][A-Za-z0-9]{0,7}-\d+)\b\s*(?:[:\u2013\u2014-]\s+)?(.*?)\s*$")
RANKS = ("high", "medium", "low")
_ticket_cache: dict[str, tuple[int, dict]] = {}


def backlog_folder(root: Path) -> bool:
    try:
        return bool(FOLDER_MARK_RE.search((root / "backlog" / "README.md").read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError):
        return False


def read_ticket(path: Path) -> dict | None:
    """One file, read again only when it has changed."""
    try:
        stat = path.stat()
        hit = _ticket_cache.get(str(path))
        if not hit or hit[0] != stat.st_mtime_ns:
            head, _, rest = path.read_text(encoding="utf-8-sig", errors="replace").partition("\n")
            m = FILE_TICKET_RE.match(head)
            if not m:
                return None
            # The same parser for the same prose; only the heading is one level higher.
            data = parse_backlog(f"### {m.group(1)} - {m.group(2)}\n{rest}", one=True)
            ticket = data["sections"][0]["tickets"][0]
            # What decides stands right under the heading; further down it is an example.
            top = re.match(r"\s*(?:.*\S.*(?:\n|$))*", rest).group()
            ticket["labels"] = dict(reversed([f.groups() for x in top.splitlines() if (f := FIELD_RE.match(x.strip()))]))
            ticket["mtime"] = stat.st_mtime
            hit = _ticket_cache[str(path)] = (stat.st_mtime_ns, ticket)
        return hit[1]
    except (OSError, IndexError):
        return None


def read_folder(root: Path) -> tuple[dict, dict | None]:
    """(open, closed) in the shape `parse_backlog` gives for the two files."""
    sections: dict[str, list[dict]] = {}
    closed, last, newest = [], None, 0.0
    for path in (root / "backlog").glob("*-*.md"):
        t = read_ticket(path)
        if not t:
            continue
        newest = max(newest, t["mtime"])
        number = int(t["id"].rpartition("-")[2])
        last = max(last or (0, ""), (number, t["id"]))
        labels = t["labels"]
        if "Closed" in labels:
            closed.append((labels["Closed"][:10], number, t))
        else:
            shown = {**t, "fields": [f for f in t["fields"] if f[0] != "Priority"]}
            sections.setdefault(labels.get("Priority", "").lower(), []).append((number, shown))
    order = sorted(sections, key=lambda s: (RANKS.index(s) if s in RANKS else len(RANKS), s))
    open_ = {"sections": [{"title": f"{s} priority" if s in RANKS else s or "no priority",
                           "tickets": [t for _, t in sorted(sections[s], key=lambda x: x[0])]} for s in order],
             "count": sum(map(len, sections.values())), "lastId": last and last[1], "mtime": newest}
    done = [t for *_, t in sorted(closed, key=lambda x: x[:2], reverse=True)]
    return open_, {"sections": [{"title": "", "tickets": done}], "count": len(done), "lastId": None,
                   "mtime": newest} if done else None


def project_backlog(root: Path) -> tuple[dict | None, dict | None]:
    """(open, closed), whichever shape the project keeps."""
    if backlog_folder(root):
        return read_folder(root)
    return read_backlog(root / "BACKLOG.md"), read_backlog(root / "BACKLOG.done.md")


def read_backlog(path: Path) -> dict | None:
    """Parsed only when the file has changed - the view is repainted every tick."""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    hit = _backlog_cache.get(str(path))
    if not hit or hit[0] != mtime:
        try:
            data = parse_backlog(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            return None
        data["mtime"] = mtime
        hit = _backlog_cache[str(path)] = (mtime, data)
    return hit[1]


def backlog_root(cwd: str, cache: dict[str, str | None]) -> str | None:
    """The backlog lives in the repository root, which is not always the session's
    cwd - so walk up for it, but never out of the repository."""
    if cwd in cache:
        return cache[cwd]
    root, p = None, Path(cwd) if cwd else None
    while p and p != p.parent:
        if (p / "BACKLOG.md").is_file() or backlog_folder(p):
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
        open_, done = project_backlog(Path(root))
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
        "runs": work.count(),
        "projects": sorted(projects, key=lambda p: p["name"]),
    }


def waiting_count(sessions: list[dict]) -> int:
    """The `needs you` count without scanning a single transcript - the backlog view
    has no session cards, but the tab title still has to warn."""
    k = 0
    for s in sessions:
        sid = s.get("sessionId", "")
        path = transcript(sid)
        try:
            mtime = os.stat(path).st_mtime if path else 0
        except OSError:
            mtime = 0
        if attention(s, sid, mtime):
            k += 1
    return k


def pid_held(sid: str) -> dict | None:
    """The session, when it is one registry() cannot see: a headless run (`claude -p`) has no
    messaging socket, only a process. The confinement described there turns the signal down,
    but a refusal still says that the process exists."""
    for f in SESSIONS.glob("*.json"):
        try:
            s = json.loads(f.read_text())
            if s.get("sessionId") != sid or s.get("messagingSocketPath"):
                continue
            os.kill(int(s["pid"]), 0)
        except PermissionError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        return s
    return None


def session_lookup(sessions: list[dict]):
    """What the work view asks about the session behind a run; None when it is gone. Answers
    lazily, so the process table is read only when some run has a living session."""
    known = {s["sessionId"]: s for s in sessions}
    procs: dict | None = None

    def look(sid: str) -> dict | None:
        nonlocal procs
        s = known.get(sid) or pid_held(sid)
        if not s:
            return None
        if procs is None:
            procs = proc_table()
        path = transcript(sid)
        try:
            mtime = os.stat(path).st_mtime if path else 0
        except OSError:
            mtime = 0
        busy = working(s.get("status")) or (
            # the main agent sits idle while its agents work in the background; and a
            # headless session has no prompt to sit at, being there is its work
            not s.get("messagingSocketPath")
            or any(a["state"] not in ("done", "stopped") for a in
                   (subagents(path, sid) if path else [])))
        return {"working": busy, "attention": attention(s, sid, mtime), "pid": s.get("pid"),
                "cwd": s.get("cwd", ""), "host": (host(s.get("pid"), procs) or {}).get("app")}
    return look


def build_work() -> dict:
    sessions = registry()
    return {"now": time.time(), "waiting": waiting_count(sessions),
            **work.overview(session_lookup(sessions))}


def build_run(query: str) -> dict | None:
    try:
        run = int(parse_qs(query).get("id", [""])[0])
    except ValueError:
        return None
    return work.detail(run, session_lookup(registry()))


PAGE = r"""<!doctype html>
<meta charset="utf-8"><title>Claudemon</title>
<link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" href="/icon.svg" type="image/svg+xml">
<link rel="icon" href="/icon-32.png" sizes="32x32" type="image/png">
<link rel="apple-touch-icon" href="/icon-180.png">
<meta name="viewport" content="width=device-width,initial-scale=1">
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
/* --- the work view: the tickets of the `feature` plugin. Cards on the left, one ticket open on
   the right; on a phone the detail is a sheet from the bottom. The frame of a card says what the
   ticket needs, and only a ticket somebody is really working on moves. --- */
#work{display:grid;grid-template-columns:minmax(0,1fr);gap:18px;align-items:start}
#work.open{grid-template-columns:minmax(0,1fr) 420px}
.wk-main,#wk-side{min-width:0}
.wk-top{display:flex;align-items:center;flex-wrap:wrap;gap:8px 14px;margin-bottom:12px}
.wk-top .tabs{margin:0;flex-wrap:wrap}
.wk-top .seg{margin-left:auto}
.wk-top .tab i{width:7px;height:7px;border-radius:9px;background:var(--att)}
.wk-cards{display:grid;gap:10px;grid-template-columns:repeat(auto-fill,minmax(min(230px,100%),1fr))}
.wk-c{display:grid;grid-template-rows:auto 1fr auto auto;gap:4px;text-align:left;font:inherit;
      color:inherit;background:var(--card);border:1px solid var(--line);border-radius:10px;
      padding:10px 12px 12px;cursor:pointer;min-height:124px;min-width:0}
.wk-c:hover{border-color:var(--dim)}
.wk-c.run{border-color:var(--busy-line)}
.wk-c.ask{border-color:var(--att);background:var(--att-bg)}
.wk-c.interrupted{border-style:dashed}
.wk-c.on,.wk-c.on:hover{border-color:var(--fg)}
.wk-c .top{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--dim);min-height:18px}
.wk-c .top b{color:var(--bar);font-weight:550;margin-right:auto;font-variant-numeric:tabular-nums;
             white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.wk-c .top span{white-space:nowrap}
.wk-c .ti{align-self:start;font-weight:560;line-height:1.35;display:-webkit-box;-webkit-line-clamp:2;
          -webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}
.wk-c .say{font-size:12.5px;color:var(--dim);display:-webkit-box;-webkit-line-clamp:2;
           -webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}
.wk-c.ask .say,.wk-q{color:var(--att-ink)}
.wk-c .bar{height:3px;margin:4px 0 0}
.wk-i{flex:none;width:16px;height:16px;display:grid;place-content:center;font-style:normal;
      font-size:11px;font-weight:700;border-radius:99px;border:1.5px solid currentColor}
.wk-i.run{border-top-color:transparent;color:var(--busy);animation:spin .9s linear infinite}
.wk-i.ask{color:var(--att-ink)}
.wk-i.idle,.wk-i.interrupted,.wk-i.dropped{color:var(--dim)}
.wk-i.done{color:var(--idle)}
.wk-none{color:var(--dim);padding:6px 0 10px;max-width:60ch}
#wk-closed{margin-top:22px}
.wk-ch{display:flex;align-items:center;flex-wrap:wrap;gap:8px 14px;margin-bottom:6px}
.wk-ch h2{font-size:14px;margin:0;font-weight:620}
.wk-ch h2 span{color:var(--dim);font-weight:400}
#wk-q{font:inherit;color:inherit;background:var(--card);border:1px solid var(--line);
      border-radius:7px;padding:4px 10px;width:min(260px,100%)}
.wk-r{display:flex;gap:10px;align-items:baseline;width:100%;text-align:left;background:none;
      border:1px solid transparent;border-radius:6px;padding:4px 7px;font:inherit;font-size:13px;
      color:inherit;cursor:pointer}
.wk-r:hover{background:var(--card)}
.wk-r.on{background:var(--card);border-color:var(--bar)}
.wk-r b{color:var(--bar);font-weight:500;flex:none;font-variant-numeric:tabular-nums}
.wk-r span{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.wk-r small{color:var(--dim);flex:none}
.wk-e{display:grid;grid-template-columns:86px 62px minmax(0,1fr);gap:0 10px;width:100%;padding:4px 7px;
      font:inherit;font-size:13px;text-align:left;color:inherit;background:none;border:0;
      border-radius:6px;cursor:pointer}
.wk-e:hover{background:var(--card)}
.wk-e time{color:var(--dim);font-variant-numeric:tabular-nums}
.wk-e b{color:var(--bar);font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.wk-e p{margin:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--dim)}
.wk-e em{font-style:normal;color:var(--fg)}
.wk-e.bad em{color:var(--max)}.wk-e.q em{color:var(--att-ink)}.wk-e.ok em{color:var(--idle)}
#wk-side{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px 18px;
         position:sticky;top:18px;max-height:calc(100vh - 150px);overflow-y:auto;
         overscroll-behavior:contain}
.wk-h{display:flex;gap:10px;align-items:flex-start}
.wk-h>div{flex:1;min-width:0}
.wk-h small{color:var(--dim);font-size:12px}
.wk-h h2{font-size:17px;line-height:1.3;margin:1px 0 3px;font-weight:620;overflow-wrap:anywhere}
.wk-h code,.wk-b code{font-size:11.5px;overflow-wrap:anywhere;color:var(--dim)}
.wk-x{background:none;border:0;color:var(--dim);font-size:20px;line-height:1;cursor:pointer;
      padding:6px 8px;margin:-6px -8px 0 0;border-radius:6px}
.wk-x:hover{color:var(--fg)}
.wk-act{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}
.wk-act:empty{display:none}
.wk-ask{background:var(--att-bg);border:1px solid var(--att);border-radius:9px;padding:10px 12px;
        margin-top:12px;font-size:13px;overflow-wrap:anywhere}
.wk-ask h3{color:var(--att-ink);font-size:13px;margin:0 0 4px;font-weight:620}
.wk-ask p{margin:0;white-space:pre-line}
.wk-ask ul{margin:6px 0 0;padding-left:18px}
.wk-ask small{display:block;color:var(--dim);margin-top:7px}
.wk-sum{display:flex;gap:26px;margin:16px 0 8px}
.wk-sum b{display:block;font-size:18px;font-weight:550;font-variant-numeric:tabular-nums}
.wk-sum span{font-size:12px;color:var(--dim)}
.wk-s{border-top:1px solid var(--line)}
.wk-s summary,.wk-s .sm{display:flex;align-items:center;gap:9px;padding:8px 0;cursor:pointer;list-style:none}
.wk-s summary::-webkit-details-marker{display:none}
.wk-s summary::after{content:"\203a";color:var(--dim);transition:transform .12s;width:8px}
.wk-s[open] summary::after{transform:rotate(90deg)}
.wk-s summary:hover b{color:var(--busy)}
.wk-s .sm{cursor:default;color:var(--dim);padding-right:17px}
.wk-s b{font-weight:550;font-size:13.5px}
.wk-s .d{width:8px;height:8px;border-radius:9px;border:1px solid var(--rest);flex:none}
.wk-s .d.done{background:var(--rest)}
.wk-s .d.run{background:var(--busy);border-color:var(--busy)}
.wk-s .d.ask{background:var(--att);border-color:var(--att)}
.wk-s .d.bad{background:var(--max);border-color:var(--max)}
.wk-s .m{margin-left:auto;color:var(--dim);font-size:12px;text-align:right}
.wk-v{font-size:11px;font-weight:600;letter-spacing:.03em;color:var(--dim)}
.wk-v.ok{color:var(--idle)}.wk-v.bad{color:var(--max)}.wk-v.q{color:var(--att-ink)}
.wk-b{padding:0 0 10px 17px;font-size:13px;overflow-wrap:anywhere}
.wk-t+.wk-t{border-top:1px dashed var(--line);margin-top:10px;padding-top:8px}
.wk-t p{margin:3px 0}
.wk-t .hd{display:flex;gap:8px;flex-wrap:wrap;color:var(--dim);font-size:12px}
.wk-t .back{color:var(--max)}
.wk-f{border-left:2px solid var(--line);padding:1px 0 1px 9px;margin:8px 0}
.wk-f.bad{border-color:var(--max)}
.wk-f small{color:var(--dim)}
.wk-f p{margin:2px 0}
.wk-nt{color:var(--dim);margin:6px 0 0;padding-left:16px}
.wk-ev{margin:6px 0}
.wk-ev summary{cursor:pointer;display:block;padding:2px 0}
.wk-ev summary::after{content:none!important}
.wk-ev pre{background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:8px 10px;
           font-size:11.5px;max-height:300px;overflow:auto;white-space:pre-wrap;margin:4px 0}
#wk-veil{display:none}
@media (max-width:900px){
  #work.open{grid-template-columns:minmax(0,1fr)}
  #wk-side{position:fixed;z-index:8;left:0;right:0;bottom:0;top:auto;max-height:86dvh;
           border-radius:16px 16px 0 0;border-width:1px 0 0;padding-bottom:28px}
  #work.open #wk-veil{display:block;position:fixed;inset:0;z-index:7;background:rgba(0,0,0,.5);border:0}
  #wk-q{font-size:16px}  /* anything smaller makes iOS zoom the page in on focus */
  .wk-x{padding:12px 14px;margin:-12px -14px 0 0}
  .wk-e{grid-template-columns:86px minmax(0,1fr)}
  .wk-e p{grid-column:1/3;white-space:normal}
  .desc{display:none}
  .tabs{flex-wrap:wrap}
}
@media (prefers-reduced-motion:reduce){.wk-i.run{animation:none;border-top-color:currentColor}}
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
  <button class="tab" data-v="work" onclick="setView('work')"><svg viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="2" cy="6" r="1.2"/><path d="M3.4 6h5.2"/><circle cx="10" cy="6" r="1.2"/></svg>work</button>
  <button class="tab" data-v="backlog" onclick="setView('backlog')"><svg viewBox="0 0 12 12" fill="currentColor" aria-hidden="true"><rect y="1" width="3" height="3" rx="1"/><rect x="4.7" y="2" width="7.3" height="1.4" rx=".7"/><rect y="8" width="3" height="3" rx="1"/><rect x="4.7" y="9" width="7.3" height="1.4" rx=".7"/></svg>backlog</button>
  <button class="tab" data-v="stats" onclick="setView('stats')"><svg viewBox="0 0 12 12" fill="currentColor" aria-hidden="true"><rect y="6" width="3" height="6" rx="1"/><rect x="4.5" y="2" width="3" height="10" rx="1"/><rect x="9" y="4" width="3" height="8" rx="1"/></svg>statistics</button>
</div>
<div class="kpis" id="kpis"></div>
<div class="grid" id="grid"></div>
<div id="work" hidden>
  <div class="wk-main">
    <div id="wk-top"></div>
    <div id="wk-body"></div>
    <!-- outside of what is repainted: a search box thrown away every three seconds cannot be
         typed into -->
    <section id="wk-closed" hidden>
      <div class="wk-ch"><h2>Finished <span id="wk-n"></span></h2>
        <input id="wk-q" type="search" placeholder="Search finished tickets"
          aria-label="Search finished tickets"></div>
      <div id="wk-list"></div>
    </section>
  </div>
  <button id="wk-veil" aria-label="Close detail" hidden></button>
  <aside id="wk-side" aria-label="Ticket detail" hidden></aside>
</div>
<div id="backlog" hidden></div>
<div id="stats" hidden></div>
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
    if(pre !== null) pre.push(line);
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

function board(d){
  if(!d.projects.length) return `<div class="bl-none">No open session sits in a project
    with a backlog. <code>/feature:backlog-init</code> sets one up.</div>`;
  let p = d.projects.find(x => x.root === blProj);
  if(!p){ p = d.projects[0]; setProj(p.root); }
  const groups = p.open.sections.map(s => [s.title, s.tickets, false]);
  if(p.done && p.done.count)  // closed tickets stay reachable, just dimmed and last
    groups.push(["closed", p.done.sections.flatMap(s => s.tickets), true]);
  const all = groups.flatMap(g => g[1]);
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
  return picker + `<div class="bl"><div><div class="meta">${p.open.count} open${
      p.open.lastId ? " &middot; last id " + esc(p.open.lastId) : ""} &middot; ${esc(p.root)}</div>
      ${list}</div><div>${sel ? detail(sel, p) : ""}</div></div>`;
}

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
      + " session's turns added up - three sessions busy through one hour are three hours.")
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

// --- the work view: tickets the `feature` plugin runs, read from its state database ---
// Nothing here acts on a ticket. The page shows where a run is, what its checks found and what
// it waits for; an answer is still typed in the session, which one button brings to the front.
const WK_STEP = {requirements: "Requirements", plan: "Plan", "plan-review": "Plan review",
  approval: "Approval", code: "Code", e2e: "E2E", lint: "Lint", review: "Review", docs: "Docs",
  security: "Security", final: "Final run", consultation: "Consultation"};
const WK_STATE = {run: "Working", ask: "Needs you", idle: "Session is idle",
  interrupted: "Interrupted", done: "Done", dropped: "Dropped"};
const WK_ICON = {run: "", ask: "?", idle: "\u2013", interrupted: "!", done: "\u2713", dropped: "\u00d7"};
const WK_GOOD = ["PASS", "CLEAN", "WRITTEN"], WK_BAD = ["CHANGES", "FAIL", "HANDBACK"];
const WK_SERIOUS = ["critical", "high", "blocker", "major", "blocking", "change", "handback"];
let wk = null, wkRun = null;  // the last overview, the last detail
let wkProj = load("wk-proj", null), wkSel = load("wk-sel", null), wkLog = load("wk-log", false);
let wkFold = {};              // step name -> open or closed by hand; anything else is the default

const wkEl = id => document.getElementById(id);
const wkTime = iso => Date.parse(iso) / 1000;
const wkTok = t => t.tokens_in + t.tokens_out + t.cache_read + t.cache_write;
const wkStep = s => WK_STEP[s] || s;
const wkIcon = s => `<i class="wk-i ${s}" role="img" aria-label="${WK_STATE[s]}">${WK_ICON[s]}</i>`;
const wkVerdict = v => v ? `<span class="wk-v ${WK_GOOD.includes(v) ? "ok"
  : WK_BAD.includes(v) ? "bad" : ""}">${esc(v)}</span>` : "";

// Written only when it changed, and with the focus put back: a repaint every three seconds
// would otherwise take the keyboard, the scroll and a text selection away from the reader.
function wkPut(el, html){
  if(el._html === html) return;
  el._html = html;
  const key = el.contains(document.activeElement) && document.activeElement.dataset.k;
  el.innerHTML = html;
  if(key) el.querySelector(`[data-k="${CSS.escape(key)}"]`)?.focus({preventScroll: true});
}

function wkWhen(iso, now){
  const d = new Date(iso), p = x => String(x).padStart(2, "0");
  const t = p(d.getHours()) + ":" + p(d.getMinutes());
  return d.toDateString() === new Date(now * 1000).toDateString() ? t
    : d.toLocaleDateString(undefined, {month: "short", day: "numeric"}) + " " + t;
}

function wkCard(r){
  const say = r.question ? r.question.text
    : r.state === "interrupted" ? "Interrupted, its session is gone"
    : r.state === "idle" ? "Session is idle" : "";
  return `<button class="wk-c ${r.state}${r.id === wkSel ? " on" : ""}" data-run="${r.id}"
      data-k="c${r.id}"><span class="top"><b>${esc(r.ticket)}</b>${
      r.round > 1 ? `<span>round ${r.round}</span>` : ""}${
      r.step ? `<span>${esc(wkStep(r.step))}</span>` : ""}${wkIcon(r.state)}</span>
    <span class="ti">${esc(r.title || r.ticket)}</span>
    <span class="say">${esc(say)}</span>
    <span class="bar" role="img" aria-label="${r.done} of ${r.steps} steps have a result"
      ><i style="width:${Math.round(100 * r.done / r.steps)}%"></i></span></button>`;
}

// one line per event, newest first
function wkEvent(e, now){
  const step = e.step ? wkStep(e.step) + (e.round > 1 ? ` (round ${e.round})` : "") : "";
  const [cls, what] =
      e.kind === "return" ? ["bad", `${wkStep(e.step)} \u2192 ${wkStep(e.to)}`]
    : e.kind === "asked" ? ["q", "Asked"]
    : e.kind === "question" ? ["q", `${step} asks`]
    : e.kind === "answered" ? ["", "Answered"]
    : e.kind === "start" ? ["", "Started"]
    : !e.step ? [e.kind === "done" ? "ok" : "", WK_STATE[e.kind] || e.kind]
    : e.kind === "done" ? [WK_BAD.includes(e.verdict) ? "bad" : "", step + (e.verdict ? " " + e.verdict : "")]
    : [e.kind === "failed" ? "bad" : "", `${step} ${e.kind}`];
  const text = e.step || e.kind === "asked" || e.kind === "answered" ? e.text : "";
  return `<button class="wk-e ${cls}" data-run="${e.run}" title="${esc(text)}"
    ><time>${esc(wkWhen(e.at, now))}</time><b>${esc(e.ticket)}</b><p><em>${esc(what)}</em>${
    text ? " &nbsp;" + esc(text) : ""}</p></button>`;
}

function wkPaint(){
  const top = wkEl("wk-top"), main = wkEl("wk-body"), closed = wkEl("wk-closed");
  if(wk.problem || !wk.projects.length){
    wkPut(top, "");
    wkPut(main, `<div class="wk-none">${wk.problem ? esc(wk.problem)
      : "No ticket has been started yet. <code>/feature:start</code> begins one."}</div>`);
    closed.hidden = true;
    return;
  }
  let p = wk.projects.find(x => x.root === wkProj);
  if(!p){  // one that needs the user first, then one with anything going on
    p = wk.projects.find(x => x.runs.some(r => r.state === "ask"))
      || wk.projects.find(x => x.runs.length) || wk.projects[0];
    wkProj = p.root;
  }
  const picker = wk.projects.length > 1 ? `<div class="tabs">` + wk.projects.map(x =>
      `<button class="tab${x === p ? " on" : ""}" data-proj="${esc(x.root)}"
        data-k="p${esc(x.root)}" title="${esc(x.root)}">${esc(x.name)} &middot; ${x.runs.length}${
        x.runs.some(r => r.state === "ask") ? `<i role="img" aria-label="needs you"></i>` : ""
      }</button>`).join("") + `</div>` : `<span class="sub">${esc(p.name)}</span>`;
  wkPut(top, `<div class="wk-top">${picker}<div class="seg">${[[false, "Tickets"], [true, "Log"]]
    .map(([v, l]) => `<button class="${v === wkLog ? "on" : ""}" aria-pressed="${v === wkLog}"
      data-log="${v}" data-k="l${v}">${l}</button>`).join("")}</div></div>`);
  // whoever needs something comes first, the rest stays in the order it was started in
  const rank = r => r.state === "ask" ? 0 : r.state === "run" ? 1 : 2;
  const runs = [...p.runs].sort((a, b) => rank(a) - rank(b) || a.id - b.id);
  wkPut(main, wkLog ? p.log.map(e => wkEvent(e, wk.now)).join("")
    : runs.length ? `<div class="wk-cards">${runs.map(wkCard).join("")}</div>`
    : `<div class="wk-none">Nothing is in progress here.</div>`);
  closed.hidden = wkLog || !p.closed.length;
  wkEl("wk-n").textContent = p.closed.length;
  const q = wkEl("wk-q").value.trim().toLowerCase();
  const hits = p.closed.filter(r => !q || (r.ticket + " " + (r.title || "")).toLowerCase().includes(q));
  wkPut(wkEl("wk-list"), hits.slice(0, 50).map(r => `<button class="wk-r${
      r.id === wkSel ? " on" : ""}" data-run="${r.id}" data-k="r${r.id}"><b>${esc(r.ticket)}</b><span>${
      esc(r.title || "")}</span><small>${r.state === "dropped" ? "dropped, " : ""}${
      esc(wkWhen(r.finished, wk.now))}</small></button>`).join("")
    + (hits.length > 50 ? `<div class="wk-none">${hits.length - 50} more, search to narrow it down.</div>`
      : hits.length ? "" : `<div class="wk-none">No finished ticket matches.</div>`));
}

function wkFinding(f){
  return `<div class="wk-f${WK_SERIOUS.includes(f.severity) ? " bad" : ""}"><small>${
    esc(f.severity)} &middot; <code>${esc(f.where)}</code></small><p>${esc(f.what)}</p>${
    f.fix ? `<p><small>Fix:</small> ${esc(f.fix)}</p>` : ""}</div>`;
}

function wkEvidence(e, key){
  const sc = e.scenarios.length ? " &middot; " + esc(e.scenarios.join(", ")) : "";
  return `<details class="wk-ev" data-fold="${esc(key)}"${wkFold[key] ? " open" : ""}
    ><summary><span class="wk-v ${e.exit ? "bad" : "ok"}">${e.exit ? "exit " + e.exit : "passed"}</span>
    <code>${esc(e.command)}</code> <small class="sub">${dur(e.seconds)}${sc}</small></summary
    ><pre tabindex="0">${esc(e.output) || "no output"}</pre></details>`;
}

function wkTry(a, step, now){
  const took = a.state === "running" ? "for " + ago(wkTime(a.started), now)
    // an interrupted attempt is closed when somebody finds it, which may be days later
    : a.finished && a.state !== "interrupted" && a.state !== "skipped"
      ? dur(wkTime(a.finished) - wkTime(a.started)) : "";
  const tok = a.reports.map(r => r.tokens).concat(a.tokens).filter(Boolean);
  const bits = [`Round ${a.round}`, a.state === "done" ? "" : a.state, took,
    tok.length ? n(tok.reduce((s, t) => s + wkTok(t), 0)) + " tokens" : ""].filter(Boolean);
  const reports = a.reports.map(r => {
    const x = r.result, many = a.reports.length > 1;
    return (many ? `<p><b>${esc(r.type)}</b> ${wkVerdict(x.verdict)}</p>` : "")
      + (x.summary && (many || x.summary !== a.summary) ? `<p>${esc(x.summary)}</p>` : "")
      + (r.problem ? `<p class="back">Report refused: ${esc(r.problem)}</p>` : "")
      + (x.question ? `<p class="wk-q">${esc(x.question)}</p>` : "")
      + (x.findings || []).map(wkFinding).join("")
      + (x.files && x.files.length ? `<p><small>Changed:</small> ${
          x.files.map(f => `<code>${esc(f)}</code>`).join(", ")}</p>` : "")
      + (x.notes && x.notes.length ? `<ul class="wk-nt">${
          x.notes.map(t => `<li>${esc(t)}</li>`).join("")}</ul>` : "");
  }).join("");
  return `<div class="wk-t"><div class="hd"><span>${esc(bits.join(" \u00b7 "))}</span>${
      wkVerdict(a.verdict)}</div>${a.summary ? `<p>${esc(a.summary)}</p>` : ""}${
      a.returnTo ? `<p class="back">Sent back to ${esc(wkStep(a.returnTo))}: ${esc(a.returnReason)}</p>` : ""}${
      reports}${a.evidence.map((e, i) => wkEvidence(e, `${step}/${a.round}/${i}`)).join("")}</div>`;
}

function wkStepRow(s, r){
  const last = s.attempts[s.attempts.length - 1], cur = r.step === s.step;
  if(!last) return `<div class="wk-s no"><div class="sm"><i class="d${
    cur && (r.state === "run" || r.state === "ask") ? " " + r.state : ""}"></i><b>${
    esc(wkStep(s.step))}</b>${cur ? `<span class="m">next</span>` : ""}</div></div>`;
  const bad = last.state === "failed" || WK_BAD.includes(last.verdict);
  const dot = last.state === "running" ? (r.state === "ask" ? "ask" : r.state === "run" ? "run" : "")
    : last.state === "question" ? "ask" : bad ? "bad" : last.state === "done" ? "done" : "";
  const found = last.reports.reduce((k, x) => k + (x.result.findings || []).length, 0);
  // what the row says without being opened: how it ended, or why it does not count
  const info = [s.outdated ? "before the last change" : "",
    last.state !== "done" && last.state !== "running" ? last.state : "",
    found ? found + (found > 1 ? " findings" : " finding") : "",
    s.attempts.length > 1 ? s.attempts.length + " rounds" : ""].filter(Boolean);
  const open = s.step in wkFold ? wkFold[s.step] : cur;
  return `<details class="wk-s" data-fold="${esc(s.step)}"${open ? " open" : ""}
    ><summary data-k="s${esc(s.step)}"><i class="d ${dot}"></i><b>${esc(wkStep(s.step))}</b>${
    wkVerdict(last.verdict)}<span class="m">${esc(info.join(", "))}</span></summary><div class="wk-b">${
    [...s.attempts].reverse().map(a => wkTry(a, s.step, r.now)).join("")}</div></details>`;
}

function wkDetail(r){
  if(r.problem) return `<div class="wk-none">${esc(r.problem)}</div>`;
  const all = r.list.flatMap(s => s.attempts), sess = r.session;
  const tok = all.flatMap(a => a.reports.map(x => x.tokens).concat(a.tokens)).filter(Boolean);
  // time inside steps that ended on their own; a gap between them belongs to nobody
  const spent = all.filter(a => a.finished && !["interrupted", "skipped"].includes(a.state))
    .reduce((s, a) => s + wkTime(a.finished) - wkTime(a.started), 0);
  const cmd = "/feature:start " + r.ticket;
  const act = [];
  if(sess && sess.host) act.push(`<button class="go" data-focus="${esc(String(sess.pid))}"
    data-cwd="${esc(sess.cwd)}" data-k="focus">${label("wk:focus", "\u2197 " + esc(sess.host))}</button>`);
  if(r.state === "interrupted") act.push(`<button class="go" data-copy="${esc(cmd)}" data-k="copy"
    >${label("wk:copy", "copy " + esc(cmd))}</button>`);
  const q = r.question;
  return `<div class="wk-h"><div><small>${esc(r.ticket)} &middot; <span class="${
      r.state === "ask" ? "wk-q" : ""}">${WK_STATE[r.state]}${
      r.step ? " &middot; " + esc(wkStep(r.step)) : ""}</span></small>
      <h2>${esc(r.title || r.ticket)}</h2>${r.branch ? `<code>${esc(r.branch)}</code>` : ""}</div>
      <button class="wk-x" data-shut data-k="shut" aria-label="Close detail">&times;</button></div>
    <div class="wk-act">${act.join("")}</div>`
    + (q ? `<section class="wk-ask" aria-label="Open question"><h3>${
        r.state === "ask" ? "Waiting for your answer" : "Asked before the session ended"}${
        q.asked ? ", " + ago(wkTime(q.asked), r.now) : ""}</h3><p>${esc(q.text)}</p>${
        q.options.length ? `<ul>${q.options.map(o => `<li>${esc(o)}</li>`).join("")}</ul>` : ""}<small>${
        r.state === "ask" ? "Answer it in the session."
          : `Continue the ticket in <code>${esc(r.worktree)}</code>.`}</small></section>`
      : r.state === "interrupted" ? `<section class="wk-ask"><h3>Interrupted</h3><p>Nothing saved is lost.`
        + ` Run the command above in <code>${esc(r.worktree)}</code> to continue.</p></section>` : "")
    + `<div class="wk-sum"><div><b>${spent ? dur(spent) : "\u2013"}</b><span>in finished steps</span></div><div><b>${
        tok.length ? n(tok.reduce((s, t) => s + wkTok(t), 0)) : "\u2013"}</b><span>${
        tok.length ? "tokens measured" : "tokens not measured"}</span></div></div>`
    + r.list.map(s => wkStepRow(s, r)).join("")
    + (r.evidence.length ? `<div class="wk-s"><div class="wk-b" style="padding-top:8px"><b>Runs outside a step</b>${
        r.evidence.map((e, i) => wkEvidence(e, "out/" + i)).join("")}</div></div>` : "")
    + (r.decisions.length ? `<div class="wk-s"><div class="wk-b" style="padding-top:8px"><b>Decisions</b>${
        r.decisions.map(d => `<div class="wk-f"><small>${esc(wkWhen(d.answered, r.now))}, ${
          esc(d.by || "")}</small><p>${esc(d.text)}</p><p>\u2192 ${esc(d.answer)}</p></div>`).join("")
      }</div></div>` : "");
}

function wkSide(){
  const side = wkEl("wk-side"), open = wkSel !== null && !!wkRun && wkRun.id === wkSel;
  side.hidden = wkEl("wk-veil").hidden = !open;
  wkEl("work").classList.toggle("open", open);
  if(open) wkPut(side, wkDetail(wkRun));
}

function wkOpen(id){
  if(id !== wkSel){ wkFold = {}; wkEl("wk-side").scrollTop = 0; }
  wkSel = id;
  save("wk-sel", id);
  if(id === null){ wkRun = null; wkSide(); wkPaint(); return; }
  tick();
}

async function tickWork(){
  const d = await (await fetch("/api/work")).json();
  let run = null, id = wkSel;
  if(id !== null){
    const r = await fetch("/api/work/run?id=" + encodeURIComponent(id));
    // the stored ticket may be gone with its database; anything but 404 is a real failure
    if(r.ok) run = {...await r.json(), id, now: d.now};
    else if(r.status !== 404) throw new Error("HTTP " + r.status);
  }
  setWorkTab(d.projects.length > 0 || !!d.problem);
  if(view !== "work") return;
  wk = d;
  if(id === wkSel){  // unless another ticket was opened while this one was on its way
    wkRun = run;
    if(!run) wkSel = null;
  }
  stamp();
  wkPaint();
  wkSide();
  document.title = (d.waiting ? `(${d.waiting}) ` : "") + "Claudemon";
}

wkEl("wk-q").addEventListener("input", () => { if(wk) wkPaint(); });
wkEl("wk-veil").addEventListener("click", () => wkOpen(null));
addEventListener("keydown", e => {
  if(e.key === "Escape" && view === "work" && wkSel !== null){
    const back = wkSel;
    wkOpen(null);
    document.querySelector(`#work [data-run="${back}"]`)?.focus();
  }
});
// The click and not `toggle`: that one fires for a repaint too, and a step opened only because
// it is the current one would then stay open after the run has moved on.
wkEl("wk-side").addEventListener("click", e => {
  const box = e.target.closest("summary")?.parentElement;
  if(box) wkFold[box.dataset.fold] = !box.open;
});
wkEl("work").addEventListener("click", async ev => {
  const b = ev.target.closest("button");
  if(!b) return;
  const d = b.dataset;
  if("run" in d) wkOpen(Number(d.run) === wkSel && !wkLog ? null : Number(d.run));
  else if("shut" in d) wkOpen(null);
  else if("log" in d){ wkLog = d.log === "true"; save("wk-log", wkLog); wkPaint(); }
  else if("proj" in d){
    wkProj = d.proj;
    save("wk-proj", wkProj);
    wkOpen(null);
  } else if("copy" in d){
    try { await navigator.clipboard.writeText(d.copy); flash("wk:copy", "\u2713 copied", 2500); }
    catch (e) { flash("wk:copy", "\u2717 " + String(e.message || e).slice(0, 30), 4000); }
  } else if("focus" in d){
    try {
      const r = await (await fetch("/api/focus", {method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({pid: Number(d.focus), cwd: d.cwd})})).json();
      if(!r.ok) throw new Error(r.error || "failed");
      flash("wk:focus", "\u2713", 2500);
    } catch (e) { flash("wk:focus", "\u2717 " + String(e.message || e).slice(0, 30), 5000); }
  }
});


// which view is painted; only one of them shows at a time - with eight sessions the
// board would be a scroll away, which is not a board
const VIEWS = ["sessions", "work", "backlog", "stats"];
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

// the same for the work view, which is there once the `feature` plugin has recorded a run
let hasWork = load("has-work", true);
if(view === "work" && !hasWork) view = "sessions";
function paintWorkTab(){
  document.querySelector('.tab[data-v="work"]').hidden = !hasWork;
}
function setWorkTab(on){
  if(on === hasWork) return;
  hasWork = on;
  save("has-work", on);
  paintWorkTab();
  if(!on && view === "work") setView("sessions");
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
  document.getElementById("work").hidden = v !== "work";
  document.getElementById("backlog").hidden = v !== "backlog";
  document.getElementById("stats").hidden = v !== "stats";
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
  setWorkTab(d.runs > 0);
  stamp();
  document.getElementById("backlog").innerHTML = board(d);
  document.title = (d.waiting ? `(${d.waiting}) ` : "") + "Claudemon";
}

async function tick(){
  try {
    if(view === "work"){ await tickWork(); return; }
    if(view === "backlog"){ await tickBacklog(); return; }
    if(view === "stats"){ await tickStats(); return; }
    const d = await (await fetch("/api/state")).json();
    const T = d.totals, now = d.now;
    setBacklogTab(T.backlogs > 0);
    setWorkTab(T.runs > 0);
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
        + " waiting on you is not in it.")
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
paintWorkTab();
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
        to cover the reads - the backlog prose, project paths and the last thing an agent
        said are all on the GET side."""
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
        elif self.path.startswith("/api/work/run?"):
            with _lock:
                run = build_run(self.path.partition("?")[2])
            if run is None:
                self.send_error(404)
                return
            body, ctype = json.dumps(run).encode(), "application/json"
        elif self.path == "/api/work":
            with _lock:
                body = json.dumps(build_work()).encode()
            ctype = "application/json"
        elif self.path.startswith("/api/stats"):
            with _lock:
                body = json.dumps(build_stats()).encode()
            ctype = "application/json"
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
