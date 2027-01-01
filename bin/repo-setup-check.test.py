#!/usr/bin/env python3
"""Tests for repo-setup-check: what counts as a gap, and what the printed commands do."""
import importlib.machinery
import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.realpath(__file__))
loader = importlib.machinery.SourceFileLoader("rsc", os.path.join(HERE, "repo-setup-check"))
rsc = importlib.util.module_from_spec(importlib.util.spec_from_loader("rsc", loader))
loader.exec_module(rsc)

LABELS = rsc.standard_labels()


def caller(name):
    return f"jobs:\n  x:\n    uses: mark-brannan/.github/.github/workflows/{name}.yml@main\n"


def complete():
    rules = [dict(rsc.RULE_JSON.get(r, {"type": r}), ruleset_id=7) for r in rsc.RULES]
    for r in rules:
        if r["type"] == "required_status_checks":
            r["parameters"] = {"required_status_checks": [{"context": c} for c in rsc.CONTEXTS]}
        if r["type"] == "pull_request":
            r["parameters"] = {f: True for f in rsc.PR_FLAGS}
    workflows = {f"{n}.yml": caller(n) for n in rsc.CALLERS + ("coverage",)}
    workflows["conflict-sweep.yml"] += "on:\n  push:\n    branches: ['**', '!mergify/**']\n"
    return {
        "private": False, "description": "d", "delete_branch": True,
        "root": [".mergify.yml", "AGENTS.md", "CLAUDE.md", "LICENSE", "SECURITY.md"],
        "dotgithub": ["dependabot.yml"], "dotclaude": [], "workflows": workflows,
        "labels": list(LABELS), "has_tests": True, "rules": rules, "codeql": "configured",
        "security": {k: {"status": "enabled"} for k in rsc.SECURITY},
        "secrets": ["CLAUDE_CODE_OAUTH_TOKEN", "AGENT_BOT_APP_ID", "AGENT_BOT_PRIVATE_KEY"],
    }


def found(facts, vended=("r",)):
    return [r["gap"] for r in rsc.gaps("r", facts, list(vended), LABELS)]


class Gaps(unittest.TestCase):
    def test_complete_repo_has_none(self):
        self.assertEqual(found(complete()), [])

    def test_not_listed(self):
        self.assertEqual(found(complete(), vended=()), ["not on the vended list"])

    def test_commented_out_caller_is_no_caller(self):
        facts = complete()
        facts["workflows"]["pr-title.yml"] = "# " + caller("pr-title").replace("\n", "\n# ")
        self.assertEqual(found(facts), ["no caller of pr-title.yml"])

    def test_sweep_on_main_only(self):
        facts = complete()
        facts["workflows"]["conflict-sweep.yml"] = caller("conflict-sweep") + "on:\n  push:\n    branches: [main]\n"
        self.assertEqual(found(facts), ["conflict-sweep.yml: does not sweep every branch"])

    def test_unreadable_is_unknown_not_fine(self):
        facts = complete()
        facts.update(codeql=None, secrets=None, security=None)
        rows = rsc.gaps("r", facts, ["r"], LABELS)
        self.assertEqual([r["kind"] for r in rows], ["unknown"] * 3)

    def test_no_ruleset_is_one_row_with_a_create_command(self):
        facts = complete()
        facts["rules"] = []
        rows = rsc.gaps("r", facts, ["r"], LABELS)
        self.assertEqual([r["gap"] for r in rows], ["no branch ruleset"])
        self.assertIn("-X POST repos/mark-brannan/r/rulesets", rows[0]["fix"])

    def test_private_repo_needs_no_workflows_or_paid_scanning(self):
        facts = complete()
        paid = ("required_status_checks", "code_scanning", "code_quality")
        facts.update(private=True, workflows={}, secrets=[], codeql="not-configured", security=None,
                     rules=[r for r in facts["rules"] if r["type"] not in paid])
        self.assertEqual(found(facts), [])
        facts["rules"] = None  # a free-plan private repo cannot have one
        self.assertEqual(found(facts), [])
        facts["rules"] = []
        self.assertNotIn("-X POST", rsc.gaps("r", facts, ["r"], LABELS)[0]["fix"])

    def test_coverage_is_a_gap_only_where_there_is_something_to_cover(self):
        facts = complete()
        del facts["workflows"]["coverage.yml"]
        gap = ["no caller of coverage.yml"]
        self.assertEqual(found(facts), gap)
        self.assertEqual(rsc.gaps("ampacity", facts, ["ampacity"], LABELS), [])
        facts["has_tests"] = False
        self.assertEqual(found(facts), [])
        facts["workflows"]["ci.yml"] = "run: cargo llvm-cov --cobertura\n"
        self.assertEqual(found(facts), gap)

    def test_a_caller_switched_off_is_no_gap(self):
        facts = complete()
        facts["workflows"]["coverage.yml"] = caller("coverage") + "    if: false\n"
        self.assertEqual(found(facts), [])

    def test_a_tree_nobody_could_read_is_unknown(self):
        facts = complete()
        del facts["workflows"]["coverage.yml"]
        facts["has_tests"] = rsc.has_tests(None)
        self.assertEqual([r["kind"] for r in rsc.gaps("r", facts, ["r"], LABELS)], ["unknown"])

    def test_what_is_a_test_file(self):
        def has(path, truncated=False):
            return rsc.has_tests({"truncated": truncated, "tree": [{"type": "blob", "path": path}]})
        for path in ("signalk/test/pair.test.js", "src/a.spec.tsx", "bin/x.test.py", "test_x.py", "pkg/x_test.go",
                     "tests/harness.py"):
            self.assertIs(has(path), True, path)
        for path in (".github/workflows/test.yml", "test/data.json", "a.test.sh", "src/latest.py", "src/contest/a.py"):
            self.assertIs(has(path), False, path)
        self.assertIsNone(has("src/a.py", truncated=True))

    def test_security_policy(self):
        facts = complete()
        facts["root"].remove("SECURITY.md")
        self.assertEqual(found(facts), ["no SECURITY.md"])
        facts["dotgithub"].append("SECURITY.md")
        self.assertEqual(found(facts), [])

    def test_labels_come_from_the_label_script(self):
        self.assertIn("ready", LABELS)
        facts = complete()
        facts["labels"].remove("ready")
        self.assertEqual(found(facts), ["labels missing: ready"])


@unittest.skipUnless(shutil.which("jq"), "jq not installed")
class RulesetCommand(unittest.TestCase):
    def test_adds_what_is_missing_and_removes_nothing(self):
        facts = complete()
        facts["rules"] = [r for r in facts["rules"] if r["type"] != "code_scanning"]
        for r in facts["rules"]:
            if r["type"] == "required_status_checks":
                del r["parameters"]["required_status_checks"][1:]
        facts["rules"].append({"type": "code_coverage", "ruleset_id": 7,
                               "parameters": {"minimum_coverage": None, "max_coverage_drop": 5}})
        rows = rsc.gaps("r", facts, ["r"], LABELS)
        commands = {r["fix"] for r in rows}
        self.assertEqual(len(commands), 1)
        words = shlex.split(commands.pop())
        program = words[words.index("-c") + 1]
        ruleset = {"name": "n", "rules": facts["rules"], "id": 7}
        out = json.loads(subprocess.run(["jq", "-c", program], input=json.dumps(ruleset),
                                        capture_output=True, text=True, check=True).stdout)
        by_type = {r["type"]: r for r in out["rules"]}
        self.assertLessEqual({r["type"] for r in facts["rules"]}, set(by_type))
        self.assertIn("code_scanning", by_type)
        # GitHub refuses a null threshold (422) and takes one left out.
        self.assertEqual(by_type["code_coverage"]["parameters"], {"max_coverage_drop": 5})
        contexts = by_type["required_status_checks"]["parameters"]["required_status_checks"]
        self.assertEqual([c["context"] for c in contexts], list(rsc.CONTEXTS))


if __name__ == "__main__":
    unittest.main()
