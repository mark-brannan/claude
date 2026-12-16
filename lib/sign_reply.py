"""Finish an agent's reply signature where the reply leaves it incomplete,
for bin/gh-resolve-thread: `python3 -I sign_reply.py <body>` prints the body,
signed, and exits 0, or names the one part only the caller knows and exits 1.

A signed reply opens with "🤖 " and ends with "🤖 <model> · <effort> · <8
hex>", the hex the first eight of the session id (rules/code.md). What this
session can know is added: the opening mark, and the hex from
$CLAUDE_CODE_SESSION_ID when the last line names model and effort but the hex
is missing or malformed (an unexpanded `$H`, an agent id). The model is never
guessed, since a sub-agent shares its parent's environment: a reply with no
signature line is refused with the exact line to add, effort and hex filled
in where known.
"""
import os
import re
import sys

SIG = re.compile(r"^🤖 .+ · [^ ]+ · [0-9a-f]{8}$")
PARTIAL = re.compile(r"^🤖 (?P<model>[^·]*\d[^·]*?) · (?P<effort>[^ ·]+)(?: · .*)?$")  # a model name has a digit
OPEN = "🤖 "


def sid8():
    sid = re.sub(r"[^0-9a-f]", "", (os.environ.get("CLAUDE_CODE_SESSION_ID") or "").lower())
    return sid[:8] if len(sid) >= 8 else ""


def sign(body):
    """(signed body, None) or (None, why)."""
    lines = body.split("\n")
    if not lines[0].startswith(OPEN):
        lines[0] = OPEN + lines[0].lstrip()
    nonblank = [i for i, x in enumerate(lines) if x.strip()]
    last = nonblank[-1] if nonblank else 0
    tail = lines[last].strip()
    if SIG.match(tail):
        return "\n".join(lines), None
    hexid = sid8()
    m = PARTIAL.match(tail) if last else None
    if m and hexid:
        lines[last] = "🤖 %s · %s · %s" % (m.group("model"), m.group("effort"), hexid)
        return "\n".join(lines), None
    effort = os.environ.get("CLAUDE_EFFORT") or os.environ.get("CLAUDE_CODE_EFFORT_LEVEL") or "<effort>"
    return None, ("the reply must end with its own signature line; add this one, your model in place of "
                  "<model>: 🤖 <model> · %s · %s" % (effort, hexid or "<first 8 hex of the session id>"))


if __name__ == "__main__":
    out, why = sign(sys.argv[1] if len(sys.argv) > 1 else "")
    if why:
        sys.stderr.write("gh-resolve-thread: %s\n" % why)
        sys.exit(1)
    sys.stdout.write(out)
