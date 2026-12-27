#!/usr/bin/env python3
# Tests for prose-check. Run: python3 bin/prose-check.test.py
# A fake claude stands in for the model, so no call leaves the machine. What the
# real model makes of planted faults is `prose-check trial lib/prose_check_trial`.
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ENGINE = Path(__file__).resolve().parent / "prose-check"
spec = importlib.util.spec_from_loader("prose_check", importlib.machinery.SourceFileLoader("prose_check", str(ENGINE)))
pc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pc)

# Keeps what it was handed. Plays $FAKE_STREAM when there is one; else answers
# with the entry of $FAKE_REPLIES for this call, or with $FAKE_REPLY.
CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys, time
d = os.environ["FAKE_DIR"]
n = len([f for f in os.listdir(d) if f.isdigit()])
open(f"{d}/{n:02}", "w").write(json.dumps({"argv": sys.argv, "in": sys.stdin.read(),
                                           "env": {k: v for k, v in os.environ.items() if "REFUSAL" in k}}))
if os.environ.get("FAKE_STREAM"):
    for ln in os.environ["FAKE_STREAM"].splitlines():
        print(ln, flush=True)
    time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
    open(f"{d}/{n:02}-ran-on", "w").write("")
    sys.exit(0)
replies = json.loads(os.environ.get("FAKE_REPLIES", "[]"))
said = replies[n] if n < len(replies) else os.environ["FAKE_REPLY"]
print(json.dumps({"type": "result", "subtype": "success", "result": said, "total_cost_usd": 0.25, "modelUsage": {"m": {}}}))
'''
CONFIG = {"limits": {"prose_check": {"usd_per_call": 1, "seconds_per_call": 60, "text_chars": 200, "web_usd_per_call": 2, "web_turns": 9}}}
KEYS = ("known", "barrier", "small_case", "open_problem")


def reply(claim="It says the heron sleeps in the reeds.", note="", **answers):
    """A reply that finds nothing, but for the questions named: key=(answer, why, source...)."""
    got = {k: {"answer": "no", "why": f"nothing on {k}", "sources": []} for k in KEYS}
    for k, (answer, why, *sources) in answers.items():
        got[k] = {"answer": answer, "why": why, "sources": sources}
    return "Here it is:\n" + json.dumps({"claim": claim, "answers": got, "note": note})


def event(**kw):
    return json.dumps(kw)


def use(id_, name, **given):
    return event(type="assistant", message={"content": [{"type": "tool_use", "id": id_, "name": name, "input": given}]})


def result(id_, content, said=None, **kw):
    """A tool's result as the stream carries it: the text the model reads, and beside it what the tool reported."""
    return event(type="user", message={"content": [{"type": "tool_result", "tool_use_id": id_, "content": content, **kw}]},
                 **({"tool_use_result": said} if said is not None else {}))


DELTA = event(type="stream_event", event={"type": "message_delta", "delta": {
    "stop_reason": "refusal", "stop_details": {"type": "refusal", "category": "cryptanalysis"}}})


class TextTest(unittest.TestCase):
    def test_the_shipped_prompt_asks_four_questions_and_keeps_its_comment_to_itself(self):
        told, asked = pc.prompt()
        self.assertEqual(tuple(asked), KEYS)
        self.assertEqual(asked["small_case"], "Does a small case contradict it?")
        self.assertNotIn("<!--", told)
        self.assertNotIn("Replace this file", told)
        self.assertTrue(told.startswith("You screen"))

    def test_the_tool_names_no_question(self):
        code = ENGINE.read_text(encoding="utf-8")
        for key in KEYS:
            self.assertNotRegex(code, rf"\b{key}\b")

    def test_risk_is_the_worst_answer(self):
        def of(*answers):
            return pc.risk({n: {"answer": a} for n, a in enumerate(answers)})
        self.assertEqual((of("no", "no"), of("no", "unsure"), of("unsure", "yes", "no")), ("low", "medium", "high"))

    def test_text_opens_no_fence_no_html_no_link_and_no_block(self):
        self.assertEqual(pc.plain("a < b\r```\n  ~~~ <!-- x\x1b[31m"), "a < b\n\\```\n  \\~~~ &lt;!-- x [31m")
        self.assertEqual(pc.quote("so\n# Heading\n> [!NOTE]\n![x](http://e/p.png) [y](http://e)"),
                         "so # Heading > \\[!NOTE\\] !\\[x\\](http://e/p.png) \\[y\\](http://e)")
        # A backslash the text brings is escaped too, or it would unescape the bracket after it.
        self.assertEqual(pc.quote(r"\[x\](http://e) \\[y\\](http://e)"), r"\\\[x\\\](http://e) \\\\\[y\\\\\](http://e)")
        for text in (r"[a](b)", r"\[a\](b)", r"\\[a\\](b)", r"\\\[a\\\](b)", "\\\n[a](b)", r"![a](b)"):
            with self.subTest(text=text):
                self.assertNotRegex(pc.quote(text), r"(?<!\\)(?:\\\\)*[\[\]]")  # no bracket is left that Markdown reads as one
        self.assertEqual(pc.code("a`b\n<!--"), "``a`b <!--``")
        self.assertEqual(pc.flat("red\x1b[31m\x07 and\n\x9bK more"), "red [31m and K more")

    def test_an_address_is_kept_only_when_it_is_one(self):
        seen = {"summary": set(), "search": set()}
        for url in ("javascript:alert(1)", "https://a.example/x y", "https://a.example/[x](y)", "ftp://a.example", 7, None):
            with self.subTest(url=url):
                self.assertEqual(pc.source({"what": "W", "url": url}, seen), {"what": "W", "url": "", "read": "memory"})
        self.assertEqual(pc.source({"what": "W", "url": " https://a.example/x "}, seen)["url"], "https://a.example/x")

    def test_the_shipped_trial_plants_a_fault_for_every_question_and_has_sound_texts(self):
        folder = ENGINE.parent.parent / "lib" / "prose_check_trial"
        want = json.loads((folder / "expected.json").read_text(encoding="utf-8"))
        self.assertEqual({k for ks in want.values() for k in ks}, set(pc.prompt()[1]))
        self.assertGreaterEqual(sum(not ks for ks in want.values()), 1)
        for name in want:
            self.assertTrue((folder / name).is_file(), name)


class RunTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        r = Path(os.path.realpath(tmp.name))
        self.seeds, self.calls, self.state, tool = r / "seeds", r / "calls", r / "state-repo", r / "fake-claude"
        for d in (self.seeds, self.calls, self.state / ".git"):
            d.mkdir(parents=True)
        (self.seeds / "README.md").write_text("# How to add a seed")
        (self.seeds / ".hidden").write_text("not a seed")
        for name, head in (("a-heron.md", "Where the heron sleeps"), ("b-owl.md", "What the owl eats"), ("c-wren.md", "How the wren sings")):
            (self.seeds / name).write_text(f"# {head}\n\nNobody has looked.\n")
        self.heron = self.seeds / "a-heron.md"
        self.kept = self.seeds / "prose-check"
        tool.write_text(CLAUDE)
        tool.chmod(0o755)
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.update(CLAUDE_STATE_REPO=str(self.state), HOME=str(r), PROSE_CHECK_CLAUDE=str(tool), FAKE_DIR=str(self.calls),
                          FAKE_REPLY=reply())
        patch = mock.patch.object(pc.config, "load", lambda *a: CONFIG)
        patch.start()
        self.addCleanup(patch.stop)

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = pc.main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def handed(self):
        return [json.loads(p.read_text()) for p in sorted(self.calls.iterdir()) if p.name.isdigit()]

    def rows(self, name="a-heron.md"):
        return [json.loads(ln) for ln in (self.kept / f"{name}.jsonl").read_text().splitlines()]

    def logged(self, what):
        files = sorted((self.state / "state/global/metrics" / what).rglob("*.jsonl"))
        return [json.loads(ln) for f in files for ln in f.read_text().splitlines()]

    def test_a_planted_fault_under_any_question_is_high_risk_in_the_red_box(self):
        for n, key in enumerate(KEYS):
            with self.subTest(key=key):
                os.environ["FAKE_REPLY"] = reply(**{key: ("yes", f"the fault under {key}", {"what": "A book, 1979"})})
                code, out, _ = self.run_main("check", self.heron, "--again")
                self.assertEqual(code, 0)
                self.assertIn("risk **high**", out)
                box = out[out.index("> [!CAUTION]"):out.index("**What it takes")]
                self.assertRegex(box, rf"> - \*\*.+\?\*\* yes: the fault under {key}\n>   - A book, 1979 _\(from the model's memory; not opened\)_")
                self.assertEqual(box.count("> - **"), 1)
                self.assertEqual(out.count("** no: "), 3)
                row = self.rows()[n]
                self.assertEqual((row["risk"], row["answers"][key]["answer"], row["usd"]), ("high", "yes", 0.25))

    def test_a_sound_text_gets_no_box_and_low_risk(self):
        code, out, _ = self.run_main("check", self.heron)
        self.assertEqual(code, 0)
        self.assertIn("risk **low**", out)
        self.assertIn("No bad answer", out)
        self.assertNotIn("[!", out)
        self.assertEqual(out.count("** no: "), 4)
        self.assertEqual(self.rows()[0]["risk"], "low")

    def test_unsure_is_medium_and_a_warning_not_red(self):
        os.environ["FAKE_REPLY"] = reply(barrier=("unsure", "it may relativize"))
        out = self.run_main("check", self.heron)[1]
        self.assertIn("risk **medium**", out)
        self.assertIn("> [!WARNING]", out)
        self.assertNotIn("CAUTION", out)

    def test_the_finding_is_beside_the_text_and_the_text_is_never_written(self):
        before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.seeds.iterdir()}
        os.environ["FAKE_REPLY"] = reply(known=("yes", "Krom, 1967"))
        self.run_main("check", self.heron, self.seeds / "b-owl.md")
        after = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.seeds.iterdir() if p.is_file()}
        self.assertEqual(after, before)  # no text changed, and no file joined them: a queue sees the same entries
        self.assertEqual(sorted(p.name for p in self.kept.iterdir()), ["a-heron.md.jsonl", "a-heron.md.md", "b-owl.md.jsonl", "b-owl.md.md"])
        page = (self.kept / "a-heron.md.md").read_text()
        self.assertIn("## Where the heron sleeps", page)
        self.assertIn("> [!CAUTION]", page)
        row = self.rows()[0]
        self.assertEqual((row["file"], row["title"], row["seed_sha"]), ("a-heron.md", "Where the heron sleeps", pc.digest(self.heron.read_text())))
        self.assertEqual(row["questions"]["known"], "Is it already known?")

    def test_findings_cannot_be_kept_in_the_texts_own_folder(self):
        code, out, _ = self.run_main("check", self.heron, "--keep", self.seeds)
        self.assertEqual((code, self.handed()), (1, []))
        self.assertIn("a folder of their own", out)
        self.assertEqual(sorted(p.name for p in self.seeds.iterdir()), [".hidden", "README.md", "a-heron.md", "b-owl.md", "c-wren.md"])

    def test_the_session_can_do_nothing_unless_web_is_asked_for(self):
        self.run_main("check", self.heron)
        self.run_main("check", self.heron, "--web")
        plain, web = (c["argv"] for c in self.handed())
        self.assertEqual((plain[plain.index("--tools") + 1], plain[plain.index("--max-turns") + 1]), ("", "1"))
        self.assertNotIn("--allowedTools", plain)
        self.assertEqual(plain[plain.index("--model") + 1], "claude-opus-5-5")  # the full id: `opus` alone is the newest
        self.assertEqual((web[web.index("--tools") + 1], web[web.index("--allowedTools") + 1], web[web.index("--max-turns") + 1],
                          web[web.index("--max-budget-usd") + 1]), ("WebSearch,WebFetch", "WebSearch,WebFetch", "9", "2"))
        for call in self.handed():
            self.assertEqual(call["argv"][call["argv"].index("--setting-sources") + 1], "")
            self.assertEqual(call["env"], {"CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK": "1", "CLAUDE_CODE_DISABLE_REFUSAL_RETRY": "1"})
            self.assertTrue(call["in"].endswith("Nobody has looked.\n"))  # the text comes last
        self.assertIn("no tools in this run", self.handed()[0]["in"])
        self.assertIn("WebSearch and WebFetch", self.handed()[1]["in"])

    def test_without_tools_every_source_is_memory_whatever_the_reply_says(self):
        os.environ["FAKE_REPLY"] = reply(known=("yes", "known", {"what": "A paper I opened", "url": "https://a.example/paper", "read": "opened"}))
        out = self.run_main("check", self.heron)[1]
        self.assertEqual(self.rows()[0]["answers"]["known"]["sources"], [{"what": "A paper I opened", "url": "https://a.example/paper", "read": "memory"}])
        self.assertIn("A paper I opened https://a.example/paper _(from the model's memory; not opened)_", out)
        self.assertIn("sources: 0 summary, 0 search, 1 memory (no tools: nothing could be opened)", out)
        self.assertNotIn("opened)_", out.replace("not opened)_", ""))

    def test_with_web_a_source_is_marked_by_what_the_run_opened(self):
        cited = {"https://a.example/paper/": "summary", "https://b.example/listed": "search",
                 "https://gone.example/x": "memory",     # the fetch failed
                 "https://moved.example/x": "memory",    # the fetch was answered with a redirect
                 "https://mute.example/x": "memory",     # the fetch reported no status
                 "https://echo.example/q": "memory",     # only the query named it, and the result repeats the query
                 "https://prose.example/p": "memory",    # only the search's own prose named it
                 "https://b.example": "memory",          # the start of a listed address is not that address
                 "https://never.example/": "memory", None: "memory"}
        listing = ('Web search results for query: "https://echo.example/q"\n\nLinks: [{"title":"T","url":"https://b.example/listed"}]\n\n'
                   "See also https://prose.example/p")
        os.environ["FAKE_STREAM"] = "\n".join([
            use("t1", "WebSearch", query="https://echo.example/q"), use("t2", "WebFetch", url="https://a.example/paper#part"),
            use("t3", "WebFetch", url="https://gone.example/x"), use("t4", "WebFetch", url="https://moved.example/x"),
            use("t5", "WebFetch", url="https://mute.example/x"),
            result("t3", "getaddrinfo ENOTFOUND", "Error: getaddrinfo ENOTFOUND", is_error=True),
            result("t2", "a summary of the page", {"code": 200, "url": "https://a.example/paper"}),
            result("t4", "it moved", {"code": 301}), result("t5", "a page, perhaps"), result("t5", "a page, perhaps", {"bytes": 9}),
            result("t1", listing, {"query": "https://echo.example/q", "results": [
                {"tool_use_id": "s1", "content": [{"title": "T", "url": "https://b.example/listed"}]}, "See also https://prose.example/p"]}),
            event(type="result", subtype="success", total_cost_usd=0.5,
                  result=reply(known=("yes", "known", *({"what": "W", **({"url": u} if u else {})} for u in cited))))])
        code, out, _ = self.run_main("check", self.heron, "--web")
        self.assertEqual(code, 0)
        row = self.rows()[0]
        self.assertEqual({s["url"] or None: s["read"] for s in row["answers"]["known"]["sources"]}, cited)
        self.assertTrue(row["web"])
        self.assertIn("W https://a.example/paper/ _(read in this run, through a fetch tool's summary of the page)_", out)
        self.assertIn("W https://b.example/listed _(listed by a search in this run; the page was not opened)_", out)
        self.assertIn("sources: 1 summary, 1 search, 8 memory</sub>", out)

    def test_what_a_seed_or_the_model_writes_cannot_break_out_of_the_page(self):
        odd = self.seeds / "d`odd`.md"
        odd.write_text("# A title ```\x1b[31m <!-- [x](http://e)\n\nbody")
        os.environ["FAKE_REPLY"] = reply(
            claim="So.\n```\n<!--\n# A heading", note="> [!CAUTION]\n> fake </sub>",
            known=("yes", "why\n\n> [!TIP]\n```\n<details> [see](http://e) \\[esc\\](http://e) ![p](http://e/p.png)",
                   {"what": "W\n```\n<!--", "url": "https://a.example/`x`"}))
        self.assertEqual(self.run_main("check", odd)[0], 0)
        for text in (self.run_main("check", odd)[1], (self.kept / "d`odd`.md.md").read_text()):
            self.assertIn("Stored finding" if "Stored" in text else "## A title", text)
            self.assertNotIn("<!--", text)
            self.assertNotIn("<details>", text)
            self.assertNotIn("\x1b", text)
            self.assertNotRegex(text, r"(?m)^\s*(> )?```")
            self.assertNotRegex(text, r"(?m)^(> )?# A heading")
            self.assertEqual(len([ln for ln in text.splitlines() if ln.startswith("> [!")]), 1)
            self.assertIn("\n**Its note.** > \\[!CAUTION\\] > fake &lt;/sub>\n", text)  # after its label: no box of its own
            self.assertNotRegex(text, r"(?<!\\)(?:\\\\)*\[(see|esc|p|x)\]\(")
            self.assertIn("``d`odd`.md``", text)
            self.assertIn("- W ``` &lt;!-- _(from the model's memory; not opened)_", text)  # the address was not one, and is gone
            self.assertTrue(text.rstrip().endswith("</sub>"))

    def test_an_unusable_reply_leaves_nothing_behind(self):
        full = json.loads(reply()[len("Here it is:\n"):])
        for name, said in {
            "no JSON": "I would rather not say", "a list": "{" + json.dumps([1, 2]) + "}",
            "a question skipped": json.dumps({**full, "answers": {k: v for k, v in full["answers"].items() if k != "known"}}),
            "a question nobody asked": json.dumps({**full, "answers": {**full["answers"], "extra": full["answers"]["known"]}}),
            "a new answer": reply(known=("probably", "hm")), "no reason": reply(known=("yes", " ")),
            "sources that are not a list": json.dumps({**full, "answers": {**full["answers"], "known": {"answer": "no", "why": "w", "sources": "a book"}}}),
            "a source with no what": reply(known=("yes", "w", {"url": "https://a.example"})), "no claim": reply(claim=""),
        }.items():
            with self.subTest(name):
                os.environ["FAKE_REPLY"] = said
                code, out, err = self.run_main("check", self.heron)
                self.assertEqual(code, 1)
                self.assertIn("Not checked: the reply cannot be used", out)
                self.assertIn("a-heron.md", err)
                self.assertFalse(self.kept.exists())

    def test_unchanged_is_printed_again_for_nothing(self):
        first = self.run_main("check", self.heron)[1]
        again = self.run_main("check", self.heron)[1]
        self.assertNotIn("Stored finding", first)
        self.assertIn("Stored finding, unverified", again)
        self.assertEqual([ln for ln in again.splitlines() if ln and "Stored finding" not in ln], [ln for ln in first.splitlines() if ln])
        self.assertEqual(len(self.handed()), 1)
        self.run_main("check", self.heron, "--again")
        self.run_main("check", self.heron, "--model", "sonnet")
        self.run_main("check", self.heron, "--web")
        self.assertEqual(len(self.handed()), 4)
        self.assertEqual(len(self.rows()), 4)

    def test_a_bad_answer_to_an_earlier_version_stays_in_view(self):
        os.environ["FAKE_REPLY"] = reply(small_case=("yes", "at 0 it fails"))
        self.run_main("check", self.heron)
        self.heron.write_text("# Where the heron sleeps\n\nNow with zero left out.\n")
        os.environ["FAKE_REPLY"] = reply()
        out = self.run_main("check", self.heron)[1]
        self.assertIn("risk **low**", out)
        self.assertNotIn("[!CAUTION]", out)
        self.assertRegex(out, r"Raised on an earlier version of the text:\n\n- \d{4}-\d\d-\d\d: \*\*Does a small case contradict it\?\*\* yes: at 0 it fails")
        self.assertEqual([r["risk"] for r in self.rows()], ["high", "low"])

    def test_a_long_text_is_cut_and_the_cut_is_said(self):
        self.heron.write_text("# Long\n\n" + "x" * 300 + "TAIL")
        out = self.run_main("check", self.heron)[1]
        self.assertNotIn("TAIL", self.handed()[0]["in"])
        self.assertIn("its last 112 characters are not below", self.handed()[0]["in"])
        self.assertIn("The last 112 characters of the text were not read.", out)

    def test_a_row_that_is_not_a_finding_is_passed_over(self):
        self.kept.mkdir()
        (self.kept / "a-heron.md.jsonl").write_text('{"risk": "high"}\n[1]\n"x"\nnot json\n{"risk": "dire", "answers": 3}\n')
        code, out, _ = self.run_main("check", self.heron)
        self.assertEqual((code, len(self.handed())), (0, 1))
        self.assertIn("risk **low**", out)
        self.assertIn(" 1  low     Where the heron sleeps", self.run_main("pile", self.seeds)[1])

    def test_a_refusal_ends_the_run_is_logged_and_is_not_sent_again(self):
        os.environ.update(FAKE_SLEEP="30", FAKE_STREAM="\n".join([
            event(type="stream_event", event={"type": "message_start"}), DELTA,
            event(type="assistant", request_id="req_A", message={"model": "m", "stop_reason": None})]))
        code, out, err = self.run_main("check", self.heron, self.seeds / "b-owl.md")
        self.assertEqual(code, 3)
        self.assertEqual(len(self.handed()), 1)
        self.assertFalse(list(self.calls.glob("*-ran-on")))  # stopped before Claude Code could ask again
        self.assertIn("req_A", out)
        self.assertIn("Not checked: `a-heron.md`, `b-owl.md`", out)
        self.assertIn("req_A", err)
        self.assertFalse((self.kept / "a-heron.md.jsonl").exists())
        (row,) = self.logged("refusals")
        self.assertEqual((row["request_id"], row["category"], row["mode"], row["form"]), ("req_A", "cryptanalysis", "headless", "stopped"))
        self.assertEqual([(r["outcome"], r.get("request_id")) for r in self.logged("headless-runs")], [("refusal", "req_A")])
        del os.environ["FAKE_STREAM"], os.environ["FAKE_SLEEP"]
        for again in ((), ("--again",), ("--model", "sonnet"), ("--web",)):
            code, out, err = self.run_main("check", self.heron, self.seeds / "b-owl.md", *again)
            self.assertEqual(code, 3)
            self.assertIn("refused this same text", out)
            self.assertIn("req_A", out)
            self.assertIn("## What the owl eats", out)  # the rest is still checked
        self.assertNotIn("a-heron", " ".join(c["in"] for c in self.handed()[1:]))
        self.assertIn("the API refused its check", self.run_main("pile", self.seeds)[1])
        self.heron.write_text("# Where the heron sleeps\n\nReworded by its author.\n")
        self.assertEqual(self.run_main("check", self.heron)[0], 0)
        self.assertNotIn("the API refused", self.run_main("pile", self.seeds)[1])

    def test_web_does_not_send_a_refused_text_again(self):
        os.environ["FAKE_STREAM"] = DELTA + "\n" + event(type="result", subtype="success", request_id="req_A")
        self.assertEqual(self.run_main("check", self.heron)[0], 3)
        del os.environ["FAKE_STREAM"]
        code, out, _ = self.run_main("check", self.heron, "--web")
        self.assertEqual((code, len(self.handed())), (3, 1))
        self.assertIn("refused this same text", out)

    def test_a_refused_text_is_not_sent_again_from_another_folder_under_keep(self):
        other, keep = self.seeds.parent / "other", self.seeds.parent / "kept"
        other.mkdir()
        copy = other / "renamed.md"
        copy.write_text(self.heron.read_text())
        os.environ["FAKE_STREAM"] = DELTA + "\n" + event(type="result", subtype="success", request_id="req_A")
        self.assertEqual(self.run_main("check", self.heron, "--keep", keep)[0], 3)
        del os.environ["FAKE_STREAM"]
        code, out, _ = self.run_main("check", copy, "--keep", keep)
        self.assertEqual((code, len(self.handed())), (3, 1))
        self.assertIn("refused this same text", out)
        self.assertIn("the API refused its check", self.run_main("pile", other, "--keep", keep)[1])

    def test_two_texts_of_one_name_share_no_file_under_keep(self):
        other, keep = self.seeds.parent / "other", self.seeds.parent / "kept"
        other.mkdir()
        (other / "a-heron.md").write_text("# Another heron\n\nNobody has looked.\n")
        os.environ["FAKE_REPLY"] = reply(known=("yes", "Krom, 1967"))
        self.run_main("check", self.heron, "--keep", keep)
        self.assertIn("not checked yet", self.run_main("pile", other, "--keep", keep)[1])
        self.assertNotIn("Krom", self.run_main("pile", other, "--keep", keep)[1])
        os.environ["FAKE_REPLY"] = reply()
        self.assertNotIn("Krom", self.run_main("check", other / "a-heron.md", "--keep", keep)[1])
        self.assertIn("Krom", self.run_main("check", self.heron, "--keep", keep)[1])  # its own is still found
        self.assertEqual(len(list(keep.glob("a-heron.md.*.jsonl"))), 2)

    def test_the_default_folder_named_by_keep_is_the_same_files(self):
        self.run_main("check", self.heron)
        self.assertIn("Stored finding", self.run_main("check", self.heron, "--keep", self.kept)[1])

    def test_an_address_with_parentheses_is_kept_and_counts_as_opened(self):
        url = "https://en.wikipedia.org/wiki/P_(complexity)"
        self.assertEqual(pc.source({"what": "W", "url": url}, {"summary": {url}, "search": set()}),
                         {"what": "W", "url": url, "read": "summary"})

    def test_every_shape_of_refusal_is_one(self):
        shapes = {
            "message": event(type="assistant", request_id="req_A", message={"stop_reason": "refusal", "stop_details": {"category": "c"}}),
            "fallback": event(type="system", subtype="model_refusal_fallback", request_id="req_A", api_refusal_category="c"),
            "no fallback": event(type="system", subtype="model_refusal_no_fallback", request_id="req_A", api_refusal_category="c"),
            "result": event(type="result", subtype="success", stop_reason="refusal", result=reply()),
            "a second try": DELTA + "\n" + event(type="stream_event", event={"type": "message_start"}) + "\n"
            + event(type="result", subtype="success", result=reply(claim="an answer from the retry")),
        }
        for n, (name, stream) in enumerate(shapes.items()):
            with self.subTest(shape=name):
                self.heron.write_text(f"# Heron, version {n}\n")
                os.environ["FAKE_STREAM"] = stream
                code, out, _ = self.run_main("check", self.heron)
                self.assertEqual(code, 3)
                self.assertNotIn("an answer from the retry", out)
                self.assertFalse((self.kept / "a-heron.md.jsonl").exists())

    def test_what_cannot_be_checked_is_named_and_the_rest_goes_on(self):
        (self.seeds / "photo.jpg").write_bytes(b"\xff\xd8\xff\xe0")
        (self.seeds / "blank.md").write_text(" \n")
        code, out, err = self.run_main("check", self.seeds / "photo.jpg", self.seeds / "blank.md", self.seeds / "none.md", self.heron)
        self.assertEqual(code, 1)
        for why in ("`photo.jpg`\n\nNot checked: it is not text", "`blank.md`\n\nNot checked: it is empty", "`none.md`\n\nNot checked: No such file"):
            self.assertIn(why, out)
        self.assertIn("## Where the heron sleeps", out)
        self.assertEqual((len(self.handed()), err.count("\n")), (1, 3))

    def test_an_error_from_the_model_is_no_finding(self):
        os.environ["FAKE_STREAM"] = event(type="result", subtype="success", is_error=True, result="usage limit")
        code, out, _ = self.run_main("check", self.heron)
        self.assertEqual(code, 1)
        self.assertIn("usage limit", out)
        self.assertFalse(self.kept.exists())

    def test_the_pile_moves_a_bad_answer_down_in_red_and_removes_nothing(self):
        (self.seeds / "d-lark.md").write_text("no heading \x1b[2J")
        os.environ["FAKE_REPLIES"] = json.dumps([reply(known=("yes", "Krom,\n1967 \x1b[0m")), reply(), reply(barrier=("unsure", "may relativize"))])
        self.run_main("check", *(self.seeds / n for n in ("a-heron.md", "b-owl.md", "c-wren.md")))
        code, out, _ = self.run_main("pile", self.seeds, "--color")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0], "4 texts, 3 checked, 1 in red at the bottom")
        self.assertRegex(lines[2], r"^ 1  low     What the owl eats · checked \d{4}-\d\d-\d\d$")
        self.assertEqual(lines[3], " 2  -       d-lark.md · not checked yet")
        self.assertRegex(lines[4], r"^\x1b\[33m 3  medium  How the wren sings · checked .*\x1b\[0m$")
        self.assertEqual(lines[5], "\x1b[33m            unsure · Does a known barrier stop it? may relativize\x1b[0m")
        self.assertRegex(lines[6], r"^\x1b\[31m 4  HIGH    Where the heron sleeps · checked .*\x1b\[0m$")
        self.assertEqual(lines[7], "\x1b[31m            yes · Is it already known? Krom, 1967 [0m\x1b[0m")
        plain = self.run_main("pile", self.seeds)[1]
        self.assertNotIn("\x1b", plain)
        self.assertIn(" 4  HIGH    Where the heron sleeps", plain)
        got = json.loads(self.run_main("pile", self.seeds, "--json")[1])
        self.assertEqual([(Path(e["file"]).name, e["risk"]) for e in got], [("b-owl.md", "low"), ("d-lark.md", None), ("c-wren.md", "medium"), ("a-heron.md", "high")])
        self.assertEqual(got[3]["bad"], [{"question": "Is it already known?", "answer": "yes", "why": "Krom, 1967 \x1b[0m"}])
        self.assertEqual(len(self.handed()), 3)  # the pile asks no model

    def test_the_pile_says_when_the_text_changed_since_its_check(self):
        os.environ["FAKE_REPLY"] = reply(known=("yes", "known"))
        self.run_main("check", self.heron)
        self.heron.write_text("# Where the heron sleeps\n\nRewritten.\n")
        out = self.run_main("pile", self.seeds)[1]
        self.assertRegex(out, r" 3  HIGH    Where the heron sleeps · checked \S+, and the text has changed since")

    def test_the_trial_counts_hits_misses_and_false_alarms(self):
        cases = self.seeds.parent / "cases"
        cases.mkdir()
        want = {"one.md": ["known"], "two.md": ["barrier"], "three.md": ["small_case", "open_problem"], "sound.md": [], "gone.md": []}
        (cases / "expected.json").write_text(json.dumps(want))
        for name in list(want)[:4]:
            (cases / name).write_text(f"# {name}\n")
        os.environ["FAKE_REPLIES"] = json.dumps([
            reply(known=("yes", "w")), reply(barrier=("unsure", "w"), known=("yes", "w")),
            reply(open_problem=("yes", "w")), reply(small_case=("unsure", "w"))])
        code, out, _ = self.run_main("trial", cases, "--model", "sonnet")
        self.assertEqual(code, 1)  # gone.md could not be checked
        self.assertIn("sonnet high · web off · 5 texts", out)
        self.assertRegex(out, r" one\.md +planted known +hit \(known\)")
        self.assertRegex(out, r" two\.md +planted barrier +false alarm \(known\), unsure \(barrier\)")
        self.assertRegex(out, r" three\.md +planted small_case, open_problem +miss \(small_case\), hit \(open_problem\)")
        self.assertRegex(out, r" sound\.md +nothing planted +doubt \(small_case\)")
        self.assertRegex(out, r" gone\.md +not checked: No such file")
        self.assertIn("Planted 4: 2 hit, 1 raised only as unsure, 1 missed", out)
        self.assertIn("Not planted 12: 1 false alarms (a yes), 1 unsure", out)
        self.assertIn("Cost: $1.0000, the sum of what the calls reported", out)
        self.assertEqual(sorted(p.name for p in cases.iterdir()), ["expected.json", "one.md", "sound.md", "three.md", "two.md"])  # keeps nothing

    def test_a_trial_for_other_questions_is_not_run(self):
        cases = self.seeds.parent / "cases"
        cases.mkdir()
        for said in ('{"one.md": ["novelty"]}', "{}", "[1]", "not json"):
            with self.subTest(said):
                (cases / "expected.json").write_text(said)
                code, _, err = self.run_main("trial", cases)
                self.assertEqual((code, self.handed()), (1, []))
                self.assertIn("expected.json", err)

    def test_a_replaced_prompt_file_changes_the_questions_and_no_code(self):
        other = self.seeds.parent / "other.md"
        other.write_text("<!-- for people -->\nYou screen.\n\n## dull: Is it dull?\n\n## long: Is it too long?\n\nReply in JSON.\n")
        with mock.patch.object(pc, "PROMPT", other):
            os.environ["FAKE_REPLY"] = json.dumps({"claim": "c", "answers": {
                "long": {"answer": "yes", "why": "it runs on", "sources": []}, "dull": {"answer": "no", "why": "it is not", "sources": []}}})
            code, out, _ = self.run_main("check", self.heron)
            self.assertEqual(code, 0)
            self.assertIn("> - **Is it too long?** yes: it runs on", out)
            self.assertIn("- **Is it dull?** no: it is not", out)
            system = self.handed()[0]["argv"][-1]
            self.assertTrue(system.startswith("You screen."))
            self.assertNotIn("for people", system)
            os.environ["FAKE_REPLY"] = reply()  # the answers to the questions it used to ask
            self.assertEqual(self.run_main("check", self.heron, "--again")[0], 1)
            other.write_text("No question here.\n")
            with self.assertRaisesRegex(pc.config.ConfigError, "asks nothing"):
                self.run_main("check", self.heron)

    def test_usage(self):
        for args in ([], ["check"], ["pile"], ["trial"], ["rank", "x"], ["check", "x", "--color"]):
            with self.subTest(args=args), self.assertRaises(SystemExit) as e:
                self.run_main(*args)
            self.assertEqual(e.exception.code, 2)
        code, _, err = self.run_main("pile", self.seeds / "none")
        self.assertEqual(code, 1)
        self.assertIn("no folder", err)


if __name__ == "__main__":
    unittest.main()
