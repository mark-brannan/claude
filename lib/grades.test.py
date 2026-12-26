#!/usr/bin/env python3
# Tests for grades.py. Run: python3 lib/grades.test.py
import datetime as dt
import json
import os
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import grades  # noqa: E402

A, B = "1797338044381718c7", "1797302189bcc20bd9"
DAY = dt.datetime(2026, 12, 24, 18, 40, tzinfo=dt.timezone.utc)


class Grades(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.src, self.dest = os.path.join(t.name, "survey"), os.path.join(t.name, "backlog")
        os.mkdir(self.src)

    def survey(self, *units, at=DAY):
        with open(os.path.join(self.src, "cards.jsonl"), "w") as f:
            f.writelines((u if isinstance(u, str) else json.dumps(u)) + "\n" for u in units)
        return grades.save(self.src, at, self.dest)

    def test_a_units_size_is_split_over_its_cards(self):
        self.survey({"grade": "green", "items": [A, B], "sessions": 3, "what": "land it"})
        got = grades.load(self.dest)
        self.assertEqual((got[A]["sessions"], got[B]["sessions"], got[A]["at"]), (1.5, 1.5, "2026-12-24T18:40:00Z"))

    def test_an_issue_named_with_a_card_leaves_the_size_on_the_card(self):
        self.survey({"grade": "green", "items": ["o/r#4", A], "sessions": 2}, {"grade": "green", "items": ["o/r#5"], "sessions": 1})
        got = grades.load(self.dest)
        self.assertEqual((got[A]["sessions"], got["o/r#4"]["sessions"], got["o/r#4"]["carried"]), (2, None, True))
        self.assertEqual((got["o/r#5"]["sessions"], got["o/r#5"]["carried"]), (1, False))

    def test_the_latest_survey_wins_and_an_older_one_fills_what_it_left_out(self):
        self.survey({"grade": "green", "items": [A]}, {"grade": "red", "items": [B]})
        self.survey({"grade": "dead", "items": [A]}, at=DAY + dt.timedelta(days=1))
        got = grades.load(self.dest)
        self.assertEqual((got[A]["grade"], got[B]["grade"]), ("dead", "red"))

    def test_a_bad_line_is_named_and_nothing_is_saved(self):
        for bad in ("{", {"grade": "blue", "items": [A]}, {"grade": "red", "items": []}, {"grade": "red", "items": ["x"]},
                    {"grade": "green", "items": [A], "sessions": "two"}, {"grade": "green", "items": [A], "sessions": -1}):
            path, _, problems = self.survey({"grade": "red", "items": [B]}, bad)
            self.assertIsNone(path)
            self.assertTrue(problems[0].startswith("cards.jsonl:2:"), problems)
        self.assertFalse(os.path.exists(self.dest))

    def test_an_empty_folder_or_a_survey_saved_twice_is_a_problem(self):
        self.assertTrue(grades.save(self.src, DAY, self.dest)[2])
        self.assertFalse(self.survey({"grade": "red", "items": [A]})[2])
        self.assertIn("already saved", self.survey({"grade": "red", "items": [A]})[2][0])

    def test_no_store_grades_nothing(self):
        self.assertEqual(grades.load(self.dest), {})


if __name__ == "__main__":
    unittest.main()
