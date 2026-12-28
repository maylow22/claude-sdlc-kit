---
name: backlog
description: Keeps work that is not being done now in the project's versioned backlog, one file per ticket — both a finding you hit outside the current task and a feature you intend to build later. The backlog is opt-in: it exists in a project only once /feature:backlog-init has set it up, and where it is active, a finding gets offered for filing rather than only mentioned. Use when you run into a previous bug, stale documentation, a weakness, debt or an idea that does not belong in the current task — and whenever you catch yourself asking "should I fix this, or leave it?". Also on requests like "file a ticket", "add it to the backlog", "set up a backlog", "what is left to do", "go through the backlog".
metadata:
  version: 2.0.0
---

# Backlog

A versioned folder holding **what is not being done now**, one file per ticket. It covers two kinds of
ticket that behave the same way once written down:

- **A finding** — you were working on task A and hit problem B. Without a backlog there are only
  two bad moves: fix it in an unrelated branch (and grow the diff by something nobody asked for
  and nobody reviewed), or mention it in the reply and watch it die with the conversation.
- **Planned work** — something you intend to build, just not today. It waits here until
  `/feature:start BL-<n>` picks it up.

The third option, for both: **write it down and move on.**

## When to write

Write when the item is **outside the current task** and it would be a shame to lose it:

- an earlier bug or weakness you ran into along the way
- documentation that no longer matches the code
- debt that got in your way (dead code, duplication, a missing guard)
- an idea or a feature that deserves a decision of its own
- something outside the code — infrastructure, content, a third-party account

**Do not write** what is part of the current task (do that instead), what is purely about this
conversation ("still need to check it went through"), or what is already in the backlog — extend
the existing ticket rather than duplicating it.

**Do not write instead of fixing when the fix is the task.** The backlog is not where requested
work gets parked.

## Where

1. **`backlog/<ID>.md` in the repository root.** They must be **versioned** — a backlog a fresh clone
   does not know about is just a private note.
2. **An older project has `BACKLOG.md`** and `BACKLOG.done.md` instead. That works too, see *The older shape*.
3. If the project already has a live tracker (Jira, GitHub Issues, `TODO.md`, an older
   `serviceDesk.md`), **use that one** and do not create this file — keep its filename, its
   section layout and its **existing ID prefix** (`SD-18` stays `SD-`), because renaming it would
   orphan every ticket already in it and every reference to one. Ask when you are not sure which tracker is actually alive.
4. **If there is none, do not create it** — offer `/feature:backlog-init` instead and
   wait. See the next section.

## An active backlog is opt-in

The backlog exists in a project only once someone has set it up. **`/feature:backlog-init` is the
only command that creates one**; nothing else brings a backlog into a project that does not
have one — not a finding, not `/feature:backlog-add`, not the end of a `/feature:start` run.

**The active backlog is `backlog/README.md` with its marker**, a `BACKLOG.md`, or the tracker file the
project already keeps. One of them exists → the project has a backlog. Nothing exists → it does not, and the
right move is to offer the init in one sentence, not to create it.

Two reasons for the switch. A backlog that turns up in a diff unasked is noise for the
review, and a project that keeps its work in Jira does not want a second, parallel list of
tickets — that is the surest way to have both go stale. The backlog is meant for projects
**without** a tracker; with a tracker, work belongs there, unless the user has explicitly decided
during the init that they want both (then its README says which goes where).

**What to do when a backlog is not active:**

- Say the finding in the reply — one sentence, as plainly as if the backlog existed.
- Add: "the project has no backlog; `/feature:backlog-init` sets one up." **Once per
  conversation**, not with every finding.
- If the project has Jira, offer a ticket there instead.

## Offering a finding when the backlog is active

With an active backlog, a finding outside the current task is **not a thing to mention in
passing**. Offer it:

- **At the end of the reply**, after the work itself — never mid-task, and never as a reason to
  stop what you are doing.
- **Name the finding in one sentence** with its impact ("`claude_monitor.py` polls once a second
  even when idle — with 8 sessions it keeps the CPU busy"), plus the priority you would file it
  at. One line each, several findings as a short list.
- **Ask whether to file them**, and write only what is approved. The write goes through
  `/feature:backlog-add`, with everything that entails — a duplicate check first, the claim
  verified against the code.
- **Never write without asking.** A backlog that fills up by itself is a backlog whose owner
  stops reading it. The one exception is an explicit standing instruction from the user in this
  conversation ("file everything you find").
- A **two-minute fix while the user is standing right there** is not a ticket. Say so — they may
  want it now.

The rules in "When to write" decide **what** counts as a finding worth offering. This section
decides only **how** it gets offered.

## A ticket

`backlog/BL-3.md`:

```markdown
# BL-3 — Monitor: switch polling to SSE
**Priority:** medium
**Area:** performance · plugins/claude-monitor/tools/claude_monitor.py

The dashboard polls once a second even when nothing happens — with 8 open sessions it keeps
the CPU busy and the fan on. It grows linearly with the number of sessions.

**Done when:** the dashboard updates without polling and idle CPU stays under 1 %
```

Use the tool, `python3 "${CLAUDE_PLUGIN_ROOT}/tools/backlog.py"`: `list`, `show`, `add`, `branch`, `close`. It knows
both shapes and takes the numbers. Edit a file by hand only to change its words or its priority.

Two optional lines, only when they carry something:

- `**Watch out:** <a known trap — what this change invalidates elsewhere>` — write it into the
  ticket the moment you know it. That is where it gets looked for, not in a conversation log.
- `**Branch:** feature/BL-3-monitor-sse` — added by `/feature:start` when it picks the ticket
  up, so an open ticket does not look untouched.

**Write it in the language the repo uses** (its commits, its README). What a program reads is the same in every
language: the file name, the heading `# <ID> — `, `Priority` (`high`, `medium`, `low`), `Branch` and `Closed`,
the last three right under the heading, before the first empty line.

## Rules for a ticket

- **Priority is a line in the ticket.** There is no order within one priority.
- **One ticket is one thing** that can be closed. "Go through security" is not a ticket.
- **Always state the impact** — what breaks, or what is lost, if nobody does it. A ticket that
  only describes a state ("this function is long") never gets opened. One that says what goes
  wrong does.
- **`Done when` is a verifiable condition**, not a restatement of the title. Not "fix X" but the
  state in which it is fixed.
- **A finished ticket is closed, never deleted** and never crossed out — see the next section.
- **Numbers are never recycled.** `add` takes the next one from a counter outside git that all worktrees of the
  repository share, and checks every branch. The same number taken on two machines ends in a git conflict over one
  file; the later ticket then gets a new number.

## Closing a ticket

`backlog.py close BL-3 --as done --why "commit 8c48187"` adds one line under the heading:

`**Closed:** 2026-09-18 · done · commit 8c48187`

That line is what makes it closed. The file stays where it is with all its words, so two tickets finished side by side
never touch the same file. It applies to **every** way a ticket leaves, not just success: `done`, `stale`, `dropped`,
`"duplicate of BL-4"`. `--why` is what makes the entry worth keeping — six months later the question is *what closed it*:
a commit, a branch, one clause of reasoning.

- **Closed tickets are not a second backlog.** Nothing in them is waiting for anyone, `list` leaves them out and nobody
  grooms them. Read them only when someone asks what happened to a ticket, or what got done.
- **A ticket that is still open is not closed to make the backlog look tidier.** When it stops being worth doing, that
  is `dropped` and it needs a reason.
- **They are not trimmed.** Nobody reads them front to back.
- **A ticket does come back** if it was closed too early: remove the `Closed` line. It keeps its number.

## The older shape

`BACKLOG.md` holds the open tickets as `### BL-3 — …` under one `##` heading per priority, which may be in any language,
and `<!-- last-id: BL-N -->` at the end, which is never lowered. A closed ticket moves whole to the top of
`BACKLOG.done.md`. `backlog.py` does all that. Because every ticket goes through the same two files, branches that ran
side by side do not merge. `/feature:backlog-init` offers the conversion; **never convert without being asked**.

## Rules of conduct

- **Writing to the backlog does not replace telling the user.** Always say what you found and
  that you filed it. They may well decide they want it now.
- **Do not change other people's priorities** unasked. File new ones where their impact puts them.
- **Do not close a ticket you have not verified.** Only something that meets its own
  `Done when` gets closed as `done` — anything else leaves with an honest reason in the `Closed`
  line, not with `done`.
- On "what is left" or "go through the backlog", **run `list` and summarize it** by priority —
  do not recite it verbatim.
