#!/usr/bin/env python3
"""Tests for lib/agora_page.py, the marks the board page takes on a card.
Run: python3 lib/agora_page.test.py

A scratch state repo with a bare origin, the real bin/work-item on it, and a
stand-in for confer-start; a server on a free port takes real POSTs. No
network beyond 127.0.0.1. Cost per push: about ten seconds.
"""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import agora_page as ap  # noqa: E402
import board_page as bp  # noqa: E402

AGENT = "aaaaaaaa-0000-4000-8000-000000000000"
PRIVATE = "Paint the shed? [note](https://example.com/n) default: blue, as the door is; undo: repaint"
PUBLIC = "Rename the flag? [issue](https://github.com/o/r/issues/4) default: keep it; undo: rename"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          capture_output=True, text=True, check=True).stdout


class Scene(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        top = Path(self.tmp.name)
        self.repo = top / "repo"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(top / "origin.git")], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        for k, v in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false")):
            git(self.repo, "config", k, v)
        (self.repo / "state/global/items").mkdir(parents=True)
        (self.repo / "README").write_text("x\n")
        git(self.repo, "add", "README")
        git(self.repo, "commit", "-q", "-m", "first")
        git(self.repo, "remote", "add", "origin", str(top / "origin.git"))
        git(self.repo, "push", "-q", "-u", "origin", "main")
        env = {"CLAUDE_STATE_REPO": str(self.repo), "HOME": str(top), "TMPDIR": str(top),
               "CLAUDE_CODE_SESSION_ID": AGENT, "CLAUDE_CODE_REMOTE": "", "WORK_ITEM_DIR": None, "ITEM_ROWS_FILE": None,
               "STOP_PUSH_BACKOFF_SECS": "0"}
        old = {k: os.environ.get(k) for k in env}
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
                                 for k, v in old.items()])
        for k, v in env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.marks = ap.Marks(bp.default_of, bp.group)
        self.n = 0

    def item(self, *args):
        return subprocess.run([sys.executable, str(HERE.parent / "bin/work-item"), *args], capture_output=True,
                              text=True, check=True).stdout

    def new(self, brief=PRIVATE, owner="human-ruling"):
        self.n += 1
        if owner == "human-ruling":
            brief += "\nuntil: 2027-02-01 risk: none evidence: https://example.com/n"  # work-item refuses one without
        i = f"17900000{self.n:02d}aaaaaaaa0000"
        self.item("create", "--id", i, "--owner", owner, "--repo", "o/shed", "--brief", brief, f"Card {self.n}")
        return i

    def fact(self, i):
        return dict(ln.split("=", 1) for ln in self.item("fold", i).splitlines())

    def do(self, i, outcome, words="", seen=None):
        return self.marks.mark(i, outcome, words, seen or self.marks.card(i)["seen"])

    def log(self):
        return "".join(p.read_text() for p in (self.repo / "state/global/log").glob("*-agora-shed.md"))


class Answers(Scene):
    def test_a_private_default_retires_the_card(self):
        i = self.new()
        got = self.do(i, "default")
        self.assertEqual(self.fact(i)["status"], "done")
        self.assertIn("blue, as the door is", self.log())
        self.assertIn(f"evidence={got['link']}", self.item("show", i))

    def test_a_long_default_is_recorded_whole(self):
        i = self.new("https://e.com/1 default: " + "long " * 100 + "end; undo: x")
        self.do(i, "default")
        self.assertIn("long end", self.log())

    def test_a_public_default_goes_to_an_agent(self):
        i = self.new(PUBLIC)
        self.do(i, "default")
        f = self.fact(i)
        self.assertEqual((f["status"], f["owner"]), ("ready", "agent"))
        self.assertIn("keep it", self.log())

    def test_a_default_stops_at_the_next_field_and_is_one_line(self):
        link = "Rename it? [issue](https://github.com/o/r/issues/4) default: "
        for rest in ("instead: rename it", "evidence: the log", "Brief: state/x.md"):
            i = self.new(f"{link}keep it, for now\n{rest}")
            self.do(i, "default")
            self.assertEqual(self.fact(i)["owner"], "agent")
            self.assertIn('board page: "keep it, for now"', self.item("show", i))
        i = self.new(f"{link}keep it,\nfor a year\nundo: rename")
        self.do(i, "default")
        self.assertIn('board page: "keep it, for a year"', self.item("show", i))
        self.assertNotIn("does not stand", self.log())

    def test_words_are_kept_whole_and_go_to_an_agent(self):
        i = self.new()
        said = 'No. "Green", and status=done owner=human-click is not a fact'
        self.do(i, "words", said.replace(" and", "\n and"))
        f = self.fact(i)
        self.assertEqual((f["status"], f["owner"]), ("ready", "agent"))
        self.assertIn(said, self.log())

    def test_no_default_and_no_words_are_refused(self):
        i = self.new("Which one? https://e.com/1")
        for outcome in ("default", "words", "confirm", "nonsense"):
            with self.assertRaises(ap.Refused):
                self.do(i, outcome, "  ")
        self.assertEqual(self.fact(i)["status"], "open")
        self.assertFalse((self.repo / "state/global/log").exists())

    def test_too_many_words_are_refused_not_cut(self):
        i = self.new()
        with self.assertRaises(ap.Refused):
            self.do(i, "words", "x" * (ap.WORDS_MAX + 1))

    def test_an_answer_in_pencil_is_confirmed_not_defaulted(self):
        i = self.new()
        self.item("log", i, "answered=2026-12-20", "yes, in chat")
        with self.assertRaises(ap.Refused):
            self.do(i, "default")
        self.do(i, "confirm")
        self.assertIn("yes, in chat", self.log())
        self.assertEqual(self.fact(i)["owner"], "agent")

    def test_a_dropped_pencil_answer_is_gone(self):
        i = self.new()
        self.item("log", i, "answered=2026-12-20", "yes")
        self.item("log", i, "answered=-")
        self.assertEqual(self.marks.card(i)["pencil"], [])


class Refusals(Scene):
    def test_a_card_that_changed_since_it_was_shown(self):
        i = self.new()
        seen = self.marks.card(i)["seen"]
        self.item("log", i, "a new fact")
        with self.assertRaises(ap.Refused):
            self.do(i, "default", seen=seen)
        self.assertEqual(self.fact(i)["status"], "open")

    def test_a_card_that_is_not_the_users_to_answer(self):
        agents, done = self.new(owner="agent"), self.new()
        self.do(done, "default")
        for i in (agents, done):
            with self.assertRaises(ap.Refused):
                self.do(i, "default")

    def test_a_card_another_session_holds(self):
        i = self.new()
        self.item("claim", i)
        self.assertFalse(self.marks.card(i)["open"])
        with self.assertRaises(ap.Refused):
            self.do(i, "defer")

    def test_a_machine_with_no_state_repo_takes_no_answer(self):
        i = self.new()
        seen = self.marks.card(i)["seen"]
        os.environ["CLAUDE_STATE_REPO"] = ""
        with self.assertRaisesRegex(ap.Refused, "no state repo"):
            self.marks.mark(i, "default", "", seen)
        self.assertFalse(Path(self.tmp.name, ".claude").exists())

    def test_a_bad_id_reaches_no_file(self):
        for bad in ("../../README", "", "1790000001"):
            with self.assertRaises(ap.Refused):
                self.marks.card(bad)

    def test_an_answer_that_cannot_be_written_leaves_the_card_open(self):
        i = self.new()
        (self.repo / "state/global/log").write_text("a file, not a folder\n")
        with self.assertRaises(ap.Refused):
            self.do(i, "default")
        self.assertEqual((self.fact(i)["status"], self.fact(i)["owner"]), ("ready", "human-ruling"))
        self.assertIn(f"state/global/items/{i}.md", self.marks.paths)  # what it did write is pushed

    def test_an_answer_the_card_did_not_take_is_withdrawn_from_the_log(self):
        real = self.marks.item

        def item(*args):
            if "status=done" in args or "status=ready" in args:
                raise ap.Refused("disk full")
            return real(*args)
        for brief in (PRIVATE, PUBLIC):
            with self.subTest(brief=brief):
                i = self.new(brief)
                self.marks.item = item
                with self.assertRaisesRegex(ap.Refused, "disk full"):
                    self.do(i, "default")
                self.marks.item = real
                self.assertIn("does not stand", self.log().splitlines()[-1])
                self.assertTrue(self.marks.card(i)["open"])


class DeferConferUndo(Scene):
    def test_defer_keeps_the_why_and_sends_it_to_an_agent(self):
        i = self.new()
        self.do(i, "defer", "no picture")
        self.assertEqual(self.fact(i)["owner"], "agent")
        self.assertRegex(self.item("show", i), r"deferred=\d{4}-\d\d-\d\d\n[^\n]*no picture\n")

    def confer(self, out, code=0):
        real = self.marks.run
        self.calls = []

        def run(tool, *args, **kw):
            if tool != "confer-start":
                return real(tool, *args, **kw)
            self.calls.append(args)
            return subprocess.CompletedProcess(args, code, out, "no room")
        self.marks.run = run

    def test_confer_starts_one_session_and_keeps_the_card(self):
        i = self.new()
        self.confer("confer started: Confer x, session 1\n  browser: https://claude.ai/code/session_ab1\n")
        got = self.do(i, "confer", "start with cost")
        self.assertEqual((got["link"], got["undo"]), ("https://claude.ai/code/session_ab1", ""))
        self.assertEqual(self.calls[0][-1], i)
        self.assertEqual(self.fact(i)["owner"], "human-ruling")
        self.assertRegex(self.item("show", i), r"confer=\S+\n\S+ \S+ confer opening: start with cost\n")

    def test_a_confer_that_does_not_start_says_so(self):
        i = self.new()
        self.confer("", 1)
        with self.assertRaisesRegex(ap.Refused, "no room"):
            self.do(i, "confer")
        self.assertTrue(self.marks.card(i)["open"])

    def test_other_cards_are_answered_while_a_confer_starts(self):
        slow, other = self.new(), self.new()
        self.confer("confer started: x")
        stub, starting, go = self.marks.run, threading.Event(), threading.Event()

        def run(tool, *args, **kw):
            if tool == "confer-start":
                starting.set()
                go.wait(60)
            return stub(tool, *args, **kw)
        self.marks.run = run
        seen = self.marks.card(slow)["seen"]
        t = threading.Thread(target=self.do, args=(slow, "confer", "", seen))
        t.start()
        self.addCleanup(t.join)
        self.addCleanup(go.set)
        self.assertTrue(starting.wait(60))
        self.do(other, "default")
        for stale_or_fresh in (seen, None):  # a second click on the same card, reloaded or not, starts nothing
            with self.assertRaises(ap.Refused):
                self.do(slow, "confer", seen=stale_or_fresh)
        self.assertEqual(self.fact(other)["status"], "done")

    def test_undo_reopens_after_each_kind_of_mark(self):
        for brief, outcome, words in ((PRIVATE, "default", ""), (PUBLIC, "words", "no"), (PRIVATE, "defer", "")):
            with self.subTest(outcome=outcome):
                i = self.new(brief)
                self.do(i, "undo", seen=self.do(i, outcome, words)["undo"])
                self.assertTrue(self.marks.card(i)["open"])
                self.do(i, "words", "second thoughts")

    def test_undo_is_refused_once_another_session_has_the_card(self):
        i = self.new()
        undo = self.do(i, "words", "go")["undo"]
        self.item("claim", i)
        with self.assertRaises(ap.Refused):
            self.do(i, "undo", seen=undo)

    def test_undo_takes_back_only_this_pages_marks(self):
        i = self.new(owner="agent")
        with self.assertRaises(ap.Refused):
            self.do(i, "undo")


class Saving(Scene):
    def test_a_push_carries_the_answer_and_nothing_staged_by_others(self):
        i = self.new()
        (self.repo / "theirs").write_text("x\n")
        git(self.repo, "add", "theirs")
        self.do(i, "default")
        self.marks.push()
        self.assertEqual(self.marks.unsaved, "")
        on_origin = git(self.repo, "ls-tree", "-r", "--name-only", "origin/main").split()
        self.assertIn(f"state/global/items/{i}.md", on_origin)
        self.assertTrue(any("-agora-shed.md" in p for p in on_origin))
        self.assertNotIn("theirs", on_origin)

    def test_a_failed_push_is_said_and_cleared_by_the_next(self):
        self.do(self.new(), "default")
        origin = Path(self.tmp.name, "origin.git")
        origin.rename(origin.with_suffix(".away"))
        self.marks.push()
        self.assertNotEqual(self.marks.unsaved, "")
        origin.with_suffix(".away").rename(origin)
        self.marks.push()
        self.assertEqual(self.marks.unsaved, "")


class Route(Scene):
    def setUp(self):
        super().setUp()
        self.srv = bp.make_server(0, bp.Store(lambda: {"built_epoch": 0, "decisions": []}, mtime=lambda: 1),
                                  lambda: str(self.repo / "state/global"), self.marks)
        self.marks.push = lambda: None
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def ask(self, method, path, body=None, origin=None):
        c = http.client.HTTPConnection("localhost", self.port, timeout=30)
        c.request(method, path, body, {"Content-Type": "application/json",
                                       "Origin": origin or f"http://localhost:{self.port}"})
        r = c.getresponse()
        got = r.read().decode()
        c.close()
        return r.status, got

    def test_a_card_is_read_then_answered(self):
        i = self.new()
        status, body = self.ask("GET", f"/api/card?id={i}")
        self.assertEqual(status, 200)
        mark = {"id": i, "outcome": "default", "words": "", "seen": json.loads(body)["seen"]}
        self.assertEqual(self.ask("POST", "/agora/mark", json.dumps(mark))[0], 200)
        self.assertEqual(self.ask("POST", "/agora/mark", json.dumps(mark))[0], 409)
        self.assertEqual(self.log().count("blue"), 1)

    def test_another_site_cannot_answer(self):
        i = self.new()
        mark = json.dumps({"id": i, "outcome": "default", "seen": self.marks.card(i)["seen"]})
        self.assertEqual(self.ask("POST", "/agora/mark", mark, origin="https://evil.example")[0], 403)
        self.assertEqual(self.fact(i)["status"], "open")

    def test_nonsense_is_refused(self):
        for body in ("", "[]", "{}", "not json"):
            self.assertEqual(self.ask("POST", "/agora/mark", body)[0], 409, body)
        self.assertEqual(self.ask("GET", "/api/card?id=../x")[0], 404)


if __name__ == "__main__":
    unittest.main()
