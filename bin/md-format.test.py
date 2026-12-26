#!/usr/bin/env python3
"""bin/md-format with the real pinned formatter. Skips where uv is missing;
the markdown CI job installs it.

    python3 bin/md-format.test.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOL = os.path.join(os.path.dirname(os.path.realpath(__file__)), "md-format")
LONG = "word " * 40 + "\n"


@unittest.skipUnless(shutil.which("uv"), "uv is not installed")
class MdFormat(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = tmp.name
        subprocess.run(["git", "init", "-q", self.repo], check=True)

    def write(self, name, text):
        with open(os.path.join(self.repo, name), "w") as f:
            f.write(text)
        subprocess.run(["git", "-C", self.repo, "add", name], check=True)

    def read(self, name):
        with open(os.path.join(self.repo, name)) as f:
            return f.read()

    def run_tool(self, *args):
        return subprocess.run([sys.executable, TOOL, *args], cwd=self.repo,
                              capture_output=True, text=True).returncode

    def test_wraps_and_check_reports(self):
        self.write(".mdformat.toml", 'wrap = 80\nexclude = ["keep.md"]\n')
        self.write("a.md", LONG)
        self.write("keep.md", LONG)
        self.assertEqual(self.run_tool("--check"), 1)
        self.assertEqual(self.run_tool(), 0)
        self.assertLessEqual(max(map(len, self.read("a.md").splitlines())), 80)
        self.assertEqual(self.read("keep.md"), LONG)
        self.assertEqual(self.run_tool("--check"), 0)

    def test_repo_without_config_is_left_alone(self):
        self.write("a.md", LONG)
        self.assertEqual(self.run_tool(), 0)
        self.assertEqual(self.read("a.md"), LONG)


if __name__ == "__main__":
    unittest.main()
