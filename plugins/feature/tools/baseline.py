"""What the tests of a ticket say about the code before the change.

A test written after the code can pass for no reason at all. So the new tests, and only they, are put
into a clean worktree of the commit the branch started from and run there. The current state of the
code does not enter, which is why the result is the same before the implementation and after it.
"""
import hashlib
import json
import os
import re
import shutil
from pathlib import Path

import junit
import project
import state as runs
from state import Refused, line

# Only what tests are made of may travel to the original code: a product file would bring the change.
FOLDERS = {"test", "tests", "__tests__", "spec", "specs", "e2e", "testdata", "fixtures",
           "__fixtures__", "__snapshots__", "__mocks__"}
FILES = re.compile(r"(test_.*|.*_test|.*_spec|.*[.-](test|spec|e2e|cy))\.\w+|conftest\.py|pytest\.ini|"
                   r"(vitest|jest|playwright|cypress)\.(config|setup)\.\w+|.*Tests?\.(java|kt|cs|php)")
# The least certain speaks for a scenario that has several tests.
ORDER = ("BLOCKED", "RED", "MISSING", "PASS")


def testlike(path):
    *folders, name = path.split("/")
    return bool(FILES.fullmatch(name) or FOLDERS.intersection(folders))


def changed(worktree, base):
    """Paths that differ from the base commit, uncommitted and new files included."""
    listed = [runs.git(*args, cwd=worktree) for args in (
        ("diff", "--name-only", "--no-renames", "-z", base),
        ("ls-files", "--others", "--exclude-standard", "-z"))]
    if None in listed:
        raise Refused(f"cannot compare with {base}")
    return sorted({p for text in listed for p in text.split("\0") if p})


def carried(worktree, base, extra=()):
    paths = changed(worktree, base)
    unknown = [p for p in extra if p not in paths]
    if unknown:
        raise Refused(f"{', '.join(unknown)}: not changed since the base commit, nothing to carry")
    return [p for p in paths if not p.startswith(".sdlc/") and (testlike(p) or p in extra)]


def digest(worktree, paths):
    """Binds the result to the tests it was made with."""
    total = hashlib.sha256()
    for path in paths:
        file = Path(worktree, path)
        content = os.readlink(file).encode() if file.is_symlink() else (
            file.read_bytes() if file.is_file() else b"\0gone")
        total.update(f"{path}\0{len(content)}\0".encode() + content)
    return total.hexdigest()


def carry(worktree, tree, paths):
    for path in paths:
        source, target = Path(worktree, path), Path(tree, path)
        if target.is_symlink() or target.exists():
            target.unlink()
        if source.is_symlink() or source.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target, follow_symlinks=False)


def judge(scenario, cases):
    """(state, why) of one scenario from what the runner reported."""
    found = []
    for link in scenario.get("tests", []):
        mine, whole = junit.named(cases, link)
        if not mine:
            found.append(("BLOCKED", f"the runner reported no test {link}"))
        for case in mine:
            found.append(weigh(scenario, case, whole))
    if not found:
        return "BLOCKED", "no test is linked to it"
    return min(found, key=lambda f: ORDER.index(f[0]))


def weigh(scenario, case, whole):
    if case.state == "passed":
        return "PASS", "it passes on the original code"
    if case.state == "skipped":
        return "BLOCKED", "the test was skipped"
    # A page that is not there answers 404 and the test fails on it as on any other wrong answer.
    absent = re.search(r"\b404\b", case.message) and "404" not in scenario["then"]
    if case.asserted and not whole and not absent:
        return "RED", case.message
    if scenario["new_behavior"]:
        return "MISSING", ("its file did not load: " if whole else "") + case.message
    return "BLOCKED", ("it did not fail on an expectation, and the scenario is not marked as new "
                       f"behavior: {case.message}")


def measure(run, scenarios, extra, command, prepare, timeout):
    """({scenario: (state, why)}, note, command, digest)"""
    config = {**project.load()["commands"], **({} if prepare is None else {"prepare": prepare})}
    worktree, base = run["worktree"], run["base_commit"]
    paths = carried(worktree, base, extra)
    mark = digest(worktree, paths)
    command = command or config.get("junit")
    print(f"tests carried to {base[:8]}: {', '.join(map(line, paths)) or 'none'}")

    def blocked(why):
        return {s["id"]: ("BLOCKED", why) for s in scenarios}, "", command or "", mark

    if not command or "prepare" not in config:
        print("not saved for this project, so name both: `sdlc.py baseline --junit \"<the tests, with "
              "{report} where the JUnit XML goes>\" --prepare \"<what installs a clean checkout>\"`; "
              "--prepare \"\" when nothing has to be installed")
    if not command or "{report}" not in command and "{unittest}" not in command:
        return blocked("no `junit` command in .sdlc/project.json, /feature:setup finds one")
    if "prepare" not in config:
        return blocked("no `prepare` command in .sdlc/project.json, /feature:setup finds one")
    with project.clean_worktree(base) as tree:
        # The tests first: a changed list of dependencies has to be there when they get installed.
        carry(worktree, tree, paths)
        if config["prepare"]:
            code, _, tail = project.execute(config["prepare"], tree, timeout)
            if code:
                print(tail)
                return blocked(f"`{config['prepare']}` ended with exit {code}")
        code, tail, cases = project.execute_tests(command, tree, timeout)
        if any(s["check"]["level"] != "e2e" for s in scenarios):  # the E2E have a command of their own
            remember(run, config["prepare"], command, 0 if cases else 125, tail)
        if not cases:
            print(tail)
            return blocked(f"the runner reported no tests (exit {code})")
        results = {s["id"]: judge(s, cases) for s in scenarios}
        for text in junit.unmatched(cases, scenarios):
            print(line(text))
        note = ""
        # A test that did not load says the same whether the feature or the environment is missing.
        if any(state == "MISSING" for state, _ in results.values()) and \
                not any(c.state == "passed" for c in cases):
            for path in paths:
                runs.git("rm", "-q", "--cached", "--ignore-unmatch", "--", path, cwd=tree)
                Path(tree, path).unlink(missing_ok=True)
            runs.git("checkout", "-q", "-f", base, "--", ".", cwd=tree)
            _, _, before = project.execute_tests(command, tree, timeout)
            if not any(c.state == "passed" for c in before or []):
                note = "no test of the original code passes, so the environment is not proven"
    return results, note, command, mark


def remember(run, prepare, command, code, tail):
    """A clean worktree saw both commands, the same proof `project try` leaves."""
    with runs.opened() as db:
        for kind, text, ended in (("prepare", prepare, 0), ("run", command, code)):
            if text:
                db.execute("insert into trial(root, commit_id, kind, prepare, command, exit_code, "
                           "seconds, output, finished) values(?,?,?,?,?,?,0,?,?)",
                           (runs.place()[0], run["base_commit"], kind, prepare, text, ended, tail,
                            runs.now()))


def baseline(db_run, doc, extra, command, timeout, only=(), prepare=None):
    if not db_run["base_commit"]:
        raise Refused(f"{db_run['ticket']} has no base commit, there is nothing to compare with")
    scenarios = [s for r in doc["requirements"] for s in r["scenarios"]]
    unknown = [key for key in only if key not in [s["id"] for s in scenarios]]
    if unknown:
        raise Refused(f"there is no scenario {', '.join(unknown)}")
    if only:
        scenarios = [s for s in scenarios if s["id"] in only]
    else:  # they have a runner and a command of their own
        later = [s["id"] for s in scenarios if s["check"]["level"] == "e2e"]
        scenarios = [s for s in scenarios if s["check"]["level"] != "e2e"]
        if later:
            print(f"left out, e2e: {', '.join(map(line, later))}; run them with --scenario and "
                  "--junit \"<the E2E command with {report}>\"")
    automatic = [s for s in scenarios if s["check"]["level"] != "manual"]
    results, note, used, mark = measure(db_run, automatic, extra, command, prepare, timeout) \
        if automatic else ({}, "", "", "")
    for s in scenarios:
        results.setdefault(s["id"], ("MANUAL", "observed by a person"))
    with runs.opened() as db:
        for s in scenarios:
            state, why = results[s["id"]]
            db.execute("insert into outcome(run, phase, scenario, state, reason, note, tests, "
                       "command, extra, digest, finished) "
                       "values(?,'before',?,?,?,?,?,?,?,?,?)",
                       (db_run["id"], s["id"], state, why, note, json.dumps(s.get("tests", [])),
                        used, json.dumps(list(extra)), mark, runs.now()))
    for s in scenarios:
        state, why = results[s["id"]]
        print(f"  {line(s['id'])} {state} · {line(why)}")
    if note:
        print(f"note: {note}")
    return 1 if any(state == "BLOCKED" for state, _ in results.values()) else 0


def saved(db, run):
    """The last result of every scenario, and whether its tests are still the ones that gave it."""
    rows = db.execute("select * from outcome where id in (select max(id) from outcome where run=? "
                      "and phase='before' group by scenario) order by scenario", (run["id"],)).fetchall()
    marks, shown = {}, []
    for row in rows:
        if row["extra"] not in marks:
            try:
                marks[row["extra"]] = digest(run["worktree"], carried(
                    run["worktree"], run["base_commit"], json.loads(row["extra"])))
            except (Refused, OSError):
                marks[row["extra"]] = None
        shown.append((row, row["state"] != "MANUAL" and marks[row["extra"]] != row["digest"]))
    return shown
