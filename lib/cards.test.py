#!/usr/bin/env python3
# Tests for cards.py. Run: python3 lib/cards.test.py
import os
import sys
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cards  # noqa: E402

ROWS = [
    ["a1", "human-click", "open", "", "2026-12-10T05:53:22Z", "mark-brannan/workshop",
     "**K2 back panel: chute screws**: two heads? ([dims](https://example.com/d#chute)) est: 2 min. id: a1"],
    ["a2", "human-ruling", "blocked", "", "2026-10-22T11:57:25Z", "symphony", "**D1 Address**: decide. id: a2"],
    ["a3", "human-ruling", "ready", "", "2026-11-01T00:00:00Z", "mark-brannan/symphony", "**D2 Phone**: decide."],
    ["a4", "agent", "ready", "", "2026-11-01T00:00:00Z", "mark-brannan/workshop", "**Not yours**"],
    ["a5", "human-click", "ready", "", "2026-11-01T00:00:00Z", "-", "plain brief with no bold title"],
]


class Cards(unittest.TestCase):
    def test_every_owner_is_kept_and_an_unknown_one_dropped(self):
        rows = ROWS + [["a6", "someone", "open", "", "2026-11-01T00:00:00Z", "-", "**x**"]]
        self.assertEqual([c["id"] for c in cards.parse(rows)], ["a1", "a2", "a3", "a4", "a5"])

    def test_each_section_shows_its_label_beside_the_owner_in_code(self):
        frag = cards.fragment(cards.parse(ROWS))
        for want in ("Agora queue (<code>human-ruling</code>)", "Click work (<code>human-click</code>)",
                     "Agent&#x27;s work (<code>agent</code>)"):
            self.assertIn(want, frag)

    def test_the_agents_lane_starts_folded(self):
        frag = cards.fragment(cards.parse(ROWS))
        agent = frag[frag.index("<code>agent</code>"):]
        self.assertIn("<details><summary>workshop", agent)

    def test_title_link_and_estimate_come_from_the_brief(self):
        c = cards.parse(ROWS)[0]
        self.assertEqual((c["title"], c["link"], c["est"]),
                         ("K2 back panel: chute screws", "https://example.com/d#chute", "2 min"))

    def test_a_card_with_no_home_is_global(self):
        self.assertIn("<summary>global", cards.fragment(cards.parse(ROWS)))

    def test_one_repo_written_two_ways_is_one_group(self):
        frag = cards.fragment(cards.parse(ROWS))
        self.assertEqual(frag.count("<summary>symphony"), 1)

    def test_repo_filter_keeps_a_repo_written_either_way(self):
        fake = type(sys)("state")
        fake.item_rows = lambda: (ROWS, None)
        real = sys.modules.get("state")
        sys.modules["state"] = fake
        try:
            for want in ("symphony", "mark-brannan/symphony", "Mark-Brannan/Symphony"):
                got, _ = cards.load(want)
                self.assertEqual(sorted(c["id"] for c in got), ["a2", "a3"], want)
            got, _ = cards.load("workshop")
            self.assertEqual(sorted(c["id"] for c in got), ["a1", "a4"])
        finally:
            if real is None:
                sys.modules.pop("state")
            else:
                sys.modules["state"] = real

    def test_a_brief_cannot_inject_markup(self):
        rows = [["x", "human-click", "open", "", "2026-12-01T00:00:00Z", "-", "**<script>x</script>**"]]
        self.assertNotIn("<script>", cards.fragment(cards.parse(rows)))


if __name__ == "__main__":
    unittest.main()
