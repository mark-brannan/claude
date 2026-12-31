#!/usr/bin/env python3
"""Tests for session-start-path.py. Run: python3 hooks/session-start-path.test.py

What matters: a directory the login shell adds and the session lacks lands on
PATH, where the login shell has it, once however often the hook runs; zsh's
files are read for a zsh user; nothing is written when none is missing. A
scratch HOME with its own startup files. Cost per push: under a second.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HOOK = Path(__file__).resolve().parent / "session-start-path.py"


class SessionStartPath(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="with space ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.a, self.b = self.home / "a", self.home / "b"
        self.a.mkdir()
        self.b.mkdir()
        self.env_file = self.home / "env.sh"
        self.base = self.system_base("bash")
        (self.home / ".profile").write_text(
            'echo noise\nPATH="$HOME/a:$HOME/b:$HOME/absent:$PATH"\n')

    def system_base(self, shell):
        """The PATH the system's own profile gives a login shell with no startup
        files of the user's: it differs per machine (a Mac's path_helper, Debian)."""
        empty = tempfile.TemporaryDirectory()
        self.addCleanup(empty.cleanup)
        return subprocess.run([shell, "-lc", 'printf %s "$PATH"'], env={"HOME": empty.name, "PATH": "/usr/bin:/bin"},
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True).stdout

    def hook(self, path=None, **extra):
        path = self.base if path is None else path
        env = {"HOME": str(self.home), "PATH": path, "CLAUDE_ENV_FILE": str(self.env_file), **extra}
        r = subprocess.run([sys.executable, str(HOOK)], env=env, input="{}", capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)

    def path_after(self, path=None):
        path = self.base if path is None else path
        return subprocess.run(["bash", "-c", '. "$1"; printf %s "$PATH"', "_", str(self.env_file)],
                              env={"PATH": path}, capture_output=True, text=True, check=True).stdout

    def test_missing_home_directories_come_first_in_login_order(self):
        self.hook()
        self.assertEqual(self.path_after(), f"{self.a}:{self.b}:{self.base}")

    def test_a_second_run_adds_nothing(self):
        self.hook()
        self.hook()
        self.assertEqual(self.path_after(), f"{self.a}:{self.b}:{self.base}")

    def test_nothing_missing_writes_nothing(self):
        self.hook(path=f"{self.a}:{self.b}:{self.base}")
        self.assertFalse(self.env_file.exists())

    def test_a_directory_after_the_shared_ones_goes_last(self):
        (self.home / ".profile").write_text('PATH="$HOME/a:$PATH:$HOME/b"\n')
        self.hook()
        self.assertEqual(self.path_after(), f"{self.a}:{self.base}:{self.b}")

    @unittest.skipUnless(shutil.which("zsh"), "no zsh on this machine")
    def test_a_zsh_user_gets_what_zprofile_adds(self):
        (self.home / ".zprofile").write_text('export PATH="$HOME/b:$PATH"\n')
        base = self.system_base("zsh")
        self.hook(path=base, SHELL=shutil.which("zsh"))
        self.assertEqual(self.path_after(base), f"{self.b}:{base}")

    def test_the_apps_own_path_is_kept_for_self_check(self):
        self.hook()
        out = subprocess.run(["bash", "-c", '. "$1"; printf %s "$CLAUDE_APP_PATH"', "_", str(self.env_file)],
                             env={"PATH": self.base}, capture_output=True, text=True, check=True).stdout
        self.assertEqual(out, self.base)

    def test_no_env_file_is_silent(self):
        self.hook(CLAUDE_ENV_FILE="")
        self.assertFalse(self.env_file.exists())


if __name__ == "__main__":
    unittest.main()
