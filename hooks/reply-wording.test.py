#!/usr/bin/env python3
# Tests for reply-wording.py. Run: python3 hooks/reply-wording.test.py
#
# Cost per push: about two seconds, a step in CI's tool-tests job.
# What matters: a reply over the trigger goes back once and its rewrite is
# only logged; one under it is only logged; no reply text reaches the log;
# nobody's unattended session is asked; any failure lets the turn end.
# A stub Vale answers, so no test needs the real one.
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
SID = "abcd1234-0000-4000-8000-000000000000"
LIMITS = json.loads((ROOT / "config.json").read_text())["wording"]
LONG = "word " * (LIMITS["reply_over_words"] + 1)
AT_LIMIT = "word " * LIMITS["reply_over_words"]


class ReplyWordingTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home = Path(t.name)
        repo = self.home / "state-repo"
        (repo / ".git").mkdir(parents=True)
        self.state = repo / "state/global"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}
        self.env.update(HOME=t.name, CLAUDE_STATE_REPO=str(repo), CLAUDE_CODE_ENTRYPOINT="claude-desktop",
                        CLAUDE_CODE_SESSION_ATTENDED="1")
        self.hook = ROOT / "hooks/reply-wording.py"
        self.vale(0)

    def vale(self, n, match="likely"):
        """A Vale that finds n hedges, a line each."""
        alerts = [{"Check": "Wording.HedgeAndStackedHedge", "Line": 1, "Span": [1 + 20 * i, 5 + 20 * i],
                   "Match": match, "Message": ""} for i in range(n)]
        (self.home / "out.json").write_text(json.dumps({"stdin.md": alerts}))
        f = self.home / ".local/bin/vale"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"#!/bin/sh\ncat > {self.home}/seen.md; cat {self.home}/out.json\n")
        f.chmod(0o755)

    def stop(self, text, env=None, **ev):
        ev = {"session_id": SID, "transcript_path": "/t/s.jsonl", "last_assistant_message": text, **ev}
        p = subprocess.run([sys.executable, str(self.hook)], input=json.dumps(ev), capture_output=True,
                           text=True, env={**self.env, **(env or {})}, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)["reason"] if p.stdout else ""

    def rows(self):
        return [json.loads(ln) for f in sorted(self.state.glob("metrics/wording/*/*.jsonl"))
                for ln in f.read_text().splitlines()]

    def test_a_long_reply_goes_back_once_and_both_versions_are_logged(self):
        self.assertIn(f"{LIMITS['reply_ask_words']} words or fewer", self.stop(LONG))
        self.assertEqual(self.stop(LONG, stop_hook_active=True), "")
        first, second = self.rows()
        self.assertEqual((first["sent_back"], first["again"]), (True, False))
        self.assertEqual((second["sent_back"], second["again"]), (False, True))
        self.assertEqual((first["words"], first["ref"]), (LIMITS["reply_over_words"] + 1, "/t/s.jsonl"))

    def test_a_reply_at_the_limit_is_only_logged(self):
        self.assertEqual(self.stop(AT_LIMIT), "")
        self.assertFalse(self.rows()[0]["sent_back"])

    def test_tables_and_code_do_not_count_and_bullets_do(self):
        self.assertEqual(self.stop("| " + LONG + "|\n```\n" + LONG + "\n```\nDone."), "")
        self.assertNotEqual(self.stop("- word word\n" * LIMITS["reply_over_words"]), "")

    def test_enough_matches_send_a_short_reply_back_with_the_report(self):
        self.vale(LIMITS["reply_matches"] - 1)
        self.assertEqual(self.stop("Short."), "")
        self.vale(LIMITS["reply_matches"])
        self.assertEqual(self.stop("Short.").count('"likely"'), LIMITS["reply_matches"])
        self.assertEqual([len(r["matches"]) for r in self.rows()], [LIMITS["reply_matches"] - 1, LIMITS["reply_matches"]])

    def test_the_log_holds_no_text_of_the_reply(self):
        self.stop("Zanzibar is ready. " + LONG)
        logged = "".join(f.read_text() for f in self.state.rglob("*") if f.is_file())
        self.assertIn('"reply"', logged)
        self.assertNotIn("Zanzibar", logged)

    def test_a_secret_is_gone_before_the_rules_read_the_reply(self):
        self.stop("password: hunter2hunter2 is set.")
        self.assertNotIn("hunter2", (self.home / "seen.md").read_text())

    def test_in_a_sitting_only_matches_count(self):
        folder = self.state / "curia/names"
        folder.mkdir(parents=True)
        (folder / "LIVE").write_text(f"{SID} 2026-12-29T01:00:00Z\n")
        self.assertEqual(self.stop(LONG), "")
        self.vale(LIMITS["reply_matches"])
        self.assertNotIn("words or fewer", self.stop("Short."))
        (folder / "CLOSED").write_text(f"{SID} 2026-12-29T02:00:00Z\n")
        self.assertIn("words or fewer", self.stop(LONG))

    def test_sessions_nobody_reads_are_left_alone(self):
        for env, ev in (({"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}, {}), ({"CLAUDE_CODE_SESSION_ATTENDED": "0"}, {}),
                        ({}, {"agent_id": "a1"})):
            with self.subTest(env=env, ev=ev):
                self.assertEqual(self.stop(LONG, env=env, **ev), "")
        self.assertEqual(self.rows(), [])

    def test_length_still_counts_without_vale(self):
        (self.home / ".local/bin/vale").unlink()
        self.assertNotEqual(self.stop(LONG, env={"PATH": "/usr/bin:/bin"}), "")
        self.assertIn("not installed", self.rows()[0]["error"])

    def test_the_switch_turns_it_off(self):
        copy = self.home / "layer"
        for d in ("hooks", "lib"):
            shutil.copytree(ROOT / d, copy / d)
        cfg = json.loads((ROOT / "config.json").read_text())
        cfg["wording"]["replies"] = False
        (copy / "config.json").write_text(json.dumps(cfg))
        self.hook = copy / "hooks/reply-wording.py"
        self.assertEqual(self.stop(LONG), "")
        self.assertEqual(self.rows(), [])

    def test_a_missing_message_is_silent(self):
        for text in (None, "", "  "):
            self.assertEqual(self.stop(text), "")
        self.assertEqual(self.rows(), [])


if __name__ == "__main__":
    unittest.main()
