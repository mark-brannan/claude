"""Where a hook leaves the error it swallowed, and how a later session reads
it back. Imported, never run directly; stdlib only (state.py beside it).

A hook never blocks a tool call on its own bug, but stderr from a hook that
exits 0 reaches no one. So each swallowed error becomes one JSON line in the
state repo's metrics/hook-errors/, sharded by session like the other metrics
files, and hooks/session-start-hook-errors.py and bin/self-check read it back.
The one home for the writer (claude#241); every ported hook calls trace().

Row: {"ts", "hook", "event", "session_id", "stage", "error", "host"}. The state
repo is shared, so host says whose error it is, and each machine reads its own.
A cloud session's host is "cloud": its machine is gone by the next read, so
every machine reads those, and a row from before the field.
"""
import os
import socket
import sys
import time

import jsonl
import state
import when

SUBDIR = "metrics/hook-errors"
ERROR_MAX = 500
CLOUD = "cloud"


def this_host():
    if os.environ.get("CLAUDE_CODE_REMOTE") == "true":
        return CLOUD
    return socket.gethostname().split(".")[0]


def _seen(path, hook, stage, error):
    """True when the file already holds a row for this hook, stage and error."""
    try:
        for r in jsonl.read(path):
            if isinstance(r, dict) and (r.get("hook"), r.get("stage"), r.get("error")) == (hook, stage, error):
                return True
    except OSError:
        pass
    return False


def trace(hook, stage, err, session_id="", event="", once=False, state_dir=None):
    """Record one swallowed error. once: skip it when the session already
    traced the same hook, stage and error, for an error that would repeat on
    every call (a bad setting). state_dir: for a caller that was handed one.
    stderr only when the write fails too. Never raises."""
    sid = str(session_id or os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
    error = f"{type(err).__name__}: {err}"[:ERROR_MAX]
    row = {"ts": when.stamp(), "hook": hook, "event": event, "session_id": sid,
           "stage": stage, "error": error, "host": this_host()}
    line = jsonl.dumps(row)
    try:
        sd = state_dir or state.state_dir()
        if not sd:
            raise OSError("no state dir")
        path = state.state_shard_path(f"{sd}/{SUBDIR}", f"{sid or 'unknown'}.jsonl", sid)
        if once and _seen(path, hook, stage, error):
            return
        jsonl.append(path, row)
    except Exception as e2:  # noqa: BLE001 -- the last place left to say it
        print(f"{hook}: {line} (trace not written: {e2})", file=sys.stderr)


def _list(d, want_dirs):
    try:
        return [n for n in os.listdir(d)
                if os.path.isdir(f"{d}/{n}") == want_dirs and (want_dirs or n.endswith(".jsonl"))]
    except OSError:
        return []


def recent(state_dir, since_seconds=86400, now=None, host=None):
    """Rows traced in the last since_seconds that are host's to read (default:
    this machine), oldest first; unreadable files and lines are skipped."""
    mine = {(host or this_host()).lower(), CLOUD, ""}
    now = time.time() if now is None else now
    cutoff = when.stamp(now - since_seconds)
    d = f"{state_dir}/{SUBDIR}"
    rows = []
    for sub in (d, *(f"{d}/{n}" for n in _list(d, True))):
        for name in _list(sub, False):
            path = f"{sub}/{name}"
            try:
                if os.path.getmtime(path) < now - since_seconds:
                    continue
                for row in jsonl.read(path):
                    if isinstance(row, dict) and str(row.get("ts", "")) >= cutoff \
                            and str(row.get("host") or "").lower() in mine:
                        rows.append(row)
            except OSError:
                continue
    return sorted(rows, key=lambda r: str(r.get("ts", "")))


def summary(rows):
    """One line naming each hook that traced, its count and its newest error.
    '' for none."""
    by = {}
    for r in rows:
        by.setdefault(str(r.get("hook", "?")), []).append(r)
    parts = []
    for hook, rs in sorted(by.items()):
        last = rs[-1]
        err = str(last.get("error", "")).replace("\n", " ")[:100]
        parts.append(f"{hook} x{len(rs)} (latest, stage {last.get('stage', '?')}: {err})")
    return "; ".join(parts)
