#!/usr/bin/env python3
# Tests for view_plugins/claude_layer.py. Run: python3 lib/view_plugin_claude_layer.test.py
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import view_server as vs  # noqa: E402

spec = importlib.util.spec_from_file_location("claude_layer", HERE / "view_plugins/claude_layer.py")
layer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(layer)


class Allows(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp()).resolve()
        self.state = self.home / "state_repo"
        self.tmp = self.home / ".local/state/claude-tmpdir"
        patches = [mock.patch.object(layer, "HOME", self.home),
                   mock.patch.object(vs, "PLUGINS", self.home / ".config/view-server/plugins"),
                   mock.patch.object(layer.state, "state_repo", return_value=str(self.state)),
                   mock.patch.dict(os.environ, {"CLAUDE_CODE_TMPDIR": str(self.tmp)})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_serves_state_repo_worktrees_and_scratch(self):
        for p in (self.state / "state/global/x.md",
                  self.home / "claude/.claude/worktrees/w1/README.md",
                  self.tmp / "session/scratchpad/out.html"):
            self.assertTrue(layer.allows(p), p)

    def test_refuses_the_rest_of_home_git_and_env(self):
        for p in (self.home / ".ssh/id_ed25519",
                  self.home / "claude/README.md",
                  self.home / "claude/.claude/worktrees",
                  self.state / ".git/config",
                  self.state / ".GIT/config",
                  self.home / "claude/.claude/worktrees/w1/.ENV",
                  self.home / "claude/.claude/worktrees/w1/.env.local",
                  Path("/etc/passwd")):
            self.assertFalse(layer.allows(p), p)

    def test_server_loads_it_without_registration(self):
        names = [m.__name__ for m in vs.plugins(None)]
        self.assertIn("view_plugin_claude_layer", names)


if __name__ == "__main__":
    unittest.main()
