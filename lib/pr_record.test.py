#!/usr/bin/env python3
"""Tests for lib/pr_record.py. Run: python3 lib/pr_record.test.py

What matters: one file per agent, a sub-agent's apart from its parent's, and
ids made safe as file names. Cost per push: milliseconds.
"""
import os
import sys
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pr_record  # noqa: E402


class Path(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, {"TMPDIR": "/t"})
        p.start()
        self.addCleanup(p.stop)

    def test_main_session_and_sub_agent_apart(self):
        self.assertEqual(pr_record.path("s1"), "/t/claude-pr-threads.s1")
        self.assertEqual(pr_record.path("s1", "a5a60ec4"), "/t/claude-pr-threads.s1.a5a60ec4")

    def test_ids_made_safe(self):
        self.assertEqual(pr_record.path("a/b c", "x/../y"), "/t/claude-pr-threads.a_b_c.x____y")

    def test_no_session_no_record(self):
        self.assertEqual(pr_record.path("", "a1"), "")

    def test_tmp_default(self):
        del os.environ["TMPDIR"]
        self.assertEqual(pr_record.path("s1"), "/tmp/claude-pr-threads.s1")


if __name__ == "__main__":
    unittest.main()
