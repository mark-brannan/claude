#!/usr/bin/env python3
# Tests for lib/redaction.py. Run: python3 lib/redaction.test.py
# Every secret is invented, and assembled here so no scanner reads one.
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from redaction import redact  # noqa: E402

BEGIN, END = ("-----%s RSA PRIVATE KEY-----" % w for w in ("BEGIN", "END"))


class Redact(unittest.TestCase):
    def test_a_whole_key_block_goes_and_the_text_around_it_stays(self):
        self.assertEqual(redact(f"use this\n{BEGIN}\nbodyline1\nbodyline2\n{END}\nplease"), "use this\n[redacted]\nplease")

    def test_a_block_with_no_end_goes_to_the_end_of_the_text(self):
        self.assertEqual(redact(f"use this\n{BEGIN}\nbodyline1\nbodyline2"), "use this\n[redacted]")

    def test_named_values_and_tokens(self):
        value = "abcdef" + "123456789"
        for text, want in ((f"password: {value}", "password: [redacted]"), (f"api_{'key'}={value} set", "api_key=[redacted] set"),
                           (f"Bearer {value}{value}", "Bearer [redacted]"), (f"gh{'p'}_{value * 2}", "[redacted]"),
                           ("the key is under the mat", "the key is under the mat")):
            with self.subTest(want):
                self.assertEqual(redact(text), want)


if __name__ == "__main__":
    unittest.main()
