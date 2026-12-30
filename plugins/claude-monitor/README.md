# claude-monitor

A live dashboard of every Claude Code session running on the machine. Zero-dependency Python
(stdlib), serving a standalone HTML page that auto-refreshes every 3 s — click the interval in
the footer to cycle it: 3 s → 10 s → 1 min → stop (a real stop, no timer at all).

```
# usually nothing — the dashboard starts itself at session start (SessionStart hook)
/claude-monitor:start          # → http://127.0.0.1:8787/
python3 tools/claude_monitor.py --port 8787 --open
tools/restart.sh [port]        # replace the running instance with a fresh one
tools/restart.sh --status      # who holds the port: ours | foreign | down
```

## Who is waiting on you

A session blocked on your input goes **to the top, ahead of the other cards**, gets an orange
frame with a pulse, a `needs you` pill and a line with the reason and how long it has been
waiting. The count of such sessions is in the KPIs and in the page `<title>`
(`(2) Claudemon`) — so you see it even on an inactive browser tab.

The reason comes from two sources:

| Source | What it knows | When |
|---|---|---|
| the session's `status` in the registry, and `waitingFor` from `claude agents --json` | that the session is waiting | always, even without the plugin |
| `Notification` hook | **why** — a tool permission (and which tool), an MCP dialog, 60 s idle | after restarting the session with the plugin |

The hook writes `~/.claude/monitor/notify/<sessionId>.json`; the dashboard treats it as valid
until the transcript moves past it — a user's answer means a write to the transcript, and that
is what ages the record out.

## Claudemon in the Dock

Safari turns the dashboard into a standalone app: open it and pick **File → Add to Dock**. The
app is called **Claudemon** and gets its own icon — a Claude burst with a pulse trace rising
into the gap between its lower rays, on the dashboard's own dark warm ground.

The name comes from the web app manifest, not from the `<title>`: the title carries the count
of sessions waiting on you (`(2) Claudemon`), which is exactly what you do not want engraved
under a Dock icon.

| Route | What it is for |
|---|---|
| `/manifest.webmanifest` | the app's name, its icons, `display: standalone`, the window's background |
| `/icon-180.png` | `apple-touch-icon` — what Safari falls back on without a manifest |
| `/icon-512.png`, `/icon-1024.png` | the Dock and Launchpad sizes |
| `/icon.svg`, `/icon-32.png` | the browser tab |

`127.0.0.1` counts as a **secure context**, so a manifest over plain HTTP is honoured here the
way it would be over HTTPS anywhere else — no certificate needed.

### Regenerating the artwork

`tools/make_icon.py` owns the geometry; `assets/icon.svg` and the PNGs are its output and are
committed, so nothing has to be built to run the dashboard. There is no SVG rasterizer to
depend on, which is why it takes two steps:

```
tools/make_icon.py svg                 # geometry -> assets/icon.svg
# render assets/icon.svg to a 1024x1024 PNG (any browser: open it at 1024 CSS px and shoot)
tools/make_icon.py png shot.png        # -> assets/icon-{1024,512,180,32}.png
```

The second step does what the SVG cannot do for itself: it cuts the square render to the Apple
squircle, lays the top rim light along that same curve, and box-filters the master down. The
corners come out **transparent**, so the icon looks right whether or not the system masks it
again on top.

## Jumping to the session

Every card carries a button with the name of the app the session is running in
(`↗ Cursor`, `↗ Terminal`, …) — it brings that window to the front. The page itself cannot
raise a native window, so the click goes to `POST /api/focus` and the server does the work.

The app is found by walking the parent chain of the session's pid until an `.app` turns up:

```
68114 claude → 67568 zsh → 65236 Cursor Helper: terminal pty-host → 64749 Cursor.app
```

How precisely it lands depends on the app:

| App | What it focuses | How |
|---|---|---|
| Terminal, iTerm2 | **the exact tab** | AppleScript — both publish the `tty` of every tab, and the session's tty comes from `ps` |
| Cursor, VS Code, Windsurf, Zed, … | **the window of that folder** | `open -a <app> <cwd>` — an editor keeps one window per open folder |
| anything else | the app, whichever window was last on top | `tell application … to activate` |

No Accessibility grant is needed anywhere (which is why `open -a` beats System Events for the
editors). Under `tmux` or over ssh no app owns the session any more — there the button is not
rendered at all.

## Autostart

The `SessionStart` hook **restarts** the dashboard on every session start — so a new session
always runs the current code — and pushes its URL into the session context, so you can just ask
the session where it is running. The new instance is **detached** and survives the end of the
session. The whole hook takes ~0.3 s.

| Variable | Effect |
|---|---|
| `CLAUDE_MONITOR_PORT=8788` | a different port (hook and server alike) |
| `CLAUDE_MONITOR_AUTOSTART=0` | the hook exits quietly and starts nothing |
| `CLAUDE_MONITOR_USAGE_REFRESH=60` | run `/usage` once the plan cache is this many seconds old (default `300`, `0` off) |

The server is a **singleton per machine**, not per session — so a session start replaces the
instance the *other* sessions are watching. That costs them nothing visible: it is back in well
under a second and the browser polls every 3 s. What is lost are the in-memory transcript
offsets, so the first refresh after a restart re-reads every transcript from the beginning
(the totals come out the same, it is just not the cheap incremental read).

Restarting is safe under concurrency: the stop always precedes the start, so when several
sessions start at once exactly one server survives, and each hook verifies the **port** rather
than its own pid.

### Stopping an instance another session started

The restart is what puts a new session's code in front of everybody watching, and it used to
matter a great deal more: while the session list still came from `claude agents --json`, an
instance left behind by a session that had ended went on answering for *that* session — one was
found reporting a session dead since the night before and missing the one typing at it. Reading
the registry instead (below) took that failure away; the restart now buys current code, not
correctness. Getting the old process to go is the hard part either way, and a signal does not
do it.

Claude Code confines a session to its **own process tree**. A monitor started by session A
cannot be killed by session B — `kill` answers `Operation not permitted` though both run as the
same user — and `ps` is refused outright, so nothing inside a hook can even look up what a pid
belongs to.

Neither end of the restart therefore touches the process table:

| Step | How |
|---|---|
| whose server is on the port | `GET /api/whoami` → `{"app": "claude-monitor", …}`; builds older than that route are recognized by the shape of `/api/state` |
| stopping it | `POST /api/quit` — the process handling the request is the one that has to go, so no signal ever crosses a tree boundary |
| the fallback | `kill` by `lsof -ti:<port> -sTCP:LISTEN`, for builds without `/api/quit` and for a server this session did start itself |
| confirming the new one | `GET /api/whoami` again — merely *listening* would be satisfied by anything that grabbed the port in the meantime |

`tools/restart.sh --status [port]` prints that verdict on its own: `ours`, `foreign` or `down`.
A port held by something that is **not** the dashboard is never killed — the restart exits `3`
and says whose it is.

### The hook does not report an untruth

A failed restart does not mean the dashboard is down, and saying so is exactly what this used to
get wrong: `ps` being unavailable read as "somebody else's process", the restart backed off, and
every new session opened with `Claude monitor is not running` while the dashboard had been
serving the whole time. The hook now asks the port who is on it **before** it reports, and has
three answers:

| Situation | What the session is told |
|---|---|
| a fresh instance answers | `Claude monitor: http://localhost:8787/` |
| the restart failed, ours still answers | `… is running at …, but could not be restarted (<reason>), so it may be serving older code and a stale session list` |
| nothing of ours on the port | `… is not running on port 8787 (<reason>) — run /claude-monitor:start` |

You stop it by hand with `tools/restart.sh --status` first and then either
`curl -X POST -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:8787/api/quit`, or
`kill $(lsof -ti:8787)` **from your own terminal** — which, unlike a session, is not confined to
somebody else's tree. It will not stop on its own; the next session start brings it back.

## Seeing every session, not just this one

The dashboard listed exactly one session — the one whose `SessionStart` hook had started it —
while half a dozen others were running. It is the same confinement that breaks the restart:
Claude Code holds a session inside its **own process tree**, and the liveness check behind
`claude agents --json` is a check on a process. From inside a session, `kill(pid, 0)` against
every *other* session answers `EPERM` whether that session is alive or not, so the listing
prunes them all and hands back the caller's own and nothing else.

Two things do reach across that boundary, and the session list is built out of them instead:

| What | Where |
|---|---|
| the sessions | `~/.claude/sessions/<pid>.json` — pid, `sessionId`, `cwd`, `kind`, `name`, `status` |
| whether one is still alive | a connection to its `messagingSocketPath` — a live session listens, a session that died leaves a socket file behind and it refuses |

Neither asks anything about a process, which is the whole point. `claude agents --json` is still
called, for the one field the registry files do not carry — `waitingFor` — and it is an overlay
on the list, not the list.

The status vocabulary is open-ended: `busy`, `idle`, `waiting` and `shell` have all turned up. A
session therefore counts as **working unless it is plainly not**, so a status nobody has seen
yet still lands on the right side of the sort and of the KPI count.

The cards go **needs you → working → idle**, and within each group the most recently active
session comes first. *Active* is the last prompt, tool result or reply in the transcript — not
the file's mtime. Claude Code writes into transcripts on its own: an `away_summary` minutes after
a turn, a `bridge_status` on a reconnect, and untimestamped titles and modes rewritten into many
idle transcripts at once. By mtime, half a dozen sessions untouched for days all read `active 36
min ago` and fell into whatever order the rewrite left them in.

## What it shows

- **one KPI row** — it opens with plan utilization (5 h session, weekly, weekly model) as
  percent tiles with a thin bar, the active limit framed and labelled by **when its window
  resets** — a clock time for the 5 h block (`14:20 (5 h)`), a date for the weekly ones
  (`27/09 (week)`, `27/09 (Fable)`). After them **how long
  the agents worked today** (`worked today`, see [worked time](#worked-time)). Those four
  tiles are the whole row at rest — the counts and
  every token number sit behind **show more**. Hovering a tile says what it means in the
  top-right corner, as plain text — not a `title` tooltip, which Safari's Dock app never shows,
  and not a box over the tiles, which would cover the numbers being asked about
- **which session this is** — the card is headed by the **session's own name** (`hx-anon`,
  `claude-sdlc-kit-c3`), because that is what tells two sessions in one repository apart. Under
  it the checkout, a line each: the repository, the branch, and — only for a linked worktree —
  `wt:<worktree>`. The repository is the one the worktree belongs to, not the directory name,
  and it is a **link to `origin`** where that remote is on GitHub or Bitbucket
- **the ticket** — above the repository, the ticket the session is on and its last step
  (`BL-7 ▸ plan`), with the `flow-status` topic in the tooltip. Only a step that is
  documented is shown, never a guessed one, and a session without a ticket has no such line.
  Where both come from is in [the tasks view](#the-tasks-view)
- **status** — needs you / busy / idle, and the model the session runs on
- **`PR #836`** — a badge beside the status pill when the branch has a pull request open,
  linking straight to it. GitHub only, through `gh`; without `gh`, or logged out, no badge
  appears and nothing else changes
- **tokens** — how full the context window is, as a bar and as `used / limit`
- **in / out** — every token the session has sent and written so far, its subagents included;
  the input side counts cache reads and writes too, so it is the bigger number by far
- **the ⓘ on the card** — everything the headline leaves out, folded away until you tap it:
  kind (interactive/background), pid, turns, how long ago the session was last active (see
  above — the last prompt, tool result or reply), and
  the token breakdown (output, input, cache read/write, thinking). It is per card, and the
  card keeps it open across the repaint every refresh does
- **folded away** — worked today netto, subagents, turns, input tokens, thinking, cache read/write, plan tier.
  Always visible instead: sessions, busy, need you, context total, output tokens and **cache
  hit** (the share of the input side served from the cache — what keeps a long session cheap)
- **theme** — dark, light or by the system, cycled with the button at the right end of the footer
  next to the version (◑ system · ☀ light · ☾ dark). The choice is stored, so it survives a
  reload; while it is on **system**, a system that flips repaints the page under you. Both
  palettes are one set of CSS variables, so a color is defined once per theme and nowhere else
- **version** — in the footer pinned to the bottom of the window: the plugin's version from
  `plugin.json`, then `vYYYYMMDD-commit`; the date is the **commit's**, so the same code always
  reports the same version (outside a git checkout only the file date)
- **subagent tree** — agentType, description, how long ago it was active, a pie of its
  context fill at the end of the row (amber from 80 %) - the tokens and the model in the
  row's tooltip - and
  its state: a spinner while it thinks or runs a tool (the tooltip names the tool), ✓ once it
  has finished, ○ when it has not finished and written nothing for 15 min (interrupted, or
  its session is gone)

## The tasks view

The second view, behind the `tasks` tab: the work rather than the sessions. One session can go
through several tickets and one ticket can take several sessions, so the transcripts are cut
where the work changes and put back together by what it was. The list is on the left, the active
tasks first; the one you click opens on the right: project, branch, step, price, tokens, models,
time, and under them a timeline, the tokens over time and a log of the prompts, steps and
launches.

**What counts as a task.** A ticket comes from the argument of `/feature:start` (an ID or a Jira
address, typed by you or passed by the agent), or from a branch with an ID in its name. A
`flow-status` topic that opens with an ID counts too, once a start or a branch has used the same
prefix. An ID merely mentioned in a prompt never does, or `UTF-8` would be a ticket. Work without
a ticket goes by its `flow-status` topic, and without one it is that stretch of the session, titled
by its first prompt. The same ticket in two repositories is two tasks; a worktree belongs to its
repository, even a deleted one where its path still tells which that was. A ticket in the
project's own backlog takes its title from there. Jira is never contacted, only the ID is used.

**State** is `running` or `needs you` while a live session works on the task or waits for you over
it, `done` once its last step is `hotovo` or its backlog ticket is closed, and `idle` otherwise.

**Steps** are those of `/feature:start`, as `flow-status` reported them or as the launched agents,
skills and workflows give them away. In a session where `flow-status` has not reported, file edits
and `git commit` stand in for the steps that launch nothing. Such a step is a guess: it carries a
`~` in the timeline.

**The timeline** is a table: a row for each stretch of a session with its totals, under it a row per
step with when it started, how many agents it launched, its time and its tokens. A click on a step
shows its agents, a click on an agent the last thing it answered (the first 8,000 characters), a
click on a session folds it away. Time and tokens are drawn in the cell as a bar;
a full one is the biggest step of the task, on a session row the whole task. An agent's tokens
belong to the step it started in, even if it ran on into the next. What came before the first
step has a row of its own, what came after the task was reported done counts to `hotovo`.

**Time** is the turns of the sessions and the runs of their agents, each minute once: agents side by
side, or two sessions on the same task, do not add up, and the shared minutes go to the row that
started first. Two things inside a turn are not work and are left out: waiting for your answer to
a question (`◔` marks the step, the tooltip says how long) and a silence of over 30 minutes, with
nothing from you or the agent in the transcript, such as a laptop put to sleep. A shorter one
counts, an agent resumed after 20 minutes included. A `–` means there was nothing to count: the turn is still
running, it was interrupted, or its minutes are on another row. The steps add up to the task's time and
tokens. An agent's own row shows its whole run, so those times can add up to more than the step's:
agents overlap, and one that runs on into the next step has its later minutes counted there.

**Tokens** are input, output, cache read and cache write added up, the agents' and their workflows'
included. **The price** is not computed from them: it is the figure Claude Code itself writes into
the transcript, and on a subscription that is a conversion, not money you paid. What it cannot
vouch for it says:

| Price | What it means |
|---|---|
| `$1.20` | recorded for the whole task |
| `~$1.20` | an estimate — a session with several tasks has one price, divided between them by tokens, or a forked session repeats requests of another |
| `$1.20 +` | incomplete — a session without a price, work after the last recorded one, or a model Claude Code had no price for |
| `no price yet` | nothing recorded so far |

The **range** (7 days, the default / 30 days / all) picks the tasks by when they were last worked on; the numbers
of each are always for the whole of it, as far as the transcripts go. Claude Code deletes old
ones, so the page says how far back they reach.

The first pass over the archive takes a few seconds and starts with the server, in the
background; after that only what was added is read. The view is re-read once a minute, whenever you
open the tab, and by its **refresh** button.

The browser keeps the last list (`localStorage`), so a reload shows it at once, marked `as of 30/12,
22:39 · reading transcripts…`, until the fresh one arrives. The detail of a task is not kept: the
answers of its agents can quote anything, and would stay in the browser after the transcripts are gone.

## The backlog board

The third view, behind the `backlog` tab: the project's backlog as a list to
scan on the left — id and title, grouped by priority, with the closed tickets dimmed at the end —
and the ticket you click open
on the right, in full. A ticket is several paragraphs of prose, so cards side by side turn into
a wall of text; one open at a time is what makes a list of fifteen readable. Tickets are still
added and closed by the `feature` plugin's commands — what the board adds is the command that
takes one up, without retyping its id into the right window.

More than one project with a backlog → a row of buttons above the list picks one, `name · open
count` each. Which project and which ticket are open live in the page, not in the DOM, so the
3 s repaint does not throw the selection away.

The **search box** above the list narrows it as you type: a ticket stays when every word of
the query occurs somewhere in it — id, title, fields or prose, closed tickets included. Case
and diacritics do not matter, so `zaloha` finds `záloha`. A query that is exactly an id
opens that ticket, even where `BL-24` also finds `BL-240` higher up. Esc clears it. The query lives in
the page only, so it survives the repaint but not a reload.

The board shows the projects that an **open session is sitting in** — the monitor does not go
looking around the disk. The file is searched for upwards from the session's `cwd` and never
outside the repository, because the backlog lives in the repository root and a session often
sits deeper.

Where no open project has one, **the tab is not shown at all** — a board with nothing on it is
not worth a tab. `/api/state` counts the projects with a backlog on every poll, so the tab
appears the moment one does and goes away when the last one closes, taking the view with it if
that is where you were standing. The last answer is remembered, otherwise the tab would flicker
in or out on every load while the first poll is in flight.

It reads both formats the `feature` plugin's `backlog` skill describes, and gives the page the
same shape from either:

- **`backlog/`, one file per ticket** — the project has it when `backlog/README.md` carries a
  `<!-- last-id: BL-N -->` marker (a README without one is somebody else's folder). The fields
  between the `---` lines at the top of each file decide everything: `priority` the group
  (`high`, `medium`, `low`, then whatever is left), `status: closed` the dimmed tail, newest
  `closed:` first; the other filled-in fields show above the text. A file whose fields do not
  read is still listed, under its file name with the reason, rather than silently dropped. Each
  file is parsed only when it changes; the folder is listed on every repaint, so a deleted
  ticket is gone at once. A `BACKLOG.md` still sitting beside the folder is a leftover of the
  conversion — the board says so above the list instead of mixing it in.
- **`BACKLOG.md` + `BACKLOG.done.md`** — nothing in the parser is hardcoded to English: `##` is
  a priority, `###` a ticket, and a `**Foo:** bar` line is a field whatever `Foo` says — the
  backlog is written in the language of the repo, and headings and fields come out of the file
  as they are.

A project with an empty backlog — right after `/feature:backlog-init` — is on the board too.

### Taking a ticket up

The open ticket carries a `copy` button in its top right corner, and a second one when there is
a window to raise:

| Button | What it does |
|---|---|
| `copy` | puts `/feature:start BL-7` on the clipboard — you paste it into a terminal yourself, nothing leaves the page |
| `↗ <app>` | raises the window of a session already sitting in that project — the same `POST /api/focus` the session cards use, and like them it is not rendered under `tmux` or over ssh |

The dashboard stays a **reader**. It never types into a running session and it never starts
one — launching a feature belongs in a terminal you are looking at, not in an HTTP request.
The clipboard is where the board stops and you take over.

A ticket somebody is already on **spins** in the list. The monitor works that out without any
agreement about field names: it compares the branch the project's worktree is on against the
values of the ticket's fields, and a ticket is live when one of them *is* that branch — not
merely mentions it, or a ticket warning you to keep `main` green would claim to be in progress.

The closed tickets are left out of that search: one cannot be in progress, and it keeps its
branch when it closes — the `branch:` field, or the `Branch` line it takes to `BACKLOG.done.md` —
so checking out a merged branch nobody deleted would light the finished ticket up again.

The buttons report back **in place** — `✓ copied`, `✓`, or the error — which is more than the
session cards do, as those only ever show a failure. The board is repainted wholesale every
3 s, so the message lives in a page variable next to the selection, not in the DOM where the
next tick would eat it.

## The statistics view

The fourth view, behind the `statistics` tab: the archive rather than the moment. Every
transcript ever written under `~/.claude/projects` is read for `message.usage` and bucketed by
project and by calendar day, which answers the two questions the session cards cannot — how
many tokens a project has cost in total, and how that went over time.

A **project** is the repository, not the directory: a linked worktree and a subdirectory of the
same checkout fold into one row, because otherwise `claude-kit` and `claude-kit/plugins/claude-monitor`
would be two projects and neither number would mean anything. The nested transcripts count too —
a subagent's and a workflow's tokens were spent on the project like any other.

The **range** (30 days / 90 days / all) and the **count** (every token the model was sent and
wrote, or the output alone) are the only two filters, and they move every number on the page at
once — the tiles, the chart and the table are one table of numbers seen from three sides. Cache
reads are most of the traffic, which is why `all tokens` and `output only` are separate: they
differ by two orders of magnitude and no single number tells both stories.

Clicking a row in the table **singles that project out**: the column chart keeps its full height
— the bar is still the whole day — and the project's share is painted in the accent colour with
the rest of it in gray. What it went up against is the point; a chart of one project alone would
lose it. Columns become weeks once the range passes about a quarter, because a column per day
past that is a picket fence.

The axis starts at the first day anything was recorded and never earlier, and the gaps inside
are left as gaps: a day with no work is not a day to leave out. Hovering a column gives the
exact numbers, which is what keeps the axis labels rounded to `331M`.

The archive can run to gigabytes; a cold read then takes several seconds and is done once — the
aggregate per transcript is kept and every later pass reads only the tail that arrived since,
the same way the session cards read a live transcript.

A month of transcripts does not change in a way anybody watches by the second, so the view is
**read once an hour** and sits still in between — no fetch and no repaint on the 3 s tick, which
is also what keeps the hover from being pulled out from under the cursor. The sub line says how
old what you are looking at is (`archive read 14:31:09 · re-read hourly`) and carries a
**re-read now** button for the moment you want it sooner; switching to the tab with nothing
cached reads it too.

### Worked time

Claude Code ends every turn with a `turn_duration` line — how long the turn ran, with the
time it ended. Summed up, that is the time agents spent working; the time between prompts,
waiting on you, is not in it. Two things inside a turn are taken out of it: waiting for your answer
to a question the agent asked, and a silence of over 30 minutes, such as a laptop put to sleep. While
a subagent is working the time counts either way; only its own silence of over 30 minutes does not.

Worked time is told two ways, because they answer different questions:

- **work time** — the turns added up. Three sessions working through the same hour are three
  hours.
- **work time netto** — the union of the turns on the clock, so that same hour is one. How long you
  had agents running at all.

Only the session transcripts count: a subagent runs inside its parent's turn, which already
holds its time. A turn belongs to the day it ended on. Transcripts written by a Claude Code
too old to log `turn_duration` contribute nothing, so the earlier archive under-reports.

The sessions view shows `worked today`, with `worked today netto` behind **show more** (read from the
transcripts written to today, every tick); the statistics view has both over the range as tiles
and work time per project in the table. The time of a task leaves out the same things, but it also
has the agents that ran on in the background after the turn ended, see
[the tasks view](#the-tasks-view).

## Who may talk to the server

The server is bound to the loopback, and that on its own settles less than it looks: a page on
`evil.tld` whose name has been made to resolve to `127.0.0.1` stays on its own origin,
`http://evil.tld:<port>` — rebinding merely points that name at the loopback socket — so an
`Origin` check would not stop it and no CORS header of ours is ever consulted. The `Host` is
what gives it away, so every route, the page included, requires a `Host` of the dashboard's
own — `127.0.0.1:<port>` or `localhost:<port>`, and nothing else (on `--port 80` the bare
`127.0.0.1` and `localhost` too, as a browser leaves out the scheme's default port). That is
the check that breaks **DNS rebinding**, and it has to cover the reads.

Those reads are not a small matter. `/api/state` hands out the absolute path of every project
on the machine, the branch each one is on, session pids, and — for a session waiting on you —
why it is waiting and the last thing it said, and for one on a ticket the ticket, the topic
and the step; `/api/backlog` adds the full prose of every
backlog found, which of its tickets are being worked on, and the pid and `cwd` of a session
sitting there.

`/api/tasks` and `/api/task` reach further, into the **archive**: not just the open sessions but
every project a transcript is left of. `/api/tasks` lists the tasks with the project's absolute
path, branches, tokens, price and a title — the beginning of a prompt wherever neither the backlog
nor a topic gives a better one. `/api/task?id=…` adds the log of one task: the first line of
every prompt, cut at 120 characters, the description of every agent launched and the last thing it
answered, up to 8,000 characters, and the session ids. A secret pasted at the start of a prompt, or
quoted in such an answer, is therefore readable there for as long as its transcript exists.
The `id` is only compared with those of the known tasks, never used as a path; an unknown one is a
`404`.

`POST /api/focus` and `POST /api/quit` are the routes that act on the machine
rather than reporting on it, and they add two legs: `Content-Type` has to be
`application/json`, which makes the request non-simple, so a cross-origin attempt needs a
preflight this server does not answer, and `Origin`/`Sec-Fetch-Site`, when present, has to be
same-origin. Anything else is a `403`.

`/api/quit` stops the server and is on those same guards — the most a page that got through
could do with it is take the dashboard down, which the next session start undoes, and it is a
good deal less than `/api/focus` already grants. `GET /api/whoami` gives up the app name, the
pid and the version, and exists so a restart can tell its own server from a stranger's without
the process table.

The gate authorizes **by origin, never by identity** — there is no token and no login. It asks
where a request comes from, which a *web page* cannot lie about; a program on the machine can.
Any other local account able to open a socket to the port reads the whole state and can raise
windows on your screen. The assumed deployment is a **single-user machine**; on a shared one, do
not run the dashboard (`CLAUDE_MONITOR_AUTOSTART=0`).

## Data sources

| What | From where |
|---|---|
| session list, status, `cwd`, `kind`, name | `~/.claude/sessions/<pid>.json` (liveness: a connection to the session's unix socket) |
| `waitingFor` | `claude agents --json` — answers for this server's own session only, so it is an overlay |
| tokens, model, effort | `~/.claude/projects/<slug>/<sessionId>.jsonl` → `.message.usage` |
| subagent tree | `<sessionId>/subagents/agent-*.meta.json` |
| git branch | `git -C <cwd> branch --show-current` (live — the transcript's copy tends to be stale) |
| repository + worktree | `git -C <cwd> rev-parse --show-toplevel --git-common-dir` — the common git dir is what a linked worktree shares with its repository |
| the link on the repository | `git -C <cwd> config --get remote.origin.url` → `https://<host>/<owner>/<repo>`, composed rather than passed through, and only for `github.com` and `bitbucket.org`; any other host stays plain text |
| the `PR #…` badge | `gh pr list --head <branch> --state open` in the session's `cwd` — a network call, so a worker thread makes it and the tick reads a cache (a hit is re-asked after 3 min, a miss after 15); the badge appears a tick after the branch does |
| plan usage tiles | `~/.claude.json` → `cachedUsageUtilization` (the cache `/usage` fills); a worker thread runs `claude -p --no-session-persistence /usage` from `~/.claude/monitor/usage` once the cache is older than five minutes |
| restart + URL into the session | `hooks/session-start.sh` → `tools/restart.sh` (SessionStart hook) |
| the reason for waiting on the user | `hooks/notification.py` → `~/.claude/monitor/notify/<sessionId>.json` |
| per-project statistics | every `*.jsonl` under `~/.claude/projects` (the nested subagent and workflow transcripts included) → `.message.usage` by `.timestamp`, grouped by the repository root of `.cwd` |
| worked time (sessions, statistics) | session transcripts only → `system` lines with `subtype: turn_duration` (`.durationMs` ending at `.timestamp`), less the `AskUserQuestion` calls up to their `tool_result` and the silences over 30 minutes, unless an `agent-*.jsonl` was being written then |
| the ticket and the step (card, tasks) | session transcripts → `/feature:start` and its argument, `gitBranch`, calls of `mcp__flow-status__update`, `Agent`, `Skill` and `Workflow`; guessed steps from `Write`, `Edit`, `NotebookEdit` and `git commit` |
| time of a task | the same `turn_duration` lines and the first and last line of every `agent-*.jsonl`, less the `AskUserQuestion` calls up to their `tool_result` and the silences over 30 minutes |
| answer of an agent | its `agent-*.jsonl` → the last `SubagentHandback` or `StructuredOutput` call, otherwise its last text |
| tokens of a task | the session's transcript and every `agent-*.jsonl` under its `subagents/`, workflows included → `.message.usage`, each `requestId` once per task |
| price of a task | the last `cost-state` line of each session transcript → `modelUsage.<model>.costUSD` |
| title and closing of a backlog ticket (tasks) | the backlog in the root of the task's repository, open session or not |
| the backlog board | `backlog/*.md` (marked by `backlog/README.md`), otherwise `BACKLOG.md` + `BACKLOG.done.md`, in the repository root of an open session's `cwd` (each file parsed only when it changes) |
| which ticket is being worked on | `git branch --show-current` in each backlog project's root, matched against the ticket's field values (backticks stripped, compared whole) |
| the app hosting a session | `ps -Ao pid,ppid,tty,command` — one call per refresh, the parent chain is walked in memory; where the process table is refused, no app is found and the button is simply not rendered |

Transcripts are read incrementally (the offset is remembered), so a refresh costs the same
whether the file is small or several megabytes.

## Traps

- One API request is written as **one line per content block** — the reply's text, then a line
  per tool call — and every one of those lines repeats the request's whole `usage`. Adding up
  the lines counts a turn with ten tool calls eleven times. `requestId` tells the copies apart
  and they are always consecutive, so every reader skips a line whose id matches the last one.
- The transcript's `message.model` **does not carry the `[1m]` suffix** — you cannot tell the
  1M tier from the log. The context limits therefore live in `CONTEXT_LIMITS` at the top of the
  script (Claude 5 family 1M, Haiku 4.5 200K); Claude Code may auto-compact earlier.
- Usage is **not fetched from the API** — it reads the cache Claude Code writes itself, and only
  `/usage` writes it. So the server runs `/usage` headless every five minutes (`CLAUDE_MONITOR_USAGE_REFRESH`);
  `/usage` in any session refreshes it too and resets that clock. The headless run has
  `CLAUDE_MONITOR_AUTOSTART=0` — its SessionStart hook would otherwise restart the server that
  started it. Claude Code refetches only once its copy is over about a minute old. When it was last
  fetched is in the footer and in the description of the plan tiles.
- A `Notification` hook record is only invalidated by a write to the transcript. After you
  approve a permission, though, nothing is written to the transcript until the tool finishes —
  so for a long command "waiting for tool permission" can hang around for a while after you
  clicked through. The `waiting` status from the CLI does not suffer from this.
- Focus into an **editor** lands on the window of the session's `cwd`, not on the terminal
  panel inside it — AppleScript cannot reach into an editor's terminal tabs. Two sessions in
  the same folder therefore focus the same window.
- A branch belongs to the **worktree, not the session** — several sessions in one directory are
  always on the same branch, and a `checkout` in one switches the branch for all the others.
- The spinner marking a ticket as taken up needs the ticket to **carry its branch in a field**.
  `/feature:start` writes that line when it creates the branch; a ticket started by hand, or one
  filed before that was the habit, stays unmarked — the board just does not know.
- `claude agents --json` answers with **the caller's own session and no other**, however many
  are running — its liveness check is a process check, and those are refused across the tree
  boundary. Anything reading it for a machine-wide picture gets one row.
- A session may not signal, or even see, a process outside its **own tree**: `ps` comes back
  `operation not permitted` and `kill` `Operation not permitted`, same user or not. That is why
  the restart goes over HTTP — and why the `↗ <app>` button quietly disappears where the process
  table is refused, as the parent chain cannot be walked and no `.app` is ever found.
- The Dock icon is read **once**, when you add the app. Changing `assets/` afterwards does not
  reach an app already in the Dock — remove it and add it again. The icons are served with
  `max-age=86400`, so a browser tab wants a hard reload too.
- Every route, the page included, requires a `Host` of exactly **`127.0.0.1:<port>` or
  `localhost:<port>`** — on `--port 80` the bare `127.0.0.1` or `localhost` as well, because
  the browser omits the scheme's default port. That is what stops DNS rebinding, and it has no
  exceptions. Reaching the dashboard under any other name for the loopback (a `/etc/hosts`
  alias, the machine's own hostname, an ssh tunnel or proxy that passes its own `Host` through)
  gets a bare `403` rather than a page. Over ssh, forward it to **your own loopback only** —
  `ssh -L 127.0.0.1:8787:127.0.0.1:8787 <host>` — and open it as `localhost`. Never `-g`, never
  `GatewayPorts yes`, never `-L '*:8787:...'`: the forward satisfies the **only** access control
  this server has, and it authorizes by origin, not by identity. Whoever reaches the far end of
  a forward opened to the LAN reads every project path, branch, backlog, session `pid`/`cwd`,
  the beginnings of your prompts and the last answers of your agents, up to 8,000 characters
  each, archived tasks included, and gets an unauthenticated `POST /api/focus` with it. Take
  the tunnel down when you are done.
