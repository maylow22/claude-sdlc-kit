"""What the product looks like right now, as a git tree, committed or not.

HEAD cannot tell whether a check still holds: the work is committed only at the end. The tree covers
new and changed files alike and is the same before and after the commit. Two of them can be compared
with `git diff`, which is how a check sees only what is new since it looked last.
"""
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

# Tickets and the paperwork of the run: they change after the last check and prove nothing.
TRACKERS = ("TODO.md", "ISSUES.md", "serviceDesk.md")  # a project may keep its work there, in a shape of its own
OLD = ("BACKLOG.md", "BACKLOG.done.md")  # the backlog before it had a file per ticket, see backlog_convert.py
BACKLOGS = (*OLD, *TRACKERS)
# Where every ticket has a file of its own. Only those names: a product may have a folder called so.
FOLDER = "backlog"
APART = (".sdlc", *BACKLOGS, f"{FOLDER}/README.md", f":(glob){FOLDER}/[A-Za-z]*-[0-9]*.md")


def is_backlog(path):
    return str(path) in BACKLOGS or bool(
        re.fullmatch(FOLDER + r"/(README|[A-Za-z][A-Za-z0-9]*-\d+)\.md", str(path)))


def tree(worktree):
    """The ID of the tree, or None when git cannot make one."""
    if worktree and not os.path.isdir(worktree):
        return None
    def git(*args, **env):
        done = subprocess.run(["git", *args], cwd=worktree, capture_output=True, text=True,
                              env={**os.environ, **env})
        return done.stdout.strip() if done.returncode == 0 else None

    index = git("rev-parse", "--path-format=absolute", "--git-path", "index")
    if not index:
        return None
    with tempfile.TemporaryDirectory() as folder:
        # A copy: the user's own index with what they have staged stays as it is.
        mine = str(Path(folder, "index"))
        if os.path.exists(index):
            shutil.copy2(index, mine)
        if git("add", "-A", "--", ".", GIT_INDEX_FILE=mine) is None:
            return None
        git("rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", *APART, GIT_INDEX_FILE=mine)
        return git("write-tree", GIT_INDEX_FILE=mine) or None
