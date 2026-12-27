#!/usr/bin/env python3
# Tests for touch-count. Run: python3 bin/touch-count.test.py
# Offline: gh is injected, the state dir is a temp dir.
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True
TOOL = Path(__file__).resolve().parent / "touch-count"
spec = importlib.util.spec_from_loader("touch_count", importlib.machinery.SourceFileLoader("touch_count", str(TOOL)))
tc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tc)

T0 = tc.epoch("2026-01-01T00:00:00Z")


def w(ts, verb, target, repo="o/r", sid="s1", who="user"):
    row = {"ts": ts, "t": tc.epoch(ts), "verb": verb, "target": target, "repo": repo, "session_id": sid}
    return {**row, "as": who} if who else row


def ev(pr, ts, event="merged"):
    return {"pr": pr, "ts": ts, "event": event, "actor": "human", "note": ""}


class EpochTest(unittest.TestCase):
    def test_spellings(self):
        self.assertEqual(tc.epoch("2026-01-01T00:00Z"), T0)
        self.assertEqual(tc.epoch("2026-01-01T00:00"), T0)
        self.assertEqual(tc.epoch("2026-01-01T00:00:00"), T0)
        self.assertEqual(tc.epoch("2026-01-01T01:00+01:00"), T0)
        with self.assertRaises(ValueError):
            tc.epoch("yesterday")


class NamesPrTest(unittest.TestCase):
    def test_number_url_and_api_path(self):
        self.assertTrue(tc.names_pr(w("2026-01-01T00:00:00Z", "pr merge", "7"), 7, ""))
        self.assertFalse(tc.names_pr(w("2026-01-01T00:00:00Z", "pr merge", "17"), 7, ""))
        self.assertTrue(tc.names_pr(w("2026-01-01T00:00:00Z", "pr create", "https://github.com/o/r/pull/7"), 7, ""))
        self.assertTrue(tc.names_pr(w("2026-01-01T00:00:00Z", "api POST", "repos/o/r/issues/7/labels"), 7, ""))
        self.assertFalse(tc.names_pr(w("2026-01-01T00:00:00Z", "api POST", "repos/o/r/issues/70/labels"), 7, ""))

    def test_head_branch_names_it_and_graphql_names_nothing(self):
        self.assertTrue(tc.names_pr(w("2026-01-01T00:00:00Z", "pr merge", "claude/x"), 7, "claude/x"))
        self.assertFalse(tc.names_pr(w("2026-01-01T00:00:00Z", "api POST", "graphql"), 7, "claude/x"))


class PrEventsTest(unittest.TestCase):
    PR = {"number": 7, "title": "t", "author": {"login": "app/agent"}, "createdAt": "2026-01-01T00:01:00Z",
          "headRefName": "claude/x"}

    def test_passive_merge_close_and_window_flag(self):
        events = [
            {"event": "mentioned", "actor": {"login": "human"}, "created_at": "2026-01-01T00:02:00Z"},
            {"event": "committed", "author": {"name": "H"}},
            {"event": "merged", "actor": {"login": "human"}, "created_at": "2026-01-01T00:03:00Z"},
            {"event": "closed", "actor": {"login": "human"}, "created_at": "2026-01-01T00:03:00Z"},
            {"event": "reviewed", "user": {"login": "bot"}, "submitted_at": "2026-01-01T00:02:30Z", "body": "ok"},
            {"event": "labeled", "actor": {"login": "human"}, "created_at": "2026-01-01T09:00:00Z",
             "label": {"name": "late"}},
        ]
        out = tc.pr_events(self.PR, events, T0, T0 + 3600)
        self.assertEqual([(e["event"], e["actor"], e["inside"]) for e in out],
                         [("opened", "agent[bot]", True), ("merged", "human", True),
                          ("reviewed", "bot", True), ("labeled", "human", False)])

    def test_pushes_are_dropped_and_signed_posts_marked(self):
        def e(kind, body=""):
            return {"event": kind, "actor": {"login": "human"}, "created_at": "2026-01-01T00:02:00Z", "body": body}
        out = tc.pr_events(self.PR, [
            e("head_ref_force_pushed"), e("head_ref_deleted"),
            e("commented", "\U0001F916 done"),
            e("commented", "done\n\n\U0001F916 opus \u00b7 medium \u00b7 0123abcd\n"),
            e("commented", "looks good \U0001F916"),
        ], T0, T0 + 3600)
        self.assertEqual([x["signed"] for x in out[1:]], [True, True, False])


class MatchTest(unittest.TestCase):
    def test_nearest_write_once_each(self):
        writes = [w("2026-01-01T00:00:05Z", "pr merge", "7"), w("2026-01-01T00:00:20Z", "pr merge", "7")]
        pairs = tc.match([ev(7, "2026-01-01T00:00:18Z"), ev(7, "2026-01-01T00:00:19Z")], writes, "o/r", {})
        self.assertEqual([p[1]["ts"] for p in pairs], ["2026-01-01T00:00:20Z", "2026-01-01T00:00:05Z"])

    def test_no_time_window(self):
        pairs = tc.match([ev(7, "2026-01-02T00:00:00Z")], [w("2026-01-01T00:00:00Z", "pr merge", "7")], "o/r", {})
        self.assertIsNotNone(pairs[0][1])

    def test_no_match_on_other_pr_verb_repo_identity_or_graphql(self):
        for bad in (w("2026-01-01T00:00:00Z", "pr merge", "8"),
                    w("2026-01-01T00:00:00Z", "pr comment", "7"),
                    w("2026-01-01T00:00:00Z", "pr merge", "7", repo="o/other"),
                    w("2026-01-01T00:00:00Z", "pr merge", "7", repo=""),
                    w("2026-01-01T00:00:00Z", "pr merge", "7", who="app"),
                    w("2026-01-01T00:00:00Z", "api POST", "graphql")):
            pairs = tc.match([ev(7, "2026-01-01T00:00:00Z")], [bad], "o/r", {})
            self.assertIsNone(pairs[0][1], bad)

    def test_a_row_without_identity_counts_only_for_pr_merge(self):
        self.assertTrue(tc.ran_as_user(w("2026-01-01T00:00:00Z", "pr merge", "7", who="")))
        self.assertFalse(tc.ran_as_user(w("2026-01-01T00:00:00Z", "pr comment", "7", who="")))

    def test_unknown_event_matches_any_verb_naming_the_pr(self):
        pairs = tc.match([ev(7, "2026-01-01T00:00:00Z", "locked")], [w("2026-01-01T00:00:01Z", "pr lock", "7")],
                         "o/r", {})
        self.assertIsNotNone(pairs[0][1])


class MainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        os.makedirs(f"{d}/metrics/gh-writes/s1")
        os.makedirs(f"{d}/metrics/sessions/s1")
        os.makedirs(f"{d}/metrics/decisions/s1")
        rows = [w("2026-01-01T00:10:05Z", "pr merge", "7"),
                w("2026-01-01T00:05:00Z", "pr create", "https://github.com/o/r/pull/7"),
                w("2026-01-01T00:30:00Z", "api POST", "graphql"),
                w("2026-01-01T00:31:00Z", "pr comment", "7", who="")]
        with open(f"{d}/metrics/gh-writes/s1/s1-abc.jsonl", "w") as fh:
            fh.write("\n".join(json.dumps({k: v for k, v in r.items() if k != "t"}) for r in rows) + "\nnot json\n")
        with open(f"{d}/metrics/sessions/s1/s1-abc.json", "w") as fh:
            json.dump({"user_turns": 3}, fh)
        with open(f"{d}/metrics/decisions/s1/s1-abc.jsonl", "w") as fh:
            fh.write(json.dumps({"ts": "2026-01-01T00:30:00Z"}) + "\n" + json.dumps({"ts": "2026-02-01T00:00:00Z"}) + "\n")

    def tearDown(self):
        self.tmp.cleanup()

    def gh(self, args):
        if args[:2] == ["api", "user"]:
            return {"login": "Human"}
        if args[:2] == ["pr", "list"]:
            return [{"number": 7, "title": "t", "author": {"login": "human"}, "createdAt": "2026-01-01T00:05:01Z",
                     "headRefName": "claude/x", "mergedAt": "2026-01-01T00:10:00Z"}]
        if args[0] == "api":
            return [[{"event": "merged", "actor": {"login": "human"}, "created_at": "2026-01-01T00:10:00Z"},
                     {"event": "closed", "actor": {"login": "human"}, "created_at": "2026-01-01T00:10:00Z"},
                     {"event": "labeled", "actor": {"login": "human"}, "created_at": "2026-01-01T00:20:00Z",
                      "label": {"name": "ok"}},
                     {"event": "commented", "actor": {"login": "mergify[bot]"}, "created_at": "2026-01-01T00:09:00Z"}]]
        raise AssertionError(args)

    def run_main(self, *extra):
        out = io.StringIO()
        with redirect_stdout(out):
            code = tc.main(["--repo", "o/r", "--since", "2026-01-01T00:00Z", "--until", "2026-01-01T01:00Z",
                            "--state", self.tmp.name, *extra], gh=self.gh)
        return code, out.getvalue()

    def test_report(self):
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("merged PRs        1  (#7)", out)
        self.assertIn("matched         2", out)
        self.assertIn("human GitHub      1  (labeled 1)", out)
        self.assertIn("human prompts     3", out)
        self.assertIn("decisions         1", out)
        self.assertIn("touches/PR      4.0", out)
        self.assertIn("labeled                ok", out)
        self.assertIn("mergify[bot]", out)
        self.assertIn("2026-01-01T00:30:00Z  api POST graphql", out)
        self.assertIn("1 writes in the window were logged without who ran them", out)
        self.assertIn("not seen:", out)

    def test_json(self):
        code, out = self.run_main("--json", "--session", "nobody")
        data = json.loads(out)
        self.assertEqual(data["merged"], [7])
        self.assertEqual([e["event"] for e in data["human_github"]], ["labeled"])
        self.assertEqual(data["prompts"], 0)
        self.assertTrue(data["not_seen"])

    def test_earlier_and_signed_posts_use_up_their_own_writes(self):
        def post(at, body):
            return {"event": "commented", "actor": {"login": "human"}, "created_at": at, "body": body}
        base = self.gh

        def gh(args):
            if args[0] == "api" and args[1] != "user":
                return [[post("2025-12-31T23:00:00Z", "@mergifyio refresh"),
                         post("2026-01-01T00:40:00Z", "mine"),
                         post("2026-01-01T00:41:00Z", "\U0001F916 an agent's")]]
            return base(args)
        self.gh = gh
        with open(f"{self.tmp.name}/metrics/gh-writes/s1/s1-abc.jsonl", "w") as fh:
            for at, target in (("2025-12-31T23:00:00Z", "7"), ("2026-01-01T00:41:00Z", "7"),
                               ("2026-01-01T00:42:00Z", "99")):
                row = w(at, "pr comment", target)
                fh.write(json.dumps({k: v for k, v in row.items() if k != "t"}) + "\n")
        data = json.loads(self.run_main("--json")[1])
        self.assertEqual([e["note"] for e in data["human_github"] if e["event"] == "commented"], ["mine"])
        self.assertEqual(data["to_check"], [], "a write on a PR not merged here has no event to match")

    def test_cap_is_said(self):
        two = [{"number": 8, "title": "u", "author": {"login": "x"}, "createdAt": "2026-01-01T00:40:00Z",
                "headRefName": "b", "mergedAt": "2026-01-01T00:50:00Z"}]
        base = self.gh

        def gh(args):
            if args[:2] == ["pr", "list"]:
                return (base(args) + two)[:int(args[args.index("--limit") + 1])]
            return base(args)
        self.gh = gh
        code, out = self.run_main("--max-prs", "1")
        self.assertIn("merged PRs        1  (#7)", out)
        self.assertIn("capped at 1 (--max-prs)", out)
        code, out = self.run_main("--max-prs", "1", "--json")
        self.assertTrue(json.loads(out)["capped"])
        code, out = self.run_main("--max-prs", "2")
        self.assertNotIn("capped", out)

    def test_usage(self):
        with self.assertRaises(SystemExit) as cm, redirect_stdout(io.StringIO()):
            tc.main(["--repo", "o/r", "--since", "2026-01-01T01:00Z", "--until", "2026-01-01T00:00Z"], gh=self.gh)
        self.assertEqual(cm.exception.code, 2)

    def test_github_failure_exits_1(self):
        def broken(args):
            raise RuntimeError("rate limited")
        with self.assertRaises(SystemExit) as cm:
            tc.main(["--repo", "o/r", "--since", "2026-01-01T00:00Z", "--until", "2026-01-01T01:00Z",
                     "--state", self.tmp.name, "--login", "h"], gh=broken)
        self.assertEqual(cm.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
