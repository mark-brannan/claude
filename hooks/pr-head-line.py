#!/usr/bin/env python3
"""PostToolUse, Bash: after a `git push`, set the open PR's `Head: <sha>` body
line to the head GitHub now holds, so the line always names the last push and
no person or reviewer has to keep it current (rules/code.md, dotfiles#286).

Fires on every Bash call and returns at once unless the command text holds
`git` and, later on the same line, `push`. The branches are the refspecs'
destinations (`src:dst`, or a bare `name`), else the current branch of the
directory the push ran in: `cd dir &&` and `git -C dir` are followed by
log-gh-writes.py's parser. It asks GitHub for each branch's PR and live head,
never the local one, so a push that failed changes nothing and a push from a
detached HEAD still lands.

The line is rewritten where it stands. With none, it goes just above the last
`</details>` (the folded part for agents), else above the `Generated with`
sign-off, else at the end. A closed or merged PR, or a body that already names
the head, is left alone. Cost: one `gh pr view` per pushed branch, plus one `gh pr
edit` when the line was stale.

Prints nothing. Fails open: any error exits 0 and is traced
(lib/hooktrace.py).
"""
import importlib
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True

import lib_state  # noqa: E402  (puts lib/ on sys.path; reads the event)

PUSH = re.compile(r"\bgit\b.*\bpush\b")  # per line: `.` does not cross a newline
HEAD_LINE = re.compile(r"^Head: [0-9a-f]{7,40}(?=[ \t\r]*$)", re.M)  # `\r`: GitHub's web editor saves CRLF
REDIRECT = re.compile(r"\d*[<>]")
SHORT = 7


def pushes(cmd, cwd):
    """(directory, branch) for each branch the command pushed."""
    import gitrun
    shell = importlib.import_module("log-gh-writes")
    found, here = [], cwd
    for toks in shell.segments(cmd):
        if toks[0] == "cd":
            here = shell.chdir(here, toks[1:])
            continue
        cut = next((i for i, t in enumerate(toks) if REDIRECT.match(t)), len(toks))
        hit = shell.classify(toks[:cut])
        if not hit or hit[0] != "git push":
            continue
        wd = shell.workdir(here, hit[3]) or cwd
        for ref in hit[1].split()[1:] or ["HEAD"]:  # [0] is the remote
            br = ref.lstrip("+").rpartition(":")[2].removeprefix("refs/heads/")
            if br == "HEAD":
                br = gitrun.out("rev-parse", "--abbrev-ref", "HEAD", cwd=wd)
            if br and br != "HEAD" and (wd, br) not in found:
                found.append((wd, br))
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
    for wd, br in pushes(cmd, cwd):
        r = gh("pr", "view", br, "--json", "number,state,body,headRefOid", cwd=wd)
        if r.returncode:
            continue  # no PR for this branch, or no gh here
        pr = json.loads(r.stdout)
        if pr.get("state") != "OPEN" or not pr.get("headRefOid"):
            continue
        body = pr.get("body") or ""
        new = with_head(body, pr["headRefOid"])
        if new != body:
            e = gh("pr", "edit", str(pr["number"]), "--body-file", "-", cwd=wd, input=new)
            if e.returncode:
                raise RuntimeError(f"gh pr edit {pr['number']}: {e.stderr.strip()}")


if __name__ == "__main__":
    lib_state.run_hook("pr-head-line", "PostToolUse", main)
