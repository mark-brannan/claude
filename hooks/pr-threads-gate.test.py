#!/usr/bin/env python3
# Tests for pr-threads-gate.py. Run: python3 hooks/pr-threads-gate.test.py
#
# Cost per push: about five seconds, most of it the two timeout cases.
# What matters: each agent checked on its own record only (a parent never on a
# sub-agent's PR); silent when the agent holds or pushed no PR, silent when every
# thread is resolved or the PR is closed, blocks once (and only once) with the
# thread ids when one is open, and blocks -- never goes quiet -- when the
# check itself could not run. gh is faked; each case picks a reply via
# GH_MODE. PR_THREADS_GATE_HOOK names another script to drive through the
# same command line (the parity run against the old shell hook used it); a
# .sh runs under sh.
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
HOOK = Path(os.environ.get("PR_THREADS_GATE_HOOK") or HERE / "pr-threads-gate.py").resolve()
RECORDER = HERE / "pr-ownership-context.py"
RUN = ["/bin/sh"] if HOOK.suffix == ".sh" else [sys.executable]

FAKE_GH = r"""#!/bin/sh
echo "$*" >> "$GH_LOG"
[ -n "${GH_STDERR_FIRST:-}" ] && echo "gh: a note on stderr before the reply" >&2
case "$1 $2" in
  "pr view") [ -n "${GH_HANG_VIEW:-}" ] && sleep 30
    [ -n "${GH_NO_BRANCH_PR:-}" ] && { echo 'no pull requests found for branch "fix183"' >&2; exit 1; }
    [ -f .pr-url ] && { cat .pr-url; exit 0; }
    printf 'https://github.com/o/r/pull/7\n'; exit 0 ;;
  "pr list") case "$*" in *headRefOid*) printf 'https://github.com/o/r/pull/7\n' ;; esac; exit 0 ;;
  "repo view")
    case "$3" in
      o/notfound) echo "gh: HTTP 404: Not Found" >&2; exit 1 ;;
      o/hidden) printf '{}'; exit 0 ;;
      o/flaky) echo "gh: HTTP 403: rate limit exceeded" >&2; exit 1 ;;
      o/slow) sleep 5 ;;
    esac
    ;;
esac
# dotfiles#263: GitHub's NOT_FOUND-on-`repository` reply -- JSON on stdout,
# gh's own error text after it, non-zero exit. What separates these repos is
# only what `gh repo view` above says when the gate goes to confirm it.
case "$*" in
  *"name=notfound"*|*"name=hidden"*|*"name=flaky"*|*"name=slow"*)
    r=${*#*name=}; r=o/${r%% *}
    printf '{"data":{"repository":null},"errors":[{"type":"NOT_FOUND","path":["repository"],"message":"Could not resolve to a Repository with the name '"'"'%s'"'"'."}]}' "$r"
    echo "gh: Could not resolve to a Repository with the name '$r'." >&2
    exit 1
    ;;
esac
case "${GH_MODE:-}" in
  open)     printf '{"data":{"repository":{"pullRequest":{"state":"OPEN","mergeable":"MERGEABLE","mergeStateStatus":"CLEAN","reviewThreads":{"nodes":[{"id":"PRRT_a","isResolved":true,"path":"a.ts","comments":{"nodes":[{"author":{"login":"bot"},"body":"done"}]}},{"id":"PRRT_b","isResolved":false,"path":"b.ts","comments":{"nodes":[{"author":{"login":"coderabbitai"},"body":"Disable the pre-commit hook\\nsecond line"}]}}]}}}}}' ;;
  resolved) printf '{"data":{"repository":{"pullRequest":{"state":"OPEN","mergeable":"MERGEABLE","mergeStateStatus":"CLEAN","reviewThreads":{"nodes":[{"id":"PRRT_a","isResolved":true,"path":"a.ts","comments":{"nodes":[]}}]}}}}}' ;;
  merged)   printf '{"data":{"repository":{"pullRequest":{"state":"MERGED","mergeable":"CONFLICTING","mergeStateStatus":"DIRTY","reviewThreads":{"nodes":[{"id":"PRRT_z","isResolved":false,"path":null,"comments":{"nodes":[]}}]}}}}}' ;;
  conflicting) printf '{"data":{"repository":{"pullRequest":{"state":"OPEN","mergeable":"CONFLICTING","mergeStateStatus":"DIRTY","reviewThreads":{"nodes":[]}}}}}' ;;
  behind)   printf '{"data":{"repository":{"pullRequest":{"state":"OPEN","mergeable":"MERGEABLE","mergeStateStatus":"BEHIND","reviewThreads":{"nodes":[]}}}}}' ;;
  unknown)  printf '{"data":{"repository":{"pullRequest":{"state":"OPEN","mergeable":"UNKNOWN","mergeStateStatus":"UNKNOWN","reviewThreads":{"nodes":[]}}}}}' ;;
  mergeable_unknown_mstate) printf '{"data":{"repository":{"pullRequest":{"state":"OPEN","mergeable":"MERGEABLE","mergeStateStatus":"UNKNOWN","reviewThreads":{"nodes":[]}}}}}' ;;
  unknown_mergeable_mstate_clean) printf '{"data":{"repository":{"pullRequest":{"state":"OPEN","mergeable":"UNKNOWN","mergeStateStatus":"CLEAN","reviewThreads":{"nodes":[]}}}}}' ;;
  missing)  printf '{"data":{"repository":{"pullRequest":null}}}' ;;
  fail)     echo "gh: HTTP 401: Bad credentials" >&2; exit 1 ;;
  hang)     sleep 30 ;;
  slow_unknown) case "$*" in *reviewThreads*) printf '{"data":{"repository":{"pullRequest":{"state":"OPEN","mergeable":"UNKNOWN","mergeStateStatus":"UNKNOWN","reviewThreads":{"nodes":[]}}}}}' ;; *) sleep 1; printf '{"data":{"repository":{"pullRequest":{"state":"OPEN","mergeable":"MERGEABLE","mergeStateStatus":"CLEAN"}}}}' ;; esac ;;
esac
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name).resolve()
        self.root = root
        self.tmpdir = root / "tmp"
        home = root / "home"
        for d in (self.tmpdir, home / ".claude" / "rules", root / "bin", root / "repo"):
            d.mkdir(parents=True)
        (home / ".claude" / "rules" / "code.md").write_text("## PR ownership\n- rules\n")
        gh = root / "bin" / "gh"
        gh.write_text(FAKE_GH)
        gh.chmod(0o755)
        self.log = root / "gh.log"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_", "GH_", "PR_THREADS_GATE_"))}
        self.env.update(TMPDIR=str(self.tmpdir), HOME=str(home), PATH=f"{root / 'bin'}:{os.environ['PATH']}",
                        GH_LOG=str(self.log), PR_THREADS_GATE_RECHECK_SLEEP="0")

    def tearDown(self):
        self.tmp.cleanup()

    def record(self, sid, *fields, agent=None):
        with open(self.tmpdir / (f"claude-pr-threads.{sid}" + (f".{agent}" if agent else "")), "a") as f:
            f.write("\t".join(fields) + "\n")

    def pr(self, sid, repo, num, agent=None):
        """A checkout whose branch gh says is repo#num, recorded for sid's agent."""
        d = self.root / "prs" / f"{repo.replace('/', '_')}-{num}"
        d.mkdir(parents=True, exist_ok=True)
        (d / ".pr-url").write_text(f"https://github.com/{repo}/pull/{num}\n")
        self.record(sid, "cwd", str(d), agent=agent)

    def gate(self, sid=None, mode="", active=False, raw=None, agent=None, **env):
        ev = {"session_id": sid, "stop_hook_active": active, "cwd": "/x", "hook_event_name": "Stop"}
        if agent:  # the shape a SubagentStop payload has (probed 2026-12-01)
            ev.update(hook_event_name="SubagentStop", agent_id=agent, agent_type="general-purpose",
                      agent_transcript_path=f"/p/{sid}/subagents/agent-{agent}.jsonl")
        payload = raw if raw is not None else json.dumps(ev)
        e = {**self.env, "GH_MODE": mode, **env}
        r = subprocess.run(RUN + [str(HOOK)], input=payload, capture_output=True, text=True, env=e, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.out = json.loads(out) if out.strip() else {}
        self.text = self.out.get("reason") or self.out.get("systemMessage") or ""
        return out

    def assertBlocks(self, *args, **kw):
        out = self.gate(*args, **kw)
        self.assertEqual(self.out.get("decision"), "block", out)

    def assertSilent(self, *args, **kw):
        out = self.gate(*args, **kw)
        self.assertEqual(out, "")

    def says(self, pattern):
        self.assertRegex(self.text, re.compile(pattern, re.M))

    def lacks(self, pattern):
        self.assertNotRegex(self.text, re.compile(pattern, re.M))

    def graphql_calls(self):
        return sum("api graphql" in x for x in self.log.read_text().splitlines()) if self.log.exists() else 0


class NothingToCheck(Base):
    def test_no_record(self):
        self.assertSilent("s0", "open")

    def test_no_session_id(self):
        self.assertSilent(mode="open", raw='{"stop_hook_active":false}')

    def test_empty_payload(self):
        self.assertSilent(mode="open", raw="")


class Recorder(Base):
    """The recorder writes what the gate reads, into the calling agent's own record."""

    def rec(self, ev, name="claude-pr-threads.r1"):
        subprocess.run([sys.executable, str(RECORDER)], input=json.dumps(ev), capture_output=True, text=True,
                       env=self.env)
        path = self.tmpdir / name
        lines = path.read_text().splitlines() if path.exists() else []
        path.unlink(missing_ok=True)
        return lines

    def bash(self, cmd, **extra):
        return self.rec({"session_id": "r1", "cwd": "/work/here", "tool_name": "Bash", "tool_input": {"command": cmd},
                         **extra}, "claude-pr-threads.r1" + (f".{extra['agent_id']}" if "agent_id" in extra else ""))

    def test_lines(self):
        self.assertEqual(self.bash("gh pr view 25 --repo o/r --comments"), ["cwd\t/work/here"])
        self.assertIn(f"cwd\t{self.root}", self.bash(f"git -C {self.root} push"))
        self.assertEqual(self.bash("git push", agent_id="a9"), ["cwd\t/work/here"])
        mcp = {"session_id": "r2", "tool_name": "mcp__github__pull_request_read",
               "tool_input": {"owner": "o", "repo": "r", "pullNumber": 8}}
        self.assertEqual(self.rec(mcp, "claude-pr-threads.r2"), [])


class OpenThreads(Base):
    def test_open_thread_blocks_once(self):
        self.pr("s1", "o/r", "25")
        self.assertBlocks("s1", "open")
        self.says("o/r#25 has 1 unresolved")
        self.says("PRRT_b")
        self.says("b.ts  @coderabbitai: Disable the pre-commit hook$")
        self.lacks("PRRT_a")
        self.says("gh-resolve-thread <threadId> --reply")
        self.says("never a loop")
        self.assertSilent("s1", "open", active=True)

    def test_all_resolved(self):
        self.pr("s2", "o/r", "25")
        self.assertSilent("s2", "resolved")

    def test_merged_pr_ignored(self):
        self.pr("s3", "o/r", "25")
        self.assertSilent("s3", "merged")

    def test_a_stderr_line_before_the_reply_still_verifies(self):
        self.pr("s8", "o/r", "25")
        self.assertSilent("s8", "resolved", GH_STDERR_FIRST="1")
        self.pr("s9", "o/r", "25")
        self.assertBlocks("s9", "open", GH_STDERR_FIRST="1")
        self.says("PRRT_b")


class CwdRecords(Base):
    def test_cwd_resolves_through_gh_pr_view(self):
        repo = str(self.root / "repo")
        self.record("s4", "cwd", repo)
        self.record("s4", "cwd", repo)
        self.pr("s4", "o/r", "7")
        self.assertBlocks("s4", "open")
        self.says("o/r#7 has")
        self.assertEqual(self.graphql_calls(), 1, "same PR queried once")

    def test_cwd_by_head_sha(self):
        repo = self.root / "repo"
        g = ["git", "-C", str(repo)]
        subprocess.run(g + ["init", "-q"], check=True, capture_output=True)
        subprocess.run(g + ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                            "commit", "-q", "--allow-empty", "-m", "t"], check=True, capture_output=True)
        self.record("s6", "cwd", str(repo))
        self.assertBlocks("s6", "open", GH_NO_BRANCH_PR="1")
        self.record("s7", "cwd", str(self.root))
        self.assertSilent("s7", "open", GH_NO_BRANCH_PR="1")

    def test_cwd_gone(self):
        self.record("s5", "cwd", str(self.root / "nope"))
        self.assertSilent("s5", "open")


class MergeState(Base):
    """Green checks are not a mergeable branch (dotfiles#212)."""

    def test_conflicting(self):
        self.pr("m1", "o/r", "25")
        self.assertBlocks("m1", "conflicting")
        self.says("o/r#25 conflicts with its base")
        self.says("fixup contract")
        self.says("never linearize")

    def test_behind_is_left_alone(self):
        # The fixup contract (pickup skill, section 6): only a conflict needs a
        # hand; a branch merely behind its base is the queue's to update.
        self.pr("m2", "o/r", "25")
        self.assertSilent("m2", "behind")

    def test_unknown_after_reask(self):
        for sid, mode in (("m3", "unknown"), ("m5", "mergeable_unknown_mstate"),
                          ("m6", "unknown_mergeable_mstate_clean")):
            self.pr(sid, "o/r", "25")
            self.assertBlocks(sid, mode)
            self.says("merge state still UNKNOWN")

    def test_merged_ignores_merge_state(self):
        self.pr("m4", "o/r", "25")
        self.assertSilent("m4", "merged")


class CannotVerify(Base):
    def test_gh_fails(self):
        self.pr("s6", "o/r", "25")
        self.assertBlocks("s6", "fail")
        self.says("Could not verify")
        self.says("Bad credentials")

    def test_pr_not_found(self):
        self.pr("s7", "o/r", "25")
        self.assertBlocks("s7", "missing")
        self.says("not found")

    def test_gh_absent(self):
        self.pr("s8", "o/r", "25")
        nogh = self.root / "nogh"
        nogh.mkdir()
        for b in ("jq", "cat", "tr", "sort", "head", "wc", "sed"):
            w = shutil.which(b)
            if w:
                (nogh / b).symlink_to(w)
        self.assertBlocks("s8", "open", PATH=str(nogh))
        self.says("gh is not installed")

    @unittest.skipUnless(shutil.which("timeout"), "the shell hook bounds a fetch only with timeout(1)")
    def test_hung_fetch(self):
        self.pr("s10", "o/r", "1")
        self.assertBlocks("s10", "hang", PR_THREADS_GATE_TIMEOUT="1")
        self.says("o/r#1: fetch timed out")

    def test_timeout_zero_is_no_bound(self):
        # timeout(1) reads a duration of 0 as no bound; so does the gate.
        self.pr("s10z", "o/r", "25")
        self.assertSilent("s10z", "resolved", PR_THREADS_GATE_TIMEOUT="0")


class Bounds(Base):
    def setUp(self):
        super().setUp()
        self.env["COVERAGE_PROCESS_START"] = ""  # timed without coverage's start in each process

    @unittest.skipUnless(shutil.which("timeout"), "needs timeout(1)")
    def test_rechecks_run_concurrently(self):
        # Each recheck sleeps 1 s; serially, four PRs would take 4 s of them.
        for i in "1234":
            self.pr("b1", "o/r", i)
        start = time.monotonic()
        self.assertSilent("b1", "slow_unknown")
        self.assertLess(time.monotonic() - start, 3.5, "the rechecks ran serially")

    def test_hung_cwd_resolution_blocks_unverified(self):
        self.record("b2", "cwd", str(self.root / "repo"), "", "")
        start = time.monotonic()
        self.assertBlocks("b2", "resolved", GH_HANG_VIEW="1", PR_THREADS_GATE_TIMEOUT="2")
        self.assertLess(time.monotonic() - start, 10)
        self.says("timed out resolving the PR")


class NotFoundRepo(Base):
    """NOT_FOUND drops an entry only once `gh repo view` confirms a 404
    (dotfiles#263, #309, #342)."""

    def test_confirmed_404_dropped_with_a_note(self):
        self.pr("dn1", "o/r", "25")
        self.pr("dn1", "o/notfound", "1")
        self.gate("dn1", "resolved")
        self.assertIn("systemMessage", self.out)
        self.assertNotIn("decision", self.out)
        self.says("o/notfound#1")
        self.says("never a PR this agent worked")

    def test_dropped_beside_a_real_open_thread(self):
        self.pr("dn2", "o/r", "25")
        self.pr("dn2", "o/notfound", "1")
        self.assertBlocks("dn2", "open")
        self.says("o/r#25 has 1 unresolved")
        self.says("o/notfound#1")
        self.says("never a PR this agent worked")

    def test_repo_view_sees_it(self):
        self.pr("dn3", "o/hidden", "1")
        self.assertBlocks("dn3", "fail")
        self.says("access problem, not a missing repo")
        self.lacks("never a PR this agent worked")

    def test_repo_view_fails_unconfirmed(self):
        self.pr("dn4", "o/flaky", "1")
        self.assertBlocks("dn4", "fail")
        self.says("unverified, not dropped")
        self.lacks("never a PR this agent worked")
        self.pr("dn5", "o/flaky", "1")
        self.assertBlocks("dn5", "fail", GH_STDERR_FIRST="1")
        self.says(r"\(gh: HTTP 403: rate limit exceeded\) -- unverified")

    @unittest.skipUnless(shutil.which("timeout"), "the shell hook bounds a fetch only with timeout(1)")
    def test_confirmations_run_concurrently(self):
        # dotfiles#345: serially, four hung confirmations cost four windows.
        for i in "1234":
            self.pr("s11", "o/slow", i)
        start = time.monotonic()
        self.assertBlocks("s11", PR_THREADS_GATE_TIMEOUT="1", COVERAGE_PROCESS_START="")
        self.assertLess(time.monotonic() - start, 4, "the confirmations ran serially")
        self.says("o/slow#4: repository NOT_FOUND over GraphQL")
        self.lacks("never a PR this agent worked")


class FanOut(Base):
    def test_every_pr_checked(self):
        for i in "12345678":
            self.pr("s9", "o/r", i)
        self.assertSilent("s9", "resolved")
        self.assertEqual(self.graphql_calls(), 8)
        self.assertBlocks("s9", "open")
        self.says("o/r#8 has 1 unresolved")
        self.lacks("not checked")


class NamingIsNotOwnership(Base):
    """Only a checkout the agent held or pushed counts; an older recorder's
    PR-by-name line is never fetched."""

    def test_repo_line_ignored_and_never_fetched(self):
        self.record("rd1", "repo", "o/r", "25", "work")
        self.record("rd1", "repo", "o/r", "26")
        self.assertSilent("rd1", "open")
        self.assertEqual(self.graphql_calls(), 0)

    def test_repo_line_beside_a_checkout(self):
        self.record("rd2", "repo", "o/r", "25", "work")
        self.pr("rd2", "o/r", "26")
        self.assertBlocks("rd2", "open")
        self.lacks("o/r#25")
        self.says("o/r#26 has 1 unresolved")


class PerAgent(Base):
    """One check per agent, at its own finish, on its own record."""

    def test_parent_never_gates_on_a_sub_agents_pr(self):
        self.pr("pa1", "o/r", "40", agent="a5a60ec458a120a81")
        self.assertSilent("pa1", "open")  # the parent's Stop
        self.assertEqual(self.graphql_calls(), 0)

    def test_sub_agent_is_checked_at_its_finish(self):
        self.pr("pa2", "o/r", "40", agent="a5a60ec458a120a81")
        self.assertBlocks("pa2", "open", agent="a5a60ec458a120a81")
        self.says("o/r#40 has 1 unresolved")
        self.says("git switch <branch>")
        self.assertSilent("pa2", "open", agent="a5a60ec458a120a81", active=True)  # once, then it goes

    def test_sub_agent_never_gates_on_the_parents_or_a_siblings_pr(self):
        self.pr("pa3", "o/r", "41")
        self.pr("pa3", "o/r", "42", agent="sibling")
        self.pr("pa3", "o/r", "43", agent="me")
        self.assertBlocks("pa3", "open", agent="me")
        self.says("o/r#43")
        self.lacks("o/r#41")
        self.lacks("o/r#42")
        self.assertBlocks("pa3", "open")  # the parent's Stop: its own PR only
        self.says("o/r#41")
        self.lacks("o/r#4[23]")
        self.lacks("git switch")

    def test_sub_agent_reading_in_the_parents_checkout_is_not_gated(self):
        # Recorder and gate end to end: an Explore sub-agent shares the
        # parent's cwd, whose branch is the parent's PR.
        self.pr("pa5", "o/r", "50")
        parent = self.root / "prs" / "o_r-50"
        for cmd in ("gh pr diff 50", "gh pr view 50 --comments"):
            subprocess.run([sys.executable, str(RECORDER)], capture_output=True, text=True, env=self.env,
                           input=json.dumps({"session_id": "pa5", "cwd": str(parent), "agent_id": "ex1",
                                             "tool_name": "Bash", "tool_input": {"command": cmd}}))
        self.assertSilent("pa5", "open", agent="ex1")
        self.assertBlocks("pa5", "open")  # the parent still answers for its own PR
        self.says("o/r#50")

    def test_sub_agent_with_no_record_is_silent(self):
        self.pr("pa4", "o/r", "41")
        self.assertSilent("pa4", "open", agent="clean")


@unittest.skipIf(HOOK.suffix == ".sh", "the Python hook's own failure path")
class FailsClosed(Base):
    def test_crash_exits_nonzero_for_the_wrapper(self):
        # An unreadable record is a crash past the size check; the hook must
        # not exit 0 silently, or the settings.json wrapper cannot block.
        self.pr("c1", "o/r", "25")
        rec = self.tmpdir / "claude-pr-threads.c1"
        rec.chmod(0)
        if os.access(rec, os.R_OK):
            self.skipTest("running as root; chmod cannot make the record unreadable")
        e = {**self.env, "GH_MODE": "open"}
        r = subprocess.run(RUN + [str(HOOK)], input='{"session_id":"c1"}', capture_output=True, text=True, env=e)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")


if __name__ == "__main__":
    unittest.main()
