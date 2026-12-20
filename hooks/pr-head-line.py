#!/usr/bin/env python3
"""PostToolUse, Bash: after a `git push`, set the open PR's `Head: <sha>` body
line to the head GitHub now holds, so the line always names the last push and
no person or reviewer has to keep it current (rules/code.md, dotfiles#286).

Fires on every Bash call and returns at once unless the command text holds
`git` and, later on the same line, `push`. The branch is the destination of a
`src:dst` refspec on that line, else the checkout's current branch. It asks
GitHub for that branch's PR and live head, never the local one, so a push that
failed changes nothing and a push from a detached HEAD still lands.

The line is rewritten where it stands. With none, it goes just above the last
`</details>` (the folded part for agents), else above the `Generated with`
sign-off, else at the end. A closed or merged PR, or a body that already names
the head, is left alone. Cost: one `gh pr view` per push, plus one `gh pr
edit` when the line was stale.

Prints nothing. Fails open: any error exits 0 and is traced
(lib/hooktrace.py).
"""
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True

import lib_state  # noqa: E402  (puts lib/ on sys.path; reads the event)

PUSH = re.compile(r"\bgit\b.*\bpush\b")  # per line: `.` does not cross a newline
HEAD_LINE = re.compile(r"^Head: [0-9a-f]{7,40}[ \t]*$", re.M)
SHORT = 7


def branches(cmd, cwd):
    """Branches the command pushed: refspec destinations, else the current one."""
    import gitrun
    found = []
    for line in cmd.splitlines():
        m = PUSH.search(line)
        if not m:
            continue
        line = re.split(r"[;&|]", line[m.end():])[0]
        for tok in line.split():
            if ":" in tok and not tok.startswith(("-", "http", "git@", "ssh:")):
                dst = tok.split(":", 1)[1]
                dst = dst[len("refs/heads/"):] if dst.startswith("refs/heads/") else dst
                if dst and dst not in found:
                    found.append(dst)
    if not found:
        cur = gitrun.out("rev-parse", "--abbrev-ref", "HEAD", cwd=cwd)
        if cur and cur != "HEAD":
            found.append(cur)
    return found


def with_head(body, sha):
    """body with its Head: line naming sha; body unchanged if it already does."""
    line = f"Head: {sha[:SHORT]}"
    if HEAD_LINE.search(body):
        return HEAD_LINE.sub(line, body)
    i = body.rfind("</details>")
    if i < 0:
        m = list(re.finditer(r"^.*Generated with", body, re.M))
        i = m[-1].start() if m else -1
    if i < 0:
        return body.rstrip("\n") + f"\n\n{line}\n"
    return body[:i] + f"{line}\n\n" + body[i:]


def gh(*args, cwd, input=None):
    return subprocess.run(["gh", *args], cwd=cwd, input=input, capture_output=True,
                          text=True, timeout=20)


def main():
    ev = lib_state.event()
    if ev.get("tool_name") != "Bash":
        return
    cmd = str((ev.get("tool_input") or {}).get("command") or "")
    if not PUSH.search(cmd):
        return
    cwd = str(ev.get("cwd") or "")
    if not cwd or not os.path.isdir(cwd):
        return
    import gitrun
    if not gitrun.ok("rev-parse", "--git-dir", cwd=cwd):
        return
    for br in branches(cmd, cwd):
        r = gh("pr", "view", br, "--json", "number,state,body,headRefOid", cwd=cwd)
        if r.returncode:
            continue  # no PR for this branch, or no gh here
        pr = json.loads(r.stdout)
        if pr.get("state") != "OPEN" or not pr.get("headRefOid"):
            continue
        body = pr.get("body") or ""
        new = with_head(body, pr["headRefOid"])
        if new != body:
            e = gh("pr", "edit", str(pr["number"]), "--body-file", "-", cwd=cwd, input=new)
            if e.returncode:
                raise RuntimeError(f"gh pr edit {pr['number']}: {e.stderr.strip()}")


if __name__ == "__main__":
    lib_state.run_hook("pr-head-line", "PostToolUse", main)
