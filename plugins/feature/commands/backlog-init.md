---
description: Sets up a versioned backlog (backlog/, one file per ticket) in the project, or converts an existing BACKLOG.md into it — the one command allowed to create a backlog
argument-hint: nothing
---

Set up the project's backlog. This is the **only** place where a backlog gets created — every
other backlog command works with one that already exists. Both formats are described by the
**`backlog` skill**; load it before writing anything. A new backlog is always the folder
`backlog/`; a project on `BACKLOG.md` gets it only by the conversion below, and only if asked.

Initialization is a decision of the user's, never a side effect of some other task. If you were
not asked for it, do not run it.

## Steps

### 1. Is there already a backlog?

Look in the repository root:

- `backlog/README.md` with its marker → the backlog is set up. Say so and **stop**.
- `BACKLOG.md` → the backlog exists in the format from before. Offer to convert it — go to
  *Converting an existing `BACKLOG.md`* below — and do nothing else here.
- a file the project already keeps instead (`TODO.md`, `serviceDesk.md`, `ISSUES.md`) → say which
  file it is and **stop**. That file is the backlog; the skill's rules apply to it, keeping its
  name, its layout and its existing ID prefix.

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
  the README **which of the two goes where**, so the next agent does not have to guess.

With no tracker found, continue without asking.

### 3. Create the backlog

`backlog/README.md` in the repository root — a few lines in the language the repo uses (its
commits, its README) on what the folder is, and the `<!-- last-id: BL-0 -->` marker at the end; the
skill holds the format. Nothing else: no ticket files, no empty examples.

Check that it is not ignored — `git check-ignore -v backlog/README.md`. A backlog a fresh clone
does not know about is just a private note. Projects that have the whole `.claude/` in
`.gitignore` are the usual cause; the folder belongs in the root, not in `.claude/`. If it comes
out ignored anyway, say so and offer an exception in `.gitignore`.

### 4. Write the convention into `CLAUDE.md`

If the project has its own `CLAUDE.md`, add a short paragraph: that tickets not being done now go
into `backlog/`, one file per ticket, that a ticket is picked up with `/feature:start BL-<n>`,
and — when step 2 found a tracker — what goes there instead. Without this paragraph the next agent will not see the
convention, and an empty backlog stays empty.

If the project has no `CLAUDE.md`, do not create one for this. Say so in one line.

### 5. Offer to fill it

The backlog's point is that things land in it. Ask whether to file the first tickets right away —
from what is already known about the project (findings from this conversation, `TODO`/`FIXME`
comments in the code, something the user has waved off as "later"). If they agree, each ticket
goes through `/feature:backlog-add`, one at a time.

**Do not commit.** Say in two lines what you created, and that from now on findings outside the
current task will be offered for the backlog.

## Converting an existing `BACKLOG.md`

Only when the project has `BACKLOG.md` and the user wants the conversion. It is a decision per
project: the old format keeps working, and a project that stays on it loses nothing.

1. **Say what it changes**, in two lines: one file per ticket in `backlog/`, closed tickets stay
   where they are with `status: closed`, so branches that file or close tickets merge without a
   conflict in the backlog; `BACKLOG.md` and `BACKLOG.done.md` go away.
2. **Run it dry** — it writes nothing:

   ```sh
   python3 "${CLAUDE_PLUGIN_ROOT}/tools/backlog_convert.py" <repository root>
   ```

   `REFUSED: …` names what it does not understand — a priority heading, a ticket heading, a
   number used twice. Say it, propose the smallest fix of the **old** file (rename the heading,
   renumber the duplicate) and make it only with the user's approval, then run it dry again.
   Never change the text of a ticket to get it through.
3. **Ask** (`AskUserQuestion`): the summary from the dry run — how many tickets, the text that
   belongs to no ticket, the branches it lists — and two options, convert or leave it as it is.
   Leaving it is a full answer: stop there.
4. **Convert** — the same command with `--write`. It writes `backlog/`, removes the two old
   files, and commits nothing.
5. **Finish the README.** Rewrite its description in the language of the repo, keep the marker
   line exactly as written. Of the text the dry run printed as belonging to no ticket, carry into
   the README what still holds — which work goes to a tracker, links to plans — and leave out what
   only described the old file (priority by section order, moving to `BACKLOG.done.md`).
6. **Fix the mentions.** Look for `BACKLOG.md` and `BACKLOG.done.md` in the project's `CLAUDE.md`
   (and `AGENTS.md`); propose the rewrite to `backlog/` and make it with the user's approval —
   otherwise the next agent is sent to a file that no longer exists.
7. **Check** that `backlog/` is not ignored (`git check-ignore -v backlog/README.md`).
8. **Branches it listed** have tickets that are not in the converted backlog; merging them will
   meet a delete/modify conflict over `BACKLOG.md`. Name them and point at *After a conversion*
   in the skill — that is how those tickets get carried over.

**Do not commit.** Recommend committing the conversion on its own, before other work, so every
branch meets it as one change.
