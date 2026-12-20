#!/usr/bin/env python3
"""Tests for lib/ghquota.py. Run: python3 lib/ghquota.test.py"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import ghquota  # noqa: E402
import when  # noqa: E402

T0 = int(when.epoch("2026-12-19T10:00:00Z"))


def at(minute):
    return "2026-12-19T10:%02d:00Z" % minute


def read(minute, used, reset=T0 + 3600, limit=6550):
    return {"at": at(minute), "who": "app", "resource": "graphql", "used": used, "limit": limit, "reset": reset}


def call(minute, caller, what="api graphql", who="app"):
    return {"at": at(minute), "who": who, "caller": caller, "call": what}


class Quota(unittest.TestCase):
    def test_a_reset_between_readings_counts_only_the_new_window(self):
        self.assertEqual([p for _, _, p in ghquota.spends([read(0, 100), read(5, 400), read(10, 30, T0 + 7200)])], [300, 30])

    def test_points_go_to_the_tools_calling_then(self):
        got = ghquota.attribute([read(0, 0), read(5, 900), read(10, 950), read(15, 950)],
                                [call(2, "prt"), call(3, "prt"), call(3, "asks"), call(4, "x", "api rest"), call(4, "y", who="user")])
        self.assertEqual([(g["caller"], g["calls"], round(g["points"])) for g in got],
                         [("prt", 2, 600), ("asks", 1, 300), (ghquota.UNSEEN, 0, 50)])

    def test_a_fast_burn_warns_before_the_budget_is_gone(self):
        o = ghquota.outlook([read(0, 0), read(5, 900), read(10, 1800)], T0 + 600)
        self.assertEqual((o["status"], round((o["out_at"] - T0) / 60)), ("WARN", 36))

    def test_a_slow_burn_a_small_burst_and_an_old_reading_are_quiet(self):
        self.assertEqual(ghquota.outlook([read(0, 1400), read(10, 1500)], T0 + 600)["status"], "OK")
        self.assertEqual(ghquota.outlook([read(0, 0), read(5, 700)], T0 + 300)["status"], "OK")
        self.assertIsNone(ghquota.outlook([read(0, 6500)], T0 + 1800))

    def test_a_logged_out_reading_is_never_counted(self):
        self.assertFalse(ghquota.signed_in({"core": {"limit": 60}, "graphql": {"limit": 0}}))
        self.assertTrue(ghquota.signed_in({"core": {"limit": 5000}, "graphql": {"limit": 5000}}))
        rows = [read(0, 100, limit=5000), {**read(5, 0, limit=60), "resource": "graphql"}, read(10, 300, limit=5000)]
        self.assertEqual([p for _, _, p in ghquota.spends(ghquota.pools(rows)[("app", "graphql")])], [200])

    def test_gone_is_fail(self):
        self.assertEqual(ghquota.outlook([read(50, 6550)], T0 + 3000)["status"], "FAIL")

    def test_the_warning_names_the_budget_the_time_and_the_caller(self):
        with tempfile.TemporaryDirectory() as home:
            old, os.environ["HOME"] = os.environ.get("HOME"), home
            try:
                for kind, rows in (("meter", [read(0, 0), read(5, 900), read(10, 1800)]), ("calls", [call(3, "prt"), call(8, "prt")])):
                    d = Path(ghquota.root()) / kind
                    d.mkdir(parents=True)
                    (d / "2026-12-19.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows) + "not json\n")
                self.assertEqual(ghquota.warning(T0 + 600), "GitHub API: app graphql 1,800 of 6,550 (27%), WARN; "
                                 "at this rate empty by 10:36Z, resets 11:00Z; most from prt")
            finally:
                os.environ["HOME"] = old


if __name__ == "__main__":
    unittest.main()
