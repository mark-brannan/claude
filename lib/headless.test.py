#!/usr/bin/env python3
"""Tests for lib/headless.py. Run: python3 lib/headless.test.py

What matters: a reply comes back with its cost and one cost row; a refusal
stops the session, is logged once in both places and is never asked again;
a run with no reply says why. A fake claude and a scratch state dir; cost
per push: about a second.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import headless  # noqa: E402
import jsonl  # noqa: E402
import refusals  # noqa: E402

FAKE = f'''#!{sys.executable}
import json, os, sys
with open(os.environ["FAKE_CALLS"], "a") as f:
    f.write(json.dumps({{"argv": sys.argv[1:], "in": sys.stdin.read(), "env": dict(os.environ)}}) + "\\n")
print(os.environ["FAKE_STREAM"])
'''
DONE = {"type": "result", "subtype": "success", "result": " yes ", "total_cost_usd": 0.2, "modelUsage": {"m": {}}}
REFUSED = {"type": "assistant", "request_id": "req_1", "message": {"stop_reason": "refusal", "stop_details": {"category": "cyber"}}}
LIM = {"usd_per_call": 1, "seconds_per_call": 30}


class No(Exception):
    pass


class Stream(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.claude, self.calls = self.root / "claude", self.root / "calls.jsonl"
        self.claude.write_text(FAKE)
        self.claude.chmod(0o755)
        env = mock.patch.dict(os.environ, CLAUDE_STATE_REPO=str(self.root), HOME=str(self.root), FAKE_CALLS=str(self.calls))
        env.start()
        self.addCleanup(env.stop)

    def run_stream(self, *events, **kw):
        os.environ["FAKE_STREAM"] = "\n".join(e if isinstance(e, str) else json.dumps(e) for e in events)
        return headless.stream("sys", "text", "t", **{"claude": str(self.claude), "model": "asked", "effort": "low", "lim": LIM,
                                                      "what": "tool", "refused": No, "failed": RuntimeError, **kw})

    def rows(self):
        return list(jsonl.read(f"{headless.state.state_dir()}/metrics/headless-runs/tool.jsonl"))

    def test_a_reply_its_cost_and_its_row(self):
        seen = []
        self.assertEqual(self.run_stream("not json", DONE, on_event=seen.append), ("yes", 0.2))
        call, row = next(jsonl.read(self.calls)), self.rows()[0]
        self.assertEqual((call["in"], seen), ("text", [DONE]))
        self.assertEqual({k: call["env"][k] for k in headless.ENV}, headless.ENV)
        self.assertNotIn("--allowedTools", call["argv"])
        self.assertEqual((row["model"], row["outcome"], row["target"]), ("m", "success", "t"))

    def test_tools_are_allowed_and_usd_replaces_the_cap(self):
        self.run_stream(DONE, tools="WebFetch", turns=3, usd=2)
        argv = next(jsonl.read(self.calls))["argv"]
        for flag, value in (("--tools", "WebFetch"), ("--allowedTools", "WebFetch"), ("--max-turns", "3"), ("--max-budget-usd", "2")):
            self.assertEqual(argv[argv.index(flag) + 1], value)

    def test_a_refusal_is_logged_once_and_not_asked_again(self):
        with self.assertRaises(No) as got:
            self.run_stream(REFUSED, DONE, root="/r")
        self.assertEqual(got.exception.args[0], {"form": "stopped", "category": "cyber", "model": "asked", "request_id": "req_1"})
        self.assertEqual(len(list(jsonl.read(self.calls))), 1)
        self.assertEqual([(r["outcome"], r["request_id"]) for r in self.rows()], [("refusal", "req_1")])
        kept = refusals.recent(headless.state.state_dir())
        self.assertEqual([(r["request_id"], r["cwd"], r["title"]) for r in kept], [("req_1", "/r", "tool t")])

    def test_no_reply_says_why(self):
        with self.assertRaisesRegex(RuntimeError, "no answer from the model: usage limit"):
            self.run_stream({"type": "result", "is_error": True, "result": "usage limit"})
        with self.assertRaisesRegex(RuntimeError, "claude did not start"):
            self.run_stream(DONE, claude=str(self.root / "absent"))


if __name__ == "__main__":
    unittest.main()
