#!/usr/bin/env python3
# Open review threads are checked when an agent finishes with a PR: easy-grind/inputs/2026-10-22-confer-sub-agent-stop-gate.md
"""Stop and SubagentStop: block an agent's finish while a PR it owns still
has an unresolved review thread, or conflicts with its base branch.

Why: the PR ownership rules say review threads are mine to reply to AND
resolve, and pr-ownership-context.py puts that text in front of the session.
Text is not a gate. 2026-09-07, colregs-engine#25: a session twice reported
"all comments resolved" while a thread stayed open, with the rules in
context both times. So the check moves from the model's memory to here:
when an agent tries to finish, re-fetch every owned PR's threads over
GraphQL and refuse the stop if any is open or the fetch failed. The reason
names each thread by id so the agent can read it and resolve it, one at a
time, or say plainly in its final message which ones stay open and why.

One check per agent, at its own finish, on its own record: the main
session's at Stop, a sub-agent's at SubagentStop (the payload's agent_id
names its record). An agent owns the PR whose branch it holds or pushed;
pr-ownership-context.py records the checkout of each PR-shaped call as a
"cwd" line, and the PR is whatever gh says the branch there belongs to. A
parent never gates on a sub-agent's PR. Late threads, opened after an agent
has finished, are a fresh session's work. No record -> nothing to do, exit
0 -- most turns never touch a PR.

Blocks at most once per turn: the harness sets stop_hook_active on the
retry, and a second block would just loop against a thread only the user
can close. One forced re-check is the whole point; the honest report after
it is the model's job.

GATE: no gh, gh failing, PR not found -> block once, saying the state could
not be verified. A gate that goes quiet when it can't look is
indistinguishable from one that looked and found nothing. A crash here is
traced (lib/hooktrace.py) and exits 1, so the settings.json wrapper prints
its own fail-closed block; this hook never exits 0 on its own bug.

EXCEPTION, dotfiles#263/#309: NOT_FOUND on `repository` over GraphQL is
ambiguous by GitHub's own anti-enumeration design -- identical whether the
repo is gone or the token merely lacks access to it right now (private,
transferred, unattached in a cloud session). So an entry drops only once a
second, independent `gh repo view` confirms a 404; every other outcome,
repo-view failures included, falls through to the failed-closed case. That
confirming call runs inside the concurrent fetch job that saw the NOT_FOUND,
so N missing repos still cost one timeout window between them, not one each.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

HOOK = "pr-threads-gate"
UNVERIFIED_TAIL = ("so review threads on the PR you worked could not be re-checked. State in your final "
                   "message, per thread id, which are resolved and which are open, then end the turn again.")
PR_URL = re.compile(r"^https://github\.com/([^/]*/[^/]*)/pull/([0-9]*)$")
TIMED_OUT = 124  # what timeout(1) exits with; a fetch past the bound reads the same
THREADS_QUERY = """
    query($owner:String!,$name:String!,$number:Int!){
      repository(owner:$owner,name:$name){ pullRequest(number:$number){
        state mergeable mergeStateStatus
        reviewThreads(first:100){ nodes{ id isResolved path
          comments(first:1){ nodes{ author{login} body } } } } } } }"""
MERGE_QUERY = """
      query($owner:String!,$name:String!,$number:Int!){
        repository(owner:$owner,name:$name){ pullRequest(number:$number){
          mergeable mergeStateStatus } } }"""
FIX_STEPS = (
    "For each open thread, in this order: read it (gh api graphql on the thread id, or the PR's review comments), "
    "fix or answer it, then reply with the evidence and resolve it by id, in one call --\n"
    "  gh-resolve-thread <threadId> --reply '<signed reply>'\n"
    "(allowlisted; a raw gh api graphql call is not. --reply-only answers and leaves it open; a bare "
    "gh-resolve-thread <threadId> resolves only when the last comment is already a signed agent reply). "
    "One thread at a time, never a loop over all unresolved ids. A thread only the user can close (a decision, "
    "a question to them) stays open: say so in your final message, by id, with what they need to decide. Never "
    "report 'all threads resolved' unless this check passes. A PR listed as conflicting is worked to the fixup "
    "contract, ~/.claude/skills/pickup/SKILL.md section 6 (merge the base in, resolve, never linearize "
    "afterwards), not reported as green. Never say a PR is ready while this check names it. Then end the turn "
    "again; this gate does not fire twice in one turn.")


DETACHED_NOTE = ("If your worktree's HEAD is now detached (a sub-agent's branch is released as it finishes), "
                 "`git switch <branch>` there takes it back before you commit.")


class Blocked(Exception):
    """The gate's answer is a block with this reason; raised to unwind."""


def jq_str(v):
    """A value as `jq -r` prints it, "" for null or false (`// empty`)."""
    if v is None or v is False:
        return ""
    return v if isinstance(v, str) else json.dumps(v, separators=(",", ":"))


def interp(v):
    """A value as jq's string interpolation shows it: null prints "null"."""
    return v if isinstance(v, str) else json.dumps(v, separators=(",", ":"))


def dig(obj, *keys):
    """obj[k1][k2]..., None where a step is missing or not an object."""
    for k in keys:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(k)
    return obj


def first_json(text):
    """The leading JSON value of text, as jq reads it before the text gh
    appends after an `errors` reply; {} when there is none."""
    try:
        return json.JSONDecoder().raw_decode(text.lstrip())[0]
    except ValueError:
        return {}


def seconds(raw, default=20.0):
    """A timeout(1) duration (60, 1.5, 2m) in seconds. The 20 s default is the
    per-call bound on the gate's gh calls: settings.json wraps the gate in a 60 s
    timeout whose fail-closed fallback only runs if the hook exits first, and a
    fetch, a 2 s sleep and a recheck must fit inside it."""
    m = re.fullmatch(r"\s*([0-9]*\.?[0-9]+)\s*([smhd]?)\s*", raw or "")
    if not m:
        return default
    return float(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]


def tmpdir():
    return os.environ.get("TMPDIR") or "/tmp"


def bounded(argv, out_path, limit, stderr=subprocess.STDOUT):
    """Run argv with stdout (and stderr, unless told otherwise) into out_path, killed (with anything it
    started) past limit seconds; 0 means no bound, as for timeout(1). The exit
    code, TIMED_OUT when killed. A file, not a pipe, so a grandchild still
    holding the pipe cannot hang the wait."""
    with open(out_path, "wb") as out:
        try:
            p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=stderr,
                                 start_new_session=True)
        except OSError as e:
            out.write(f"{argv[0]}: {e}\n".encode())
            return 127
        try:
            return p.wait(timeout=limit or None)
        except subprocess.TimeoutExpired:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(p.pid, sig)
                except OSError:
                    pass
                try:
                    p.wait(timeout=2)
                    break
                except subprocess.TimeoutExpired:
                    continue
            return TIMED_OUT


def read_text(path):
    """A file's text as `$(cat file)` gives it: "" when absent, trailing
    newlines dropped."""
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "replace").rstrip("\n")
    except OSError:
        return ""


def graphql(repo, num, query):
    owner, _, name = repo.partition("/")
    return ["gh", "api", "graphql", "-f", f"owner={owner}", "-f", f"name={name or owner}",
            "-F", f"number={num}", "-f", f"query={query}"]


def touched_prs(record, budget):
    """Every distinct PR the record's checkouts hold, as sorted (owner/name,
    number) pairs. A cwd line resolves through gh to whatever PR its branch
    has; no PR there is fine. Any other line (an older recorder's PR-by-name)
    is not ownership and is skipped. The cwd lines share budget seconds
    between them; past it the gate blocks as unverified rather than drop a
    PR it could not look up."""
    deadline = time.monotonic() + budget if budget else None
    with open(record, "rb") as f:
        lines = sorted(set(f.read().decode("utf-8", "replace").splitlines()))
    prs = set()
    for line in lines:
        fields = re.split(r"\t+", line.strip("\t"), maxsplit=2)
        kind, a = (fields + ["", ""])[:2]
        if kind == "cwd" and os.path.isdir(a):
            for url in branch_pr_urls(a, deadline):
                m = PR_URL.match(url)
                if m:
                    prs.add((m.group(1), m.group(2)))
    return sorted((r, n) for r, n in prs if r and n)


def branch_pr_urls(cwd, deadline=None):
    """The PR urls gh finds for the branch checked out at cwd. The url names
    the base repo, where the threads live; the head repo would be wrong for a
    fork. A local branch named apart from the PR's head (pickup's `checkout
    -B <short-name>`) has no PR by name; after its push, its HEAD does."""
    def run(argv):
        left = None if deadline is None else deadline - time.monotonic()
        try:
            if left is not None and left <= 0:
                raise subprocess.TimeoutExpired(argv, 0)
            p = subprocess.run(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=left)
        except subprocess.TimeoutExpired:
            raise Blocked(f"{HOOK}: gh timed out resolving the PR for {cwd}, {UNVERIFIED_TAIL}")
        except OSError:
            return None
        return p.stdout.decode("utf-8", "replace").rstrip("\n") if p.returncode == 0 else None

    u = run(["gh", "pr", "view", "--json", "url", "-q", ".url"])
    if not u:
        sha = run(["git", "rev-parse", "HEAD"])
        if not sha:
            return []
        u = run(["gh", "pr", "list", "--state", "open", "--limit", "100", "--json", "url,headRefOid",
                 "-q", f'.[] | select(.headRefOid=="{sha}") | .url'])
    return u.split("\n") if u else []


def not_found_on_repository(reply):
    errors = reply.get("errors") if isinstance(reply, dict) else None
    for e in errors if isinstance(errors, list) else []:
        path = dig(e, "path")
        if dig(e, "type") == "NOT_FOUND" and isinstance(path, list) and path and path[0] == "repository":
            return True
    return False


def fetch(work, i, repo, num, limit):
    """One PR's threads as (rc, out, view, again). view is None, or, when the
    reply is NOT_FOUND on the repository, the confirming `gh repo view` as
    (rc, out). again is None, or, for an OPEN PR whose merge state came back
    UNKNOWN, the re-asked MERGE_QUERY reply text: it runs here, in the pool,
    so N PRs still cost one fetch window plus one recheck, not N rechecks."""
    base = os.path.join(work, str(i))
    # stderr after the reply: a line gh prints first must not hide the JSON from first_json.
    with open(base + ".err", "wb") as err:
        rc = bounded(graphql(repo, num, THREADS_QUERY), base + ".out", limit, err)
    out = "\n".join(t for t in (read_text(base + ".out"), read_text(base + ".err")) if t)
    view = None
    if not_found_on_repository(first_json(out)):
        vrc = bounded(["gh", "repo", "view", repo], base + ".view.out", limit)
        view = (vrc, read_text(base + ".view.out"))
    again = None
    pr = dig(first_json(out), "data", "repository", "pullRequest")
    if rc == 0 and view is None and jq_str(dig(pr, "state")) == "OPEN" and "UNKNOWN" in merge_state(pr):
        time.sleep(seconds(os.environ.get("PR_THREADS_GATE_RECHECK_SLEEP"), 2.0))
        if bounded(graphql(repo, num, MERGE_QUERY), base + ".again", limit, subprocess.DEVNULL) == 0:
            again = read_text(base + ".again")
    return rc, out, view, again


def first_lines(text, n):
    """`printf '%s' "$text" | head -n | tr '\\n' ' '`."""
    parts = text.split("\n")
    return " ".join(parts[:n]) + (" " if len(parts) > n else "")


def merge_state(pr):
    return (jq_str(dig(pr, "mergeable")) or "UNKNOWN", jq_str(dig(pr, "mergeStateStatus")) or "UNKNOWN")


def open_threads(pr):
    nodes = dig(pr, "reviewThreads", "nodes")
    lines = []
    for t in nodes if isinstance(nodes, list) else []:
        if not isinstance(t, dict) or t.get("isResolved") not in (None, False):
            continue
        cs = dig(t, "comments", "nodes")
        c = cs[0] if isinstance(cs, list) and cs else None
        login = jq_str(dig(c, "author", "login")) or "?"
        body = jq_str(dig(c, "body"))
        first = body.split("\n")[0][:100] if body else None  # jq: "" | split("\n")[0] is null
        lines.append(f"  - {interp(t.get('id'))}  {jq_str(t.get('path')) or '(no file)'}  @{login}: {interp(first)}")
    return lines


def check(prs):
    """The open, stale, failed and dropped findings for the touched PRs."""
    open_, stale, failed, dropped = "", "", "", ""
    limit = seconds(os.environ.get("PR_THREADS_GATE_TIMEOUT"))
    try:
        scratch = tempfile.TemporaryDirectory(prefix="pr-threads-gate.", dir=tmpdir())
    except OSError:
        raise Blocked(f"{HOOK}: cannot create a scratch directory, {UNVERIFIED_TAIL}")
    with scratch as work:
        # One fetch per PR, all at once, each bounded by wall clock rather
        # than the list by count: a fan-out over eight PRs still gets every
        # one checked, and a fetch that hangs is reported as unverified.
        with ThreadPoolExecutor(max_workers=len(prs)) as pool:
            futures = [pool.submit(fetch, work, i, r, n, limit) for i, (r, n) in enumerate(prs, 1)]
        for i, ((repo, num), f) in enumerate(zip(prs, futures), 1):
            rc, out, view, again = f.result()
            if rc == TIMED_OUT:
                failed += f"\n- {repo}#{num}: fetch timed out"
                continue
            # `gh api graphql` exits non-zero whenever the reply carries an
            # `errors` array, though the body is still valid JSON up to it.
            # A view means the fetch saw NOT_FOUND on `repository` and went
            # looking; any other error is the failed-closed case below.
            if view is not None:
                vrc, view_out = view
                if vrc == 0:
                    failed += (f"\n- {repo}#{num}: GraphQL reported repository NOT_FOUND but `gh repo view` can see "
                               "it -- an access problem, not a missing repo; not dropped")
                elif re.search(r"HTTP 404|Could not resolve to a Repository", view_out, re.I):
                    dropped += (f"\n- {repo}#{num}: repository not found over GraphQL (NOT_FOUND), confirmed 404 by "
                                "`gh repo view` -- dropped; this record was never a PR this agent worked")
                else:
                    # Unconfirmed failure proves nothing -- failed-closed, not dropped.
                    failed += (f"\n- {repo}#{num}: repository NOT_FOUND over GraphQL, and `gh repo view` failed "
                               f"without confirming it is gone ({view_out.split(chr(10))[-1]}) -- unverified, not dropped")
                continue
            if rc != 0:
                failed += f"\n- {repo}#{num}: {first_lines(out, 3)}"
                continue
            pr = dig(first_json(out), "data", "repository", "pullRequest")
            state = jq_str(dig(pr, "state"))
            if not state:
                failed += f"\n- {repo}#{num}: not found (no pullRequest in the GraphQL reply)"
                continue
            if state != "OPEN":
                continue
            threads = open_threads(pr)
            # Merge state, from the same fetch. `gh pr checks` is green on a
            # branch that conflicts with main. Only CONFLICTING gates: the
            # fixup contract (pickup skill, section 6) leaves a branch that
            # is merely BEHIND alone, the queue updates it when it merges.
            # GitHub computes mergeability lazily, so UNKNOWN was asked again
            # in fetch(); what is still UNKNOWN here is reported as unverified.
            mergeable, mstate = merge_state(pr)
            if again and "UNKNOWN" in (mergeable, mstate):
                mergeable, mstate = merge_state(dig(first_json(again), "data", "repository", "pullRequest"))
            # Checked independently, never concatenated: the two fields are
            # computed apart and don't resolve in lockstep.
            if mergeable == "CONFLICTING":
                stale += f"\n- {repo}#{num} conflicts with its base branch (mergeable=CONFLICTING)"
            elif "UNKNOWN" in (mergeable, mstate):
                failed += f"\n- {repo}#{num}: merge state still UNKNOWN (GitHub had not finished computing it)"
            if threads:
                open_ += f"\n- {repo}#{num} has {len(threads)} unresolved review thread(s):\n" + "\n".join(threads)
    return open_, stale, failed, dropped


def verdict(ev):
    """The gate's answer for this Stop: a dict to emit, or None for silence."""
    sid = jq_str(ev.get("session_id"))
    if not sid:
        return None
    import pr_record  # lib/, on sys.path once lib_state is in
    agent = jq_str(ev.get("agent_id"))  # SubagentStop: the finishing sub-agent's own record
    record = pr_record.path(sid, agent)
    try:
        if os.path.getsize(record) == 0:
            return None
    except OSError:
        return None
    import hookio
    if hookio.stop_hook_active(ev):
        return None
    try:
        if not shutil.which("gh"):
            raise Blocked(f"{HOOK}: gh is not installed here, {UNVERIFIED_TAIL}")
        # Half the fetch bound: resolving (serial) plus fetching must fit the 60 s wrapper.
        prs = touched_prs(record, seconds(os.environ.get("PR_THREADS_GATE_TIMEOUT")) / 2)
        if not prs:
            return None
        open_, stale, failed, dropped = check(prs)
    except Blocked as b:
        return hookio.block(str(b))
    if not (open_ or stale or failed):
        if dropped:
            return {"systemMessage": f"{HOOK}: dropped from this agent's PR record (repository not found over "
                                     f"GraphQL; never a PR this agent worked):{dropped}"}
        return None
    msg = f"{HOOK}: this turn cannot end yet. Live GraphQL re-check of the PR(s) this agent holds or pushed:"
    if open_:
        msg += "\n" + open_
    if stale:
        msg += "\n" + stale
    if failed:
        msg += "\n\nCould not verify:" + failed
    if dropped:
        msg += "\n\nDropped (repository not found over GraphQL; never a PR this agent worked):" + dropped
    # release-subagent-branch.py runs beside this at SubagentStop and may have detached the worktree.
    tail = "\n" + DETACHED_NOTE if agent else ""
    return hookio.block(msg + "\n\n" + FIX_STEPS + tail)


def main():
    import lib_state  # beside this file; it puts lib/ on sys.path
    import hookio  # a gate cannot read its payload without it: ImportError fails closed
    out = verdict(lib_state.event())
    if out is not None:
        hookio.emit(out, ascii=False, compact=True, errors="replace")


if __name__ == "__main__":
    # A gate fails closed: a crash is traced, then exit 1 so the settings.json
    # wrapper prints its block rather than this Stop passing unchecked.
    try:
        main()
    except Exception as e:  # noqa: BLE001
        try:
            import lib_state
            lib_state.trace_failure(HOOK, "Stop", e)
        except Exception:  # noqa: BLE001
            print(f"{HOOK}: {e}", file=sys.stderr)
        sys.exit(1)
    sys.exit(0)
