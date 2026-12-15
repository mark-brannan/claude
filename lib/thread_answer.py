#!/usr/bin/env python3
"""Whether a signed reply answers a review thread well enough to resolve it.

    thread_answer.py BODY    exit 0 when it does; 1 with the reason on stderr

A thread is closed on a record, as rules/code.md has bot threads end: the fix
(a commit), the evidence or the decision it rests on (a link, owner/repo#n),
or a nit let go in the open, a reply opening `Dropped:` or `Deferred:` with
its reason. languette's guard-review-threads asks the same of a raw
resolveReviewThread call; gh-resolve-thread is the route agents take, so it
asks here too, or the guard would hold only the route nobody uses.

The signature's last line ends in eight hex digits of a session id, which a
commit pattern would take for a commit, so it is set aside before the test.
"""
import re
import sys

SIG_FIRST = "\U0001f916 "
SIG_LAST = re.compile(r"^\U0001f916 .+ · [^ ]+ · [0-9a-f]{8}$")
COMMIT = re.compile(r"(?<![0-9A-Za-z])[0-9a-f]{7,40}(?![0-9A-Za-z])", re.I)
LINK = re.compile(r"https://\S+|(?<![\w./-])[\w.-]+/[\w.-]+#[0-9]+\b")
LET_GO = re.compile(r"^(Dropped|Deferred):\s*(.*)", re.S)
WANT = ("name the fix commit, or a link to the evidence or decision it rests on, "
        "or open with 'Dropped:' or 'Deferred:' and the reason (rules/code.md, a bot thread's exits)")


def answered(body):
    """None when the body answers the thread; otherwise why it does not."""
    lines = (body or "").strip().split("\n")
    if lines and SIG_LAST.match(lines[-1].strip()):
        lines = lines[:-1]
    text = "\n".join(lines).strip()
    if text.startswith(SIG_FIRST):
        text = text[len(SIG_FIRST):].lstrip()
    let_go = LET_GO.match(text)
    if let_go:
        return None if let_go.group(2).strip() else f"'{let_go.group(1)}:' gives no reason; {WANT}"
    if COMMIT.search(text) or LINK.search(text):
        return None
    return f"it names no record; {WANT}"


def main(argv):
    if len(argv) != 1:
        print("usage: thread_answer.py BODY", file=sys.stderr)
        return 2
    why = answered(argv[0])
    if why:
        print(why, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
