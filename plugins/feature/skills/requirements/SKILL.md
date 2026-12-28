---
name: requirements
description: "The format of a ticket's folder .sdlc/<ticket>/ and how a task is broken down into requirements (FR) and acceptance scenarios (AC) in requirements.json. Use in step 3 of /feature:start, when an approved requirement or scenario has to change, and whenever a file under .sdlc/ is to be read or written."
metadata:
  version: 1.0.0
---

# Requirements of a ticket

`Done when` is one sentence, and part of it can get lost between the plan and the code without
anyone noticing. So before the plan is written, the task is broken down into requirements and
scenarios, and a script checks that nothing fell out.

**Every ticket that changes behavior has at least one requirement, and every requirement at least
one scenario** — a one-line fix and `--fast` included. A small ticket usually needs one or two.
When `Done when` is a single unambiguous condition, it *is* FR-01; do not inflate it.

## The ticket's folder

`.sdlc/<ticket>/` in the repository root, versioned, on the feature branch. `<ticket>` is the key
(`BL-7`, `IF-9`); a free-form task uses its branch slug.

| File | What it holds | Written |
|---|---|---|
| `requirements.json` | the task in clauses, requirements, scenarios, the approval | step 3 |
| `plan.md` | the reviewed and approved plan | step 3 |
| `decisions.md` | what was decided at the gates and in catch stops, one dated line each: the question, the answer, who answered (the user, or `--yolo`) | as it happens |
| `summary.md` | what was done, which steps ran and were dropped, what was left out | step 11 |

The backlog keeps its short `Done when`; tickets already in it need no change. The files are in
git, so nothing sensitive goes into them: from a Jira issue take what the work needs, not customer
data, names or internal addresses, and replace what you leave out with a neutral word.

## `requirements.json`

```json
{
  "schema": 1,
  "ticket": "BL-7",
  "title": "Export invoices to CSV",
  "source": {
    "kind": "backlog",
    "ref": "BL-7",
    "text": "invoices for a chosen period can be exported to CSV, only an administrator can do it"
  },
  "clauses": [
    { "id": "S-01", "kind": "done_when", "text": "invoices for a chosen period can be exported to CSV" },
    { "id": "S-02", "kind": "done_when", "text": "only an administrator can do it" }
  ],
  "assumptions": [
    { "id": "A-01", "text": "both the first and the last day belong to the period" }
  ],
  "requirements": [
    {
      "id": "FR-01",
      "text": "The export contains exactly the invoices of the chosen period",
      "from": ["S-01"],
      "scenarios": [
        {
          "id": "AC-01",
          "given": "invoices on the first day, on the last day and one day outside the period",
          "when": "an administrator exports the period",
          "then": "the CSV holds the first two and not the third",
          "from": ["A-01"],
          "check": { "level": "integration", "how": "API test comparing the exact set of IDs" },
          "new_behavior": true,
          "tests": []
        }
      ]
    },
    {
      "id": "FR-02",
      "text": "Nobody but an administrator gets the data",
      "from": ["S-02"],
      "scenarios": [
        {
          "id": "AC-02",
          "given": "a signed-in user without the administrator role",
          "when": "they call the export",
          "then": "they get 403 and no data",
          "check": { "level": "integration", "how": "API test of the status and the empty body" },
          "new_behavior": true,
          "tests": []
        }
      ]
    }
  ],
  "out_of_scope": []
}
```

- **`source.text`** is the text that has to be covered in full. `kind` is `backlog` · `issue` ·
  `text`. For a backlog ticket it is the whole `Done when`, word for word — the script compares it
  with the backlog (what stands under `## Done when`; `source.file` names the tracker file when it is not `backlog/`). For an issue it is its
  acceptance criteria; for a free-form task, or an issue without criteria, the description itself.
- **`clauses`** cut the task into single obligations. Those of kind `done_when` are verbatim quotes
  of `source.text` and together cover **every word** of it, conjunctions included. Obligations from
  elsewhere in the task are `task` or `watch_out`, in your own words.
- **`assumptions`** are what you added because the task does not say it. Never hide one inside a
  scenario — put it here and refer to it in `from`, so the user sees what they are confirming.
- **`requirements`** say what the product must do, not how to program it. `from` names the clauses
  or assumptions it stands on; a requirement with neither is something nobody asked for.
- **`scenarios`** are given / when / then with a result somebody can check. Look for the positive
  case, the boundary, and the negative one where it matters. `from` is only for an assumption that
  this one scenario stands on.
- **`check.level`** is `unit` · `integration` · `e2e` · `manual` — the lowest one that really
  verifies the result the user cares about. `manual` only when no automatic check makes sense, and
  then `how` is the procedure a human follows.
- **`new_behavior`** is `true` when the scenario needs something that does not exist yet (an
  endpoint, a module, a screen), `false` for a bug or behavior that must not break. It does not say
  whether the result changes: the test of a repaired bug fails on the old code and is still `false`.
- **`tests`** are filled in during the implementation, e.g. `tests/test_export.py::test_bl7_ac01`.
- **`out_of_scope`** — `[{ "clause": "S-02", "reason": "…" }]` — is the only way a clause may stay
  uncovered. It is part of the task that will not be done, so only the user approves it.
- **`approved`** is written by the script. Never write or edit it by hand.

IDs are unique within the ticket and never recycled or renumbered: tests and decisions refer to
them.

**An unclear outcome is a question for the user, not an assumption.** An assumption is a detail with
one sensible answer; if two readings would lead to different code, ask.

## The script

`tools/sdlc.py` in this plugin — `${CLAUDE_PLUGIN_ROOT}/tools/sdlc.py`; where that variable is not
filled in (Codex), `../../tools/sdlc.py` relative to this file. Run from the repository root:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/tools/sdlc.py" check .sdlc/BL-7              # print it, exit 1 when invalid
python3 "${CLAUDE_PLUGIN_ROOT}/tools/sdlc.py" check .sdlc/BL-7 --approved   # and when the current content is not approved
python3 "${CLAUDE_PLUGIN_ROOT}/tools/sdlc.py" approve .sdlc/BL-7 --by user  # after the user's answer, never before
```

- `check` prints the requirements, the assumptions and what is out of scope, then what is wrong.
  `NOT COVERED` is the part of the task that got lost. Fix the breakdown, never the quoted text.
  It guards the shape and the coverage — whether a scenario really proves its requirement is for the
  plan review to judge.
- `approve` records a revision bound to the content. **Any later change** to anything but `tests`
  invalidates it: show the user the diff, get their approval, run `approve` again.
- During a run `approve` also records the gate and, with `--skip <step>=<reason>`, the steps it
  dropped; that needs the plan review to be finished. The rest of the script is the state of the
  run, described in `/feature:start`; `--help` lists it.
- `--by yolo` is for a gate answered by `--yolo`. It leaves assumptions unconfirmed, and refuses an
  out-of-scope clause and any change of an approved scope. A refusal is a catch stop: ask the user,
  and never run `--by user` without their answer.

## A change without scenarios

A typo, a text, styling, a comment — a change with **no effect on behavior** gets no
`requirements.json`. Say so in `decisions.md` on a line of its own, exactly in this form:

```
Scenarios: none — <reason>
```

`check` then prints `NO SCENARIOS` and passes. It is proposed with the composition of steps and
approved at the same gate; it is a decision of its own, not a consequence of `--fast`. If the
finished diff does change behavior, the exemption falls: delete the line, write the requirements and
have them approved.
