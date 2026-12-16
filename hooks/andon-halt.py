#!/usr/bin/env python3
"""PreToolUse: while the andon cord is pulled (bin/andon), refuse every tool call but reads, stops and `andon`.

The settings.json wrapper runs this only when ~/.local/state/andon/pulled exists, and denies if this file is missing.
"""
import json
import os
import re
import shlex
import sys
from pathlib import Path

MARK = Path(os.environ.get("ANDON_STATE", Path.home() / ".local/state/andon")) / "pulled"
READS = {"Read", "Grep", "Glob", "LS", "ToolSearch", "TaskStop", "KillShell", "TaskOutput"}
UI = ("mcp__ccd_turn__",)  # the task list and wrap-up box: how a halted agent tells the user
ANDON = re.compile(r"^\s*(?:(?:~|/home/[^/\s]+|/Users/[^/\s]+)/\.claude/bin/)?andon(?:\s+(?:pull(?:\s+--stop)?|status))?\s*$")
STOPS = {"TERM", "KILL", "INT", "STOP", "QUIT", "15", "9", "2", "19", "3"}  # never CONT, HUP, USR*


def is_kill(cmd: str) -> bool:
    """A bare kill/pkill/killall with a stopping signal: no control characters, no shell syntax, nothing chained."""
    if re.search(r"[\x00-\x1f;&|`$<>(){}\\]", cmd):
        return False
    try:
        argv = shlex.split(cmd)
    except ValueError:
        return False
    if len(argv) < 2 or argv[0] not in ("kill", "pkill", "killall"):
        return False
    args = argv[1:]
    for i, a in enumerate(args):
        if a in ("-s", "-n", "--signal"):
            sig = args[i + 1].upper() if i + 1 < len(args) else ""
        elif a.startswith("--signal="):
            sig = a[len("--signal="):].upper()
        elif a.startswith("-") and a not in ("-f", "-x", "-u", "--"):
            sig = a[1:].upper()
        else:
            continue
        sig = sig[3:] if sig.startswith("SIG") else sig
        if sig not in STOPS:
            return False
    return True


def allowed(call: dict) -> bool:
    tool = call.get("tool_name", "")
    if tool in READS or tool.startswith(UI):
        return True
    if tool == "Bash":
        cmd = (call.get("tool_input") or {}).get("command", "")
        return bool((ANDON.match(cmd) and "\n" not in cmd) or is_kill(cmd))
    return False


def main() -> int:
    if not MARK.exists():
        return 0
    call = json.load(sys.stdin)
    if allowed(call):
        return 0
    parts = MARK.read_text().split()
    since = parts[0] if parts else "?"
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": (
            f"ANDON PULLED at {since}: the system is halted. Only reads, stops (kill, TaskStop) and `andon` / "
            "`andon pull` run. Do not work around this: tell the user what you were doing and end the turn. "
            "Only the user resumes it, with `andon reset` in their own terminal."),
    }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
