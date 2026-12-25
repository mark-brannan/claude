#!/usr/bin/env python3
# Tests for handoff-start. Run: python3 bin/handoff-start.test.py
#
# What matters: a session's first turn can hand off; one background session
# per hand-off, Remote Control on, `/pickup <item>` as its prompt, with the
# hand-off's model and effort; it runs in the repo's main worktree, never a
# linked one; the new session holds the item, never the launching one; a
# launch that fails, a logged-out CLI and a full box leave the item ready;
# an item that is held starts nothing. `claude` is driver-start's stub; the
# tools under test are copies beside the real lib/ and hooks/.
import importlib.util
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_loader("dst", loader=None)
dst = importlib.util.module_from_spec(spec)
dst.__file__ = str(HERE / "driver-start.test.py")
exec((HERE / "driver-start.test.py").read_text(), dst.__dict__)

ME = "94e9fcb0-c89a-43c1-bfb1-0248dc3cfc6e"
NEXT = "3aa1df25"  # the session the stub starts
OLD = "2026-11-06T19-27-0e1f2a3b"
BODY = "Run pr-blockers on the PR.\nlink: https://github.com/o/r/pull/1\nmodel: sonnet\neffort: low\n"


class HandoffStart(unittest.TestCase):
    calls = dst.DriverStart.calls

    def setUp(self):
        dst.DriverStart.setUp(self)
        tools = self.tmp / "tools"
        for n in ("handoff-start", "driver-start", "pickup-list", "work-item"):
            shutil.copy(HERE / n, tools / n)
            (tools / n).chmod(0o755)
        (self.tmp / "hooks").symlink_to(HERE.parent / "hooks")
        self.tool = tools / "handoff-start"
        (self.tmp / "home").mkdir()
        (self.tmp / "state" / ".git").mkdir(parents=True)
        self.state = self.tmp / "state" / "state" / "global"
        self.items = self.state / "items"
        self.env.update(HOME=str(self.tmp / "home"), CLAUDE_STATE_REPO=str(self.tmp / "state"),
                        CLAUDE_CODE_SESSION_ID=ME)
        for k in ("WORK_ITEM_DIR", "WORK_ITEM_STALE_SECS"):
            self.env.pop(k, None)

    def run_tool(self, *args, cwd=None, stdin=None):
        return subprocess.run([sys.executable, str(self.tool), "--wait", "0",
                               "--cwd", str(cwd or self.cwd), *args],
                              text=True, capture_output=True, env=self.env, input=stdin)

    def start(self, body=BODY, *args, rc=0, **kw):
        r = self.run_tool("--body", "-", *args, stdin=body, **kw)
        self.assertEqual(r.returncode, rc, r.stderr)
        return r

    def bg(self):
        return [c for c in self.calls() if c.startswith("--bg")]

    def name(self):
        return self.bg()[0].split(" -n ")[1].split(" --model")[0].split(" /pickup")[0]

    def ids(self):
        return sorted(p.stem for p in self.items.glob("*.md"))

    def fold(self, item):
        r = subprocess.run([sys.executable, str(self.tool.parent / "work-item"), "fold", item],
                           text=True, capture_output=True, env=self.env)
        return dict(ln.split("=", 1) for ln in r.stdout.splitlines())

    def test_the_skills_command_hands_off_a_sessions_first_turn(self):
        """No Stop has run: no pickup file, no item, no checkpoint."""
        r = self.start()
        item, = self.ids()
        name = "Hand-off: Run pr-blockers on the PR."
        self.assertEqual(self.bg(), ["--bg --remote-control %s -n %s --model sonnet --effort low /pickup %s"
                                     % (name, name, item)])
        f = self.fold(item)
        self.assertEqual((f["status"], f["holder"]), ("claimed", NEXT), "the new session holds it")
        self.assertIn("handoff_session=3aa1df25-b265", (self.items / f"{item}.md").read_text())
        self.assertIn("claude.ai/code/session_", r.stdout)

    def test_the_session_is_named_by_title(self):
        self.start(BODY + "title: Check PR 415 CI\n")
        self.assertEqual(self.name(), "Hand-off: Check PR 415 CI")

    def test_a_title_argument_wins(self):
        self.start(BODY + "title: Check PR 415 CI\n", "--title", "Reviewer model difficulty")
        self.assertEqual(self.name(), "Hand-off: Reviewer model difficulty")

    def test_the_model_line_wins_over_a_mention_in_the_prose(self):
        self.start("Move the fixer off the old model: haiku misses nits.\nlink: https://github.com/o/r/pull/1\n"
                   "model: opus\neffort: high\n")
        self.assertIn(" --model opus --effort high ", self.bg()[0])

    def test_model_and_effort_on_one_line_are_read(self):
        self.start("Finish it.\nlink: https://github.com/o/r/pull/1\nModel: opus · Effort: high\n")
        self.assertIn(" --model opus --effort high ", self.bg()[0])

    def test_an_item_this_session_holds_says_so(self):
        self.start()
        item, = self.ids()
        self.env["CLAUDE_CODE_SESSION_ID"] = NEXT + "-0000-0000-0000-000000000000"
        r = self.run_tool(item)
        self.assertEqual(r.returncode, 1)
        self.assertIn("this session holds it", r.stderr)

    def test_no_model_line_passes_no_model(self):
        self.start("Finish it.\nlink: https://github.com/o/r/pull/1\n")
        self.assertNotIn("--model", self.bg()[0])

    def test_a_held_item_starts_nothing(self):
        self.start()
        item, = self.ids()
        before = (self.items / f"{item}.md").read_text()
        for args, body in (((item,), None), ((), None), (("--body", "-"), "Other.\nlink: b\n")):
            with self.subTest(args=args):
                r = self.run_tool(*args, stdin=body)
                self.assertEqual(r.returncode, 1)
                self.assertIn("already has its session", r.stderr)
        self.assertEqual((self.items / f"{item}.md").read_text(), before)
        self.assertEqual(len(self.bg()), 1)

    def test_new_starts_a_second_hand_off(self):
        self.start()
        self.start("Other.\nlink: https://github.com/o/r/pull/2\n", "--new")
        self.assertEqual((len(self.bg()), len(self.ids())), (2, 2))

    def still_ready(self):
        item, = self.ids()
        f = self.fold(item)
        self.assertEqual((f["status"], f["holder"]), ("ready", ""))
        self.assertIn("Run pr-blockers", (self.items / f"{item}.md").read_text())
        return item

    def test_a_failed_launch_leaves_it_ready_for_a_second_run(self):
        self.env["STUB_BG_RC"] = "3"
        self.start(rc=3)
        item = self.still_ready()
        del self.env["STUB_BG_RC"]
        self.assertEqual(self.run_tool().returncode, 0, "a second run, no body, finds the same item")
        self.assertTrue(self.bg()[-1].endswith("/pickup " + item))

    def test_a_logged_out_cli_writes_it_and_starts_nothing(self):
        self.env["STUB_LOGGED_OUT"] = "1"
        self.assertIn("claude auth login", self.start(rc=1).stderr)
        self.assertEqual(self.bg(), [])
        self.still_ready()

    def room(self, script):
        (self.tool.parent / "dispatch-room").write_text("#!/bin/sh\n" + script)
        (self.tool.parent / "dispatch-room").chmod(0o755)

    def test_no_room_writes_it_and_starts_nothing(self):
        self.room("echo 'no room: 1.0 GB available'; exit 1\n")
        self.assertIn("no room: 1.0 GB available; the hand-off is written", self.start(rc=1).stderr)
        self.assertEqual(self.bg(), [])
        self.still_ready()

    def test_a_crashed_room_check_refuses_nothing(self):
        self.room("echo 'Traceback' >&2; exit 1\n")
        self.start()

    def test_a_session_whose_id_never_shows_is_stopped_and_the_item_stays_ready(self):
        self.env["STUB_AGENTS"] = "[]"
        self.start(rc=1)
        self.assertIn("stop " + NEXT, self.calls())
        self.still_ready()

    def test_nothing_to_hand_off(self):
        r = self.run_tool()
        self.assertEqual(r.returncode, 1)
        self.assertIn("no item for session 94e9fcb0", r.stderr)
        self.assertEqual(self.calls(), [])

    def test_bad_arguments(self):
        for args in (("nope",), ("--new",), ("--new", "--body", "-", "1790836850aaaaaaaa"),
                     ("1790836850aaaaaaaa7a",)):
            self.assertEqual(self.run_tool(*args, stdin="").returncode, 2, args)
        self.assertEqual(self.calls(), [])

    def test_an_item_with_a_22_character_id_is_handed_off(self):
        item = "1790836850aaaaaaaa7a62"
        r = subprocess.run([sys.executable, str(self.tool.parent / "work-item"), "create", "--id", item, "--brief",
                            "https://github.com/o/r/pull/1", "Long"], text=True, capture_output=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_tool(item, "--body", "-", stdin=BODY)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.bg()[0].endswith("/pickup " + item), self.bg())
        self.assertEqual(self.fold(item)["holder"], NEXT)

    def old(self, status):
        (self.state / "pickup").mkdir(parents=True)
        f = self.state / "pickup" / (OLD + ".md")
        f.write_text("status: %s\nupdated: x\nmodel: m\npr: none\nwhere: w\nprompt: p\n---\n%s" % (status, BODY))
        return f

    def test_an_old_pickup_id_moves_into_an_item(self):
        f = self.old("open")
        r = self.run_tool(OLD)
        self.assertEqual(r.returncode, 0, r.stderr)
        item, = self.ids()
        self.assertTrue(self.bg()[0].endswith("--model sonnet --effort low /pickup " + item))
        self.assertIn("status: taken", f.read_text())

    def test_a_taken_old_pickup_id_starts_nothing(self):
        self.old("taken")
        r = self.run_tool(OLD)
        self.assertEqual((r.returncode, self.calls()), (1, []))
        self.assertIn("not open", r.stderr)

    def bg_cwd(self):
        return Path(str(self.claude_log) + ".pwd").read_text().splitlines()[0]

    def test_runs_in_the_main_worktree_not_a_linked_one(self):
        repo = self.tmp / "repo"
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(git + ["-C", str(repo), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        linked = self.tmp / "linked"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", str(linked)], check=True)
        self.start(cwd=linked)
        self.assertEqual(self.bg_cwd(), str(repo.resolve()))

    def test_outside_git_runs_in_cwd(self):
        self.start()
        self.assertEqual(self.bg_cwd(), str(self.cwd.resolve()))


if __name__ == "__main__":
    unittest.main()
