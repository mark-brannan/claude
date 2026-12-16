#!/usr/bin/env python3
# Tests for sign_reply. Run: python3 lib/sign_reply.test.py
#
# What matters: a signed body passes unchanged; a missing opening mark is
# added; a tail with model and effort but a missing or malformed hex gets
# the session's hex; a body with no tail is refused with the exact line,
# effort and hex filled in; the model is never invented.
import os
import sys
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import sign_reply  # noqa: E402

ENV = {"CLAUDE_CODE_SESSION_ID": "43c1b58e-3f16-46fa-a6f1-37e91a97b658", "CLAUDE_EFFORT": "medium"}
GOOD = "🤖 Fixed in abc1234.\n\n🤖 claude-sonnet-5-5 · medium · 43c1b58e"


class SignReplyTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, ENV)
        p.start()
        self.addCleanup(p.stop)

    def test_a_signed_body_is_unchanged(self):
        self.assertEqual(sign_reply.sign(GOOD), (GOOD, None))

    def test_the_opening_mark_is_added(self):
        body, why = sign_reply.sign("Fixed in abc1234.\n\n🤖 claude-sonnet-5-5 · medium · 43c1b58e")
        self.assertIsNone(why)
        self.assertEqual(body, GOOD)

    def test_a_missing_or_malformed_hex_is_filled(self):
        for tail in ("🤖 claude-sonnet-5-5 · medium", "🤖 claude-sonnet-5-5 · medium · $H",
                     "🤖 claude-sonnet-5-5 · medium · a439c31086589c79e"):
            body, why = sign_reply.sign("🤖 Fixed in abc1234.\n\n" + tail)
            self.assertIsNone(why, tail)
            self.assertEqual(body, GOOD, tail)

    def test_no_tail_is_refused_with_the_exact_line(self):
        body, why = sign_reply.sign("Fixed in abc1234.")
        self.assertIsNone(body)
        self.assertIn("🤖 <model> · medium · 43c1b58e", why)

    def test_a_prose_close_is_not_read_as_a_model(self):
        body, why = sign_reply.sign("🤖 Dropped: pedantic.\n🤖 Dropped · pedantic")
        self.assertIsNone(body)
        self.assertIn("🤖 <model> ·", why)

    def test_no_session_id_fills_nothing(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": ""}):
            body, why = sign_reply.sign("🤖 Fixed.\n🤖 claude-opus-5-5 · high")
            self.assertIsNone(body)
            self.assertIn("<first 8 hex of the session id>", why)


if __name__ == "__main__":
    unittest.main()
