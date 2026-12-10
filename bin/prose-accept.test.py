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


class RepoFeaturesTest(unittest.TestCase):
    """Every shipped prose/*.feature parses, so a slip in one fails the suite."""

    ROOT = Path(__file__).resolve().parent.parent

    def test_every_feature_file_parses(self):
        files = sorted((self.ROOT / "prose").glob("*.feature"))
        self.assertTrue(files, "no prose/*.feature found")
        for f in files:
            with self.subTest(feature=f.name):
                scs = pa.parse_feature(f.read_text(encoding="utf-8"), f.name)
                self.assertTrue(scs)
                for sc in scs:
                    self.assertTrue(sc["situation"] and sc["question"] and sc["label"], sc["id"])

    def test_unclosed_docstring_under_then_is_refused(self):
        text = 'Feature: f\n  Scenario: x\n    Given a\n    When b\n    Then c\n      """\n      exact words\n'
        with self.assertRaises(ValueError):
            pa.parse_feature(text)

    def test_a_deleted_docstring_mark_is_caught(self):
        for f in sorted((self.ROOT / "prose").glob("*.feature")):
            lines = f.read_text(encoding="utf-8").splitlines()
            marks = [i for i, l in enumerate(lines) if l.strip() == '"""']
            for i in marks:
                with self.subTest(feature=f.name, line=i + 1):
                    broken = "\n".join(lines[:i] + lines[i + 1:])
                    with self.assertRaises(ValueError):
                        pa.parse_feature(broken, f.name)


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
        self.state = r / "state-repo"  # the cost rows land here, never in the real state repo
        (self.state / ".git").mkdir(parents=True)
        os.environ["CLAUDE_STATE_REPO"] = str(self.state)
        self.repo = str(r)

    def tearDown(self):
        os.environ.pop("PROSE_ACCEPT_CLAUDE", None)
        os.environ.pop("CLAUDE_STATE_REPO", None)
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
        self.assertRegex(out, r"s1\s+haiku\s+0/1\s+1/1\s+draft, unscored")
        self.assertIn("FAIL  s2 before haiku", out)

    def test_each_run_is_a_headless_run_row(self):
        self.run_main("--runs", "2", "--ref", "before", "--ref", "WORKTREE")
        log = self.state / "state" / "global" / "metrics" / "headless-runs" / "prose-accept.jsonl"
        rows = [json.loads(l) for l in log.read_text().splitlines()]
        self.assertEqual(len(rows), 4)
        self.assertEqual({r["what"] for r in rows}, {"prose-accept"})
        self.assertEqual({(r["ref"], r["outcome"]) for r in rows}, {("before", "fail"), ("WORKTREE", "pass")})
        self.assertAlmostEqual(sum(r["total_cost_usd"] for r in rows), 0.044)
        self.assertEqual(rows[0]["scenario"], "s2")
        self.assertEqual(rows[0]["model"], "haiku")

    def test_missing_claude_is_an_error_row_not_a_traceback(self):
        for bad in (str(Path(self.repo) / "no-such-claude"), str(Path(self.repo) / "CLAUDE.md")):  # absent; not executable
            os.environ["PROSE_ACCEPT_CLAUDE"] = bad
            code, out = self.run_main("--runs", "1")
            self.assertEqual(code, 0)
            self.assertIn("(1 err)", out)
            self.assertRegex(out, r"error\s+s2 WORKTREE haiku: subject .*(No such file|Permission denied)")

    def test_is_error_carries_the_cli_reason(self):
        fake = Path(self.repo) / "fake-claude"
        fake.write_text('#!/usr/bin/env python3\nimport json\n'
                        'print(json.dumps({"is_error": True, "result": "budget spent", "total_cost_usd": 0}))\n')
        code, out = self.run_main("--runs", "1")
        self.assertEqual(code, 0)
        self.assertIn("subject is_error: budget spent", out)

    def test_no_scenario_is_exit_2(self):
        code, _ = self.run_main("--scenario", "nope")
        self.assertEqual(code, 2)

    def test_bad_ref_is_exit_2(self):
        code, _ = self.run_main("--ref", "no-such-ref")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
