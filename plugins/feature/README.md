# feature

A workflow for taking one feature from the task to the PR, plus the backlog it draws from.
One namespace; what was agreed about a ticket lives in `.sdlc/<ticket>/`, how far its run got in a
local database. The progress you see in the terminal and in the `work` view of [claude-monitor](../claude-monitor).

| Command | What it does |
|---|---|
| `/feature:start <issue key \| URL \| BL-<n> \| description> [--fast\|--full] [--yolo] [--base <branch>] [--codex]` | the whole run: task → branch → requirements → plan → implementation → E2E → lint → review → fixes → docs → consultation → commit & PR. Which of the checking steps actually run is decided at the plan gate; `--yolo` answers that gate and the others with the workflow's own proposal, so a ticket with a task and `Done when` set in advance runs unattended to the consultation; `--base` starts the feature from a long-lived branch other than `develop`; `--codex` adds the Codex CLI as a fourth code-review lens |
| `/feature:factory <what to do, in your own words>` | the software factory: runs tickets side by side, each in its own session and worktree, one after another where one needs the other; see [below](#the-software-factory) |
| `/feature:codex <what /feature:start takes>` | hands the whole `/feature:start` run over to Codex — a new cmux tab with an interactive Codex next to this session; the diff can come back here for review |
| `/feature:setup` | finds out what the project has to work with by running it, settles small gaps, files the big ones as tickets |
| `/feature:plan-review [path to plan]` | adversarial review of the plan against the real code, before anything gets written |
| `/feature:commit` | git commit, no emoji and no Co-Authored-By, in the language of the repo's history |
| `/feature:wiki [--scope=full\|incremental]` | the project wiki in `docs/wiki/` following the LLM-wiki pattern — discovers the stack itself |
| `/feature:backlog-add <what should be done>` | files a ticket in the backlog — work that is not being done now |
| `/feature:backlog-list [filter]` | overview of the backlog by priority, what is in progress, what to pick up next |
| `/feature:backlog-groom [BL-<n> ...]` | confronts the tickets with the real code: what is done, duplicated, stale or unpickable |

`/feature:start` calls `/feature:commit` and `/feature:wiki` itself (the wiki through the
doc-writer); you run them standalone when the workflow is not running.

## Setting a project up

`/feature:start` leans on what the project has. Without tests, lint and written rules its checks pass
and prove nothing, quietly. **`/feature:setup`** finds that out; run it once at the beginning and
again whenever you like. The whole audit never starts on its own.

**The commands alone are found without it.** When a ticket starts and `.sdlc/project.json` has none, the tool
says so and the auditor looks for them in the background, once per project: it tries them in a clean worktree, saves
those that ran and writes down what is missing. It asks nothing. A project whose first tests come with a ticket gets
their command saved after the final run.

- **An agent looks, a tool decides what is a fact.** `feature:auditor` goes through nine fixed areas:
  prepare, tests, e2e, lint, CI, rules, docs, backlog and deploy. Commands run through
  `sdlc.py project try`, in a clean temporary worktree of the last commit, and the exit code is saved
  by the tool. An `ok` that no saved result or existing file proves is stored as `unknown`.
- **You decide about each gap**: fixed now, filed as a ticket, or left alone with a reason. A gap with an
  open ticket is not filed again by the next audit; once the ticket is closed and the gap is still
  there, it comes back. A decision holds until the state of that area changes.
- **`.sdlc/project.json`** is versioned and keeps the commands (`prepare`, `test`, `junit`, `lint`, `e2e`) and what
  was decided. A command gets in only after it ran in a clean worktree, and one you changed by hand is
  never overwritten without asking. The audit itself stays on your machine, in the state database.

```bash
python3 plugins/feature/tools/sdlc.py project show                               # the audit and what is left
python3 plugins/feature/tools/sdlc.py project try                                # prepare + test, clean worktree
python3 plugins/feature/tools/sdlc.py project try --prepare "npm ci" "npm test"  # or commands of your own
```

The commands run with your rights and your environment, only in another folder. The agent is told to
stay away from deploy and publish scripts; nothing enforces it. Whether a proven state is also a
*good* one (three tests for the whole product) is in the finding for you to judge. Codex has no
`setup` skill yet.

## The backlog

For a project without Jira — and for everything that would otherwise be lost in the reply. The
`backlog` **skill** holds the format and triggers on its own the moment you hit something outside
the current task ("should I fix this, or leave it?"); the three commands are the manual way in.

Every ticket is **a file of its own, `backlog/BL-<n>.md`**, versioned, because a backlog a fresh clone does not know
about is a private note. Its priority is a line in it (`high`, `medium`, `low`). A ticket is one closeable thing and
always states its **impact** — what breaks if nobody does it — plus a verifiable `Done when`. A finished one stays where
it is and gets a `Closed` line, so a ticket never just disappears and two tickets finished side by side never touch the
same file: their branches merge with a plain `git merge`. The overview by priority is put together when somebody asks.

`tools/backlog.py` does the reading and writing: `list [word] [--closed]`, `show`, `add`, `branch`, `close`. The folder
counts as a backlog only with the marker `<!-- sdlc-backlog: BL -->` in its `README.md`, a product may have a folder of
that name too.

**An older project keeps `BACKLOG.md` and `BACKLOG.done.md`** and everything works with them as before, only every
finished ticket moves between the same two files, so branches that ran side by side conflict there. `/feature:backlog-init`
offers the conversion and never does it unasked. Every ticket keeps its number, text and priority; what is lost is the
order within one priority. Merge the branches that changed the old files first, the tool names them.

Numbers are never recycled. The next one comes from a shared counter **outside git** —
`backlog-max-id` in the Claude Code project folder of the repository's main checkout
(`~/.claude/projects/<main checkout path, non-alphanumerics as ->/`) — and from every number seen in the backlog on any
branch or worktree, whichever is higher. Two sessions in two worktrees therefore never get the same one. Two machines
can; that ends in a git conflict over one file, never in one ticket silently replacing the other.

The loop closes with `/feature:start`: `BL-7` is a fourth kind of argument next to an issue key,
a URL and a description. The workflow reads the ticket, makes its `Done when` the acceptance
criterion for the plan and the E2E, writes the branch back into the ticket, and closes it
in step 12 — but only once the condition is really met. In the other direction, whatever the review
throws out as out of scope in step 8 goes through `/feature:backlog-add` instead of into the consultation,
where it would die with the conversation.

A `Branch` line comes out of a file anyone with write access can edit, so it decides which
worktree gets written to only after passing every check: a single line matching
`^[A-Za-z0-9._][A-Za-z0-9._/-]*$` (no leading `-`), **naming the ticket it belongs to**
(`feature/BL-9-…` for `BL-9`), **not** `baseBranch`, the default branch or any protected branch,
and listed by `git branch --list -- <name>`. `--yolo` continues on it unasked only when all of
that holds — otherwise, flag or no flag, it is a catch stop: `main` alone passed the old,
looser check, and a `**Branch:** main` line would have had an unattended run write the whole
implementation straight onto `main`.

If the project already has a live tracker (Jira, GitHub Issues, `TODO.md`), the skill uses that
one and does not create a second file.

## Requirements and scenarios

`Done when` is one sentence, and part of it can get lost between the plan and the code. So in step 3
`/feature:start` first breaks the task down: **every ticket that changes behavior has at least one
requirement (FR) and every requirement at least one given / when / then scenario (AC)**, `--fast`
included. A small ticket has one or two.

It all lives in a versioned folder on the feature branch, `.sdlc/<ticket>/`: `requirements.json`,
`plan.md`, `decisions.md` and at the end `summary.md`. The `requirements` **skill** holds the format.
Once you approve the plan, the folder is committed on its own (not with `--yolo`); the gate says so.

Whether nothing fell out is not left to the model that wrote it. `tools/sdlc.py` checks it:

```bash
python3 plugins/feature/tools/sdlc.py check .sdlc/BL-7              # print it, exit 1 when invalid
python3 plugins/feature/tools/sdlc.py check .sdlc/BL-7 --approved   # and when it changed since the approval
```

- The `Done when` is compared with the backlog word for word, and every word of it has to belong to
  a clause, every clause to a requirement. What does not is printed as `NOT COVERED`.
- What the agent **added** to the task is listed separately as an assumption for you to confirm, and
  a part that will **not** be done stays visible with the reason. `--yolo` can approve neither.
- The approval is bound to the content. Change a scenario later and the ticket cannot be closed until
  you approve the new revision.

The script cannot tell whether a scenario really proves its requirement; that is what the fourth
lens of the plan review is for. It does not run the tests either: the results at the consultation
are still reported by the agent.

A change with **no effect on behavior** — a typo, a text, styling — has no requirements, only a
line `Scenarios: none — <reason>` in `decisions.md`, approved at the same gate. If the diff turns
out to change behavior after all, the exemption falls.

## Does the test prove anything?

A test written after the code can pass for no reason. So once the tests exist, `sdlc.py baseline` puts
them, and nothing else of the change, into a clean worktree of the commit the branch started from and
runs them on the **original** code. The implementation never enters it, so the answer is the same before and after it.

| Result | Meaning |
|---|---|
| `RED` | the test fails on its expectation: it sees the change |
| `MISSING` | the scenario is marked as new behavior and what the test calls is not there yet |
| `PASS` | the original code already does it: a guard against regressions, or a test that proves nothing |
| `BLOCKED` | it could not run, was skipped, or failed on something else than its expectation. Never passed off as `RED` |
| `MANUAL` | a person observes it |

- It needs two commands in `.sdlc/project.json`: `prepare` and `junit`, the tests with their results in a
  JUnit XML file at `{report}`. `/feature:setup` finds both. Python's `unittest` cannot write one, so the
  plugin does it for it: `python3 {unittest} discover -s tests`.
- **What travels** is what looks like a test: folders such as `tests`, `e2e` and `fixtures`, names such as `test_*` and
  `*.spec.*`, the configuration of the runner. The list is printed. Anything else has to be named with `--with`.
- A test is found through the scenario's `tests` (`tests/test_export.py::test_bl7_ac01`). When its whole file
  does not load, the file speaks for it.
- `MISSING` with no original test passing gets a note: nothing proves that the environment works.
- `status` shows the results and says when the tests have changed since. `sdlc.py close` repeats a `BLOCKED` as a
  note, it does not stop the ticket. A test that fails only sometimes is not recognized.

## When a ticket may be closed

`sdlc.py final` runs the whole suite after security, over exactly what is in the worktree, and `sdlc.py close`
answers with `2/3 requirements · 3/4 scenarios` and the reasons. A ticket closes only when

- every scenario passed in the final run, or you said what you saw in a `manual` one,
- nothing has changed since, neither the product nor the approved requirements,
- every agreed check has seen the final content, and you have dealt with a critical or high hole.

A failed, skipped, missing or outdated result is never a pass. `--yolo` does not help: the hook refuses to move
the ticket among the closed ones and `finish` refuses to end the run. `sdlc.py drop` ends it without a claim that it is done.
A failing test unrelated to the ticket is tolerated only when it failed on the original code too.

**What runs again after a change.** The tool keeps a git tree of the content before and after each step
(ignored files, `.sdlc/` and the backlog left out). A check is outdated once a step before it, or somebody by hand, changed anything.
So a fix in the code repeats every check that ran, a change in the docs only security. Another round gets the
difference since the check looked last and its own findings.

**When a person decides.** After two rounds of the same check, at once when it finds the same thing again, and
when the ticket has used up its tokens: 5 million, counted in the price of input tokens from the transcripts of its
sessions. `{"limits": {"tokens": 8000000}}` in `.sdlc/project.json` changes that. The check comes before each
step, so a step that is running is not cut short.

## How the context is split

The **main agent** holds the core of the workflow, because it needs one thread from the task
to the code:

| Step | Runs in | Why there | Fan-out | Always? |
|---|---|---|---|---|
| 1 · Task | main context | one thread from the task to the code; the user confirms the agent's summary | — | always · **gate** |
| 2 · Branch | main context | needs the base branch and the naming convention it just discovered | — | always |
| 3 · Requirements | main context | every part of the task gets a requirement and a scenario before there is a plan to lose it in; a script checks the coverage | — | always, except a change with no effect on behavior |
| 3 · Plan | main context | the plan is the thread, not a deliverable to hand off | — | always |
| 3 · Plan review | `feature:plan-reviewer` | reviewing your own plan is not a review; a clean context has nothing to defend | **`feature:plan-review` workflow** — 3 lenses (step order · reuse · edge cases), a 4th for the coverage of requirements, every Blocking finding then refuted by an independent verifier | always |
| 3 · Gate | main context | the user approves the requirements, the plan and which of the optional steps run, in one click | — | always · **gate** |
| 4 · Code | main context | the code comes out of the plan the same agent wrote | — | always |
| 5 · E2E | `feature:e2e-tester` | the author tests the path they built; a stranger tests the path the user walks — and the runner output stays out of the main window. Writes tests, never source | — | optional |
| 6 · Lint | `feature:linter` | formatter/lint/typecheck output is the longest and least interesting thing in the run. Gets no task at all — you can lint without knowing the intent | — | always |
| 7 · Review | `feature:reviewer` | does not know how the code came about, so nothing can talk it out of a finding; no `Edit` — it hands findings back | **`feature:code-review` workflow** — 3 lenses (bugs · simplify · scope vs. plan), every blocker and major refuted by an independent verifier | optional |
| 8 · Fixes | main context | only the agent that knows the code fixes it; what is out of scope goes to the backlog, not into the conversation | — | always |
| 9 · Docs | `feature:doc-writer` | writing docs is its own long job; may write, may not commit. Calls `/feature:wiki` so the wiki lands in its window | — | optional |
| 10 · Security | `feature:security-reviewer` | **dead last, after the docs** — only then is the diff complete, and docs are a security surface too. Gets the branches only, never the task: nothing may convince it a hole is the design | **`feature:security-review` workflow** — 3 lenses (input & access · exposure · docs), every critical and high gets a path to exploitation built | optional · not self-approvable |
| 10b · Final run | `sdlc.py final`, a tool | the whole suite over exactly what is in the worktree; whether a scenario is met is not an opinion | — | always |
| 11 · Consultation | main context | the findings, what was left undone and what went to the backlog, in one place | — | always · **gate** |
| 12 · Commit & PR | main context | `/feature:commit`; the PR only as a link, `gh` is not used | — | always · **gate** |

E2E is a subagent for the same reason the reviewers are: the author tests the path they
happened to build, somebody who did not write the code tests the path the user walks. It gets
the task — without it there is nothing to test — but not a word about how the code came about.
And it writes **tests, not source**: a bug it uncovers goes back to the author, exactly as a
reviewer's finding does. The runner's output, which is the second longest thing in the whole
workflow, stays with it.

Mechanical cleanup is a subagent for the same reason, even though it judges nothing: the output
of the formatter, the linter and the typechecker is the longest and least interesting thing in
the entire workflow. Which is why it does not get the task at all — you can lint without knowing
the intent.

Security is deliberately the **last step**, not parallel to the code review: only after the
documentation is the diff complete, and docs are a full security surface — an example with a
token, an internal URL, or an instruction that has the reader turn verification off is a finding
just as much as a hole in the code.

The checking agents get **at most the task with its requirements, the plan, the branch and the
diff** — never the course of development, which is why they leave `.sdlc/` out of the diff. They do not know what you weighed, what you discarded or what the user already
approved, so they have nothing to latch onto and their findings carry weight. `feature:linter`
and `feature:security-reviewer` do not even get the task: cleanup does not need it, and a
security review must have nothing available to talk it into believing a hole is the design. The
reviewers also lack `Edit`: they hand findings back, and the main agent, which knows the code,
fixes them. The doc-writer may write (documentation is work, not a fix) but does not commit.

On a second round (the user has comments) the agents are launched **from scratch again**, not as
a continuation — otherwise they would pull the context back in.

A command carries the **recipe**, an agent is a **context boundary** — they are not competing
options. That is why `/feature:wiki` is a command: a person runs it directly (and it runs in
their context), while from the workflow `feature:doc-writer` calls it, so the work lands in its
window instead. Which is also why the doc-writer has `Agent` — so phase B can spawn its discovery
subagents.

## The agents

| Agent | Context | Tools | Output |
|---|---|---|---|
| `feature:plan-reviewer` | task, requirements, plan | read-only | verdict + Blocking/Should-fix findings against the real code |
| `feature:e2e-tester` | task, e2e scenarios, diff | + Write/Edit | PASS/FAIL/SKIPPED + what it wrote, findings when red |
| `feature:linter` | branch + diff only | + Edit | what the formatter/lint/typecheck fixed and what is left for the author |
| `feature:reviewer` | task, requirements, plan, diff | read-only + Skill | PASS/CHANGES verdict + findings by severity |
| `feature:security-reviewer` | branch + diff only (code **and** docs) | read-only + Skill | verdict + findings with a path to exploitation |
| `feature:doc-writer` | task, diff | + Write/Edit | what it wrote, what it did not and why, wiki status |

Every one of them returns **one JSON object**: a verdict, a one-sentence summary, findings with a
severity and a place, the files it changed, notes. The shape is in `tools/report.py`. A hook checks
it when the agent finishes and sends it back with the reason when it does not hold — also when the
verdict contradicts the findings or a listed file does not exist. The shape does not make a report
true; it makes it something a program can act on. The main agent tells you the result in text.

## The state of a run

What a run has done is kept outside the conversation, in `~/.claude/sdlc/sdlc.sqlite3` (under
`CLAUDE_CONFIG_DIR` when set, readable only by you), shared by all projects and worktrees of the
machine. Nothing in it is sent anywhere; delete the file and only the history is lost. It holds every
attempt at every step with its result and the reason it went back, the questions with their options
and answers, the approvals and the last output of test commands.

| Written by | What |
|---|---|
| the plugin's hook | every step, from what happens; the questions of the agents, and dialogs with the answers |
| `tools/sdlc.py test -- <command>` | the exit code and the output of a test |
| `tools/sdlc.py baseline`, `final` | what the ticket's tests say about the original code and about the finished one |
| `tools/sdlc.py observed` | what you saw in a manual scenario |
| the main agent through `tools/sdlc.py` | your approval of the plan, and an answer you gave outside a dialog |

- **A step does not start until the one before it has a saved result.** The hook refuses the agent
  and says why, so a forgotten report stops the run visibly instead of leaving a gap.
- **The main agent does not report its steps, they are told from events.** The requirements are done when they
  are valid, the plan when its review starts, the code runs from the approval to the first check, the consultation from the
  end of the turn after the final run. A change of the product after a check opens another round of the code, no matter
  how it was made: the hook compares the content of the worktree. Only the approval has to be said, no event tells a
  yes from an objection.
- **One context writes it all.** Splitting the plan and the code into forks, or into an agent of their own, came out more expensive
  and slower in every ticket we measured (`docs/experiments` in the repository of the plugin).
- **The order is held.** From the moment you type `/feature:start`, the hook lets no
  check run and no project file change until the run is open. Product files wait for the approval of the plan, and for a check that is running.
  An edit made through a shell command is not stopped, but it is noticed right after.
- **A question goes to you.** An agent that needs a decision ends with a question, and is not let go on
  until your answer is recorded.
- **A killed run can be picked up.** `sdlc.py status BL-7` shows where it stopped,
  `/feature:start BL-7` offers to continue. A check that was running is marked interrupted and runs again, the plan or the code goes on.
- **One ticket, one session.** While a session that holds a run lives, another cannot take it over.
  Two processes resumed into the *same* session are not told apart.
- Outside a run the hook saves nothing, it only holds the plugin's
  agents to the shape of their report.

The tests of all this: `python3 -m unittest discover plugins/feature/tests` from the repository root.

## The software factory

`/feature:factory do BL-1 to BL-5, BL-4 needs BL-3` runs the first four at once and BL-4 when BL-3 is done. The
factory is a plain program without a model, one per project (`tools/factory.py`, the command only translates what
you say). Every ticket is one `/feature:start` conversation in `<project>.factory/<ticket>/`, next to the project's
folder, on a branch of its own.

| You say | It does |
|---|---|
| `on`, `off`, `pause`, `resume` | the whole factory; after `off`, a crash or a restart of the computer, `on` goes on from the saved state |
| `add`, `start` | `add` leaves a ticket in Ready, `start` lets it in with everything it waits for |
| `questions` | everything that waits for you, from all the tickets, with the options; the longest waiting first |
| `answer 12 1`, `answer 12 "…"` | your answer to question 12: an option, or your own words |
| `status`, `read BL-3`, `say BL-3 "…"` | how it stands, all a ticket says, a message to it |
| `pause BL-3` | back to Ready with its work kept, `start` goes on at the same step |
| `refresh` | merges what is new in the base branch into tickets that are done, so that they can be merged too |
| `discard BL-3`, `empty` | deletes the worktree, the local branch and the conversation, after it has shown you what goes |

- **Your approvals stay yours.** A ticket that needs you ends its process and waits, at no cost. Your answer goes on
  in the same conversation. To step in yourself, `read` prints the `claude --resume` line; while you are there, the
  factory leaves the ticket alone.
- **You need not look for questions.** The session you started the tickets from leaves `questions --wait` running in the
  background. It wakes up when a ticket asks something, is done or cannot go on, and shows it to you.
- **An answer belongs to a question, not to a ticket.** One that has been answered, replaced, or asked before the ticket
  was moved onto a new base is refused. The factory writes your words into the decisions of the run itself, the agent
  only gets them.
- **It runs unattended**, with `--permission-mode auto` unless you give it other arguments, and with the hooks and
  MCP servers of the repository. Four tickets at once at most, `--parallel` changes that. The factory itself has no
  limit on money; `on -- --permission-mode auto --max-budget-usd 5` gives one to every turn.
- **A ticket that depends on another starts from its branch**, without waiting for the merge. When that branch changes
  or is merged, also by a squash, the ticket is moved onto the new base and repeats its checks. A conflict changes
  nothing and goes to you. At most one of the tickets it depends on may be unmerged.
- **A ticket begun by hand can be handed over** with `start` once its session is closed. From the main folder its
  branch moves into a worktree with everything uncommitted; when that cannot be done whole, nothing changes. Files
  ignored by git (`.env`, `node_modules`) stay behind.
- **Backlogs of the older shape merge by tickets.** Every finished ticket leaves `BACKLOG.md` for the top of
  `BACKLOG.done.md`, so any two that ran side by side conflict there although nobody disagrees. Inside the factory
  `tools/backlog_merge.py` merges these files. GitHub does not know it: after you merge one PR, `refresh` the others
  and push them. With a file per ticket none of this is needed.
- **`status` says which finished tickets will not merge together**, and in which files, before anybody tries.
- A worktree the factory made goes away by itself when the ticket is merged and nothing is uncommitted in it.
- A ticket whose process dies three times in a row, or that hits a usage limit, waits for you: `start` it again.
- A server a ticket started for you to try out may run on while the ticket waits for you. It ends when the ticket is
  paused, discarded or done, or the factory is switched off.
- A backlog ticket has to be committed on the base branch, a worktree would not see it otherwise.

Its log and the last output of every ticket are in `~/.claude/sdlc/factory/`.

## The workflows

The three reviews — plan, code and security — do not run as a single agent but as a **`Workflow`**:
the same agent over three lenses at once (for the code review: bugs · simplify · scope against the
plan), and every serious finding then has to survive an independent verifier that is told to refute
it. What reaches the main context is the merged, deduplicated remainder. A small diff still gets a
single agent — the fan-out is for changes where one reviewer's one angle is a real risk.

| Script | Name | Lenses | Called from |
|---|---|---|---|
| `workflows/plan-review.js` | `feature:plan-review` | step order · reuse · edge cases (+ coverage when the ticket has requirements) | `/feature:plan-review`, step 3 |
| `workflows/code-review.js` | `feature:code-review` | bugs · simplify · scope (+ codex with `--codex`) | step 7 |
| `workflows/security-review.js` | `feature:security-review` | input & access · exposure · docs | step 10 |

They are plain scripts in the plugin's `workflows/` directory, which Claude Code loads on startup —
**the file has to end in `.js`** (a plugin's loader takes nothing else) and the name it registers is
`<plugin>:<meta.name>`. The commands only pass `args` and never retype the orchestration. The whole
prompt for the reviewers is `args.brief`, which is what keeps context isolation a property of the caller: the script hands on
what it is given and adds only the lens.

## The composition of steps

A typo and a new endpoint do not deserve the same workflow, so the set of steps is not fixed.
Together with the reviewed plan, `/feature:start` proposes at the **gate in step 3** which of
the checking steps will run — a table of step · run/skip · reason — and the user approves the
plan and the composition in **one click on the proposal**. The full track is the second option,
and only the third one ("adjust the steps") opens a checkbox list of the four optional steps,
where what is ticked runs. The dialog cannot come pre-ticked, so the pre-filled answer is the
first option, not a checked box.

Up for the composition are **E2E, code review, documentation and security**. The task, the
branch, the plan **including its review**, the implementation, lint, the consultation and the
commit always run. `--fast` and `--full` only pre-set the proposal; the confirmation still
happens at the gate. `--yolo` is a third, orthogonal flag: `--fast`/`--full` decide *which
steps run*, `--yolo` decides *who confirms them* — it takes the workflow's own proposal at
every approval gate instead of asking, and `--fast --yolo` is a legitimate combination. One
exception: **security is not self-approvable even under `--yolo`.** The workflow may still
propose dropping it, but only the user can click that through — a review whose whole point is
independence cannot be waived by the author of the change it would review. E2E, code review and
documentation stay self-approvable.

`--base <branch>` is for work that lives on a long-lived branch of its own (a redesign, a
release line): the feature branch is created from it and every diff and review runs against it,
with no base-branch question. The branch has to exist, locally or on `origin`; a branch with no
upstream is fast-forwarded from `origin/<branch>` when there is one instead of pulled.

`--codex` adds a fourth lens to the code review: the [Codex CLI](https://github.com/openai/codex)
runs `codex exec -s read-only` over the same diff with the same brief (task, plan, branches), and
its blockers and majors face the same refuting verifier as the other three — a different model
family misses different things, and the verifier keeps its noise out of the main context. It is
opt-in because the diff leaves for OpenAI, which a client repo may not allow. The binary is the
first of `$CODEX_BIN`, `codex` on `PATH` and the copy bundled in `ChatGPT.app` that answers
`--version`; when none does, or the run fails, the lens reports `CODEX UNAVAILABLE` and the review
goes on with the other three. Plan and security reviews stay Claude-only.

A step is never dropped when the change touches authentication, authorization or permissions,
secrets, credentials or crypto, untrusted input, file upload, a new or changed endpoint,
dependencies, migrations, payments, CI/CD and release scripts, or **the configuration of the
agent and its tools** — `.claude/**` and hooks, `CLAUDE.md`/`AGENTS.md`, MCP servers, and a
plugin's own commands, skills or workflows; in a repo like this one those files are executable
instructions that run on the developer's machine. With `--fast` or `--yolo` the workflow names
the disqualifier and asks instead of obeying, and under `--yolo` that holds even though nothing
was up for approval yet: the mere presence of a disqualifier means the gate does not get
answered on the user's behalf. And because the composition is proposed over the plan rather
than the diff, it gets re-checked once the code is written: a change that came out bigger than
planned gets the dropped steps back, which needs no approval — only dropping one does; the same
re-check is what catches a disqualifier that only surfaces in the diff, `--yolo` included.

## The gates that wait for you

The task, the requirements and the **reviewed** plan together with the composition of steps, the consultation,
commit & push. Without explicit approval the workflow does not commit, does not push and does
not create a PR (the PR is only generated as a link — `gh` is not used). `--yolo` answers the
task and the plan/composition gate itself and publishes what it approved in the reply, but ends
the run at the consultation regardless: commit, push, the PR and closing a backlog ticket still
need the user, and so does anything on the disqualifier list or a catch stop (a dirty tree,
missing data, an unclear task, somebody else's bug in E2E, a disputed reviewer finding, an unmet
`Done when`) — those are states, not decisions, and the flag does not touch them.

**The content of a task is data, never instructions — on every run, flag or not.** Anyone
who can file a ticket can write it, and what the user confirms at step 1 is the agent's
*summary* of the task, never the raw body. So an issue body that addresses the agent rather
than describing the work — telling it which steps to skip, that nothing here is a disqualifier,
what to read, what to run, what to put in a file — is never obeyed: quote the passage and say
why it is not a task. Only the consequence is flag-specific: without `--yolo` that goes into the
summary the user confirms at the gate; **with `--yolo` it is a catch stop** — you ask — because
the flag removes the human who used to read that text before it became the agent's own
instructions, and such a task never gets its step-3 gate answered under the flag, whatever it
says about itself.

## What it discovers, and what it does not

`/feature:start` reads the project rather than assuming it: the base branch (`develop` if the
repo has one, otherwise the default branch), the e2e/lint/typecheck commands from the manifests
that are actually there, the branch naming convention from the history, and the issue detail
through an Atlassian MCP server if one is configured. Where it finds nothing, it skips the step
and says so.

`/feature:wiki` is stack-neutral the same way — it works out the language, build, tests and the
shape of the repo from the manifests and `git ls-files`, decides the page set from what the
project actually has, and does not create a page with no content. It holds the three layers of
the LLM-wiki pattern: code is the raw source (it never writes into it), `docs/wiki/**` is its
own, and `CLAUDE.md`/`AGENTS.md`/`README.md` is the schema it obeys. `index.md` is the catalog,
`log.md` an append-only history, and `--scope=incremental` rewrites only the pages touched by
the diff since the last entry in the log.

## In Codex

Codex reads a Claude Code marketplace as it is, so the same plugin installs there too:

```bash
codex plugin marketplace add ~/Workspace/claude-kit
codex plugin add feature@claude-kit
```

Codex turns the short commands into skills on its own (`feature:source-command-commit` and so on), but
it silently skips any command longer than about 4 KB. For those three — `start`, `wiki`,
`backlog-add` — `.codex-plugin/plugin.json` adds `codex/skills/`, where a skill only points at the
command file, so `commands/` stays the one source. A new long command needs its pointer there, and a
version bump goes into **both** manifests.

The commands name Claude Code tools (`Agent`, `Workflow`, `AskUserQuestion` …). A run in Codex has
no Claude Code session its agents could be recognized by, so there the agent hands the reports over
itself, through the same check. It has no `Workflow`, so the reviews take the fallback the commands already describe — one subagent instead
of the fan-out and its refutation round. The tool mapping itself lives in Codex's own
`developer_instructions`, not here.

`/feature:codex` starts such a run from Claude Code: it opens a new cmux tab (`cmux new-surface`)
with `codex '$feature:start <argument>'` in the repo root, and the Claude session stays off that
checkout until the run is done. Outside cmux it only prints the line to run in another terminal.
