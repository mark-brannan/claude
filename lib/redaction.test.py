#!/usr/bin/env python3
# Tests for lib/redaction.py. Run: python3 lib/redaction.test.py
# Every secret is invented, and assembled here so no scanner reads one.
import os
import sys
import time
import unittest
import warnings

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import redaction  # noqa: E402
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
                           (f"Bearer {value}{value}", "Bearer [redacted]"), (f"sk-{'ant'}-oat01-{value}_{value}", "[redacted]"),
                           ("the key is under the mat", "the key is under the mat")):
            with self.subTest(want):
                self.assertEqual(redact(text), want)

    def test_a_token_gitleaks_knows_goes_wherever_it_sits_in_a_sentence(self):
        run = "k3Zq9XvB7mWf2LrT8sNc4HpD6yGj1QaE5uRo0iVx"
        for token in ("gh" + "p_" + run[:36], "npm" + "_" + run[:36], "gl" + "pat-" + run[:20], "sk" + "_live_" + run[:30]):
            for text in ("%s", "it is %s.", "use (%s), then stop", "https://example.com/%s?get", 'token "%s"; done'):
                with self.subTest(text % token[:6]):
                    self.assertEqual(redact(text % token), text % "[redacted]")

    def test_a_base64_value_goes_whole(self):
        for value in ("wJalrXUtn" + "FEMI/K7MDENG/bPxRfiCYzz9kLmQ2vT", "abcdefghijkl" + "/K7MDENG+bPxRfiCYzz9kLmQ2vT=="):
            for text in ('aws_secret = "%s"', "the signing key: %s, ok"):
                with self.subTest(text % value[:9]):
                    self.assertEqual(redact(text % value), text % "[redacted]")

    def test_what_runs_on_after_a_slash_goes_too(self):
        first, rest = "k3Zq9XvB7mWf2LrT", "8sNc4HpD6yGj1QaE5uRo0iVx+w2Kd7"
        self.assertEqual(redact(f"confluent secret: {first}/{rest} ok"), "confluent secret: [redacted] ok")
        self.assertEqual(redact("https://example.com/npm" + f"_{first}{first}abcd/get"), "https://example.com/[redacted]")

    def test_a_rule_whose_group_is_a_fragment_takes_the_whole_match(self):
        guid = "a1b2c3d4-e5f6-a7b8-c9d0-e1f2a3b4c5d6"
        hook = f"https://example.webhook.{'office'}.com/webhookb2/{guid}@{guid}/IncomingWebhook/{guid.replace('-', '')}/{guid}"
        jwt = "ZXlK" + "aGJHY2lPaU" + "pJVXpJMU5pSXNJblI1Y0NJNklrcFhWQ0o5LmV5SnpkV0lpT2lJeE1qTTBO"
        for secret in (hook, jwt):
            with self.subTest(secret[:8]):
                self.assertEqual(redact(f"see {secret} there"), "see [redacted] there")

    def test_an_sk_token_goes_after_an_escaped_newline_and_a_plain_word_stays(self):
        self.assertEqual(redact("done\\nsk-" + "a1b2" * 6), "done\\n[redacted]")
        self.assertEqual(redact("the task-management-system-design-notes"), "the task-management-system-design-notes")

    def test_carriage_returns_after_curl_do_not_hang(self):
        text = "curl " + "\r" * 3000
        start = time.monotonic()
        self.assertEqual(redact(text), text)
        self.assertLess(time.monotonic() - start, 5)

    def test_what_gitleaks_allows_stays(self):
        for text in ("api_key_name = session-start-continuity-2", "AK" + "IAIOSFODNN7EXAMPLE"):
            with self.subTest(text):
                self.assertEqual(redact(text), text)


class Rules(unittest.TestCase):
    def test_every_rule_compiles_here_without_a_warning(self):
        rules, _ = redaction.load()
        self.assertGreater(len(rules), 200)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            for rule in rules:
                with self.subTest(rule["id"]):
                    redaction.compiled(rule["regex"])

    def test_go_syntax_becomes_python(self):
        for go, python in ((r"p8e-(?i)[a-z]{3}", r"p8e-(?i:[a-z]{3})"), (r"(a(?i)b|c)d", r"(a(?i:b)|(?i:c))d"),
                           (r"[(?i)]\((?i)x", r"[(?i)]\((?i:x)"), (r"[[:alnum:]]\z", r"[a-zA-Z0-9]\Z")):
            with self.subTest(go):
                self.assertEqual(redaction.to_python(go), python)


if __name__ == "__main__":
    unittest.main()
