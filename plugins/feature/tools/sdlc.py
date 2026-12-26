#!/usr/bin/env python3
"""Checks and approves the requirements of a ticket in `.sdlc/<ticket>/`.

    sdlc.py check   .sdlc/BL-7 [--approved]
    sdlc.py approve .sdlc/BL-7 --by user|yolo

The format is described in skills/requirements/SKILL.md. A model writes the file, this script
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
import sys
from pathlib import Path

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


def squash(text):
    return " ".join(text.split())


def line(text):
    """One printable line: the texts come from tickets, a terminal must not obey them."""
    return "".join(c for c in squash(str(text)) if c.isprintable())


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


def backlog_section(root, source):
    """The ticket as the backlog has it, or None when there is nothing to compare with."""
    name = source.get("file", "BACKLOG.md")
    heading = re.compile(r"^###\s+" + re.escape(source["ref"]) + r"(?![\w-]).*$", re.M)
    for candidate in (root / name, root / "BACKLOG.done.md"):
        if root.resolve() not in candidate.resolve().parents:
            continue
        try:
            content = candidate.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        match = heading.search(content)
        if match:
            return re.split(r"^#{1,3}\s|^<!--", content[match.end():], maxsplit=1, flags=re.M)[0]
    return None


def whole_field(section, text):
    """Is the text one whole `**Label:**` field? A quote cut short would hide what it left out."""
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
        section = backlog_section(folder.parent.parent, source)
        if section is None:
            notes.append(f"{line(source['ref'])} not found in the backlog, "
                         "the source text was not compared")
        elif not whole_field(section, source["text"]):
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


def approve(folder, who):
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


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Requirements of a ticket in .sdlc/<ticket>/")
    commands = parser.add_subparsers(dest="command", required=True)
    checking = commands.add_parser("check", help="print the requirements and what is wrong")
    checking.add_argument("folder", type=Path)
    checking.add_argument("--approved", action="store_true",
                          help="also fail when the current content is not approved")
    approving = commands.add_parser("approve", help="record the approval of the current content")
    approving.add_argument("folder", type=Path)
    approving.add_argument("--by", choices=("user", "yolo"), required=True)
    args = parser.parse_args(argv)
    folder = args.folder.absolute()
    if folder.parent.name != ".sdlc" or not TICKET.fullmatch(folder.name):
        return fail([f"{line(args.folder)} is not a .sdlc/<ticket> folder"])
    if args.command == "check":
        return check(folder, args.approved)
    return approve(folder, args.by)


if __name__ == "__main__":
    sys.exit(main())
