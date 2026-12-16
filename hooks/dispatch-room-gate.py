#!/usr/bin/env python3
"""PreToolUse on Bash: deny a new `claude` session when this box has no room,
by lib/memfloor.py's refusal(), the one launch check every script and skill
shares (bin/dispatch-room prints it).

A session is a process of its own, a few hundred MB; an Agent, Task or
Workflow sub-agent runs inside the calling session, so those tools pass:
gating them cost a driver a denied turn per helper (an admission agent, a
step-2 reader, a merge) and saved no memory. A batch's workers are gated
where they start, by worker-start and the admission agent's dispatch-room
--wait.

Bash is denied only when the command starts claude headless or in the
background (`claude -p`, `--print`, `--bg`), read as shell words (shlex), so
quoted text and redirections are data; any other command passes. A command
that will not tokenise, or holds a heredoc, is a launch when `claude` and a
headless flag both appear anywhere in it. What cannot be read (/proc, config) refuses
nothing. Reads only: /proc and config.json.
"""
import json
import os
import re
import shlex
import sys

sys.dont_write_bytecode = True
sys.path[:0] = [os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"),
                os.path.expanduser("~/.claude/lib")]  # lib/libpath.py

# Words that run the command after them: keywords, wrappers and their options.
PREFIX = {"exec", "nohup", "env", "time", "eval", "command", "setsid", "nice", "sudo", "npx", "xargs",
          "timeout", "if", "while", "until", "elif", "then", "do", "else", "!", "{"}
SHELLS = {"sh", "bash", "zsh"}
ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
HEADLESS = re.compile(r"(?:--print|--bg)(?:=.*)?|-[A-Za-z]*p[A-Za-z]*")


PUNCT = ";&|()<>\n"
# Will not tokenise: a launch if `claude` and a headless flag both appear anywhere.
LOOSE_CLAUDE = re.compile(r"(?:^|[\s;&|(`\"'/])claude(?:[\s;&|)`\"']|$)")
LOOSE_FLAG = re.compile(r"(?:^|\s)(?:--print|--bg|-[A-Za-z]*p[A-Za-z]*)(?:[\s=;&|)\"']|$)")


def segments(command):
    """Each simple command in a Bash command, as its words, with redirections
    and heredoc bodies dropped; None when it will not tokenise."""
    lex = shlex.shlex(command.replace("\\\n", " ").replace("`", " ; "), posix=True, punctuation_chars=PUNCT)
    lex.whitespace = " \t\r"
    lex.commenters = ""  # a comment is words, so its newline still ends the command
    lex.whitespace_split = True
    try:
        words = list(lex)
    except ValueError:
        return None
    out, cur, i, heredocs = [], [], 0, []
    while i < len(words):
        w = words[i]
        if w == "\n" and heredocs:  # a heredoc body is data: skip to its delimiter line
            out.append(cur)
            cur = []
            for delim in heredocs:
                i += 1
                while i < len(words) and not (words[i] == delim and words[i - 1] == "\n"
                                              and (i + 1 == len(words) or words[i + 1] == "\n")):
                    i += 1
            heredocs = []
        elif w in ("<<", "<<-") and i + 1 < len(words):
            heredocs.append(words[i + 1].lstrip("-"))
            i += 1
        elif w and set(w) <= set(PUNCT) and ("<" in w or ">" in w) and not set(w) & set("()\n"):
            # a redirection and its target; <( and >( open a command
            i += 1
        elif w and set(w) <= set(PUNCT):
            out.append(cur)
            cur = []
        else:
            cur.append(w)
        i += 1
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
    segs = segments(command)
    if segs is None or "<<" in command.replace("<<<", ""):  # unreadable, or a heredoc: fail closed
        bare = re.sub(r"[\\'\"]", "", command)  # claude '-p' and cl\aude -p are still a launch
        if LOOSE_CLAUDE.search(bare) and LOOSE_FLAG.search(bare):
            return True
    return any(starts_claude(seg, depth) for seg in segs or [])


def launches(event):
    if event.get("tool_name", "") == "Bash":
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
            "permissionDecisionReason": "dispatch-room: %s. This box has no room for another "
            "session; do the work in this one, or wait until `~/.claude/bin/dispatch-room` "
            "exits 0." % why}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
