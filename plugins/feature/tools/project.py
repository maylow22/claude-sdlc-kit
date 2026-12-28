"""What a project has to work with: the audit, the commands and what was decided about the gaps.

An agent looks around and proposes; what can be a fact is a fact only when this file has seen it.
A command counts when it ran here, in a clean worktree of a commit, with the exit code it returned.
An `ok` nothing proves is saved as `unknown`: a model asked "do the tests work" says yes.

The audit is kept in the database, it is a snapshot of one commit. `.sdlc/project.json` is versioned
and holds what outlives it: the commands and the ticket or the decision behind each gap.
"""
import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

import backlog_merge
import content
import junit
import state as runs
from state import Refused, line

SCHEMA = 1
# One item per area, always the same names: a repeated audit has to meet its own earlier tickets.
ITEMS = ("prepare", "tests", "e2e", "lint", "ci", "rules", "docs", "backlog", "deploy")
PROVEN_BY_RUN = ("prepare", "tests", "e2e", "lint")  # a config file does not prove that it works
COMMANDS = ("prepare", "test", "junit", "lint", "e2e")
STATES = ("ok", "missing", "broken", "unknown")
FIXES = ("none", "now", "ticket", "decision")
NOT_RUN = (124, 125, 126, 127)  # out of time, no report, not executable, not found
PREFIX = "sdlc-try-"
TICKET = re.compile(r"#?[A-Za-z0-9][A-Za-z0-9._#/-]*")


# --- a clean worktree -------------------------------------------------------------------------

def sweep(root):
    """A killed run leaves its worktree registered in the repository; nobody else will tidy it."""
    for entry in (runs.git("worktree", "list", "--porcelain", cwd=root) or "").splitlines():
        folder = Path(entry[9:]).parent if entry.startswith("worktree ") else None
        owner = folder and re.fullmatch(PREFIX + r"(\d+)-.*", folder.name)
        if not owner or folder.parent != Path(tempfile.gettempdir()).resolve():
            continue
        try:
            os.kill(int(owner.group(1)), 0)
        except ProcessLookupError:
            remove(root, folder)
        except OSError:
            pass


def remove(root, folder):
    runs.git("worktree", "remove", "--force", str(folder / "tree"), cwd=root)
    shutil.rmtree(folder, ignore_errors=True)
    runs.git("worktree", "prune", cwd=root)


@contextlib.contextmanager
def clean_worktree(commit):
    """The commit as a fresh clone would have it: no dependencies, no local configuration."""
    root, _ = runs.place()
    sweep(root)
    folder = Path(tempfile.mkdtemp(prefix=f"{PREFIX}{os.getpid()}-")).resolve()

    def stop(signum, _):
        raise SystemExit(128 + signum)

    previous = signal.signal(signal.SIGTERM, stop)
    try:
        # The project's own checkout hooks are meant for people, not for this copy.
        made = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "worktree", "add", "-q",
                               "--detach", str(folder / "tree"), commit],
                              cwd=root, capture_output=True, text=True)
        if made.returncode:
            raise Refused(f"no worktree of {commit}: {line(made.stderr)}")
        yield folder / "tree"
    finally:
        remove(root, folder)
        signal.signal(signal.SIGTERM, previous)


def execute(command, cwd, timeout, report=None):
    """(exit code, seconds, the end of the output)"""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    if report:
        command, env["SDLC_REPORT"] = junit.fill(command, report), str(report)
    began = time.monotonic()
    # A file, not a pipe: a server the command left behind would hold a pipe open for ever.
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(["sh", "-c", command], cwd=cwd, env=env, stdout=output,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                   start_new_session=True)
        try:
            code = process.wait(timeout)
        except subprocess.TimeoutExpired:
            code = 124
        finally:
            with contextlib.suppress(OSError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        size = output.seek(0, os.SEEK_END)
        output.seek(max(0, size - 8000))
        tail = output.read().decode("utf-8", "replace")
    return (code if code >= 0 else 128 - code), time.monotonic() - began, tail


@contextlib.contextmanager
def scratch():
    with tempfile.TemporaryDirectory(prefix="sdlc-report-") as folder:
        yield Path(folder).resolve()


def execute_tests(command, tree, timeout, report=None):
    """(exit code, the end of the output, the test cases or None)"""
    report = report or tree.parent / "junit.xml"
    report.unlink(missing_ok=True)
    code, _, tail = execute(command, tree, timeout, report)
    return code, tail, None if code == 124 else junit.read(report)


def attempt(commands, prepare, timeout):
    """Runs everything in one clean worktree. Returns 0 only when all of it did."""
    config = load()
    if prepare is None:
        prepare = config["commands"].get("prepare", "")
    if not commands:
        commands = [c for c in [config["commands"].get("test")] if c]
        if not commands:
            raise Refused("no command given and no `test` in .sdlc/project.json")
    root, _ = runs.place()
    commit = runs.git("rev-parse", "HEAD")
    if not commit:
        raise Refused("there is no commit yet, nothing to make a clean worktree of")
    worst = 0
    with clean_worktree(commit) as tree:
        for kind, command in [("prepare", prepare)] * bool(prepare) + [("run", c)
                                                                       for c in commands]:
            report = tree.parent / "junit.xml" if re.search(r"\{(report|unittest)\}", command) else None
            code, seconds, tail = execute(command, tree, timeout, report)
            if report and code != 124:
                cases = junit.read(report)
                if cases:
                    counts = Counter(c.state for c in cases)
                    tail += "\nreport: " + ", ".join(f"{n} {k}" for k, n in counts.items())
                    report.unlink()
                else:
                    code, tail = 125, tail + "\nreport: no test in it, or no file at all"
            with runs.opened() as db:
                db.execute("insert into trial(root, commit_id, kind, prepare, command, exit_code, "
                           "seconds, output, finished) values(?,?,?,?,?,?,?,?,?)",
                           (root, commit, kind, prepare, command, code, seconds, tail, runs.now()))
            print(f"$ {line(command)}\n{tail.rstrip()}\n→ {kind}: exit {code}"
                  f"{' (out of time)' if code == 124 else ''} · {seconds:.0f} s · saved\n")
            worst = worst or code
            if code and kind == "prepare":
                print("the rest did not run: the worktree is not prepared")
                break
    return worst


def trial(db, root, command, commit=None):
    return db.execute(
        "select * from trial where root=? and command=? and (? is null or commit_id=?) "
        "order by id desc limit 1", (root, command, commit, commit)).fetchone()


# --- the audit --------------------------------------------------------------------------------

def text(value):
    return isinstance(value, str) and bool(value.strip())


def parse(message):
    """The audit as the agent wrote it, or a refusal that says what to correct."""
    try:
        data = json.loads(message)
    except ValueError as error:
        raise Refused(f"it is not one JSON object ({error})") from None
    if not isinstance(data, dict) or set(data) != {"summary", "items", "commands"}:
        raise Refused("expected an object with exactly summary, items and commands")
    if not text(data["summary"]):
        raise Refused("summary must be a non-empty string")
    commands = data["commands"]
    if not isinstance(commands, dict) or set(commands) - set(COMMANDS) or \
            not all(isinstance(c, str) for c in commands.values()):
        raise Refused(f"commands may hold {', '.join(COMMANDS)}, each a string")
    items = data["items"]
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise Refused("items must be a list of objects")
    if sorted(str(i.get("id")) for i in items) != sorted(ITEMS):
        raise Refused(f"items must hold each of {', '.join(ITEMS)} exactly once")
    for item in items:
        name = item["id"]
        if set(item) != {"id", "state", "evidence", "finding", "impact", "fix", "proposal"}:
            raise Refused(f"{name}: expected exactly id, state, evidence, finding, impact, fix "
                          "and proposal")
        if item["state"] not in STATES:
            raise Refused(f"{name}: state must be one of {', '.join(STATES)}")
        if item["fix"] not in FIXES:
            raise Refused(f"{name}: fix must be one of {', '.join(FIXES)}")
        if not text(item["finding"]):
            raise Refused(f"{name}: finding must say what you found")
        gap = item["state"] != "ok"
        if gap and (item["fix"] == "none" or not text(item["impact"]) or
                    not text(item["proposal"])):
            raise Refused(f"{name}: {item['state']} needs an impact, a proposal and a fix")
        if not isinstance(item["impact"], str) or not isinstance(item["proposal"], str):
            raise Refused(f"{name}: impact and proposal must be strings")
        if not isinstance(item["evidence"], list) or not all(
                isinstance(e, dict) and len(e) == 1 and set(e) <= {"command", "path"}
                and all(map(text, e.values())) for e in item["evidence"]):
            raise Refused(f'{name}: evidence is a list of {{"command": "…"}} or {{"path": "…"}}')
    return data


def weigh(db, root, worktree, commit, item):
    """Fills in what the evidence really showed and takes back a state it does not carry."""
    proof, lost = [], []
    for e in item["evidence"]:
        if "path" in e:
            # A line number belongs to the reader, the file is what can be checked.
            file = Path(worktree, re.sub(r":\d+(-\d+)?$", "", e["path"]))
            inside = Path(worktree).resolve() in [file.resolve(), *file.resolve().parents]
            (proof if inside and file.exists() else lost).append(e)
        else:
            seen = trial(db, root, e["command"], commit)
            if seen:
                proof.append({**e, "exit": seen["exit_code"]})
            else:
                lost.append(e)
    codes = [e["exit"] for e in proof if "exit" in e]
    why = None
    if item["state"] == "ok":
        if any(codes):
            why = "a command in its evidence failed"
        elif not proof or (item["id"] in PROVEN_BY_RUN and not codes):
            why = "nothing proves it" + (
                ", it needs a command run by `project try`" if item["id"] in PROVEN_BY_RUN else "")
    elif item["state"] == "broken" and not any(codes) and not any("path" in e for e in proof):
        why = "nothing shows that it is broken"
    item = {**item, "evidence": proof}
    if lost:
        item["unproven"] = [next(iter(e.values())) for e in lost]
    if why:
        item.update(state="unknown", claimed=item["state"], why=why)
        if item["fix"] == "none":
            item.update(fix="decision", impact="nobody knows whether it works",
                        proposal="find out and run the audit again")
    return item


def save_audit(message):
    data = parse(message)
    root, worktree = runs.place()
    commit = runs.git("rev-parse", "HEAD")
    with runs.opened() as db:
        data["items"] = [weigh(db, root, worktree, commit, i)
                         for i in sorted(data["items"], key=lambda i: ITEMS.index(i["id"]))]
        db.execute("insert into audit(root, commit_id, result, finished) values(?,?,?,?)",
                   (root, commit, json.dumps(data, ensure_ascii=False), runs.now()))
    return show()


def last_audit():
    with runs.opened(create=False) as db:
        row = db and db.execute("select * from audit where root=? order by id desc limit 1",
                                (runs.place()[0],)).fetchone()
    return row and (json.loads(row["result"]), row)


# --- .sdlc/project.json -------------------------------------------------------------------------

def file():
    return Path(runs.place()[1]) / ".sdlc" / "project.json"


def load():
    """The settings; keys a person added stay in it and are written back as they were."""
    try:
        data = json.loads(file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"schema": SCHEMA, "commands": {}, "items": {}}
    except (OSError, ValueError) as error:
        raise Refused(f".sdlc/project.json cannot be read: {error}") from None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise Refused(f".sdlc/project.json: expected schema {SCHEMA}")
    for key in ("commands", "items"):
        if not isinstance(data.setdefault(key, {}), dict):
            raise Refused(f".sdlc/project.json: {key} must be an object")
    if not all(isinstance(c, str) for c in data["commands"].values()):
        raise Refused(".sdlc/project.json: every command must be a string")
    if not all(isinstance(i, dict) for i in data["items"].values()):
        raise Refused(".sdlc/project.json: every item must be an object")
    return data


def store(data):
    target = file()
    target.parent.mkdir(exist_ok=True)
    draft = target.with_name(f".project.json.{os.getpid()}")
    draft.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(draft, target)


def set_command(name, command, replace):
    data = load()
    current = data["commands"].get(name)
    if current == command:
        print(f"{name}: already set")
        return 0
    if current is not None and not replace:
        raise Refused(f"{name} is already set to {line(current)!r}; somebody chose that, so ask "
                      "the user and repeat with --replace")
    if command:  # an empty one says that nothing is needed
        with runs.opened() as db:
            seen = trial(db, runs.place()[0], command)
        if not seen:
            raise Refused(f"{line(command)!r} never ran in a clean worktree, "
                          "run it with `project try` first")
        if seen["exit_code"] in NOT_RUN or (name == "prepare" and seen["exit_code"]):
            raise Refused(f"{line(command)!r} ended with exit {seen['exit_code']} there, "
                          "such a command is of no use")
    data["commands"][name] = command
    store(data)
    print(f"{name}: {line(command) or 'nothing needed'}")
    return 0


def known(data):
    """Has anybody looked for the commands yet? That there are none is an answer too."""
    return "searched" in data or {"prepare", "junit"} <= set(data["commands"])


def searched(found):
    if not found.strip():
        raise Refused("say in one sentence what there is and what is missing")
    data = load()
    data["searched"] = found.strip()
    store(data)
    print("saved, nobody will look for the commands again")
    return 0


def keep(prepare, junit_command):
    """Saves what a ticket had to name by hand, when it ran in a clean worktree and nothing is
    saved yet. The next ticket does not have to look for it again."""
    data = load()
    if "junit" in data["commands"] or junit_command is None:
        return
    try:
        if prepare is not None and "prepare" not in data["commands"]:
            set_command("prepare", prepare, False)
        set_command("junit", junit_command, False)
        data = load()
        if known({"commands": data["commands"]}) and data.pop("searched", None):
            store(data)  # it says there are no tests, which this ticket has changed
    except Refused as why:
        print(f"not saved for the project: {why}")


def closed(ticket):
    """Has the ticket left the backlog? Another tracker cannot be asked from here."""
    with contextlib.suppress(OSError, UnicodeDecodeError):
        own = file().parent.parent / content.FOLDER / f"{ticket}.md"
        return bool(re.search(r"^\*\*Closed:\*\*", backlog_merge.header(own.read_text(encoding="utf-8")), re.M))
    try:
        archive = (file().parent.parent / "BACKLOG.done.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return bool(re.search(r"^###\s+" + re.escape(ticket) + r"(?![\w-])", archive, re.M))


def settled(item, entry):
    """Why nobody has to deal with the gap again, or None."""
    if entry.get("ticket") and not closed(entry["ticket"]):
        return f"filed as {line(entry['ticket'])}"
    if entry.get("decision") and entry.get("state") == item["state"]:
        return f"decided: {line(entry['decision'])}"
    return None


def settle(name, **entry):
    audit = last_audit()
    if not audit:
        raise Refused("there is no audit yet")
    item = next(i for i in audit[0]["items"] if i["id"] == name)
    if item["state"] == "ok":
        raise Refused(f"{name} is ok, there is nothing to settle")
    data = load()
    before = settled(item, data["items"].get(name, {}))
    if before and "ticket" in entry:
        raise Refused(f"{name} is already {before}")
    if "ticket" in entry and not TICKET.fullmatch(entry["ticket"]):
        raise Refused(f"{line(entry['ticket'])!r} is not a ticket ID")
    if "decision" in entry:
        if not entry["decision"].strip():
            raise Refused("a decision needs its reason")
        entry["state"] = item["state"]
    data["items"][name] = entry
    store(data)
    print(f"{name}: {settled(item, entry) or 'saved, but that ticket is already closed'}")
    return 0


def show():
    data = load()
    audit = last_audit()
    if audit:
        result, row = audit
        old = "" if row["commit_id"] == runs.git("rev-parse", "HEAD") else " · HEAD has moved since"
        print(f"audit of {row['commit_id'][:8]} · {row['finished'][:10]}{old}\n"
              f"{line(result['summary'])}")
        left = []
        for item in result["items"]:
            print(f"\n{item['id']}: {item['state']} · {line(item['finding'])}")
            if item.get("why"):
                print(f"  the audit said {item['claimed']}, but {item['why']}")
            for e in item["evidence"]:
                print(f"  {line(e['path'])}" if "path" in e else
                      f"  exit {e['exit']} · {line(e['command'])}")
            for claim in item.get("unproven", []):
                print(f"  NOT PROVEN: {line(claim)}")
            if item["state"] == "ok":
                continue
            entry = data["items"].get(item["id"], {})
            done = settled(item, entry)
            if not done:
                left.append(item["id"])
                if entry.get("ticket"):
                    print(f"  {line(entry['ticket'])} was closed and the gap is still here")
                elif entry.get("decision"):
                    print(f"  decided while it was {line(entry.get('state'))}: "
                          f"{line(entry['decision'])}")
            print(f"  impact: {line(item['impact'])}")
            print(f"  {done}" if done else f"  → {item['fix']}: {line(item['proposal'])}")
        for name, command in result["commands"].items():
            current = data["commands"].get(name)
            if current != command:
                print(f"\ncommand {name}: proposed {line(command) or 'nothing needed'}"
                      + ("" if current is None else f", SET BY HAND OR EARLIER: {line(current)}"))
        print(f"\nto settle: {', '.join(left) or 'nothing'}")
    else:
        print("no audit yet, /feature:setup makes one")
    if data.get("searched"):
        print(f"searched: {line(data['searched'])}")
    print("commands: " + (" · ".join(f"{line(k)}: {line(v) or 'nothing needed'}"
                                     for k, v in data["commands"].items()) or "none set"))
    return 0


def arguments(parser):
    actions = parser.add_subparsers(dest="action", required=True)
    trying = actions.add_parser("try", help="run commands in a clean worktree of HEAD and save how "
                                            "they ended; without any, the project's own test")
    trying.add_argument("run", nargs="*", metavar="COMMAND")
    trying.add_argument("--prepare", help="run first; the one in project.json when left out")
    trying.add_argument("--timeout", type=float, default=540, help="seconds for each command")
    actions.add_parser("audit", help="save an audit (JSON on stdin)")
    actions.add_parser("show", help="the last audit, what is settled and what is left")
    setting = actions.add_parser("set", help="write a command into .sdlc/project.json")
    setting.add_argument("name", choices=COMMANDS)
    setting.add_argument("value")
    setting.add_argument("--replace", action="store_true")
    actions.add_parser("searched", help="the commands were looked for, whatever was found"
                       ).add_argument("found")
    linking = actions.add_parser("link", help="the gap has a ticket")
    linking.add_argument("item", choices=ITEMS)
    linking.add_argument("ticket")
    deciding = actions.add_parser("decide", help="the user decided to leave the gap")
    deciding.add_argument("item", choices=ITEMS)
    deciding.add_argument("reason")


def main(args):
    if args.action == "try":
        return attempt(args.run, args.prepare, args.timeout)
    if args.action == "audit":
        return save_audit(sys.stdin.read())
    if args.action == "set":
        return set_command(args.name, args.value.strip(), args.replace)
    if args.action == "searched":
        return searched(args.found)
    if args.action == "link":
        return settle(args.item, ticket=args.ticket)
    if args.action == "decide":
        return settle(args.item, decision=args.reason)
    return show()
