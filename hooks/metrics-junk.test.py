#!/usr/bin/env python3
# Tests for junk-decision tagging (dotfiles#301): session-metrics.jq marks a
# decision junk when a non-retracted friction record lands within 30 transcript
# entries after it, and metrics-rollup.py reports the count and rate per day.
# Run: python3 hooks/metrics-junk.test.py
#
# Cost per push: under a second, a suite in CI's existing tool-tests job.
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HOOKS = Path(__file__).resolve().parent
NOT_ASKED = "no, that's not what I asked for"


def enqueue(text):
    return {"type": "queue-operation", "operation": "enqueue",
            "timestamp": "2026-09-22T00:00:01.000Z", "content": text}


def reply(text="Done."):
    return {"type": "assistant", "uuid": "a", "timestamp": "2026-09-22T00:00:00.000Z",
            "message": {"model": "m", "role": "assistant", "content": [{"type": "text", "text": text}]}}


class JunkTagTest(unittest.TestCase):
    def junk(self, answer, last="Done.", filler=0):
        """Ask, decision, filler replies, then the user's answer to the work:
        each decision's junk mark, and the session's count."""
        records = [enqueue("start"), reply("Which one do you want?"), enqueue("the first"),
                   *[reply("ok.")] * filler, reply(), enqueue(answer), reply(last)]
        r = subprocess.run(["jq", "-s", "--arg", "sid", "t", "--arg", "repo", "r", "--arg", "branch", "b",
                            "--arg", "cwd", ".", "--arg", "now", "n", "-f", str(HOOKS / "session-metrics.jq")],
                           input="".join(json.dumps(x) + "\n" for x in records), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        return [d["junk"] for d in out["decisions"]], out["session"]["decisions"]["junk"]

    def test_a_rebuke_right_after_a_decision_makes_it_junk(self):
        self.assertEqual(self.junk(NOT_ASKED), ([True], 1))

    def test_a_benign_reply_leaves_it_clean(self):
        self.assertEqual(self.junk("thanks, looks good"), ([False], 0))

    def test_friction_past_30_entries_is_out_of_window(self):
        self.assertEqual(self.junk(NOT_ASKED, filler=40), ([False], 0))

    def test_a_retracted_correction_does_not_count(self):
        self.assertEqual(self.junk("no, wrong file", last="You're right, my mistake."), ([False], 0))


class RollupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        repo = Path(tmp.name)
        (repo / ".git").mkdir()
        metrics = repo / "state/global/metrics"
        (metrics / "sessions").mkdir(parents=True)
        for sid, started, total, gate, junk in (("a", "2026-09-21T10:00:00Z", 4, 1, 1),
                                                ("b", "2026-09-21T15:00:00Z", 6, 0, 2),
                                                ("c", "2026-09-22T09:00:00Z", 2, 0, 0)):
            (metrics / f"sessions/{sid}.json").write_text(json.dumps(
                {"session_id": sid, "started_at": started,
                 "decisions": {"total": total, "gate": gate, "junk": junk}}))
        subprocess.run([sys.executable, str(HOOKS / "metrics-rollup.py")], check=True,
                       env={**os.environ, "CLAUDE_STATE_REPO": str(repo)})
        cls.totals = json.loads((metrics / "metrics.json").read_text())["totals"]

    def test_total_junk(self):
        self.assertEqual(self.totals["junk"], 3)

    def test_overall_junk_rate(self):
        self.assertEqual(self.totals["junk_rate"], 25)

    def test_junk_per_day(self):
        self.assertEqual(self.totals["junk_by_day"],
                         [{"day": "2026-09-21", "decisions": 10, "junk": 3, "junk_rate": 30},
                          {"day": "2026-09-22", "decisions": 2, "junk": 0, "junk_rate": 0}])


if __name__ == "__main__":
    unittest.main()
