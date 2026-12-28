---
description: Sets up a versioned backlog in the project, one file per ticket — or converts an old BACKLOG.md into it
argument-hint: nothing
---

Set up the project's backlog. This is the **only** place where one is created — every other backlog command
works with what is already there. The **`backlog` skill** describes it; load it before writing anything.
`backlog.py` stands for `python3 "${CLAUDE_PLUGIN_ROOT}/tools/backlog.py"`, run inside the repository.

Initialization is a decision of the user's, never a side effect of some other task. If you were
not asked for it, do not run it.

## Steps

### 1. Is there already a backlog?

- **`backlog/README.md` with `<!-- sdlc-backlog: … -->`** → it is set up, say so and **stop**.
- **`BACKLOG.md`** → the shape from before, no command works with it any more. Offer the conversion, see step 6, and
  **stop** when the user does not want it.
- **Another file the project keeps instead** (`TODO.md`, `serviceDesk.md`, `ISSUES.md`) → say which and **stop**.
  That file is the backlog, with its name, its layout and its ID prefix. When its tickets stand under `### SD-18 — title`
  and the user wants them here, step 6 converts it too, with `--file serviceDesk.md`.

### 2. Is there a live tracker?

The backlog is meant for projects **without** a tracker of their own. Before creating anything,
check whether the project already has one:

- an Atlassian MCP connected and `.claude/jira/` in the repository, Jira keys in `git log`
  (`ABC-123` in commit subjects), a Jira link in the README
- GitHub Issues — `gh issue list` returns something, or `.github/ISSUE_TEMPLATE/` exists

If you find one, **say what you found and ask** (`AskUserQuestion`) whether to set the backlog up
anyway. Two reasonable outcomes, and the user picks:

- **No** — the tracker is where work belongs; create nothing and say tickets go to Jira / Issues.
- **Yes anyway** — some teams want a local backlog for items below the level of a tracker ticket
  (debt, a note for the next agent, a two-line finding). Then continue, and in step 3 write into
  the header **which of the two goes where**, so the next agent does not have to guess.

With no tracker found, continue without asking.

### 3. Create it

`backlog.py init` creates `backlog/README.md`. With a tracker next to it, `--about "<which of the two goes
where>"`, **in the language the repo uses**. Its marker is what makes the backlog active, so it stays.
When the tool refuses because the project has a folder `backlog/` of its own, say so and stop.

Check that it is not ignored — `git check-ignore -v backlog/README.md`. A backlog a fresh clone
does not know about is just a private note. If it comes out ignored, say so and offer an exception in `.gitignore`.

### 4. Write the convention into `CLAUDE.md`

If the project has its own `CLAUDE.md`, add a short paragraph: that tickets not being done now go
into `backlog/` through `/feature:backlog-add`, that a ticket is picked up with `/feature:start BL-<n>`, and — when step 2
found a tracker — what goes there instead. Without this paragraph the next agent will not see the
convention, and an empty backlog stays empty.

If the project has no `CLAUDE.md`, do not create one for this. Say so in one line.

### 5. Offer to fill it

The backlog's point is that things land in it. Ask whether to file the first tickets right away —
from what is already known about the project (findings from this conversation, `TODO`/`FIXME`
comments in the code, something the user has waved off as "later"). If they agree, each ticket
goes through `/feature:backlog-add`, one at a time.

**Do not commit.** Say in two lines what you created, and that from now on findings outside the
current task will be offered for the backlog.

### 6. Converting a `BACKLOG.md`

1. `backlog.py convert` changes nothing: it lists the tickets by priority and the branches that still carry changes
   of the old files, and what goes into the README. **Show it and ask** (`AskUserQuestion`). With such branches recommend merging them first, each
   would end in a conflict, which git may put into `backlog/<ID>.md` because it takes the file for a renamed one. When
   the tool asks for the priority of a section it does not know, the user decides: `--section "Bugs=high"`. What it
   refuses, correct in `BACKLOG.md` with the user's consent and commit it; never convert by hand around it.
2. After the user agrees, `backlog.py convert --yes`. Every ticket keeps its number, text and priority, open or closed;
   its labels (`Area`, `Branch`, `Closed`, `Done when`, also in Czech) become fields and headings. For an open ticket it names
   as one without `Done when`, propose the condition.
   What belonged to no ticket is at the end of `backlog/README.md`; leave there what still holds, such as what goes to
   which tracker, and drop what described the old files.
3. Replace `BACKLOG.md` in `CLAUDE.md` and in the docs where they describe the convention. Links to a single ticket now
   lead to `backlog/<ID>.md`.
4. **Do not commit.** Say how many tickets there are and that the conversion belongs into a commit of its own.
