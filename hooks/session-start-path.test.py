#!/usr/bin/env python3
"""Tests for session-start-path.py. Run: python3 hooks/session-start-path.test.py

What matters: a directory the login shell adds and the session lacks lands on
PATH, where the login shell has it, once however often the hook runs; zsh's
files are read for a zsh user; gh is the wrapper whatever those files say; and
a session whose gh would still post as the user is told so. A scratch HOME
with its own startup files. Cost per push: about a second.
"""
import json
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
        r = subprocess.run([sys.executable, str(HOOK)], env=env, input='{"session_id": "s1"}',
                           capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return json.loads(r.stdout)["systemMessage"] if r.stdout else ""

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

    def test_no_env_file_is_silent(self):
        self.assertEqual(self.hook(CLAUDE_ENV_FILE=""), "")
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

    def session(self, wrapper=True, **extra):
        """A session whose app PATH finds the user's own gh first; -> what it is told."""
        self.sys = self.gh(self.home / "sys")
        self.bin = self.home / ".claude" / "bin"
        if wrapper:
            self.gh(self.bin, "gh-agent")
        secret = self.home / "secret"
        secret.touch()
        return self.hook(path=f"{self.sys}:{self.base}", **{"CLAUDECODE": "1", "AGENT_BOT_SECRETS": str(secret), **extra})

    def gh(self, d, *more):
        d.mkdir(parents=True)
        for n in ("gh", *more):
            (d / n).write_text("#!/bin/sh\n")
            (d / n).chmod(0o755)
        return d

    def test_gh_is_the_wrapper_though_no_startup_file_adds_it(self):
        self.assertEqual(self.session(), "")
        after = self.path_after(f"{self.sys}:{self.base}")
        self.assertEqual(shutil.which("gh", path=after), str(self.bin / "gh"))
        self.assertEqual((self.home / ".cache/claude-session-path/s1").read_text(), after, "kept for log-gh-writes.py")

    def test_a_broken_profile_does_not_cost_the_wrapper(self):
        (self.home / ".profile").write_text("exit 3\n")
        self.assertEqual(self.session(), "")
        self.assertTrue(self.path_after(f"{self.sys}:{self.base}").startswith(str(self.bin)))
        self.assertTrue(list(self.home.glob(".claude/state/global/metrics/hook-errors/**/*.jsonl")), "traced")

    def test_a_profile_that_prints_bytes_not_text_does_not_either(self):
        (self.home / ".profile").write_text("printf '\\377\\n'\n")
        self.assertEqual(self.session(), "")
        self.assertTrue(self.path_after(f"{self.sys}:{self.base}").startswith(str(self.bin)))

    def test_a_session_whose_gh_is_not_the_wrapper_is_told(self):
        self.assertIn(f"{self.home}/sys/gh is the first gh on PATH", self.session(wrapper=False))

    def test_no_way_to_fix_bash_is_told_too(self):
        self.assertIn("agents post as you", self.session(CLAUDE_ENV_FILE=""))

    def test_no_app_secret_is_told(self):
        self.assertIn("no App secret", self.session(AGENT_BOT_SECRETS=str(self.home / "none")))

    def test_a_cloud_session_is_not_told(self):
        self.assertEqual(self.session(wrapper=False, CLAUDE_CODE_REMOTE="true"), "")


if __name__ == "__main__":
    unittest.main()
