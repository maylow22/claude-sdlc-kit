---
description: Maintenance of the project backlog — verifies tickets against the real code, proposes closing what is done, merging duplicates and fixing what cannot be picked up
argument-hint: [BL-<n> ... | nothing = the whole backlog]
---

Go through the backlog and confront it with the state of the repository. A backlog nobody prunes
fills up with tickets that were finished long ago, and then nobody reads it. Both formats of the
backlog, and how to tell which one the project keeps, are described by the **`backlog` skill**.

With an argument, groom only the listed tickets. Without one, all of them.

## Steps

### 1. Read and verify

Read the open tickets (in `backlog/`, the ones not `status: closed`; in `BACKLOG.md`, all of it)
and for each ticket **check the actual code** — read the files it names, search
for the symbols, look at `git log` for the area. Decide on evidence, never on a guess about how
it probably turned out. For each ticket, one verdict:

- **done** — the `Done when` condition is met in the current code. Say what proves it (a file, a
  commit, a symbol).
- **duplicate** — it overlaps another ticket. Name which one and what the merged one should say.
- **stale** — the code it was about is gone, or the problem no longer exists for another reason.
- **unpickable** — it has no impact stated, or the `Done when` cannot be verified. It needs a
  rewrite, not a closure; propose the wording.
- **wrong priority** — the impact does not match its priority. Propose the change and state what
  changed.
- **ok** — leave it alone.

Tickets with a `branch:` field or a `Branch` line: check whether the branch exists. Gone plus the condition met means
**done**; gone with the condition unmet means an abandoned attempt — propose clearing the line.

### 2. Present it and wait

Show a table — ticket · verdict · one line of reasoning — and **ask for approval before changing
anything**. `AskUserQuestion`, the default being to apply everything you propose; the second
option closes only the finished tickets; the third leaves the file untouched. Anything you are
not sure about goes into the table as **ok** with a note, not as a closure.

### 3. Apply

Only what was approved:

- **close finished and stale tickets** with `<date> · done|stale · <evidence>`, the way the skill
  describes for the format: in `backlog/` set `status: closed` and `closed:` in the ticket's own
  file and leave the file where it is; in `BACKLOG.md` cut the ticket out whole and paste it at the
  top of `BACKLOG.done.md` with a `**Closed:**` line. Never delete a ticket outright, and never
  leave it crossed out in place.
- merge duplicates into one ticket; the one that loses is closed as `duplicate of BL-<n>`
- rewrite unpickable ones and fix the priority of mispriced ones (the `priority` field, or the
  section in `BACKLOG.md`) — those stay open
- in `backlog/` touch only the files of the tickets you change — never `backlog/README.md`
- **never lower a `<!-- last-id: BL-N -->` marker** (nor the shared `backlog-max-id` counter
  `/feature:backlog-add` keeps), even when the highest ticket leaves — numbers are not recycled

Then say in three lines what changed, how many tickets are left and how many were closed.
**Do not commit** — leave the changes in the working tree for the user.

## Rules

- **Never close a ticket you have not verified in the code.** "It is probably done" is not a
  verdict. A ticket you are unsure about stays open.
- **Do not groom closed tickets.** They are history — nothing in them gets rewritten, merged or
  trimmed.
- Do not rewrite the wording of tickets that are fine. This is maintenance, not an editorial pass.
- Do not file new tickets here. Anything you discover while grooming goes through `/feature:backlog-add`
  and only after you have told the user.
