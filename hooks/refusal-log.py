#!/usr/bin/env python3
"""Stop, SubagentStop and StopFailure hook: log each API refusal the
transcript holds, one row per refused request, to the state repo's
metrics/refusals/ (lib/refusals.py has the row and the two forms).

No hook event fires on a refusal: it is not an API error, so StopFailure
does not see it, and Claude Code goes on with the turn (a retry, or a
fallback to another model). So this reads the transcript when a turn or a
sub-agent ends: the session's own at Stop and StopFailure, the sub-agent's
(agent_transcript_path) at SubagentStop. A request already logged for the
session is skipped, so the three events and every later Stop write each
refusal once.

A new row says so in one systemMessage line, shown to whoever is there.
Records only: it never rewords, retries or routes around a refusal. Fails
open: an error is traced to metrics/hook-errors/ (lib_state.run_hook) and
the session ends as it would have.
"""
import os
import sys

sys.dont_write_bytecode = True

import lib_state  # noqa: E402  (puts lib/ on sys.path)


def main(ev):
    import hookio
    import refusals

    sid = str(ev.get("session_id") or "")
    agent = str(ev.get("agent_id") or "") if ev.get("agent_transcript_path") else ""
    path = str(ev.get("agent_transcript_path") or ev.get("transcript_path") or "")
    sd = lib_state.state_dir()
    if not sid or not path or not sd or not os.path.isfile(path):
        return
    new = refusals.record(sd, sid, refusals.scan(path, agent_id=agent))
    if new:
        cats = ", ".join(sorted({r["category"] for r in new}))
        who = f"sub-agent {agent}" if agent else "this session"
        hookio.emit({"systemMessage": f"refusal-log: {len(new)} API refusal(s) in {who} ({cats}) logged to "
                                      f"metrics/refusals; `refusal-digest` lists them for reporting"})


if __name__ == "__main__":
    event = lib_state.event()
    lib_state.run_hook("refusal-log", str(event.get("hook_event_name") or "Stop"), lambda: main(event))
