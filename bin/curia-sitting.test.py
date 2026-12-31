#!/usr/bin/env python3
# Tests for curia-sitting. Run: python3 bin/curia-sitting.test.py
#
# A throwaway state repo and session registry, never the live ones.
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
TOOL = Path(__file__).resolve().parent / "curia-sitting"
A, B = "aaaaaaaa-0000-4000-8000-000000000001", "bbbbbbbb-0000-4000-8000-000000000002"

DIGEST = """\
# Curia: widgets

- model: Fable · effort: high
- status: open

## Where this stands

<!-- a comment is not counted
## Trace
-->

Widgets are blue.

- **Size:** (none yet; then a line
  that wraps)

## The design

## Open questions

1. How many?
2. What size?
"""
NOTES = """\
# Agent notes: widgets

## Working memory

Do not ask about red.

## Trace

- older entry
"""


class Sitting(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.repo, self.reg, self.proc = self.root / "repo", self.root / "reg", self.root / "proc"
        self.dir = self.repo / "state/global/curia/widgets"
        (self.dir / "inputs").mkdir(parents=True)
        self.reg.mkdir()
        self.proc.mkdir()
        (self.dir / "digest.md").write_text(DIGEST)
        (self.dir / "agent-notes.md").write_text(NOTES)
        (self.dir / "decided.md").write_text("- pen (the user, 2026-10-15): blue.\n")
        (self.dir / "roll.md").write_text("### 20261231t105018z\n```\nhi\n```\n")
        (self.dir / "inputs/2026-10-15-lint.md").write_text("fine\n")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "start")

    def git(self, *a):
        return subprocess.run(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@t", *a],
                              check=True, capture_output=True, text=True).stdout

    def run_it(self, *a, sid=A):
        env = {**os.environ, "HOME": str(self.root), "CLAUDE_STATE_REPO": str(self.repo),
               "CLAUDE_CODE_SESSION_ID": sid, "CLAUDE_SESSIONS_DIR": str(self.reg), "CLAUDE_PROC_ROOT": str(self.proc),
               "TAKEOVER_NOTICE": str(self.root / "notice.py"),
               **{f"GIT_{w}_{k}": "t" for w in ("AUTHOR", "COMMITTER") for k in ("NAME", "EMAIL")}}
        return subprocess.run([sys.executable, TOOL, *a], env=env, cwd=self.root, capture_output=True, text=True)

    def state(self, *a, **k):
        p = self.run_it("open", "widgets", *a, **k)
        return p.returncode, p.stdout.splitlines()[0]

    def text(self, name):
        return (self.dir / name).read_text()

    def session(self, sid, status):
        """A registered session with a live process."""
        (self.proc / "77").mkdir(exist_ok=True)
        (self.proc / "77/stat").write_text("77 (claude) S " + " ".join(["0"] * 18) + " 500 0 0\n")
        now = int(time.time() * 1000)
        (self.reg / "77.json").write_text(json.dumps(
            {"pid": 77, "sessionId": sid, "procStart": "500", "status": status, "cwd": "/x",
             "updatedAt": now, "statusUpdatedAt": now}))

    def test_open_prints_the_sections_and_takes_the_sitting(self):
        p = self.run_it("open", "widgets")
        self.assertEqual(p.returncode, 0, p.stderr)
        for s in ("Widgets are blue.", "Do not ask about red.", "2. What size?", "last words: 20261231t105018z"):
            self.assertIn(s, p.stdout)
        self.assertNotIn("a comment is not counted", p.stdout)
        self.assertIn(A, self.text("LIVE"))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_last_words_are_not_the_prompt_that_opened_the_sitting(self):
        with open(self.dir / "roll.md", "a") as f:
            f.write("\n### 20261231t110000z\n```\n/curia widgets\n```\n")
        self.assertIn("last words: 20261231t105018z", self.run_it("open", "widgets").stdout)

    def test_the_newest_opening_is_the_one_counted(self):
        self.run_it("open", "widgets")
        (self.dir / "digest.md").write_text(DIGEST.replace("Widgets are blue.", "Widgets are blue and round."))
        self.run_it("open", "widgets", sid=B)
        self.run_it("close", "widgets", sid=B)
        self.assertIn("at open 14/250", self.text("digest.md"))

    def test_a_clean_close_reads_ready_once_its_notes_are_drafted(self):
        self.run_it("open", "widgets")
        self.run_it("close", "widgets")
        self.assertEqual(self.state(sid=B), (0, "drafting"))
        (self.dir / "LIVE").write_text(f"{A} 2026-01-01T00:00:00Z\n")
        (self.dir / "CLOSED").write_text(f"{A} 2026-01-01T00:01:00Z\n")
        self.assertEqual(self.state(sid=B), (0, "repair aaaaaaaa"))
        (self.dir / "LIVE").write_text(f"{A} 2026-01-01T00:00:00Z\n")
        (self.dir / "agent-notes.md").write_text(NOTES)
        self.assertEqual(self.state(sid=B), (0, "ready"))

    def test_an_uncorrected_draft_is_named(self):
        (self.dir / "digest.md").write_text(DIGEST.replace("Widgets are", "<!-- draft, uncorrected -->\nWidgets are"))
        self.assertEqual(self.state(), (0, "uncorrected"))

    def test_a_dead_unclosed_sitting_is_repaired_without_asking(self):
        (self.dir / "LIVE").write_text(f"session {A} 2026-01-01T00:00:00Z\n")
        self.assertEqual(self.state(sid=B), (0, "repair aaaaaaaa"))
        self.assertIn(B, self.text("LIVE"))

    def test_a_busy_or_waiting_sitting_is_asked_about_and_untouched(self):
        for status in ("busy", "waiting"):
            (self.dir / "LIVE").write_text(f"{A} 2026-01-01T00:00:00Z\n")
            self.session(A, status)
            self.assertEqual(self.state(sid=B), (1, "running aaaaaaaa"))
            self.assertIn(A, self.text("LIVE"))
        self.assertEqual(self.state("--take", sid=B), (0, "repair aaaaaaaa"))

    def test_an_idle_sitting_is_told_it_was_taken(self):
        (self.root / "notice.py").write_text(
            "import sys, pathlib; pathlib.Path(__file__).with_name('told').write_text(' '.join(sys.argv[1:]))")
        (self.dir / "LIVE").write_text(f"{A} 2026-01-01T00:00:00Z\n")
        self.session(A, "idle")
        (self.reg / "78.json").write_text(json.dumps(
            {"pid": 78, "sessionId": B, "procStart": "1", "status": "busy", "cwd": "/y",
             "updatedAt": int(time.time() * 1000) + 60000}))
        self.assertEqual(self.state(sid=B), (0, "repair aaaaaaaa"))
        self.assertIn(A, (self.root / "told").read_text())

    def test_resuming_ones_own_sitting_changes_nothing(self):
        self.run_it("open", "widgets")
        before = self.text("LIVE"), self.text("agent-notes.md")
        self.assertEqual(self.state(), (0, "ready"))
        self.assertEqual((self.text("LIVE"), self.text("agent-notes.md")), before)

    def test_a_note_lands_with_the_ruling_and_nothing_else(self):
        self.run_it("open", "widgets")
        (self.dir / "decided.md").write_text(self.text("decided.md") + "- pencil (the user, 2026-10-16): two.\n")
        (self.repo / "other.txt").write_text("another session's\n")
        self.assertEqual(self.run_it("note", "widgets", "leans to\ntwo").returncode, 0)
        self.assertIn("\n- leans to two\n\n## Trace", self.text("agent-notes.md"))
        self.assertEqual(self.git("status", "--porcelain").split(), ["??", "other.txt"])
        self.assertIn("Co-Authored-By: Claude", self.git("log", "-1", "--format=%B"))

    def test_only_the_holder_notes_or_closes(self):
        self.run_it("open", "widgets")
        for a in (("note", "widgets", "x"), ("close", "widgets")):
            self.assertEqual(self.run_it(*a, sid=B).returncode, 2)

    def test_close_counts_marks_closed_and_prints_the_paste_line_first(self):
        self.run_it("open", "widgets")
        p = self.run_it("close", "widgets")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.splitlines()[:2], ["/curia widgets", "Model: Fable · Effort: high"])
        self.assertIn("lint not due", p.stdout)
        self.assertIn(A, self.text("CLOSED"))
        d = self.text("digest.md")
        self.assertIn("- **Size:** open 2 · ledger 1 pen / 0 pencil / 0 unmarked", d)
        self.assertNotIn("that wraps", d)
        self.assertIn("\n## The design\n", d)
        n = self.text("agent-notes.md")
        self.assertLess(n.index("session aaaaaaaa.**"), n.index("- older entry"))
        self.assertEqual(self.git("status", "--porcelain", "--", "state/global/curia"), "")
        items = list((self.repo / "state/global/items").glob("*.md"))
        self.assertEqual(len(items), 1)
        self.assertIn("/curia widgets", items[0].read_text())

    def test_closing_twice_counts_once(self):
        self.run_it("open", "widgets")
        self.run_it("close", "widgets")
        before = self.text("agent-notes.md")
        self.assertEqual(self.run_it("close", "widgets").returncode, 0)
        self.assertEqual(self.text("agent-notes.md"), before)

    def test_lint_is_due_on_enough_lines_or_long_questions(self):
        self.run_it("open", "widgets")
        (self.dir / "decided.md").write_text("- pencil (the user, 2026-10-16): x.\n" * 20)
        self.assertIn("lint due: 20 new", self.run_it("close", "widgets").stdout)
        (self.dir / "digest.md").write_text(DIGEST + "3. " + "word " * 500 + "\n")
        self.assertIn("lint due: open questions grew", self.run_it("close", "widgets").stdout)

    def test_long_questions_lint_already_saw_do_not_call_it_again(self):
        (self.dir / "digest.md").write_text(DIGEST + "3. " + "word " * 500 + "\n")
        (self.dir / "inputs/2026-10-16-lint.md").write_text("too long, all of it ruled\n")
        self.git("add", ".")
        self.git("commit", "-qm", "lint")
        self.run_it("open", "widgets")
        self.assertIn("lint not due", self.run_it("close", "widgets").stdout)

    def test_lints_own_patch_is_not_new_work(self):
        (self.dir / "decided.md").write_text("- pencil (the user, 2026-10-16): x.\n" * 20)
        (self.dir / "digest.md").write_text(DIGEST + "3. " + "word " * 700 + "\n")
        (self.dir / "inputs/2026-10-16-lint.md").write_text("20 promotions, one trim\n")
        self.git("add", ".")
        self.git("commit", "-qm", "lint")
        (self.dir / "decided.md").write_text("- pen (lint, 2026-10-16): x.\n" * 20)
        (self.dir / "digest.md").write_text(DIGEST)
        self.git("commit", "-qam", "curia widgets: lint patch applied")
        self.run_it("open", "widgets")
        self.assertIn("lint not due", self.run_it("close", "widgets").stdout)
        (self.dir / "digest.md").write_text(DIGEST + "3. " + "word " * 600 + "\n")
        self.assertIn("lint due: open questions grew", self.run_it("close", "widgets").stdout)

    def test_an_unknown_id_writes_nothing(self):
        for cid in ("gadgets", "../curia/widgets"):
            self.assertEqual(self.run_it("open", cid).returncode, 2)
        self.assertEqual(self.git("status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
