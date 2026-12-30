# The harness of prt's tests (prt.test.py, prt-judge.test.py): the gh stub,
# the fixtures, run_prt and the base class. Not a test file itself.
#
# A run of prt is the whole program, executed in this process (run_prt), and
# its own gh calls are answered by the stub as a function. Run as a program,
# one prt costs a Python start plus one per gh call, and the suite makes
# about 150 runs and 1,900 gh calls: 50 s of process starts. The two Python
# tools prt starts most (TOOLS: claim-stamp, work-item) each run in a process of
# their own, but one forked from a process that has Python up and the stub
# loaded (Forks), so a call skips the interpreter's start and the stub's. The
# rest (gh-agent, card-id, git) start as they are and find the stub on PATH.
# PRT_TEST_SPAWN=1 runs every prt and tool as the program instead, and
# prt.test.py's test_00 holds the two ways to the same answer on every run.
import ast
import importlib.machinery
import importlib.util
import contextlib
import gc
import io
import json
import os
import py_compile
import random
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import types
import unittest
from pathlib import Path
from unittest import mock

PRT = Path(__file__).resolve().parent / "prt"
CS = Path(__file__).resolve().parent.parent / "hooks" / "claim-stamp.py"
SID = "abcdef12-0000-0000-0000-000000000000"
REPO = "o/r"

STUB = r'''#!/usr/bin/env python3
# A stand-in for gh: gh(args) answers one call from the fixtures in $PRT_STUB.
# On PATH it is a program, for the tools prt starts; the tests also load it
# as a module and call gh() directly, which starts no process.
import json, os, subprocess, sys
import re
RUN = subprocess.run  # the real one, whatever a test patches later


class Leave(Exception):
    pass


def gh(a):
    # Return (exit code, stdout, stderr) for the gh arguments a.
    S = os.environ["PRT_STUB"]
    out, err = [], []
    def print(*words, file=out, end="\n"):
        file.append(" ".join(map(str, words)) + end)
    def leave(code):
        raise Leave(code)
    try:
        code = answer(a, S, print, leave, err) or 0
    except Leave as e:
        code = e.args[0]
    return code, "".join(out), "".join(err)


def check_runs(reply):
    suites = ((reply["data"]["repository"]["object"] or {}).get("checkSuites") or {}).get("nodes") or []
    return [r for s in suites for r in s["checkRuns"]["nodes"]]


def answer(a, S, print, leave, err):
    def note(name, line):
        with open(os.path.join(S, name), "a") as f:
            f.write(line + "\n")
    note("calls", " ".join(a))
    if a[:2] == ["pr", "comment"] or (a[:1] == ["api"] and "-X" in a):
        note("write-env", os.environ.get("AGENT_BOT_OFF", ""))
    def arg(flag):
        return a[a.index(flag) + 1] if flag in a else None
    def fixture(name, default):
        p = os.path.join(S, name)
        if not os.path.exists(p):
            return default
        with open(p) as f:
            return f.read()
    def emit(data):
        prog = arg("--jq")
        if prog is None:
            print(data)
        else:
            print(RUN(["jq", "-r", prog], input=data, capture_output=True, text=True).stdout, end="")
    if a[:2] == ["repo", "view"]:
        if "repositoryTopics" in a:
            print(json.dumps({"repositoryTopics": [{"name": t} for t in os.environ.get("STUB_TOPICS", "").split()]}))
        else:
            print(json.dumps({"nameWithOwner": os.environ.get("STUB_REPO", "x/y")}))
    elif a[:2] == ["repo", "list"]:
        print(fixture("topic-" + arg("--topic") + ".json", "[]") if "--topic" in a else fixture("repos.json", "[]"))
    elif a[:2] == ["repo", "clone"]:
        RUN(["git", "init", "-q", a[3]], check=True)
    elif a[:2] == ["search", "prs"]:
        print(fixture("search.json", "[]"))
    elif a[:2] == ["api", "user"]:
        print("o")
    elif a[:2] == ["api", "graphql"]:
        if os.environ.get("STUB_GRAPHQL_FAIL"):
            print(os.environ["STUB_GRAPHQL_FAIL"], file=err)
            leave(1)
        q = next((x for x in a if x.startswith("query=")), "")
        if "checkSuites" in q:  # pr-blockers' head_runs, which read_form reuses
            oid = next(x[4:] for x in a if x.startswith("oid="))
            reply = json.loads(fixture("runs-" + oid + ".json", '{"data":{"repository":{"callers":null,"object":null}}}'))
            for i, r in enumerate(check_runs(reply)):
                r["id"] = "%s.%d" % (oid, i)
                del r["annotations"]
            print(json.dumps(reply))
            leave(0)
        if "nodes(ids:" in q:  # its second read: the triage runs' notices, by id
            nodes = []
            for x in a:
                if x.startswith("ids[]="):
                    oid, _, i = x[6:].partition(".")
                    r = check_runs(json.loads(fixture("runs-" + oid + ".json", "")))[int(i)]
                    nodes.append({"id": x[6:], "annotations": r["annotations"]})
            print(json.dumps({"data": {"nodes": nodes}}))
            leave(0)
        if "pullRequest(number" in q and "autoMergeRequest" in q:  # prt's read of one named PR
            repo = next(x[5:] for x in a if x.startswith("name="))
            n = int(next(x[7:] for x in a if x.startswith("number=")))
            nodes = json.loads(fixture("graphql-" + repo + ".json", ""))["data"]["repository"]["pullRequests"]["nodes"]
            one = next((x for x in nodes if x["number"] == n), None)
            reply = {"data": {"repository": {"pullRequest": one and {"state": "OPEN", **one}}}}
            if not one:
                reply["errors"] = [{"type": "NOT_FOUND", "path": ["repository", "pullRequest"]}]
                print("gh: Could not resolve to a PullRequest with the number of %d." % n, file=err)
            print(json.dumps(reply))
            leave(0 if one else 1)
        if "pullRequest(number" in q and "reviewThreads(" in q:  # pr-blockers: no open threads
            n = next(x[2:] for x in a if x.startswith("n="))
            none = '{"data":{"repository":{"pullRequest":{"reviewThreads":{"nodes":[]}}}}}'
            # nit_fix asks for each thread's last comment too
            print(fixture("found-" + n + ".json", none) if "last:comments" in q else none)
            leave(0)
        if "pullRequest(number" in q and "commits(" in q:  # pr-blockers: commit signatures
            n = next(x[2:] for x in a if x.startswith("n="))
            print(fixture("commits-pr-" + n + ".json", '{"data":{"repository":{"pullRequest":{"commits":{"nodes":[]}}}}}'))
            leave(0)
        name = next(x[5:] for x in a if x.startswith("name="))
        print(fixture("graphql-" + name + ".json", ""))
    elif a[0] == "api" and re.match(r"repos/o/\w+/(pulls|commits)", a[1]):
        # The REST and CCR routes prt falls back to; fixtures are named by route.
        m = re.match(r"repos/o/(\w+)/(pulls|commits)(?:/(\w+))?(?:/([\w-]+(?:/\w+)?))?", a[1].split("?")[0])
        repo, kind, ident, tail = m.groups()
        if "page=" in a[1] and "page=1" not in a[1]:
            print("[]")
        elif kind == "pulls" and ident == "comments":
            print(fixture("rest-comment-" + tail + ".json", "{}"))
        else:
            key = "-".join(x.replace("/", "-") for x in (kind, repo, ident, tail) if x)
            print(fixture("rest-" + key + ".json", '{"check_runs": []}' if tail == "check-runs" else
                          '{"state": "pending", "statuses": []}' if tail == "status" else
                          '{"number": %s, "title": "pr %s"}' % (ident, ident) if kind == "pulls" and ident
                          and ident.isdigit() and not tail else "[]"))
    elif a[0] == "api" and "/compare/" in a[1]:
        pair = a[1].split("/compare/")[1]
        base = pair.split("...")[0]
        emit(fixture("compare-" + pair + ".json", "") or fixture("compare-" + base + ".json",
                     '{"behind_by": %s, "files": []}' % os.environ.get("PRT_FAKE_BEHIND", "0")))
    elif a[0] == "api" and "/contents/" in a[1]:  # a visual repo has .github/show-dont-tell.yml
        repo = a[1].split("/")[2]
        if not os.path.exists(os.path.join(S, "visual-" + repo)):
            print("gh: Not Found (HTTP 404)", file=err)
            leave(1)
        emit('{"path": ".github/show-dont-tell.yml"}')
    elif a[0] == "api" and "/timeline?" in a[1]:
        emit(fixture("timeline-" + a[1].split("/")[-2] + ".json", "[]"))
    elif a[0] == "api" and a[1].endswith("/events"):
        emit(fixture("events-" + a[1].split("/")[-2] + ".json", "[]"))
    elif a[0] == "api" and "-X" in a:
        path = next(x for x in a if x.startswith("repos/"))
        if arg("-X") == "POST" and path.endswith("/comments"):
            emit('{"id": 777}')
    elif a[0] == "api" and a[1].endswith("/comments"):
        emit(fixture("comments-" + a[1].split("/")[-2] + ".json", "[]"))
    elif a[:2] == ["pr", "comment"]:
        pass
    elif a[:2] == ["pr", "view"]:
        print(fixture("view-" + a[2] + ".json", json.dumps({
            "mergeStateStatus": "CLEAN", "mergeable": "MERGEABLE", "headRefName": "b", "statusCheckRollup": [],
            "headRefOid": "%040d" % int(a[2]), "baseRefOid": "b" * 40, "isCrossRepository": False})))
    else:
        leave(1)



if __name__ == "__main__":
    code, out, err = gh(sys.argv[1:])
    sys.stdout.write(out)
    sys.stderr.write(err)
    sys.exit(code)
'''


def node(n, paths=("bin/x",), labels=(), threads=(), body="", mergeable="MERGEABLE", ci="SUCCESS",
         lines=10, repo=REPO, auto=None, thread_total=None, draft=False, author=None, head=None,
         reviews=(), label_total=None, review_total=None, asked=(), hard=False):
    """Build a GraphQL pull-request fixture with configurable triage signals.
    A thread is an author, or (author, first comment body)."""
    threads = [t if isinstance(t, tuple) else (t, "") for t in threads]
    return {"number": n, "title": f"pr {n}", "url": f"https://github.com/{repo}/pull/{n}",
            "body": body, "isDraft": draft, "isCrossRepository": False, "mergeable": mergeable,
            "autoMergeRequest": auto,
            "baseRefName": "main", "baseRefOid": "b" * 40, "headRefName": head or f"b{n}", "headRefOid": f"{n:040d}",
            "additions": lines, "deletions": 0, "author": author or {"login": "me", "__typename": "User"},
            "files": {"totalCount": len(paths), "nodes": [{"path": p} for p in paths]},
            "labels": {"totalCount": len(labels) if label_total is None else label_total,
                       "nodes": [{"name": l} for l in labels]},
            "reviewThreads": {"totalCount": len(threads) if thread_total is None else thread_total,
                              "nodes": [{"isResolved": False, "comments": {"nodes": [
                                  {"url": f"https://github.com/{repo}/pull/{n}#t", "body": b, "author": a}]}}
                                  for a, b in threads]},
            "reviewRequests": {"nodes": [{"requestedReviewer": {"login": l}} for l in asked]},
            # a review is (state, author) on the head, or (state, author, the commit it reviewed)
            "latestOpinionatedReviews": {"totalCount": len(reviews) if review_total is None else review_total,
                                         "nodes": [{"state": r[0], "author": r[1], "commit": {
                "oid": r[2] if len(r) > 2 else f"{n:040d}"}} for r in reviews]},
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "FAILURE" if hard else ci},
                                              "status": {"context": {"state": "FAILURE"} if hard else None}}}]}}


BOT = {"login": "coderabbitai", "__typename": "Bot"}
CLAUDE = {"login": "claude", "__typename": "Bot"}
HUMAN = {"login": "me", "__typename": "User"}
OWNER = {"login": "o", "__typename": "User"}
DEPENDABOT = {"login": "dependabot", "__typename": "Bot"}
ACTIONS = {"login": "github-actions", "__typename": "Bot"}
CALLER = ".github/workflows/review.yml"


def ci_runs(verdict, workflow=CALLER, app="github-actions", reviewed=True):
    """head_runs' GraphQL reply: a base-branch caller of the shared review, a triage
    notice, and, where triage did not skip and reviewed holds, the review job's run."""
    uses = "jobs:\n  review:\n    uses: mark-brannan/.github/.github/workflows/claude-review.yml@main\n"
    runs = [{"name": "review / triage", "status": "COMPLETED", "conclusion": "SUCCESS",
             "startedAt": "2026-01-01T00:00:00Z",
             "annotations": {"nodes": [{"message": f"review triage: {verdict}"}]}}]
    if reviewed and not verdict.startswith("skip"):
        runs.append({"name": "review / review", "status": "COMPLETED", "conclusion": "SUCCESS",
                     "startedAt": "2026-01-01T00:01:00Z", "annotations": {"nodes": []}})
    return json.dumps({"data": {"repository": {
        "callers": {"entries": [{"path": CALLER, "object": {"text": uses}}]},
        "object": {"checkSuites": {"pageInfo": {"hasNextPage": False}, "nodes": [{
            "app": {"slug": app}, "workflowRun": {"file": {"path": workflow}},
            "checkRuns": {"pageInfo": {"hasNextPage": False}, "nodes": runs}}]}}}}})
PRS = [
    node(1, lines=5),
    node(2, paths=("hooks/a.sh",), lines=20),
    node(3, labels=("blocked",)),
    node(4, threads=(HUMAN,)),
    node(5),
    node(6, threads=(BOT,), lines=30, body="## Pencil:\n- **risk** · a default\n\nmore"),
    node(7, auto={"enabledBy": {"login": "me"}}),
    node(8, thread_total=101),
    node(9, paths=("docs/agent_decisions.md",), lines=11),
    node(10, paths=("skills/x/decided.md",), lines=12),
    node(11, mergeable="CONFLICTING", lines=13),
    node(12, draft=True),
    node(13, labels=("autorelease: pending",), author=ACTIONS, head="release-please--branches--main"),
    node(14, labels=("dependencies",), author=DEPENDABOT),
    node(15, hard=True, lines=14),
    node(16, paths=("skills/x/decided.md",)),
    node(17, paths=("CLAUDE.md",), labels=("merge",)),
    node(18, threads=((CLAUDE, "🤖 [should] [judgment] which way?"),)),
    node(19, ci="PENDING"),
]
# What each fixture PR's next step is under the default config.
NEXT = {1: "wait", 2: "wait", 3: "wait", 4: "fix", 5: "wait", 6: "fix", 7: "wait", 8: "wait", 9: "wait",
        10: "wait", 11: "fix", 12: "wait", 13: "wait", 14: "merge", 15: "fix", 16: "wait", 17: "wait",
        18: "wait", 19: "wait"}
FIXES = (f"{REPO}#6", f"{REPO}#11", f"{REPO}#15")
CONFIG = {"limits": {"prt": {"pr_cap": 0, "budget_usd": 60, "pr_budget_usd": 5}},
          "unattended_merge": {"enabled": True, "visual": "agent-check", "visual_large": "agent-check"}}
UNJUDGED = "no independent agent has reviewed whether it can merge without the user"
CLEAR = ("merge", "finished, and nothing in it waits for the user")


def rest_fixtures(stub, repo, nodes):
    """Write the REST/CCR shape of GraphQL fixture nodes, route by route."""
    name = repo.split("/")[1]
    rollup = {"SUCCESS": [{"name": "build", "status": "completed", "conclusion": "success"}],
              "FAILURE": [{"name": "build", "status": "completed", "conclusion": "failure"}],
              "PENDING": [{"name": "build", "status": "in_progress", "conclusion": None}]}

    def put(key, data):
        (stub / f"rest-{key}.json").write_text(json.dumps(data))

    def user(a):
        return {"login": a["login"], "type": a["__typename"]}

    put(f"pulls-{name}", [{"number": n["number"]} for n in nodes])
    for n in nodes:
        k, sha = n["number"], n["headRefOid"]
        auto = n["autoMergeRequest"]
        put(f"pulls-{name}-{k}", {
            "number": k, "title": n["title"], "html_url": n["url"], "body": n["body"], "draft": n["isDraft"],
            "mergeable": {"MERGEABLE": True, "CONFLICTING": False}.get(n["mergeable"]),
            "mergeable_state": "dirty" if n["mergeable"] == "CONFLICTING" else "clean",
            "base": {"ref": n["baseRefName"], "sha": n["baseRefOid"], "repo": {"full_name": repo}},
            "head": {"ref": n["headRefName"], "sha": sha, "repo": {"full_name": repo}},
            "auto_merge": auto and {"enabled_by": auto["enabledBy"]},
            "additions": n["additions"], "deletions": n["deletions"], "user": user(n["author"]),
            "changed_files": n["files"]["totalCount"], "labels": n["labels"]["nodes"],
            "requested_reviewers": [r["requestedReviewer"] for r in n["reviewRequests"]["nodes"]]})
        put(f"pulls-{name}-{k}-files", [{"filename": f["path"]} for f in n["files"]["nodes"]])
        put(f"pulls-{name}-{k}-reviews", [])
        threads = n["reviewThreads"]["nodes"]
        put(f"pulls-{name}-{k}-ccr-review_threads", [
            {"resolved": False, "outdated": False, "path": "x", "line": 1, "comment_ids": [k * 100 + i]}
            for i in range(len(threads))])
        for i, t in enumerate(threads):
            c = t["comments"]["nodes"][0]
            put(f"comment-{k * 100 + i}", {"html_url": c["url"], "body": c["body"], "user": user(c["author"])})
        state = n["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["state"]
        hard = n["commits"]["nodes"][0]["commit"]["status"]["context"]
        put(f"commits-{name}-{sha}-check-runs", {"check_runs": rollup["SUCCESS" if hard else state]})
        if hard:
            put(f"commits-{name}-{sha}-status", {"state": "failure", "statuses": [
                {"context": "fixup-hard", "state": "failure"}]})


def page(nodes):
    return json.dumps({"data": {"repository": {"pullRequests": {
        "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}}})


ROOT = PRT.parent.parent
PRT_CODE = compile(PRT.read_text(), str(PRT), "exec")
GH = types.ModuleType("gh_stub")
exec(compile(STUB, "gh_stub", "exec"), GH.__dict__)
RUN = subprocess.run
TOOLS = {str(p): compile(p.read_text(), str(p), "exec") for p in (CS, ROOT / "bin" / "work-item")}


class Forks:
    """Runs the TOOLS, each call in a process of its own.

    A tool's process is forked from one that did nothing but warm up, not from
    the test's: prt calls the tools from threads, and a fork beside running
    threads can deadlock."""
    path = None

    @classmethod
    def start(cls, folder, env):
        """Fork the parent of the tools' processes; call it before any thread starts."""
        cls.path = str(folder / "forks")
        # Compiled code is kept in the test's folder: prt and the tools write none, so
        # every run compiled lib/ again.
        cls.held, sys.pycache_prefix = sys.pycache_prefix, str(folder / "pycache")
        code = [p for p in ROOT.glob("lib/**/*.py") if ".test." not in p.name]
        for p in [*code, PRT, ROOT / "bin" / "pr-blockers"]:
            py_compile.compile(str(p), importlib.util.cache_from_source(str(p)), doraise=True)
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(cls.path)
        listener.listen(64)
        sys.stdout.flush()
        sys.stderr.flush()
        cls.pid = os.fork()
        if not cls.pid:
            try:
                cls.serve(listener, os.getppid(), folder / "warm", env)
            except BaseException:
                traceback.print_exc()
            finally:
                sys.stderr.flush()
                os._exit(1)
        listener.close()

    @classmethod
    def stop(cls):
        os.kill(cls.pid, signal.SIGKILL)
        os.waitpid(cls.pid, 0)
        cls.path, sys.pycache_prefix = None, cls.held

    @staticmethod
    def serve(listener, tests, store, env):
        # One run of each tool here, on a store and a ledger of its own, leaves the standard
        # library loaded and the patterns compiled; run_here forgets what is this checkout's.
        store.mkdir()
        (store / "1790000000aaaaaaaa.md").write_text(
            "# t\n\n## Brief\nx\n\n## Log\n2026-01-01T00:00:00Z abcdef12 status=claimed owner=agent repo=o/r\n")
        env = {**env, "WORK_ITEM_DIR": str(store), "HOME": str(store)}
        for words in ([str(ROOT / "bin" / "work-item"), "list"], [str(CS), "card-claims"]):
            run_here(TOOLS[words[0]], words, env)
        gc.collect()
        gc.freeze()  # a collection in a tool's process would copy every page it shares with this one
        signal.signal(signal.SIGCHLD, signal.SIG_IGN)  # the kernel reaps the tools
        listener.settimeout(1)
        while os.getppid() == tests:  # a killed test run leaves nothing behind
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                continue
            if not os.fork():
                try:
                    listener.close()
                    signal.signal(signal.SIGCHLD, signal.SIG_DFL)
                    with conn.makefile("rb") as f:
                        argv, env, stdin = json.loads(f.readline())
                    try:
                        reply = run_here(TOOLS[argv[0]], argv, env, stdin)
                    except Exception:  # what python does with a tool that raised
                        reply = 1, "", traceback.format_exc()
                    conn.sendall(json.dumps(reply).encode())
                finally:
                    os._exit(0)
            conn.close()

    @classmethod
    def run(cls, argv, env, stdin):
        """(exit code, stdout, stderr) of one run of a tool."""
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(cls.path)
            s.sendall(json.dumps([argv, env, stdin]).encode() + b"\n")
            with s.makefile("rb") as f:
                said = f.read()
        if not said:
            raise RuntimeError(f"the process forked for {' '.join(argv)} died before it answered")
        return json.loads(said)


def ran(cmd, kw, code, out, err):
    """What subprocess.run(cmd, **kw) returns for that exit code and output."""
    if not any(kw.get(k) for k in ("text", "universal_newlines", "encoding", "errors")):
        out, err = (x.encode("utf-8", "surrogateescape") for x in (out, err))
    out, err = (x if kw.get("capture_output") or kw.get(k) == subprocess.PIPE else None
                for x, k in ((out, "stdout"), (err, "stderr")))
    if kw.get("check") and code:
        raise subprocess.CalledProcessError(code, cmd, out, err)
    return subprocess.CompletedProcess(cmd, code, out, err)


def run_or_stub(cmd, *args, **kw):
    """subprocess.run for a prt or a tool of TOOLS run here: a bare gh call is
    answered by the stub as a function, a tool runs in a process forked for it,
    anything else really runs."""
    words = [str(x) for x in cmd]
    if not args and not kw.get("cwd"):
        if words[0] == "gh" and not kw.get("env"):
            return ran(cmd, kw, *GH.gh(words[1:]))
        if Forks.path and not os.environ.get("PRT_TEST_SPAWN") and words[0] == sys.executable and words[1] in TOOLS:
            said = kw.get("input") or ""
            return ran(cmd, kw, *Forks.run(words[1:], dict(kw.get("env") or os.environ),
                                           said if isinstance(said, str) else said.decode()))
    if os.environ.get("STUB_AGENT") and cmd and str(cmd[0]).endswith("/gh-agent"):
        # The agent App, as a function too: it logs what it was asked to do.
        words = [str(x) for x in cmd[1:]]
        if words == ["--login"]:
            return subprocess.CompletedProcess(cmd, 0, "agent[bot]\n", "")
        with open(Path(os.environ["PRT_STUB"]) / "agent-calls", "a") as f:
            f.write(" ".join(words) + "\n")
        bad = os.environ.get("STUB_AGENT_FAIL", "")
        return subprocess.CompletedProcess(cmd, int(bool(bad)), "", bad)
    return RUN(cmd, *args, **kw)


def run_prt(args, env, stdin=None):
    """Run prt once and return (exit code, stdout, stderr)."""
    args = [str(a) for a in args]
    if os.environ.get("PRT_TEST_SPAWN"):
        p = RUN([sys.executable, str(PRT), *args], env=env, input=stdin, capture_output=True, text=True)
        return p.returncode, p.stdout, p.stderr
    return run_here(PRT_CODE, [str(PRT), *args], env, stdin)


def run_here(program, argv, env, stdin=None):
    """Run a program of this checkout in this process: (exit code, stdout, stderr).

    It is executed here as __main__ in a fresh module, under env,
    and what it loaded from this checkout is forgotten afterwards, so no run
    sees another's module state or the tests' own copy of a lib module: the
    same start a new process gives it."""
    out, err = io.StringIO(), io.StringIO()
    main = types.ModuleType("__main__")
    main.__file__ = argv[0]
    def ours(name):
        return name != "__main__" and str(getattr(sys.modules[name], "__file__", None) or "").startswith(str(ROOT))

    held = {name: sys.modules.pop(name) for name in list(sys.modules) if ours(name)}
    path, code = list(sys.path), 0
    with (mock.patch.dict(os.environ, env, clear=True), mock.patch.object(sys, "argv", argv),
          mock.patch.object(sys, "stdin", io.StringIO(stdin or "")), mock.patch("subprocess.run", run_or_stub),
          contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
        try:
            exec(program, main.__dict__)
        except SystemExit as e:
            code = e.code
            if not isinstance(code, int):  # sys.exit(None) is 0; sys.exit("words") prints them and is 1
                err.write("" if code is None else f"{code}\n")
                code = 0 if code is None else 1
        finally:
            sys.path[:] = path
            for name in list(sys.modules):
                if ours(name):
                    del sys.modules[name]
            sys.modules.update(held)
    return code, out.getvalue(), err.getvalue()


def load_prt():
    """prt as a module, its claim read switched off, for the unit tests."""
    loader = importlib.machinery.SourceFileLoader("prt_mod", str(PRT))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("prt_mod", loader))
    loader.exec_module(mod)
    mod.claims = lambda url: []
    mod._agent = {"agent[bot]", "agent", "app/agent"}
    return mod


class PrtBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """Create an isolated work-item store and a gh stub serving PR fixtures."""
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        T = cls.T = Path(cls.tmp.name)
        for d in ("bin", "home", "items", "stub", "tmp", "cache", "wt"):
            (T / d).mkdir()
        (T / "bin" / "gh").write_text(STUB)
        (T / "bin" / "gh").chmod(0o755)
        (T / "stub" / "graphql-r.json").write_text(page(PRS))
        (T / "stub" / "graphql-s.json").write_text(page([node(1, repo="o/s", lines=3)]))
        (T / "stub" / f"runs-{16:040d}.json").write_text(ci_runs("default (substantive-check: form only)"))
        (T / "stub" / "topic-project-p.json").write_text(json.dumps([{"name": "r"}, {"name": "s"}]))
        stamp = f"<!-- claim-stamp sid=99999999 epoch={int(time.time())} machine=host-1 -->"
        (T / "stub" / "comments-5.json").write_text(json.dumps([{"id": 1, "body": stamp}]))
        env = {k: v for k, v in os.environ.items()
               if k not in ("CI", "GITHUB_ACTIONS", "CLAUDE_CLAIM_STAMP", "XDG_CACHE_HOME", "AGENT_BOT_OFF")}
        cls.env = {**env, "PATH": f"{T / 'bin'}:{os.environ['PATH']}", "HOME": str(T / "home"),
                   "PRT_STUB": str(T / "stub"), "WORK_ITEM_DIR": str(T / "items"),
                   "CLAUDE_CODE_SESSION_ID": SID, "CLAUDE_STATE_REPO": str(T / "nostate"),
                   "TMPDIR": str(T / "tmp"), "XDG_CACHE_HOME": str(T / "cache"),
                   # every run reads this fixture, never the checkout's config.json
                   "PRT_CONFIG": str(T / "config.json")}
        (T / "config.json").write_text(json.dumps(CONFIG))
        (T / "stub" / "search.json").write_text(json.dumps(
            [{"repository": {"nameWithOwner": r}} for r in ("o/r", "o/s", "o/r")]))
        (T / "stub" / "repos.json").write_text(json.dumps([{"nameWithOwner": r} for r in ("o/r", "o/s", "o/t")]))
        Forks.start(T, cls.env)
        cls.addClassCleanup(Forks.stop)

    def prt(self, *args, stdin=None, code=0, env=None):
        """Run prt in the test environment, check its exit code, and return stdout.
        A verdict is logged where the log of agents' GitHub writes can be read."""
        if args[0] == "verdict":
            for d in (".git", "state/global/metrics/gh-writes"):
                (self.T / "state" / d).mkdir(parents=True, exist_ok=True)
            env = {"CLAUDE_STATE_REPO": str(self.T / "state"), **(env or {})}
        rc, out, err = run_prt(args, {**self.env, **(env or {})}, stdin)
        self.assertEqual(rc, code, out + err)
        return out

    def plan(self, *args, env=None, by_ref=False):
        """Return the JSON plan's PRs, by number or by owner/repo#n."""
        out = json.loads(self.prt(*args, "--json", env=env))
        return {(f["ref"] if by_ref else f["number"]): f for g in out["repos"] for f in g["prs"]}

    def calls(self):
        p = self.T / "stub" / "calls"
        return p.read_text().splitlines() if p.exists() else []

    def writes(self):
        """Return logged gh calls that post, clone, or use an explicit HTTP method."""
        return [c for c in self.calls() if c.startswith(("pr comment", "repo clone"))
                or " -X " in f" {c} "]

    def fixing(self, p):
        return sorted(n for n, f in p.items() if f["next"] == "fix")

    def config(self, name, data):
        cfg = self.T / name
        cfg.write_text(json.dumps(data))
        return {"PRT_CONFIG": str(cfg)}

    def judge(self, n, *verdict, repo=REPO, env=None):
        """Log an agent's verdict on a fixture PR's head; by default `clear`, answering for each of its files."""
        answered = [a for p in self.paths(n, repo) for a in ("--answers-for", p)]
        return self.prt("verdict", f"{repo}#{n}", f"{n:040d}", *(verdict or ("clear", *answered)), "--by", "agent-j", env=env)

    @staticmethod
    def paths(n, repo=REPO):
        return next(([f["path"] for f in p["files"]["nodes"]] for p in PRS if p["number"] == n and repo == REPO), [])

    def judged(self, *ns, repo=REPO, env=None, hold=""):
        """`clear` on those heads, or a hold with that line, written as the
        store's own log line: judge() without its processes."""
        for n in ns:
            said = f"value=hold by=agent-j session=abcdef12 note={hold}" if hold else (
                f"value=clear by=agent-j session=abcdef12 files={','.join(self.paths(n, repo)) or '-'}")
            (Path((env or self.env)["WORK_ITEM_DIR"]) / f"{1790000000 + n}aaaaaaaa.md").write_text(
                f"# t\n\n## Log\n2026-01-01T00:00:00Z abcdef12 status=open owner=agent repo={repo}\n"
                f"2026-01-01T00:00:00Z abcdef12 stop home={repo}#{n}\n"
                f"2026-01-01T00:00:00Z abcdef12 prt verdict kind=judged sha={n:040d} {said}\n")

    def queue_repo(self, name, n):
        """(ref, the stub's setters, env, the agent App's log) for a repo of its own with one PR, n."""
        stub, items = self.T / "stub", self.T / f"{name}-items"
        items.mkdir(exist_ok=True)
        log, wrote, repo = stub / "agent-calls", [stub / "agent-calls", stub / f"events-{n}.json"], f"o/{name}"
        self.addCleanup(lambda: [p.unlink(missing_ok=True) for p in wrote])

        def pr(head=f"{n:040d}", labels=("merge",), **kw):
            (stub / f"graphql-{name}.json").write_text(page([node(n, repo=repo, labels=labels, **kw) | {"headRefOid": head}]))

        def patch(sha, added, line=1, under="def x"):
            """The PR's own patch at that commit, as the compare API gives it, beside a line of
            the base's that differs with where it sits; None is a read that failed."""
            p = stub / f"compare-main...{sha}.json"
            wrote.append(p)
            p.write_text("not json" if added is None else json.dumps({"status": "diverged", "behind_by": 0, "files": [
                {"filename": "bin/x", "status": "modified", "sha": f"{line:040d}",
                 "patch": f"@@ -{line},2 +{line},2 @@ {under}\n a{line}\n-old\n+{added}"}]}))

        def labelled(i, login="agent[bot]", kind="Bot"):
            wrote[1].write_text(json.dumps([{"event": "labeled", "label": {"name": "merge"}, "id": i,
                                             "actor": {"login": login, "type": kind}}]))

        def unlabelled(at, login, kind):
            wrote[1].write_text(json.dumps([{"event": "unlabeled", "label": {"name": "merge"}, "id": 901, "created_at": at,
                                             "actor": {"login": login, "type": kind}}]))
        return (f"{repo}#{n}", types.SimpleNamespace(pr=pr, patch=patch, labelled=labelled, unlabelled=unlabelled),
                {"WORK_ITEM_DIR": str(items), "STUB_AGENT": "1"}, log)

    UNMET = ("flash a board before merging why you: the board is on your desk "
             "why this: https://github.com/o/r/pull/9#issuecomment-1 est: 15 min")

    def cards(self, items, owner):
        """The live cards of that owner in a store, as the board lists them."""
        out = run_or_stub([sys.executable, str(ROOT / "bin" / "work-item"), "list"], capture_output=True, text=True,
                          env={**self.env, "WORK_ITEM_DIR": str(items)}, check=True).stdout
        return [r.split("\t") for r in out.splitlines() if r.split("\t")[1] == owner]

    def log(self, items, i, *words):
        run_or_stub([sys.executable, str(ROOT / "bin" / "work-item"), *words[:1], i, *words[1:]], check=True,
                    capture_output=True, env={**self.env, "WORK_ITEM_DIR": str(items)})
