#!/usr/bin/env python3
"""PreToolUse on Agent, Task, Workflow and Bash: deny a new agent or `claude`
session when this box has no room, by lib/memfloor.py's refusal(), the one
launch check every script and skill shares (bin/dispatch-room prints it).

Bash is denied only when the command starts claude headless or in the
background (`claude -p`, `--print`, `--bg`), read as shell words (shlex), so
quoted text and heredoc bodies are data; any other command passes. What
cannot be read, a line that will not tokenise included, refuses nothing.
Reads only: /proc and config.json.
"""
import json
import os
import re
import shlex
import sys

sys.dont_write_bytecode = True
sys.path[:0] = [os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"),
                os.path.expanduser("~/.claude/lib")]  # lib/libpath.py

SPAWN_TOOLS = {"Agent", "Task", "Workflow"}
# Words that run the command after them: keywords, wrappers and their options.
PREFIX = {"exec", "nohup", "env", "time", "eval", "command", "setsid", "nice", "sudo", "npx", "xargs",
          "timeout", "if", "while", "until", "elif", "then", "do", "else", "!", "{"}
SHELLS = {"sh", "bash", "zsh"}
ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
HEADLESS = re.compile(r"(?:--print|--bg)(?:=.*)?|-[A-Za-z]*p[A-Za-z]*")


def segments(line):
    """Each simple command on one shell line, as its words; [] when the line
    will not tokenise (an open quote: a multi-line string or heredoc body)."""
    lex = shlex.shlex(line.replace("`", " ; "), posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    try:
        words = list(lex)
    except ValueError:
        return []
    out, cur = [], []
    for w in words:
        if w and set(w) <= set(";&|()<>"):
            out.append(cur)
            cur = []
        else:
            cur.append(w)
    return out + [cur]


def starts_claude(words, depth=0):
    i, after_opt = 0, False
    while i < len(words):
        w = words[i]
        if w in PREFIX or ASSIGN.match(w) or (i and w.startswith("-")) or re.fullmatch(r"[\d.]+[smhd]?", w) \
                or (after_opt and w.rsplit("/", 1)[-1] != "claude"):  # an option's value: env -u X
            after_opt = bool(i) and w.startswith("-") and "=" not in w
            i += 1
        elif w.rsplit("/", 1)[-1] in SHELLS and depth < 3:
            for j in range(i + 1, len(words) - 1):
                if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", words[j]):
                    return launches_bash(words[j + 1], depth + 1)
            return False
        else:
            break
    if i >= len(words) or words[i].rsplit("/", 1)[-1] != "claude":
        return False
    for w in words[i + 1:]:
        if w == "--":
            return False
        if HEADLESS.fullmatch(w):
            return True
    return False


def launches_bash(command, depth=0):
    """Does this Bash command start claude headless or in the background?"""
    heredoc = None
    for line in command.replace("\\\n", " ").split("\n"):
        if heredoc:  # a heredoc body is data, not commands
            heredoc = None if line.strip() == heredoc else heredoc
            continue
        if any(starts_claude(seg, depth) for seg in segments(line)):
            return True
        m = re.search(r"<<-?\s*[\"']?(\w+)", line)
        heredoc = m.group(1) if m else None
    return False


def launches(event):
    tool = event.get("tool_name", "")
    if tool in SPAWN_TOOLS:
        return True
    if tool == "Bash":
        return launches_bash((event.get("tool_input") or {}).get("command", ""))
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
