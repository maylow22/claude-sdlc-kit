---
name: backlog
description: Keeps work that is not being done now in the project's versioned backlog (backlog/<ID>.md, one file per ticket, or an older BACKLOG.md) — both a finding you hit outside the current task and a feature you intend to build later. The backlog is opt-in: it exists in a project only once /feature:backlog-init has set it up, and where it is active, a finding gets offered for filing rather than only mentioned. Use when you run into a previous bug, stale documentation, a weakness, debt or an idea that does not belong in the current task — and whenever you catch yourself asking "should I fix this, or leave it?". Also on requests like "file a ticket", "add it to the backlog", "set up a backlog", "what is left to do", "go through the backlog".
metadata:
  version: 2.0.0
---

# Backlog

A versioned record in the project holding **what is not being done now**. It covers two kinds of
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

1. **In the repository root, versioned** — a backlog a fresh clone does not know about is just a
   private note. Watch out for projects with the whole `.claude/` in `.gitignore`: the backlog does
   **not** belong in `.claude/` unless an exception is added.
2. **Which of the two formats the project keeps** — this rule is the one every backlog command
   goes by:

   | Found in the root | The backlog is | |
   |---|---|---|
   | `backlog/README.md` with a `<!-- last-id: BL-N -->` marker | **the folder** — one file per ticket, `backlog/<ID>.md` | the format of every new backlog |
   | otherwise `BACKLOG.md` | **the file** — priority sections, closed tickets in `BACKLOG.done.md` | the format from before |
   | both | the folder; `BACKLOG.md` is a leftover of the conversion | say so, never write into it — see *After a conversion* |

   A project on `BACKLOG.md` stays on it until somebody asks for the conversion —
   `/feature:backlog-init` offers it. **Never convert unasked**, and never start writing the other
   format into a project that keeps this one.
3. If the project already has a live tracker (Jira, GitHub Issues, `TODO.md`, an older
   `serviceDesk.md`), **use that one** and create neither — keep its filename, its section layout
   and its **existing ID prefix** (`SD-18` stays `SD-`), because renaming it would orphan every
   ticket already in it and every reference to one. Everything about `BACKLOG.md` below then
   applies to that file. Ask when you are not sure which tracker is actually alive.
4. **If there is no backlog, do not create one** — offer `/feature:backlog-init` instead and
   wait. See the next section.

## An active backlog is opt-in

The backlog exists in a project only once someone has set it up. **`/feature:backlog-init` is the
only command that creates one**; nothing else brings a backlog into a project that does not
have one — not a finding, not `/feature:backlog-add`, not the end of a `/feature:start` run.

**The active backlog is what the table above finds.** `backlog/README.md` with its marker,
`BACKLOG.md`, or the tracker file the project already keeps exists → the project has a backlog.
Nothing exists → it does not, and the right move is to offer the init in one sentence, not to
create anything.

Two reasons for the switch. A backlog that turns up in a diff unasked is noise for the
review, and a project that keeps its work in Jira does not want a second, parallel list of
tickets — that is the surest way to have both go stale. The backlog is meant for projects
**without** a tracker; with a tracker, work belongs there, unless the user has explicitly decided
during the init that they want both (then `backlog/README.md`, or the header of `BACKLOG.md`,
says which goes where).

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

## A ticket in `backlog/`

One file per ticket, named by its ID — `backlog/BL-3.md`:

```markdown
---
id: BL-3
title: "Monitor: switch polling to SSE"
status: open
priority: high
area: performance · plugins/claude-monitor/tools/claude_monitor.py
branch:
closed:
---

The dashboard polls once a second even when nothing happens — with 8 open sessions it keeps
the CPU busy and the fan on. It grows linearly with the number of sessions.

**Watch out:** <a known trap — what this change invalidates elsewhere>

## Done when

the dashboard updates without polling and idle CPU stays under 1 %
```

- **The fields stand between the two `---` lines at the very top**, one `key: value` per line, all
  seven every time, in this order. They are what programs read — the dashboard groups and sorts
  by them — so the text below decides nothing, whatever example it shows.
- **A value goes in double quotes** when it contains `: ` or ` #`, ends with `:`, or starts with
  anything but a letter or a digit (a backtick, a quote, a bracket, a dash). Inside the quotes
  write `\"` for a quote and `\\` for a backslash. GitHub reads the fields as YAML; this is what
  keeps it from misreading them. An empty field stays empty: `branch:`.
- `status` is `open` or `closed`. `priority` is `high`, `medium` or `low`. `branch` is written by
  `/feature:start` when it picks the ticket up, so an open ticket does not look untouched.
  `closed` stays empty until the ticket closes (see *Closing a ticket*).
- **Below the fields is the text**: the impact, a `**Watch out:**` line the moment you know of a
  trap, and **`## Done when`** with the verifiable condition — the one heading every ticket has.
  More headings may follow it.
- A ticket `/feature:start` has worked on carries its **requirements block** after
  `## Done when`, under a heading of its own in the language of the repo (`## Requirements`) —
  in a converted ticket it may still sit under `## Done when`, and moves under its own heading
  the next time the block is written:
  one plain line and a fenced block of requirements and scenarios, later with their results
  before and after. It is the record of what was approved and how it turned out — grooming,
  merging and closing carry it over unchanged, never shorten or drop it.
- **The field names, their fixed values and `## Done when` are the same in every language.** The
  text, the title, the area and any other heading are written in the language the repo uses (its
  commits, its README).
- **`backlog/README.md` is written once** — by `/feature:backlog-init` or by the conversion — and
  then left alone: a short description in the language of the repo and the
  `<!-- last-id: BL-N -->` marker, which names the ID prefix and the number below which none is
  handed out. Nothing that files, changes or closes a ticket touches it. A file every ticket
  writes to is exactly what makes two branches conflict, and that is what this format exists to
  avoid.

## `BACKLOG.md` — the format from before

```markdown
# Backlog

Work that is not being done now. Priority is the order of the sections; a closed ticket moves to
`BACKLOG.done.md`. A ticket is picked up with `/feature:start BL-<n>`.

## High priority

### BL-3 — Monitor: switch polling to SSE
**Area:** performance · plugins/claude-monitor/tools/claude_monitor.py

The dashboard polls once a second even when nothing happens — with 8 open sessions it keeps
the CPU busy and the fan on. It grows linearly with the number of sessions.

**Done when:** the dashboard updates without polling and idle CPU stays under 1 %

## Medium priority

### BL-4 — ...

## Low priority

<!-- last-id: BL-4 -->
```

Two optional lines, only when they carry something:

- `**Watch out:** <a known trap — what this change invalidates elsewhere>` — write it into the
  ticket the moment you know it. That is where it gets looked for, not in a conversation log.
- `**Branch:** feature/BL-3-monitor-sse` — added by `/feature:start` when it picks the ticket
  up, so an open ticket does not look untouched.

The requirements block of a ticket `/feature:start` has worked on sits in its text, with no
heading. **Write the file in the language the repo uses** (its commits, its README) — headings,
fields and text alike. The ID prefix `BL-` and the `<!-- last-id: BL-N -->` marker stay as they
are in any language: they are read by machine.

## Rules for a ticket

- **Priority** is the `priority` field in `backlog/`; in `BACKLOG.md` it is the position of the
  section, and moving a ticket between sections is how it changes. There is no order within one
  priority.
- **One ticket is one thing** that can be closed. "Go through security" is not a ticket.
- **Always state the impact** — what breaks, or what is lost, if nobody does it. A ticket that
  only describes a state ("this function is long") never gets opened. One that says what goes
  wrong does.
- **`Done when` is a verifiable condition**, not a restatement of the title. Not "fix X" but the
  state in which it is fixed.
- **A finished ticket is closed, never deleted** and never crossed out — see the next section.
- **Numbers are never recycled.** `/feature:backlog-add` takes the next one from
  `backlog-max-id`, one number in the Claude Code project folder of the main checkout, which all
  worktrees of the repository share — anything in git has a copy per branch, and two sessions on
  two branches would hand out the same number. It also scans every branch and worktree for
  tickets the counter missed: the files in `backlog/` and the IDs in `BACKLOG.md` and
  `BACKLOG.done.md`, in both formats, so a branch not yet converted still counts. Nothing lowers
  the counter or a marker. In `BACKLOG.md` the `<!-- last-id: BL-N -->` marker is raised after
  every addition — it is the fallback for a clone that has no counter; in `backlog/` the files
  themselves are, and the marker in its README stays as it was written.
- **The same number taken on two machines** ends, in `backlog/`, in a git conflict over one file
  — loud, never a silent overwrite. The ticket that lost gets the next free number.

## Closing a ticket

A ticket never just disappears. This applies to **every** way a ticket leaves the backlog, not
just success: done, no longer relevant, merged into another one, dropped by decision. What
differs is the reason recorded with it:

`2026-09-18 · done · commit 8c48187`

The date from `date +%F` (never guessed), then one of `done` / `stale` / `duplicate of BL-4` /
`dropped`, and where relevant the evidence: a commit, a branch, one clause of reasoning. For
`done` this is what makes the entry worth keeping — six months later the question is *what
closed it*, and the answer is in that line.

### In `backlog/` — in place

Change two fields of the ticket's own file and nothing else:

```
status: closed
closed: 2026-09-18 · done · commit 8c48187
```

The file stays where it is with all its words, so two tickets closed side by side never touch
the same file. A ticket does come back if it was closed too early: `status: open`, `closed:`
empty, the same number.

### In `BACKLOG.md` — into `BACKLOG.done.md`

The ticket moves, verbatim, to **`BACKLOG.done.md`** in the repository root — the same directory,
the same versioning as `BACKLOG.md`.

#### How to move it

1. **Cut the whole ticket** out of `BACKLOG.md` — heading, `Area`, description, `Done when`, all
   of it. No trace stays behind: no strikethrough, no "(done)" in the title, no "Done" section.
2. **Paste it at the top** of `BACKLOG.done.md`, under the header. Newest first, so the file reads
   as a history without scrolling to the bottom.
3. **Add a `Closed` line** with the reason right under the heading, before everything else:
   `**Closed:** 2026-09-18 · done · commit 8c48187`.
4. **Leave the `<!-- last-id: BL-N -->` marker in `BACKLOG.md`** where it is. The archive has no
   marker of its own.

If `BACKLOG.done.md` does not exist yet, create it when the first ticket closes — header only,
no empty sections. It is not set up in advance by the init.

```markdown
# Backlog — closed

Tickets that have left BACKLOG.md. Newest first. Nothing here is work waiting to be done.

### BL-3 — Monitor: switch polling to SSE
**Closed:** 2026-09-18 · done · commit 8c48187
**Area:** performance · plugins/claude-monitor/tools/claude_monitor.py

The dashboard polls once a second even when nothing happens — with 8 open sessions it keeps
the CPU busy and the fan on. It grows linearly with the number of sessions.

**Done when:** the dashboard updates without polling and idle CPU stays under 1 %
```

### What closed tickets are not

- **They are not a second backlog.** Nothing in them is waiting for anyone.
  `/feature:backlog-list` leaves them out, `/feature:backlog-groom` never grooms them, and
  `/feature:start` never picks one up. Read them only when someone asks what happened to a
  ticket, or asks what got done.
- **Closing is not a place to park work.** A ticket that is still open is not closed to make the
  backlog look tidier. When a ticket stops being worth doing, that is `dropped` and it needs a
  reason.
- **They are not trimmed.** Closed tickets pile up and that is fine — nobody reads them front to
  back. Do not "clean them up", do not split them by year unless the user asks.
- **A ticket does come back** if it turns out it was closed too early — in `BACKLOG.md` move it
  back from the archive, drop the `Closed` line, and **keep its original number**. Numbers are not
  recycled, and reusing the old one is what keeps the archive entry and the reopened ticket
  legible as the same thing.

## After a conversion

`/feature:backlog-init` converts `BACKLOG.md` into `backlog/` and deletes the old files. A branch
that was started before and changed `BACKLOG.md` then meets a **delete/modify conflict** when it
is merged, or brings `BACKLOG.md` back beside `backlog/`. Resolve it like this:

1. For every ticket in that branch's `BACKLOG.md` and `BACKLOG.done.md` whose ID has no file in
   `backlog/`, write `backlog/<ID>.md` by the format above — text verbatim, a ticket from the
   archive with `status: closed` and its `Closed` line as `closed:`.
2. A ticket that exists in both and differs: carry the branch's change into the file in
   `backlog/` (typically its `Branch` line or its requirements block).
3. `git rm BACKLOG.md BACKLOG.done.md`. Say in the reply which tickets you carried over.

The conversion lists the branches whose old backlog has tickets missing from `backlog/` — those
need step 1. Any other branch that changed `BACKLOG.md` meets the same conflict, usually over a
`Branch` line, and needs only steps 2 and 3.

## Rules of conduct

- **Writing to the backlog does not replace telling the user.** Always say what you found and
  that you filed it. They may well decide they want it now.
- **Do not change other people's priorities** unasked. File new ones where their impact puts them.
- **Do not close a ticket you have not verified.** Only something that meets its own
  `Done when` gets closed as `done` — anything else leaves with an honest reason in the `Closed`
  line, not with `done`.
- On "what is left" or "go through the backlog", **read the backlog and summarize it** by
  priority — do not recite it verbatim.
