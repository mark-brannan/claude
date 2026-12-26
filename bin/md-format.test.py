#!/usr/bin/env python3
"""bin/md-format with the real pinned formatter; those tests skip where uv is
missing, and the markdown CI job installs it. The pipx test uses a stand-in.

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


class Repo(unittest.TestCase):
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

    def run_tool(self, *args, env=None):
        return subprocess.run([sys.executable, TOOL, *args], cwd=self.repo, env=env,
                              capture_output=True, text=True).returncode


class Pipx(Repo):
    def test_a_uv_file_in_the_repo_is_out_of_reach(self):
        self.write(".mdformat.toml", "wrap = 80\n")
        self.write("a.md", LONG)
        self.write("uv", "planted\n")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Stands in for pipx: fails where a `uv` file is in reach or uv is unpinned.
        stub = os.path.join(tmp.name, "pipx")
        with open(stub, "w") as f:
            f.write(f"#!{sys.executable}\nimport os, sys\n"
                    "sys.exit(3 if os.path.exists('uv') or not sys.argv[3].startswith('uv==') else 0)\n")
        os.chmod(stub, 0o755)
        env = dict(os.environ, HOME=tmp.name, PATH=os.pathsep.join([tmp.name, "/usr/bin", "/bin"]))
        self.assertEqual(self.run_tool(env=env), 0)


@unittest.skipUnless(shutil.which("uv"), "uv is not installed")
class MdFormat(Repo):
    def test_wraps_and_check_reports(self):
        self.write(".mdformat.toml", 'wrap = 80\nexclude = ["keep.md"]\n')
        self.write("a.md", LONG)
        self.write("keep.md", LONG)
        self.assertEqual(self.run_tool("--check"), 1)
        self.assertEqual(self.run_tool(), 0)
        self.assertLessEqual(max(map(len, self.read("a.md").splitlines())), 80)
        self.assertEqual(self.read("keep.md"), LONG)
        self.assertEqual(self.run_tool("--check"), 0)

    def test_an_alert_keeps_its_marker_line(self):
        self.write(".mdformat.toml", "wrap = 80\n")
        self.write("a.md", "> [!WARNING]\n> " + LONG)
        self.assertEqual(self.run_tool(), 0)
        lines = self.read("a.md").splitlines()
        self.assertEqual(lines[0], "> [!WARNING]")
        self.assertGreater(len(lines), 2)
        self.assertLessEqual(max(map(len, lines)), 80)

    def test_repo_without_config_is_left_alone(self):
        self.write("a.md", LONG)
        self.assertEqual(self.run_tool(), 0)
        self.assertEqual(self.read("a.md"), LONG)


if __name__ == "__main__":
    unittest.main()
