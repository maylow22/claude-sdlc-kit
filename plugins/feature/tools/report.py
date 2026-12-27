"""The JSON a checking agent returns: what shape it has and why one cannot be saved.

The shape guarantees a form, not the truth. What can be checked as a fact is checked here (the
files exist, the verdict agrees with the findings); the result of a test run is taken from
`sdlc.py test`, never from an agent.
"""
import difflib
import json
import os
import re

# agent type -> (step, verdict -> does it need a serious finding, serious severities, the others)
AGENTS = {
    "feature:plan-reviewer": ("plan-review", {"PASS": False, "CHANGES": True},
                              ("blocking",), ("should-fix",)),
    "feature:e2e-tester": ("e2e", {"PASS": False, "SKIPPED": False, "FAIL": True},
                           ("change", "pre-existing"), ()),
    "feature:linter": ("lint", {"CLEAN": False, "HANDBACK": True}, ("handback",), ()),
    "feature:reviewer": ("review", {"PASS": False, "CHANGES": True},
                         ("blocker", "major"), ("minor",)),
    "feature:doc-writer": ("docs", {"WRITTEN": False, "NOTHING": False}, (), ("note",)),
    "feature:security-reviewer": ("security", {"PASS": False, "CHANGES": True},
                                  ("critical", "high"), ("medium", "low", "info")),
}
FORK = "fork"  # writes the plan and the code; it judges nothing, so it has no verdict
STEP_AGENT = {spec[0]: agent for agent, spec in AGENTS.items()}
WORKFLOWS = {"feature:plan-review": "plan-review", "feature:code-review": "review",
             "feature:security-review": "security"}
FIELDS = {"status", "verdict", "summary", "findings", "files", "notes", "question", "options"}
FINDING = {"severity", "where", "what", "fix"}
# The worst one speaks for a step that several agents worked on.
WEIGHT = ("FAIL", "CHANGES", "HANDBACK", "WRITTEN", "PASS", "CLEAN", "SKIPPED", "NOTHING")


def shape(agent):
    if agent == FORK:
        return ('{"status": "done", "summary": "<one sentence>", "files": ["<path you created or '
                'changed>"], "notes": ["<text>"]}, or when you cannot go on without a decision '
                '{"status": "question", "summary": "<how far you got>", "question": "<text>", '
                '"options": ["<answer>"]}')
    _, verdicts, serious, other = AGENTS[agent]
    return ('{"status": "done", "verdict": "%s", "summary": "<one sentence>", "findings": '
            '[{"severity": "%s", "where": "<file:line>", "what": "<what is wrong>", '
            '"fix": "<the fix>"}], "files": ["<path you created or changed>"], "notes": ["<text>"]}'
            % ("|".join(verdicts), "|".join(serious + other)))


def strings(value):
    return isinstance(value, list) and all(isinstance(v, str) and v.strip() for v in value)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def parse(agent, message, root):
    """Returns (report, None), or (None, why it cannot be saved)."""
    try:
        data = json.loads(re.sub(r"\A```(?:json)?\s*|\s*```\Z", "", (message or "").strip()))
    except ValueError as error:
        return None, f"it is not one JSON object ({error})"
    if not isinstance(data, dict):
        return None, "it is not a JSON object"
    unknown = sorted(set(data) - FIELDS)
    if unknown:
        return None, f"unknown fields {unknown}"
    if not text(data.get("summary")):
        return None, "summary must be a non-empty string"
    if data.get("status") == "question":
        if not text(data.get("question")) or not strings(data.get("options", [])):
            return None, "a question needs its text in 'question' and 'options' as strings"
        return data, None
    if data.get("status") != "done":
        return None, "status must be done or question"
    if agent == FORK:
        if data.get("verdict") or data.get("findings"):
            return None, "a verdict and findings belong to the checks, not to the author"
        return facts(data, root)
    _, verdicts, serious, other = AGENTS[agent]
    verdict = data.get("verdict")
    if not isinstance(verdict, str) or verdict not in verdicts:
        return None, f"verdict must be one of {', '.join(verdicts)}"
    findings = data.get("findings", [])
    if not isinstance(findings, list):
        return None, "findings must be a list"
    for i, finding in enumerate(findings):
        if not isinstance(finding, dict) or set(finding) - FINDING:
            return None, f"findings[{i}] must be an object with {', '.join(sorted(FINDING))}"
        if finding.get("severity") not in serious + other:
            return None, f"findings[{i}].severity must be one of {', '.join(serious + other)}"
        if not text(finding.get("what")) or not text(finding.get("where")):
            return None, f"findings[{i}] needs 'where' and 'what'"
        if not isinstance(finding.get("fix", ""), str):
            return None, f"findings[{i}].fix must be a string"
    grave = [f["severity"] for f in findings if f["severity"] in serious]
    if verdicts[verdict] and not grave:
        return None, f"{verdict} needs a finding of severity {' or '.join(serious)}"
    if grave and not verdicts[verdict]:
        return None, f"{verdict} contradicts a finding of severity {grave[0]}"
    if (verdict == "WRITTEN") != bool(data.get("files")) and verdict in ("WRITTEN", "NOTHING"):
        return None, f"{verdict} does not agree with files"
    return facts(data, root)


def facts(data, root):
    files, notes = data.get("files", []), data.get("notes", [])
    if not strings(files) or not strings(notes):
        return None, "files and notes must be lists of non-empty strings"
    gone = [f for f in files if not os.path.exists(os.path.join(root, f))]
    if gone:
        return None, f"these files do not exist: {gone} (name a deleted one in notes)"
    return data, None


def worst(verdicts):
    return min(verdicts, key=WEIGHT.index) if verdicts else None


def repeated(before, after):
    """A finding that came back: about the same file and in nearly the same words, or None."""
    def file(finding):
        return re.split(r"[:\s]", finding["where"].strip())[0]

    for new in after:
        for old in before:
            if file(new) == file(old) and difflib.SequenceMatcher(
                    None, old["what"].lower(), new["what"].lower()).ratio() >= 0.6:
                return f"{new['where']} — {new['what']}"
    return None
