#!/usr/bin/env python3
# Tests for project-dashboard. Run: python3 bin/project-dashboard.test.py
# Every queue, statement, run and reading is invented here; no model is called
# and nothing reaches GitHub. The state repo is a git repo in a temp folder.
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def load(name, folder=HERE):
    mod = name.replace("-", "_")
    spec = importlib.util.spec_from_loader(mod, importlib.machinery.SourceFileLoader(mod, str(folder / name)))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


pd = load("project-dashboard")
sr = load("statement-record", Path(pd.config.lean_tools()) / "bin")

NOW, LOOKED = "2026-03-10T08:00:00Z", "2026-03-01T09:00:00Z"
SHARE = {"percent": 10, "week_usd": 70.0, "day_usd": 10.0}


def stmt(name, risk, read="no", checks=(), fp="aaaaaaaaaaaaaaaa", sig=None):
    return {"id": f"birds:Nests:{name}", "package": "nests", "module": "Nests", "name": name, "state": "proved", "axioms": [],
            "signature": sig or f"{name} (n : Nat) : nests n ≤ 2 * n", "fp": fp, "since": None, "checks": list(checks),
            "risk": risk, "read": read, "read_at": "2026-02-01T00:00:00Z" if read == "yes" else ""}


FLAG = {"check": "refuto", "ts": "2026-03-05T10:00:00Z", "ran": ["hypotheses"], "result": "1 found", "incomplete": False,
        "flags": [{"kind": "vacuous", "why": "the hypothesis can never hold"}], "current": True}
CLEAN = {"check": "refuto", "ts": "2026-02-02T10:00:00Z", "ran": ["hypotheses"], "result": "nothing found", "incomplete": False,
         "flags": [], "current": True}
QUEUE = {"queue": "birds", "share": SHARE, "ranked": "2026-03-06T00:00:00Z", "by": "a-model high", "note": "Herons first.",
         "refused": None, "failed": None, "order": "ranked", "written": "plan.md", "usd": 12.5, "guessed_usd": 4.0, "minutes": 3,
         "priorities": [{"file": "pri/more-owls.md", "title": "More owls", "state": "not read yet", "moved": None}],
         "entries": [{"entry": "seeds/heron.md", "title": "Where the heron sleeps", "run": "Walk the reeds.", "usd": 4.0, "runs": 1, "spent_usd": 2.0},
                     {"entry": "seeds/owl.md", "title": "Count the owls", "run": "One night.", "usd": 8.5, "runs": 0, "spent_usd": 0}],
         "unranked": [{"entry": "seeds/wren.md", "title": "Wren", "placed": "path", "runs": 0, "spent_usd": 0}]}


def facts(**over):
    f = {"name": "birds", "now": NOW, "repo": "someone/state", "root": "/r", "since": LOOKED, "missing": [],
         "cfg": {"queue": "birds", "record": "birds", "seeds": "seeds", "out": "page.md"},
         "read": "read", "priorities": "pri", "record_dir": "record", "queue": json.loads(json.dumps(QUEUE)),
         "runs": [{"ts": "2026-02-20T00:00:00Z", "entry": "seeds/heron.md", "usd": 1.0, "found": "old news", "done": False},
                  {"ts": "2026-03-04T00:00:00Z", "entry": "seeds/heron.md", "usd": 1.0, "found": "a heron at the north bank", "done": False}],
         "record": {"ts": "2026-03-09T06:00:00Z", "packages": [{"package": "nests", "built": True, "why": ""}],
                    "statements": [stmt("count_le", "high", checks=[FLAG]), stmt("count_pos", "unknown"),
                                   stmt("count_zero", "low", checks=[CLEAN]), stmt("count_one", "low", read="yes", checks=[CLEAN])]},
         "versions": [{"ts": "2026-02-01T00:00:00Z", "id": "birds:Nests:count_zero", "fp": "1"},
                      {"ts": "2026-03-03T00:00:00Z", "id": "birds:Nests:count_zero", "fp": "2"},
                      {"ts": "2026-03-03T00:00:00Z", "id": "birds:Nests:count_pos", "fp": "3"}],
         "texts": [], "added": {"seeds/wren.md": "2026-03-07T00:00:00Z"},
         "titles": {"seeds/heron.md": "Where the heron sleeps", "seeds/owl.md": "Count the owls", "seeds/wren.md": "Wren"}}
    f.update(over)
    return f


def value(url):
    """What a new-file link fills the file with."""
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("value", [""])[0]


def links(text):
    import re
    return re.findall(r"\]\((https://[^)]+)\)", text)


class PageTest(unittest.TestCase):
    def test_the_sections_come_in_order(self):
        got = pd.page(facts())
        heads = ["# birds", "[!IMPORTANT]", "## Since your last look", "## In red", "## Not read yet, riskiest first (3 of 3)",
                 "## The queue", "## Steer"]
        self.assertEqual(sorted(heads, key=got.index), heads)
        self.assertIn("Your last look was 2026-03-01 09:00Z, 8d ago", got)
        self.assertIn("Written 2026-03-10 08:00Z; statements as of 2026-03-09 06:00Z. ", got)
        self.assertIn("Written 2026-03-10 08:00Z. ", pd.page(facts(record=None)))

    def test_since_the_last_look_counts_only_what_came_after_it(self):
        got = pd.page(facts())
        self.assertIn("**1 run**, $1.00", got)
        self.assertIn("a heron at the north bank", got)
        self.assertNotIn("old news", got)
        self.assertIn("**1 statement new**: `count_pos`", got)
        self.assertIn("**1 statement changed**: `count_zero`", got)
        self.assertIn("**1 check on statements**, 1 flagging something", got)
        self.assertIn("**1 new in the queue**: [Wren]", got)
        self.assertIn("**Ranked** 2026-03-06 00:00Z by a-model high: Herons first.", got)

    def test_nothing_since_says_so(self):
        got = pd.page(facts(since="2026-03-09T00:00:00Z", added={}))
        self.assertIn("Nothing has happened since.", got)

    def test_weeks_away_leave_one_page_with_the_newest_few(self):
        runs = [{"ts": f"2026-03-0{d}T{h:02}:00:00Z", "entry": "seeds/owl.md", "usd": 0.5, "found": f"run {d}-{h}", "done": False}
                for d in range(2, 10) for h in range(3)]
        rows = [stmt(f"s{n:02}", "unknown") for n in range(25)]
        got = pd.page(facts(since=None, runs=runs, record={"packages": [], "statements": rows}))
        self.assertIn("## Since the start: you have not looked yet", got)
        self.assertIn("**24 runs**, $12.00", got)
        since = got.split("## Since")[1].split("## In red")[0]
        self.assertEqual(since.count("run 9-"), 3)
        self.assertIn("and 19 more", got)
        self.assertIn("## Not read yet, riskiest first (10 of 25)", got)
        self.assertNotIn("`s10`", got)
        self.assertLess(len(got.splitlines()), 120)

    def test_unread_come_riskiest_first_each_with_a_reading_that_names_it(self):
        got = pd.page(facts())
        part = got[got.index("## Not read yet"):got.index("## The queue")]
        self.assertLess(part.index("count_le"), part.index("count_pos"))
        self.assertNotIn("count_one", part)
        urls = [u for u in links(part) if "/new/main/read?" in u]
        self.assertEqual(value(urls[0]), "birds:Nests:count_le@aaaaaaaaaaaaaaaa\n")
        self.assertEqual(value(urls[-1]).splitlines(), [f"birds:Nests:{n}@aaaaaaaaaaaaaaaa" for n in ("count_le", "count_pos", "count_zero")])

    def test_a_reading_from_the_link_is_one_statement_record_counts(self):
        rows = facts()["record"]["statements"][:3]
        url = pd.reading(facts(), rows)
        with tempfile.TemporaryDirectory() as d:
            name = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["filename"][0]
            (Path(d) / name).write_text(value(url))
            got = sr.readings(d, [r["id"] for r in rows])
        self.assertEqual({i: [x["fp"] for x in v] for i, v in got.items()}, {r["id"]: ["aaaaaaaaaaaaaaaa"] for r in rows})
        self.assertFalse(sr.readings(d, []))

    def test_the_red_holds_every_kind(self):
        f = facts(texts=[{"file": "/r/seeds/kite.md", "title": "Kites", "risk": "high", "checked": "2026-03-08T00:00:00Z", "changed_since": False,
                          "refused": False, "bad": [{"question": "Is it already known?", "answer": "yes", "why": "a 1990 paper"}]},
                         {"file": "/r/seeds/hawk.md", "title": "Hawks", "risk": None, "checked": None, "changed_since": False,
                          "refused": True, "bad": []}])
        f["queue"]["refused"] = {"ts": "2026-03-07T00:00:00Z", "request_id": "req_A"}
        part = pd.page(f).split("## In red")[1].split("##")[0]
        self.assertIn("> [!CAUTION]", part)
        for words in ("`birds:Nests:count_le`", "vacuous: the hypothesis can never hold", "[Kites](https://github.com/someone/state/blob/main/seeds/kite.md)",
                      "seeds/prose-check/kite.md.md", "refused the check of [Hawks]", "request `req_A`"):
            self.assertIn(words, part)

    def test_a_statement_red_for_an_axiom_names_it_everywhere_it_shows(self):
        ax = stmt("count_ax", "high", checks=[CLEAN])
        ax["axioms"] = ["Nests.magic", "sorryAx"]
        f = facts(since="2026-03-09T00:00:00Z")
        f["record"]["statements"] = [ax]
        got = pd.page(f)
        top = got.split("[!IMPORTANT]")[1].split("##")[0]
        red = got.split("## In red")[1].split("##")[0]
        unread = got.split("## Not read yet")[1].split("##")[0]
        for part in (top, red, unread):
            self.assertIn("assumes `Nests.magic`", part)
            self.assertNotIn("sorryAx", part)
        self.assertNotIn("assumes", pd.checks_line(stmt("count_zero", "low", checks=[CLEAN])))

    def test_a_text_edited_since_its_check_says_so_in_red(self):
        f = facts(texts=[{"file": "/r/seeds/kite.md", "title": "Kites", "risk": "high", "checked": "2026-03-08T00:00:00Z", "changed_since": True,
                          "refused": False, "bad": [{"question": "Is it already known?", "answer": "yes", "why": "a 1990 paper"}]}])
        part = pd.page(f).split("## In red")[1].split("##")[0]
        self.assertIn("[Kites](https://github.com/someone/state/blob/main/seeds/kite.md) is in red, and the text has changed since: ", part)

    def test_a_refused_text_is_news_since_the_last_look_and_sorts_by_when(self):
        with tempfile.TemporaryDirectory() as d:
            seeds = Path(d) / "seeds"
            (seeds / "prose-check").mkdir(parents=True)
            (seeds / "hawk.md").write_text("# Hawks\n")
            marker = pd.pc.refusal_record(pd.pc.kept(seeds / "hawk.md", None)[0].parent, "# Hawks\n")
            marker.write_text(json.dumps({"ts": "2026-03-09T12:00:00Z", "request_id": "req_B", "category": "x"}))
            hawk = {"file": str(seeds / "hawk.md"), "title": "Hawks", "risk": None, "checked": None, "changed_since": False,
                    "refused": True, "bad": []}
            got = pd.page(facts(root=d, texts=[hawk]))
            later = pd.page(facts(root=d, texts=[hawk], since="2026-03-09T13:00:00Z"))
        self.assertIn("- **The API refused** the check of 1 text: [Hawks](https://github.com/someone/state/blob/main/seeds/hawk.md)", got)
        reds = got.split("> [!CAUTION]\n")[1].split("\n\n")[0].splitlines()
        self.assertIn("refused the check of [Hawks]", reds[0])  # newest first, ahead of the 2026-03-05 statement
        self.assertNotIn("The API refused** the check", later)

    def test_a_refused_check_of_a_text_already_in_red_is_still_news(self):
        with tempfile.TemporaryDirectory() as d:
            seeds = Path(d) / "seeds"
            (seeds / "prose-check").mkdir(parents=True)
            (seeds / "kite.md").write_text("# Kites, edited\n")
            marker = pd.pc.refusal_record(pd.pc.kept(seeds / "kite.md", None)[0].parent, "# Kites, edited\n")
            marker.write_text(json.dumps({"ts": "2026-03-09T12:00:00Z", "request_id": "req_C", "category": "x"}))
            kite = {"file": str(seeds / "kite.md"), "title": "Kites", "risk": "high", "checked": "2026-02-08T00:00:00Z",
                    "changed_since": True, "refused": True, "bad": [{"question": "Is it already known?", "answer": "yes", "why": "a paper"}]}
            got = pd.page(facts(root=d, texts=[kite]))
        reds = got.split("> [!CAUTION]\n")[1].split("\n\n")[0].splitlines()
        self.assertIn("refused the check of [Kites]", reds[0])
        self.assertTrue(any("is in red, and the text has changed since" in x for x in reds))
        self.assertIn("- **The API refused** the check of 1 text: [Kites]", got)

    def test_no_red_says_so(self):
        f = facts()
        f["record"]["statements"] = [stmt("a", "low", checks=[CLEAN])]
        self.assertIn("Nothing is in red.", pd.page(f))

    def test_the_queue_shows_its_cost_and_share_and_the_slider(self):
        part = pd.page(facts()).split("## The queue")[1].split("## Steer")[0]
        self.assertIn("1. **$4.00** [Where the heron sleeps]", part)
        self.assertIn("1 run so far, $2.00", part)
        self.assertIn("Not ranked, no price:", part)
        self.assertIn("3. [Wren]", part)
        self.assertIn("One run of each ranked entry: $12.50, $4.00 of it on guessed prices", part)
        self.assertIn("an even day is $10.00, which covers the first 1.", part)
        self.assertIn('share-slider page birds', part)

    def test_an_unranked_queue_says_which_order_it_is(self):
        f = facts()
        f["queue"].update(entries=[], order="written", ranked=None, refused={"ts": "2026-03-07T00:00:00Z", "request_id": "req_A"})
        part = pd.page(f).split("## The queue")[1]
        self.assertIn("The order below is the written one, from plan.md", part)
        self.assertNotIn("One run of each", part)

    def test_the_steering_links_open_new_files_in_the_right_folders(self):
        part = pd.page(facts()).split("## Steer")[1]
        urls = links(part)
        self.assertTrue(urls[0].startswith("https://github.com/someone/state/new/main/seeds?filename=2026-03-10-.md"))
        self.assertTrue(urls[1].startswith("https://github.com/someone/state/new/main/pri?filename=2026-03-10-.md"))
        self.assertEqual(urls[2], "https://github.com/someone/state/blob/main/pri/more-owls.md")
        self.assertIn("(not read yet)", part)
        self.assertEqual(value(urls[3]), f"Looked at the page written {NOW}.\n")
        self.assertIn("/new/main/read?filename=2026-03-10-0800-looked.md", urls[3])

    def test_a_reading_names_its_file_by_the_pages_time_so_a_later_page_names_a_new_one(self):
        rows = facts()["record"]["statements"][:3]
        names = [urllib.parse.parse_qs(urllib.parse.urlsplit(pd.reading(facts(now=now), rows)).query)["filename"][0]
                 for now in (NOW, "2026-03-10T15:30:00Z")]
        self.assertRegex(names[0], r"^2026-03-10-0800-3-statements-[0-9a-f]{6}\.md$")
        self.assertEqual(names[1], names[0].replace("0800", "1530"))

    def test_statements_whose_names_slug_alike_get_different_reading_files(self):
        rows = [dict(facts()["record"]["statements"][0], id=f"birds:Nests:{n}", name=n) for n in ("count_le", "count_le'", "Count.le")]
        names = {urllib.parse.parse_qs(urllib.parse.urlsplit(pd.reading(facts(), [r])).query)["filename"][0] for r in rows}
        self.assertEqual(len(names), 3)
        self.assertTrue(all(n.startswith("2026-03-10-0800-count-le-") for n in names))

    def test_what_could_not_be_read_is_named_and_the_rest_still_shows(self):
        got = pd.page(facts(queue=None, record=None, missing=["the record: no record kept yet"]))
        self.assertIn("> [!WARNING]", got)
        self.assertIn("no record kept yet", got)
        self.assertIn("The queue could not be read.", got)
        self.assertIn("The record holds no statement yet.", got)

    def test_text_from_files_cannot_break_the_page(self):
        f = facts()
        f["queue"]["entries"][0]["title"] = "Herons](https://elsewhere) <script>"
        f["record"]["statements"][0]["signature"] = "a `b` ```c```"
        got = pd.page(f)
        self.assertIn("Herons\\](https://elsewhere) \\<script\\>", got)
        self.assertNotIn("<script>", got)
        self.assertIn("> ````lean\n> a `b` ```c```\n> ````", got)

    def test_a_signature_of_several_lines_stays_inside_the_callout(self):
        f = facts()
        f["record"]["statements"][0]["signature"] = "foo (n : Nat)\n    (h : 0 < n) :\n    n ≠ 0"
        top = pd.page(f).split("> [!IMPORTANT]\n")[1].split("\n\n")[0].splitlines()
        self.assertEqual(top[1:6], ["> ```lean", "> foo (n : Nat)", ">     (h : 0 < n) :", ">     n ≠ 0", "> ```"])
        self.assertTrue(all(x.startswith(">") for x in top))
        self.assertIn("[I read this](", top[-1])


class PickTest(unittest.TestCase):
    def first(self, f):
        return pd.pick(f)[0]

    def test_a_statement_new_in_red_comes_first(self):
        self.assertIn("`birds:Nests:count_le` is new in red since you looked", self.first(facts()))
        self.assertIn("```lean", "\n".join(pd.pick(facts())))

    def test_an_old_red_statement_not_read_comes_next(self):
        self.assertIn("is in red and not read", self.first(facts(since="2026-03-09T00:00:00Z")))

    def test_then_other_red_then_the_newest_run_then_the_riskiest_unread_then_the_queue(self):
        f = facts()
        f["record"]["statements"] = [stmt("a", "unknown"), stmt("b", "low", read="yes", checks=[CLEAN])]
        f["queue"]["refused"] = {"ts": "2026-03-07T00:00:00Z", "request_id": "req_A"}
        self.assertIn("refused the last ranking", self.first(f))
        f["queue"]["refused"] = None
        self.assertIn("the newest run, 2026-03-04", self.first(f))
        f["runs"] = []
        self.assertIn("`birds:Nests:a`, the riskiest statement not read", self.first(f))
        f["record"]["statements"] = []
        self.assertIn("next in the queue, [Where the heron sleeps]", self.first(f))
        self.assertEqual(self.first(facts(queue=None, record=None, runs=[])), "**Nothing new to read.**")


def git(root, *args, at=None):
    env = {**os.environ, "GIT_AUTHOR_DATE": at or "", "GIT_COMMITTER_DATE": at or ""} if at else None
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, env=env)


def repo(d):
    root = Path(d) / "state"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    return root


def commit(root, path, text, at):
    p = root / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    git(root, "add", path)
    git(root, "commit", "-q", "-m", path, at=at)


class GitTest(unittest.TestCase):
    def test_the_last_look_is_the_newest_reading_or_priority_but_not_a_readme(self):
        with tempfile.TemporaryDirectory() as d:
            root = repo(d)
            self.assertIsNone(pd.last_look(root, ["read", "pri"]))
            commit(root, "read/a.md", "x", "2026-03-01T09:00:00Z")
            commit(root, "pri/README.md", "how", "2026-03-05T00:00:00Z")
            commit(root, "seeds/s.md", "an agent's", "2026-03-06T00:00:00Z")
            self.assertEqual(pd.last_look(root, ["read", "pri"]), "2026-03-01T09:00:00Z")
            commit(root, "pri/b.md", "owls", "2026-03-02T00:00:00Z")
            self.assertEqual(pd.last_look(root, ["read", "pri", None]), "2026-03-02T00:00:00Z")
            (root / "read/new.md").write_text("not committed yet")
            os.utime(root / "read/new.md", (1773300000, 1773300000))
            self.assertEqual(pd.last_look(root, ["read", "pri"]), pd.when.stamp(1773300000))

    def test_an_edit_to_a_committed_reading_moves_the_last_look(self):
        with tempfile.TemporaryDirectory() as d:
            root = repo(d)
            commit(root, "read/a.md", "x", "2026-03-01T09:00:00Z")
            (root / "read/a.md").write_text("x, edited")
            os.utime(root / "read/a.md", (1773300000, 1773300000))
            self.assertEqual(pd.last_look(root, ["read"]), pd.when.stamp(1773300000))

    def test_added_is_when_a_file_now_there_was_first_committed(self):
        with tempfile.TemporaryDirectory() as d:
            root = repo(d)
            commit(root, "seeds/old.md", "1", "2026-02-01T00:00:00Z")
            commit(root, "seeds/new.md", "1", "2026-03-05T00:00:00Z")
            commit(root, "seeds/old.md", "2", "2026-03-06T00:00:00Z")
            commit(root, "seeds/gone.md", "1", "2026-03-06T00:00:00Z")
            commit(root, "seeds/README.md", "1", "2026-03-06T00:00:00Z")
            git(root, "rm", "-q", "seeds/gone.md")
            git(root, "commit", "-q", "-m", "rm", at="2026-03-07T00:00:00Z")
            self.assertEqual(pd.added(root, ["seeds"], LOOKED), {"seeds/new.md": "2026-03-05T00:00:00Z"})
            self.assertEqual(set(pd.added(root, ["seeds"], None)), {"seeds/new.md", "seeds/old.md"})
            self.assertEqual(pd.added(root, [], None), {})

    def test_added_holds_only_what_the_queue_reads_as_an_entry(self):
        with tempfile.TemporaryDirectory() as d:
            root = repo(d)
            for path in ("seeds/kite.md", "seeds/.hidden.md", "seeds/prose-check/kite.md.md", "seeds/prose-check/kite.md.jsonl",
                         "seeds/prose-check/0a1b.refused.json"):
                commit(root, path, "1", "2026-03-05T00:00:00Z")
            for folder in ("seeds", "seeds/"):
                self.assertEqual(pd.added(root, [folder], None), {"seeds/kite.md": "2026-03-05T00:00:00Z"})

    def test_a_file_with_a_non_ascii_name_is_seen(self):
        with tempfile.TemporaryDirectory() as d:
            root = repo(d)
            commit(root, "seeds/café.md", "1", "2026-03-05T00:00:00Z")
            self.assertEqual(pd.added(root, ["seeds"], LOOKED), {"seeds/café.md": "2026-03-05T00:00:00Z"})
            (root / "read").mkdir()
            (root / "read/naïve.md").write_text("not committed yet")
            os.utime(root / "read/naïve.md", (1773300000, 1773300000))
            self.assertEqual(pd.last_look(root, ["read"]), pd.when.stamp(1773300000))


class MainTest(unittest.TestCase):
    def cfg(self, root):
        return {"state_repo": {"github": "someone/state", "search": []}, "plan": {"week_usd": 70, "shares": {"birds": 10}},
                "queues": {"birds": {"entries": ["seeds"], "dir": "q", "priorities": "pri"}},
                "records": {"birds": {"repo": str(root), "prose": ["seeds"], "read": "read", "dir": "record"}},
                "lean_tools": {"dir": "~/nests/tools"},
                "dashboards": {"birds": {"queue": "birds", "record": "birds", "seeds": "seeds", "out": "birds/README.md"}}}

    def run_main(self, root, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"CLAUDE_STATE_REPO": str(root)}), \
                mock.patch.object(pd.config, "load", lambda *a: self.cfg(root)), redirect_stdout(out), redirect_stderr(err):
            code = pd.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_it_writes_the_page_from_the_files_and_says_what_it_could_not_read(self):
        with tempfile.TemporaryDirectory() as d:
            root = repo(d)
            commit(root, "seeds/heron.md", "# Where the heron sleeps\n", "2026-03-05T00:00:00Z")
            commit(root, "read/x.md", "birds:Nests:a\n", "2026-03-01T09:00:00Z")
            code, out, err = self.run_main(root, "birds")
            self.assertEqual((code, err), (0, ""))
            page = Path(out.strip()).read_text()
            self.assertEqual(Path(out.strip()), root / "birds/README.md")
            self.assertIn("Your last look was 2026-03-01 09:00Z", page)
            self.assertIn("**1 new in the queue**: [Where the heron sleeps]", page)
            self.assertIn("no record kept yet", page)
            self.assertRegex(page, r"run \\`~/nests/tools/bin/statement-record update birds\\`")  # not on PATH: the path in full
            self.assertIn("The order below is by path", page)
            self.assertNotIn("\n\n\n", page)
            self.assertEqual(self.run_main(root, "birds", "--out", "-")[1].splitlines()[0], "# birds: what to read, and how to steer")

    def test_a_package_the_record_could_not_read_is_named_not_put_in_red(self):
        with tempfile.TemporaryDirectory() as d:
            root = repo(d)
            commit(root, "seeds/heron.md", "# Heron\n", "2026-03-05T00:00:00Z")
            commit(root, "record/record.json", json.dumps({"packages": [{"package": "eggs", "built": False, "why": "not built"}],
                                                           "statements": [stmt("a", "low", checks=[CLEAN])]}), "2026-03-05T00:00:00Z")
            page = self.run_main(root, "birds", "--out", "-")[1]
            self.assertIn("> - the record's package eggs, so its statements are as an earlier update read them: not built", page)
            self.assertIn("Nothing is in red.", page)
            self.assertIn("`a`", page)

    def test_an_unknown_dashboard_fails_with_why(self):
        with tempfile.TemporaryDirectory() as d:
            code, _, err = self.run_main(repo(d), "fish")
            self.assertEqual(code, 1)
            self.assertIn("dashboards.fish", err)

    def test_the_shipped_config_names_a_queue_and_a_record_that_exist(self):
        cfg = json.loads((HERE.parent / "config.json").read_text())
        for name, d in cfg["dashboards"].items():
            if name == "source":
                continue
            with self.subTest(name):
                self.assertIn(d["queue"], cfg["queues"])
                self.assertIn(d["record"], cfg["records"])
                self.assertIn(d["seeds"], cfg["queues"][d["queue"]]["entries"])


if __name__ == "__main__":
    unittest.main()
