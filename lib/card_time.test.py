#!/usr/bin/env python3
# Tests for lib/card_time.py. Run: python3 lib/card_time.test.py
import json
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import card_time as ct  # noqa: E402


class ParseTest(unittest.TestCase):
    def test_est_reads_minutes_and_hours_and_drops_unitless(self):
        self.assertEqual(ct.parse_est("why you: x est: 2 min"), 2.0)
        self.assertEqual(ct.parse_est("est: 1.5 h"), 90.0)
        self.assertEqual(ct.parse_est("est: ~15 minutes"), 15.0)
        self.assertIsNone(ct.parse_est("est: 18"))
        self.assertIsNone(ct.parse_est("no estimate"))

    def test_took_reads_the_users_word(self):
        self.assertEqual(ct.parse_took("status=done took=12min evidence=x"), 12.0)
        self.assertEqual(ct.parse_took("status=done took=2h"), 120.0)
        self.assertIsNone(ct.parse_took("status=done"))


class FirstMentionTest(unittest.TestCase):
    def test_earliest_line_naming_id_or_title_before_done(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.jsonl")
            rows = [{"timestamp": "2026-12-01T10:00:00Z", "x": "nothing"},
                    {"timestamp": "2026-12-01T10:05:00Z", "x": "Swap the main ruleset to gate"},
                    {"timestamp": "2026-12-01T10:07:00Z", "x": "1791000000abcdef01"},
                    {"timestamp": "2026-12-01T12:00:00Z", "x": "1791000000abcdef01 again, after done"}]
            with open(p, "w") as f:
                f.write("\n".join(json.dumps(r) for r in rows) + "\nnot json 1791000000abcdef01\n")
            got = ct.first_mention([p], "1791000000abcdef01", "Swap the main ruleset to gate", before="2026-12-01T11:00:00Z")
            self.assertEqual(got, "2026-12-01T10:05:00Z")
            self.assertEqual(ct.first_mention([p], "1791000000abcdef01", "Swap", before="2026-12-01T11:00:00Z"),
                             "2026-12-01T10:07:00Z")  # a short title is not trusted
            self.assertIsNone(ct.first_mention([p, os.path.join(d, "gone.jsonl")], "nope", "", None))


class MeasureTest(unittest.TestCase):
    CARD = {"est_min": 5.0, "took_min": None, "first_ts": "2026-12-01T10:00:00Z", "done_ts": "2026-12-01T10:30:00Z"}

    def test_took_wins(self):
        self.assertEqual(ct.measure({**self.CARD, "took_min": 7.0}, {}), (7.0, "you said"))

    def test_present_seconds_inside_the_window_only(self):
        lo = ct.epoch_min(self.CARD["first_ts"])
        present = {lo - 5: 60, lo: 60, lo + 1: 30, lo + 10: 60, lo + 90: 60}
        self.assertEqual(ct.measure(self.CARD, present), (2.5, "session, present"))

    def test_no_input_falls_back_to_the_window_and_no_start_is_untimed(self):
        self.assertEqual(ct.measure(self.CARD, {}), (30.0, "session window, no input data"))
        mins, how = ct.measure({**self.CARD, "first_ts": None}, {})
        self.assertIsNone(mins)
        self.assertIn("not timed", how)


class BiasTest(unittest.TestCase):
    def test_geometric_mean_cancels_over_and_under(self):
        self.assertAlmostEqual(ct.bias([2.0, 0.5]), 1.0)
        self.assertAlmostEqual(ct.bias([4.0, 1.0]), 2.0)
        self.assertIsNone(ct.bias([]))
        self.assertIsNone(ct.bias([0, None]))

    def test_words(self):
        self.assertEqual(ct.bias_words(2.3), "estimates run 2.3× low")
        self.assertEqual(ct.bias_words(0.5), "estimates run 2.0× high")
        self.assertEqual(ct.bias_words(1.05), "estimates on target")
        self.assertEqual(ct.bias_words(None), "no timed cards yet")


if __name__ == "__main__":
    unittest.main()
