#!/usr/bin/env python3
"""Tests for bin/pr-attention, lib/pr_attention.py and the board page's
/attention routes. Run: python3 bin/pr-attention.test.py

Scratch folders, a fake `claude` on PATH and a server on a free port; no
network beyond 127.0.0.1. Cost per push: about a second.
"""
import contextlib
import http.client
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "lib"))
loader = importlib.machinery.SourceFileLoader("pr_attention_cli", str(HERE / "pr-attention"))
cli = importlib.util.module_from_spec(importlib.util.spec_from_loader("pr_attention_cli", loader))
loader.exec_module(cli)
pa = cli.pa
import board_page as bp  # noqa: E402
import when  # noqa: E402

LIM = {"cutoff": None, "usd_per_pr": 1, "usd_per_run": 5, "at_once": 1, "look_back_days": 14, "page_days": 14,
       "high": 60, "low": 40, "low_confidence": 65, "unread_cap": 50, "sample": 2, "min_marks": 2, "examples_chars": 6000, "lowering_marks": 3}
OWNER = {"login": "o", "__typename": "User"}
AGENT = {"login": "o-agent", "__typename": "Bot"}


def pull(n=1, **kw):
    return {"number": n, "title": "t", "url": f"https://github.com/o/r/pull/{n}", "body": "", "isDraft": False,
            "isCrossRepository": False, "mergeable": "MERGEABLE", "createdAt": "2026-12-01T00:00:00Z", "mergedAt": None,
            "state": "OPEN", "mergedBy": None, "author": AGENT, "headRefName": "b", "headRefOid": "h1",
            "repository": {"nameWithOwner": "o/r", "isFork": False, "isArchived": False}, "labels": {"nodes": []},
            "latestOpinionatedReviews": {"nodes": []}, "reviewThreads": {"totalCount": 0, "nodes": []},
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "SUCCESS", "contexts": {"nodes": []}}}}]}, **kw}


class Store(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = t.name
        for p in (mock.patch.dict(os.environ, {"PR_ATTENTION_DIR": t.name}), mock.patch.object(pa, "limits", lambda: LIM),
                  mock.patch.object(pa, "picture", lambda src: None)):
            p.start()
            self.addCleanup(p.stop)

    def score(self, ref, attention, confidence=90, head="h1", merged=False, **kw):
        pa.append({"kind_of_row": "score", "ref": ref, "head": head, "title": "T " + ref, "attention": attention,
                   "confidence": confidence, "label": "none", "why": "w " + ref, **kw})
        if merged:
            pa.append({"kind_of_row": "outcome", "ref": ref, "head": head, "state": "merged", "at": when.stamp(), "by": "q",
                       "yes": False})

    def sections(self):
        return {k: [[p["ref"] for p in g] for g in gs] for k, gs in pa.audit(pa.load(), LIM).items() if gs}


class Rows(Store):
    def test_two_machines_never_write_one_file(self):
        for host in ("mac", "box.local"):
            with mock.patch.object(pa.socket, "gethostname", lambda h=host: h):
                self.score("o/r#1", 10)
        self.assertEqual({p.parent.name for p in Path(self.dir).glob("*/*.jsonl")}, {"mac", "box"})

    def test_a_mark_stays_on_the_score_it_was_made_on(self):
        self.score("o/r#1", 10)
        first = pa.load()["o/r#1"]["scored_at"]
        pa.mark("o/r#1", "needed", first)
        self.assertEqual(pa.load()["o/r#1"]["mark"]["mark"], "needed")
        with mock.patch.object(pa.when, "stamp", lambda t=None: "2099-01-01T00:00:00Z"):
            self.score("o/r#1", 80)  # the same head, scored again
        self.assertIsNone(pa.load()["o/r#1"]["mark"])
        with self.assertRaises(ValueError):
            pa.mark("o/r#1", "right", first)
        self.assertEqual(len(pa.marks(pa.rows_of())), 1)  # still counted, still an example

    def test_clear_takes_a_mark_back(self):
        self.score("o/r#1", 10)
        pa.mark("o/r#1", "right")
        pa.mark("o/r#1", "clear")
        self.assertIsNone(pa.load()["o/r#1"]["mark"])

    def test_a_mark_needs_a_score_and_a_known_word(self):
        with self.assertRaises(ValueError):
            pa.mark("o/r#9", "right")
        self.score("o/r#1", 10)
        with self.assertRaises(ValueError):
            pa.mark("o/r#1", "maybe")


class Audit(Store):
    def test_each_kind_of_mismatch_has_its_section(self):
        unmet = [{"quote": "flash a board", "met": "unknown"}]
        self.score("o/a#1", 10, merged=True, conditions=unmet)
        self.score("o/a#2", 80, merged=True)
        self.score("o/a#3", 10)
        self.score("o/a#4", 50, confidence=40)
        self.score("o/a#5", 10, conditions=unmet)
        self.score("o/a#6", 5, merged=True, by="m")
        self.score("o/a#7", 90)
        self.score("o/a#8", 90, conditions=[{"quote": "x", "met": "yes"}])
        self.assertEqual(self.sections(), {
            "broken": [["o/a#1"]], "missed": [["o/a#2"]], "overheld": [["o/a#3"]], "unsure": [["o/a#4"]],
            "waiting": [["o/a#5"]], "sample": [["o/a#6"]], "rest": [["o/a#7"], ["o/a#8"]]})

    def test_copies_of_one_change_share_a_row_led_by_the_highest(self):
        lines = [str(i) for i in range(10)]
        self.score("o/a#1", 61, merged=True, lines=lines)
        self.score("o/b#1", 70, merged=True, lines=lines[:9])
        self.score("o/b#2", 65, merged=True, lines=["else"])
        self.assertEqual(self.sections()["missed"], [["o/b#1", "o/a#1"], ["o/b#2"]])
        pa.mark("o/b#1", "right")
        self.assertEqual(self.sections()["marked"], [["o/b#1", "o/a#1"]])

    def test_a_hedge_that_reached_the_owner_and_one_that_merged_are_two_groups(self):
        hedge = {"label": "legal", "why": "may matter", "verdict": "hedge"}
        self.score("o/a#1", 10, claim=hedge)
        self.score("o/a#2", 10, claim={**hedge, "verdict": "wrong-label"})
        self.score("o/a#3", 10, claim=hedge, merged=True, by="m")
        self.score("o/a#4", 12, worry="may break a licence", merged=True, by="m")
        self.assertEqual(self.sections(), {"worried": [["o/a#3"], ["o/a#4"]], "hedged": [["o/a#1"]], "overheld": [["o/a#2"]]})

    def test_two_prs_of_one_repo_are_never_copies(self):
        a, b = ({"ref": f"o/a#{n}", "lines": ["x"]} for n in (1, 2))
        self.assertFalse(pa.same_change(a, b))

    def test_the_spot_check_is_small_and_holds_still(self):
        for n in range(8):
            self.score(f"o/a#{n}", 5, head=f"h{n}", merged=True, by="m")
        first = self.sections()["sample"]
        self.assertEqual((len(first), first), (2, self.sections()["sample"]))

    def test_hit_rate_by_band_and_by_label(self):
        for n, conf, label, word in ((1, 90, "legal", "wrong-label"), (2, 84, "legal", "not-needed"), (3, 55, "guard", "right")):
            self.score(f"o/a#{n}", 80, confidence=conf, label=label)
            pa.mark(f"o/a#{n}", word)
        got = pa.marks(pa.rows_of())
        self.assertEqual(pa.hit_rate(got)[1::2], [("50–64", 1, 1, 55), ("80–100", 2, 1, 87)])
        self.assertEqual(pa.label_rate(got), [("legal", 2, 0), ("guard", 1, 1)])
        page = pa.page()
        self.assertIn("<td>Legal</td><td>2</td><td>0%</td>", page)
        self.assertIn("<td>Guard</td><td>1</td><td>–</td>", page)  # too few marks for a rate

    def test_rows_from_before_labels_break_nothing(self):
        pa.append({"kind_of_row": "score", "ref": "o/r#1", "head": "h1", "title": "T", "attention": 9, "confidence": 9, "kind": 0})
        pa.append({"kind_of_row": "mark", "ref": "o/r#1", "head": "h1", "mark": "wrong", "attention": 9, "confidence": 9})
        self.assertEqual((pa.load(), pa.lessons(pa.marks(pa.rows_of()), LIM)), ({}, ("", 0, {})))
        self.assertIn("Nothing marked yet", pa.page())

    def marked(self, *words):
        """The standing marks after marking one guard PR with each (word, attention)."""
        for n, (word, attention) in enumerate(words, 1):
            with mock.patch.object(pa.when, "stamp", lambda t=None, n=n: f"2099-01-0{n}T00:00:00Z"):
                self.score(f"o/a#{n}", attention, label="guard")
                pa.mark(f"o/a#{n}", word)
        return pa.marks(pa.rows_of())

    @staticmethod
    def refs(text):
        return [x.split()[1] for x in text.splitlines() if x.startswith("- ")]

    def test_a_raising_mark_teaches_at_once_corrections_first_within_the_room(self):
        given = self.marked(("right", 80), ("needed", 10), ("wrong-label", 70), ("right", 10), ("clear", 10))
        up, left_out, down = pa.lessons(given, LIM)
        self.assertEqual((self.refs(up), left_out, down), (["o/a#3", "o/a#2", "o/a#1"], 0, {}))

    def test_raising_marks_past_their_room_keep_the_newest_and_the_row_says_so(self):
        given = self.marked(*[("needed", 10)] * 5)
        up, left_out, _ = pa.lessons(given, {**LIM, "examples_chars": 200})
        self.assertEqual((self.refs(up), left_out), (["o/a#5", "o/a#4"], 3))
        words = mock.Mock(lessons=(up, left_out, {}))
        facts = {"ref": "o/r#1", "head": "h1", "title": "t", "lines": [], "change": "c", "claim": None, "unread": []}
        with mock.patch.object(cli, "gather", lambda *a: (facts, pull(), ["x"], {})), \
                mock.patch.object(cli, "judge", lambda want, row, *a: {**row, "attention": 70, "confidence": 80, "label": "rule", "why": "w"}):
            cli.score_one("o/r#1", words, {})
        self.assertIn("3 of your older marks did not fit", pa.page())

    def test_lowering_marks_never_crowd_out_a_raising_one(self):
        for n, (word, attention, label) in enumerate((("needed", 10, "legal"), ("wrong-label", 70, "money"), ("right", 80, "rule"),
                                                      *[("not-needed", 80, "guard")] * 40), 1):
            with mock.patch.object(pa.when, "stamp", lambda t=None, n=n: f"2099-01-01T00:00:{n:02}Z"):
                self.score(f"o/a#{n}", attention, label=label)
                pa.mark(f"o/a#{n}", word)
        lim = {**LIM, "examples_chars": 1000}
        text = pa.lessons(pa.marks(pa.rows_of()), lim)[2]["guard"]
        refs = self.refs(text)
        self.assertEqual(set(refs[:3]), {"o/a#1", "o/a#2", "o/a#3"})
        self.assertEqual(refs[3], "o/a#43")  # then the newest that lower, in what is left
        self.assertTrue(3 < len(refs) < 43 and len(text) <= 1000)
        # With no room left there is no second look, and the page does not claim one.
        given = pa.marks(pa.rows_of())
        self.assertEqual(pa.lessons(given, {**LIM, "examples_chars": 300})[2], {})
        self.assertIn("fill the room", pa.note(given[-1], given, {**LIM, "examples_chars": 300}))

    def test_lowering_marks_wait_for_enough_that_agree(self):
        given = self.marked(("not-needed", 80), ("not-needed", 80), ("right", 10))
        self.assertEqual(pa.lessons(given, LIM), ("", 0, {}))
        self.assertIn("1 more", pa.note(given[0], given, LIM))
        self.assertIn("2, 1 more to lower a score", pa.page(lim=LIM))
        given = self.marked(*[("not-needed", 80)] * 3)
        up, _, down = pa.lessons(given, LIM)
        self.assertEqual((up, list(down), self.refs(down["guard"])), ("", ["guard"], ["o/a#3", "o/a#2", "o/a#1"]))

    def test_three_marks_on_one_pr_are_one(self):
        for n in (1, 2, 3):
            with mock.patch.object(pa.when, "stamp", lambda t=None, n=n: f"2099-01-0{n}T00:00:00Z"):
                self.score("o/a#1", 80, label="guard")
                pa.mark("o/a#1", "not-needed")
        self.assertEqual(pa.lessons(pa.marks(pa.rows_of()), LIM)[2], {})

    def test_one_mark_against_holds_the_lowering_ones(self):
        for against in (("needed", 10), ("right", 80), ("wrong-label", 80)):
            given = self.marked(*[("not-needed", 80)] * 3, against)
            self.assertEqual(pa.lessons(given, LIM)[2], {}, against)
            self.assertIn("did need you", pa.note(given[0], given, LIM))

    def test_needed_me_on_a_lowered_score_stops_the_lowering(self):
        self.marked(*[("not-needed", 80)] * 3)
        self.score("o/a#9", 15, unlowered={"attention": 80, "label": "guard", "why": "w"})
        pa.mark("o/a#9", "needed")
        self.assertEqual(pa.lessons(pa.marks(pa.rows_of()), LIM)[2], {})

    def test_a_merge_the_marks_lowered_is_shown(self):
        was = {"attention": 80, "label": "guard", "why": "a check is skipped"}
        self.score("o/a#1", 15, merged=True, by="m", unlowered=was)
        self.score("o/a#2", 15, merged=True, by="m", unlowered={**was, "attention": 50})
        self.assertEqual(self.sections(), {"lowered": [["o/a#1"]], "sample": [["o/a#2"]]})
        self.assertIn("Without them: <b>80, Guard:</b>", pa.page())

    def test_pr_text_cannot_write_markup_into_the_page(self):
        self.score("o/a#1", 80, question="<script>x</script>", merged=True)
        self.assertNotIn("<script>x", pa.page())


class Words(unittest.TestCase):
    def test_only_what_a_person_typed_is_kept(self):
        rows = [{"origin": None, "promptSource": "sdk", "text": "headless"},
                {"origin": {"kind": "human"}, "timestamp": "1", "text": "<system-reminder>no</system-reminder>\nkeep"},
                {"origin": None, "kind": "dialog", "timestamp": "2", "text": "answer"},
                {"origin": {"kind": "human"}, "timestamp": "3", "text": "<system-reminder>only this</system-reminder>"}]
        self.assertEqual([(r["text"], r["first"]) for r in cli.Words.human(rows)], [("keep", True), ("answer", False)])

    def test_an_agents_comment_through_the_owners_login_is_not_the_owners(self):
        for body, mine in (("flash a board first", True), ("🤖 ready\n\n🤖 m · low · 12345678", False),
                           ("done https://claude.ai/code/session_01X", False)):
            self.assertEqual(cli.by_owner({"author": OWNER, "body": body}, "o"), mine, body)
        self.assertFalse(cli.by_owner({"author": AGENT, "body": "x"}, "o"))

    def test_without_the_state_repo_nothing_is_scored(self):
        with mock.patch.object(cli.state, "state_dir_or_none", lambda: None), self.assertRaises(RuntimeError):
            cli.Words("")


class Pulls(unittest.TestCase):
    def test_finished_means_nothing_left_for_an_agent(self):
        def thread(body, who):
            return {"totalCount": 1, "nodes": [{"isResolved": False, "comments": {"nodes": [{"body": body, "author": who}]}}]}

        def checks(state, *names):
            return {"nodes": [{"commit": {"statusCheckRollup": {"state": state, "contexts": {
                "nodes": [{"name": n, "conclusion": "FAILURE"} for n in names]}}}}]}
        for kw, want in (({}, True), ({"isDraft": True}, False), ({"mergeable": "CONFLICTING"}, False),
                         ({"commits": checks("PENDING")}, False), ({"commits": checks("FAILURE", "tests")}, False),
                         ({"commits": checks("FAILURE", "mixed-loops")}, True),
                         ({"reviewThreads": thread("[should] fix", AGENT)}, False),
                         ({"reviewThreads": thread("[judgment] yours", AGENT)}, True),
                         ({"reviewThreads": thread("why?", OWNER)}, True)):
            self.assertEqual(cli.finished(pull(**kw)), want, kw)

    def test_a_refused_check_run_keeps_the_rest_of_the_answer(self):
        path = ["search", "nodes", 0, "commits", "nodes", 0, "commit", "statusCheckRollup", "contexts", "nodes", 0]
        refused = {"type": "FORBIDDEN", "path": path, "message": "Resource not accessible by personal access token"}

        def answer(rc, *errors, data={"search": 1}):
            out = json.dumps({"data": data, "errors": list(errors)}).encode()
            return mock.patch.object(cli.subprocess, "run", lambda *a, **k: cli.subprocess.CompletedProcess(a, rc, out, b""))
        with answer(1, refused, refused):
            self.assertEqual(cli.graphql("q"), {"search": 1})
        for errors in ((refused, {"type": "NOT_FOUND", "path": path, "message": "gone"}),
                       ({**refused, "path": ["search"]},), ({**refused, "path": path[:-3]},), ()):
            with answer(1, *errors), self.assertRaisesRegex(RuntimeError, "refused a GraphQL read: "):
                cli.graphql("q")

    def test_a_refused_check_is_never_read_as_passed(self):
        def head(state, *nodes):
            return pull(commits={"nodes": [{"commit": {"statusCheckRollup": {"state": state, "contexts": {"nodes": list(nodes)}}}}]})
        guard = {"name": "mixed-loops", "conclusion": "FAILURE"}
        self.assertEqual(cli.checks(head("SUCCESS", None, guard))[1:], ([guard], 1))
        self.assertTrue(cli.finished(head("FAILURE", guard)))
        self.assertFalse(cli.finished(head("FAILURE", guard, None)))
        self.assertFalse(cli.finished(head("FAILURE", guard, {"name": "tests", "conclusion": "STARTUP_FAILURE"})))

    def test_releases_and_bumps_need_no_model(self):
        self.assertEqual(cli.fixed_row(pull(headRefName="release-please--x"))["label"], "release")
        self.assertEqual(cli.fixed_row(pull(author={"login": "dependabot"}))["attention"], 0)
        self.assertIsNone(cli.fixed_row(pull()))

    def test_the_claim_is_read_from_the_first_line_and_held_back(self):
        for line, want in (("Legal: links a GPL library", ("legal", "links a GPL library")),
                           ("🤖 ## **Cost:** $20 a week", ("money", "$20 a week")),
                           ("Needs you: Guard: pushes pass unasked", ("guard", "pushes pass unasked")),
                           ("What people meet — the map opens on Rome", ("meets", "the map opens on Rome")),
                           ("Nothing needed.", None), ("Rulers now snap: to the grid", None)):
            claim, rest = cli.claim_of(f"<!-- x -->\n{line}\n\n<details>folded</details>")
            self.assertEqual(claim and (claim["label"], claim["why"]), want, line)
            self.assertEqual(line in rest, want is None)
            self.assertIn("folded", rest)

    def test_pictures_resolve_to_a_repo_path_and_never_to_another_host(self):
        body = ("![a](https://github.com/o/r/blob/claude/b/x/a.png?raw=true) ![b](https://evil.test/b.png) "
                "![c](https://raw.githubusercontent.com/else/r/main/c.png)")
        self.assertEqual(cli.pictures(pull(headRefName="claude/b", headRefOid="abc"), body, ["x/a.png", "y.py"]),
                         ["o/r:abc:x/a.png", "?https://evil.test/b.png",
                          "?https://raw.githubusercontent.com/else/r/main/c.png"])


class Scoring(Store):
    ANSWER = {"attention": 20, "confidence": 90, "label": "none", "question": "", "where": "", "settled": "", "why": "w", "conditions": []}
    SOURCES = {"your comment on the PR or issue": "Please flash a *board* first.", "typed in a session": "drop the gate",
               cli.WROTE: "This may have licensing implications."}

    def judge(self, unread=(), claim=None, hedge=False, **answer):
        self.asked = []

        def ask(want, content, system):
            self.asked.append(json.dumps(content) + system)
            return ({"hedge": hedge, "because": "no event"} if system == cli.HEDGE else {**self.ANSWER, **answer}), 0.1, 1.0, "m"
        with mock.patch.object(cli, "ask", ask):
            return cli.judge("o/r#1", {"unread": list(unread), "claim": claim}, [], self.SOURCES)

    def lowered(self, first, second, down):
        asked = []

        def ask(want, content, system):
            asked.append(content[0]["text"])
            got = [first, second][len(asked) - 1]
            if isinstance(got, Exception):
                raise got
            return {**self.ANSWER, **got}, 0.1, 1.0, "m"
        with mock.patch.object(cli, "ask", ask):
            row = cli.judge("o/r#1", {"unread": [], "claim": None}, [cli.marked("UP"), {"type": "text", "text": "x"}], self.SOURCES, down)
        return row, ["DOWN" in a for a in asked]

    def test_lowering_marks_reach_only_a_second_look_at_a_pr_under_their_label(self):
        high = {"attention": 77, "label": "guard", "worry": "may have licensing implications"}
        row, seen = self.lowered(high, {"attention": 22}, {"guard": "DOWN"})
        self.assertEqual((row["attention"], row["unlowered"]["attention"], row["usd"], seen), (22, 77, 0.2, [False, True]))
        self.assertEqual(row["worry"], high["worry"])  # marks lower the score, not what was found
        for first, down in ((high, {"rule": "DOWN"}), ({"attention": 12, "label": "guard"}, {"guard": "DOWN"}), (high, {})):
            row, seen = self.lowered(first, None, down)
            self.assertEqual((row["attention"], "unlowered" in row, seen), (first["attention"], False, [False]))

    def test_a_failed_second_look_leaves_the_score_unlowered(self):
        row, _ = self.lowered({"attention": 77, "label": "guard"}, RuntimeError("busy"), {"guard": "DOWN"})
        self.assertEqual((row["attention"], "unlowered" in row), (77, False))

    def test_a_worry_is_kept_only_where_the_description_says_it(self):
        self.assertEqual(self.judge(worry="may have licensing implications")["worry"], "may have licensing implications")
        self.assertEqual(self.judge(worry="could sink the boat")["worry"], "")

    def test_the_prs_own_text_never_passes_for_the_owners_words(self):
        self.assertEqual(self.judge(settled="may have licensing implications")["settled_in"], "")

    def test_the_claim_is_judged_only_after_the_scorers_own_label(self):
        claim = {"label": "legal", "why": "GPL into MIT"}
        for label, hedge, want in (("legal", False, "right"), ("none", False, "wrong-label"), ("legal", True, "hedge")):
            row = self.judge(claim=claim, hedge=hedge, label=label)
            self.assertEqual((row["claim"]["verdict"], row["label"], row["usd"]), (want, label, 0.2))
            self.assertEqual(["GPL into MIT" in a for a in self.asked], [False, True])
        self.judge()
        self.assertEqual(len(self.asked), 1)  # nothing claimed, nothing more paid

    def test_a_score_outlives_a_failed_look_at_the_claim(self):
        def ask(want, content, system):
            if system == cli.HEDGE:
                raise RuntimeError("busy")
            return dict(self.ANSWER), 0.1, 1.0, "m"
        with mock.patch.object(cli, "ask", ask):
            row = cli.judge("o/r#1", {"unread": [], "claim": {"label": "risk", "why": "x"}}, [], self.SOURCES)
        self.assertEqual((row["attention"], row["claim"]["verdict"]), (20, "unchecked"))

    def test_an_answer_out_of_range_is_no_score(self):
        for bad in ({"attention": 400}, {"label": "vibes"}):
            with self.assertRaises(RuntimeError):
                self.judge(**bad)

    def test_an_unread_source_caps_confidence_and_keeps_what_was_said(self):
        row = self.judge(unread=["the diff"])
        self.assertEqual((row["confidence"], row["said_confidence"]), (50, 90))
        self.assertEqual(self.judge()["confidence"], 90)

    def test_a_quote_nobody_handed_over_caps_confidence(self):
        self.assertEqual(self.judge(settled="invented words")["confidence"], 50)
        row = self.judge(settled="Drop the gate")
        self.assertEqual((row["confidence"], row["settled_in"]), (90, "typed in a session"))

    def test_a_condition_counts_only_in_the_owners_own_comment(self):
        got = self.judge(conditions=[{"quote": "flash a board first", "met": "no"}, {"quote": "drop the gate", "met": "no"}])
        self.assertEqual([c["quote"] for c in got["conditions"]], ["flash a board first"])

    def fake_claude(self, reply):
        d = Path(self.dir) / "bin"
        d.mkdir()
        (d / "claude").write_text(f"#!{sys.executable}\nimport json,sys\nopen({str(d / 'argv')!r},'w').write(json.dumps(sys.argv))\n"
                                  f"print(json.dumps({{'type':'result','result':{reply!r},'total_cost_usd':0.02}}))\n")
        (d / "claude").chmod(0o755)
        p = mock.patch.dict(os.environ, {"PATH": f"{d}:{os.environ['PATH']}"})
        p.start()
        self.addCleanup(p.stop)
        return d / "argv"

    def test_the_scorer_gets_no_tools_and_no_settings(self):
        argv = self.fake_claude(json.dumps(self.ANSWER))
        got, usd, _, _ = cli.ask("o/r#1", [], "s")
        self.assertEqual((got["attention"], usd), (20, 0.02))
        sent = json.loads(argv.read_text())
        for flag in ("--tools", "--setting-sources"):
            self.assertEqual(sent[sent.index(flag) + 1], "")
        self.assertIn("--strict-mcp-config", sent)

    def test_an_answer_that_is_not_json_is_no_score(self):
        self.fake_claude("I cannot say")
        with self.assertRaises(RuntimeError):
            cli.ask("o/r#1", [], "s")

    def test_a_pr_with_no_score_is_named_and_the_budget_stops_the_run(self):
        def one(want, *_):
            if want == "o/r#1":
                raise RuntimeError("no answer")
            return {"ref": want, "attention": 1, "confidence": 1, "usd": 5.0, "seconds": 1}
        with mock.patch.object(cli, "score_one", one), mock.patch.object(cli.memfloor, "refusal", lambda: None), \
                mock.patch.object(cli, "Words", lambda since: None), mock.patch.object(cli, "record_outcome"), \
                mock.patch.object(cli, "todo", lambda *a: ([pull(n) for n in (1, 2, 3)], [])), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            code = cli.main(["run"])
        # Every line of an exit 10 is read by the job runner as one thing that needs a hand.
        self.assertEqual((code, [s.split(":")[0] for s in out.getvalue().splitlines()]), (10, ["o/r#1", "1 PRs wait for the next pass"]))

    def test_the_accounts_usage_limit_ends_the_pass_on_one_line(self):
        d = Path(self.dir) / "bin"
        d.mkdir()
        said = {"type": "result", "is_error": True, "api_error": "usage_limit_reached", "result": "You've hit your weekly limit",
                "total_cost_usd": 0}
        (d / "claude").write_text(f"#!{sys.executable}\nprint({json.dumps(said)!r})\n")
        (d / "claude").chmod(0o755)
        scored = []

        def one(want, *_):
            scored.append(want)
            cli.ask(want, [], "s")
        with mock.patch.dict(os.environ, {"PATH": f"{d}:{os.environ['PATH']}"}), \
                mock.patch.object(cli, "score_one", one), mock.patch.object(cli.memfloor, "refusal", lambda: None), \
                mock.patch.object(cli, "Words", lambda since: None), mock.patch.object(cli, "record_outcome"), \
                mock.patch.object(cli, "todo", lambda *a: ([pull(n) for n in (1, 2, 3)], [])), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            code = cli.main(["run"])
        self.assertEqual((code, scored), (10, ["o/r#1"]))  # at_once is 1: no second call is made
        self.assertEqual(out.getvalue(), "3 PRs not scored, the account's usage limit is reached "
                                         "(You've hit your weekly limit); a later pass takes them\n")

    def todo(self, merged=(), waiting=(), heard=()):
        words = mock.Mock(sessions=lambda pr: {"s"}, of_session=lambda s: (s, list(heard)))
        with mock.patch.object(cli, "search", lambda q: list(merged if "is:merged" in q else waiting)):
            return cli.todo(pa.load(), words, LIM, "o")

    def test_a_head_is_scored_once_and_then_only_its_end_is_recorded(self):
        new, _ = self.todo(waiting=[pull()])
        self.assertEqual([p["number"] for p in new], [1])
        self.score("o/r#1", 10, typed=True)
        self.assertEqual(self.todo(waiting=[pull()]), ([], []))
        new, ends = self.todo(merged=[pull(state="MERGED")])
        self.assertEqual((new, [p["number"] for p in ends]), ([], [1]))
        new, _ = self.todo(merged=[pull(state="MERGED", headRefOid="h2")])
        self.assertEqual(len(new), 1)

    def test_a_pr_closed_on_a_later_head_stops_reading_as_open(self):
        self.score("o/r#1", 10, typed=True)
        gone = {"repository": {"pullRequest": pull(state="CLOSED", headRefOid="h9")}}
        with mock.patch.object(cli, "graphql", lambda *a, **k: gone):
            _, ends = self.todo()
        cli.record_outcome(ends[0])
        self.assertEqual(pa.state_of(pa.load()["o/r#1"]), "closed")

    def test_a_moved_head_with_the_same_change_keeps_its_score_and_mark(self):
        self.score("o/r#1", 33, change="c", typed=True, usd=0.1)
        pa.mark("o/r#1", "right")
        facts = {"ref": "o/r#1", "head": "h2", "title": "t", "lines": [], "change": "c", "claim": None}
        with mock.patch.object(cli, "gather", lambda *a: (dict(facts), pull(headRefOid="h2"), ["x"], {})), \
                mock.patch.object(cli, "judge", side_effect=AssertionError("paid twice")), \
                mock.patch.object(pa.when, "stamp", lambda t=None: "2099-01-01T00:00:00Z"):
            cli.score_one("o/r#1", None, pa.load())
        pr = pa.load()["o/r#1"]
        self.assertEqual((pr["head"], pr["attention"], pr["mark"]["mark"], "usd" in pr), ("h2", 33, "right", False))

    def test_a_rewritten_first_line_buys_a_new_score(self):
        self.score("o/r#1", 10, typed=True, claim={"label": "legal", "why": "may matter", "verdict": "hedge"})
        self.assertEqual(self.todo(waiting=[pull(body="Legal: may matter")]), ([], []))
        self.assertEqual(len(self.todo(waiting=[pull(body="Legal: GPL into MIT")])[0]), 1)

    def test_words_that_arrive_late_buy_one_more_score(self):
        self.score("o/r#1", 10, typed=False)
        self.assertEqual(self.todo(waiting=[pull()]), ([], []))
        self.assertEqual(len(self.todo(waiting=[pull()], heard=["x"])[0]), 1)
        self.score("o/r#1", 10, typed=False, again=True)
        self.assertEqual(self.todo(waiting=[pull()], heard=["x"]), ([], []))


class Served(Store):
    def setUp(self):
        super().setUp()
        self.score("o/r#1", 80, merged=True)
        self.at = pa.load()["o/r#1"]["scored_at"]
        srv = bp.make_server(0, store=bp.Store(builder=dict, mtime=lambda: 0))
        self.port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

    def post(self, body, origin=None, kind="application/json"):
        c = http.client.HTTPConnection("localhost", self.port, timeout=5)
        c.request("POST", "/attention/mark", json.dumps(body),
                  {"Content-Type": kind, "Origin": origin or f"http://localhost:{self.port}"})
        r = c.getresponse()
        self.said = r.read().decode()
        return r.status

    def test_one_click_is_stored(self):
        self.assertEqual(self.post({"ref": "o/r#1", "scored_at": self.at, "mark": "right"}), 200)
        self.assertEqual(pa.load()["o/r#1"]["mark"]["mark"], "right")

    def test_a_lowering_click_answers_how_many_more_it_takes(self):
        self.post({"ref": "o/r#1", "scored_at": self.at, "mark": "not-needed"})
        self.assertIn("2 more", self.said)

    def test_another_site_cannot_mark(self):
        good = {"ref": "o/r#1", "scored_at": self.at, "mark": "right"}
        self.assertEqual(self.post(good, origin="http://evil.test"), 403)
        self.assertEqual(self.post(good, kind="text/plain"), 403)
        self.assertEqual(self.post({**good, "scored_at": "old"}), 409)
        self.assertIsNone(pa.load()["o/r#1"]["mark"])


if __name__ == "__main__":
    unittest.main()
