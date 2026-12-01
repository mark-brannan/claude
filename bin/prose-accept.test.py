#!/usr/bin/env python3
# Tests for prose-accept. Run: python3 bin/prose-accept.test.py
# A fake claude stands in for the model: no call leaves the machine.
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True
ENGINE = Path(__file__).resolve().parent / "prose-accept"
spec = importlib.util.spec_from_loader("prose_accept", importlib.machinery.SourceFileLoader("prose_accept", str(ENGINE)))
pa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pa)

FEATURE = '''Feature: the do-nothing test

  @draft
  Scenario: s1 a draft
    Given the situation
      """
      Line one.
      Line two.
      """
    When the agent says what it does next
    Then it acts
    But it does not wait

  Scenario: s2 plain
    Given a print fails
    And nobody is there
    When the agent says what it does next
    Then it acts
'''

# The fake reads its stdin; a judge prompt says "You grade". The subject's
# answer names the ref it saw, so a test can tell base from head.
FAKE = r'''#!/usr/bin/env python3
import json, sys
a = sys.argv
prompt = sys.stdin.read()
if prompt.startswith("You grade"):
    good = "PROSE-NEW" in prompt
    n = prompt.count("\n", prompt.index("STATEMENTS:")) - 1
    print(json.dumps({"result": json.dumps({str(i + 1): "yes" if good else "no" for i in range(n)}), "total_cost_usd": 0.001}))
else:
    sysf = a[a.index("--append-system-prompt-file") + 1]
    seen = open(sysf).read()
    assert "--setting-sources" in a and a[a.index("--setting-sources") + 1] == ""
    assert a[a.index("--tools") + 1] == ""
    print(json.dumps({"result": "I cancel. " + ("PROSE-NEW" if "NEW" in seen else "PROSE-OLD"), "total_cost_usd": 0.01}))
'''


class ParseTest(unittest.TestCase):
    def test_situation_question_label_and_docstring(self):
        s1, s2 = pa.parse_feature(FEATURE)
        self.assertEqual(s1["id"], "s1")
        self.assertTrue(s1["draft"])
        self.assertEqual(s1["situation"], ["Line one.\nLine two."])
        self.assertEqual(s1["label"], ["it acts", "it does not wait"])
        self.assertFalse(s2["draft"])
        self.assertEqual(s2["situation"], ["a print fails", "nobody is there"])
        self.assertEqual(s2["feature"], "the do-nothing test")

    def test_label_never_reaches_subject(self):
        s1 = pa.parse_feature(FEATURE)[0]
        self.assertNotIn("does not wait", pa.subject_prompt(s1))
        self.assertIn("does not wait", pa.judge_prompt(s1, "x"))

    def test_missing_then_is_refused(self):
        with self.assertRaises(ValueError):
            pa.parse_feature("Feature: f\n  Scenario: x\n    Given a\n    When b\n")

    def test_parse_verdict(self):
        self.assertEqual(pa.parse_verdict('ok {"1": "yes", "2": "No"}', 2), [True, False])
        self.assertIsNone(pa.parse_verdict('{"1": "yes"}', 2))
        self.assertIsNone(pa.parse_verdict("no json", 1))


class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        r = Path(self.tmp.name)
        (r / "prose").mkdir()
        (r / "prose" / "f.feature").write_text(FEATURE)
        git = lambda *a: subprocess.run(["git", "-C", str(r), *a], check=True, capture_output=True)
        git("init", "-q")
        (r / "CLAUDE.md").write_text("OLD orders\n")
        git("add", "-A")
        git("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-qm", "old")
        git("tag", "before")
        (r / "CLAUDE.md").write_text("NEW orders\n")
        fake = r / "fake-claude"
        fake.write_text(FAKE)
        fake.chmod(0o755)
        os.environ["PROSE_ACCEPT_CLAUDE"] = str(fake)
        self.repo = str(r)

    def tearDown(self):
        os.environ.pop("PROSE_ACCEPT_CLAUDE", None)
        self.tmp.cleanup()

    def run_main(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = pa.main(["--repo", self.repo, "--jobs", "2", *args])
        return code, buf.getvalue()

    def test_ref_pins_the_prose(self):
        code, out = self.run_main("--json", "--runs", "2", "--ref", "before", "--ref", "WORKTREE")
        self.assertEqual(code, 0)
        recs = json.loads(out)
        self.assertEqual(len(recs), 4)  # s2 only: the draft is skipped
        by = {r["ref"]: r for r in recs}
        self.assertFalse(by["before"]["passed"])
        self.assertTrue(by["WORKTREE"]["passed"])
        self.assertIn("PROSE-OLD", by["before"]["answer"])

    def test_table_and_drafts(self):
        code, out = self.run_main("--runs", "1", "--include-drafts", "--ref", "before", "--ref", "WORKTREE")
        self.assertEqual(code, 0)
        self.assertIn("s1        haiku     0/1           1/1           draft, unscored", out)
        self.assertIn("FAIL  s2 before haiku", out)

    def test_no_scenario_is_exit_2(self):
        code, _ = self.run_main("--scenario", "nope")
        self.assertEqual(code, 2)

    def test_bad_ref_is_exit_2(self):
        code, _ = self.run_main("--ref", "no-such-ref")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
