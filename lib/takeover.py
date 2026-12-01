#!/usr/bin/env python3
"""Tell a parked holder that its work was taken over. Every path that takes
work from a parked holder calls this once the work is its own; the holder's
next prompt shows the notice (hooks/takeover-notice.py).

  takeover.py tell <target> <what> [<link>]
      <target> is the holder's worktree path, or its session id or the start
      of it (the sid8 a work-item log line carries). Each session on this
      machine holding <target> that reads parked is sent one notice, through
      hooks/takeover-notice.py write <its id> <what> [<link>], as this session
      (CLAUDE_CODE_SESSION_ID). With a link the writer also moves the card
      claim. Prints each id told, one a line. Exits 0 whether or not anyone
      was told, 2 on a usage error: a notice never blocks a takeover.

Only parked holders are told. A live or waiting holder was not taken over,
and a dead one never prompts again, so its notice would sit undelivered.
TAKEOVER_NOTICE names the writer for tests; CLAUDE_SESSIONS_DIR and
CLAUDE_PROC_ROOT point the registry and /proc at fixtures, as for sidlive.
"""
import os
import subprocess
import sys

import state

HERE = os.path.dirname(os.path.realpath(__file__))


def parked(target):
    """The ids of the sessions on this machine holding target that read
    parked, sorted. A target with a path separator is a worktree, else an id
    prefix; an empty one holds nothing."""
    if not target:
        return []
    reg = os.environ.get("CLAUDE_SESSIONS_DIR") or state.sessions_dir()
    proc = os.environ.get("CLAUDE_PROC_ROOT") or "/proc"
    rows = [e for e in state._registry(reg) if isinstance(e.get("sessionId"), str) and e["sessionId"]]
    if os.sep in target:
        t = os.path.realpath(target)
        ids = {e["sessionId"] for e in rows
               if isinstance(e.get("cwd"), str) and state._worktree_of(e["cwd"], t) == t}
    else:
        ids = {e["sessionId"] for e in rows if e["sessionId"].startswith(target)}
    return sorted(i for i in ids if state.holder_liveness(i, 0, reg, proc) == "parked")


def tell(target, what, link="", taker=None):
    """Send each parked holder of target one notice; the ids told. Never
    raises on a writer that fails or is missing: that holder is skipped."""
    taker = taker or os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not taker or not what:
        return []
    writer = os.environ.get("TAKEOVER_NOTICE") or os.path.join(HERE, "..", "hooks", "takeover-notice.py")
    told = []
    for sid in parked(target):
        if sid == taker:
            continue
        argv = [sys.executable, writer, "write", sid, what] + ([link] if link else [])
        try:
            r = subprocess.run(argv, env={**os.environ, "CLAUDE_CODE_SESSION_ID": taker},
                               stdout=subprocess.DEVNULL, timeout=60)
        except (OSError, subprocess.SubprocessError):
            continue
        if r.returncode != 2:  # 2 is the writer's usage refusal; with a link, a refused claim still wrote
            told.append(sid)
    return told


def main(argv):
    if argv[:1] != ["tell"] or not 3 <= len(argv) <= 4 or not argv[1] or not argv[2]:
        print("usage: takeover.py tell <worktree-or-session-id> <what> [<link>]", file=sys.stderr)
        return 2
    if not os.environ.get("CLAUDE_CODE_SESSION_ID"):
        print("takeover.py: no CLAUDE_CODE_SESSION_ID (run inside a session)", file=sys.stderr)
        return 2
    for sid in tell(argv[1], argv[2], argv[3] if len(argv) > 3 else ""):
        print(sid)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
