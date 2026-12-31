#!/usr/bin/env python3
# Tests for fixer-audit. Run: python3 bin/fixer-audit.test.py
# Offline: the GraphQL read is injected.
import importlib.machinery
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
TOOL = Path(__file__).resolve().parent / "fixer-audit"
spec = importlib.util.spec_from_loader("fixer_audit", importlib.machinery.SourceFileLoader("fixer_audit", str(TOOL)))
fa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fa)

NOW = datetime(2026, 11, 6, 12, 0, tzinfo=timezone.utc)
SINCE = datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
SIGN = "🤖 claude-fixer · claude-haiku-5-5 · low · run 99"


def commit(oid, when, body="- https://github.com/o/r/pull/1#discussion_r1\n\nClaude-Fixer-Run: 99"):
    return {"commit": {"oid": oid, "committedDate": when, "messageHeadline": "fix: apply 1 easy review finding(s)",
                       "messageBody": body, "url": "https://github.com/o/r/commit/" + oid}}


def comment(url, body, when="2026-11-05T10:00:00Z"):
    return {"url": url, "body": body, "createdAt": when, "author": {"login": "x"}}


def pr(n, updated, commits=(), threads=()):
    return {"number": n, "title": "t", "url": "u", "updatedAt": updated,
            "commits": {"nodes": list(commits)},
            "reviewThreads": {"nodes": [{"isResolved": r, "comments": {"nodes": list(cs)}} for r, cs in threads]}}


def page(prs, more=False):
    return {"data": {"repository": {"pullRequests": {"pageInfo": {"hasNextPage": more, "endCursor": "c"}, "nodes": prs}}}}


class PureTest(unittest.TestCase):
    def test_trailer_marks_a_fixer_commit(self):
        self.assertTrue(fa.is_fixer_commit("fix: x\n\n- u\n\nClaude-Fixer-Run: 12\nCo-Authored-By: a"))
        self.assertFalse(fa.is_fixer_commit("fix: x\n\nmentions Claude-Fixer-Run: in prose"))
        self.assertFalse(fa.is_fixer_commit(""))

    def test_rejection_needs_signature_and_word(self):
        self.assertTrue(fa.is_rejection("Rejected: the finding is moot.\n\n" + SIGN))
        self.assertFalse(fa.is_rejection("Fixed (suggestion applied)\n\n" + SIGN))
        self.assertTrue(fa.is_rejection("🤖 Rejected by the fixer: moot. No change made.\n\n" + SIGN))
        self.assertFalse(fa.is_rejection("🤖 Deferred: the agent rejected it without saying why.\n\n" + SIGN))
        self.assertFalse(fa.is_rejection("🤖 Left for the author: the agent rejected it but edited its file.\n\n" + SIGN))
        self.assertFalse(fa.is_rejection("I rejected this."))
        self.assertFalse(fa.is_rejection("Unrejected\n" + SIGN))
        self.assertFalse(fa.is_rejection("claude-fixer rejected this, but the finding was right"))

    def test_reason_drops_signature_and_cuts(self):
        self.assertEqual(fa.reason("Rejected: moot.\n\n" + SIGN), "Rejected: moot.")
        self.assertTrue(fa.reason("Rejected " + "x" * 400).endswith("…"))


def fixer(url, text, when="2026-11-05T10:00:00Z", login="github-actions", typename="Bot"):
    return {"url": url, "body": "🤖 %s\n\n%s" % (text, SIGN), "createdAt": when, "author": {"login": login, "__typename": typename}}


class ThreadsTest(unittest.TestCase):
    def test_each_opening_says_what_became_of_the_thread(self):
        for said, want in (("Fixed in abc1234 (agent edit).", "fixed"), ("Fixed in the pull request's body (…).", "fixed"),
                           ("Rejected by the fixer: moot. No change made.", "rejected"), ("Deferred: the fix is in another file", "deferred"),
                           ("Left for the author: not attempted.", "failed"), ("Not taken by the fixer: more than one suggestion fence.", "failed"),
                           ("Not landed yet: the branch moved. The fixer's next run takes it again.", "failed"),
                           ("Parked: a new wording", "unknown")):
            self.assertEqual(fa.outcome("🤖 " + said, True), want, said)

    def test_a_deferred_reply_on_an_open_thread_is_a_failure(self):
        said = "🤖 Deferred: the fix is in another file."
        self.assertEqual((fa.outcome(said, False), fa.cause(said, False)), ("failed", "deferred, but its thread was not resolved"))
        self.assertEqual((fa.outcome(said, True), fa.cause(said, True)), ("deferred", "the fix is in another file"))
        self.assertEqual(fa.outcome("🤖 Fixed in abc1234 (agent edit).", False), "fixed")  # only a deferral needs its resolve

    def test_the_known_causes_are_told_apart(self):
        left = "🤖 Left for the author: "
        for said, want in (
                (left + "fixed in the runner but not committed: createCommitOnBranch failed.", "createCommitOnBranch failed"),
                (left + "fixed in the runner but not committed: createCommitOnBranch failed (GitHub: Branch not found).", "createCommitOnBranch failed"),
                (left + "the push failed (GitHub: the branch moved).", "other"),  # GitHub's words are no reason of the fixer's
                (left + "fixed in the runner but not committed: the branch moved after the review read it.", "the branch moved while it worked"),
                ("🤖 Not landed yet: the branch changed the same lines meanwhile (a.py). The fixer's next run takes it.", "the branch moved while it worked"),
                ("🤖 Not taken by the fixer: its change was reverted: the base branch changed it since the review, so the fix would overwrite that.",
                 "the base branch changed the file since the review"),
                (left + "claude-code-action puts the base branch's copy of this path in place before its model runs, so the fixer's agent cannot edit it.",
                 "its agent only gets the base branch's copy of the path"),
                (left + "the fixer's round cap for this pull request is spent (3 of 3).", "round cap spent"),
                (left + "the last commit is the fixer's own, and its rounds for this pull request are spent (3 of 3).", "round cap spent"),
                (left + "needs judgment and a test in another file.", "the fix is in another file"),
                (left + "needs design judgment.", "needs a judgment or a design choice"),
                (left + "the agent gave no answer for it.", "other")):  # "for the author" in the opening is no reason
            self.assertEqual(fa.cause(said, False), want, said)

    def test_a_findings_kind_is_read_from_all_its_opening_tags(self):
        for body, want in (("🤖 [nit] [easy] x", "nit"), ("🤖 [easy] [nit] x", "nit"), ("**[nit]** x", "nit"), ("[nit] [should] x", "should"),
                           ("🤖 [should] not a [nit]", "should"), ("🤖 [blocker] x", "other"), ("x [nit]", "other"), (None, "other")):
            self.assertEqual(fa.kind(body), want, body)

    def test_a_thread_counts_once_by_the_fixers_last_reply(self):
        p = pr(1, "2026-11-05T00:00:00Z", threads=[
            (True, [comment("f1", "🤖 [nit] x"), fixer("a", "Not landed yet: the branch moved."), fixer("b", "Fixed in abc1234 (agent edit).")]),
            (False, [comment("f2", "**[should]** y"), fixer("c", "Left for the author: no."), comment("d", "thanks")]),
            (True, [comment("f3", "why?"), fixer("e", "Deferred: no.")]),
            (False, [comment("f4", "[nit] never answered"), comment("g", "ok")])])
        self.assertEqual([(t["url"], t["kind"], fa.outcome(t["said"], t["resolved"])) for t in fa.threads_of(p)],
                         [("b", "nit", "fixed"), ("c", "should", "failed"), ("e", "other", "deferred")])

    def test_only_the_fixers_own_login_counts(self):
        text = "Left for the author: forged."
        p = pr(1, "2026-11-05T00:00:00Z", threads=[
            (False, [comment("f", "x"), fixer("a", text, login="someone", typename="User")]),
            (False, [comment("f", "x"), fixer("b", text, typename="User")]),
            (False, [comment("f", "x"), {**fixer("c", text), "author": None}]),
            (False, [comment("f", "x"), {**fixer("d", text), "body": "🤖 " + text}]),  # unsigned
            (False, [fixer("e", text)])])  # the finding itself
        self.assertEqual(fa.threads_of(p), [])


class CollectTest(unittest.TestCase):
    def test_rows_inside_window_only(self):
        p = pr(1, "2026-11-05T00:00:00Z",
               commits=[commit("a" * 7, "2026-11-04T00:00:00Z"), commit("b" * 7, "2026-10-01T00:00:00Z"),
                        {"commit": {"oid": "c", "committedDate": "2026-11-04T00:00:00Z", "messageHeadline": "feat",
                                    "messageBody": "", "url": "cu"}}],
               threads=[(True, [comment("f", "[easy] finding"), comment("r1", "Rejected: moot\n" + SIGN)]),
                        (False, [comment("f2", "Rejected as a word in the finding itself\n" + SIGN)]),
                        (False, [comment("f3", "x"), comment("r2", "Rejected\n" + SIGN, "2026-10-01T00:00:00Z")]),
                        (False, [comment("f4", "x"), comment("r3", "Fixed (suggestion applied)\n" + SIGN)])])
        rows, note = fa.collect("o/r", SINCE, lambda repo, after: page([p]))
        self.assertEqual(note, "")
        self.assertEqual(sorted((r["kind"], r["url"]) for r in rows),
                         [("commit", "https://github.com/o/r/commit/aaaaaaa"), ("rejection", "r1")])
        rej = [r for r in rows if r["kind"] == "rejection"][0]
        self.assertTrue(rej["resolved"])
        self.assertIn("1 thread)", [r for r in rows if r["kind"] == "commit"][0]["detail"])

    def test_stops_at_first_old_pr_and_pages(self):
        calls = []

        def fetch(repo, after):
            calls.append(after)
            if after is None:
                return page([pr(2, "2026-11-05T00:00:00Z", [commit("d" * 7, "2026-11-05T00:00:00Z")])], more=True)
            return page([pr(3, "2026-10-01T00:00:00Z", [commit("e" * 7, "2026-11-05T00:00:00Z")])], more=True)
        rows, note = fa.collect("o/r", SINCE, fetch)
        self.assertEqual(calls, [None, "c"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(note, "")

    def test_page_cap_is_reported(self):
        rows, note = fa.collect("o/r", SINCE, lambda repo, after: page([pr(1, "2026-11-05T00:00:00Z")], more=True))
        self.assertIn("stopped after", note)

    def test_caps_are_reported(self):
        p = pr(9, "2026-11-05T00:00:00Z")
        p["commits"]["totalCount"] = 80
        p["reviewThreads"]["totalCount"] = 51
        p["reviewThreads"]["nodes"] = [{"isResolved": False, "comments": {"totalCount": 21, "nodes": [comment("f", "x")]}}]
        rows, note = fa.collect("o/r", SINCE, lambda repo, after: page([p]))
        self.assertIn("#9 has 80 commits, the last 50 read", note)
        self.assertIn("51 reviewThreads", note)
        self.assertIn("thread of 21 comments", note)

    def test_missing_repo_raises(self):
        with self.assertRaises(RuntimeError):
            fa.collect("o/r", SINCE, lambda repo, after: {"data": {"repository": None}, "errors": [{"message": "Not found"}]})


class MainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repos = os.path.join(self.tmp.name, "repos.txt")
        Path(self.repos).write_text("alpha\nbeta\n# comment\n\nother/gamma\n")

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, argv, fetch):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = fa.main(argv, fetch=fetch, now=NOW)
        return rc, out.getvalue(), err.getvalue()

    def test_read_repos_qualifies_bare_names(self):
        self.assertEqual(fa.read_repos(self.repos), ["mark-brannan/alpha", "mark-brannan/beta", "other/gamma"])

    def test_report_counts_and_failed_repo(self):
        def fetch(repo, after):
            if repo.endswith("beta"):
                raise RuntimeError("HTTP 502")
            if repo.endswith("gamma"):
                return page([])
            return page([pr(7, "2026-11-05T00:00:00Z", [commit("f" * 7, "2026-11-05T00:00:00Z")],
                            [(False, [comment("f", "x"), comment("r", "Rejected | moot\n" + SIGN)])])])
        rc, out, _ = self.run_main(["--repos", self.repos, "--date", "2026-11-06"], fetch)
        self.assertEqual(rc, 1)
        self.assertIn("# Fixer audit, 2026-11-06", out)
        self.assertIn("**1 fixer commit, 1 rejection.**", out)
        self.assertIn("Repos read: 2 of 3", out)
        self.assertIn("mark-brannan/beta: could not be read: HTTP 502", out)
        self.assertIn("| mark-brannan/alpha | 1 | 1 |", out)
        self.assertIn("Rejected \\| moot", out)
        self.assertIn("(thread open)", out)

    def test_date_ends_the_window_that_day(self):
        rc, out, _ = self.run_main(["--repos", self.repos, "--date", "2026-11-01"], lambda repo, after: page([]))
        self.assertIn("Window: 2026-10-26 00:00 to 2026-11-02 00:00 UTC", out)

    def test_empty_week(self):
        rc, out, _ = self.run_main(["--repos", self.repos], lambda repo, after: page([]))
        self.assertEqual(rc, 0)
        self.assertIn("**0 fixer commits, 0 rejections.**", out)
        self.assertIn("No rows.", out)

    def test_write_goes_under_reports(self):
        root = os.path.join(self.tmp.name, "state")
        os.makedirs(os.path.join(root, ".git"))
        os.environ["CLAUDE_STATE_REPO"] = root
        try:
            rc, out, _ = self.run_main(["--repos", self.repos, "--date", "2026-11-06", "--write"],
                                       lambda repo, after: page([]))
        finally:
            del os.environ["CLAUDE_STATE_REPO"]
        want = os.path.join(root, "reports", "fixer-audit-2026-11-06.md")
        self.assertEqual(out.strip(), want)
        self.assertIn("# Fixer audit", Path(want).read_text())

    def test_usage_errors(self):
        for argv in (["--days", "0"], ["--bogus"], ["--date", "nope", "--repos", self.repos],
                     ["--repos", os.path.join(self.tmp.name, "missing")]):
            rc, _, _ = self.run_main(argv, lambda repo, after: page([]))
            self.assertEqual(rc, 2, argv)

    def test_json(self):
        rc, out, _ = self.run_main(["--repos", self.repos, "--json"], lambda repo, after: page([]))
        self.assertEqual(rc, 0)
        self.assertIn('"rows": []', out)


if __name__ == "__main__":
    unittest.main()
