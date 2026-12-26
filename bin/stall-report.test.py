#!/usr/bin/env python3
"""Tests for stall-report and lib/stalls.py. Run: python3 bin/stall-report.test.py

What matters: a dialog a person answered counts, with its wait, however short;
one nobody answered, a question the agent asked and one from another machine
do not count as answered by hand, and each is said; the cause is the guard
that asked, a settings rule or no rule; an open dialog is found through the
session registry; nothing to report prints nothing under --brief; a join past
its budget fails with an exit code. Fixtures are written in the shapes the
client, the hook and languette write.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
TOOL = HERE / "stall-report"
sys.path.insert(0, str(HERE.parent / "lib"))
import stalls  # noqa: E402
import when  # noqa: E402

SID = "aaaaaaaa-0000-4000-8000-000000000001"
HAND = {"decision": "accept", "source": "user_temporary"}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.now = int(time.time())
        self.state = self.home / "state"
        (self.state / ".git").mkdir(parents=True)
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.home), "CLAUDE_STATE_REPO": str(self.state)}

    def write(self, path, rows):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)

    def dialog(self, ago, tool="Bash", sid=SID, agent=None, command="git push", cwd="/home/u/alpha"):
        """The row the hook logs when a dialog opens `ago` seconds back."""
        self.write(self.state / f"state/global/metrics/permission-requests/aa/{sid}.jsonl",
                   [{"ts": when.stamp(self.now - ago), "session_id": sid, "cwd": cwd, "agent_id": agent,
                     "tool": tool, "input": {"command": command}}])

    def call(self, ago, wait=None, call="t1", tool="Bash", sid=SID, agent=None, command="git push",
             decision=HAND, reason=None, denial=None, **ti):
        """The transcript's rows for a call made `ago` seconds back and answered after `wait`."""
        ts = when.stamp(self.now - ago).replace("Z", ".000Z")
        rows = [{"type": "assistant", "timestamp": ts, "message": {"content": [
            {"type": "tool_use", "id": call, "name": tool, "input": {"command": command, **ti}}]}}]
        if reason:
            out = {"hookSpecificOutput": {"permissionDecision": "ask", "permissionDecisionReason": reason}}
            rows.append({"type": "attachment", "timestamp": ts, "attachment": {
                "hookName": f"PreToolUse:{tool}", "toolUseID": call, "stdout": json.dumps(out)}})
        if wait is not None:
            rows.append({"type": "data-flow-records", "records": [{"tool_use_id": call}]})
            row = {"type": "user", "timestamp": when.stamp(self.now - ago + wait).replace("Z", ".000Z"),
                   "message": {"content": [{"type": "tool_result", "tool_use_id": call, "content": "ok"}]}}
            rows.append({**row, **({"permissionDecision": decision} if decision else {}),
                         **({"toolDenialKind": denial} if denial else {})})
        name = f"{sid}/subagents/agent-{agent}.jsonl" if agent else f"{sid}.jsonl"
        self.write(self.home / ".claude/projects/-home-u-alpha" / name, rows)

    def verdict(self, ago, verdict, *guards, call="x"):
        self.write(self.home / ".local/state/languette/decisions.jsonl",
                   [{"t": when.stamp(self.now - ago), "call": call, "verdict": verdict,
                     "findings": [{"guard": "guard-quiet", "decision": "none"}]
                     + [{"guard": g, "decision": verdict} for g in guards]}])

    def registry(self, ago, sid=SID, waiting_for="permission prompt", cwd="/home/u/alpha/.claude/worktrees/w"):
        """A live session (this process) the client marks as waiting."""
        pid = os.getpid()
        start = Path(f"/proc/{pid}/stat")
        proc = start.read_text().rsplit(")", 1)[1].split()[19] if start.exists() else "1"
        d = self.home / ".claude/sessions"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{sid}.json").write_text(json.dumps({
            "pid": pid, "procStart": proc, "sessionId": sid, "cwd": cwd, "status": "waiting",
            "waitingFor": waiting_for, "statusUpdatedAt": (self.now - ago) * 1000}))

    def run_tool(self, *args, code=0):
        r = subprocess.run([sys.executable, str(TOOL), *args], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, code, r.stderr)
        return r.stdout

    def gather(self, days=1, **kw):
        old = dict(os.environ)
        try:
            os.environ.clear()
            os.environ.update(self.env)
            return stalls.gather(str(self.state / "state/global"), days=days, now=self.now, **kw)
        finally:
            os.environ.clear()
            os.environ.update(old)


class Brief(Base):
    def test_nothing_to_report_prints_nothing(self):
        self.assertEqual(self.run_tool("--brief"), "")
        self.verdict(60, "silent")
        self.assertEqual(self.run_tool("--brief"), "")

    def test_the_whole_line(self):
        self.registry(41 * 60)
        self.dialog(9000)
        self.call(9000, 7260)
        self.verdict(600, "deny", "guard-review-threads")
        self.verdict(500, "deny", "guard-review-threads", "guard-disks")
        self.verdict(400, "ask", "guard-bypass-ruleset")
        self.assertEqual(
            self.run_tool("--brief").strip(),
            "Stalls: 1 session at a dialog now (alpha 41m) · 24h: 1 dialog answered by hand, 2h01 waited · "
            "languette: 2 denied, 1 asked (review-threads 2, bypass-ruleset 1)")

    def test_a_three_second_dialog_counts(self):
        self.dialog(100)
        self.call(100, 3)
        self.assertIn("1 dialog answered by hand, 3s", self.run_tool("--brief"))

    def test_past_its_budget_it_fails_and_prints_nothing(self):
        self.dialog(100)
        self.call(100, 3)
        self.assertEqual(self.run_tool("--brief", "--budget", "0", code=2), "")


class Join(Base):
    def one(self, **kw):
        [d] = self.gather(**kw)["dialogs"]
        return d

    def test_who_settled_it(self):
        for n, (decision, denial, by) in enumerate((
                (HAND, None, "hand"), ({"decision": "cancelled", "source": "user_abort"}, None, "hand"),
                (None, "user-rejected", "hand"),
                ({"decision": "accept", "source": "config", "reasonType": "classifier"}, None, "nobody"),
                ({"decision": "accept", "source": "hook"}, None, "nobody"))):
            sid = f"s{n}"
            self.dialog(500, sid=sid)
            self.call(500, 20, sid=sid, decision=decision, denial=denial)
            [d] = [d for d in self.gather()["dialogs"] if d["session"] == sid]
            self.assertEqual((d["by"], d["wait"]), (by, 20), (decision, denial))

    def test_the_cause(self):
        rule = {**HAND, "reasonCode": "subcommands:bashMiss:no-rule-match+rule:userSettings"}
        for sid, kw, cause in (("s1", {"reason": "guard-secrets: a value here"}, "guard-secrets"),
                               ("s2", {"reason": "Really run this?"}, "a hook"),
                               ("s3", {"decision": rule}, "a settings rule"), ("s4", {}, "no rule")):
            self.dialog(500, sid=sid)
            self.call(500, 20, sid=sid, **kw)
            [d] = [d for d in self.gather()["dialogs"] if d["session"] == sid]
            self.assertEqual(d["cause"], cause)

    def test_an_open_dialog_takes_its_cause_from_languettes_record(self):
        self.registry(300)
        self.dialog(300)
        self.call(300, call="open1")
        self.verdict(300, "ask", "guard-bypass-ruleset", call="open1")
        [w] = self.gather()["waiting"]
        self.assertEqual((w["cause"], round(w["wait"]), w["project"]), ("guard-bypass-ruleset", 300, "alpha"))

    def test_the_dialog_is_matched_to_its_own_call(self):
        self.call(210, 1, call="earlier")
        self.call(201, 90, call="mine", command="rm x")
        self.call(200, 5, call="other", command="ls")
        self.dialog(200, command="rm x")
        self.assertEqual(self.one()["wait"], 89)

    def test_a_dialog_that_queued_a_day_behind_another(self):
        self.call(90000, 89000, call="first", command="one")
        self.call(89999, 89100, call="second", command="two")
        self.dialog(90000, command="one")
        self.dialog(1000, command="two")
        self.assertEqual([d["wait"] for d in self.gather()["dialogs"]], [89000, 101])

    def test_a_sub_agents_dialog_is_in_its_own_transcript(self):
        self.dialog(100, agent="a1")
        self.call(100, 7, agent="a1")
        self.assertEqual(self.one()["wait"], 7)

    def test_a_long_transcript_is_read_from_near_the_dialog(self):
        path = self.home / ".claude/projects/-home-u-alpha" / f"{SID}.jsonl"
        self.write(path, [{"type": "user", "timestamp": when.stamp(self.now - 50000 + n).replace("Z", ".000Z"),
                           "message": {"content": "x" * 900}} for n in range(2000)])
        self.dialog(100)
        self.call(100, 7)
        self.assertEqual(self.one()["wait"], 7)
        with path.open("rb") as f:
            self.assertGreater(stalls._start(f, path.stat().st_size, self.now - 700), 0)

    def test_a_torn_line_and_a_session_with_no_transcript_are_survived(self):
        self.dialog(100)
        self.call(100, 7)
        self.dialog(100, sid="elsewhere")
        with (self.home / ".claude/projects/-home-u-alpha" / f"{SID}.jsonl").open("a") as f:
            f.write('{"type": "tool_use" "tool_use"\n')
        rep = self.gather()
        self.assertEqual((len(rep["dialogs"]), rep["elsewhere"]), (1, 1))

    def test_a_window_holds_what_was_answered_in_it(self):
        self.dialog(100000)
        self.call(100000, 99000)
        self.dialog(200000, sid="old")
        self.call(200000, 10, sid="old")
        rep = self.gather(days=7)
        self.assertEqual([d["wait"] for d in stalls.by_hand(rep, 1)], [99000])
        self.assertEqual(len(stalls.by_hand(rep, 7)), 2)


class Overdue(Base):
    def waits(self, floor=300):
        return [round(d["wait"]) for d in stalls.overdue(self.gather(), floor)]

    def test_answered_late_or_open_now(self):
        self.dialog(4000)
        self.call(4000, 301)
        self.dialog(3000, sid="quick")
        self.call(3000, 299, sid="quick")
        self.registry(600, sid="open")
        self.dialog(600, sid="open")
        self.call(600, sid="open")
        self.assertEqual(self.waits(), [301, 600])

    def test_the_longest_stall_is_not_lost_with_its_window(self):
        self.registry(200000, sid="stuck")
        self.dialog(200000, sid="stuck")
        self.call(200000, sid="stuck", call="c", reason="guard-secrets: a value here")
        old = self.now - 200000
        os.utime(self.home / ".claude/projects/-home-u-alpha/stuck.jsonl", (old, old))
        rep = self.gather()
        [d] = stalls.overdue(rep, 300)
        self.assertEqual((round(d["wait"]), d["cause"], d["end"]), (200000, "guard-secrets", None))
        self.assertEqual(rep["waiting"][0]["cause"], "guard-secrets")

    def test_a_waiting_session_whose_dialog_was_never_logged(self):
        self.registry(900, sid="unlogged")
        [d] = stalls.overdue(self.gather(), 300)
        self.assertEqual((round(d["wait"]), d["cause"], d["project"]), (900, "not on record", "alpha"))

    def test_a_dialog_nobody_settled_is_not_charged_for_the_commands_run(self):
        auto = {"decision": "accept", "source": "config"}
        self.dialog(4000)
        self.call(4000, 500, decision=auto, timeout=600000)
        self.dialog(4000, sid="stuck")
        self.call(4000, 500, sid="stuck", decision=auto)
        self.assertEqual(self.waits(), [500])

    def test_a_question_is_not_overdue(self):
        self.dialog(4000, tool="AskUserQuestion")
        self.call(4000, 3000, tool="AskUserQuestion")
        self.assertEqual(self.waits(), [])


class Report(Base):
    def test_what_is_left_out_of_the_count_is_said(self):
        self.dialog(4000, tool="AskUserQuestion")
        self.call(4000, 3000, tool="AskUserQuestion")
        self.dialog(400, sid="ended")
        self.call(400, sid="ended")
        self.dialog(400, sid="elsewhere")
        self.registry(60, sid="asks", waiting_for="input needed")
        out = self.run_tool()
        self.assertEqual(stalls.by_hand(self.gather(), 1), [])
        self.assertEqual([ln.split()[0] for ln in out.split("Not counted above")[1].splitlines()[2:5]], ["1"] * 3, out)
        self.assertIn("asks", out)
        self.assertEqual(self.run_tool("--brief"), "")


if __name__ == "__main__":
    unittest.main()
