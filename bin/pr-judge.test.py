#!/usr/bin/env python3
"""Tests for bin/pr-judge. Run: python3 bin/pr-judge.test.py

No network and no model: the gathered record and the judge's answers are
fixtures. What matters: doubt, a cut record, an unnamed or looser file and a
malformed answer never end in `clear`; a file a rule or a guard lives in is
judged with tools; a head that moved gets no verdict; the judge gets nothing of
the scorer's; each pass is a session of its own that can write nowhere.
Cost per push: under a second.
"""
import importlib.machinery
import importlib.util
import io
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader("pr_judge_cli", str(HERE / "pr-judge"))
pj = importlib.util.module_from_spec(importlib.util.spec_from_loader("pr_judge_cli", loader))
loader.exec_module(pj)

RULES = "rules/code.md"
CLEAR = {"verdict": "clear", "line": "", "unsure": "", "files": [{"path": RULES, "loose": False, "what": "a typo"}]}
HOLD = {"verdict": "hold", "line": "Guard: a fork's PR runs with the token", "unsure": "", "files": []}


def facts(**kw):
    return {"ref": "o/r#1", "repo": "o/r", "head_oid": "a" * 40, "base_oid": "b" * 40, "next": "wait", "why": "unjudged",
            "judge": ["no agent has judged it"], "governing": [RULES], "safety": [], "desk": [], "cards": [], "marks": {}, **kw}


class Settle(unittest.TestCase):
    def settle(self, full=False, f=None, **kw):
        return pj.settle({**CLEAR, **kw}, f or facts(), full)

    def test_a_clear_answers_for_every_file_where_a_rule_or_a_guard_lives(self):
        self.assertEqual(self.settle(), (["clear", "--not-looser", RULES], ""))
        for files in ([], [{"path": RULES}], [{"path": RULES, "loose": "no"}], [{"path": RULES, "loose": True}],
                      [*CLEAR["files"], {"path": "bin/x", "loose": True}], None):
            for full in (False, True):
                self.assertIsNone(self.settle(full, files=files)[0], files)
        self.assertIn("*", self.settle(True, f=facts(desk=["files unread"]))[1])

    def test_doubt_is_never_clear(self):
        said, why = self.settle(unsure="whether run.py sums the labels")
        self.assertIsNone(said)
        self.assertIn("unsure", why)
        self.assertIsNone(pj.settle({**HOLD, "unsure": "x"}, facts(), False)[0], "a doubt in the first pass settles nothing")
        self.assertEqual(self.settle(True, unsure="whether it sums")[0], ["unfinished", "find out: whether it sums"])

    def test_an_answer_prt_would_refuse_settles_nothing(self):
        for bad in ({"verdict": "ordered", "line": 'Guard: "do it" 2026-12-20'}, {"verdict": "hold", "line": "Legal: may have legal implications"},
                    {"verdict": "hold", "line": ""}, {"verdict": "unmet", "line": "flash a board"}, {"verdict": None}):
            self.assertIsNone(self.settle(True, **bad)[0], bad)
        self.assertEqual(pj.settle(HOLD, facts(), False)[0], ["hold", HOLD["line"]])


class Passes(unittest.TestCase):
    def run_judge(self, answers, unread=(), f=None, gathered="a" * 40, heads=(), **kw):
        """(the line, whether it got a verdict, [(full, session)], the verdicts logged).
        The PR touches no file that needs its own answer unless f says so;
        heads are what GitHub answers for its head, in turn."""
        answers, asked, logged, heads = iter(answers), [], [], iter(heads)

        def ask(ref, content, full, session, f):
            asked.append((full, session))
            return next(answers), 0.1
        with mock.patch.object(pj, "plan", lambda ref: f or facts(governing=[])), mock.patch.object(pj, "ask", ask), \
                mock.patch.object(pj, "handed", lambda *a: ([], list(unread), gathered)), \
                mock.patch.object(pj, "head_now", lambda ref: next(heads, "a" * 40)), \
                mock.patch.object(pj.prt, "verdict", lambda args: logged.append(args)):
            line, ok = pj.judge("o/r#1", None, **kw)
        return line, ok, asked, logged

    def test_the_second_pass_runs_only_where_the_first_may_not_decide(self):
        doubt = {**CLEAR, "unsure": "x"}
        for answers, unread, want in (([CLEAR], (), [False]), ([HOLD], (), [False]), ([doubt, HOLD], (), [False, True]),
                                      ([CLEAR], ("the later comments",), [True])):
            line, ok, asked, logged = self.run_judge(answers, unread)
            self.assertEqual([full for full, _ in asked], want)
            self.assertTrue(ok)
            (v,) = logged
            self.assertEqual(v[:2], ["o/r#1", "a" * 40])
            self.assertEqual(v[v.index("--session") + 1], asked[-1][1], "the session that judged is the one named")
        line, ok, _, logged = self.run_judge([doubt, {**CLEAR, "verdict": "maybe"}])
        self.assertEqual((ok, logged), (False, []))

    def test_a_file_a_rule_or_a_guard_lives_in_is_judged_with_tools(self):
        for kw in ({}, {"governing": [], "safety": ["hooks/q.sh"]}, {"governing": [], "desk": ["files unread"]}):
            f = facts(**kw)
            files = [{"path": p, "loose": False} for p in pj.prt.answer_for(f)]
            _, ok, asked, logged = self.run_judge([{**CLEAR, "files": files}], f=f)
            self.assertEqual(([full for full, _ in asked], ok, len(logged)), ([True], True, 1), kw)

    def test_a_head_that_moved_gets_no_verdict(self):
        here, moved = "a" * 40, "c" * 40
        for kw, passes in (({"gathered": moved}, 0), ({"heads": (moved,)}, 0), ({"heads": (here, moved)}, 1)):
            line, ok, asked, logged = self.run_judge([CLEAR], **kw)
            self.assertEqual((ok, len(asked), logged), (False, passes, []), kw)
            self.assertIn("head moved", line)

    def test_pictures_take_the_pass_that_can_open_them(self):
        f = facts(judge=["no agent has looked at its pictures"], governing=[])
        _, _, asked, logged = self.run_judge([{**CLEAR, "pictures": {"concern": True, "line": "the chart opens at night"}}], f=f)
        self.assertEqual([full for full, _ in asked], [True])
        self.assertEqual([v[2:4] for v in logged], [["clear", "--by"], ["visual-concern", "the chart opens at night"]])
        _, _, _, logged = self.run_judge([CLEAR], f=f)
        self.assertEqual(len(logged), 1, "a look it does not report is none")

    def test_a_dry_run_logs_nothing_and_a_settled_pr_costs_nothing(self):
        self.assertEqual(self.run_judge([CLEAR], dry=True)[3], [])
        self.assertEqual(self.run_judge([], f=facts(judge=[]))[2], [])
        decide = facts(judge=["1 Decide thread(s) open: answer"], marks={"four": "clear"})
        self.assertEqual(self.run_judge([], f=decide)[2], [])


class Apart(unittest.TestCase):
    def test_the_judge_is_handed_no_mark_score_or_prompt_of_the_scorers(self):
        pr = {"number": 1, "body": "see 1792645749ed71a93e", "repository": {"nameWithOwner": "o/r"}}
        row = {"head": "a" * 40, "unread": ["x"], "claim": {"label": "guard", "why": "forks run"}}
        seen = []
        with tempfile.TemporaryDirectory() as t, \
                mock.patch.object(pj.record, "gather", lambda *a: seen.append(a) or (row, pr, [{"type": "text", "text": pr["body"]}], {})), \
                mock.patch.object(pj.prt, "items_dir", lambda: Path(t)):
            (Path(t) / "1792645749ed71a93e.md").write_text("the card's text")
            content, unread, head = pj.handed("o/r#1", facts(), None)
        text = "\n".join(c["text"] for c in content)
        self.assertEqual((unread, head), (["x"], "a" * 40))
        for part in ("It reaches me, and waits for my yes", "the card's text", "guard: forks run", RULES):
            self.assertIn(part, text)
        self.assertNotIn("marked earlier scores", text)
        for full in (False, True):
            self.assertNotRegex(pj.prompt(full), r"\{\{|attention|confidence|[Ss]cor")
        self.assertIn("You cannot open anything", pj.prompt(False))
        self.assertIn("read, and only read", pj.prompt(True))

    def test_neither_pass_can_write(self):
        sent = []

        def ask(ref, content, system, what, usd, means, *rest):
            sent.append((what, means))
            return CLEAR, 0.1, 1, "m"
        with mock.patch.object(pj.record, "ask", ask), mock.patch.object(pj, "unpacked", lambda *a: None):
            for full in (False, True):
                pj.ask("o/r#1", [], full, "s-1", facts())
        (_, first), (what, second) = sent
        self.assertEqual(what, "pr-judge")
        self.assertEqual(first, ["--session-id", "s-1", "--tools", ""])
        allowed = second[second.index("--allowedTools") + 1:]
        self.assertFalse([t for t in allowed if t.startswith(("Write", "Edit", "Bash(gh api", "Bash(git", "Bash(*", "Bash:"))])

    def test_a_repo_is_unpacked_as_plain_files_in_its_own_folder(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            for name, kind in (("r-abc/a/x.py", None), ("r-abc/../../out", None), ("r-abc/link", tarfile.SYMTYPE)):
                m = tarfile.TarInfo(name)
                m.size = 0 if kind else 2
                if kind:
                    m.type, m.linkname = kind, "/etc/hosts"
                t.addfile(m, None if kind else io.BytesIO(b"ok"))
        with tempfile.TemporaryDirectory() as d, mock.patch.object(pj.record, "gh", lambda *a, **k: buf.getvalue()):
            pj.unpacked("o/r", "a" * 40, Path(d) / "head")
            self.assertEqual([str(p.relative_to(d)) for p in Path(d).rglob("*") if not p.is_dir()], ["head/a/x.py"])


if __name__ == "__main__":
    unittest.main()
