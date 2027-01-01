#!/usr/bin/env python3
# Tests for seen-questions.py. Run: python3 hooks/seen-questions.test.py
#
# Each case writes a small transcript and runs the hook as Claude Code does.
# The first two are the misread replies of 2027-01-01, shortened.
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HOOK = Path(__file__).resolve().parent / "seen-questions.py"
RUN = "Want me to run the three models?"
CHANGE = "Change the PR so both models read each question?"


def at(clock):
    return f"2027-01-01T{clock}.000Z"


def user(clock, text, kind="human"):
    return {"type": "user", "timestamp": at(clock), "origin": {"kind": kind}, "message": {"content": text}}


def says(clock, text, stop="end_turn"):
    return {"type": "assistant", "timestamp": at(clock),
            "message": {"stop_reason": stop, "content": [{"type": "text", "text": text}]}}


def box(clock, ask):
    return {"type": "assistant", "timestamp": at(clock), "message": {"stop_reason": "tool_use", "content": [
        {"type": "tool_use", "name": "mcp__ccd_turn__wrap_up", "input": {"ask": ask, "recap": "r"}}]}}


def sent(clock, text):
    return {"type": "queue-operation", "operation": "enqueue", "timestamp": at(clock), "content": text}


class SeenQuestionsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "t.jsonl"

    def run_hook(self, event):
        r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        if not r.stdout.strip():
            return ""
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "UserPromptSubmit")
        return out["additionalContext"]

    def note(self, prompt, *rows, **event):
        self.path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        return self.run_hook({"prompt": prompt, "transcript_path": str(self.path), **event})

    def parts(self, text):
        """(on screen, too late, asked nothing), the lines under each heading."""
        out, key = {"On": [], "Shown": [], "Later": []}, None
        for line in text.splitlines()[1:]:
            if line.startswith("  "):
                out[key].append(line)
            else:
                key = line.split()[0]
        return out["On"], out["Shown"], out["Later"]

    def test_a_yes_typed_before_the_new_question_showed(self):
        on, late, _ = self.parts(self.note(
            "Yes", user("12:16:38", "was it tested?"), says("12:16:48", "No.\n\n" + RUN),
            box("12:19:24", CHANGE), sent("12:19:24", "Yes")))
        self.assertEqual(len(on), 1)
        self.assertIn(RUN, on[0])
        self.assertEqual(len(late), 1)
        self.assertIn(CHANGE, late[0])

    def test_a_reply_after_a_later_message_that_asked_nothing(self):
        on, late, later = self.parts(self.note(
            "these look accurate enough", user("12:19:24", "Yes"),
            says("12:22:15", "Check these:\n\n1. **boats** · Merge four fixes?\n2. **guard** · Does that fit?"),
            user("12:22:27", "<task-notification>", kind="task-notification"),
            says("12:22:40", "The review left two comments."), sent("12:24:09", "these look accurate enough")))
        self.assertEqual([x.split("  ", 2)[2] for x in on],
                         ["1. boats · Merge four fixes?", "2. guard · Does that fit?"])
        self.assertEqual(late, [])
        self.assertIn("The review left two comments.", later[0])

    def test_one_question_in_the_last_message_is_silent(self):
        self.assertEqual(self.note("yes", user("12:00:00", "go"), says("12:01:00", RUN), sent("12:02:00", "yes")), "")

    def test_no_question_is_silent(self):
        self.assertEqual(self.note("ok", user("12:00:00", "go"), says("12:01:00", "Done."),
                                   says("12:01:30", "Still done."), sent("12:02:00", "ok")), "")

    def test_a_box_that_repeats_the_message_is_one_question(self):
        self.assertEqual(self.note("yes", user("12:00:00", "go"), box("12:00:50", RUN), says("12:01:00", RUN),
                                   sent("12:02:00", "yes")), "")

    def test_a_box_is_shown_when_its_turn_ends(self):
        on, late, _ = self.parts(self.note(
            "yes", user("12:00:00", "go"), says("12:00:10", RUN), box("12:00:50", CHANGE),
            says("12:01:00", "Done."), sent("12:02:00", "yes")))
        self.assertEqual((len(on), len(late)), (2, 0))
        self.assertIn("12:01:00", on[1])

    def test_a_question_shown_a_moment_before_was_not_read(self):
        on, late, _ = self.parts(self.note("yes", user("12:00:00", "go"), says("12:01:58", RUN),
                                           sent("12:02:00", "yes")))
        self.assertEqual((len(on), len(late)), (0, 1))

    def test_only_what_came_since_the_last_message(self):
        self.assertEqual(self.note("yes", user("12:00:00", "go"), says("12:00:10", CHANGE), user("12:00:30", "later"),
                                   says("12:01:00", RUN), sent("12:02:00", "yes")), "")

    def test_this_messages_own_row_is_not_the_previous_one(self):
        rows = [user("12:00:00", "go"), says("12:01:00", RUN + "\n\n" + CHANGE), sent("12:02:00", "yes"),
                user("12:02:00", "yes")]
        self.assertIn("On screen (2)", self.note("yes", *rows))

    def test_code_tables_links_and_quotes_ask_nothing(self):
        text = "```\nReally?\n```\n| Merge? | yes |\nYou wrote \"why wait?\" and `a?`.\n[docs](https://x.y/?q=1)\n\n" + RUN
        self.assertEqual(self.note("yes", user("12:00:00", "go"), says("12:01:00", text), sent("12:02:00", "yes")), "")

    def test_a_long_list_stays_under_the_limit(self):
        text = "\n".join(f"{i}. Should part {i} {'really ' * 40}go?" for i in range(1, 30))
        out = self.note("yes", user("12:00:00", "go"), says("12:01:00", text), sent("12:02:00", "yes"))
        self.assertIn("On screen (29)", out)
        self.assertLess(len(out.encode()), 2048)

    def test_two_messages_queued_before_the_questions(self):
        on, late, _ = self.parts(self.note(
            "and B", user("12:00:00", "go"), sent("12:01:00", "A"), sent("12:01:05", "and B"), user("12:01:10", "A"),
            says("12:02:00", RUN + "\n\n" + CHANGE)))
        self.assertEqual((len(on), len(late)), (0, 2))

    def test_the_same_words_sent_before_are_not_this_message(self):
        rows = [user("12:00:00", "go"), sent("12:01:00", "yes"), user("12:01:00", "yes"),
                says("12:02:00", RUN + "\n\n" + CHANGE)]
        self.assertIn("On screen (2)", self.note("yes", *rows))

    def test_a_list_in_wide_characters_stays_under_the_limit(self):
        text = "\n".join(f"{i}. {'問' * 150}?" for i in range(1, 12))
        out = self.note("yes", user("12:00:00", "go"), says("12:01:00", text), sent("12:02:00", "yes"))
        self.assertLess(len(out.encode()), 2048)

    def test_open_brackets_do_not_slow_it(self):
        import time
        t = time.time()
        self.note("yes", user("12:00:00", "go"), says("12:01:00", "[" * 60000), sent("12:02:00", "yes"))
        self.assertLess(time.time() - t, 5)

    def test_a_hand_back_prompt_is_not_the_users(self):
        two = says("12:01:00", RUN + "\n" + CHANGE)
        self.assertEqual(self.note("[Subagent hand-back] done", user("12:00:00", "go"), two), "")

    def test_a_hand_back_row_does_not_hide_the_question_before_it(self):
        row = user("12:01:30", "[Subagent hand-back] done")
        del row["origin"]
        on, _, _ = self.parts(self.note(
            "yes", user("12:00:00", "go"), says("12:01:00", RUN), row,
            says("12:01:40", "The agent finished."), sent("12:02:00", "yes")))
        self.assertEqual(len(on), 1)
        self.assertIn(RUN, on[0])

    def test_a_line_separator_inside_a_row_does_not_split_it(self):
        rows = [user("12:00:00", "go"), says("12:01:00", RUN + "\u2028" + CHANGE), sent("12:02:00", "yes")]
        self.path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        self.assertIn("On screen (2)", self.run_hook({"prompt": "yes", "transcript_path": str(self.path)}))

    def test_silent_when_there_is_nothing_to_read(self):
        self.assertEqual(self.run_hook({}), "")
        self.assertEqual(self.run_hook({"prompt": "yes", "transcript_path": "/nonexistent"}), "")
        two = says("12:01:00", RUN + "\n" + CHANGE)
        self.assertEqual(self.note("<task-notification>", user("12:00:00", "go"), two), "")
        self.assertEqual(self.note("yes", user("12:00:00", "go"), two, agent_id="a1"), "")


if __name__ == "__main__":
    unittest.main()
