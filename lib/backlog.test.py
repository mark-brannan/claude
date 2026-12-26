#!/usr/bin/env python3
# Tests for backlog.py. Run: python3 lib/backlog.test.py
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backlog  # noqa: E402

ROWS = [
    ["a1", "human-click", "open", "", "2026-12-10T05:53:22Z", "mark-brannan/workshop",
     "**K2 back panel: chute screws**: two heads? ([dims](https://example.com/d#chute)) est: 2 min. id: a1"],
    ["a2", "human-ruling", "blocked", "", "2026-10-22T11:57:25Z", "symphony", "**D1 Address**: decide. id: a2"],
    ["a3", "human-ruling", "ready", "", "2026-11-01T00:00:00Z", "mark-brannan/symphony", "**D2 Phone**: decide."],
    ["a4", "agent", "ready", "", "2026-11-01T00:00:00Z", "mark-brannan/workshop", "**Not yours**"],
    ["a5", "human-click", "ready", "", "2026-11-01T00:00:00Z", "-", "plain brief with no bold title"],
]


NOW = __import__("datetime").datetime(2026, 12, 21, tzinfo=__import__("datetime").timezone.utc)


def frag(rows, known=None, **kw):
    cards = backlog.parse(rows)
    backlog.grade(cards, known or {})
    return backlog.fragment(backlog.Board(cards, **kw), now=NOW)


class Backlog(unittest.TestCase):
    def test_every_owner_is_kept_and_an_unknown_one_dropped(self):
        rows = ROWS + [["a6", "someone", "open", "", "2026-11-01T00:00:00Z", "-", "**x**"]]
        self.assertEqual([c["id"] for c in backlog.parse(rows)], ["a1", "a2", "a3", "a4", "a5"])

    def test_each_section_shows_its_label_beside_the_owner_in_code(self):
        out = frag(ROWS)
        for want in ("Agora queue (<code>human-ruling</code>)", "Click work (<code>human-click</code>)",
                     "Agent&#x27;s work (<code>agent</code>)"):
            self.assertIn(want, out)

    def test_the_agents_lane_starts_folded(self):
        out = frag(ROWS)
        agent = out[out.index("<code>agent</code>"):]
        self.assertIn("<details><summary>workshop", agent)

    def test_title_link_and_estimate_come_from_the_brief(self):
        c = backlog.parse(ROWS)[0]
        self.assertEqual((c["title"], c["link"], c["est"]),
                         ("K2 back panel: chute screws", "https://example.com/d#chute", "2 min"))

    def test_a_title_is_never_a_link_and_each_link_says_what_it_points_at(self):
        rows = [["1797000000aa", "human-ruling", "ready", "", "2026-12-10T00:00:00Z", "o/claude",
                 "**Keep the cap?** — keep it ([the PR](https://github.com/o/claude/pull/619), "
                 "[findings](https://github.com/o/s/blob/main/state/x/2026-findings.md)) "
                 "default: keep undo: revert risk: none Checkpoint: https://github.com/o/s/blob/HEAD/state/global/log/auto/a.md"]]
        c = backlog.parse(rows)[0]
        self.assertEqual([(k["kind"], k["name"]) for k in c["links"]],
                         [("pull request", "claude#619: the PR"), ("document", "findings (2026-findings.md)"),
                          ("where the session left off", "checkpoint")])
        out = frag(rows)
        self.assertIn("<span class=t>Keep the cap?</span>", out)
        self.assertIn('<i>pull request</i><a href="https://github.com/o/claude/pull/619">', out)

    def test_a_card_shows_its_question_and_what_happens_unanswered(self):
        rows = [["1797000000aa", "human-ruling", "ready", "", "2026-12-10T00:00:00Z", "-",
                 "**Price** — is it $4.99 on both stores? ([plan](https://example.com/p)) default: yes, $4.99 "
                 "undo: console edit until: 2026-12-01 risk: revenue mix est: 3 min id: 1797000000aa"]]
        c = backlog.parse(rows)[0]
        self.assertEqual((c["ask"], c["default"], c["undo"], c["due"], c["est"]),
                         ("is it $4.99 on both stores?", "yes, $4.99", "console edit", "2026-12-01", "3 min"))
        out = frag(rows)
        self.assertIn("<dt>If unanswered</dt><dd>yes, $4.99</dd>", out)
        self.assertIn("was due 2026-12-01", out)

    def test_a_card_whose_until_has_not_come_waits_and_a_blocked_one_is_parked(self):
        rows = [["1797000000aa", "human-ruling", "ready", "", "2026-12-10T00:00:00Z", "-", "**Soon** — a? until: 2026-12-01"],
                ["1797000000ab", "human-ruling", "ready", "", "2026-12-10T00:00:00Z", "-", "**Later** — b? until: 2999-01-01"],
                ["1797000000ac", "human-ruling", "blocked", "", "2026-12-10T00:00:00Z", "-", "**Held** — c?"]]
        out = frag(rows)
        now_, wait, park = out.index("Decide now"), out.index("Waiting"), out.index("Parked")
        self.assertTrue(now_ < out.index("Soon") < wait < out.index("Later") < park < out.index("Held"))

    def test_click_work_is_quickest_first_and_totals_its_estimates(self):
        rows = [["1797000000aa", "human-click", "ready", "", "2026-12-10T00:00:00Z", "-", "**Long** — x why you: hands est: 30 min"],
                ["1797000000ab", "human-click", "ready", "", "2026-12-10T00:00:00Z", "-", "**Short** — y est: 2 min"],
                ["1797000000ac", "human-click", "ready", "", "2026-12-10T00:00:00Z", "-", "**Unknown** — z"]]
        out = frag(rows)
        self.assertTrue(out.index("Short") < out.index("Long") < out.index("Unknown"))
        self.assertIn("32 min estimated over 2 of them", out)
        self.assertIn("<dt>Why you</dt><dd>hands</dd>", out)

    def test_a_session_pickup_is_marked_and_a_cards_own_estimate_prices_it(self):
        rows = [["1797000000aa", "agent", "open", "", "2026-12-10T00:00:00Z", "o/r", "**fix-x session 8499788a**: Checkpoint: https://e.com/log/a.md"],
                ["1797000000ab", "agent", "ready", "", "2026-12-10T00:00:00Z", "o/r", "**Do the thing**: Estimate $8.00. Model: sonnet, effort medium."]]
        out = frag(rows)
        self.assertIn("session pickup", out)
        self.assertIn("2 cards · $8.00", out)

    def test_a_card_with_no_home_is_global(self):
        self.assertIn("<span class=chip>global</span>", frag(ROWS))

    def test_one_repo_written_two_ways_is_one_group(self):
        self.assertEqual({backlog._group(c) for c in backlog.parse(ROWS) if c["id"] in ("a2", "a3")}, {"symphony"})

    def test_repo_filter_keeps_a_repo_written_either_way(self):
        fake = type(sys)("state")
        fake.item_rows = lambda: (ROWS, None)
        fake.ruling_readiness = lambda brief: "ready"
        fake.state_dir_or_none = lambda: None
        fake.items_dir = lambda: "/nowhere"
        real = sys.modules.get("state")
        sys.modules["state"] = fake
        rate = mock.patch.object(backlog, "session_rate", lambda: None)
        rate.start()
        self.addCleanup(rate.stop)
        try:
            for want in ("symphony", "mark-brannan/symphony", "Mark-Brannan/Symphony"):
                got = backlog.load(want)
                self.assertEqual(sorted(c["id"] for c in got.cards), ["a2", "a3"], want)
            got = backlog.load("workshop")
            self.assertEqual(sorted(c["id"] for c in got.cards), ["a1", "a4"])
        finally:
            if real is None:
                sys.modules.pop("state")
            else:
                sys.modules["state"] = real

    def test_a_brief_cannot_inject_markup(self):
        rows = [["x", "human-click", "open", "", "2026-12-01T00:00:00Z", "-", "**<script>x</script>**"]]
        self.assertNotIn("<script>", frag(rows))

    def agent(self, i, title="**T**", updated="2026-12-10T00:00:00Z"):
        return [i, "agent", "ready", "", updated, "o/r", title]

    def board(self, rows, known, rate=(5.0, 10.0)):
        cards = backlog.parse(rows)
        backlog.grade(cards, known)
        return backlog.Board(cards, rate=rate)

    def known(self, grade, sessions=None, what="w"):
        return {"grade": grade, "sessions": sessions, "what": what, "at": "2026-12-20T00:00:00Z", "carried": False}

    def test_a_grades_row_prices_its_sessions_at_both_rates(self):
        b = self.board([self.agent("a1"), self.agent("a2", "**U**: Estimate $3"), self.agent("a3"), self.agent("a4")],
                       {"a1": self.known("green", 2), "a2": self.known("green"), "a3": self.known("green")})
        rows = {r[0]: r[2:] for r in backlog.summary(b)}
        self.assertEqual(rows["green"], (3, 2, "$13–$23", 1, 0))
        self.assertEqual(rows[""], (1, 0, "–", 1, 0))

    def test_work_an_agent_will_not_do_has_no_price(self):
        b = self.board([self.agent("a1", "**T**: Estimate $9"), self.agent("a2", "**T**: Estimate $9")],
                       {"a1": self.known("red"), "a2": self.known("dead")})
        rows = {r[0]: r[4:6] for r in backlog.summary(b)}
        self.assertEqual((rows["red"], rows["dead"]), (("–", 0), ("–", 0)))

    def test_a_card_touched_after_its_grade_is_counted_and_marked(self):
        b = self.board([self.agent("a1", updated="2026-12-21T00:00:00Z"), self.agent("a2")],
                       {"a1": self.known("green", 1), "a2": self.known("green", 1)})
        self.assertEqual(backlog.summary(b)[0][6], 1)
        self.assertIn("changed since graded", backlog.fragment(b, now=NOW))

    def test_an_unmeasured_rate_leaves_the_card_unpriced(self):
        b = self.board([self.agent("a1")], {"a1": self.known("green", 1)}, rate=None)
        self.assertEqual(backlog.summary(b)[0][4:6], ("–", 1))
        self.assertIn("No price per session", backlog.text(b))

    def test_every_grade_a_row_links_to_is_on_the_page(self):
        b = self.board([self.agent("a1"), self.agent("a2")], {"a1": self.known("dead")})
        out = backlog.fragment(b, now=NOW)
        for g in ("dead", "ungraded"):
            self.assertIn(f'href="#backlog-{g}"', out)
            self.assertIn(f'id="backlog-{g}"', out)

    def test_a_parent_with_open_children_keeps_no_price_of_its_own(self):
        with tempfile.TemporaryDirectory() as d:
            for i, text in (("a1", "# **Batch** of two\n## Log\n2026-12-01T00:00:00Z s estimate=50usd\n"),
                            ("a2", "# T\n## Log\n2026-12-01T00:00:00Z s parent=a1 estimate=4usd\n")):
                with open(os.path.join(d, i + ".md"), "w") as f:
                    f.write(text)
            cards = backlog.parse([self.agent("a1"), self.agent("a2")])
            fake = type(sys)("state")
            fake.items_dir = lambda: d
            with mock.patch.dict(sys.modules, {"state": fake}):
                backlog._read_items(cards)
        self.assertEqual([c["usd"] for c in cards], [None, 4.0])
        self.assertEqual(cards[1]["parent_title"], "Batch of two")

    def test_the_survey_text_cannot_inject_markup(self):
        b = self.board([self.agent("a1")], {"a1": self.known("green", 1, "<script>x</script>")})
        self.assertNotIn("<script>", backlog.fragment(b, now=NOW))


if __name__ == "__main__":
    unittest.main()
