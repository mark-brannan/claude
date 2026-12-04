#!/usr/bin/env python3
import importlib.util
import io
import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
spec = importlib.util.spec_from_file_location("gate", os.path.join(HERE, "dispatch-room-gate.py"))
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)
import memfloor  # noqa: E402


def run(event, why):
    out = io.StringIO()
    with mock.patch.object(memfloor, "refusal", return_value=why), \
            mock.patch.object(sys, "stdin", io.StringIO(json.dumps(event))), \
            mock.patch.object(sys, "stdout", out):
        gate.main()
    return json.loads(out.getvalue()) if out.getvalue() else None


def bash(cmd):
    return {"tool_name": "Bash", "tool_input": {"command": cmd}}


class GateTest(unittest.TestCase):
    def test_spawn_tools_denied_without_room(self):
        for tool in ("Agent", "Task", "Workflow"):
            d = run({"tool_name": tool, "tool_input": {}}, "no room: 1.0 GB available")
            self.assertEqual(d["hookSpecificOutput"]["permissionDecision"], "deny", tool)

    def test_spawn_tools_pass_with_room(self):
        self.assertIsNone(run({"tool_name": "Agent", "tool_input": {}}, None))

    def test_headless_claude_in_bash_denied_without_room(self):
        for cmd in ("claude -p 'hi'", "cd x && claude --model sonnet -p hi", "nohup claude --bg -n x",
                    "echo hi | claude --print", "cd x\nclaude -p hi", "/usr/local/bin/claude -p hi",
                    "FOO=1 claude -p hi", "env FOO=1 claude -p hi", "timeout 60 nohup claude --bg -n x",
                    "for f in x; do claude -p \"$f\"; done", "echo `claude -p hi`",
                    "\"$HOME/.local/bin/claude\" -p hi", "bash -c \"claude -p hi\"", "sh -c 'claude --bg -n x'",
                    "ls | xargs claude -p", "claude \\\n  -p x", "claude --model opus \\\n  -p x",
                    "claude --append-system-prompt \"a b; c\" -p x", "xargs -I{} claude -p {}",
                    "xargs -n1 claude -p", "timeout -k 5 300 claude -p x", "env -u X claude -p x",
                    "bash -lc 'claude -p x'", "if claude -p x; then :; fi", "while claude -p x; do :; done",
                    "{ claude -p x; }", "! claude -p x", "time claude -p x", "sudo claude -p x",
                    "FOO=\"a b\" claude -p x", "claude -cp x", "claude --print=json x", "claude 2>/dev/null -p x",
                    "</dev/null claude -p x", ">log claude --bg", "claude -p x &>/dev/null",
                    "echo \"<<EOF\"\nclaude -p x", "cat <<<\"EOF\"\nclaude -p x\nEOF",
                    "echo 'open quote\nclaude -p x", "cat <<EOF\nbody\nEOF\nclaude -p x",
                    "true # c\nclaude -p x", "cat <(claude -p x)", "diff >(claude --bg) y",
                    "cat <<EOF\n\"\nEOF\nclaude -p x\n\"",
                    "cat <<EOF\nclaude -p x\nEOF", "cat <<EOF\n\"\nEOF\nclaude '-p' x\n\"",
                    "cat <<EOF\n\"\nEOF\ncl\\aude -p x\n\""):  # a heredoc fails closed: the cost of the line above
            self.assertIsNotNone(run(bash(cmd), "no room"), cmd)

    def test_other_bash_passes_without_room(self):
        for cmd in ("git status", "claude --version", "grep 'claude -p' bin/grind", "ls ~/.claude -p",
                    "echo claude -p", "mkdir -p ~/.claude", "claude-foo -p", "git commit -m \"x\nclaude -p y\"",
                    "echo \"a | claude -p\"", "claude --bg-color",
                    "claude mcp add foo -- npx -p x"):
            self.assertIsNone(run(bash(cmd), "no room"), cmd)

    def test_other_tools_pass(self):
        self.assertIsNone(run({"tool_name": "Read", "tool_input": {}}, "no room"))


if __name__ == "__main__":
    unittest.main()
