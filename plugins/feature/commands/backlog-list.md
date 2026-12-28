---
description: Overview of the project backlog — open tickets by priority, what is in progress and what to pick up next
argument-hint: [word to filter by | nothing = everything]
---

Show what is waiting in the project's backlog.
`backlog.py` stands for `python3 "${CLAUDE_PLUGIN_ROOT}/tools/backlog.py"`, run inside the repository.

## Steps

1. **Run `backlog.py list`.** It prints the open tickets by priority with the beginning of each. When the project has
   no backlog, say so in one line and offer `/feature:backlog-init`. If the project has a different live tracker,
   read that one.
2. With an argument, **filter** by it, `backlog.py list <word>`, and say what you filtered by.
3. **Summarize by priority, do not recite.** One line per ticket: number, title and the impact
   compressed into a clause. High priority in full; medium and low may be summarized in a single
   line each once there are more than about five. At the end, the count per section.
4. **Mark what is already running** — those with `on <branch>`. Check whether the branch
   still exists (`git branch --list`, `git branch -r --list`): a ticket pointing at a branch that
   is gone is either finished (close it) or abandoned (clear the line). Say which, do not fix it
   here — that is what `/feature:backlog-groom` is for.
5. **Close with a recommendation**: which ticket to pick up next and why, plus the command
   `/feature:start BL-<n>`. One sentence, not a ranking of all of them.

**Leave the closed tickets out.** Nothing in them is waiting for anyone. `backlog.py list --closed` only when the user
asks what has been done, `backlog.py show BL-<n>` for what happened to one.

Do not modify anything. This is a read-only command.
