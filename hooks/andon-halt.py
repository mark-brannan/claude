#!/usr/bin/env python3
"""PreToolUse: while the andon cord is pulled (bin/andon), refuse every tool call but reads, stops and `andon`.

The settings.json wrapper runs this only when ~/.local/state/andon/pulled exists, and denies if this file is missing.
"""
import json
import os
import re
import sys
from pathlib import Path

MARK = Path(os.environ.get("ANDON_STATE", Path.home() / ".local/state/andon")) / "pulled"
READS = {"Read", "Grep", "Glob", "LS", "ToolSearch", "TaskStop", "KillShell", "TaskOutput"}
UI = ("mcp__ccd_turn__",)  # the task list and wrap-up box: how a halted agent tells the user
ANDON = re.compile(r"^\s*(?:(?:~|/home/[^/\s]+)/\.claude/bin/)?andon(?:\s+(?:pull|status))?\s*$")
KILL = re.compile(r"^\s*(?:kill|pkill)\s[^;&|`$<>]*$")


def allowed(call: dict) -> bool:
    tool = call.get("tool_name", "")
    if tool in READS or tool.startswith(UI):
        return True
    if tool == "Bash":
        cmd = (call.get("tool_input") or {}).get("command", "")
        return bool(ANDON.match(cmd) or KILL.match(cmd))
    return False


def main() -> int:
    if not MARK.exists():
        return 0
    call = json.load(sys.stdin)
    if allowed(call):
        return 0
    since = MARK.read_text().split()[0] if MARK.stat().st_size else "?"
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
