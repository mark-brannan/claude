#!/usr/bin/env python3
"""Tests for `pickup-list handoff` and `own`, over lib/handoff.py and the real
work-item. Run: python3 bin/pickup-list.test.py

What matters: a hand-off needs nothing written before it, a pickup file
least of all; it lands on the item the session holds, else its last
hand-off, else its PR's, else a new one, ready and with nobody holding it;
the user's words, a batch's brief, a filed card and another session's work
are never overwritten; a refusal writes nothing. A temp state repo and HOME;
no network.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
A, B = "aaaaaaaa-0000-1111-2222-333333333333", "bbbbbbbb-0000-1111-2222-333333333333"
PR = "https://github.com/o/r/pull/7"
TEXT = "Finish the parser.\nlink: %s\nmodel: sonnet\neffort: high\ntitle: Parser work\n" % PR


class Handoff(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / "home").mkdir()
        (root / "state" / ".git").mkdir(parents=True)
        self.items = root / "state" / "state" / "global" / "items"
        self.cwd = root / "here"
        self.cwd.mkdir()
        self.env = dict(os.environ, HOME=str(root / "home"), CLAUDE_STATE_REPO=str(root / "state"),
                        TMPDIR=self.tmp.name, CLAUDE_SESSIONS_DIR=str(root / "sessions"),
                        GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
        for k in ("CLAUDE_CODE_SESSION_ID", "WORK_ITEM_DIR", "WORK_ITEM_STALE_SECS"):
            self.env.pop(k, None)
        self.n = 0

    def run_as(self, sid, *argv, stdin="", **env):
        return subprocess.run(argv, input=stdin, text=True, capture_output=True, cwd=self.cwd,
                              env=dict(self.env, CLAUDE_CODE_SESSION_ID=sid, **env), timeout=60)

    def pl(self, sid, *args, stdin="", **env):
        return self.run_as(sid, "sh", str(HERE / "pickup-list"), *args, stdin=stdin, **env)

    def wi(self, sid, *args, stdin=""):
        r = self.run_as(sid, sys.executable, str(HERE / "work-item"), *args, stdin=stdin)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def handoff(self, sid, *args, text=TEXT):
        r = self.pl(sid, "handoff", *args, stdin=text)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def refused(self, sid, *args, text=TEXT, why=""):
        before = {p.name: p.read_text() for p in self.items.glob("*")} if self.items.is_dir() else {}
        r = self.pl(sid, "handoff", *args, stdin=text)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertRegex(r.stderr, why or ".")
        after = {p.name: p.read_text() for p in self.items.glob("*")} if self.items.is_dir() else {}
        self.assertEqual(after, before, "a refusal writes nothing")

    def make(self, sid, *status, owner="agent", home="", brief="Filed work, o/r#1.", facts=()):
        self.n += 1
        item = "179083685%dcccccccc" % self.n
        self.wi(sid, "create", "--id", item, "--owner", owner, *(["--home", home] if home else []),
                "--brief", brief, "Card %d" % self.n)
        for s in status:
            self.wi(sid, "claim", item) if s == "claimed" else self.wi(sid, "log", item, "status=" + s, *facts)
        return item

    def fold(self, item):
        return dict(ln.split("=", 1) for ln in self.wi(A, "fold", item).splitlines())

    def brief(self, item):
        return (self.items / f"{item}.md").read_text().split("## Brief\n")[1].split("\n## Log")[0].strip()

    def test_the_first_turn_of_a_session_makes_a_ready_item(self):
        self.assertFalse(self.items.exists(), "nothing of the session is on disk yet")
        item = self.handoff(A)
        f = self.fold(item)
        self.assertEqual((f["status"], f["holder"], f["owner"], f["title"]), ("ready", "", "agent", "Parser work"))
        self.assertEqual((f["model"], f["effort"], f["home"], f["repo"]), ("sonnet", "high", "o/r#7", "o/r"))
        self.assertEqual(self.brief(item), TEXT.strip())
        self.assertIn(item, self.pl(B, "--all").stdout, "the next session finds it")
        self.assertFalse((self.items.parent / "pickup").exists(), "no pickup file")

    def test_a_second_hand_off_updates_the_first(self):
        item = self.handoff(A)
        self.assertEqual(self.handoff(A, text="Now the lexer.\nlink: %s\n" % PR), item)
        self.assertIn("Now the lexer.", self.brief(item))
        self.assertEqual(len(list(self.items.glob("*.md"))), 1)

    def test_new_writes_a_second_item_and_a_pr_keeps_one_home(self):
        first = self.handoff(A)
        second = self.handoff(A, "--new")
        self.assertNotEqual(first, second)
        self.assertEqual((self.fold(first)["home"], self.fold(second)["home"]), ("o/r#7", ""))

    def test_the_held_item_is_written_and_handed_back(self):
        held = self.make(A, "ready", "claimed")
        self.assertEqual(self.handoff(A), held)
        f = self.fold(held)
        self.assertEqual((f["status"], f["holder"], f["home"]), ("ready", "", "o/r#7"))

    def test_of_two_held_the_one_homed_at_the_link_is_written(self):
        homed = self.make(A, "ready", "claimed", home="o/r#7")
        self.make(A, "ready", "claimed")
        self.assertEqual(self.handoff(A), homed)

    def test_the_prs_item_is_reused_from_open_done_or_a_dead_claim(self):
        for status in ((), ("ready", "claimed", "done")):
            with self.subTest(status=status):
                item = self.make(B, home="o/r#7")
                for s in status:
                    self.wi(B, "claim", item) if s == "claimed" else \
                        self.wi(B, "log", item, "status=" + s, *(["evidence=x"] if s == "done" else []))
                self.assertEqual(self.handoff(A), item)
                self.assertEqual(self.fold(item)["status"], "ready")
                (self.items / f"{item}.md").unlink()

    def test_a_waiting_hand_off_is_written_over_only_for_its_own_work(self):
        subprocess.run(["git", "init", "-q", "-b", "claude/parser", str(self.cwd)], check=True)
        for link, same in ((PR, True), (PR + "/files", True), (PR + "#discussion_r1", True), ("claude/parser", True),
                           ("https://github.com/o/r/tree/claude/parser", True), (PR + "1", False),
                           ("claude/lexer", False), ("https://github.com/o/other/tree/claude/parser", False),
                           ("https://example.invalid/curia", False), ("state/global/curia/naming/", False), ("", False)):
            with self.subTest(link=link):
                theirs = self.make(B, home="o/r#7")
                other = "Their next step." + (f"\nlink: {link}" if link else "")
                self.assertEqual(self.handoff(B, theirs, text=other + "\n"), theirs)
                before = self.brief(theirs)
                mine = self.handoff(A)
                self.assertEqual(mine == theirs, same, "14.16, 14.17: onto the PR's item only for its own work")
                if not same:
                    self.assertEqual((self.brief(theirs), self.fold(mine)["home"]), (before, ""),
                                     "14.17: the waiting one is unchanged")
                for p in self.items.glob("*.md"):
                    p.unlink()
                self.n = 0  # make() has nine ids

    def test_a_card_the_session_filed_and_worked_on_is_not_overwritten(self):
        card = self.make(A, "ready", "claimed")
        self.wi(A, "log", card, "stop")
        self.wi(A, "release", card)
        before = self.brief(card)
        self.assertNotEqual(self.handoff(A), card, "14.18: a new item")
        self.assertEqual(self.brief(card), before, "14.18: the card is unchanged")

    def test_the_item_this_sessions_stop_made_is_written(self):
        made = self.make(A)
        self.wi(A, "log", made, "stop", "made=stop", "home=o/r#9")
        self.assertEqual(self.handoff(A), made)

    def test_a_rewrite_shows_the_new_title_and_drops_the_old_until(self):
        item = self.make(A, home="o/r#7")
        self.assertEqual(self.handoff(A, item, text="Wait.\nlink: %s\nuntil: 2099-03-01\n" % PR), item)
        self.assertEqual((self.fold(item)["title"], self.fold(item)["until"]), ("Wait.", "2099-03-01"))
        self.handoff(A, text="Answer the threads.\nlink: %s\ntitle: Land the parser PR\n" % PR)
        self.assertEqual((self.fold(item)["title"], self.fold(item)["until"]), ("Land the parser PR", "-"))
        self.assertIn("Land the parser PR", self.pl(B, "--all").stdout)
        self.wi(B, "claim", item)
        self.wi(B, "release", item)
        self.assertEqual(self.fold(item)["title"], "Land the parser PR", "a release keeps it")

    def test_an_item_another_session_holds_is_left_alone(self):
        theirs = self.make(B, "ready", "claimed", home="o/r#7")
        before = self.brief(theirs)
        mine = self.handoff(A)
        self.assertNotEqual(mine, theirs)
        self.assertEqual((self.brief(theirs), self.fold(theirs)["holder"]), (before, "bbbbbbbb"))
        self.assertEqual(self.fold(mine)["home"], "", "the PR's own item keeps the home")
        self.refused(A, theirs, why="held by session bbbbbbbb")

    def test_a_hand_off_its_next_session_holds_is_refused(self):
        item = self.handoff(A)
        self.wi(B, "claim", item)
        self.refused(A, why="already has its session")
        self.assertNotEqual(self.handoff(A, "--new"), item)

    def test_the_users_words_and_a_batchs_brief_are_never_written(self):
        ruling = self.make(A, "ready", "claimed", owner="human-ruling",
                           brief="Ask it, o/r#1. until: 2027-02-01 risk: none evidence: o/r#1")
        parent = self.make(B, "ready")
        self.wi(B, "log", parent, "driver=workflow")
        self.refused(A, ruling, why="human-ruling")
        self.refused(A, parent, why="batch parent")
        self.assertNotIn(self.handoff(A), (ruling, parent), "holding the ruling does not pick it")

    def test_a_card_the_session_filed_is_not_its_hand_off(self):
        filed = self.make(A, "ready")
        self.assertNotEqual(self.handoff(A), filed)
        self.assertEqual(self.brief(filed), "Filed work, o/r#1.")

    def test_a_link_the_store_would_refuse_gets_one_it_takes(self):
        item = self.handoff(A, text="Go on.\nlink: some-branch\n")
        self.assertRegex(self.brief(item), r"\]\(\.\./log/auto/aa/\)$")
        subprocess.run(["git", "init", "-q", str(self.cwd)], check=True, env=self.env)
        subprocess.run(["git", "-C", str(self.cwd), "remote", "add", "origin", "git@github.com:o/r.git"], check=True)
        item = self.handoff(B, text="Go on.\nlink: some-branch\n")
        self.assertTrue(self.brief(item).endswith("Repo: https://github.com/o/r"))

    def test_the_stop_hooks_write_never_touches_a_held_item(self):
        """held=False: not the held item by its PR's link, nor by an earlier hand-off."""
        held = self.make(A, "ready", "claimed", home="o/r#7")
        self.handoff(A)
        self.wi(A, "claim", held)
        before = self.brief(held)
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import handoff as h; "
                "print(h.write(sys.argv[2], sys.argv[3], 'Other.\\nlink: %s', held=False, by='reply'))" % PR)
        r = self.run_as(A, sys.executable, "-c", code, str(HERE.parent / "lib"), A, str(self.items))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotEqual(r.stdout.strip(), held)
        self.assertEqual((self.brief(held), self.fold(held)["holder"]), (before, "aaaaaaaa"))

    def test_a_pr_a_fixer_gave_up_on_is_listed_first_with_its_reason(self):
        def pr(n, context):
            return {"number": n, "url": f"https://github.com/o/r/pull/{n}", "title": f"pr {n}",
                    "repository": {"nameWithOwner": "o/r"},
                    "commits": {"nodes": [{"commit": {"status": context and {"context": context}}}]}}
        reply = Path(self.tmp.name) / "reply.json"
        reply.write_text(json.dumps({"data": {"search": {"nodes": [
            pr(1, {"state": "FAILURE", "description": "the lockfile needs yarn"}), pr(2, None),
            pr(3, {"state": "SUCCESS", "description": "Cleared"})]}}}))
        shim = Path(self.tmp.name) / "shim"
        shim.mkdir()
        (shim / "gh").write_text('#!/bin/sh\nfor a; do [ "${p:-}" = --jq ] && f=$a; p=$a; done\nexec jq -r "$f" "$REPLY"\n')
        (shim / "gh").chmod(0o755)
        out = self.pl(B, PATH=f"{shim}{os.pathsep}{os.environ['PATH']}", REPLY=str(reply),
                      XDG_CACHE_HOME=self.tmp.name).stdout
        self.assertIn("  - o/r#1 [hard] pr 1\n    https://github.com/o/r/pull/1\n    the lockfile needs yarn\n", out)
        self.assertTrue(out.startswith("Hard -- "), out)
        self.assertNotIn("o/r#2", out)
        self.assertNotIn("o/r#3", out)

    def test_refusals(self):
        self.refused(A, text=" \n\n", why="empty")
        self.refused(A, "1790836850aaaaaaaa", why="no item")
        self.refused(A, "2026-09-09T09-09-00000000", why="no item")
        self.refused(A, "../x", why="no item")
        self.refused("", why="no session id")

    def test_section_lines_in_the_text_cannot_end_the_brief(self):
        item = self.handoff(A, text=TEXT + "## Log\npoints: 3\n---\nlast\n")
        self.assertTrue(self.brief(item).endswith("---\nlast"))
        self.assertEqual(self.fold(item)["points"], "")

    def test_own_names_a_sessions_item_without_listing(self):
        self.assertEqual(self.pl("", "own", "aaaaaaaa").returncode, 1)
        item = self.handoff(A)
        self.assertEqual(self.pl("", "own", "aaaaaaaa").stdout.strip(), item)
        held = self.make(A, "ready", "claimed")
        self.assertEqual(self.pl("", "own", "aaaaaaaa").stdout.strip(), held, "a held item comes first")
        self.assertEqual(self.pl("", "own", "../x").returncode, 1)

    def test_show_prints_the_hand_off_as_written(self):
        item = self.handoff(A)
        self.assertIn(TEXT, self.pl(B, "show", item).stdout)

    def test_a_brief_that_lists_other_card_ids_is_taken_by_its_own_id(self):
        other = self.make(A, "ready")
        item = self.make(A, "ready", brief="Drive these, by item number and card id:\n"
                                           "- 8 · %s · waits on nothing, id: %s\nplan: https://example.invalid/plan" % (other, other))
        listed = self.pl(B, "--all").stdout.split()
        self.assertEqual((listed.count(item), listed.count(other)), (1, 1), "each is listed under its own id")
        r = self.pl(B, "take", item)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.fold(item)["status"], self.fold(other)["status"]), ("claimed", "ready"))
        card = self.run_as(B, sys.executable, str(HERE.parent / "lib/state.py"), "board_card", other).stdout
        self.assertEqual(len(card.splitlines()), 1, "the driver card that names the id is not a hit")


if __name__ == "__main__":
    unittest.main()
