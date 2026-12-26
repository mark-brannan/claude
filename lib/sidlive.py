#!/usr/bin/env python3
"""A session known only by the start of its id (the sid8 a work-item log line,
a claim stamp or a lock line carries), or by the worktree it sits in, read
through lib/state.py's holder_liveness.

The guard: dead is returned only for a session this machine's registry holds
an entry for, whose process is gone. A session the registry has no entry for
reads None (unseen), never dead: another machine's session has no entry here,
and neither has a running sub-agent, which the client does not register. The
caller falls back to the age of the holder's last mark and never frees an
unseen holder at once. A caller holding a sid8 has no worktree or cwd to scan
/proc for, so the registry is the only local evidence there is.

  sidlive.py tell <target> <what> [<link>]
      Tell a parked holder that its work was taken over; every path that
      takes work from one calls this once the work is its own, and the
      holder's next prompt shows it (hooks/takeover-notice.py). <target> is
      the holder's worktree path, or its id or the start of it. Each session
      here holding it that reads parked gets one notice, through
      hooks/takeover-notice.py write <its id> <what> [<link>], as this session
      (CLAUDE_CODE_SESSION_ID); with a link the writer also moves the card
      claim. Prints each id told, one a line; exit 0 whether or not anyone
      was told, 2 on a usage error: a notice never blocks a takeover. A live
      or waiting holder was not taken over, and a dead one never prompts
      again, so neither is told.

CLAUDE_SESSIONS_DIR and CLAUDE_PROC_ROOT point the tools' tests at fixtures,
TAKEOVER_NOTICE at a writer."""
import os
import subprocess
import sys
import time

import state

HERE = os.path.dirname(os.path.realpath(__file__))


_ROWS = {}


def _rows(reg):
    """The registry's entries, read once per process per directory: a
    `work-item list` asks for a verdict per holder, and each read opens
    every file in the directory. A process is short; reread() drops it."""
    if reg not in _ROWS:
        _ROWS[reg] = state._registry(reg)
    return _ROWS[reg]


def reread():
    _ROWS.clear()


def _liveness(sid, grace, rows, proc):
    """state.holder_liveness for a session id, over rows already read."""
    now_ms = time.time() * 1000
    best = "dead"
    for e in rows:
        if e.get("sessionId") != sid:
            continue
        others = [o for o in rows if o.get("pid") != e.get("pid") and o.get("sessionId") != sid]
        v = state._entry_liveness(e, others, grace, proc, now_ms)
        if state._LIVENESS_RANK[v] > state._LIVENESS_RANK[best]:
            best = v
    return best


def verdicts(target, grace=0, worktree=False):
    """{sessionId: dead | live | parked | waiting} for each session the
    registry here holds for target: the start of an id, or with worktree a
    worktree path (sessions whose cwd is in it, short of a worktree nested
    inside it). Empty for an empty target or one the registry does not know."""
    if not target:
        return {}
    reg = os.environ.get("CLAUDE_SESSIONS_DIR") or state.sessions_dir()
    proc = os.environ.get("CLAUDE_PROC_ROOT") or "/proc"
    rows = [e for e in _rows(reg) if isinstance(e.get("sessionId"), str) and e["sessionId"]]
    if worktree:
        t = os.path.realpath(target)
        ids = {e["sessionId"] for e in rows
               if isinstance(e.get("cwd"), str) and state._worktree_of(e["cwd"], t) == t}
    else:
        ids = {e["sessionId"] for e in rows if e["sessionId"].startswith(target)}
    return {i: _liveness(i, grace, _rows(reg), proc) for i in ids}


def verdict(prefix, grace=0):
    """dead | live | parked | waiting, or None when the registry here holds no
    session whose id starts with prefix (the most held verdict when several)."""
    best = None
    for v in verdicts(prefix, grace).values():
        if best is None or state._LIVENESS_RANK[v] > state._LIVENESS_RANK[best]:
            best = v
    return best


def status_at(sid):
    """The epoch second the session's status last changed, as the registry here has
    it, or None. For a session that reads waiting, that is when its dialog opened."""
    reg = os.environ.get("CLAUDE_SESSIONS_DIR") or state.sessions_dir()
    at = max((state._ms(e, "statusUpdatedAt") for e in _rows(reg) if e.get("sessionId") == sid), default=0)
    return at / 1000 if at else None


def tell(target, what, link="", taker=None):
    """Send each parked holder of target (a worktree when it holds a path
    separator, else an id prefix) one notice; the ids told, sorted. A writer
    that fails or is missing skips that holder, never raises."""
    taker = taker or os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not taker or not what:
        return []
    writer = os.environ.get("TAKEOVER_NOTICE") or os.path.join(HERE, "..", "hooks", "takeover-notice.py")
    told = []
    for sid, v in sorted(verdicts(target, worktree=os.sep in target).items()):
        if v != "parked" or sid == taker:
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
        print("usage: sidlive.py tell <worktree-or-session-id> <what> [<link>]", file=sys.stderr)
        return 2
    if not os.environ.get("CLAUDE_CODE_SESSION_ID"):
        print("sidlive.py: no CLAUDE_CODE_SESSION_ID (run inside a session)", file=sys.stderr)
        return 2
    for sid in tell(argv[1], argv[2], argv[3] if len(argv) > 3 else ""):
        print(sid)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
