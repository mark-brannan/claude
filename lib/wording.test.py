#!/usr/bin/env python3
"""Tests for lib/wording.py. Run: python3 lib/wording.test.py

A stub Vale answers for the reading, the log and every way it can fail. The
RealVale tests hold config.json's rules to what they are for, and are skipped
where bin/vale-install has not run; CI runs it.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import config  # noqa: E402
import hooktrace  # noqa: E402
import wording  # noqa: E402


def alert(rule, line, start, end, match, message=""):
    return {"Check": f"Wording.{rule}", "Line": line, "Span": [start, end], "Match": match, "Message": message}


class Stubbed(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home = Path(t.name)
        p = mock.patch.dict(os.environ, {"HOME": t.name, "PATH": "/usr/bin:/bin"})
        p.start()
        self.addCleanup(p.stop)

    def vale(self, body):
        """A Vale that is this shell script."""
        f = self.home / ".local/bin/vale"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"#!/bin/sh\n{body}\n")
        f.chmod(0o755)

    def answers(self, *alerts):
        (self.home / "out.json").write_text(json.dumps({"stdin.md": list(alerts)}))
        self.vale(f"cat >/dev/null; cat {self.home}/out.json")

    def logged(self):
        return [json.loads(ln) for f in self.home.glob("state/metrics/wording/*/*.jsonl")
                for ln in f.read_text().splitlines()]

    def log(self, after, before=None):
        return wording.check_and_log(self.home / "state", "abcd1234-0000", "request", "17", before, after)

    def test_a_run_of_five_nouns_is_one_match(self):
        text = "The Gannon storm event pack file is ready."
        self.answers(alert("NounCluster", 1, 5, 27, "Gannon storm event pack"),
                     alert("NounCluster", 1, 12, 32, "storm event pack file"))
        self.assertEqual(wording.check(text), [{"rule": "NounCluster", "text": "Gannon storm event pack file"}])

    def test_two_separate_matches_of_one_rule_stay_two(self):
        self.answers(alert("HedgeAndStackedHedge", 1, 1, 6, "likely"), alert("HedgeAndStackedHedge", 1, 12, 17, "likely"))
        self.assertEqual(len(wording.check("likely and likely")), 2)

    def test_a_long_sentence_is_quoted_from_its_start_with_its_count(self):
        self.answers(alert("LongSentence", 1, 7, 9, "One", "31"))
        self.assertEqual(wording.check("Short. One two three four five\nsix seven eight nine ten"),
                         [{"rule": "LongSentence", "text": "One two three four five six seven eight …", "words": 31}])

    def test_each_reported_line_has_the_words_the_reason_and_a_rewrite(self):
        rule = config.get("wording.rules")["ThisFollowedByVerb"]
        line, = wording.report([{"rule": "ThisFollowedByVerb", "text": "This replaces"}])
        for part in ("This replaces", rule["why"], rule["rewrite"]):
            self.assertIn(part, line)

    def test_a_rule_that_is_off_is_not_given_to_vale(self):
        rules = {n: {**r, "on": n == "NounCluster"} for n, r in config.get("wording.rules").items()}
        real = config.get
        with mock.patch.object(config, "get", lambda k: rules if k == "wording.rules" else real(k)):
            self.assertEqual(list(wording.rules()), ["NounCluster"])

    def test_the_log_has_the_match_and_both_versions(self):
        self.answers(alert("ThisFollowedByVerb", 1, 1, 13, "This replaces"))
        self.log("This replaces it.")
        self.answers()
        self.log("The plan replaces it.", before="This replaces it.")
        first, second = self.logged()
        self.assertEqual((first["before"], first["after"]), (None, "This replaces it."))
        self.assertEqual(first["matches"], [{"rule": "ThisFollowedByVerb", "text": "This replaces"}])
        self.assertEqual((second["before"], second["after"], second["matches"]),
                         ("This replaces it.", "The plan replaces it.", []))

    def test_a_check_that_did_not_run_is_traced_once_a_session(self):
        self.log("Text.")
        self.log("Text.")
        row, = hooktrace.recent(self.home / "state")
        self.assertEqual((row["hook"], row["session_id"]), ("wording", "abcd1234-0000"))
        self.assertIn("not installed", row["error"])

    def test_every_failure_of_vale_is_an_error_in_the_log_and_no_match(self):
        real = config.get
        quick = mock.patch.object(config, "get", lambda k: 0.2 if k == "wording.timeout_seconds" else real(k))
        for body, said in ((None, "not installed"), ("echo broken >&2; exit 2", "broken"), ("echo '[1'", "not readable"),
                           ("echo '{\"a\":[{}]}'", "not readable"), ("exec sleep 5", "took over"),
                           ("""echo '{"a":[{"Check":"W.NounCluster","Line":99,"Span":[1,2],"Match":"x"}]}'""", "IndexError")):
            with self.subTest(said), quick:
                if body:
                    self.vale(body)
                self.assertEqual(self.log("Text."), [])
                self.assertIn(said, self.logged()[-1]["error"])
                self.assertEqual(self.logged()[-1]["after"], "Text.")


def installed():
    try:
        return wording.binary()
    except wording.Unchecked:
        return None


@unittest.skipUnless(installed(), "no Vale here: bin/vale-install installs it")
class RealVale(unittest.TestCase):
    """What config.json's rules match, in the pinned Vale."""

    MATCHES = {
        "ThisFollowedByVerb": ("This replaces the earlier plan.", "This replaces"),
        "CompoundVerbForm": ("The file could not be fetched.", "could not be fetched"),
        "HedgeAndStackedHedge": ("The mini is likely off.", "likely"),
        "NounCluster": ("Open the Gannon storm event pack.", "Gannon storm event pack"),
        "LongSentence": ("The dog ran past " + "the red barn and " * 6 + "home.", "The dog ran past the red barn and …"),
        "VocabularyTypicalOfModels": ("A robust plan.", "robust"),
    }

    def test_each_rule_matches_what_it_is_for(self):
        self.assertEqual(set(self.MATCHES), set(config.get("wording.rules")), "every rule has a case here")
        for rule, (text, quoted) in self.MATCHES.items():
            with self.subTest(rule):
                self.assertIn((rule, quoted), [(m["rule"], m["text"]) for m in wording.check(text)])

    def test_plain_text_has_no_match(self):
        self.assertEqual(wording.check("The script reads the file.\n\nIt prints one line."), [])

    def test_a_block_of_fields_is_not_one_long_sentence(self):
        fields = ("default: keep the old name for now\nundo: revert the one commit\nuntil: the pull request merges\n"
                  "risk: a reader opens the wrong page\njudgment: direction\nest: 2 min")
        self.assertEqual(wording.check(fields), [])
        self.assertEqual(wording.check(fields.replace("\n", " ")), [], "nor when the brief is one line")

    def test_text_past_ascii_keeps_its_place(self):
        long = "Größe “naïve” → one two " + "the red barn and " * 6 + "home."
        self.assertEqual(wording.check("Ein — Satz. " + long)[0]["text"], "Größe “naïve” → one two the red barn …")


class PrBody(unittest.TestCase):
    """pr_body() runs no Vale, so these run with none installed."""

    def rules(self, body):
        return [m["rule"] for m in wording.pr_body(body)]

    def test_a_whole_body_has_no_match(self):
        body = "Nothing needed from you.\r\n\r\n<details>\r\n\r\n## Pencil: none\r\n\r\n</details>\r\n"
        self.assertEqual(self.rules(body), [])

    def test_a_first_line_that_asks_passes(self):
        for first in ("It needs a yes to the wording.", "This waits for a yes on the picture.",
                      "Your call: two options.", "<!-- bot -->\nNothing is needed.",
                      "Unknown: its storm thresholds were never checked.",
                      "**Rule:** the standing orders now drop nits, for agents."):
            with self.subTest(first):
                self.assertNotIn("FirstLineSilent", self.rules(first))

    def test_a_heading_or_story_first_line_is_reported(self):
        for body in ("## Why\n\nYou need this.", "The first page now answers what time costs.", ""):
            with self.subTest(body):
                self.assertIn("FirstLineSilent", self.rules(body))

    def test_a_quoted_pencil_heading_is_no_list(self):
        self.assertIn("NoPencilList", self.rules("Nothing.\n\n```\n## Pencil: none\n```\n"))

    def test_a_list_outside_the_fold_is_reported(self):
        for body in ("Nothing.\n\n## Pencil: none\n",
                     "Nothing.\n\n<details>\n\nx\n\n</details>\n\n## Pencil: none\n"):
            with self.subTest(body):
                self.assertEqual(self.rules(body), ["PencilNotFolded"])

    def test_the_report_quotes_the_first_line(self):
        line, _ = wording.pr_report(wording.pr_body("## Why"))
        self.assertIn('"## Why"', line)


if __name__ == "__main__":
    unittest.main()
