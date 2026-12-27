#!/usr/bin/env python3
# Tests for share-slider. Run: python3 bin/share-slider.test.py
# gh is faked, so nothing here reaches GitHub, and no model is called.
import base64
import importlib.machinery
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ENGINE = Path(__file__).resolve().parent / "share-slider"
spec = importlib.util.spec_from_loader("share_slider", importlib.machinery.SourceFileLoader("share_slider", str(ENGINE)))
ss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ss)

CONFIG = '{\n  "queues": {"birds": {"dir": "q"}},\n  "plan": {\n    "week_usd": 700,\n    "shares": {"bird": 3, "birds": 10}\n  }\n}\n'
ENTRIES = [{"title": "Heron <b>", "run": "look", "usd": 4.0}, {"title": "Owl", "run": "listen", "usd": 8.5}]
RANKED = {"ranked": "2026-01-02T03:04:05Z", "refused": None, "usd": 12.5, "guessed_usd": 4, "entries": ENTRIES, "unranked": []}
UNRANKED = {"ranked": None, "refused": None, "usd": 0, "guessed_usd": 0, "entries": [], "unranked": [{"title": "Wren"}],
            "order": "written", "written": "plan.md"}
NO = {"ts": "2026-02-03T04:05:06Z", "request_id": "req_A"}


class PageTest(unittest.TestCase):
    def test_a_ranked_queue_carries_running_totals_and_the_command(self):
        got = ss.page("birds", 10, 700, RANKED)
        self.assertIn('data-through="4.00"', got)
        self.assertIn('data-through="12.50"', got)
        self.assertIn("~/.claude/bin/share-slider set birds 10", got)
        self.assertIn("Heron &lt;b&gt;", got)
        self.assertNotIn('class="notice"', got)
        self.assertNotRegex(got, r"@[A-Z]+@")

    def test_the_slider_runs_from_pause_and_always_reaches_the_share(self):
        self.assertIn('min="0" max="25" step="0.5" value="10"', ss.page("birds", 10, 700, RANKED))
        self.assertIn('max="41" step="0.5" value="40.5"', ss.page("birds", 40.5, 700, RANKED))

    def test_what_cannot_be_said_is_said_and_the_slider_stays(self):
        for name, s, why, words in (
            ("refused", {**UNRANKED, "refused": NO}, "", ["refused the last ranking", "req_A", "no price and no total",
                                                                  "the written order, from plan.md, fewest runs first", '<span class="n">1</span> <b>Wren</b>']),
            ("refused, an old order stands", {**RANKED, "refused": NO}, "", ["req_A", "the one from 2026-01-02 03:04Z", "Owl"]),
            ("never ranked", UNRANKED, "", ["not ranked", "Wren"]),
            ("no written order", {**UNRANKED, "order": "path"}, "", ["The list below is by path, fewest runs first"]),
            ("added since the ranking", {**RANKED, "refused": NO, "unranked": [{"title": "Wren"}]}, "", ['<span class="n">3</span> <b>Wren</b>']),
            ("nothing open", {**UNRANKED, "unranked": []}, "", ["Nothing is open"]),
            ("unreadable", {}, "no folder <x>", ["could not be read", "no folder &lt;x&gt;"]),
        ):
            with self.subTest(name):
                got = ss.page("birds", 10, 700, s, why)
                for w in [*words, 'type="range"', 'class="notice"']:
                    self.assertIn(w, got)

    def test_the_page_is_written_and_its_path_printed(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ss.config, "load", lambda *a: json.loads(CONFIG)), \
                mock.patch.object(ss, "standing", lambda q: (RANKED, "")):
            out, said = Path(d) / "new/page.html", io.StringIO()
            with redirect_stdout(said):
                self.assertEqual(ss.main(["page", "birds", "--out", str(out)]), 0)
            self.assertEqual(said.getvalue().strip(), str(out))
            self.assertIn("Owl", out.read_text())
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
                ss.main(["page", "fish", "--out", str(out)])
            self.assertEqual(e.exception.code, 2)

    def test_a_queue_the_tool_cannot_show_gives_its_reason(self):
        s, why = ss.standing("no-such-queue")
        self.assertEqual(s, {})
        self.assertTrue(why)


class SetTest(unittest.TestCase):
    def test_only_the_one_number_changes(self):
        for percent, text in ((0, "0"), (12.5, "12.5"), (90, "90")):
            self.assertEqual(ss.edited(CONFIG, "birds", percent), CONFIG.replace('"birds": 10', f'"birds": {text}'))
        self.assertEqual(ss.edited(CONFIG, "bird", 4), CONFIG.replace('"bird": 3', '"bird": 4'))

    def test_what_is_refused(self):
        for name, queue, percent in (("no such share", "fish", 1), ("no change", "birds", 10), ("past the week", "birds", 98)):
            with self.subTest(name), self.assertRaises(ss.Failed):
                ss.edited(CONFIG, queue, percent)
        for bad in ("-1", "101", "nan", "x"):
            with self.subTest(bad), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                ss.main(["set", "birds", bad])

    def test_the_shipped_config_can_be_edited(self):
        text = (ENGINE.parent.parent / "config.json").read_text()
        for queue in json.loads(text)["plan"]["shares"]:
            self.assertEqual(json.loads(ss.edited(text, queue, 0.5))["plan"]["shares"][queue], 0.5)

    def test_a_pr_is_opened_and_never_names_the_queue_or_the_number(self):
        calls = []

        def gh(*args, data=None):
            calls.append((args, data))
            return {"git/ref/": "abc\n", "contents/": CONFIG}.get(
                next((k for k in ("git/ref/", "contents/") if k in args[1]), ""), "{}" if args[1] == "graphql" else "https://pr/1\n")

        said = io.StringIO()
        with mock.patch.object(ss, "gh", gh), redirect_stdout(said):
            self.assertEqual(ss.main(["set", "birds", "12"]), 0)
        self.assertEqual(said.getvalue(), "https://pr/1\n")
        commit = calls[3][1]["variables"]["input"]
        self.assertEqual(commit["expectedHeadOid"], "abc")
        self.assertIn('"birds": 12}', base64.b64decode(commit["fileChanges"]["additions"][0]["contents"]).decode())
        for words in (str(calls[2]), str(commit["message"]), str(calls[4])):
            self.assertNotIn("birds", words)
            self.assertNotIn("12%", words)

    def test_a_failed_call_stops_it(self):
        def gh(*args, data=None):
            raise ss.Failed("gh api: no")
        err = io.StringIO()
        with mock.patch.object(ss, "gh", gh), redirect_stderr(err):
            self.assertEqual(ss.main(["set", "birds", "12"]), 1)
        self.assertIn("gh api: no", err.getvalue())


if __name__ == "__main__":
    unittest.main()
