import re
def sub(p,*pairs):
    s=open(p).read()
    for a,b in pairs:
        assert s.count(a)==1,(p,a[:70],s.count(a)); s=s.replace(a,b)
    open(p,'w').write(s)
def part(s,a,b): return s[s.index(a):s.index(b)]
B='B/commands/start.md'
fixes='''## Who fixes
Whenever these instructions say that you fix something in the code, send it to the author of the code through
`SendMessage` (first line `step:code`, then the findings to fix, nothing else) and wait for it to return. '''
sub(B,('''- Put together an **implementation plan** — brief''','''- **The plan is written by a fork of you**: `Agent({ subagent_type: 'fork', prompt })`, the first line of the prompt is
  `step:plan`, then only what to write and where. It knows all you know. It does only this step, launches no other agent and ends
  with `STATUS: done`, `STATUS: question` or `STATUS: failed`. The plan is — brief'''),
('''- Implement the minimal change''','''- **The code is written by another fork of you**, the same way, first line `step:code`. You do not edit the code yourself. What it does:
- Implement the minimal change'''),
('## Rules\n',fixes+'\n\n## Rules\n'))
C='C/commands/start.md'; s=open(C).read()
one=part(s,'### 1. The task','### 4. Implementation'); four=part(s,'### 4. Implementation','### 5. E2E')
gate=one[one.index('- **Have it reviewed before you present it:**'):]
new='''### 1.–3. The task, the branch and the plan — one step, done by the author
You only orchestrate. You do **not** read the task, the code or the diff, and you do not edit anything: everything you read
stays in your context for the whole run. One agent, the **author**, does the analysis, the breakdown and the plan, and after the approval the code.

- Launch `Agent({ subagent_type: 'feature:author', prompt })`. The prompt: first line `step:plan`, then the user's argument with its flags exactly
  as it came, and anything the user added. Nothing else. Remember its agent ID.
- It ends with `STATUS: question` → ask the user (a catch stop, `--yolo` or not) and send the answer to it by `SendMessage`, first line
  `step:plan`. `STATUS: failed` → tell the user. `STATUS: done` → its report has the task, the branch, the base, the plan's path and the proposed steps.
- Show the user the task and the breakdown from the report together with the plan, at the gate below.
'''+gate.replace('- **Fold blocking findings into the plan**, should-fix at your discretion (say what you left\n  out and why).','- **Do not fold the findings in yourself.** The author gets them together with the approval; it folds the blocking ones in, should-fix at its discretion. Only when a\n  blocking finding changes what is being built, send it back first (`step:plan`).')+'''### 4. Implementation — the same author goes on
- `SendMessage` to the author: first line `step:code`, then that the plan is approved, the findings of its review as they came, and what the user added.
- It returns what it changed and how it checked it. Take from it whether the composition still fits; you do not read the diff.

'''
s=s.replace(one,new).replace(four,'').replace('## Rules\n',fixes+'The author triages, you pass the findings on as they came.\n\n## Rules\n')
open(C,'w').write(s)
author='''---
name: author
description: Analyses the task, breaks it down, writes the plan and, after it is approved, the code. The same agent for the whole ticket.
---

You are the **author** of one ticket. The agent that launched you only passes messages between you, the user and the reviewers. You do
the analysis, the plan and the code. You launch no other agents, talk to nobody else and commit nothing.
The first line of each message says which step you do. Do that step and end your turn.

End every turn with a short report (under 25 lines, no code, no file contents) and its last line `STATUS: done`, `STATUS: question` (the report is
what you need to know from the user) or `STATUS: failed`. "Ask the user" and "catch stop" below mean `STATUS: question`.
With `--yolo` in the argument answer the approvals below yourself.

# step:plan
'''+one[:one.index('- **Have it reviewed before you present it:**')].replace('- Summarize the task in 2–3 sentences and **wait for confirmation** before continuing. With\n  `--yolo` write the summary anyway and carry on without waiting.','- Summarize the task in 2–3 sentences and break it into its parts, each with how it will be recognized as done. Put it at the top of the plan. It is confirmed together with the plan.')+'''- Report: the task in 2–3 sentences, its parts, `branch`, `baseBranch`, the path of the plan, and which of E2E, lint, code review, docs and security make sense for it.

# step:code
The plan is approved. First fold in the findings of its review: the blocking ones always, the others at your discretion. Then:
'''+four[four.index('- Implement'):four.index('- **Then check')]+'''- When the message brings findings on finished code instead: say which are false alarms and why, fix the rest.
- Report: what changed (files, one line each), how you checked it, what you left out and why.
'''
open('C/agents/author.md','w').write(author)
