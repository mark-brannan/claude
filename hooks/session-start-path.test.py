#!/usr/bin/env python3
"""Tests for session-start-path.py. Run: python3 hooks/session-start-path.test.py

What matters: a home directory the login shell adds and the session lacks
lands on PATH, in the login shell's order, once however often the hook runs;
nothing is written when none is missing. A scratch HOME with its own
.profile. Cost per push: under a second.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HOOK = Path(__file__).resolve().parent / "session-start-path.py"
BASE = "/usr/bin:/bin"


class SessionStartPath(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="with space ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.a, self.b = self.home / "a", self.home / "b"
        self.a.mkdir()
        self.b.mkdir()
        self.env_file = self.home / "env.sh"
        (self.home / ".profile").write_text(
            'echo noise\nPATH="$HOME/a:$HOME/b:$HOME/absent:/opt/elsewhere:$PATH"\n')

    def hook(self, path=BASE, **extra):
        env = {"HOME": str(self.home), "PATH": path, "CLAUDE_ENV_FILE": str(self.env_file), **extra}
        r = subprocess.run([sys.executable, str(HOOK)], env=env, input="{}", capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)

    def path_after(self, path=BASE):
        return subprocess.run(["bash", "-c", '. "$1"; printf %s "$PATH"', "_", str(self.env_file)],
                              env={"PATH": path}, capture_output=True, text=True, check=True).stdout

    def test_missing_home_directories_come_first_in_login_order(self):
        self.hook()
        self.assertEqual(self.path_after(), f"{self.a}:{self.b}:{BASE}")

    def test_a_second_run_adds_nothing(self):
        self.hook()
        self.hook()
        self.assertEqual(self.path_after(), f"{self.a}:{self.b}:{BASE}")

    def test_nothing_missing_writes_nothing(self):
        self.hook(path=f"{self.a}:{self.b}:{BASE}")
        self.assertFalse(self.env_file.exists())

    def test_no_env_file_is_silent(self):
        self.hook(CLAUDE_ENV_FILE="")
        self.assertFalse(self.env_file.exists())


if __name__ == "__main__":
    unittest.main()
