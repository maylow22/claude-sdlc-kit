#!/usr/bin/env python3
"""The requirements of a ticket in `.sdlc/<ticket>/` and the state of its run.

    sdlc.py check   .sdlc/BL-7 [--approved]
    sdlc.py approve .sdlc/BL-7 --by user|yolo [--skip <step>=<reason> ...]

    sdlc.py start BL-7 --title "..." --base main [--flags "--fast"]
    sdlc.py status | resume BL-7 | drop BL-7 | finish
    sdlc.py step start consultation
    sdlc.py step end consultation --summary "..."
    sdlc.py step skip <step> --reason "..." | step interrupt <step>
    sdlc.py ask "..." [--option "..."] | answer "..."
    sdlc.py test [--scenario AC-01] -- <command>

    sdlc.py baseline [--with <file>]    (baseline.py)
    sdlc.py again <step>
    sdlc.py final | observed AC-03 pass "..." | close    (closing.py)
    sdlc.py project try | audit | show | set | link | decide    (project.py)

The state is kept by state.py. The format of the requirements is described in
skills/requirements/SKILL.md. A model writes the file, this script
decides whether it holds together: whether every word of the acceptance text ended up in some
clause, every clause in a requirement and every requirement in a scenario. A model asked "did you
cover everything" says yes; this is the part that does not depend on asking.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import baseline
import closing
import content
import project
import spend
import state as runs
import ticket as ticket_file
from state import line, squash

SCHEMA = 1
KINDS = ("backlog", "issue", "text")
CLAUSE_KINDS = ("done_when", "task", "watch_out")
LEVELS = ("unit", "integration", "e2e", "manual")
TICKET = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
EXEMPT = re.compile(r"^Scenarios: none\s+(?:—|–|-)\s+(\S.*)$", re.M)

# name -> (type, required). Unknown keys are refused, so a typo does not silently lose a field.
DOC = {"schema": (int, True), "ticket": (str, True), "title": (str, True), "source": (dict, True),
       "clauses": (list, True), "assumptions": (list, False), "requirements": (list, True),
       "out_of_scope": (list, False), "approved": (dict, False)}
SOURCE = {"kind": (str, True), "ref": (str, True), "file": (str, False), "text": (str, True)}
CLAUSE = {"id": (str, True), "kind": (str, True), "text": (str, True)}
ASSUMPTION = {"id": (str, True), "text": (str, True)}
REQUIREMENT = {"id": (str, True), "text": (str, True), "from": (list, True),
               "scenarios": (list, True)}
SCENARIO = {"id": (str, True), "given": (str, True), "when": (str, True), "then": (str, True),
            "from": (list, False), "check": (dict, True), "new_behavior": (bool, True),
            "tests": (list, False)}
CHECK = {"level": (str, True), "how": (str, True)}
SCOPE = {"clause": (str, True), "reason": (str, True)}
APPROVED = {"revision": (int, True), "by": (str, True), "date": (str, True), "digest": (str, True)}


def shape(value, fields, where, errors):
    """Reports what is wrong with an object; True only when it is safe to read its fields."""
    if not isinstance(value, dict):
        errors.append(f"{where}: must be an object")
        return False
    before = len(errors)
    for key in value:
        if key not in fields:
            errors.append(f"{where}: unknown field {key!r}")
    for key, (kind, required) in fields.items():
        if key not in value:
            if required:
                errors.append(f"{where}: {key!r} is missing")
        elif type(value[key]) is not kind:
            errors.append(f"{where}: {key!r} must be {kind.__name__}")
        elif kind is str and not value[key].strip():
            errors.append(f"{where}: {key!r} is empty")
        elif kind is list and key in ("from", "tests"):
            if not all(isinstance(item, str) and item.strip() for item in value[key]):
                errors.append(f"{where}: {key!r} must hold non-empty strings")
    return len(errors) == before


def shapes(doc, errors):
    if not shape(doc, DOC, "requirements.json", errors):
        return False
    shape(doc["source"], SOURCE, "source", errors)
    for key, fields in (("clauses", CLAUSE), ("assumptions", ASSUMPTION), ("out_of_scope", SCOPE)):
        for i, item in enumerate(doc.get(key, [])):
            shape(item, fields, f"{key}[{i}]", errors)
    for i, req in enumerate(doc["requirements"]):
        if shape(req, REQUIREMENT, f"requirements[{i}]", errors):
            for j, scenario in enumerate(req["scenarios"]):
                where = f"{line(req['id'])}.scenarios[{j}]"
                if shape(scenario, SCENARIO, where, errors):
                    shape(scenario["check"], CHECK, f"{where}.check", errors)
    if "approved" in doc:
        shape(doc["approved"], APPROVED, "approved", errors)
    return not errors


def unclaimed(text, quotes):
    """Pieces of the text no quote covers, and the quotes that are not in the text at all."""
    text = squash(text)
    taken = [False] * len(text)
    foreign = []
    for quote in quotes:
        found = [m.span() for m in
                 re.finditer(r"(?<!\w)" + re.escape(squash(quote)) + r"(?!\w)", text)]
        if not found:
            foreign.append(quote)
            continue
        # The same words can stand in the text twice; a second quote then claims the second place.
        start, end = next((s for s in found if not any(taken[s[0]:s[1]])), found[0])
        taken[start:end] = [True] * (end - start)
    rest = "".join("\0" if used else char for char, used in zip(text, taken))
    return [p.strip() for p in rest.split("\0") if re.search(r"\w", p)], foreign


def backlog_condition(root, source):
    """(what the backlog has under `Done when`, True), or None when there is nothing to compare with.
    From a tracker of the project's own shape it is (the whole ticket, False)."""
    path, name = root / content.FOLDER / f"{source['ref']}.md", source.get("file")
    for own, candidate in ((True, path), (False, name and root / name)):
        if not candidate or root.resolve() not in candidate.resolve().parents:
            continue
        try:
            text = candidate.read_text(encoding="utf-8-sig")
            if own:
                condition = ticket_file.done_when(ticket_file.parse(text)[1])
                return (condition, True) if condition else None
        except (OSError, UnicodeDecodeError, ticket_file.Bad):
            continue
        for part in ticket_file.split(text, re.compile(r"#{1,3}\s|<!--")):
            if re.match(r"#{1,3}\s+" + re.escape(source["ref"]) + r"(?![\w-])", part):
                return part.partition("\n")[2], False
    return None


def whole_field(section, exact, text):
    """Is the text the whole condition? In a tracker that has no fixed place for it, one whole
    `**Label:**` field? A quote cut short would hide what it left out."""
    if exact:
        return squash(text) == squash(section)
    fields = re.split(r"^\*\*[^*\n]+:\*\*", section, flags=re.M)[1:]
    if not fields:  # a tracker of another shape: the best that can be asked is a quote
        return squash(text) in squash(section)
    return squash(text) in map(squash, fields)


def meaning(doc, folder, errors, notes):
    if doc["schema"] != SCHEMA:
        errors.append(f"schema {doc['schema']} is not supported, expected {SCHEMA}")
    if doc["ticket"] != folder.name:
        errors.append(f"ticket {line(doc['ticket'])!r} does not match the folder {folder.name!r}")

    source = doc["source"]
    if source["kind"] not in KINDS:
        errors.append(f"source: kind must be one of {', '.join(KINDS)}")
    if source["kind"] == "backlog":
        section = backlog_condition(folder.parent.parent, source)
        if section is None:
            notes.append(f"{line(source['ref'])} not found in the backlog, "
                         "the source text was not compared")
        elif not whole_field(*section, source["text"]):
            errors.append(f"source: text is not the whole Done when of {line(source['ref'])} "
                          "in the backlog, word for word")

    seen = set()

    def identify(value, prefix, where):
        if not re.fullmatch(prefix + r"-\d{2,}", value):
            errors.append(f"{where}: id {line(value)!r} must look like {prefix}-01")
        if value in seen:
            errors.append(f"{where}: id {line(value)} is used twice")
        seen.add(value)

    clauses = {c["id"]: c for c in doc["clauses"]}
    assumptions = {a["id"]: a for a in doc.get("assumptions", [])}
    for clause in doc["clauses"]:
        identify(clause["id"], "S", "clauses")
        if clause["kind"] not in CLAUSE_KINDS:
            errors.append(f"{line(clause['id'])}: kind must be one of {', '.join(CLAUSE_KINDS)}")
    for assumption in doc.get("assumptions", []):
        identify(assumption["id"], "A", "assumptions")

    left, foreign = unclaimed(
        source["text"], [c["text"] for c in doc["clauses"] if c["kind"] == "done_when"])
    errors += [f"NOT COVERED, in no clause: “{line(piece)}”" for piece in left]
    errors += [f"a done_when clause is not a verbatim quote of source.text: “{line(quote)}”"
               for quote in foreign]

    if not doc["requirements"]:
        errors.append("no requirement: a ticket that changes behavior has at least one")
    covered = set()
    for req in doc["requirements"]:
        identify(req["id"], "FR", "requirements")
        if not req["from"]:
            errors.append(f"{line(req['id'])}: 'from' is empty, name the clause or the assumption "
                          "it stands on")
        if not req["scenarios"]:
            errors.append(f"{line(req['id'])}: no scenario, there is no way to tell it is met")
        for scenario in req["scenarios"]:
            identify(scenario["id"], "AC", line(req["id"]))
            if scenario["check"]["level"] not in LEVELS:
                errors.append(f"{line(scenario['id'])}: check.level must be one of "
                              f"{', '.join(LEVELS)}")
        for owner in [req, *req["scenarios"]]:
            for ref in owner.get("from", []):
                if ref not in clauses and ref not in assumptions:
                    errors.append(f"{line(owner['id'])}: 'from' names unknown {line(ref)}")
                covered.add(ref)

    dropped = set()
    for item in doc.get("out_of_scope", []):
        if item["clause"] not in clauses:
            errors.append(f"out_of_scope names unknown {line(item['clause'])}")
        elif item["clause"] in covered:
            errors.append(f"{line(item['clause'])} is both covered and out of scope")
        dropped.add(item["clause"])
    for key, clause in clauses.items():
        if key not in covered and key not in dropped:
            errors.append(f"NOT COVERED, no requirement: {line(key)} “{line(clause['text'])}”")


def digest(doc):
    """What an approval binds to. Linked tests are filled in later and change no scope."""
    scope = json.loads(json.dumps({k: v for k, v in doc.items() if k != "approved"}))
    for req in scope["requirements"]:
        for scenario in req["scenarios"]:
            scenario.pop("tests", None)
    return hashlib.sha256(
        json.dumps(scope, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def load(folder):
    """Returns (doc, errors, notes); doc is None when it cannot even be read as the schema."""
    errors, notes = [], []
    try:
        doc = json.loads((folder / "requirements.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, [f"{folder / 'requirements.json'} does not exist"], notes
    except (OSError, ValueError) as error:
        return None, [f"requirements.json cannot be read: {error}"], notes
    if not shapes(doc, errors):
        return None, errors, notes
    meaning(doc, folder, errors, notes)
    return doc, errors, notes


def state(doc):
    approved = doc.get("approved")
    if not approved:
        return "DRAFT", False
    name = f"revision {approved['revision']}"
    if approved["digest"] != digest(doc):
        return f"CHANGED since {name}, needs a new approval", False
    return f"APPROVED {name} by {line(approved['by'])} on {line(approved['date'])}", True


def report(doc):
    scenarios = [s for r in doc["requirements"] for s in r["scenarios"]]
    print(f"{line(doc['ticket'])} · {line(doc['title'])}")
    print(f"{state(doc)[0]} · requirements {len(doc['requirements'])} · scenarios {len(scenarios)}")
    for req in doc["requirements"]:
        print(f"\n{line(req['id'])} {line(req['text'])}  [{', '.join(map(line, req['from']))}]")
        for s in req["scenarios"]:
            refs = f"  [{', '.join(map(line, s['from']))}]" if s.get("from") else ""
            new = " · new behavior" if s["new_behavior"] else ""
            print(f"  {line(s['id'])} given {line(s['given'])} / when {line(s['when'])} / "
                  f"then {line(s['then'])}{refs}")
            print(f"        {line(s['check']['level'])}: {line(s['check']['how'])}{new}")
            if s["check"]["level"] != "manual":
                print(f"        test: {', '.join(map(line, s.get('tests', []))) or 'none linked'}")
    confirmed = state(doc)[1] and doc["approved"]["by"] == "user"
    if doc.get("assumptions"):
        print(f"\nAssumptions added to the task ({'confirmed' if confirmed else 'NOT CONFIRMED'}):")
        for item in doc["assumptions"]:
            print(f"  {line(item['id'])} {line(item['text'])}")
    if doc.get("out_of_scope"):
        texts = {c["id"]: c["text"] for c in doc["clauses"]}
        print("\nPart of the task that will NOT be done:")
        for item in doc["out_of_scope"]:
            print(f"  {line(item['clause'])} “{line(texts.get(item['clause'], '?'))}” "
                  f"— {line(item['reason'])}")


def exemption(folder):
    """The reason recorded in decisions.md for a change that has no scenarios, or None."""
    if (folder / "requirements.json").exists():
        return None
    try:
        match = EXEMPT.search((folder / "decisions.md").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None
    return match and match.group(1)


def fail(errors):
    print(f"\nINVALID — {len(errors)} to fix:", file=sys.stderr)
    for error in errors:
        print(f"  - {error}", file=sys.stderr)
    return 1


def check(folder, need_approval):
    reason = exemption(folder)
    if reason:
        print(f"{folder.name} · NO SCENARIOS — {line(reason)}")
        return 0
    doc, errors, notes = load(folder)
    if doc:
        report(doc)
    for note in notes:
        print(f"\nnote: {note}")
    sys.stdout.flush()
    if doc and need_approval and not state(doc)[1]:
        errors.append(f"not approved: {state(doc)[0]}")
    return fail(errors) if errors else 0


def approve(folder, who, skips=()):
    """The files first, the state last: a refusal by the state leaves no half-made approval."""
    with runs.opened(create=False) as db:
        root = db and runs.git("rev-parse", "--git-dir", cwd=folder) and runs.place(folder)[0]
        run = root and runs.by_ticket(db, root, folder.name)
        if skips and not run:
            return fail([f"{folder.name} has no open run to drop a step from"])
        if run:
            if run["session"] != runs.session():
                raise runs.Refused(f"{folder.name} belongs to another session")
            # A changed scope is approved in the middle of the code, never under a plan in progress.
            busy = db.execute("select step from attempt where run=? and state='running' "
                              "and step in ('plan', 'plan-review')", (run["id"],)).fetchone()
            if busy:
                raise runs.Refused(f"step {busy['step']} is still running")
        file = folder / "requirements.json"
        before = file.read_bytes() if file.exists() else None
        code = approve_files(folder, who)
        if code or not run:
            return code
        try:
            doc = json.loads(file.read_text(encoding="utf-8")) if before else {}
            runs.approved(db, run, who, doc.get("approved", {}).get("revision"), skips)
        except runs.Refused:
            if before is not None:
                file.write_bytes(before)
            raise
        return 0


def approve_files(folder, who):
    reason = exemption(folder)
    if reason:
        print(f"{folder.name} · NO SCENARIOS — {line(reason)}")
        return 0
    doc, errors, _ = load(folder)
    if errors:
        return fail(errors)
    previous = doc.get("approved")
    current = state(doc)[1]
    if who == "yolo" and not current:
        # The flag answers for a scope that was given in advance, never for a different one.
        if previous:
            return fail(["the approved scope changed; only the user can approve that"])
        if doc.get("out_of_scope"):
            return fail(["part of the task is out of scope; only the user can approve that"])
    if not current or (who == "user" and previous["by"] != "user"):
        revision = 1 if not previous else previous["revision"] + (0 if current else 1)
        doc["approved"] = {"revision": revision, "by": who,
                           "date": datetime.date.today().isoformat(), "digest": digest(doc)}
        target = folder / "requirements.json"
        draft = folder / f".requirements.json.{os.getpid()}"
        draft.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(draft, target)
    print(f"{line(doc['ticket'])} · {state(doc)[0]}")
    return 0


def validate(run, need_approval):
    """Why the ticket's requirements cannot be worked from; an empty list when they can."""
    folder = Path(run["worktree"]) / ".sdlc" / run["ticket"]
    if exemption(folder):
        return []
    doc, errors, _ = load(folder)
    if not errors and need_approval and not state(doc)[1]:
        errors = [f"the requirements are not approved: {state(doc)[0]}"]
    return errors


def status(db, ticket):
    run = runs.current(db, ticket)
    held = run["session"] == runs.session() or runs.alive(run["session"])
    print(f"{line(run['ticket'])} · {line(run['title'] or '')}\n"
          f"{run['state']}{'' if held else ' · its session is gone'} · {line(run['branch'] or '')}"
          f" from {line(run['base_branch'] or '?')} · {line(run['worktree'])}"
          + (f" · flags {line(run['flags'])}" if run["flags"] else "")
          + (f" · approved by {run['approved_by']}" if run["approved_by"] else ""))
    for step in runs.STEPS:
        for a in db.execute("select * from attempt where run=? and step=? order by id",
                            (run["id"], step)):
            # Nobody is left to finish it, whatever the row says until the next session start.
            shown = "interrupted" if a["state"] == "running" and not held else a["state"]
            print(f"  {step} {a['round']}: {shown}"
                  + (f" · {a['verdict']}" if a["verdict"] else "")
                  + (f" · {line(a['summary'])}" if a["summary"] else "")
                  + (f" → {a['return_to']}: {line(a['return_reason'])}" if a["return_to"] else ""))
            for r in db.execute("select * from report where attempt=?", (a["id"],)):
                if r["problem"] and r["state"] == "failed":
                    print(f"      {r['type']} failed: {line(r['problem'])}")
                for f in (json.loads(r["result"]).get("findings", []) if r["result"] else []):
                    print(f"      [{line(f['severity'])}] {line(f['where'])} — {line(f['what'])}")
    for d in db.execute("select * from decision where run=? and kind='question' order by id",
                        (run["id"],)):
        reply = d["answer"] or ("withdrawn" if d["withdrawn"] else "WAITING FOR AN ANSWER")
        print(f"  question: {line(d['text'])} → {line(reply)}")
    for e in db.execute("select * from evidence where run=? order by id desc limit 5",
                        (run["id"],)):
        print(f"  test: exit {e['exit_code']} · {e['seconds']:.0f} s · {line(e['command'])}")
    for b, stale in baseline.saved(db, run):
        print(f"  before the change: {line(b['scenario'])} {b['state']} · {line(b['reason'])}"
              + (f" · {line(b['note'])}" if b["note"] else "")
              + (" · THE TESTS HAVE CHANGED SINCE" if stale else ""))
    doc = load(Path(run["worktree"]) / ".sdlc" / run["ticket"])[0]
    if doc and runs.latest(db, run, "final"):
        for key, (result, why) in closing.met(db, run, doc, content.tree(run["worktree"])).items():
            print(f"  now: {line(key)} {result} · {line(why)}")
    print(f"tokens: {spend.show(spend.total(db, run))} of {spend.show(run['cap'] or spend.limit())}, "
          "in the price of input ones")
    print(f"next: {runs.next_step(db, run) or 'finish'}")
    return 0


def run_test(command, scenarios):
    """The result of a test is what the command returned, not what somebody says about it."""
    if not command:
        return fail(["no command after --"])
    with runs.opened() as db:
        run = runs.mine(db)
        attempt = db.execute("select id from attempt where run=? and state='running'",
                             (run["id"],)).fetchone()
    began, tail = time.monotonic(), ""
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, encoding="utf-8", errors="replace")
        for text in process.stdout:
            sys.stdout.write(text)
            tail = (tail + text)[-8000:]
        code = process.wait()
    except OSError as error:
        code, tail = 127, str(error)
        print(tail, file=sys.stderr)
    code = code if code >= 0 else 128 - code
    # The transaction is not held while the command runs: other sessions write here too.
    with runs.opened() as db:
        db.execute("insert into evidence(run, attempt, command, exit_code, seconds, output, "
                   "scenarios, finished) values(?,?,?,?,?,?,?,?)",
                   (run["id"], attempt and attempt["id"], " ".join(command), code,
                    time.monotonic() - began, tail, json.dumps(scenarios), runs.now()))
    print(f"\nsaved: exit {code}")
    return code


def run_baseline(args):
    """Not in one transaction: the tests run for minutes and other sessions write here too."""
    with runs.opened() as db:
        run = runs.mine(db)
    folder = Path(run["worktree"]) / ".sdlc" / run["ticket"]
    if exemption(folder):
        print("the ticket has no scenarios, there is nothing to run")
        return 0
    doc, errors, _ = load(folder)
    if errors:
        return fail(errors)
    return baseline.baseline(run, doc, args.extra, args.junit, args.timeout, args.scenario,
                             args.prepare)


runs.validate = validate


def scenarios_of(run):
    """The requirements of the run, None for a change that has none; refuses what does not hold."""
    folder = Path(run["worktree"]) / ".sdlc" / run["ticket"]
    if exemption(folder):
        return None
    doc, errors, _ = load(folder)
    if errors:
        raise runs.Refused("; ".join(errors))
    return doc


def unproven(db, run):
    """Everything that stands between the ticket and its closing."""
    problems = validate(run, True)
    return problems or closing.reasons(db, run, scenarios_of(run))


def close(db):
    run = runs.mine(db)
    problems = unproven(db, run)
    doc = None if validate(run, False) else scenarios_of(run)
    print(f"{line(run['ticket'])} · " + (closing.score(db, run, doc) if doc else "no scenarios"))
    for doubt in closing.doubts(db, run, doc) if doc else ():
        print(f"  note: {line(doubt)}")
    if problems:
        print("\nCANNOT BE CLOSED:")
        for problem in problems:
            print(f"  - {line(problem)}")
        return 1
    print("can be closed")
    return 0


def again(db, step):
    """What a check gets for another round: the change since it looked last and its own findings."""
    run = runs.mine(db)
    last = db.execute("select * from attempt where run=? and step=? and state='done' "
                      "order by id desc limit 1", (run["id"], step)).fetchone()
    now = content.tree(run["worktree"])
    if not last or not last["diff_after"] or not now:
        print(f"{step} has not finished yet, this is its first round: give it the whole diff")
        return 0
    print(f"ANOTHER ROUND. You (another agent) have seen this change once. New since then:\n"
          f"  git diff {last['diff_after']} {now}\n"
          "Look at that difference, and at the whole change only as far as you need it to "
          "understand it. Say of each earlier finding whether it is fixed. A new finding is serious only "
          "when behavior is wrong or a scenario is not met, or when it is a critical or high security "
          "hole; anything else goes into notes.\nEarlier findings:")
    for r in db.execute("select * from report where attempt=? and result is not null", (last["id"],)):
        for f in json.loads(r["result"]).get("findings", []):
            print(f"  [{line(f['severity'])}] {line(f['where'])} — {line(f['what'])}")
    return 0


def pair(text):
    step, sep, reason = text.partition("=")
    if not sep or step not in runs.OPTIONAL or not reason.strip():
        raise argparse.ArgumentTypeError(
            f"expected <{'|'.join(runs.OPTIONAL)}>=<reason>, got {text!r}")
    return step, reason


def on_run(args):
    if args.command == "test":
        return run_test(args.run[1:] if args.run[:1] == ["--"] else args.run, args.scenario)
    if args.command == "baseline":
        return run_baseline(args)
    if args.command == "final":
        with runs.opened() as db:
            doc = scenarios_of(runs.mine(db))
        return closing.final(doc, args.timeout, args.junit, args.prepare)
    with runs.opened() as db:
        if args.command == "status":
            return status(db, args.ticket)
        if args.command == "start":
            if not TICKET.fullmatch(args.ticket):
                return fail([f"{line(args.ticket)!r} cannot name a folder"])
            if not runs.git("rev-parse", "HEAD"):
                return fail(["the repository has no commit yet, so there is nothing to branch from or to "
                             "compare with. Ask the user for the first one, empty is enough: "
                             "`git commit --allow-empty -m \"init\"` on the base branch"])
            run, other = runs.start(db, args.ticket, args.title, args.base, args.flags)
            if other:
                print(f"note: {other['ticket']} was left unfinished in this session, "
                      f"`sdlc.py resume {other['ticket']}` picks it up")
            if not runs.session():
                print("note: no Claude Code session, so no hook: hand the reports of the checks over with "
                      "`step start` and `step end --report`")
            if not project.known(project.load()):
                print("note: nobody has looked for this project's commands yet: launch "
                      "`feature:auditor` in the background with `commands only` and go on")
            return status(db, args.ticket)
        if args.command == "resume":
            runs.resume(db, args.ticket)
            return status(db, args.ticket)
        if args.command == "drop" and not args.ticket:
            if not runs.fulfil(db):
                return fail(["no ticket is waiting to be opened here; name the run to drop"])
            print("the task was given up before its run was opened")
        elif args.command == "drop":
            runs.drop(db, args.ticket)
            print(f"{args.ticket} dropped; the branch and the files stay as they are")
        elif args.command == "finish":
            print(f"{runs.finish(db, unproven)['ticket']} done")
        elif args.command == "close":
            return close(db)
        elif args.command == "again":
            return again(db, args.step)
        elif args.command == "observed":
            doc = scenarios_of(runs.mine(db))
            if not doc:
                return fail(["the ticket has no scenarios"])
            closing.observed(db, doc, args.scenario, args.result == "pass", args.note)
            print(f"{args.scenario}: saved")
        elif args.command == "ask":
            runs.ask(db, runs.mine(db), args.text, args.option)
        elif args.command == "answer":
            runs.answer(db, runs.mine(db), args.text)
        elif args.action == "start":
            runs.step_start(db, args.step)
        elif args.action == "end":
            message = args.report and args.report.read()
            runs.step_end(db, args.step, message)
        elif args.action == "skip":
            runs.skip(db, runs.mine(db), args.step, args.reason)
        elif args.step in runs.AUTHOR:
            return fail([f"step {args.step} is yours, it goes on when you do"])
        elif not runs.interrupt(db, runs.mine(db), args.step):
            return fail([f"step {args.step} is not running"])
        if args.command == "step":
            print(f"{args.step}: {args.action} saved")
    return 0


def run_commands(commands):
    starting = commands.add_parser("start", help="open a run of a ticket")
    starting.add_argument("ticket")
    starting.add_argument("--title", required=True)
    starting.add_argument("--base", required=True, help="the branch the feature started from")
    starting.add_argument("--flags", default="")
    commands.add_parser("status", help="what is done and what comes next").add_argument(
        "ticket", nargs="?")
    commands.add_parser("resume", help="continue an unfinished run here").add_argument("ticket")
    commands.add_parser("drop", help="end a run without finishing it, or give up a task "
                        "that has none yet").add_argument("ticket", nargs="?")
    commands.add_parser("finish", help="close the run after the commit")
    commands.add_parser("close", help="may the ticket be closed, and what is missing")
    repeated = commands.add_parser("again", help="what a check gets for another round")
    repeated.add_argument("step", choices=runs.CHECKS)
    last = commands.add_parser("final", help="the whole suite over the finished change")
    last.add_argument("--junit", help="use this command instead of the one in project.json")
    last.add_argument("--timeout", type=float, default=540, help="seconds for each command")
    seeing = commands.add_parser("observed", help="what the user saw in a manual scenario")
    seeing.add_argument("scenario")
    seeing.add_argument("result", choices=("pass", "fail"))
    seeing.add_argument("note")
    asking = commands.add_parser("ask", help="record a question asked outside a dialog")
    asking.add_argument("text")
    asking.add_argument("--option", action="append", default=[])
    commands.add_parser("answer", help="record the user's answer to it").add_argument("text")
    testing = commands.add_parser("test", help="run a test command and save its result")
    testing.add_argument("--scenario", action="append", default=[])
    testing.add_argument("run", nargs=argparse.REMAINDER)
    before = commands.add_parser("baseline", help="run the ticket's tests against the code before "
                                                  "the change")
    before.add_argument("--with", dest="extra", action="append", default=[], metavar="FILE",
                        help="a changed file the tests need and that is not a test itself")
    before.add_argument("--scenario", action="append", default=[], help="only this one")
    before.add_argument("--junit", help="use this command instead of the one in project.json")
    for running in (last, before):
        running.add_argument("--prepare", help="the same for what a clean checkout needs first, "
                                               "\"\" for nothing")
    before.add_argument("--timeout", type=float, default=540, help="seconds for each command")
    actions = commands.add_parser("step", help="drop a step, end a dead one").add_subparsers(
        dest="action", required=True)
    for action in ("start", "end", "skip", "interrupt"):
        step = actions.add_parser(action)
        step.add_argument("step", choices=runs.STEPS)
        if action == "end":
            step.add_argument("--report", type=argparse.FileType("r", encoding="utf-8"),
                              help="the agent's JSON, a file or - (only without hooks)")
        if action == "skip":
            step.add_argument("--reason", required=True)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Requirements of a ticket and the state of its run")
    commands = parser.add_subparsers(dest="command", required=True)
    checking = commands.add_parser("check", help="print the requirements and what is wrong")
    checking.add_argument("folder", type=Path)
    checking.add_argument("--approved", action="store_true",
                          help="also fail when the current content is not approved")
    approving = commands.add_parser("approve", help="record the approval of the current content")
    approving.add_argument("folder", type=Path)
    approving.add_argument("--by", choices=("user", "yolo"), required=True)
    approving.add_argument("--skip", type=pair, action="append", default=[],
                           metavar="STEP=REASON", help="a step the approved composition dropped")
    run_commands(commands)
    project.arguments(commands.add_parser("project", help="what the project has to work with"))
    args = parser.parse_args(argv)
    try:
        if args.command == "project":
            return project.main(args)
        return on_run(args) if args.command not in ("check", "approve") else on_files(args)
    except runs.Refused as refusal:
        return fail([str(refusal)])


def on_files(args):
    folder = args.folder.absolute()
    if folder.parent.name != ".sdlc" or not TICKET.fullmatch(folder.name):
        return fail([f"{line(args.folder)} is not a .sdlc/<ticket> folder"])
    if args.command == "check":
        return check(folder, args.approved)
    return approve(folder, args.by, args.skip)


if __name__ == "__main__":
    sys.exit(main())
