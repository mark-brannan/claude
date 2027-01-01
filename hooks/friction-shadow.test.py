#!/usr/bin/env python3
# Tests for friction-shadow.py. Run: python3 hooks/friction-shadow.test.py
#
# Cost per push: under three seconds, a step in CI's existing tool-tests job.
# No case reaches a model: FRICTION_SHADOW_CLAUDE names a stub that logs its
# call and prints the CLI's result object. Every prompt here is invented.
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HOOK = Path(__file__).resolve().parent / "friction-shadow.py"
spec = importlib.util.spec_from_file_location("friction_shadow", HOOK)
fs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fs)

SID = "ab12cd34-0000-4000-8000-000000000000"
GOOD = {"note": "wants the chart", "steer": "override", "frustration": 1, "target": "agent",
        "meta": False, "jest": False, "machine": False, "unsure": False}
# The stub: one log line per call, then whatever $REPLY holds. $THEN runs first.
STUB = """#!/usr/bin/env python3
import json, os, subprocess, sys
body = sys.stdin.read()
with open(os.environ["STUB_LOG"], "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "stdin": body, "switch": os.environ.get("FRICTION_SHADOW")}) + "\\n")
if os.environ.get("THEN"):
    subprocess.run(json.loads(os.environ["THEN"]), check=True)
if os.environ.get("STUB_EXIT"):
    sys.exit(int(os.environ["STUB_EXIT"]))
print(json.dumps({"type": "result", "is_error": False, "result": os.environ["REPLY"], "total_cost_usd": 0.0004,
                  "usage": {"input_tokens": 9}, "modelUsage": {"claude-haiku-test": {}}}))
"""
N = iter(range(10 ** 6))


def user(text, **kw):
    n = next(N)
    return {"type": "user", "uuid": f"u{n}", "timestamp": f"2026-01-01T00:00:{n % 60:02d}.000Z", "promptSource": "typed",
            "origin": {"kind": "human"}, "message": {"role": "user", "content": text}, **kw}


def enqueue(text):
    return {"type": "queue-operation", "operation": "enqueue", "content": text}


def says(text):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def queued(text, kind="human", **kw):
    return {"type": "attachment", "uuid": f"q{next(N)}", "timestamp": "2026-01-01T00:01:00.000Z",
            "attachment": {"type": "queued_command", "commandMode": "prompt", "origin": {"kind": kind}, "prompt": text, **kw}}


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        repo = self.root / "state-repo"
        (repo / ".git").mkdir(parents=True)
        self.sd = repo / "state" / "global"
        self.stub, self.log = self.root / "claude", self.root / "calls"
        self.stub.write_text(STUB)
        self.stub.chmod(0o755)
        self.transcript = self.root / f"{SID}.jsonl"
        env = {"CLAUDE_STATE_REPO": str(repo), "HOME": str(self.root), "FRICTION_SHADOW_CLAUDE": str(self.stub),
               "FRICTION_SHADOW_DIR": str(self.root / "local"), "STUB_LOG": str(self.log), "REPLY": json.dumps(GOOD)}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        for k in ("FRICTION_SHADOW", "THEN", "STUB_EXIT"):
            os.environ.pop(k, None)
        on = self.switch({"friction_shadow": {"enabled": True}})  # not config.json's: turning it off there is no red build
        on.start()
        self.addCleanup(on.stop)

    def switch(self, cfg):
        return mock.patch.object(fs.config, "load", return_value=cfg)

    def write(self, *records):
        self.transcript.write_text("".join(json.dumps(r) + "\n" for r in records))

    def found(self, *records):
        self.write(*records)
        return fs.prompts(self.transcript)

    def run_it(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return fs.main(["--session", SID, "--transcript", str(self.transcript)])

    def rows(self, sub="friction-shadow", name=None):
        path = self.sd / "metrics" / sub / (name or f"ab/{SID}.jsonl")
        return [json.loads(ln) for ln in path.read_text().splitlines()] if path.exists() else []

    def calls(self):
        return [json.loads(ln) for ln in self.log.read_text().splitlines()] if self.log.exists() else []


class NoFilter(Case):
    def test_with_no_python_to_redact_with_nothing_is_sent_or_stored_and_it_is_traced(self):
        self.write(says("hello"), user("a prompt of mine"))
        for where in ("redact", "message"):  # no filter from the start, and one lost after the transcript was read
            with self.subTest(where), mock.patch.object(fs, where, side_effect=fs.Unavailable(where)):
                for _ in range(fs.TRIES + 1):
                    self.assertEqual(self.run_it(), 0)
                self.assertEqual((self.calls(), self.rows()), ([], []))
        self.assertEqual([r["error"] for r in self.rows("hook-errors")], ["Unavailable: redact", "Unavailable: message"])
        self.run_it()
        self.assertEqual(len(self.rows()), 1, "once a filter is there, the prompt is labelled")


class Extraction(Case):
    def test_a_prompt_with_and_without_an_enqueue(self):
        got = self.found(enqueue("add a chart"), user("add a chart"), says("Here is a table."), user("I asked for a chart"),
                         says("Chart added."))
        self.assertEqual([(p["prompt"], p["has_enqueue"], p["turn_index"]) for p in got],
                         [("add a chart", True, 0), ("I asked for a chart", False, None)])
        self.assertEqual((got[1]["prior"], got[1]["next"]), ("Here is a table.", "Chart added."))
        self.assertEqual(got[0]["next"], "Here is a table.")

    def test_turn_index_counts_records_as_jq_does(self):
        self.write(enqueue("one"), user("one"))
        self.transcript.write_text("\n" + self.transcript.read_text() + "\n" + json.dumps(enqueue("two")) + "\n"
                                   + json.dumps(user("two")) + "\n")
        self.assertEqual([p["turn_index"] for p in fs.prompts(self.transcript)], [0, 2])

    def test_a_prompt_typed_mid_turn_is_read_from_its_attachment(self):
        got = self.found(user("start"), says("Working."), enqueue("use the other port"), says("More."), queued("use the other port"))
        self.assertEqual([(p["prompt"], p["turn_index"]) for p in got], [("start", None), ("use the other port", 2)])
        self.assertEqual(got[1]["prior"], "Working.")  # what was on screen when it was typed

    def test_a_repeated_short_prompt_keeps_to_its_own_enqueue(self):
        got = self.found(user("yes"), says("Done."), says("Next?"), enqueue("yes"), user("yes"))
        self.assertEqual([p["turn_index"] for p in got], [None, 3])
        got = self.found(enqueue("yes"), user("yes"), says("Next?"), user("yes"))
        self.assertEqual([p["turn_index"] for p in got], [0, None])

    def test_prompts_waiting_together_each_get_their_own_enqueue(self):
        got = self.found(user("start"), enqueue("yes"), enqueue("go"), queued("yes"), queued("go"))
        self.assertEqual([p["turn_index"] for p in got], [None, 1, 2])
        got = self.found(enqueue("yes"), enqueue("go"), enqueue("yes"), queued("yes"), queued("go"), queued("yes"))
        self.assertEqual([p["turn_index"] for p in got], [0, 1, 2])

    def test_a_prompt_queued_again_is_joined_to_the_later_enqueue(self):
        got = self.found(enqueue("use the other port"), enqueue("use the other port"), user("use the other port"))
        self.assertEqual([p["turn_index"] for p in got], [1])
        got = self.found(enqueue("yes"), enqueue("yes"), user("yes"), enqueue("yes"), user("yes"))
        self.assertEqual([p["turn_index"] for p in got], [1, 3])

    def test_a_reminder_ahead_of_typed_text_comes_off(self):
        got = self.found(user("<system-reminder>be brief</system-reminder>\nrename it"))
        self.assertEqual([p["prompt"] for p in got], ["rename it"])

    def test_what_no_human_typed_is_left_out(self):
        result = [{"type": "tool_result", "content": "ok"}]
        for name, rec in {
            "task notification": user("<task-notification>done</task-notification>"),
            "task notification by origin": user("done", origin={"kind": "task-notification"}),
            "agent message": user("<agent-message from='x'>hi</agent-message>"),
            "cross-session message": user("<cross-session-message>hi</cross-session-message>"),
            "cross-session prose": user("Another Claude session sent a message: hi"),
            "peer origin": user("hi", origin={"kind": "peer"}),
            "system reminder": user("<system-reminder>be brief</system-reminder>"),
            "skill body": user("Base directory for this skill: /x"),
            "hand-back": user("[Subagent hand-back] done"),
            "sdk session": user("review this", origin=None, promptSource="sdk", turnOrigin="sdk"),
            "sdk with no turn origin": user("review this", origin=None, promptSource="sdk"),
            "template": user("Review this change for security issues"),
            "interrupt marker": user("[Request interrupted by user]"),
            "slash command": user("<command-name>/x</command-name>"),
            "meta": user("hi", isMeta=True),
            "compaction": user("hi", isCompactSummary=True),
            "sidechain": user("hi", isSidechain=True),
            "tool result": user(result),
            "queued notification": queued("done", kind="task-notification"),
            "queued peer": queued("hi", kind="peer"),
        }.items():
            with self.subTest(name):
                self.assertEqual(self.found(rec), [])

    def test_a_desktop_session_is_a_humans_though_the_sdk_sends_it(self):
        self.assertEqual(len(self.found(user("hi", promptSource="sdk", turnOrigin="human"))), 1)
        self.assertEqual(len(self.found(user("hi", promptSource="sdk", turnOrigin="human", origin=None))), 1)

    def test_an_interrupt_and_a_declined_call_belong_to_the_next_prompt_only(self):
        got = self.found(user("go"), user("[Request interrupted by user]", origin=None),
                         user([{"type": "tool_result", "content": "x"}], toolDenialKind="user-rejected", origin=None),
                         user("wait"), user("go on"))
        self.assertEqual([(p["interrupt"], p["declined"]) for p in got], [(False, False), (True, True), (False, False)])


class Answers(unittest.TestCase):
    def test_labels_inside_a_fence_are_read(self):
        got = fs.parse("Sure:\n```json\n" + json.dumps(GOOD) + "\n```")
        self.assertEqual((got["steer"], got["frustration"], got["target"], got["meta"]), ("override", 1, "agent", False))

    def test_anything_else_is_refused(self):
        for bad in (None, "", "no idea", "{not json}", "[1]", json.dumps({}), *(json.dumps({**GOOD, **change}) for change in (
                {"steer": "scold"}, {"frustration": 3}, {"frustration": True}, {"frustration": "1"}, {"target": "me"}, {"jest": "no"}))):
            with self.subTest(bad), self.assertRaises(fs.BadAnswer):
                fs.parse(bad)


class Runs(Case):
    def test_a_record_holds_the_labels_and_where_they_came_from(self):
        self.write(enqueue("I asked for a chart"), user("I asked for a chart"))
        self.assertEqual(self.run_it(), 0)
        (r,) = self.rows()
        self.assertEqual({k: r[k] for k in ("steer", "frustration", "target", "has_enqueue", "turn_index", "model", "session_id", "excerpt")},
                         {"steer": "override", "frustration": 1, "target": "agent", "has_enqueue": True, "turn_index": 0,
                          "model": "claude-haiku-test", "session_id": SID, "excerpt": "I asked for a chart"})
        self.assertEqual(r["guide"], fs.version(fs.guide()))
        self.assertTrue(r["uuid"] and r["ts"])
        (cost,) = self.rows("headless-runs", "friction-shadow.jsonl")
        self.assertEqual((cost["what"], cost["total_cost_usd"], cost["outcome"]), ("friction-shadow", 0.0004, "success"))

    def test_a_second_run_labels_nothing_new(self):
        self.write(user("one"), user("two"))
        self.run_it()
        self.run_it()
        self.assertEqual((len(self.rows()), len(self.calls())), (2, 2))
        with self.transcript.open("a") as f:
            f.write(json.dumps(user("three")) + "\n")
        self.run_it()
        self.assertEqual([r["excerpt"] for r in self.rows()], ["one", "two", "three"])

    def test_a_run_stops_at_the_cap_and_the_next_goes_on(self):
        self.write(*(user(f"prompt {i}") for i in range(fs.CAP + 1)))
        self.run_it()
        self.assertEqual(len(self.rows()), fs.CAP)
        self.run_it()
        self.assertEqual(len(self.rows()), fs.CAP + 1)

    def test_pastes_stay_out_of_the_excerpt(self):
        self.write(user("it fails\n<pasted_content>a log</pasted_content>\n```\ncode\n```\n> quoted"))
        self.run_it()
        self.assertEqual(self.rows()[0]["excerpt"], "it fails")

    def test_a_pasted_key_reaches_neither_the_excerpt_nor_the_model(self):
        # Long enough that each cut (the prior's tail, the next's head) falls
        # inside the block, where no BEGIN line is left to know it by.
        begin, end = ("-----%s RSA PRIVATE KEY-----" % w for w in ("BEGIN", "END"))
        block = "\n".join([begin, *["MIIbodyline"] * 300, end])
        named = "api_" + "key=" + "abcdef" + "123456"
        for name, prompt in {"whole": block, "no end": block[:2000], "quoted": block.replace("\n", "\n> ")}.items():
            with self.subTest(name):
                self.write(says(f"It holds:\n{block}\nand {named}"), user(f"use this {named}\n{prompt}"), says(f"Using\n{block}"))
                self.run_it()
                sent, kept = self.calls()[-1]["stdin"], self.rows()[-1]
                for secret in ("MIIbodyline", "abcdef" + "123456"):
                    self.assertNotIn(secret, sent)
                    self.assertNotIn(secret, json.dumps(kept))
                self.assertIn("use this", sent)
                self.assertTrue(kept["excerpt"].startswith("use this"))
        self.assertEqual(len(self.calls()), 3)

    def test_a_label_ahead_of_a_block_does_not_hide_the_block(self):
        # The label's redaction takes the next word for the value, which here is the block's opening mark.
        value = "hunter" + "2hunter2"
        for name, block in {"paste": f'<pasted_content id="1">\n{value}\n</pasted_content>',
                            "paste with an id on both marks": f'<pasted_content id="1">\n{value}\n</pasted_content id="1">',
                            "paste holding a paste": '<pasted_content id="1">\n<pasted_content id="2">\nx\n</pasted_content id="2">\n'
                                                     f'{value}\n</pasted_content id="1">',
                            "tilde fence": f"~~~text\n{value}\n~~~", "fence": f"```text\n{value}\n```",
                            "fence holding a backtick": f"```text\n`{value}`\n```"}.items():
            with self.subTest(name):
                said = f"password:\n{block}\nthen restart"
                self.write(says(said), user(said), says(said))
                self.run_it()
                sent, kept = self.calls()[-1]["stdin"], self.rows()[-1]
                self.assertNotIn(value, sent)
                self.assertNotIn(value, json.dumps(kept))
                self.assertEqual(sent.count("then restart"), 3)
                self.assertTrue(kept["excerpt"].endswith("then restart"))
        self.assertEqual(len(self.calls()), 6)

    def test_a_block_that_never_closes_goes_to_the_end(self):
        value = "hunter" + "2hunter2"
        for mark in ('<pasted_content id="1">', "```text"):
            with self.subTest(mark):
                self.write(user(f"it fails, password:\n{mark}\nfirst\n{value}"))
                self.run_it()
                self.assertNotIn(value, self.calls()[-1]["stdin"] + json.dumps(self.rows()[-1]))
                self.assertTrue(self.rows()[-1]["excerpt"].startswith("it fails"))

    def test_a_dropped_quote_does_not_bring_a_value_back_beside_its_label(self):
        value = "hunter" + "2hunter2"
        self.write(user(f"password:\n> which one?\n{value}\nthen restart"))
        self.run_it()
        self.assertEqual(self.rows()[0]["excerpt"], "password:\n[redacted]\nthen restart")

    def test_a_failing_call_exits_0_writes_nothing_and_is_traced(self):
        self.write(user("one"), user("two"))
        os.environ["STUB_EXIT"] = "1"
        self.assertEqual(self.run_it(), 0)
        self.assertEqual((self.rows(), len(self.calls())), ([], 1))  # the second would fare no better
        self.assertEqual([r["hook"] for r in self.rows("hook-errors")], ["friction-shadow"])

    def test_a_claude_off_path_is_found_where_the_installer_puts_it(self):
        own = self.root / ".local" / "bin" / "claude"
        own.parent.mkdir(parents=True)
        shutil.copy(self.stub, own)
        del os.environ["FRICTION_SHADOW_CLAUDE"]
        self.write(user("chart"))
        with mock.patch.object(fs.shutil, "which", return_value=None):
            self.run_it()
        self.assertEqual(len(self.rows()), 1)

    def test_a_claude_that_will_not_start_costs_the_prompt_no_try(self):
        self.write(user("chart"))
        with mock.patch.dict(os.environ, {"FRICTION_SHADOW_CLAUDE": str(self.root / "absent")}):
            for _ in range(fs.TRIES + 1):
                self.run_it()
        self.assertIn("did not start", self.rows("hook-errors")[0]["error"])
        self.run_it()
        self.assertEqual(len(self.rows()), 1)

    def test_a_malformed_answer_is_tried_a_bounded_number_of_times(self):
        self.write(user("one"))
        os.environ["REPLY"] = "I would say override"
        for _ in range(fs.TRIES + 2):
            self.run_it()
        self.assertEqual((self.rows(), len(self.calls())), ([], fs.TRIES))

    def test_a_retry_that_answers_is_kept_and_its_count_dropped(self):
        self.write(user("one"))
        with mock.patch.dict(os.environ, {"REPLY": "?"}):
            self.run_it()
        self.run_it()
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(list((self.root / "local").glob("*.json")), [])

    def test_a_call_past_the_timeout_fails(self):
        self.write(user("one"))
        os.environ["THEN"] = json.dumps(["sleep", "5"])
        t = time.monotonic()
        with mock.patch.object(fs, "CALL_SECS", 0.5):
            self.run_it()
        self.assertLess(time.monotonic() - t, 4)
        self.assertEqual(self.rows(), [])

    def test_a_call_past_the_timeout_leaves_nothing_running(self):
        self.write(user("one"))
        pid = self.root / "pid"
        os.environ["THEN"] = json.dumps(["sh", "-c", f"echo $$ > {pid}.new; mv {pid}.new {pid}; exec sleep 30"])
        with mock.patch.object(fs, "CALL_SECS", 2):
            self.run_it()
        child = int(pid.read_text())
        until = time.monotonic() + 5  # killed at once, gone when init has reaped it
        while time.monotonic() < until:
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        os.kill(child, 9)
        self.fail("what the call started outlived it")

    def test_a_run_that_finds_the_session_locked_does_nothing(self):
        self.write(user("one"))
        with fs.session_lock(SID) as held:
            self.assertEqual(held, {})
            self.run_it()
            self.assertEqual(self.calls(), [])
        self.run_it()
        self.assertEqual(len(self.rows()), 1)

    def test_a_run_that_finds_the_machine_taken_leaves_the_prompt_for_later(self):
        self.write(user("one"))
        (self.root / "local").mkdir()
        with fs.machine_lock() as mine:
            self.assertTrue(mine)
            self.run_it()
        self.assertEqual((self.calls(), list((self.root / "local").glob("*.json"))), ([], []))
        self.run_it()
        self.assertEqual(len(self.rows()), 1)

    def test_a_machine_short_of_memory_is_left_alone(self):
        self.write(user("one"))
        proc = self.root / "proc"
        proc.mkdir()
        cfg = {"friction_shadow": {"enabled": True}, "memory": {"floor_gb": 3.0}}
        with mock.patch.dict(os.environ, {"CLAUDE_PROC": str(proc)}), self.switch(cfg):
            (proc / "meminfo").write_text("MemAvailable: 1000000 kB\nSwapFree: 1000000 kB\n")
            self.run_it()
            self.assertEqual((self.calls(), list((self.root / "local").glob("*.json"))), ([], []))
            (proc / "meminfo").write_text("MemAvailable: 9000000 kB\nSwapFree: 0 kB\n")
            self.run_it()
        self.assertEqual(len(self.rows()), 1)

    def test_a_resumed_session_does_not_pay_again_for_the_first_ones_prompts(self):
        self.write(user("one"))
        self.run_it()
        with self.transcript.open("a") as f:
            f.write(json.dumps(user("two")) + "\n")
        other = "cd34ef56-0000-4000-8000-000000000000"
        fs.main(["--session", other, "--transcript", str(self.transcript)])
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual([r["excerpt"] for r in self.rows(name=f"cd/{other}.jsonl")], ["two"])

    def test_a_prompt_that_lands_during_a_call_is_labelled_by_the_same_run(self):
        self.write(user("one"))
        add = f"open({str(self.transcript)!r}, 'a').write({json.dumps(user('two'))!r} + '\\n')"
        os.environ["THEN"] = json.dumps([sys.executable, "-c", add])
        with mock.patch.object(fs, "CAP", 2):
            self.run_it()
        self.assertEqual([r["excerpt"] for r in self.rows()], ["one", "two"])

    def test_no_state_repo_means_nothing_is_written(self):
        self.write(user("one"))
        with mock.patch.object(fs.state, "state_dir_or_none", return_value=None):
            self.run_it()
        self.assertEqual(self.calls(), [])


class Switches(Case):
    def test_the_config_switch(self):
        self.write(user("one"))
        for cfg in ({"friction_shadow": {"enabled": False}}, {"friction_shadow": {"enabled": "true"}}, {}):
            with self.subTest(cfg), self.switch(cfg):
                self.assertEqual(self.run_it(), 0)
                self.assertEqual(self.calls(), [])

    def test_the_off_file(self):
        self.write(user("one"), user("two"))
        off = self.root / "local" / "off"
        off.parent.mkdir()
        off.touch()
        self.run_it()
        self.assertEqual(self.calls(), [])
        self.assertIn(str(off), fs.report(7))
        off.unlink()
        os.environ["THEN"] = json.dumps(["touch", str(off)])
        self.run_it()
        self.assertEqual(len(self.calls()), 1)  # thrown during a run, it stops the next call

    def test_the_environment_switch(self):
        self.write(user("one"))
        with mock.patch.dict(os.environ, {"FRICTION_SHADOW": "off"}):
            self.run_it()
        self.assertEqual(self.calls(), [])

    def test_the_model_call_loads_no_settings_and_carries_the_off_switch(self):
        self.write(user("one"))
        self.run_it()
        (call,) = self.calls()
        argv = call["argv"]
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "")
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertIn("--no-session-persistence", argv)
        self.assertEqual(call["switch"], "off")

    def test_a_shadow_started_from_inside_the_model_call_asks_nothing(self):
        # The stub plays a headless session whose Stop hook did run: it starts
        # the shadow on another session's transcript, under the inherited switch.
        # A copy beside a config.json that says on, so only the inheritance stops it.
        shutil.copytree(HOOK.parent.parent / "lib", self.root / "lib")
        (self.root / "hooks").mkdir()
        shutil.copy(HOOK, self.root / "hooks")
        (self.root / "config.json").write_text('{"friction_shadow": {"enabled": true}}')
        nested = [sys.executable, str(self.root / "hooks" / HOOK.name), "--session", "cd34", "--transcript", str(self.transcript)]
        self.write(user("one"))
        os.environ["THEN"] = json.dumps(nested)
        self.run_it()
        self.assertEqual((len(self.calls()), len(self.rows())), (1, 1))
        del os.environ["THEN"]
        self.write(user("two"))
        subprocess.run(nested, check=True)  # the same command outside a model call does label
        self.assertEqual(len(self.calls()), 2)


class Report(Case):
    def test_the_two_are_joined_by_prompt(self):
        def shadow(i, steer="none", f=0, **kw):
            return {"uuid": f"u{i}", "ts": "2026-01-02T00:00:00.000Z", "turn_index": i, "has_enqueue": i is not None,
                    "steer": steer, "frustration": f, **kw}

        for sub, rows in (("friction-shadow", [shadow(1, "rebuke", 2), shadow(5, "override"), shadow(9), shadow(None, f=1),
                                               shadow(13, "rebuke", 2, machine=True),
                                               {**shadow(17, "rebuke"), "ts": "2025-01-01T00:00:00.000Z"}]),
                          ("friction", [{"turn_index": 1, "type": "override"}, {"turn_index": 9, "type": "rebuke"},
                                        {"turn_index": 5, "type": "self_report"}, {"turn_index": 13, "type": "rebuke"},
                                        {"turn_index": 21, "type": "override"}])):
            path = self.sd / "metrics" / sub / "ab" / f"{SID}.jsonl"
            path.parent.mkdir(parents=True)
            path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        lines = fs.report(7, now=fs.when.epoch("2026-01-03T00:00:00Z")).splitlines()
        self.assertEqual(lines[1].split(), ["ab12cd34", "4", "1", "0/1/1", "0/1/1", "1", "1", "2", "1"])
        self.assertEqual(lines[2].split(), ["total", *lines[1].split()[1:]])
        self.assertIn(" 2 regex events", lines[-2])  # one on a machine's text, one on a prompt never labelled

    def test_a_prompt_two_sessions_labelled_counts_once(self):
        for sid in ("ab12", "cd34"):
            path = self.sd / "metrics" / "friction-shadow" / sid[:2] / f"{sid}.jsonl"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"uuid": "u1", "ts": "2026-01-02T00:00:00.000Z", "turn_index": None, "steer": "none",
                                        "frustration": 0}) + "\n")
        lines = fs.report(7, now=fs.when.epoch("2026-01-03T00:00:00Z")).splitlines()
        self.assertEqual([ln.split()[:2] for ln in lines[1:3]], [["ab12", "1"], ["total", "1"]])

    def test_an_empty_window_says_so(self):
        self.assertIn("no prompt labelled", fs.report(7))


if __name__ == "__main__":
    unittest.main()
