#!/usr/bin/env python3
# Tests for gh-api-ruleset-allow.py. Run: python3 hooks/gh-api-ruleset-allow.test.py
#
# Cost per push: well under a second, a step in CI's Python test suites.
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HOOK = Path(__file__).resolve().parent / "gh-api-ruleset-allow.py"


def run(payload):
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    p = subprocess.run([sys.executable, str(HOOK)], input=raw, capture_output=True, text=True, timeout=30)
    return p.returncode, p.stdout


def bash(command):
    return {"tool_name": "Bash", "tool_input": {"command": command}}


def allowed(command):
    rc, out = run(bash(command))
    return rc == 0 and bool(out) and json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "allow"


class GhApiRulesetAllowTest(unittest.TestCase):
    def test_ruleset_and_default_setup_calls_are_allowed(self):
        for cmd in [
            "gh api --method POST repos/mark-brannan/claude/rulesets --input body.json",
            "gh api -X PUT repos/mark-brannan/claude/code-scanning/default-setup --input=body.json --silent",
            "gh api --method=PATCH repos/mark-brannan/x.y/code-scanning/default-setup -f state=configured",
            "gh api --method PUT repos/mark-brannan/x/code-scanning/default-setup -f state=configured",
            "gh api repos/mark-brannan/claude/rulesets --method POST --input body.json",
        ]:
            with self.subTest(cmd=cmd):
                self.assertTrue(allowed(cmd))

    def test_the_review_threads_overmatches_fall_through(self):
        for cmd in [
            # a field value carrying the path: other endpoints
            "gh api --method PUT repos/mark-brannan/claude/pulls/622/merge -f commit_title=x/rulesets",
            "gh api --method PUT repos/mark-brannan/x/collaborators/someone -f n=/rulesets",
            "gh api --method PATCH repos/mark-brannan/x -f visibility=public -f n=/code-scanning/default-setup",
            "gh api --method POST repos/mark-brannan/x/hooks -F url=y -f n=/rulesets",
            # a second method flag, however spelled
            "gh api --method PUT repos/mark-brannan/x/code-scanning/default-setup -X DELETE",
            "gh api --method PUT repos/mark-brannan/x/code-scanning/default-setup -iX DELETE",
            "gh api --method PUT repos/mark-brannan/x/code-scanning/default-setup -iXDELETE",
            "gh api --method PUT repos/mark-brannan/x/code-scanning/default-setup \"-X\" DELETE",
            "gh api --method PUT repos/mark-brannan/x/code-scanning/default-setup --method=DELETE",
        ]:
            with self.subTest(cmd=cmd):
                self.assertFalse(allowed(cmd))

    def test_fields_that_read_a_local_file_fall_through(self):
        for cmd in (
            "gh api -X POST repos/mark-brannan/x/rulesets -F name=@secret",
            "gh api -X POST repos/mark-brannan/x/rulesets --field name=@/etc/passwd",
            "gh api -X POST repos/mark-brannan/x/rulesets --field=name=@-",
        ):
            with self.subTest(cmd=cmd):
                self.assertFalse(allowed(cmd))
        self.assertTrue(allowed("gh api -X POST repos/mark-brannan/x/rulesets -F enforcement=active"))

    def test_other_shapes_fall_through(self):
        for cmd in [
            # updating a ruleset can disable main's protection: the classifier's call
            "gh api --method PUT repos/mark-brannan/claude/rulesets/42 --input body.json",
            "gh api -X PUT repos/mark-brannan/claude/rulesets/42 --input=body.json --silent",
            "gh api --method DELETE repos/mark-brannan/x/rulesets/42",
            "gh api --method PUT repos/mark-brannan/x/rulesets",
            "gh api --method POST repos/mark-brannan/x/rulesets/42",
            "gh api --method PUT repos/someone-else/x/code-scanning/default-setup",
            "gh api --method PUT repos/mark-brannan/x/y/code-scanning/default-setup",
            "gh api --method PUT repos/mark-brannan/x/code-scanning/default-setup --hostname evil.example",
            "gh api --method PUT repos/mark-brannan/x/code-scanning/default-setup -H X-HTTP-Method-Override:DELETE",
            "gh api --method PUT repos/mark-brannan/x/code-scanning/default-setup repos/mark-brannan/x",
            "gh api repos/mark-brannan/x/rulesets --input body.json",
            "gh api --method PUT repos/mark-brannan/x/code-scanning/default-setup; gh pr merge 1",
            "gh api --method PUT repos/mark-brannan/x/code-scanning/default-setup && rm -rf x",
            "gh api --method PUT repos/mark-brannan/x/code-scanning/default-setup --input $(mktemp)",
            "gh api --method PUT repos/mark-brannan/x/code-scanning/default-setup --input",
            "gh api --method PUT 'repos/mark-brannan/x/code-scanning/default-setup",
            "echo gh api --method PUT repos/mark-brannan/x/code-scanning/default-setup",
        ]:
            with self.subTest(cmd=cmd):
                self.assertFalse(allowed(cmd))

    def test_missing_or_odd_input_falls_through(self):
        for payload in [{}, {"tool_input": {}}, {"tool_input": None}, {"tool_input": "x"},
                        {"tool_input": {"command": 1}}, "", "not json", "[]"]:
            with self.subTest(payload=payload):
                self.assertEqual(run(payload), (0, ""))


if __name__ == "__main__":
    unittest.main()
