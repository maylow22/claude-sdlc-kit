"""What a run has cost so far, counted from the transcripts of its sessions.

In input tokens: every kind is weighted by how its price relates to theirs (output 5, writing the
cache 1.25, reading it 0.1). Those ratios hold across the models, a list of prices would go stale.
"""
import json
from pathlib import Path

import project
import state as runs

WEIGHT = {"output_tokens": 5, "cache_creation_input_tokens": 1.25, "cache_read_input_tokens": 0.1,
          "input_tokens": 1}
LIMIT = 5_000_000  # about five small tickets; a project changes it in .sdlc/project.json


def measure(transcript, since):
    """Weighted tokens of a session and everything it launched, from the given moment on."""
    main = Path(transcript)
    seen = {}
    for file in [main, *main.with_suffix("").rglob("*.jsonl")]:
        try:
            lines = file.open(encoding="utf-8", errors="replace")
        except OSError:
            continue
        with lines:
            for text in lines:
                if '"usage"' not in text:
                    continue
                try:
                    entry = json.loads(text)
                    message = entry["message"]
                    if entry["type"] != "assistant" or entry["timestamp"][:19] < since[:19]:
                        continue
                    cost = sum(w * (message["usage"].get(k) or 0) for k, w in WEIGHT.items())
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
                # One answer is written in several rows, and a fork the user made repeats some.
                seen[message.get("id")] = max(cost, seen.get(message.get("id"), 0))
    return round(sum(seen.values()))


def update(db, run, session, transcript):
    if transcript:
        db.execute("insert or replace into spent values(?,?,?)",
                   (run["id"], session, measure(transcript, run["created"])))


def total(db, run):
    return db.execute("select coalesce(sum(tokens), 0) from spent where run=?",
                      (run["id"],)).fetchone()[0]


def limit():
    try:
        value = (project.load().get("limits") or {}).get("tokens")
    except (runs.Refused, AttributeError):
        value = None
    return value if isinstance(value, int) and value > 0 else LIMIT


def over(db, run):
    """Why the next step has to wait for the user, or None. Their answer buys another round."""
    spent, step = total(db, run), limit()
    if spent <= (run["cap"] or step):
        return None
    # The limit is reached in the middle of the code too, so any answer since then counts.
    if run["capped"] is not None and db.execute(
            "select 1 from decision where run=? and kind='question' and id>? and answered_by='user'",
            (run["id"], run["capped"])).fetchone():
        runs.touch(db, run, cap=spent + step, capped=None)
        return None
    if run["capped"] is None:
        last = db.execute("select coalesce(max(id), 0) from decision").fetchone()[0]
        runs.touch(db, run, capped=last)
    return (f"{run['ticket']} has used {show(spent)} tokens, its limit is "
            f"{show(run['cap'] or step)}. Ask the user whether to go on (it adds another "
            f"{show(step)}), to finish it differently, or to drop it. `limits.tokens` in "
            ".sdlc/project.json changes the limit for the project")


def show(tokens):
    return f"{tokens / 1e6:.1f} M" if tokens >= 1e6 else f"{tokens / 1e3:.0f} k"
