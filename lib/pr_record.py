"""Where an agent's PR record lives: the one contract between
pr-ownership-context.py, which writes it, and pr-threads-gate.py, which reads
it at that agent's finish. Imported, never run directly; stdlib only.

The main session's record is $TMPDIR/claude-pr-threads.<session>; a
sub-agent's, whose payload carries agent_id beside the parent's session_id,
is ...<session>.<agent_id>.
"""
import os
import re


def safe(s):
    """s as a file-name part: anything outside [A-Za-z0-9_-] becomes _."""
    return re.sub(rb"[^A-Za-z0-9_-]", b"_", s.encode("utf-8")).decode()


def path(session_id, agent_id=""):
    """The record for this agent, or "" without a session id."""
    if not session_id:
        return ""
    name = f"claude-pr-threads.{safe(session_id)}" + (f".{safe(agent_id)}" if agent_id else "")
    return os.path.join(os.environ.get("TMPDIR") or "/tmp", name)
