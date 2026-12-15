#!/usr/bin/env python3
"""Tests for thread_answer: what closes a review thread. Run: python3 lib/thread_answer.test.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from thread_answer import answered  # noqa: E402

SIG = "\n\n\U0001f916 claude-opus-5-5 · medium · a0e46df2"


def reply(text):
    return "\U0001f916 " + text + SIG


class Answered(unittest.TestCase):
    def test_records_that_close_a_thread(self):
        for text in ("Fixed in 96d9b1c.", "Fixed: 96d9b1c4e2a1f0b9c8d7e6f5a4b3c2d1e0f9a8b7",
                     "Answered: https://github.com/o/r/blob/main/x.py#L3",
                     "Declined per o/r#42.", "Dropped: pedantic, no harm named.",
                     "Deferred: belongs with the parser rewrite.", "Dropped:\nthe value is never read."):
            with self.subTest(text=text):
                self.assertIsNone(answered(reply(text)))

    def test_replies_that_do_not(self):
        for text in ("Fixed.", "Won't fix, out of scope.", "Dropped:", "Deferred:   ",
                     "Fixed in the next push.", "See #42."):
            with self.subTest(text=text):
                self.assertIsNotNone(answered(reply(text)))

    def test_the_signatures_session_hex_is_not_a_commit(self):
        self.assertIsNotNone(answered(reply("Done.")))

    def test_let_go_must_open_the_reply(self):
        self.assertIsNotNone(answered(reply("Not a bug. Dropped: nothing")))

    def test_empty(self):
        self.assertIsNotNone(answered(""))
        self.assertIsNotNone(answered(None))


if __name__ == "__main__":
    unittest.main()
