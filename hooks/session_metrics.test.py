#!/usr/bin/env python3
# Tests for session_metrics.py. metrics-junk.test.py covers junk decisions, and
# lib/claude_costing.test.py every model's price.
# Run: python3 hooks/session_metrics.test.py
#
# Cost per push: under a second, a suite in CI's existing tool-tests job.
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
MODULE = Path(__file__).resolve().parent / "session_metrics.py"
sys.path.insert(0, str(MODULE.parent))
import session_metrics  # noqa: E402

MTOK = 1_000_000


def derive(records, subs=(), guards=None):
    """What session_metrics makes of a transcript. subs is the records of its
    sub-agents' transcripts, guards languette's call id -> guard names."""
    return session_metrics.derive(lines(records).encode(), lines(subs).encode(), guards)


def lines(values):
    return "".join(json.dumps(v) + "\n" for v in values)


def session(records, **kw):
    return derive(records, **kw)["session"]


def friction(*records):
    return session(records)["friction"]["total"]


def each(check, table):
    """A class decorator: one named test per row of table, calling check on it."""
    def add(cls):
        for name, args in table.items():
            row = args if isinstance(args, tuple) else (args,)
            setattr(cls, f"test_{name}", lambda self, row=row: check(self, *row))
        return cls
    return add


# --- transcript records ------------------------------------------------------

def enqueue(text, ts="2026-09-22T00:00:01.000Z"):
    return {"type": "queue-operation", "operation": "enqueue", "timestamp": ts, "content": text}


def reply(text="Done."):
    return {"type": "assistant", "uuid": "a", "timestamp": "2026-09-22T00:00:00.000Z",
            "message": {"model": "m", "role": "assistant", "content": [{"type": "text", "text": text}]}}


def mtok(model, uuid, **extra):
    """A message with 1M tokens in every usage bucket, so its cost is the
    per-MTok price sheet, readable by eye."""
    return {"type": "assistant", "uuid": uuid, "timestamp": "2026-09-22T00:00:00.000Z",
            "message": {"model": model, "role": "assistant", "content": [{"type": "text", "text": "x"}],
                        "usage": {"input_tokens": MTOK, "output_tokens": MTOK, "cache_read_input_tokens": MTOK,
                                  "cache_creation": {"ephemeral_1h_input_tokens": MTOK}}},
            **extra}


def request(rid, prompt=0, read=0, creation=0, output=0, sidechain=False):
    return {"type": "assistant", "timestamp": "2026-09-09T10:00:00.000Z", "requestId": rid,
            "isSidechain": sidechain,
            "message": {"model": "claude-opus-5", "role": "assistant", "content": [{"type": "text", "text": "ok"}],
                        "usage": {"input_tokens": prompt, "cache_read_input_tokens": read,
                                  "cache_creation_input_tokens": creation, "output_tokens": output}}}


def tool_use(name, tool_input):
    return {"type": "assistant", "uuid": f"u{name}", "timestamp": "2026-09-09T10:00:01.000Z",
            "message": {"model": "claude-opus-5", "role": "assistant",
                        "content": [{"type": "tool_use", "id": "t", "name": name, "input": tool_input}]}}


def tool_output(text):
    return {"type": "user", "uuid": "t", "timestamp": "2026-09-22T00:00:01.000Z",
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "x", "content": text}]}}


def denied(call, command, uuids, rid, **extra):
    """A Bash call and the record of its refusal."""
    return [{"type": "assistant", "uuid": uuids[0], "requestId": rid, "timestamp": "2026-09-22T00:00:02.000Z",
             "message": {"role": "assistant", "content": [
                 {"type": "tool_use", "id": call, "name": "Bash", "input": {"command": command}}]}, **extra},
            {"type": "user", "uuid": uuids[1], "timestamp": "2026-09-22T00:00:03.000Z",
             "toolDenialKind": "permission-rule",
             "message": {"role": "user", "content": [
                 {"type": "tool_result", "tool_use_id": call, "content": "no-rm-tree fired"}]}, **extra}]


HUMAN = {"kind": "human"}


def sdk_prompt(text, origin=None):
    """A prompt as a script-driven session (`claude -p`, the SDK) leaves it: its
    enqueue, then a record with promptSource "sdk" and no origin. A person's
    prompt in the desktop app carries origin.kind "human"."""
    record = {"type": "user", "uuid": "p", "isSidechain": False, "timestamp": "2026-09-22T00:00:01.000Z",
              "promptSource": "sdk", "turnOrigin": "sdk", "message": {"role": "user", "content": text}}
    if origin:
        record["origin"] = origin
    return [enqueue(text), record]


# --- cost --------------------------------------------------------------------

def priced(self, model, dollars):
    self.assertEqual(session([mtok(model, "one")])["cost_usd_by_model"], {model: dollars})


# Exact dollars, not "more than zero": a model with no price entry once fell
# through to a cheaper one, and the record read as a real figure at half the
# true cost. Input + 1h cache write + cache read + output, 1 MTok of each.
@each(priced, {
    "fable_5_1_is_priced_at_list": ("claude-fable-5-1", 80.25),  # 10 + 20 + 0.25 + 50
    "fable_5_is_priced_at_list": ("claude-fable-5", 81),  # 10 + 20 + 1.00 + 50
    "opus_5_is_priced_at_list": ("claude-opus-5", 40.5),  # 5 + 10 + 0.50 + 25
    "sonnet_5_is_priced_at_list": ("claude-sonnet-5", 16.2),  # 2 + 4 + 0.20 + 10
    "sonnet_4_6_is_priced_at_list": ("claude-sonnet-4-6", 24.3),  # 3 + 6 + 0.30 + 15
    "haiku_4_5_is_priced_at_list": ("claude-haiku-4-5-20251001", 8.1),  # 1 + 2 + 0.10 + 5
    "unknown_model_costs_the_most_expensive_tier": ("claude-notyetreleased-9", 81),
})
class PriceSheetTest(unittest.TestCase):
    pass


class CostTest(unittest.TestCase):
    TWO = [mtok("claude-fable-5-1", "a"), mtok("claude-sonnet-5", "b")]

    def test_each_model_is_priced_at_its_own_rate(self):
        self.assertEqual(session(self.TWO)["cost_usd_by_model"],
                         {"claude-fable-5-1": 80.25, "claude-sonnet-5": 16.2})

    def test_session_total_is_the_sum_over_models(self):
        self.assertEqual(session(self.TWO)["cost_usd"], 96.45)

    def test_no_assistant_turn_costs_nothing(self):
        self.assertEqual(session([enqueue("hi")])["cost_usd"], 0)


# --- context_peak ------------------------------------------------------------

class ContextPeakTest(unittest.TestCase):
    def peak(self, *records):
        return session(records)["context_peak"]

    def test_prompt_parts_and_response_all_count(self):
        self.assertEqual(self.peak(request("r0", 100, 5000, 400, 60)), 5560)

    def test_sidechain_request_never_sets_the_peak(self):
        # a sub-agent's window is its own, not this session's
        self.assertEqual(self.peak(request("r0", read=20000), request("r1", read=900000, sidechain=True)), 20000)

    def test_a_reset_window_still_reports_its_peak(self):
        self.assertEqual(self.peak(request("r0", read=150000), request("r1", read=12000)), 150000)

    def test_no_assistant_usage_reads_zero_not_null(self):
        self.assertEqual(self.peak(enqueue("go on")), 0)


# --- curia_refs: prompts name a curia; tool calls only read one --------------

class CuriaRefsTest(unittest.TestCase):
    def test_a_prompt_names_a_curia_once_in_first_named_order(self):
        self.assertEqual(session([enqueue("confer one-question, then /curia two-question"),
                                  enqueue("see state/global/curia/one-question/roll.md again")])["curia_refs"],
                         ["one-question", "two-question"])

    def test_a_cat_ls_or_read_of_a_roll_names_nothing(self):
        self.assertEqual(session([
            enqueue("what is open on the board?"),
            tool_use("Bash", {"command": "cat state/global/curia/one-question/roll.md; ls state/global/curia/"}),
            tool_use("Read", {"file_path": "/x/state/global/curia/two-question/roll.md"})])["curia_refs"], [])


# --- prompt_span_seconds: the denominator of decisions per session-hour ------

class PromptSpanTest(unittest.TestCase):
    FIRST = enqueue("go", "2026-09-09T10:00:00.000Z")

    def test_one_prompt_has_no_span(self):
        self.assertEqual(session([self.FIRST])["prompt_span_seconds"], 0)

    def test_span_ends_at_the_last_prompt_not_the_agents_last_event(self):
        late = {**request("late", prompt=1, output=1), "timestamp": "2026-09-09T12:00:00.000Z"}
        self.assertEqual(session([self.FIRST, enqueue("go", "2026-09-09T11:10:00.000Z"),
                                  late])["prompt_span_seconds"], 4200)


# --- friction: only the user's own prompts count -----------------------------

def scores(self, text, want):
    """text as the second prompt of a session, with a reply after it"""
    self.assertEqual(friction(enqueue("please fix the thing"), reply(), enqueue(text), reply()), want, text)


def rebuke(self, text):
    scores(self, text, 1)


def calm(self, text):
    scores(self, text, 0)


class LastTurnTest(unittest.TestCase):
    """claude#200: a rebuke with no assistant reply after it still scores."""

    def tail(self, text):
        return friction(enqueue("please fix the thing"), reply(), enqueue(text))

    def test_rebuke_followed_by_a_reply_counts(self):
        rebuke(self, "you idiot")

    def test_rebuke_with_no_reply_after_it_counts(self):
        self.assertEqual(self.tail("you idiot"), 1)

    def test_calm_last_turn_with_no_reply_is_not_friction(self):
        self.assertEqual(self.tail("thanks, looks good"), 0)


NOT_ASKED = "no, that's not what I asked for"
SHOUTED = "no, that is NOT what I asked for, you idiot"


# Sub-agent hand-backs and injected system text are enqueued like prompts.
@each(scores, {
    "a_real_rebuke_counts": (NOT_ASKED, 1),
    "a_task_notification_is_not_a_rebuke": (f"<task-notification>{NOT_ASKED}</task-notification>", 0),
    "an_agent_message_is_not_a_rebuke": (f"<agent-message from=x>{NOT_ASKED}</agent-message>", 0),
    "a_system_reminder_is_not_a_rebuke": (f"<system-reminder>{NOT_ASKED}</system-reminder>", 0),
    "a_cross_session_message_is_not_a_rebuke":
        (f'<cross-session-message from="x">{SHOUTED}</cross-session-message>', 0),
    "another_sessions_message_is_not_a_rebuke": (f"Another Claude session sent a message:\n{SHOUTED}", 0),
    "a_skill_body_is_not_a_rebuke":
        ("Base directory for this skill: /x\nNEVER MUST ALWAYS, no, that is not what I asked for", 0),
    "a_subagent_hand_back_is_not_a_rebuke": ("[Subagent hand-back] you idiot, NEVER MUST ALWAYS", 0),
    "a_notification_then_a_reminder_is_not_a_rebuke":
        ("<task-notification>\nsummary\n</task-notification>\n"
         "<system-reminder>\nHIGH SSRF IDOR\n</system-reminder>", 0),
    "a_rebuke_that_mentions_a_hand_back_still_counts":
        ("no, that is not what I asked for, the [Subagent hand-back] was wrong", 1),
})
class HarnessTextTest(unittest.TestCase):
    pass


# Real phrasings, shortened, that once went uncounted.
@each(rebuke, {
    "rebuke_ugh": "ugh...that's a bit of a toil change for me.",
    "rebuke_dont_fucking_create_labels":
        "Don't fucking create labels without having a design conversation with me!  "
        "That's ad hoc changing loop 2!!!",
    "rebuke_dont_undo_it_either": "don't undi it either!",
    "rebuke_wtf_lower_case": "wtf",
    "rebuke_wtf_upper_case": "WTF, this PR is huge.",
    "rebuke_dammit": "DAMMIT.  That is wrong.",
    "rebuke_i_hate_that": "I hate that!  Do an assessment and don't just hedge.",
    "rebuke_sigh": "*Sigh*  Please check the comments.",
    "rebuke_isnt_quite_what_i_asked": "this isn't quite what I asked.",
    "rebuke_i_asked_a_question": "I asked a question",
    "rebuke_why_didnt_you": "why didn't you resolve the thread?",
    "rebuke_asked_twice_already": "I've asked for this twice already and it's still wrong.",
    "rebuke_arg": "arg!  Please try again.",
    "rebuke_so_pissed": "I'm so pissed",
    "rebuke_too_much_shit": "that's too much shit that doesn't matter",
})
class RebukePhrasingTest(unittest.TestCase):
    pass


@each(calm, {
    "calm_dont_worry_about": "Don't worry about the npm deprecation.",
    "calm_i_asked_because": "I asked for it because we had a gap.",
    "calm_one_capitalised_not": "The issue is NOT in the parser, it is in the lexer.",
    "calm_hello": "hello, can you continue?",
    "calm_make_it_so": "Make it so, yes!",
    "calm_dont_forget": "Don't forget to rerun it, thanks!",
    "calm_stop_there_great_work": "Stop there for now, great work!",
    "calm_why_did_you_pick": "why did you pick the second option?",
    "calm_never_mind": "Never mind!",
    "calm_dont_worry": "Don't worry!",
    "calm_the_mistake_in_the_lexer": "the mistake in the lexer is a missing escape",
    "calm_archive_said_before": "the archive said that before",
    # A script or the harness wrote these, however loud their capitals.
    "security_review_template_is_not_a_rebuke":
        "Review this change for security vulnerabilities. CRITICAL HIGH MEDIUM",
    "a_prompt_opening_on_a_heading_is_not_a_rebuke": "## Why  NEVER MUST SHOULD",
})
class CalmPhrasingTest(unittest.TestCase):
    pass


class PasteTest(unittest.TestCase):
    """A paste is not the user speaking; the words typed after it are."""

    def test_a_pasted_block_is_not_a_rebuke(self):
        calm(self, '<pasted_content id="a">\nNEVER, you idiot\n</pasted_content>')

    def test_words_after_a_paste_still_count(self):
        rebuke(self, '<pasted_content id="a">\nlog\n</pasted_content>\nyou idiot, I said revert it')


class ScriptDrivenTest(unittest.TestCase):
    """A session holding only prompts a program wrote has no friction."""

    GRADER = ("You grade one answer. Read the situation and the agent's answer, then reply with JSON.\n"
              "ANSWER, SITUATION, JSON")
    ANGRY = "you idiot, no, that is not what I asked for"

    def test_a_script_driven_prompt_is_not_a_rebuke(self):
        self.assertEqual(friction(*sdk_prompt(self.GRADER), reply()), 0)

    def test_the_same_text_from_a_person_at_the_desktop_is(self):
        self.assertEqual(friction(*sdk_prompt(self.GRADER, HUMAN), reply()), 1)

    def test_an_angry_script_driven_prompt_is_still_not_the_user(self):
        self.assertEqual(friction(*sdk_prompt(self.ANGRY), reply()), 0)

    def test_a_persons_rebuke_in_a_desktop_session_counts(self):
        self.assertEqual(friction(*sdk_prompt(self.ANGRY, HUMAN), reply()), 1)

    # One prompt that is a person's makes the session a person's: every prompt
    # is read, the grader's capitals and the rebuke alike.
    def test_one_human_prompt_makes_the_session_a_persons(self):
        self.assertEqual(friction(*sdk_prompt(self.GRADER), reply(),
                                  *sdk_prompt("you idiot", HUMAN), reply()), 2)

    def test_a_prompt_without_prompt_source_keeps_the_session_a_persons(self):
        queued, record = sdk_prompt("you idiot")
        del record["promptSource"], record["turnOrigin"]  # an older or resumed transcript
        self.assertEqual(friction(*sdk_prompt(self.GRADER), reply(), queued, record, reply()), 2)

    def test_an_sdk_prompt_whose_turn_origin_is_human_counts(self):
        queued, record = sdk_prompt("you idiot, revert it")
        record["turnOrigin"] = "human"
        self.assertEqual(friction(queued, record, reply()), 1)

    # The skip covers events the prompt's own text did not make: a reply that
    # opens by conceding, and the agent owning a mistake.
    def after_rollback(self, origin, text):
        return session([*sdk_prompt("now do the rollback step", origin), reply(text)])["friction"]

    def test_a_reply_opening_fair_in_a_script_driven_session_is_no_event(self):
        self.assertEqual(self.after_rollback(None, "Fair, I missed the rollback step.")["total"], 0)

    def test_a_reply_opening_fair_in_a_persons_session_is_an_event(self):
        self.assertEqual(self.after_rollback(HUMAN, "Fair, I missed the rollback step.")["total"], 1)

    def test_a_self_report_in_a_script_driven_session_is_not_recorded(self):
        self.assertEqual(self.after_rollback(None, "My mistake, the answer is B.")["self_report"], 0)

    def test_a_self_report_in_a_persons_session_is_recorded(self):
        self.assertEqual(self.after_rollback(HUMAN, "My mistake, the answer is B.")["self_report"], 1)

    def test_a_notification_among_sdk_prompts_keeps_the_session_a_persons(self):
        notification = sdk_prompt("done", {"kind": "task-notification"})[1]
        self.assertEqual(friction(*sdk_prompt(self.GRADER), reply(), notification), 1)


class ExcerptRedactionTest(unittest.TestCase):
    def question(self, text):
        return derive([enqueue("go"), reply(text), enqueue("yes")])["decisions"][0]["question"]

    def test_a_url_password_leaves_a_decision_excerpt(self):
        pw = "hunter" + "22"
        self.assertEqual(self.question("Connect to postgres://me:%s@db/x?" % pw),
                         "Connect to postgres://[redacted]@db/x?")

    def test_an_authorization_header_leaves_a_decision_excerpt(self):
        value = "bWU6aHVu" + "dGVyMjI="
        for text, want in (("Send Authorization: Basic %s now?", "Send Authorization: Basic [redacted] now?"),
                           ('Send {"Authorization": "token %s"} now?', 'Send {"Authorization": "token [redacted]"} now?')):
            with self.subTest(want):
                self.assertEqual(self.question(text % value), want)


class ToolEchoTest(unittest.TestCase):
    """A line a tool printed is a paste only if it was printed before the turn."""

    PISSED = "I'm so fucking pissed"

    def test_words_echoed_by_a_later_tool_result_still_count(self):
        self.assertEqual(friction(enqueue("please fix the thing"), reply(),
                                  enqueue(self.PISSED), reply(), tool_output(self.PISSED)), 1)

    def test_a_line_pasted_from_earlier_tool_output_is_stripped(self):
        self.assertEqual(friction(enqueue("please fix the thing"), tool_output(self.PISSED), reply(),
                                  enqueue(self.PISSED), reply()), 0)


# --- sub-agent transcripts, which are files of their own ---------------------

class SubagentCostTest(unittest.TestCase):
    MODEL = "claude-opus-4-8"
    MAIN = [mtok(MODEL, "m1", requestId="r1")]

    def test_no_subagent_file_leaves_no_subagent_turns(self):
        s = session(self.MAIN)
        self.assertEqual((s["subagent_turns"], s["assistant_turns"]), (0, 1))

    def test_a_subagent_request_is_added_and_a_duplicate_id_is_not(self):
        s = session(self.MAIN, subs=[mtok(self.MODEL, "s1", requestId="r2", isSidechain=True),
                                     mtok(self.MODEL, "m1", requestId="r1", isSidechain=True)])
        self.assertEqual((s["cost_usd"], s["subagent_turns"], s["assistant_turns"]),
                         (session(self.MAIN)["cost_usd"] * 2, 1, 1))


class BlockedTest(unittest.TestCase):
    """claude#363: a refused call is counted once, wherever its record lies."""

    CLEAN = [mtok("claude-opus-4-8", "m1", requestId="r1")]
    SUB = denied("tu1", "rm -rf x", ("s1", "s2"), "r2", isSidechain=True)
    MAIN = denied("tu9", "rm -rf y", ("m1", "m2"), "r1")
    # A fork inherits its parent's records, and a resumed agent may log its own twice.
    REPEATED = MAIN * 2 + SUB * 2

    def blocked(self, records, *fields, **kw):
        b = session(records, **kw)["blocked"]
        return [b[f] for f in fields]

    def test_no_subagent_file_no_denial(self):
        self.assertEqual(self.blocked(self.CLEAN, "total", "rule"), [0, 0])

    def test_a_subagent_denial_counts_under_rule_with_its_tool_named(self):
        out = derive(self.CLEAN, subs=self.SUB)
        b = out["session"]["blocked"]
        self.assertEqual([b["total"], b["rule"], out["blocked"][0]["tool"], out["blocked"][0]["target"]],
                         [1, 1, "Bash", "rm -rf x"])

    def test_main_file_alone_has_one_denial(self):
        self.assertEqual(self.blocked(self.MAIN, "total"), [1])

    def test_repeated_records_count_once(self):
        self.assertEqual(self.blocked(self.MAIN, "total", "rule", subs=self.REPEATED), [2, 2])

    # languette's record relabels a denial and never adds one: tu1 is its, tu9 is not.
    def test_a_denial_in_the_languette_record_counts_under_guard(self):
        self.assertEqual(self.blocked(self.MAIN, "total", "guard", "rule", "guards",
                                      subs=self.REPEATED, guards={"tu1": ["no-rm-tree"]}),
                         [2, 1, 1, {"no-rm-tree": 1}])

    def test_with_no_languette_record_nothing_is_labelled_guard(self):
        self.assertEqual(self.blocked(self.MAIN, "total", "guard", "rule", "guards", subs=self.REPEATED),
                         [2, 0, 2, {}])


# --- decisions: which questions reach the user, and what each costs ----------

def ask(*questions):
    return tool_use("AskUserQuestion", {"questions": [{"question": q} for q in questions]})


EDIT = tool_use("Edit", {"file_path": "/x/a.py"})


class DecisionTest(unittest.TestCase):
    def kinds(self, *records):
        return [(d["mechanism"], d["type"]) for d in derive(records)["decisions"]]

    def asked(self, text):
        return [d["question"] for d in derive([enqueue("go"), reply(text), enqueue("ok")])["decisions"]]

    def test_a_question_before_any_write_is_scoping(self):
        self.assertEqual(self.kinds(ask("Which?"), EDIT), [("AskUserQuestion", "scoping")])

    def test_one_question_after_a_write_is_inline_and_three_are_a_gate(self):
        self.assertEqual(self.kinds(EDIT, ask("Which?"), ask("a?", "b?", "c?")),
                         [("AskUserQuestion", "inline"), ("AskUserQuestion", "gate")])

    def test_a_question_in_prose_after_a_write_is_a_gate(self):
        self.assertEqual(self.kinds(enqueue("go"), EDIT, reply("Which one?"), enqueue("a")), [("prose", "gate")])

    def test_a_read_only_redirect_is_not_a_write(self):
        self.assertEqual(self.kinds(tool_use("Bash", {"command": "ls 2>/dev/null"}), ask("Which?")),
                         [("AskUserQuestion", "scoping")])

    def test_a_statement_asks_nothing(self):
        self.assertEqual(self.asked("Done. It works."), [])

    def test_a_numbered_list_with_a_question_in_it_is_an_ask(self):
        self.assertEqual(self.asked("1. Keep it?\n2. Drop it."), ["2. Drop it."])

    def test_a_fenced_answer_form_after_the_question_is_not_the_question(self):
        self.assertEqual(self.asked("Which one?\n```\nyes / no\n```"), ["Which one?"])

    def test_a_secret_in_a_question_is_not_kept(self):
        self.assertEqual(self.asked("Use password=hunter2222 here?"), ["Use password=[redacted] here?"])


# --- time --------------------------------------------------------------------

class TimeTest(unittest.TestCase):
    def test_a_long_silence_counts_two_minutes_and_a_prompt_ends_the_users_part(self):
        s = session([enqueue("go", "2026-09-22T10:00:00.000Z"),
                     {**reply(), "timestamp": "2026-09-22T10:00:30.500Z"},  # 30 s, the agent's
                     enqueue("next", "2026-09-22T11:00:30.000Z"),           # an hour, the user's
                     {**reply(), "timestamp": "2026-09-22T11:00:40Z"}])     # 10 s, the agent's
        self.assertEqual({k: s[f"{k}_seconds"] for k in ("elapsed", "active", "human", "agent", "idle")},
                         {"elapsed": 3640, "active": 160, "human": 120, "agent": 40, "idle": 3480})


# --- files_written -----------------------------------------------------------

def writes(self, command, n):
    self.assertEqual(session([tool_use("Bash", {"command": command})])["files_written"], n, command)


@each(writes, {
    "a_heredoc": ("cat > /tmp/a.txt <<'E'\nx\nE", 1),
    "tee_and_an_append": ("echo x | tee -a b.log; echo y >> 'c.log'", 2),
    "sed_in_place": ("sed -i -e s/a/b/ 's/c/d/' src/x.py", 1),
    "one_file_twice": ("echo x > a.txt; echo y >> a.txt", 1),
    "a_discarded_stream": ("ls 2>/dev/null >&2", 0),
    "a_comparison_in_a_script": ("python3 - <<'E'\nif n >= 2.5: pass\nE", 0),
})
class FilesWrittenTest(unittest.TestCase):
    pass


# --- last_prompt -------------------------------------------------------------

class LastPromptTest(unittest.TestCase):
    def last(self, *texts):
        return session([enqueue(t) for t in texts])["last_prompt"]

    def test_the_first_line_of_the_last_thing_typed(self):
        self.assertEqual(self.last("one", "\ntwo\nthree", "<task-notification>x</task-notification>"), "two")

    def test_a_slash_command_reads_as_typed(self):
        self.assertEqual(self.last("<command-name>/pickup</command-name>\n<command-args>42</command-args>"), "/pickup 42")

    def test_a_prompt_that_is_all_paste_keeps_its_first_line(self):
        self.assertEqual(self.last('<pasted_content id="a">\nResume the port\n</pasted_content id="a">'), "Resume the port")


# --- the transcript as a file ------------------------------------------------

class ReadingTest(unittest.TestCase):
    ONE = lines([mtok("claude-opus-5", "a")]).encode()

    def turns(self, data):
        return session_metrics.derive(data)["session"]["assistant_turns"]

    def test_a_torn_last_line_is_unreadable(self):
        with self.assertRaises(session_metrics.Unreadable):
            session_metrics.derive(self.ONE + self.ONE[:40])

    def test_a_record_of_an_unknown_shape_is_unreadable(self):
        with self.assertRaises(session_metrics.Unreadable):
            session_metrics.derive(b'{"type": "assistant", "message": "text"}\n')

    def test_a_last_line_without_a_newline_and_two_records_on_one_line_are_read(self):
        two = lines([mtok("claude-opus-5", "b")]).encode()
        self.assertEqual(self.turns(self.ONE + two.strip()), 2)
        self.assertEqual(self.turns(self.ONE.strip() + two), 2)

    def test_an_empty_transcript_has_a_record_of_nothing(self):
        s = session([])
        self.assertEqual((s["cost_usd"], s["elapsed_seconds"], s["started_at"], s["cache_churn_pct"]), (0, 0, None, None))

    def test_half_an_emoji_can_still_be_written_out(self):
        out = session_metrics.derive(b'{"type":"queue-operation","operation":"enqueue","content":"cut \\ud83d"}\n')
        self.assertEqual(json.loads(session_metrics.dumps(out).encode())["session"]["last_prompt"], "cut \ufffd")

    def test_by_hand_it_prints_the_record_of_a_file(self):
        with tempfile.NamedTemporaryFile(suffix=".jsonl") as f:
            f.write(self.ONE)
            f.flush()
            r = subprocess.run([sys.executable, str(MODULE), f.name], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(r.stdout)["session"]["cost_usd"], 40.5)


if __name__ == "__main__":
    unittest.main()
