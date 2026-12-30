#!/usr/bin/env python3
# Tests for arete-corpus. Run: python3 bin/arete-corpus.test.py
# A made-up corpus, a made-up repo for the skill, and a fake claude in place of
# the model, so no call leaves the machine.
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
TOOL = Path(__file__).resolve().parent / "arete-corpus"
MODEL = "claude-sonnet-5-5"

# Keeps what it was handed and where; answers as FAKE_END says to change it.
CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys, uuid
if "--version" in sys.argv:
    print(os.environ.get("FAKE_VERSION", "9.9.9 (Claude Code)"))
    sys.exit(0)
seen = {"argv": sys.argv[1:], "in": sys.stdin.read(), "cwd": os.getcwd(), "files": os.listdir("."), "env": dict(os.environ)}
open(os.environ["FAKE_DIR"] + "/" + uuid.uuid4().hex, "w").write(json.dumps(seen))
model = sys.argv[sys.argv.index("--model") + 1]
end = {"type": "result", "subtype": "success", "is_error": False, "result": "Delta: yes", "stop_reason": "end_turn",
       "total_cost_usd": 0.25, "usage": {"output_tokens": 5}, "modelUsage": {model: {}}}
print(json.dumps({**end, **json.loads(os.environ.get("FAKE_END", "{}"))}))
'''

# The corpus's own blind.py does more; this keeps its command line and its promise.
BLIND = r'''
import os, secrets, sys
item, version, root = sys.argv[1:4]
text = open(os.path.join(item, version + ".md")).read().split("\n---\n", 1)[1]
d = os.path.join(root, secrets.token_hex(6))
os.makedirs(d)
open(os.path.join(d, "document.md"), "w").write(text)
print(os.path.join(d, "document.md"))
'''

ORDERS = "# Orders\n\n## What this is for\n\nA good life.\n\n## How we work\n\nSECRET REST\n"


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


class AreteCorpusTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        self.corpus, self.repo, self.calls = (self.dir / n for n in ("corpus", "repo", "calls"))
        self.calls.mkdir()
        self.corpus.mkdir()
        (self.corpus / "blind.py").write_text(BLIND)
        for item in ("A-01-smoke", "A-02-lead", "B-01-belt"):
            d = self.corpus / "items" / item
            d.mkdir(parents=True)
            for version in ("named", "redacted"):
                (d / f"{version}.md").write_text(f"# {item}\n\n---\n\nThe {version} text of {item[5:]}.\n")
            (d / "truth.md").write_text("THE ANSWER\n")
        (self.repo / "skills" / "arete-check").mkdir(parents=True)
        self.skill = self.repo / "skills" / "arete-check" / "SKILL.md"
        self.skill.write_text("Step 2: assess it.\n")
        (self.repo / "skills" / "arete-check" / "areas.md").write_text("01. flourishing\n")
        (self.repo / "CLAUDE.md").write_text(ORDERS)
        git(self.dir, "init", "-q", str(self.repo))
        self.commit("first")
        self.claude = self.dir / "claude"
        self.claude.write_text(CLAUDE)
        self.claude.chmod(0o755)
        (self.dir / "home").mkdir()

    def commit(self, said):
        git(self.repo, "add", "skills", "CLAUDE.md")
        git(self.repo, "commit", "-q", "-m", said)

    def run_tool(self, *args, end=None, out=None, **env):
        p = subprocess.run(
            [sys.executable, str(TOOL), "--corpus", str(self.corpus), "-C", str(self.repo),
             *(["--out", str(self.dir / out)] if out else []), *args],
            capture_output=True, text=True,
            env={"PATH": os.environ["PATH"], "HOME": str(self.dir / "home"), "ARETE_CORPUS_CLAUDE": str(self.claude),
                 "FAKE_DIR": str(self.calls), "FAKE_END": json.dumps(end or {}), **env})
        self.assertNotIn("Traceback", p.stderr)
        return p

    def handed(self):
        return [json.loads(f.read_text()) for f in self.calls.iterdir()]

    def rows(self, out):
        return [json.loads(ln) for ln in (self.dir / out / "reads.jsonl").read_text().splitlines()]

    def pin(self, *args, **env):
        p = self.run_tool("--dry-run", "A-01", *args, **env)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout

    def test_two_runs_of_the_same_items_have_the_same_input_hashes(self):
        for out in ("one", "two"):
            self.assertEqual(self.run_tool("A-01", "B-01", out=out).returncode, 0)
        one, two = ({(r["item"], r["version"]): r["input"] for r in self.rows(o)} for o in ("one", "two"))
        self.assertEqual(one, two)
        self.assertEqual(len(set(one.values())), 4)
        self.assertEqual((self.dir / "one" / "instructions.md").read_text(), (self.dir / "two" / "instructions.md").read_text())

    def test_the_hash_is_of_what_was_sent(self):
        self.run_tool("A-01", "--times", "2", "--version", "named", out="o")
        a, b = self.handed()
        # Claude Code tells the reader its folder, so that is part of what was sent.
        self.assertEqual(json.loads((self.dir / "o" / "run.json").read_text())["folder"], a["cwd"])
        self.assertEqual((a["argv"], a["in"], a["cwd"]), (b["argv"], b["in"], b["cwd"]))
        self.assertEqual(a["argv"][a["argv"].index("--system-prompt") + 1], (self.dir / "o" / "instructions.md").read_text())

    def test_no_truth_file_is_read(self):
        with_truth = self.run_tool("--all", out="with").stdout
        for truth in self.corpus.glob("items/*/truth.md"):
            truth.unlink()
        without = self.run_tool("--all", out="without")
        self.assertEqual(without.returncode, 0, without.stderr)
        self.assertEqual(with_truth.splitlines()[0], without.stdout.splitlines()[0])
        self.assertEqual({r["input"] for r in self.rows("with")}, {r["input"] for r in self.rows("without")})
        self.assertNotIn("THE ANSWER", json.dumps(self.handed()))

    def test_a_reader_has_no_tool_no_setting_and_an_empty_folder(self):
        self.run_tool("A-01", out="o")
        for call in self.handed():
            argv = call["argv"]
            self.assertEqual(argv[argv.index("--tools") + 1], "")
            self.assertEqual(argv[argv.index("--setting-sources") + 1], "")
            self.assertIn("--strict-mcp-config", argv)
            self.assertEqual(call["files"], [])

    def test_a_reader_is_not_told_which_item_it_has(self):
        self.run_tool("A-01", out="o")
        for call in self.handed():
            self.assertNotIn("A-01", json.dumps([call["argv"], call["in"]]))

    def test_the_callers_shell_cannot_change_a_read(self):
        self.run_tool("A-01", out="o", MAX_THINKING_TOKENS="0", CLAUDE_CODE_EFFORT_LEVEL="low")
        for call in self.handed():
            self.assertNotIn("MAX_THINKING_TOKENS", call["env"])
            self.assertNotIn("CLAUDE_CODE_EFFORT_LEVEL", call["env"])

    def test_only_the_purpose_section_of_the_orders_is_handed_over(self):
        self.run_tool("A-01", out="o")
        told = (self.dir / "o" / "instructions.md").read_text()
        self.assertIn("A good life.", told)
        self.assertNotIn("SECRET REST", told)

    def test_an_edit_not_committed_does_not_reach_a_reader(self):
        before = self.pin()
        self.skill.write_text("Step 2: something else.\n")
        self.assertEqual(self.pin(), before)

    def test_what_changes_a_read_changes_the_hash(self):
        before = self.pin().splitlines()[1:]
        for args, env in ((("--effort", "high"), {}), (("--model", "claude-opus-5-6"), {}), ((), {"FAKE_VERSION": "10"})):
            self.assertNotEqual(self.pin(*args, **env).splitlines()[1:], before, (args, env))
        self.skill.write_text("Step 2: something else.\n")
        self.commit("reworded")
        self.assertNotEqual(self.pin().splitlines()[1:], before)
        self.assertEqual(self.pin("--ref", "HEAD~1").splitlines()[1:], before)

    def test_a_commit_that_leaves_the_texts_alone_keeps_the_hash(self):
        before = self.pin().splitlines()[1:]
        (self.repo / "CLAUDE.md").write_text(ORDERS + "\nMore.\n")
        self.commit("another section")
        self.assertEqual(self.pin().splitlines()[1:], before)

    def test_an_alias_is_not_a_pin(self):
        p = self.run_tool("A-01", "--model", "sonnet", out="o")
        self.assertEqual(p.returncode, 2)
        self.assertIn("not a full model id", p.stderr)

    def test_a_read_that_did_not_come_from_the_pinned_reader_is_no_brief(self):
        for n, (end, why) in enumerate((
                ({"modelUsage": {"claude-other-1": {}}}, "answered by claude-other-1"),
                ({"stop_reason": "max_tokens"}, "cut short: max_tokens"),
                ({"stop_reason": "refusal"}, "refusal"),
                ({"is_error": True, "subtype": "error_max_budget_usd"}, "error_max_budget_usd"),
                ({"is_error": True, "result": "API Error: 400"}, "error: API Error: 400"),
                ({"result": ""}, "an empty answer"))):
            with self.subTest(why):
                p = self.run_tool("A-01", "--version", "named", end=end, out=f"o{n}")
                self.assertEqual(p.returncode, 1)
                self.assertIn(why, p.stdout)
                self.assertEqual(list((self.dir / f"o{n}").glob("A-01*")), [])
                self.assertTrue(self.rows(f"o{n}")[0]["outcome"].startswith(why))

    def test_the_run_goes_to_its_own_folder_and_never_among_the_truth_files(self):
        before = sorted(self.corpus.glob("items/**/*"))
        self.assertEqual(self.run_tool("A-01").returncode, 0)
        (run,) = (self.corpus / "runs").iterdir()
        self.assertEqual(sorted(f.name for f in run.iterdir()),
                         ["A-01-smoke.named.1.md", "A-01-smoke.redacted.1.md", "instructions.md", "reads.jsonl", "run.json"])
        self.assertEqual(sorted(self.corpus.glob("items/**/*")), before)
        p = self.run_tool("A-01", "--out", str(self.corpus / "items" / "A-01-smoke" / "run"))
        self.assertEqual(p.returncode, 2)
        self.assertIn("kept apart", p.stderr)
        self.assertEqual(self.run_tool("A-01", "--out", str(run)).returncode, 2)

    def test_a_brief_carries_the_corpus_header(self):
        self.run_tool("A-01", "--version", "named", out="o")
        brief = (self.dir / "o" / "A-01-smoke.named.1.md").read_text()
        self.assertIn(f"- Reader: {MODEL}, effort medium\n", brief)
        self.assertIn("- Item: items/A-01-smoke/named.md\n- Version: named\n", brief)
        self.assertTrue(brief.endswith("\n\nDelta: yes\n"))

    def test_no_read_starts_that_the_runs_money_would_not_cover(self):
        # A read may cost $1 and costs $0.25: after three, the $0.85 left would not cover a fourth.
        p = self.run_tool("--all", "--max-usd", "1.6", out="o")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(len(self.rows("o")), 3)
        self.assertEqual(p.stdout.count("money would not cover it"), 3)

    def test_each_read_is_a_cost_row(self):
        self.run_tool("A-01", out="o")
        rows = [json.loads(ln) for ln in
                (self.dir / "home/.claude/state/global/metrics/headless-runs/arete-corpus.jsonl").read_text().splitlines()]
        self.assertEqual([(r["what"], r["model"], r["total_cost_usd"], r["outcome"]) for r in rows],
                         [("arete-corpus", MODEL, 0.25, "success")] * 2)

    def test_the_items_are_said(self):
        self.assertEqual(self.run_tool().returncode, 2)
        self.assertEqual(self.run_tool("--all", "A-01").returncode, 2)
        self.assertIn("A-0 names A-01-smoke and A-02-lead", self.run_tool("A-0").stderr)
        self.assertIn("Z-9 names no item", self.run_tool("Z-9").stderr)
        self.assertEqual(self.handed(), [])


if __name__ == "__main__":
    unittest.main()
