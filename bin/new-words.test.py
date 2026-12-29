#!/usr/bin/env python3
# Tests for new-words. Run: python3 bin/new-words.test.py
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent / "new-words"


class NewWords(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-q")
        self.commit({"a.md": "The driver starts a session and flags it. Run it with care.\n"})

    def git(self, *args):
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       check=True, capture_output=True, env=env)

    def commit(self, files):
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.git("add", *files)
        self.git("commit", "-q", "-m", "c")

    def found(self, files):
        """{word: kind} reported for a commit of these files."""
        self.commit(files)
        run = subprocess.run([sys.executable, str(TOOL), "-C", str(self.repo), "HEAD~1"],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        return {line.split()[1]: line.split()[0] for line in run.stdout.splitlines()[1:]}

    def test_new_words_and_compounds_of_old_words(self):
        got = self.found({"b.md": "The driver-session tarries. Sessions flagged, starting.\n"})
        self.assertEqual(got, {"driver-session": "compound", "tarries": "word"})

    def test_code_is_not_prose(self):
        text = ("Run `frobnicate` on lib/quux.py with --zonk [--no-blat] at https://wibble.example/x.\n"
                "```\nplugh\n```\n[driver](glorp.md) SOME_VAR\n")
        self.assertEqual(self.found({"b.md": text}), {})

    def test_comments_and_docstrings_but_not_code_or_tests(self):
        got = self.found({
            "t.py": '#!/usr/bin/env python3\n"""Zorble."""\ndef xyzzy():\n    return "plover"  # quibble\n',
            "t.sh": "#!/bin/sh\n# gazump\necho fnord\n",
            "t.test.py": "# waldo\n",
        })
        self.assertEqual(sorted(got), ["gazump", "quibble", "zorble"])

    def test_a_term_in_the_jargon_table_is_defined(self):
        got = self.found({
            "docs/jargon.md": "| Term | Means |\n| -- | -- |\n| tide-gate | a thing |\n",
            "b.md": "Two tide-gates.\n",
        })
        self.assertNotIn("tide-gate", got)
        self.assertNotIn("tide-gates", got)

    def test_bad_base_is_a_failure_not_an_empty_report(self):
        run = subprocess.run([sys.executable, str(TOOL), "-C", str(self.repo), "nope"], capture_output=True)
        self.assertEqual(run.returncode, 2)


if __name__ == "__main__":
    unittest.main()
