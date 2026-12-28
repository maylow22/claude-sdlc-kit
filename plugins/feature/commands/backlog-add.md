---
description: Files a ticket in the project backlog — work that is not being done now
argument-hint: <what should be done | nothing = take it from the conversation>
---

File a ticket in the project's backlog. Follow the format and the rules of the **`backlog`
skill** — it is the single source of truth for what a ticket says. Load it before writing anything.
`backlog.py` stands for `python3 "${CLAUDE_PLUGIN_ROOT}/tools/backlog.py"`, run inside the repository.

## What goes into the ticket

- **With an argument** — that is the subject. Do not extend it with anything the user did not
  say.
- **Without an argument** — take the subject from what was just discussed: the finding you hit,
  the thing the user waved off as "later", what a reviewer marked as out of scope. Name it in
  one sentence and **have it confirmed** before writing. If there is nothing in the conversation
  to reach for, ask what to file — do not invent a ticket.

## Steps

1. **Look at what is there: `backlog.py list`.** When it says that the
   project has none, **do not create one** — say the ticket in one sentence the way you would have written it,
   point at `/feature:backlog-init`, and stop. Setting a backlog up is the user's decision, and so is the conversion of an
   old `BACKLOG.md` when it asks for one. If the project has a
   different live tracker (Jira, GitHub Issues, a `TODO.md` of its own shape), use that one and say so.
2. **Check for a duplicate.** `backlog.py list <word>` searches the whole text of the tickets. If the item is
   already there, **extend that ticket** — a second one about the same thing turns a backlog into noise.
3. **Verify the claim against the code** before describing an impact. A ticket built on an
   assumption about code you did not open wastes the time of whoever picks it up.
4. **Write it**, the text on the standard input:

   ```sh
   backlog.py add --title "Monitor: switch polling to SSE" --priority medium --area "performance · plugins/claude-monitor" <<'TICKET'
   What breaks if nobody does it.

   ## Done when

   a condition that can be verified
   TICKET
   ```

   The title says what is wrong or missing. The text has the **impact** and a verifiable condition; its heading
   `## Done when` is the same in every language, the tool refuses a ticket without it. Add a trap you know of as
   `**Watch out:** …`. The priority follows the impact: `high`, `medium`, `low`. The number is taken by the tool, from a
   counter all worktrees share and from every branch. When it prints `SHARED COUNTER NOT WRITTEN`, tell the user in one
   sentence.
5. **Do not commit.** Tell the user in two lines what you filed and where it landed — the ticket
   is a change to the working tree like any other and it is theirs to commit. If the tree is on a
   feature branch mid-workflow, say that the file will show up in that diff.

## Rules

- Whatever `/feature:backlog-add` gets asked for it files — but if it is genuinely a two-minute fix and
  the user is standing right there, say so in one sentence. They may want it now rather than in
  the backlog.
- **Never set the backlog up.** That belongs to `/feature:backlog-init` alone.
- **Never** file what is part of the current task instead of doing it.
- Touch no ticket other than the one you are filing (or extending).
