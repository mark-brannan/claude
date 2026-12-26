#!/usr/bin/env python3
"""Tests for lib/refusals.py. Run: python3 lib/refusals.test.py

What matters: both forms of a refusal are found, once a request, with its
category, model, the call it cut off and the run it was in; a request is
logged once however often the log is written; the digest's sent marks leave
reported ones out. The 557faed6 transcript, where this machine still has it,
is the real case. A scratch state dir; cost per push: under a second.
"""
import glob
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import hooktrace  # noqa: E402
import redaction  # noqa: E402
import refusals  # noqa: E402
import when  # noqa: E402

FIXTURE = os.path.join(HERE, "refusals.fixture.jsonl")
REAL = glob.glob(os.path.expanduser("~/.claude/projects/*/557faed6-5a3c-4842-85e5-ab370c102308.jsonl"))
T0 = when.epoch("2026-12-26T16:50:00Z")


class Scan(unittest.TestCase):
    def test_both_forms_once_each(self):
        a, b = refusals.scan(FIXTURE)
        self.assertEqual((a["request_id"], a["form"], a["category"], a["model"]),
                         ("req_A", "stopped", "cryptanalysis", "claude-opus-5-6"))
        self.assertEqual(a["cut_off"], "Bash: cat ~/.claude/skills/grind/SKILL.md | head -150")
        self.assertEqual((a["title"], a["item"], a["mode"], a["branch"]), ("/scoping demo", "c-42", "headless", "claude/demo"))
        self.assertGreater(a["cost_usd"], 0)
        self.assertEqual((b["request_id"], b["form"], b["fallback_model"], b["cut_off"], b["cost_usd"]),
                         ("req_B", "fallback", "claude-opus-5-5", "retracted reply", None))

    def test_a_token_in_a_cut_off_call_is_redacted_before_the_cut(self):
        token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
        call = refusals._call({"name": "Bash", "input": {"command": "x" * 70 + f" curl -H 'Authorization: token {token}'"}})
        self.assertNotIn(token[:12], call)
        self.assertTrue(call.startswith("Bash: "))

    def test_with_no_python_to_redact_with_the_row_keeps_no_text_and_it_is_traced(self):
        with mock.patch.object(redaction, "redact", side_effect=redaction.Unavailable("none")), \
                mock.patch.object(hooktrace, "trace") as trace:
            a, _ = refusals.scan(FIXTURE)
        self.assertEqual((a["request_id"], a["cut_off"], a["title"]), ("req_A", "Bash", ""))
        self.assertTrue(trace.called)

    def test_sub_agent_mode(self):
        self.assertEqual({r["mode"] for r in refusals.scan(FIXTURE, agent_id="agent-x")}, {"sub-agent"})

    @unittest.skipUnless(REAL, "the 557faed6 transcript is not on this machine")
    def test_real_transcript(self):
        rows = refusals.scan(REAL[0])
        self.assertEqual([(r["request_id"], r["category"]) for r in rows],
                         [("req_011CiQg2uBUFAQ8Z61Qx6ceE", "cryptanalysis"),
                          ("req_011CiQgCdrG2hu5hx97Q6BHp", "cryptanalysis")])
        self.assertTrue(rows[0]["cut_off"].startswith("Bash: cat ~/.claude/skills/grind/SKILL.md"))


class Log(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sd = tmp.name

    def test_record_once(self):
        rows = refusals.scan(FIXTURE)
        self.assertEqual(len(refusals.record(self.sd, "s1", rows)), 2)
        self.assertEqual(refusals.record(self.sd, "s1", rows), [])
        self.assertEqual(len(refusals.logged(self.sd, "s1")), 2)
        self.assertTrue(refusals.path_for(self.sd, "s1").endswith("metrics/refusals/s1/s1.jsonl"))

    def test_recent_and_sent(self):
        refusals.record(self.sd, "s1", refusals.scan(FIXTURE))
        self.assertEqual(len(refusals.recent(self.sd, 3600, now=T0)), 2)
        self.assertEqual(refusals.recent(self.sd, 3600, now=T0 + 7200), [])
        refusals.mark_sent(self.sd, ["req_A"], now=T0)
        self.assertEqual([r["request_id"] for r in refusals.unsent(self.sd, now=T0)], ["req_B"])


if __name__ == "__main__":
    unittest.main()
