#!/usr/bin/env python3
# Tests for usage_limit. Run: python3 lib/usage_limit.test.py
# The events are cut down from what claude 2.1.358 printed against a local
# server answering 429, with and without the account's limit headers.
import sys
import unittest

sys.dont_write_bytecode = True
import usage_limit  # noqa: E402 -- beside this file

LINE = "You've hit your weekly limit · resets 4:05pm (America/Los_Angeles)"
REJECTED = {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}}


def answer(text, **kw):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}, "error": "rate_limit",
            "is_api_error_message": True, "api_error_status": 429, **kw}


class Reached(unittest.TestCase):
    def test_the_accounts_limit_is_read_from_its_answer_or_the_result(self):
        said = answer(LINE, api_error="usage_limit_reached")
        self.assertEqual(usage_limit.reached([REJECTED, said]), LINE)
        self.assertEqual(usage_limit.reached([{"type": "result", "api_error": "usage_limit_reached", "result": LINE}]), LINE)

    def test_a_passing_rate_limit_is_not_the_accounts(self):
        said = answer("API Error: Server is temporarily limiting requests (not your usage limit)")
        self.assertIsNone(usage_limit.reached([REJECTED, said]))

    def test_the_wording_alone_is_not_the_mark(self):
        self.assertIsNone(usage_limit.reached([{"type": "result", "result": LINE}, "not an event"]))


if __name__ == "__main__":
    unittest.main()
