#!/usr/bin/env python3
"""PostToolUse, Bash: append one JSON line per real git commit, so commits are
traceable back to the session and machine that made them.

Fires on every Bash call and returns at once unless the command text holds
`git` and, later on the same line, `commit`. languette's scanner then says
whether a `git commit` runs, so one in a quote, a comment, a heredoc or an
argument (`git log --grep=commit`) is not logged; with no scanner the text
match decides. It filters on the command text, not the matcher (matcher-side
filtering does not work here: the matcher is shared with the git-event
measure hook).

One line, in the state dir's commits.jsonl:
    {"ts":"2026-01-01T00:00:00Z","session_id":"...","remote_session_id":"",
     "repo":"claude","branch":"main","commit":"<sha>","claude_code_version":""}
repo is the checkout's top-level directory name; commit is HEAD after the
call. The state dir is session content, kept in the private state repo and
never in this public one; lib/state.py says where it is.

Prints nothing. Fails open: any error exits 0 and the call is untouched, but
it is traced to the state repo's metrics/hook-errors/ (lib/hooktrace.py). A quiet exit (no cwd, not a repo, no commit yet) is
not an error.
"""
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True

import lib_state  # noqa: E402  (puts lib/ on sys.path; reads the state dir and the event)

COMMIT = re.compile(r"\bgit\b.*\bcommit\b")  # per line: `.` does not cross a newline
# git's global options that take the next word as their value.
VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--attr-source"}
SCAN_TIMEOUT = 10


def commits(cmd):
    """True when the command runs `git commit`, or there is no scanner to ask."""
    root = lib_state.languette_root()
    if not root:
        return True
    scanner = os.path.join(root, "languette", "__main__.py")
    try:
        p = subprocess.run([sys.executable, "-I", scanner, "scan", "--command", "(^|/)git$"],
                           input=cmd, capture_output=True, text=True, timeout=SCAN_TIMEOUT)
        if p.returncode:
            return True
        segments = json.loads(p.stdout)["segments"]
        return any(subcommand([w["text"] for w in seg["words"][1:]]) == "commit" for seg in segments)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return True


def subcommand(args):
    """git's subcommand, past its global options; "" when there is none."""
    args = iter(args)
    for a in args:
        if a in VALUE_OPTS:
            next(args, None)
        elif not a.startswith("-"):
            return a
    return ""


def main():
    ev = lib_state.event()
    if ev.get("tool_name") != "Bash":
        return
    cmd = str((ev.get("tool_input") or {}).get("command") or "")
    if not COMMIT.search(cmd) or not commits(cmd):
        return
    cwd = str(ev.get("cwd") or "")
    if not cwd:
        return
    if not os.path.isdir(cwd):
        raise NotADirectoryError(f"cwd {cwd!r} is not a directory")

    import gitrun
    import when
    if not gitrun.ok("rev-parse", "--git-dir", cwd=cwd):
        return  # not a repo: the commit was elsewhere
    head = gitrun.run("rev-parse", "HEAD", cwd=cwd)
    if head.returncode:
        return  # a repo with no commit yet
    top = gitrun.out("rev-parse", "--show-toplevel", cwd=cwd)
    sid = ev.get("session_id")
    if sid is None or sid is False:
        sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")

    sd = lib_state.state_dir()
    if not sd:  # no state lib here (lib_state said why on stderr): nowhere to log
        return
    row = {
        "ts": when.stamp(),
        "session_id": str(sid),
        "remote_session_id": os.environ.get("CLAUDE_CODE_REMOTE_SESSION_ID", ""),
        "repo": os.path.basename(top or cwd),
        "branch": gitrun.out("rev-parse", "--abbrev-ref", "HEAD", cwd=cwd),
        "commit": head.stdout.strip(),
        "claude_code_version": os.environ.get("CLAUDE_CODE_VERSION", ""),
    }
    import jsonl
    jsonl.append(os.path.join(sd, "commits.jsonl"), row)


if __name__ == "__main__":
    lib_state.run_hook("log-commit", "PostToolUse", main)
