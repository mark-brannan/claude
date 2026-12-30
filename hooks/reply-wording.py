#!/usr/bin/env python3
"""Stop: have a long or hard-to-read chat reply written again, once.

Checks last_assistant_message with lib/wording.py's rules and logs a row for
every reply, without its text (the row: lib/wording.py). A reply over
`wording.reply_over_words`, or with `wording.reply_matches` matches, goes back
with the report and a limit of `wording.reply_ask_words`; any other is only
logged. In a curia sitting length does not count. `wording.replies: false` in
config.json turns all of it off.

Once per turn: on the Stop after any hook's block (stop_hook_active) the reply
is logged and never sent back. Stop hooks run side by side and their messages
reach the agent together, so when another one blocks too, one reply answers
both; REASON says how.

A person's session only: not a sub-agent's (it ends on SubagentStop), not a
headless or background one. Fails open, traced (lib/hooktrace.py).
"""
import glob
import os
import sys

sys.dont_write_bytecode = True

import lib_state  # noqa: E402  (puts lib/ on sys.path; reads the event)

REASON = (
    "reply-wording: this reply is hard to read ({why}). Write it again now, once, as a whole reply "
    "that stands alone{limit}. Keep the facts, the links and any question to the user; leave out that "
    "it is a rewrite. Start no other work for it. If another Stop message came with this one, do what "
    "it asks first and write that turn's closing reply this way. This check does not fire twice in a turn."
)


def unattended():
    """No person reads this session's chat: claude -p, the SDK, a background session."""
    env = os.environ
    return env.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk-") or env.get("CLAUDE_CODE_SESSION_ATTENDED") == "0"


def stamp_of(path, sid):
    """The time beside sid in a curia's LIVE or CLOSED file, "" when it names another."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            named, _, at = f.read().strip().partition(" ")
    except OSError:
        return ""
    return at if named == sid else ""


def in_curia(state_dir, sid):
    """Is this session sitting in a curia: named in a LIVE it has not closed since?"""
    for live in glob.glob(os.path.join(state_dir, "curia", "*", "LIVE")):
        opened = stamp_of(live, sid)
        if opened and stamp_of(os.path.join(os.path.dirname(live), "CLOSED"), sid) < opened:
            return True
    return False


def main():
    ev = lib_state.event()
    text, sid = ev.get("last_assistant_message"), ev.get("session_id")
    if not isinstance(text, str) or not text.strip() or not isinstance(sid, str) or not sid:
        return
    if ev.get("agent_id") or unattended():
        return
    import config  # lib/, on sys.path once lib_state is imported
    import wording
    if not config.get("wording.replies"):
        return
    state_dir = lib_state.state_dir()
    hookio = lib_state.hookio
    curia = in_curia(state_dir, sid)
    row = wording.reply_and_log(state_dir, sid, str(ev.get("transcript_path") or ""), text,
                                again=hookio.stop_hook_active(ev), curia=curia)
    if not row:
        return
    n = len(row["matches"])
    why = f"{row['words']} words" + (f", {n} wording match{'es' if n > 1 else ''}" if n else "")
    limit = "" if curia else f", in {config.get('wording.reply_ask_words')} words or fewer"
    lines = [REASON.format(why=why, limit=limit), *(f"  {ln}" for ln in wording.report(row["matches"]))]
    hookio.emit(hookio.block("\n".join(lines)))


if __name__ == "__main__":
    lib_state.run_hook("reply-wording", "Stop", main)
