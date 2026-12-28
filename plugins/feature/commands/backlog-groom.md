---
description: Maintenance of the project backlog — verifies tickets against the real code, proposes closing what is done, merging duplicates and fixing what cannot be picked up
argument-hint: [BL-<n> ... | nothing = the whole backlog]
---

Go through the backlog and confront it with the state of the repository. A backlog nobody prunes
fills up with tickets that were finished long ago, and then nobody reads it. What a ticket looks like is described
by the **`backlog` skill**.
`backlog.py` stands for `python3 "${CLAUDE_PLUGIN_ROOT}/tools/backlog.py"`, run inside the repository.

With an argument, groom only the listed tickets. Without one, all of them.

## Steps

### 1. Read and verify

`backlog.py list` names the tickets, `backlog.py show BL-<n>` prints one. For each **check the actual code** — read the files it names, search
for the symbols, look at `git log` for the area. Decide on evidence, never on a guess about how
it probably turned out. For each ticket, one verdict:

- **done** — the `Done when` condition is met in the current code. Say what proves it (a file, a
  commit, a symbol).
- **duplicate** — it overlaps another ticket. Name which one and what the merged one should say.
- **stale** — the code it was about is gone, or the problem no longer exists for another reason.
- **unpickable** — it has no impact stated, or the `Done when` cannot be verified. It needs a
  rewrite, not a closure; propose the wording.
- **wrong priority** — the impact does not match its priority. Propose the move and
  state what changed.
- **ok** — leave it alone.

Tickets with a `Branch` line: check whether the branch exists. Gone plus the condition met means
**done**; gone with the condition unmet means an abandoned attempt — propose clearing the line.

### 2. Present it and wait

Show a table — ticket · verdict · one line of reasoning — and **ask for approval before changing
anything**. `AskUserQuestion`, the default being to apply everything you propose; the second
option closes only the finished tickets; the third leaves everything untouched. Anything you are
not sure about goes into the table as **ok** with a note, not as a closure.

### 3. Apply

Only what was approved:

- **close finished and stale tickets**: `backlog.py close BL-<n> --as done|stale --why "<evidence>"`. The text stays,
  with a `Closed` line. Never delete a ticket, and never leave it crossed out.
- merge duplicates into one ticket; the one that loses is closed `--as "duplicate of BL-<n>"`
- rewrite unpickable ones and change the priority of mispriced ones: in `backlog/BL-<n>.md` it is the `Priority` line,
  in a `BACKLOG.md` the section the ticket stands in
- in a `BACKLOG.md` **never lower the `<!-- last-id: BL-N -->` marker** — numbers are not recycled
- clear the branch of an abandoned attempt: `backlog.py branch BL-<n>`

Then say in three lines what changed, how many tickets are left and how many were closed. **Do not commit** — leave it
in the working tree for the user.

## Rules

- **Never close a ticket you have not verified in the code.** "It is probably done" is not a
  verdict. A ticket you are unsure about stays open.
- **Do not groom closed tickets.** They are history — nothing in it gets rewritten,
  merged or trimmed.
- Do not rewrite the wording of tickets that are fine. This is maintenance, not an editorial pass.
- Do not file new tickets here. Anything you discover while grooming goes through `/feature:backlog-add`
  and only after you have told the user.
