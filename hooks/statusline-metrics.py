#!/usr/bin/env python3
"""statusLine: the always-on readout. `metrics-live.py` prints the event block
from the cache it wrote, and recomputes only when that cache has gone stale,
so the pass over the transcript happens on the order of once per 15s rather
than per render.

Free in context terms: statusline output is never sent to the model.

Prints the event block, unchanged, then the model name and the row from
lib-metrics-fmt.jq (what the block does not show), on two lines where one would
be cut off. `⛁ —` stands in for a part that failed to render. Prints the model
name and `⛁ warming up` while the cache is absent or short of the fields the
row needs. No session id in the payload, or no jq:
prints nothing. Fails open: any error exits 0, traced to the state repo's
metrics/hook-errors/ (lib/hooktrace.py).
"""
import json
import os
import shutil
import subprocess
import sys
import unicodedata

sys.dont_write_bytecode = True

import lib_state  # noqa: E402  (puts lib/ on sys.path; reads the event)

HOOK_DIR = os.path.dirname(os.path.realpath(__file__))
WARMING = "⛁ warming up"
FAILED = "⛁ —"
MARGIN = 4  # columns Claude Code keeps for itself


def say(text):
    sys.stdout.buffer.write(text.encode("utf-8"))
    sys.stdout.buffer.flush()


def shaped(cache):
    """True when the cache holds the fields the row needs. A cache written
    before they existed, or caught mid-write, must not render as nulls."""
    if not isinstance(cache, dict):
        return False
    dec = cache.get("decisions")
    return isinstance(dec, dict) and dec.get("total") is not None and cache.get("output_tokens") is not None


def width(text):
    """Terminal columns. ⚖ ⏱ ⚙ are one or two by font; counted as two."""
    return sum(2 if ch in "⚖⏱⚙" or unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def fit(where, counts):
    """One line, or two where one would be cut at the window's edge."""
    try:
        cols = int(os.environ.get("COLUMNS") or 80)
    except ValueError:
        cols = 80
    line = f"{where}  {counts}"
    return line if width(line) <= cols - MARGIN else f"{where}\n{counts}"


def main():
    # No jq means no readout rather than a broken statusline row.
    if not shutil.which("jq"):
        return
    ev = lib_state.event()
    sid = ev.get("session_id")
    sid = sid if isinstance(sid, str) else ""
    if not sid:
        return
    model = (ev.get("model") or {}).get("display_name") if isinstance(ev.get("model"), dict) else ""
    model = model if isinstance(model, str) else ""

    # Refreshes the cache when stale, and prints the block either way.
    block = ""
    try:
        p = subprocess.run([sys.executable, os.path.join(HOOK_DIR, "metrics-live.py"), "statusline", "15", "show"],
                           input=json.dumps(ev).encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        block = json.loads(p.stdout or b"{}").get("systemMessage") or ""
    except (OSError, ValueError) as e:
        lib_state.trace_failure("statusline-metrics", "statusLine", e, stage="refresh", once=True)

    # A custom statusline replaces the default row, so the model name it used
    # to carry has to come back from here.
    name = f"{model}  " if model else ""

    sd = lib_state.state_dir()
    path = None
    if sd:
        import state
        path = state.state_shard_path(f"{sd}/metrics/live", f"{sid}.json", sid)
    if not path or not os.path.isfile(path):
        say(name + WARMING)
        return
    try:
        with open(path, encoding="utf-8") as f:
            ok = shaped(json.load(f))
    except (OSError, ValueError):
        ok = False
    if not ok:
        say(name + WARMING)
        return

    p = subprocess.run(["jq", "-r", "-L", HOOK_DIR, 'include "lib-metrics-fmt"; row', path], capture_output=True)
    parts = p.stdout.decode("utf-8").splitlines()
    row = fit(name + parts[0], parts[1]) if p.returncode == 0 and len(parts) == 2 else name + FAILED
    say(f"{block or FAILED}\n{row}\n")


if __name__ == "__main__":
    lib_state.run_hook("statusline-metrics", "statusLine", main)
