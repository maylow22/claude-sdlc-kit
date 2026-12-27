"""The final run of the whole suite and the question whether the ticket may be closed.

Nothing here asks an agent. A scenario is met when its test passed over exactly the content that is
in the worktree now, or when a person says what they saw.
"""
import json
from collections import Counter
from pathlib import Path

import baseline
import content
import junit
import project
import state as runs
from state import Refused, line

MET = ("GREEN", "CONFIRMED")


def judge(scenario, cases):
    """(state, why) of one scenario over the current code."""
    links = scenario.get("tests", [])
    if not links:
        return "NOT RUN", "no test is linked to it"
    for link in links:
        mine, whole = junit.named(cases, link)
        if not mine:
            return "NOT RUN", f"the runner reported no test {link}"
        for case in mine:
            if case.state == "failed":
                return "RED", ("its file did not load: " if whole else "") + case.message
            if case.state == "skipped":
                return "NOT RUN", f"{link} was skipped"
    return "GREEN", "passes"


def suite(config, scenarios, timeout):
    """(cases, why there are none). The E2E tests join in when a scenario stands on them."""
    if "junit" not in config:
        return None, ("no `junit` command in .sdlc/project.json, so nothing can be proven by a test; "
                      "name it with --junit, or the user approves the scenarios as manual")
    commands = [config["junit"]]
    if any(s["check"]["level"] == "e2e" for s in scenarios) and "{report}" in config.get("e2e", ""):
        commands.append(config["e2e"])
    cases = []
    _, worktree = runs.place()
    with project.scratch() as folder:
        for command in commands:
            code, tail, found = project.execute_tests(command, Path(worktree), timeout,
                                                      folder / "junit.xml")
            if not found:
                print(tail)
                return None, f"`{command}` reported no tests (exit {code})"
            cases += found
    return cases, None


def before(run, config, timeout):
    """Which tests failed on the original code already; None when it cannot be found out."""
    if "prepare" not in config or not run["base_commit"]:
        return None
    with project.clean_worktree(run["base_commit"]) as tree:
        if config["prepare"] and project.execute(config["prepare"], tree, timeout)[0]:
            return None
        _, _, cases = project.execute_tests(config["junit"], tree, timeout)
    return None if cases is None else {(c.place, c.name) for c in cases if c.state == "failed"}


def final(doc, timeout, command=None, prepare=None):
    """Runs everything over the current content and saves what each scenario showed."""
    with runs.opened() as db:
        run = runs.mine(db)
        attempt, fresh = runs.begin(db, run, "final", "tool")
        if not fresh:
            raise Refused("the final run is already running; when it is not any more: "
                          "`sdlc.py step interrupt final`")
    try:
        config = {**project.load()["commands"], **({"junit": command} if command else {}),
                  **({} if prepare is None else {"prepare": prepare})}
        scenarios = [s for r in doc["requirements"] for s in r["scenarios"]
                     if s["check"]["level"] != "manual"] if doc else []
        started = content.tree(run["worktree"])
        cases, why = suite(config, scenarios, timeout)
        results = {s["id"]: judge(s, cases) if cases else ("NOT RUN", why) for s in scenarios}
        broken, old = [], []
        if cases:
            linked = {c for s in scenarios for link in s.get("tests", [])
                      for c in junit.named(cases, link)[0]}
            broken = [c for c in cases if c.state == "failed" and c not in linked]
            known = before(run, config, timeout) if broken else set()
            old = [c for c in broken if known and (c.place, c.name) in known]
            broken = [c for c in broken if c not in old]
        # Without a runner there is nothing to say against a ticket that promises no scenario.
        failed = bool(broken) or any(state not in MET for state, _ in results.values())
        counts = Counter(c.state for c in cases or [])
        summary = ", ".join(f"{n} {k}" for k, n in counts.items()) or why
        if broken:
            summary += f"; failing: {', '.join(c.name for c in broken[:5])}"
        with runs.opened() as db:
            for s in scenarios:
                state, reason = results[s["id"]]
                save(db, run, s, state, reason, started, config.get("junit"))
            runs.end(db, run, attempt, "FAIL" if failed else "PASS", summary)
    except BaseException:
        with runs.opened() as db:
            runs.interrupt(db, run, "final")
        raise
    for key, (state, reason) in results.items():
        print(f"  {line(key)} {state} · {line(reason)}")
    for text in junit.unmatched(cases, scenarios) if cases else ():
        print(line(text))
    for c in broken:
        print(f"  FAILING {line(c.place)} {line(c.name)} · {line(c.message)}")
    for c in old:
        print(f"  failed before the change too: {line(c.place)} {line(c.name)}")
    print(f"final: {'FAIL' if failed else 'PASS'} · {line(summary)}")
    if not failed:
        project.keep(prepare, command)
    return 1 if failed else 0


def save(db, run, scenario, state, reason, tree, command=None):
    db.execute("insert into outcome(run, phase, scenario, state, reason, tests, command, digest, "
               "revision, finished) values(?,'now',?,?,?,?,?,?,?,?)",
               (run["id"], scenario["id"], state, reason, json.dumps(scenario.get("tests", [])),
                command, tree or "", run["revision"], runs.now()))


def observed(db, doc, key, passed, note):
    """What a person saw. Only a manual scenario: a test is not outvoted by an opinion."""
    run = runs.mine(db)
    scenario = next((s for r in doc["requirements"] for s in r["scenarios"] if s["id"] == key), None)
    if not scenario:
        raise Refused(f"there is no scenario {key}")
    if scenario["check"]["level"] != "manual":
        raise Refused(f"{key} is verified by a test, `sdlc.py final` runs it")
    if not note.strip():
        raise Refused("say what the user saw")
    save(db, run, scenario, "CONFIRMED" if passed else "REJECTED", note,
         content.tree(run["worktree"]))


def met(db, run, doc, now):
    """{scenario: (state, why)} as it stands for the content that is there now."""
    out = {}
    for s in [s for r in doc["requirements"] for s in r["scenarios"]]:
        row = db.execute("select * from outcome where run=? and phase='now' and scenario=? "
                         "order by id desc limit 1", (run["id"], s["id"])).fetchone()
        if not row:
            out[s["id"]] = ("NOT RUN", "the user has not observed it yet"
                            if s["check"]["level"] == "manual" else "the final run has not seen it")
        elif row["digest"] != now or row["revision"] != run["revision"] or \
                row["tests"] != json.dumps(s.get("tests", [])):
            out[s["id"]] = ("STALE", f"it was {row['state']}, but over something else than is here now")
        else:
            out[s["id"]] = (row["state"], row["reason"])
    return out


def reasons(db, run, doc):
    """Why the ticket cannot be closed; an empty list when it can. `doc` is None without scenarios."""
    now = content.tree(run["worktree"])
    if not now:
        return ["git cannot say what is in the worktree"]
    out = []
    old = runs.outdated(db, run, now)
    for step in runs.STEPS[runs.STEPS.index("code"):-1]:
        last = runs.latest(db, run, step)
        if not last or last["state"] not in runs.FINISHED:
            out.append(f"step {step} has no saved result")
        elif step in old:
            out.append(f"step {step} ran before the last change")
    last = runs.latest(db, run, "final")
    if last and last["verdict"] == "FAIL":
        out.append(f"the final run failed: {last['summary']}")
    last = runs.latest(db, run, "security")
    if last and last["verdict"] == "CHANGES" and not runs.decided(db, run, last["id"]):
        out.append("security ended with a critical or high finding; it is fixed, or the user "
                   "says after seeing it that it does not hold")
    if doc:
        out += [f"{key} {state}: {why}" for key, (state, why) in met(db, run, doc, now).items()
                if state not in MET]
        if doc.get("assumptions") and doc.get("approved", {}).get("by") != "user":
            out.append("the assumptions are not confirmed by the user (`approve --by user`)")
    return out


def score(db, run, doc):
    """`2/3 requirements · 3/4 scenarios`"""
    states = met(db, run, doc, content.tree(run["worktree"]))
    good = {key for key, (state, _) in states.items() if state in MET}
    full = [r for r in doc["requirements"] if all(s["id"] in good for s in r["scenarios"])]
    return (f"{len(full)}/{len(doc['requirements'])} requirements · "
            f"{len(good)}/{len(states)} scenarios")


def doubts(db, run, doc):
    """What the run over the original code left open. Said aloud, it does not stop anything yet."""
    known = {row["scenario"]: (row, stale) for row, stale in baseline.saved(db, run)}
    out = []
    for s in [s for r in doc["requirements"] for s in r["scenarios"]]:
        if s["check"]["level"] == "manual":
            continue
        row, stale = known.get(s["id"], (None, False))
        if not row or stale:
            out.append(f"{s['id']}: nobody knows what its test says about the original code"
                       + (", it has changed since" if stale else ""))
        elif row["state"] == "BLOCKED":
            out.append(f"{s['id']}: its test did not get to run on the original code: {row['reason']}")
        elif row["state"] == "PASS" and s["new_behavior"]:
            out.append(f"{s['id']}: new behavior, and yet its test passes on the original code")
    return out
