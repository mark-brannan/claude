#!/usr/bin/env python3
"""PostToolUse, Bash and the GitHub MCP push tools: after a push, set the open
PR's `Head: <sha>` body line to the head GitHub now holds, so the line always
names the last push and no person or reviewer has to keep it current
(rules/code.md, dotfiles#286).

An MCP push names its repo and branch in its input. For Bash the hook fires on
every call and returns at once unless the command text holds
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

Prints nothing. Fails open: any error, a failing `gh` included, exits 0 and is
traced (lib/hooktrace.py); a branch with no PR, or a repo not on GitHub, is not
an error.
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
MCP_PUSH = re.compile(r"mcp__.*__(push_files|create_or_update_file|delete_file)")
NO_PR = re.compile(r"no pull requests found|no git remotes found|none of the git remotes")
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
            if br == "HEAD" or "$" in br:  # an unexpanded variable: the checkout's branch, the guess workdir() makes too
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
    if i >= 0:
        return body[:i].rstrip("\n") + f"\n\n{line}\n\n" + body[i:]  # its own line, a blank each side
    if i < 0:
        m = list(re.finditer(r"^.*Generated with", body, re.M))
        i = m[-1].start() if m else -1
    if i < 0:
        return body.rstrip("\n") + f"\n\n{line}\n"
    return body[:i] + f"{line}\n\n" + body[i:]


def gh(*args, cwd, input=None):
    return subprocess.run(["gh", *args], cwd=cwd, input=input, capture_output=True,
                          text=True, timeout=10)  # two branches, four calls, fit settings.json's 45 s


def set_head(br, cwd, *repo):
    """Bring the Head: line of br's open PR up to date; repo is `-R owner/name` or nothing."""
    r = gh("pr", "view", br, *repo, "--json", "number,state,body,headRefOid", cwd=cwd)
    if r.returncode:
        if NO_PR.search(r.stderr):
            return
        raise RuntimeError(f"gh pr view {br}: {r.stderr.strip()}")
    pr = json.loads(r.stdout)
    if pr.get("state") != "OPEN" or not pr.get("headRefOid"):
        return
    body = pr.get("body") or ""
    new = with_head(body, pr["headRefOid"])
    if new != body:
        e = gh("pr", "edit", str(pr["number"]), *repo, "--body-file", "-", cwd=cwd, input=new)
        if e.returncode:
            raise RuntimeError(f"gh pr edit {pr['number']}: {e.stderr.strip()}")


def main():
    ev = lib_state.event()
    tool, args = str(ev.get("tool_name") or ""), ev.get("tool_input") or {}
    cwd = str(ev.get("cwd") or "")
    if not cwd or not os.path.isdir(cwd):
        return
    if MCP_PUSH.fullmatch(tool):
        if all(args.get(k) for k in ("owner", "repo", "branch")):
            set_head(args["branch"], cwd, "-R", f"{args['owner']}/{args['repo']}")
    elif tool == "Bash":
        cmd = str(args.get("command") or "")
        if PUSH.search(cmd):
            for wd, br in pushes(cmd, cwd):
                set_head(br, wd)


if __name__ == "__main__":
    lib_state.run_hook("pr-head-line", "PostToolUse", main)
