#!/usr/bin/env python3
# Tests for lib/pace.py. Run: python3 lib/pace.test.py
import calendar
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pace  # noqa: E402


def at(text):
    return calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M"))


class Week(unittest.TestCase):
    def test_the_week_runs_from_the_last_reset_to_the_next(self):
        for now, start in (("2026-12-26T18:00", "2026-12-22T14:00"),  # a Saturday
                           ("2026-12-29T13:59", "2026-12-22T14:00"),  # a minute before the reset
                           ("2026-12-29T14:00", "2026-12-29T14:00"),  # the reset itself
                           ("2026-12-28T00:00", "2026-12-22T14:00")):  # a Monday at midnight
            self.assertEqual(pace.week("Tuesday 14:00 UTC", at(now)), (at(start), at(start) + pace.WEEK), now)

    def test_any_weekday_and_time(self):
        self.assertEqual(pace.week("sunday 0:30 UTC", at("2026-12-26T18:00"))[0], at("2026-12-20T00:30"))

    def test_what_is_not_a_reset_is_refused(self):
        for bad in ("Tuesday 14:00", "Someday 14:00 UTC", "Tuesday 25:00 UTC", None, ""):
            with self.assertRaises(ValueError):
                pace.week(bad, 0)


class Spare(unittest.TestCase):
    def test_pace_is_the_even_share_less_what_is_spent(self):
        start = at("2026-12-22T14:00")
        self.assertAlmostEqual(pace.spare(700, start, start + pace.WEEK, start + 2 * pace.DAY, 50), 150)

    def test_on_pace_or_over_is_zero_or_less(self):
        start = at("2026-12-22T14:00")
        self.assertLessEqual(pace.spare(700, start, start + pace.WEEK, start + pace.DAY, 100), 0)

    def test_a_drain_is_everything_left_and_never_more(self):
        start = at("2026-12-22T14:00")
        for later in (pace.WEEK, pace.WEEK + pace.DAY):
            self.assertAlmostEqual(pace.spare(700, start, start + pace.WEEK, start + later, 680), 20)


class Band(unittest.TestCase):
    def test_a_drain_runs_to_its_hard_stop(self):
        self.assertEqual([pace.band(d, 10.0, 0) for d in (0, 9.99, 10, 11)], ["run", "run", "hard", "hard"])

    def test_window_start_takes_a_reset_inside_the_week(self):
        end = at("2026-12-29T14:00")
        self.assertEqual(pace.window_start(end, [end - pace.DAY], end - 60), (end - pace.DAY, True))
        self.assertEqual(pace.window_start(end, [end - 8 * pace.DAY], end - 60), (end - pace.WEEK, False))


if __name__ == "__main__":
    unittest.main()
