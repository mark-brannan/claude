#!/usr/bin/env python3
"""PreToolUse on Agent, Task, Workflow and Bash: deny a new agent or `claude`
session when this box has no room, by lib/memfloor.py's refusal(), the one
launch check every script and skill shares (bin/dispatch-room prints it).

Bash is denied only when the command starts claude headless or in the
background (`claude -p`, `--print`, `--bg`); any other command passes. What
cannot be read refuses nothing. Reads only: /proc and config.json.
"""
import json
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path[:0] = [os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"),
                os.path.expanduser("~/.claude/lib")]  # lib/libpath.py

SPAWN_TOOLS = {"Agent", "Task", "Workflow"}
CLAUDE_LAUNCH = re.compile(r"(?:^|[;&|(`\n])[ \t]*(?:(?:exec|nohup|env|do|then|else|xargs|timeout[ \t]+[^\s;&|]+"
                           r"|(?:sh|bash|zsh)[ \t]+-c|[A-Za-z_][A-Za-z0-9_]*=[^\s;&|]*)[ \t]+)*"
                           r"[\"']?(?:[^\s;&|\"']*/)?claude[\"']?(?:[ \t]+[^\s;&|]+)*?[ \t]+(?:-p|--print|--bg)\b")


def launches(event):
    tool = event.get("tool_name", "")
    if tool in SPAWN_TOOLS:
        return True
    if tool == "Bash":
        return bool(CLAUDE_LAUNCH.search((event.get("tool_input") or {}).get("command", "")))
    return False


def main():
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    if not launches(event):
        return 0
    import memfloor
    why = memfloor.refusal()
    if why:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": "dispatch-room: %s. This box has no room for another agent "
            "or session; do the work in this one, or wait until `~/.claude/bin/dispatch-room` "
            "exits 0." % why}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
