#!/usr/bin/env python3
# Tests for lib/agent_est.py. Run: python3 lib/agent_est.test.py
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent_est as ae  # noqa: E402


def card(brief="", *log, title="A card"):
    return f"# {title}\n\n## Brief\n{brief}\n\n## Log\n" + "\n".join(log) + "\n"


class ParseTest(unittest.TestCase):
    def test_allocation_beats_estimate_beats_brief_and_latest_wins(self):
        c = ae.parse_item(card("Estimate ~$9.",
                               "2026-12-01T09:00:00Z abcd1234 estimate=6usd",
                               "2026-12-01T09:01:00Z abcd1234 allocation=10usd allocation_scaled=7usd",
                               "2026-12-01T09:02:00Z abcd1234 allocation=12usd",
                               "2026-12-01T10:00:00Z abcd1234 status=done"))
        self.assertEqual((c["kind"], c["est_usd"], c["scaled_usd"], c["done_ts"]), ("batch", 12.0, 7.0, "2026-12-01T10:00:00Z"))
        c = ae.parse_item(card("Estimate ~$9.", "2026-12-01T09:00:00Z abcd1234 estimate=6usd scaled=4usd",
                               "2026-12-01T10:00:00Z abcd1234 status=done"))
        self.assertEqual((c["kind"], c["est_usd"], c["scaled_usd"]), ("child", 6.0, 4.0))

    def test_brief_estimate_does_not_swallow_the_full_stop(self):
        c = ae.parse_item(card("Do it. Estimate ~$4.", "2026-12-01T10:00:00Z abcd1234 status=done"))
        self.assertEqual(c["est_usd"], 4.0)
        self.assertEqual(ae.parse_item(card("Estimate: $20.00.", "2026-12-01T10:00:00Z x status=done"))["est_usd"], 20.0)

    def test_a_brief_estimate_in_the_log_is_not_an_estimate(self):
        self.assertIsNone(ae.parse_item(card("", "2026-12-01T10:00:00Z x status=done note=Estimate $4")))

    def test_guess_unmeasured_and_partial_actuals_are_not_actuals(self):
        for line in ("actual=3usd (guess)", "actual=36usd (guess: 16 sub-agents)", "actual=18usd guessed",
                     "actual=unmeasured", "actual=unknown session record", "actual=4usd-guessed",
                     "actual=5.65usd-self-reported", "actual=22.94usd workers_only driver_session_cost_not_included",
                     "actual=4.32usd-so-far", "actual=0.4usd-estimate"):
            with self.subTest(line):
                c = ae.parse_item(card("", "2026-12-01T09:00:00Z x estimate=5usd", f"2026-12-01T10:00:00Z x status=done {line}"))
                self.assertIsNone(c["logged_usd"])

    def test_actuals_at_the_latest_stamp_sum(self):
        c = ae.parse_item(card("", "2026-12-01T09:00:00Z x estimate=5usd",
                               "2026-12-01T09:30:00Z x actual=100usd",
                               "2026-12-01T10:00:00Z x actual=1.5usd (driver a)",
                               "2026-12-01T10:00:00Z x actual=2usd (driver b)"))
        self.assertEqual(c["logged_usd"], 3.5)
        self.assertEqual(c["done_ts"], "2026-12-01T10:00:00Z")  # a logged actual dates a card never marked done

    def test_no_dollar_estimate_or_neither_done_nor_logged_is_left_out(self):
        self.assertIsNone(ae.parse_item(card("est: 5 min", "2026-12-01T10:00:00Z x status=done")))
        self.assertIsNone(ae.parse_item(card("Estimate $5.", "2026-12-01T10:00:00Z x status=claimed")))

    def test_money_re_skips_guesses_for_metrics_db(self):
        got = [(m.group(1), m.group(2)) for m in ae.MONEY_RE.finditer("allocation=5usd actual=3usd (guess) actual=2usd")]
        self.assertEqual(got, [("allocation", "5"), ("actual", "2")])


class StatsTest(unittest.TestCase):
    def test_measure_takes_the_larger_floor(self):
        self.assertEqual(ae.measure({"logged_usd": 3.0}, 2.5), (3.0, "logged"))
        self.assertEqual(ae.measure({"logged_usd": 1.0}, 2.5), (2.5, "sessions"))
        self.assertEqual(ae.measure({"logged_usd": None}, 2.5), (2.5, "sessions"))
        self.assertEqual(ae.measure({"kind": "batch", "logged_usd": None}, 2.5), (2.5, ae.FLOOR))
        self.assertFalse(ae.counts({"actual_usd": 2.5, "how": ae.FLOOR}))
        self.assertEqual(ae.measure({"logged_usd": 3.0}, 0), (3.0, "logged"))
        self.assertEqual(ae.measure({"logged_usd": None}, None), (None, "unmeasured"))

    def test_typical_miss_is_symmetric_and_within_two_counts_both_ways(self):
        s = ae.stats([4.0, 0.25, 1.0, 0.5, 2.0])
        self.assertAlmostEqual(s["miss"], 2.0)
        self.assertAlmostEqual(s["bias"], 1.0)
        self.assertEqual((s["n"], s["within2"]), (5, 3))
        self.assertIsNone(ae.stats([])["miss"])


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "metrics.db")
        cx = sqlite3.connect(self.db)
        cx.execute("create table card_cost(card text, own_usd real, subtree_usd real)")
        cx.execute("create table agent_est(item_id text, title text, kind text, est_usd real, scaled_usd real, logged_usd real, done_ts text)")
        cx.execute("create table item_events(item_id text, parent text)")
        cx.executemany("insert into card_cost values (?,?,?)", [("priced", 1.0, 3.25), ("free", 0, 0), ("batch", 0, 159.45)])
        cx.execute("insert into item_events values ('kid', 'batch')")
        cx.commit()
        cx.close()

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = ae.main([*args, "--db", self.db])
        return rc, out.getvalue().strip(), err.getvalue()

    def test_actual_prints_measured_usd_or_unmeasured_with_why(self):
        self.assertEqual(self.run_cli("actual", "priced")[:2], (0, "3.25usd"))
        rc, out, err = self.run_cli("actual", "free")
        self.assertEqual((rc, out), (0, "unmeasured"))
        self.assertIn("no priced session", err)
        self.assertEqual(self.run_cli("actual", "absent")[1], "unmeasured")

    def test_actual_never_prints_a_batch_floor_as_its_actual(self):
        rc, out, err = self.run_cli("actual", "batch")
        self.assertEqual((rc, out), (0, "unmeasured"))
        self.assertIn("floor for a batch (159.45usd)", err)

    def test_ratio_needs_five_measured_pairs_in_the_window(self):
        import datetime as dt
        now = dt.datetime.now(dt.timezone.utc)
        ts = lambda d: (now - dt.timedelta(days=d)).strftime("%Y-%m-%dT%H:%M:%SZ")
        cx = sqlite3.connect(self.db)
        rows = [(f"c{i}", "t", "child", 10.0, None, 5.0, ts(1)) for i in range(4)]
        rows.append(("old", "t", "child", 10.0, None, 100.0, ts(40)))
        rows.append(("unmeasured", "t", "child", 10.0, None, None, ts(1)))
        cx.executemany("insert into agent_est values (?,?,?,?,?,?,?)", rows)
        cx.commit()
        self.assertEqual(self.run_cli("ratio")[1], "none n=4")
        cx.execute("insert into agent_est values ('priced', 't', 'child', 13.0, null, null, ?)", (ts(2),))
        cx.commit()
        cx.close()
        self.assertEqual(self.run_cli("ratio")[1], "0.44 n=5")  # (0.5^4 * 0.25) ^ (1/5)


if __name__ == "__main__":
    unittest.main()
