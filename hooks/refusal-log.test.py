#!/usr/bin/env python3
"""Tests for refusal-log.py and bin/refusal-digest. Run: python3 hooks/refusal-log.test.py

What matters: a Stop logs each refusal in the session's transcript once,
however many Stops follow, and says so in one systemMessage; a SubagentStop
logs the sub-agent's under the parent session; a transcript with none, or an
event with no transcript, is silent and exit 0; the digest prints a paste block of request
ids and leaves out what --sent marked. The 557faed6 transcript, where this
machine still has it, is the real case. A scratch HOME and state repo; cost
per push: about a second.
"""
import glob
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
HOOK = HERE / "refusal-log.py"
DIGEST = HERE.parent / "bin" / "refusal-digest"
FIXTURE = HERE.parent / "lib" / "refusals.fixture.jsonl"
REAL = glob.glob(os.path.expanduser("~/.claude/projects/*/557faed6-5a3c-4842-85e5-ab370c102308.jsonl"))


class Hook(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / "state/.git").mkdir(parents=True)
        self.env = {**os.environ, "HOME": str(self.home), "CLAUDE_STATE_REPO": str(self.home / "state")}
        self.env.pop("CLAUDE_CODE_SESSION_ID", None)
        self.log = self.home / "state/state/global/metrics/refusals"

    def run_hook(self, **ev):
        r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(ev), capture_output=True, text=True,
                           env=self.env)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return r.stdout

    def rows(self, sid):
        p = self.log / sid[:2] / f"{sid}.jsonl"
        return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []

    def digest(self, *args):
        r = subprocess.run([sys.executable, str(DIGEST), *args], capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_stop_logs_once_and_says_so(self):
        out = self.run_hook(session_id="s1abc", transcript_path=str(FIXTURE), hook_event_name="Stop")
        self.assertIn("2 API refusal(s) in this session (cryptanalysis)", json.loads(out)["systemMessage"])
        self.assertEqual(self.run_hook(session_id="s1abc", transcript_path=str(FIXTURE)), "")
        self.assertEqual([r["request_id"] for r in self.rows("s1abc")], ["req_A", "req_B"])
        self.assertFalse((self.home / "state/state/global/metrics/hook-errors").exists())

    def test_subagent_stop_logs_under_the_parent(self):
        self.run_hook(session_id="s2abc", transcript_path="/nonexistent", agent_id="a9",
                      agent_transcript_path=str(FIXTURE), hook_event_name="SubagentStop")
        self.assertEqual({(r["agent_id"], r["mode"]) for r in self.rows("s2abc")}, {("a9", "sub-agent")})

    def test_an_error_is_traced_under_the_event_that_ran(self):
        self.log.parent.mkdir(parents=True)
        self.log.write_text("a file where the log directory goes")
        self.run_hook(session_id="s5abc", agent_id="a9", agent_transcript_path=str(FIXTURE),
                      hook_event_name="SubagentStop")
        errors = [json.loads(line) for p in (self.log.parent / "hook-errors").rglob("*.jsonl")
                  for line in p.read_text().splitlines()]
        self.assertEqual([(e["hook"], e["event"]) for e in errors], [("refusal-log", "SubagentStop")])

    def test_silent_without_refusal_or_transcript(self):
        clean = self.home / "clean.jsonl"
        clean.write_text('{"type":"assistant","message":{"stop_reason":"end_turn","content":[]}}\n')
        self.assertEqual(self.run_hook(session_id="s3abc", transcript_path=str(clean)), "")
        self.assertEqual(self.run_hook(), "")

    def test_digest_paste_block_and_sent(self):
        self.run_hook(session_id="s4abc", transcript_path=str(FIXTURE))
        out = self.digest("--days", "100000")
        self.assertIn("  - req_A  cryptanalysis  claude-opus-5-6  2026-12-26 16:44Z", out)
        self.assertIn("  - req_B  cryptanalysis  claude-opus-5-6 (fell back to claude-opus-5-5)", out)
        self.digest("--days", "100000", "--sent")
        self.assertIn("none left to report", self.digest("--days", "100000"))
        self.assertIn("req_A", self.digest("--days", "100000", "--all"))

    @unittest.skipUnless(REAL, "the 557faed6 transcript is not on this machine")
    def test_real_transcript(self):
        sid = "557faed6-5a3c-4842-85e5-ab370c102308"
        self.run_hook(session_id=sid, transcript_path=REAL[0])
        rows = self.rows(sid)
        self.assertEqual([(r["request_id"], r["category"], r["form"]) for r in rows],
                         [("req_011CiQg2uBUFAQ8Z61Qx6ceE", "cryptanalysis", "stopped"),
                          ("req_011CiQgCdrG2hu5hx97Q6BHp", "cryptanalysis", "fallback")])
        self.assertTrue(rows[0]["cut_off"].startswith("Bash: cat ~/.claude/skills/grind/SKILL.md"))


if __name__ == "__main__":
    unittest.main()
