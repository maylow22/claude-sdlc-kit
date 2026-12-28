---
description: Overview of the project backlog — open tickets by priority, what is in progress and what to pick up next
argument-hint: [word to filter by | nothing = everything]
---

Show what is waiting in the project's backlog. Both of its formats, and how to tell which one
the project keeps, are described by the **`backlog` skill**.

## Steps

1. **Read the backlog** in the repository root. If there is none, say in one line that the
   project has no backlog and offer `/feature:backlog-init` — do not create anything. If the
   project has a different live tracker, read that one.
   - `backlog/` — read the fields of every ticket at once, not file by file:

     ```sh
     awk 'FNR==1{n=0} /^---[ \t]*$/{n++; next} n==1{print FILENAME ": " $0}' backlog/*-*.md
     ```

     Leave out the `status: closed` ones, then open only the files of the open tickets for their
     impact. A file whose fields do not read, say so by name — it is broken, not empty.
   - `BACKLOG.md` — read the file.
2. With an argument, **filter** the tickets by it (area, file, a word in the title) and say what
   you filtered by.
3. **Summarize by priority, do not recite.** One line per ticket: number, title and the impact
   compressed into a clause. High priority in full; medium and low may be summarized in a single
   line each once there are more than about five. At the end, the count per section.
4. **Mark what is already running** — tickets with a `branch:` field or a `Branch` line. Check whether the branch
   still exists (`git branch --list`, `git branch -r --list`): a ticket pointing at a branch that
   is gone is either finished (close it) or abandoned (clear the line). Say which, do not fix it
   here — that is what `/feature:backlog-groom` is for.
5. **Close with a recommendation**: which ticket to pick up next and why, plus the command
   `/feature:start BL-<n>`. One sentence, not a ranking of all of them.

**Leave closed tickets out** — `status: closed` in `backlog/`, the whole of `BACKLOG.done.md`.
Nothing in them is waiting for anyone, and mixing them in is what makes a backlog unreadable.
Reach for them only when the user asks what happened to a ticket, or what has been done.

Do not modify anything. This is a read-only command.
