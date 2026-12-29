#!/usr/bin/env python3
# Tests for lib/redaction.py. Run: python3 lib/redaction.test.py
# Every secret is invented, and assembled here so no scanner reads one.
import os
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from pathlib import Path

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

    def test_a_user_and_password_given_to_curl(self):
        pw = "hunter" + "22"
        for text, want in (("curl -u me:%s https://a.example", "curl -u [redacted] https://a.example"),
                           ("curl -sSu 'me:my %s' x", "curl -sSu [redacted] x"),
                           ("curl -ume:%s x", "curl -u[redacted] x"),
                           ("curl --user=\"me:%s\" x", "curl --user=[redacted] x"),
                           ("curl -x p --proxy-user me:%s x", "curl -x p --proxy-user [redacted] x"),
                           ("curl -s \\\n  -u me:%s \\\n  x", "curl -s \\\n  -u [redacted] \\\n  x"),
                           ('["curl", "-u", "me:%s", "x"]', '["curl", "-u", [redacted] "x"]'),
                           ("curl -u \"me:%s", "curl -u [redacted]"),
                           ('curl -d "one\ntwo" -u me:%s x', 'curl -d "one\ntwo" -u [redacted] x'),
                           ("curl -d \"it's\" -u me:%s x", "curl -d \"it's\" -u [redacted] x"),
                           ("curl -4u me:%s x", "curl -4u [redacted] x"), ("curl -#u me:%s x", "curl -#u [redacted] x"),
                           ('{"command": "curl -u \\"me:open %s\\" x"}', '{"command": "curl -u [redacted] x"}'),
                           ('{"command": "curl -u \\"me:a\\\\\\"b %s\\" x"}', '{"command": "curl -u [redacted] x"}'),
                           ("curl -u 'me:it'\\''s %s' x", "curl -u [redacted] x"),
                           ('curl -u "me":"my %s" x', "curl -u [redacted] x"),
                           ('{"command": "curl -u me:%s", "about": "a b"}', '{"command": "curl -u [redacted]", "about": "a b"}'),
                           ('"sh -c \\"curl -u me:%s\\" x"', '"sh -c \\"curl -u [redacted]\\" x"'),
                           ('sh -c "curl -u me:%s" && echo "a b"', 'sh -c "curl -u [redacted]" && echo "a b"')):
            with self.subTest(want):
                self.assertEqual(redact(text % pw), want)

    def test_where_the_quoting_round_a_curl_user_is_unclear_more_goes(self):
        pw = "hunter" + "22"
        for text in ('curl -u me:ab"cd %s"', "curl -u $'me:%s'", "curl -u $'me:it\\'s %s'", 'curl -u $"me:%s"', 'curl -u me:ab\\"%s',
                     "curl -u me:ab\\'%s", 'sh -c "curl -u me:ab"%s', 'sh -c "curl -u me:"\'a %s\'', 'sh -c "curl "-u" me:%s"',
                     '"curl" -u me:ab"cd %s"', "sh -c 'curl -u me:it'\\''s %s'", 'sh -c "cd x && curl -u me:%s" && echo "a b"'):
            with self.subTest(text):
                self.assertNotIn(pw, redact(text % pw))

    def test_what_only_looks_like_a_curl_user_stays(self):
        for text in ("curl -u me https://a.example", "docker run -u 1000:1000 img", "curl x | sort -u -t: -k1",
                     "curl x && date -u +%H:%M", "curl x && date -u '+%H:%M'", "curl --user-agent 'a: b' x",
                     "curl -XPUT -o out https://a.example:8080/b", "curl x\ndocker run -u 1000:1000 img"):
            with self.subTest(text):
                self.assertEqual(redact(text), text)

    def test_a_user_and_password_in_a_url(self):
        pw = "hunter" + "22"
        for text, want in (("git clone https://me:%s@a.example/b.git", "git clone https://[redacted]@a.example/b.git"),
                           ("postgres://me:%s@db:5432/x", "postgres://[redacted]@db:5432/x"),
                           ("redis://:%s@db", "redis://[redacted]@db"),
                           ("postgres://me@corp.example:%s@db/x", "postgres://[redacted]@db/x"),
                           ("https://me:p@%s@a.example", "https://[redacted]@a.example")):
            with self.subTest(want):
                self.assertEqual(redact(text % pw), want)
        for text in ("ssh://git@a.example/b.git", "ssh://git@a.example:22/b.git", "http://a.example:8080/@scope/pkg", "http://a.example:80 me@b.example"):
            with self.subTest(text):
                self.assertEqual(redact(text), text)

    def test_an_authorization_header(self):
        value = "bWU6aHVu" + "dGVyMjI="
        for text, want in (("Authorization: Basic %s", "Authorization: Basic [redacted]"),
                           ("curl -H 'authorization: bearer %s' x", "curl -H 'authorization: bearer [redacted]' x"),
                           ('{"Authorization": "Basic %s"}', '{"Authorization": "Basic [redacted]"}'),
                           ('{\\"Proxy-Authorization\\": \\"Basic %s\\"}', '{\\"Proxy-Authorization\\": \\"Basic [redacted]\\"}')):
            for v in (value, value[:8]):
                with self.subTest(want, length=len(v)):
                    self.assertEqual(redact(text % v), want)
        self.assertEqual(redact("a basic authorization check"), "a basic authorization check")

    def test_long_runs_that_almost_match_do_not_hang(self):
        n = 100_000
        for text in ("curl " * n, "curl " + "-u " * n, "curl -" + "u" * n, "curl -u" + " " * n, "curl -u " + "\"'" * n,
                     "curl -u " + "\\" * n, 'curl "-u' + '", ' * n, "curl -u\"," + " " * n, "curl -" + "a" * n, "curl " + "\\\n" * n, "curl " + "\"'" * n, "curl '" + '\\"' * n,
                     "curl -u " + '\\"' * n, "curl -u " + "\\\\\\\"" * n, "curl -u " + ":" * n, '"curl ' + '\\"' * n, '\\"curl ' + "\\\\\\\"" * n,
                     '"curl" ' * n, "curl " + "$'" * n,
                     "://" * n, "://a:" * n, "://" + ":" * n, "://a:" + "b" * n, "authorization" * n,
                     "authorization" + " " * n, "authorization:" + "\\\"" * n, "authorization: basic" + " " * n,
                     "authorization: basic " + "$(" * n, "authorization: basic " + "`a" * n):
            with self.subTest(text[:24]):
                start = time.monotonic()
                for rx, rep in [pair for pair in redaction.EXTRA
                                if any(w in pair[0].pattern for w in ("authorization", "://", "curl"))]:
                    rx.sub(rep, text)
                self.assertLess(time.monotonic() - start, 5)

    def test_carriage_returns_after_curl_do_not_hang(self):
        text = "curl " + "\r" * 3000
        start = time.monotonic()
        self.assertEqual(redact(text), text)
        self.assertLess(time.monotonic() - start, 5)

    def test_what_gitleaks_allows_stays(self):
        for text in ("api_key_name = session-start-continuity-2", "AK" + "IAIOSFODNN7EXAMPLE"):
            with self.subTest(text):
                self.assertEqual(redact(text), text)


class OlderPython(unittest.TestCase):
    """A Python before 3.11, faked by a tomllib that will not import. The worker
    runs isolated (-I), so it never sees the fake."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.old, self.dirs = Path(tmp.name) / "old", Path(tmp.name) / "bin"
        self.old.mkdir()
        self.dirs.mkdir()
        (self.old / "tomllib.py").write_text("raise ModuleNotFoundError('tomllib')\n")

    def python(self, name, text=None):
        path = self.dirs / name
        if text is None:
            path.symlink_to(sys.executable)
        else:
            path.write_text(text)
            path.chmod(0o755)

    def run_old(self, code):
        env = dict(os.environ, PYTHONPATH=f"{self.old}{os.pathsep}{os.path.dirname(redaction.__file__)}",
                   REDACTION_PYTHON_DIRS=str(self.dirs))
        return subprocess.run([sys.executable, "-"], input=f"import redaction\nassert redaction.tomllib is None\n{code}",
                              env=env, capture_output=True, text=True, timeout=60)

    def test_a_newer_python_does_it_and_one_process_serves_every_text(self):
        self.python("python3.98", "#!/bin/sh\nexit 1\n")  # the newest is broken: the next one is asked
        self.python("python3.97")
        self.python("python3.9", "#!/bin/sh\nexit 1\n")
        texts = ["it is npm" + "_k3Zq9XvB7mWf2LrT8sNc4HpD6yGj1QaE5uRo\nand a second line", "", "caf\u00e9 \ud800", "x" * 300_000]
        r = self.run_old(f"texts = {texts!r}\ngot = [redaction.redact(texts[0])]\npid = redaction._worker.pid\n"
                         "got += map(redaction.redact, texts[1:])\nassert redaction._worker.pid == pid\n"
                         "assert got[0] == 'it is [redacted]\\nand a second line', got[0]\nassert got[1:] == texts[1:]")
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_a_dead_worker_is_left_with_its_stdin_closed(self):
        worker = subprocess.Popen(["true"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        worker.wait()
        self.addCleanup(worker.stdout.close)
        self.assertIsNone(redaction.ask(worker, "text"))
        self.assertTrue(worker.stdin.closed)

    def test_with_none_newer_it_raises_and_never_hands_the_text_back(self):
        self.python("python3.10")
        self.python("python3.14-config")
        r = self.run_old("try:\n    redaction.redact('a password: hunter22')\nexcept redaction.Unavailable as e:\n    print(e)")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("3.11", r.stdout)
        self.assertNotIn("hunter22", r.stdout)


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
