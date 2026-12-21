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

The line is rewritten where it stands; one quoted in code is left alone. With
none, it goes just above the last `</details>` (the folded part for agents),
else above the `Generated with` sign-off, else at the end. A closed or merged
PR, or a body that already names the head, is left alone.

GitHub has no conditional write, so an edit someone makes between the read and
the write would be lost. The write therefore returns the version it replaced;
when that is not the one read, it is written back with its Head: line set.
Cost: one read per pushed branch, one write when the line was stale, one more
when an edit came in between.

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
CODE = re.compile(r"^[ \t]*(```+|~~~+).*?^[ \t]*\1[`~]*[ \t\r]*$|`[^`\n]+`", re.M | re.S)
SIGN_OFF = re.compile(r"^.*Generated with", re.M)
SET_BODY = """mutation($id: ID!, $body: String!) {
  updatePullRequest(input: {pullRequestId: $id, body: $body}) {
    pullRequest { userContentEdits(first: 2) { nodes { diff } } }  # newest first; diff is the whole body
  }
}"""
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
    text = CODE.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), body)  # quoted code blanked out, every offset kept
    stale = list(HEAD_LINE.finditer(text))
    if stale:
        for m in reversed(stale):
            body = body[:m.start()] + line + body[m.end():]
        return body
    i = text.rfind("</details>")
    if i < 0:
        i = max((m.start() for m in SIGN_OFF.finditer(text)), default=len(body))
    above, below = body[:i].rstrip("\r\n"), body[i:]  # its own line, a blank each side
    return (f"{above}\n\n" if above else "") + f"{line}\n" + (f"\n{below}" if below else "")


def gh(*args, cwd, input=None):
    return subprocess.run(["gh", *args], cwd=cwd, input=input, capture_output=True,
                          text=True, timeout=7)  # two branches, six calls, fit settings.json's 45 s


def write(pr_id, body, cwd):
    """Set the PR's body; return its two latest versions, this one and the one it replaced."""
    ask = json.dumps({"query": SET_BODY, "variables": {"id": pr_id, "body": body}})
    r = gh("api", "graphql", "--input", "-", cwd=cwd, input=ask)
    if r.returncode:
        raise RuntimeError(f"updatePullRequest: {r.stderr.strip()}")
    pr = json.loads(r.stdout)["data"]["updatePullRequest"]["pullRequest"]
    return ([n["diff"] for n in pr["userContentEdits"]["nodes"]] + [None, None])[:2]


def set_head(br, cwd, *repo):
    """Bring the Head: line of br's open PR up to date; repo is `-R owner/name` or nothing."""
    r = gh("pr", "view", br, *repo, "--json", "id,number,state,body,headRefOid", cwd=cwd)
    if r.returncode:
        if NO_PR.search(r.stderr):
            return
        raise RuntimeError(f"gh pr view {br}: {r.stderr.strip()}")
    pr = json.loads(r.stdout)
    if pr.get("state") != "OPEN" or not pr.get("headRefOid"):
        return
    seen = pr.get("body") or ""
    new = with_head(seen, pr["headRefOid"])
    if new == seen:
        return
    now, replaced = write(pr["id"], new, cwd)
    if replaced not in (None, seen):  # someone edited the body since the read: put theirs back, with the line
        _, again = write(pr["id"], with_head(replaced, pr["headRefOid"]), cwd)
        if again not in (None, now):
            raise RuntimeError(f"PR {pr['number']}: a body edit made during the push was overwritten;"
                               " it is in the body's edit history")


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
