#!/usr/bin/env python3
"""hooks/md-format.py against throwaway repos, with a stand-in formatter that
appends one line, so no network and no uv.

    python3 hooks/md-format.test.py
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.realpath(__file__))
HOOK = os.path.join(HERE, "md-format.py")
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
import config  # noqa: E402
FAKE = "import sys\nfor f in sys.argv[1:]:\n    open(f, 'a').write('wrapped\\n')\n"


class Hook(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        self.fake = os.path.join(self.root, "fake.py")
        with open(self.fake, "w") as f:
            f.write(FAKE)
        self.repo = os.path.join(self.root, "repo")
        os.mkdir(self.repo)
        self.git("init", "-q")
        self.write(".mdformat.toml", "wrap = 80\n")
        self.write("a.md", "a\n")
        self.write("b.md", "b\n")
        self.git("add", ".")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")

    def git(self, *args):
        return subprocess.run(["git", "-C", self.repo, *args], check=True,
                              capture_output=True, text=True).stdout

    def write(self, name, text, mode="w"):
        with open(os.path.join(self.repo, name), mode) as f:
            f.write(text)

    def read(self, name):
        with open(os.path.join(self.repo, name)) as f:
            return f.read()

    def run_hook(self, command, cwd=None):
        ev = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd or self.repo}
        env = dict(os.environ, MD_FORMAT=self.fake, HOME=self.root)
        p = subprocess.run([sys.executable, HOOK], input=json.dumps(ev), env=env,
                           capture_output=True, text=True, check=True)
        return json.loads(p.stdout)["hookSpecificOutput"] if p.stdout else None

    def test_staged_file_is_wrapped_and_staged_again(self):
        self.write("a.md", "long\n", "a")
        self.git("add", "a.md")
        out = self.run_hook("git commit -m x")
        self.assertIn("wrapped", self.git("show", ":a.md"))
        self.assertIn("a.md", out["additionalContext"])
        self.assertNotIn("permissionDecision", out)

    def test_unstaged_file_the_commit_leaves_out_is_untouched(self):
        self.write("a.md", "long\n", "a")
        self.assertIsNone(self.run_hook("git commit -m x"))
        self.assertEqual(self.read("a.md"), "a\nlong\n")

    def test_add_in_the_same_command_is_wrapped_before_it_runs(self):
        self.write("a.md", "long\n", "a")
        self.write("new.md", "n\n")
        self.run_hook(f"git -C {self.repo} add a.md new.md && git -C {self.repo} commit -m x", cwd=self.root)
        self.assertIn("wrapped", self.read("a.md"))
        self.assertIn("wrapped", self.read("new.md"))
        self.assertEqual(self.read("b.md"), "b\n")

    def test_commit_all_wraps_tracked_changes_only(self):
        self.write("a.md", "long\n", "a")
        self.write("new.md", "n\n")
        self.run_hook("git commit -am x")
        self.assertIn("wrapped", self.read("a.md"))
        self.assertEqual(self.read("new.md"), "n\n")

    def test_staged_settings_json_is_put_in_key_order(self):
        os.mkdir(os.path.join(self.repo, "bin"))
        self.write("bin/settings-order", "")  # the repo's opt-in; the hook runs its own copy
        self.write("settings.json", '{"theme": "auto", "env": {}}')
        self.git("add", "settings.json")
        out = self.run_hook("git commit -m x")
        self.assertEqual(list(json.loads(self.git("show", ":settings.json"))), ["env", "theme"])
        self.assertIn("settings-order", out["additionalContext"])

    def test_settings_json_in_a_repo_without_the_tool_is_left_alone(self):
        self.write("settings.json", '{"theme": "auto", "env": {}}')
        self.git("add", "settings.json")
        self.assertIsNone(self.run_hook("git commit -m x"))
        self.assertEqual(self.read("settings.json"), '{"theme": "auto", "env": {}}')

    def test_partly_staged_file_is_named_and_left_alone(self):
        self.write("a.md", "one\n", "a")
        self.git("add", "a.md")
        self.write("a.md", "two\n", "a")
        out = self.run_hook("git commit -m x")
        self.assertEqual(self.read("a.md"), "a\none\ntwo\n")
        self.assertEqual(self.git("show", ":a.md"), "a\none\n")
        self.assertIn("partly staged", out["additionalContext"])

    def test_repo_without_the_config_is_untouched(self):
        os.remove(os.path.join(self.repo, ".mdformat.toml"))
        self.write("a.md", "long\n", "a")
        self.git("add", "a.md")
        self.assertIsNone(self.run_hook("git commit -m x"))
        self.assertEqual(self.read("a.md"), "a\nlong\n")

    def test_state_repo_is_untouched_even_with_the_config(self):
        self.git("remote", "add", "origin", "https://github.com/" + config.state_repo_github())
        self.write("a.md", "long\n", "a")
        self.git("add", "a.md")
        self.assertIsNone(self.run_hook("git commit -m x"))

    def test_a_command_that_only_mentions_commit_does_nothing(self):
        self.write("a.md", "long\n", "a")
        self.git("add", "a.md")
        self.assertIsNone(self.run_hook("echo 'git commit -m x'"))

    def test_an_apostrophe_in_a_heredoc_message_hides_nothing(self):
        self.write("a.md", "long\n", "a")
        self.write("b.md", "long\n", "a")
        self.git("add", "a.md")
        out = self.run_hook("git add b.md && git commit -F - <<'EOF'\nfix: don't wrap\nEOF\n")
        self.assertIn("wrapped", self.git("show", ":a.md"))
        self.assertIn("wrapped", self.read("b.md"))
        self.assertNotIn("could not tell", out["additionalContext"])

    def test_a_command_it_cannot_follow_is_said(self):
        self.write("a.md", "long\n", "a")
        for command in ('cd "$WT" && git commit -m x', 'git -C "$WT" commit -m x',
                        'git add "$F" && git commit -m x', "git commit -m 'x"):
            with self.subTest(command):
                self.assertIn("could not tell", self.run_hook(command)["additionalContext"])
        self.assertEqual(self.read("a.md"), "a\nlong\n")

    def test_a_variable_that_can_name_no_markdown_is_not_mentioned(self):
        self.write("x.py", "x\n")
        self.assertIsNone(self.run_hook('git add "$F" && git commit -m x'))

    def test_a_command_it_cannot_follow_is_quiet_without_the_config(self):
        os.remove(os.path.join(self.repo, ".mdformat.toml"))
        self.write("a.md", "long\n", "a")
        for command in ('git -C "$WT" commit -m x', 'git add "$F" && git commit -m x', "git commit -m 'x"):
            with self.subTest(command):
                self.assertIsNone(self.run_hook(command))

    def test_a_formatter_failure_is_said(self):
        with open(self.fake, "w") as f:
            f.write("import sys\nsys.exit('no uv')\n")
        self.write("a.md", "long\n", "a")
        self.git("add", "a.md")
        self.assertIn("not wrapped", self.run_hook("git commit -m x")["additionalContext"])

    def test_a_timeout_is_said_and_nothing_writes_afterwards(self):
        late = f"import time\ntime.sleep(2)\nopen({os.path.join(self.repo, 'a.md')!r}, 'a').write('late')\n"
        with open(self.fake, "w") as f:
            f.write(f"import subprocess, sys\nsubprocess.run([sys.executable, '-c', {late!r}])\n")
        self.write("a.md", "long\n", "a")
        self.git("add", "a.md")
        spec = importlib.util.spec_from_file_location("md_format_hook", HOOK)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        hook.TIMEOUT = 1
        with mock.patch.dict(os.environ, MD_FORMAT=self.fake):
            said = hook.wrap(self.repo, set())
        self.assertIn("timed out", "\n".join(said))
        time.sleep(2)
        self.assertEqual(self.read("a.md"), "a\nlong\n")

    def test_a_failure_to_stage_is_said(self):
        self.write("a.md", "long\n", "a")
        self.git("add", "a.md")
        self.write(".git/index.lock", "")
        out = self.run_hook("git commit -m x")
        self.assertIn("could not stage", out["additionalContext"])
        self.assertIn("rewrapped", out["additionalContext"])


if __name__ == "__main__":
    unittest.main()
