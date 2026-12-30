#!/usr/bin/env python3
# Tests for prose-budget. Run: python3 bin/prose-budget.test.py
#
# Every rule gets a positive and a negative case, symphony's runbook-lint
# cases are ported one for one, and the false positives that bit the three
# source repos each get a regression: hyphenated identifiers, a cited
# surname on the voice list, prose hidden in a fence, tables without a
# leading pipe, indented test titles.
import importlib.util
import importlib.machinery
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ENGINE = Path(__file__).resolve().parent / "prose-budget"
spec = importlib.util.spec_from_loader("prose_budget", importlib.machinery.SourceFileLoader("prose_budget", str(ENGINE)))
pb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pb)


class ProseCountingTest(unittest.TestCase):
    """Symphony's cases, verbatim."""

    def test_ignores_fences_headings_tables_blanks(self):
        text = ("# Title\n\none two three\n\n```sh\nthis whole fenced block is free of charge entirely\n```\n\n"
                "| col | col |\n| --- | --- |\n| a | b |\n")
        self.assertEqual(pb.count_prose_words(text), 3)

    def test_shell_comments_inside_fences_count(self):
        text = "## A\n\n```bash\n#!/bin/sh\n# four words of prose\nrun --flag  # not counted\n```\n"
        self.assertEqual(pb.count_prose_words(text), 4)

    def test_inline_code_spans_are_free(self):
        self.assertEqual(pb.count_prose_words("## A\n\nrun `docker compose up -d` now\n"), 2)

    def test_index_section_is_exempt(self):
        self.assertEqual(pb.count_prose_words("## Where things are\n\nlink one link two link three\n"), 0)

    def test_words_attributed_to_enclosing_section(self):
        counts = [(t, n) for t, n, _ in pb.section_word_counts("## A\n\none two\n\n## B\n\nthree four five\n")]
        self.assertEqual(counts, [("A", 2), ("B", 3)])

    def test_repeated_section_titles_stay_separate(self):
        counts = [(t, n) for t, n, _ in pb.section_word_counts("## Backup\n\none two\n\n## Backup\n\nthree four five\n")]
        self.assertEqual(counts, [("Backup", 2), ("Backup", 3)])

    def test_four_backtick_fence_survives_a_nested_triple_backtick(self):
        self.assertEqual(pb.count_prose_words("## A\n\n````\nsome prose with ``` inside a fence\n````\n\nafter\n"), 1)

    def test_table_without_leading_pipes_is_free(self):
        text = "## A\n\nHeader | Header\n------ | ------\nvalue | value\n\nreal words here\n"
        self.assertEqual(pb.count_prose_words(text), 3)

    def test_section_heading_line_is_reported(self):
        self.assertEqual(pb.section_word_counts("intro\n\n## A\n\nx\n")[1][2], 3)


class HelpersTest(unittest.TestCase):
    def test_glob_double_star(self):
        self.assertTrue(pb.matches(["docs/**/*.md"], "docs/a.md"))
        self.assertTrue(pb.matches(["docs/**/*.md"], "docs/adr/0001.md"))
        self.assertFalse(pb.matches(["docs/*.md"], "docs/adr/0001.md"))
        self.assertFalse(pb.matches(["*.md"], "docs/a.md"))
        self.assertTrue(pb.matches(["reference/**"], "reference/x/y.txt"))

    def test_glob_negation_excludes_subtree(self):
        globs = ["docs/**/*.md", "!docs/proposals/**"]
        self.assertTrue(pb.matches(globs, "docs/a.md"))
        self.assertTrue(pb.matches(globs, "docs/adr/0001.md"))
        self.assertFalse(pb.matches(globs, "docs/proposals/x.md"))
        self.assertFalse(pb.matches(globs, "docs/proposals/reviews/y.md"))

    def test_glob_negation_alone_matches_nothing(self):
        self.assertFalse(pb.matches(["!docs/proposals/**"], "docs/a.md"))

    def test_headroom_cap_is_20_percent_up_to_the_next_10(self):
        self.assertEqual([pb.headroom_cap(n) for n in (418, 400, 50, 1, 0)], [510, 480, 60, 10, 0])

    def test_line_count(self):
        self.assertEqual(pb.line_count(""), 0)
        self.assertEqual(pb.line_count("a\nb\n"), 2)
        self.assertEqual(pb.line_count("a\nb"), 2)

    def test_json_pointer_escapes(self):
        self.assertEqual(pb.json_pointer(("a/b", 0, "c~d")), "/a~1b/0/c~0d")

    def test_prose_strings_takes_strings_and_string_lists(self):
        data = {"note": "x", "items": [{"why": "y", "notes": ["p", "q"], "id": "skip"}]}
        self.assertEqual(list(pb.prose_strings(data, ["note", "why", "notes"])),
                         [("/note", "x"), ("/items/0/why", "y"), ("/items/0/notes/0", "p"), ("/items/0/notes/1", "q")])

    def test_test_titles_indented_and_skip_forms(self):
        src = "    test('deep title', () => {})\ntest.skip(\"skipped\", x)\nit(`tmpl`)\nfoo.test('method call')\n"
        self.assertEqual([t for _, t in pb.test_titles(src, "a.test.mjs")], ["deep title", "skipped", "tmpl"])
        self.assertEqual([t for _, t in pb.test_titles("it('esc\\'d quote', x)", "a.ts")], ["esc\\'d quote"])
        self.assertEqual(pb.test_titles('it("' + "\\a" * 40 + "x", "a.ts"), [], "no backtracking blowup")
        self.assertEqual([t for _, t in pb.test_titles("class T:\n    def test_x(self): pass\n", "t.py")], ["test_x"])

    def test_header_comment_forms(self):
        self.assertEqual(len(pb.header_comment("#!/bin/sh\n# a\n# b\ncode\n# c\n", "x.sh")), 2)
        self.assertEqual(len(pb.header_comment("/* a\n b */\n// not header\n", "x.ts")), 2)
        self.assertEqual(len(pb.header_comment("// a\n// b\n\n// c\n", "x.ts")), 2)
        self.assertEqual(pb.header_comment("x", "x.md"), [])

    def test_issue_pattern_skips_markdown_anchors(self):
        rx = pb.re.compile(pb.NARRATION["issue"], pb.re.I)
        self.assertIsNone(rx.search("see [Q-5](docs/requirements.md#9-open-questions)"))
        self.assertEqual(rx.search("fixed in colregs-engine#12").group(0), "colregs-engine#12")
        self.assertEqual(rx.search("fixed in mark-brannan/colregs#12").group(0), "mark-brannan/colregs#12")


class RepoCase(unittest.TestCase):
    """A throwaway git repo with a config; cli() invokes the engine CLI in it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True, check=True)

    def write(self, path, text):
        p = self.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def config(self, cfg, path=".prose-budgets.json"):
        self.write(path, json.dumps(cfg))

    def commit(self, *paths, msg="c"):
        self.git("add", "--", *paths)
        self.git("commit", "-qm", msg)

    def cli(self, *args, cwd=None):
        r = subprocess.run([sys.executable, str(ENGINE), *args], cwd=cwd or self.root, capture_output=True, text=True)
        return r.returncode, r.stdout, r.stderr

    def findings(self, *args):
        code, out, err = self.cli("--json", *args)
        self.assertIn(code, (0, 1), err)
        return json.loads(out)

    def rules(self, *args):
        return sorted(f["rule"] for f in self.findings(*args))


class ShapeTest(RepoCase):
    """bullet_length and item_width: advisory, added lines only."""

    LONG = "x" * 111

    def setUp(self):
        super().setUp()
        self.config({})
        self.write("README.md", f"# T\n\n- short one\n- {self.LONG}\n\n| a | b |\n|---|---|\n| one | two |\n")
        self.commit("README.md", ".prose-budgets.json")
        self.git("checkout", "-qb", "work")

    def advice(self, *args, actions=False):
        env = {**os.environ, "GITHUB_ACTIONS": "true" if actions else ""}
        r = subprocess.run([sys.executable, str(ENGINE), *(args or ("--base", "main"))], cwd=self.root, env=env,
                           capture_output=True, text=True)
        return r.returncode, [l for l in r.stdout.splitlines() if ": advisory: " in l]

    def append(self, text, after="- short one\n"):
        p = self.root / "README.md"
        p.write_text(p.read_text().replace(after, after + text))

    def test_a_longer_bullet_is_advised_and_never_fails(self):
        self.append("- a rather longer bullet\n")
        self.commit("README.md")
        self.assertEqual(self.advice(), (0, ["README.md:4: bullet_length: advisory: 22 characters, "
                                             "longer than the shortest neighbour (9)"]))

    def test_untouched_lines_and_a_shorter_bullet_are_silent(self):
        self.append("- tiny\n")
        self.commit("README.md")
        self.assertEqual(self.advice(), (0, []))

    def test_width_counts_wrapped_lines_and_strips_links(self):
        url = "https://example.com/" + "p" * 200
        self.append(f"- [ok]({url})\n")
        self.commit("README.md")
        self.assertEqual(self.advice(), (0, []))
        self.write("docs/new.md", "- " + "y" * 60 + "\n  " + "z" * 60 + "\n")
        self.commit("docs/new.md")
        self.assertEqual(self.advice()[1], ["docs/new.md:1: item_width: advisory: 121 characters in one item "
                                            "or cell (max 110)"])

    def test_a_longer_table_row_and_a_wide_cell(self):
        self.append(f"| {self.LONG} | two |\n", after="| one | two |\n")
        self.commit("README.md")
        self.assertEqual([l.split(": ")[1] for l in self.advice()[1]], ["bullet_length", "item_width"])

    def test_annotation_form_in_actions(self):
        self.append("- a rather longer bullet\n")
        self.commit("README.md")
        r = subprocess.run([sys.executable, str(ENGINE), "--base", "main"], cwd=self.root, capture_output=True,
                           text=True, env={**os.environ, "GITHUB_ACTIONS": "true"})
        self.assertIn("::warning file=README.md,line=4::bullet_length: advisory: ", r.stdout)

    def test_one_file_reads_the_uncommitted_lines_and_a_new_file(self):
        self.append("- a rather longer bullet\n")
        self.assertEqual(len(self.advice("--tree", "--file", "README.md")[1]), 1)
        self.write("docs/new.md", f"- {self.LONG}\n")
        self.assertEqual(len(self.advice("--tree", "--file", "docs/new.md")[1]), 1)
        self.assertEqual(self.advice("--tree"), (0, []))

    def test_the_flag_makes_them_red(self):
        self.append("- a rather longer bullet\n")
        self.commit("README.md")
        checker = pb.Checker(pb.parse_config({}), pb.Repo(str(self.root)), None, "base", "main")
        was, pb.SHAPE_IS_RED = pb.SHAPE_IS_RED, True
        self.addCleanup(setattr, pb, "SHAPE_IS_RED", was)
        self.assertIn("bullet_length", [f["rule"] for f in checker.run()])

    def test_lists_split_on_fences_headings_and_kind(self):
        text = "- a\n  - nested\n- b\n\n- c\n\n```\n- code\n```\n## H\n- d\n1. e\n"
        self.assertEqual([[i["line"] for i in lst] for lst in pb.markdown_lists(text)],
                         [[1, 3, 5], [2], [11], [12]])


class CliTest(RepoCase):
    def test_no_config_is_a_noop(self):
        code, out, _ = self.cli("--tree")
        self.assertEqual((code, out.strip()), (0, "no prose-budget config"))

    def test_require_config_fails_without_one(self):
        self.assertEqual(self.cli("--tree", "--require-config")[0], 1)

    def test_bad_config_exits_2(self):
        self.write(".prose-budgets.json", "{not json")
        self.assertEqual(self.cli("--tree")[0], 2)
        self.config({"voice": {"scope": "sometimes"}})
        self.assertEqual(self.cli("--tree")[0], 2)
        self.config({"nonsense": 1})
        self.assertEqual(self.cli("--tree")[0], 2)
        self.config({"narration": {"patterns": {"bad": "(unclosed"}}})
        self.assertEqual(self.cli("--tree")[0], 2)
        self.config({"unique_ids": [{"file": "README.md", "pattern": "(unclosed"}]})
        self.assertEqual(self.cli("--tree")[0], 2)

    def test_findings_end_with_the_cut_line_and_name_the_config(self):
        self.config({"lines": {"README.md": 1}}, path="docs/budgets.json")
        self.write("README.md", "a\nb\nc\n")
        code, out, _ = self.cli("--tree")
        self.assertEqual(code, 1)
        self.assertTrue(out.splitlines()[0].startswith("README.md:3: lines: 3 lines, budget 1"))
        self.assertEqual(out.splitlines()[-1], pb.CUT.format("docs/budgets.json"))

    def test_warn_only_exits_zero(self):
        self.config({"lines": {"README.md": 1}})
        self.write("README.md", "a\nb\n")
        self.assertEqual(self.cli("--tree", "--warn-only")[0], 0)

    def test_json_shape(self):
        self.config({"lines": {"README.md": 1}})
        self.write("README.md", "a\nb\n")
        f = self.findings("--tree")
        self.assertEqual(set(f[0]), {"rule", "file", "line", "pointer", "hash", "message"})

    def test_config_discovered_walking_up_and_docs_first(self):
        self.config({"lines": {"README.md": 1}}, path="docs/budgets.json")
        self.config({}, path=".prose-budgets.json")
        self.write("README.md", "a\nb\n")
        (self.root / "sub" / "dir").mkdir(parents=True)
        self.assertEqual(self.cli("--tree", cwd=self.root / "sub" / "dir")[0], 1)

    def test_tree_is_the_default_and_covers_untracked_files(self):
        self.config({"lines": {"README.md": 1}})
        self.write("README.md", "a\nb\n")
        self.assertEqual(self.cli()[0], 1)

    def test_file_restricts_scope_and_skips_unused_grandfather_checks(self):
        self.config({"lines": {"README.md": 1, "OTHER.md": 1},
                     "json_prose": {"targets": ["d.json"], "grandfathered": ["d.json#/note"]}})
        self.write("README.md", "a\nb\n")
        self.write("OTHER.md", "a\nb\n")
        self.write("d.json", '{"note": "short"}')
        f = self.findings("--tree", "--file", "README.md")
        self.assertEqual([x["file"] for x in f], ["README.md"])
        f = self.findings("--tree", "--file", str(self.root / "sub" / "outside.md"))
        self.assertEqual(f, [])


class LinesTest(RepoCase):
    def test_over_and_under(self):
        self.config({"lines": {"README.md": 2, "docs/a.md": 2}})
        self.write("README.md", "a\nb\nc\n")
        self.write("docs/a.md", "a\nb\n")
        self.assertEqual([f["file"] for f in self.findings("--tree")], ["README.md"])

    def test_missing_file_skipped_unless_required(self):
        self.config({"lines": {"gone.md": 2}})
        self.assertEqual(self.findings("--tree"), [])
        self.config({"lines": {"gone.md": 2, "required": True}})
        self.assertEqual(self.rules("--tree"), ["lines"])
        self.config({"lines": {"gone.md": 2, "required": True, "pending": ["gone.md"]}})
        self.assertEqual(self.findings("--tree"), [])

    def test_must_budget_fires_at_200_lines_and_names_the_cap(self):
        self.config({"lines": {"README.md": 5, "must_budget": ["docs/**/*.md"]}})
        self.write("README.md", "a\n")
        self.write("docs/x.md", "a\n" * 200)
        self.write("docs/small.md", "a\n" * 199)
        f = self.findings("--tree")
        self.assertEqual([x["file"] for x in f], ["docs/x.md"])
        self.assertIn("at least 240", f[0]["message"])
        self.config({"lines": {"README.md": 5, "docs/x.md": 240, "must_budget": ["docs/**/*.md"]}})
        self.assertEqual(self.findings("--tree"), [])

    def test_over_cap_names_the_cap_to_write(self):
        self.config({"lines": {"README.md": 400}})
        self.write("README.md", "a\n" * 418)
        self.assertIn("at least 510", self.findings("--tree")[0]["message"])

    def test_count_against_the_cap_is_reported(self):
        self.config({"lines": {"README.md": 400}})
        self.write("README.md", "a\n" * 398)
        self.assertIn("lines: README.md 398/400", self.cli("--tree", "--file", "README.md")[2])
        self.assertNotIn("398/400", self.cli("--tree")[2], "a full run prints no per-file count")


class LinesBaseTest(RepoCase):
    """Under --base a cap fails only the change that grew the file past it."""

    def start(self, n, cap=400):
        self.config({"lines": {"README.md": cap}, "delta": False})
        self.write("README.md", "a\n" * n)
        self.commit("README.md", ".prose-budgets.json")
        self.git("checkout", "-qb", "feature")

    def grow(self, n):
        self.write("README.md", "a\n" * n)
        self.commit("README.md")

    def test_growing_past_the_cap_fails_with_the_count(self):
        self.start(398)
        self.grow(402)
        f = self.findings("--base", "main")
        self.assertEqual([x["rule"] for x in f], ["lines"])
        self.assertIn("+4 in this change", f[0]["message"])

    def test_growing_a_file_already_over_fails(self):
        self.start(418)
        self.grow(420)
        self.assertEqual(self.rules("--base", "main"), ["lines"])

    def test_over_and_not_grown_is_a_notice(self):
        self.start(418)
        self.grow(416)
        code, out, err = self.cli("--base", "main")
        self.assertEqual(code, 0, out)
        self.assertIn("over, but not grown here (-2)", err)

    def test_untouched_file_over_its_cap_does_not_fail_the_pr(self):
        self.start(418)
        self.write("docs/a.md", "x\n")
        self.commit("docs/a.md")
        self.assertEqual(self.findings("--base", "main"), [])

    def test_tree_still_fails_a_file_over_its_cap(self):
        self.start(418)
        self.assertEqual(self.rules("--tree"), ["lines"])


class SectionsTest(RepoCase):
    def test_section_over_budget_fails(self):
        self.config({"delta": False})
        self.write("RUNBOOK.md", "## Big\n\n" + ("word " * 145) + "\n")
        self.git("add", "RUNBOOK.md")
        f = self.findings("--staged")
        self.assertEqual([(x["rule"], x["line"]) for x in f], [("sections", 1)])
        self.assertIn("Big", f[0]["message"])

    def test_section_within_budget_passes(self):
        self.config({})
        self.write("RUNBOOK.md", "## Small\n\nshort enough\n")
        self.git("add", "RUNBOOK.md")
        self.assertEqual(self.findings("--staged"), [])

    def test_a_per_file_cap_overrides_the_shared_one_for_that_file_only(self):
        self.config({"delta": False, "sections": {"targets": ["docs/*.md"], "max_words": 5,
                                                   "files": {"docs/long.md": 20}}})
        self.write("docs/long.md", "## A\n\n" + ("word " * 10) + "\n")
        self.write("docs/short.md", "## A\n\n" + ("word " * 10) + "\n")
        f = self.findings("--tree")
        self.assertEqual([(x["rule"], x["file"]) for x in f], [("sections", "docs/short.md")])
        self.assertIn("(max 5)", f[0]["message"])

    def test_a_per_file_cap_matches_a_glob_in_config_order(self):
        self.config({"delta": False, "sections": {"targets": ["docs/**/*.md"], "max_words": 5,
                                                   "files": {"docs/design/*.md": 20}}})
        self.write("docs/design/x.md", "## A\n\n" + ("word " * 10) + "\n")
        self.assertEqual(self.findings("--tree"), [])

    def test_a_per_file_cap_must_be_an_integer(self):
        self.config({"sections": {"files": {"docs/x.md": "lots"}}})
        code, out, err = self.cli("--tree")
        self.assertEqual(code, 2, err)
        self.assertIn("sections.files.docs/x.md", err)

    def test_prose_in_a_fence_costume_still_counts(self):
        self.config({"sections": {"max_words": 5}})
        self.write("RUNBOOK.md", "## A\n\n```sh\n# one two three four five six\nls\n```\n")
        self.assertEqual(self.rules("--tree"), ["sections"])

    def test_exempt_and_custom_targets(self):
        self.config({"sections": {"targets": ["docs/*.md"], "max_words": 2, "exempt": ["Index"]}})
        self.write("docs/a.md", "## Index\n\none two three four\n\n## Body\n\none two\n")
        self.write("RUNBOOK.md", "## Big\n\none two three four\n")
        self.assertEqual(self.findings("--tree"), [])


class DeltaTest(RepoCase):
    def test_new_file_counts_fully_as_added(self):
        self.config({"delta": {"targets": ["RUNBOOK.md", "runbooks/*.md"]}})
        self.write("RUNBOOK.md", "seed\n")
        self.commit("RUNBOOK.md", ".prose-budgets.json")
        self.write("runbooks/new.md", "## S\n\n" + ("word " * 60) + "\n")
        self.git("add", "runbooks/new.md")
        f = self.findings("--staged")
        self.assertEqual([x["rule"] for x in f], ["delta"])
        self.assertIn("adds 60 net prose words", f[0]["message"])

    def test_removal_credits_against_addition(self):
        self.config({})
        self.write("RUNBOOK.md", "## A\n\n" + ("word " * 100) + "\n")
        self.commit("RUNBOOK.md", ".prose-budgets.json")
        self.write("RUNBOOK.md", "## A\n\n" + ("term " * 100) + "\n")
        self.git("add", "RUNBOOK.md")
        self.assertEqual(self.findings("--staged"), [])

    def test_deleted_runbook_credits_its_words(self):
        self.config({})
        self.write("RUNBOOK.md", "## A\n")
        self.write("runbooks/old.md", "## S\n\n" + ("word " * 100) + "\n")
        self.commit("RUNBOOK.md", "runbooks/old.md", ".prose-budgets.json")
        self.git("rm", "-q", "runbooks/old.md")
        self.write("RUNBOOK.md", "## A\n\n" + ("word " * 120) + "\n")
        self.git("add", "RUNBOOK.md")
        self.assertEqual(self.findings("--staged"), [])

    def test_pure_rename_is_net_zero(self):
        self.config({})
        self.write("RUNBOOK.md", "seed\n")
        self.write("runbooks/a.md", "## S\n\n" + ("word " * 100) + "\n")
        self.commit("RUNBOOK.md", "runbooks/a.md", ".prose-budgets.json")
        self.git("mv", "runbooks/a.md", "runbooks/b.md")
        self.assertEqual(self.findings("--staged"), [])

    def test_delta_covers_files_with_a_line_budget_and_runs_under_base(self):
        self.config({"lines": {"README.md": 500}})
        self.write("README.md", "seed\n")
        self.commit("README.md", ".prose-budgets.json")
        self.git("checkout", "-qb", "feature")
        self.write("README.md", "## A\n\n" + ("word " * 100) + "\n")
        self.commit("README.md")
        self.assertEqual(self.rules("--base", "main"), ["delta"])
        self.assertEqual(self.findings("--tree"), [], "delta never runs on the tree")

    def test_delta_under_named_targets_covers_a_budgeted_file(self):
        self.config({"lines": {"docs/big.md": 500},
                     "delta": {"targets": ["docs/**/*.md", "!docs/drafts/**"]}})
        self.write("docs/big.md", "seed\n")
        self.commit("docs/big.md", ".prose-budgets.json")
        self.git("checkout", "-qb", "feature")
        self.write("docs/big.md", "## A\n\n" + ("word " * 100) + "\n")
        self.commit("docs/big.md")
        self.assertEqual(self.rules("--base", "main"), ["delta"])

    def test_excluded_directory_is_out_of_the_delta(self):
        self.config({"delta": {"targets": ["docs/**/*.md", "!docs/drafts/**"]}})
        self.write("docs/a.md", "seed\n")
        self.commit("docs/a.md", ".prose-budgets.json")
        self.git("checkout", "-qb", "feature")
        self.write("docs/drafts/new.md", "## S\n\n" + ("word " * 200) + "\n")
        self.commit("docs/drafts/new.md")
        self.assertEqual(self.findings("--base", "main"), [])


class LandAloneTest(RepoCase):
    def stage(self, *paths):
        for p in paths:
            self.write(p, "x\n")
        self.git("add", "--", *paths)

    def test_code_alongside_runbook_fails(self):
        self.config({})
        self.stage("RUNBOOK.md", "scripts/foo.py")
        f = [x for x in self.findings("--staged") if x["rule"] == "land_alone"]
        self.assertEqual(len(f), 1)
        self.assertIn("scripts/foo.py", f[0]["message"])

    def test_allow_relax_waives_land_alone(self):
        self.config({})
        self.stage("RUNBOOK.md", "scripts/foo.py")
        code, out, err = self.cli("--staged", "--allow-relax")
        self.assertEqual(code, 0, out + err)
        self.assertIn("land_alone: waived by --allow-relax -- also changed: scripts/foo.py", err)

    def test_allowlisted_neighbours_pass(self):
        self.config({"land_alone": {"with": ["README.md", "CLAUDE.md", "reference/**"]}})
        self.stage("RUNBOOK.md", "README.md", "CLAUDE.md", "reference/x.md", "runbooks/y.md")
        self.assertNotIn("land_alone", self.rules("--staged"))

    def test_no_runbook_staged_is_not_our_business(self):
        self.config({})
        self.stage("scripts/foo.py", "ansible/x.yml")
        self.assertEqual(self.findings("--staged"), [])

    def test_merge_commit_is_not_charged_for_the_other_side(self):
        # The other parent brings a runbook edit next to a script, 50 net prose
        # words and a voice phrase: land_alone, delta and voice all fire on a
        # plain staged diff, so any one still firing here is the regression.
        self.config({})
        self.write("RUNBOOK.md", "## A\n\nseed\n")
        self.commit("RUNBOOK.md", ".prose-budgets.json")
        self.git("checkout", "-qb", "feature")
        self.write("scripts/foo.py", "x\n")
        self.commit("scripts/foo.py")
        self.git("checkout", "-q", "main")
        self.write("RUNBOOK.md", "## A\n\nseed\nIt's worth noting that " + "word " * 50 + "\n")
        self.write("scripts/bar.py", "y\n")
        self.commit("RUNBOOK.md", "scripts/bar.py")
        self.git("checkout", "-q", "feature")
        self.git("merge", "-q", "--no-ff", "--no-commit", "main")
        self.assertTrue((self.root / ".git" / "MERGE_HEAD").exists())
        code, out, err = self.cli("--staged")
        self.assertEqual(code, 0, out + err)
        self.assertIn("mid-merge", err)
        self.assertIn("0 file(s) checked", out)
        # Without MERGE_HEAD the same index is charged in full.
        self.git("merge", "--abort")
        self.git("checkout", "-q", "main", "--", "RUNBOOK.md", "scripts/bar.py")
        self.assertEqual(self.rules("--staged"), ["delta", "land_alone", "voice"])

class ConfigRelaxTest(RepoCase):
    """The guard's own config is a file like any other; weakening it lands alone."""

    def start(self, cfg):
        self.config(cfg)
        self.write("README.md", "a\n")
        self.commit(".prose-budgets.json", "README.md")

    def stage_config(self, cfg, *also):
        self.config(cfg)
        paths = [".prose-budgets.json"]
        for p in also:
            self.write(p, "x\n")
            paths.append(p)
        self.git("add", "--", *paths)

    def config_findings(self, *args):
        return [f for f in self.findings(*args) if f["rule"] == "config"]

    def test_raising_a_budget_beside_other_edits_fails(self):
        self.start({"lines": {"README.md": 10}})
        self.stage_config({"lines": {"README.md": 40}}, "docs/x.md")
        f = self.config_findings("--staged")
        self.assertEqual(len(f), 1)
        self.assertIn("lines.README.md: 10 -> 40", f[0]["message"])
        self.assertIn("docs/x.md", f[0]["message"])

    def test_the_same_raise_landing_alone_passes(self):
        self.start({"lines": {"README.md": 10}})
        self.stage_config({"lines": {"README.md": 40}})
        self.assertEqual(self.config_findings("--staged"), [])

    def test_a_new_allow_entry_beside_other_edits_fails(self):
        self.start({"voice": {"allow": ["Foster/Gleirscher"]}})
        self.stage_config({"voice": {"allow": ["Foster/Gleirscher", "robust policy"]}}, "docs/x.md")
        f = self.config_findings("--staged")
        self.assertEqual(len(f), 1)
        self.assertIn("voice.allow: +1 (robust policy)", f[0]["message"])

    def test_allow_relax_lets_a_raise_ride_beside_other_edits(self):
        self.start({"lines": {"README.md": 10}})
        self.stage_config({"lines": {"README.md": 40}}, "docs/x.md")
        self.assertEqual(self.config_findings("--staged", "--allow-relax"), [])
        code, _, err = self.cli("--staged", "--allow-relax")
        self.assertIn("waived by --allow-relax -- lines.README.md: 10 -> 40", err)

    def test_allow_relax_keeps_the_headroom_rule(self):
        self.start({"lines": {"README.md": 10}})
        self.write("README.md", "a\n" * 30)
        self.stage_config({"lines": {"README.md": 31}})
        self.git("add", "README.md")
        f = self.config_findings("--staged", "--allow-relax")
        self.assertEqual(len(f), 1, f)

    def test_tightening_beside_other_edits_passes(self):
        self.start({"lines": {"README.md": 40}, "voice": {"allow": ["a", "b"]}})
        self.stage_config({"lines": {"README.md": 10}, "voice": {"allow": ["a"]}}, "docs/x.md")
        self.assertEqual(self.config_findings("--staged"), [])

    def test_a_budget_for_a_new_file_is_not_a_relaxation(self):
        self.start({"lines": {"README.md": 10}})
        self.stage_config({"lines": {"README.md": 10, "docs/x.md": 300}}, "docs/x.md")
        self.assertEqual(self.config_findings("--staged"), [])

    def test_turning_a_rule_off_beside_other_edits_fails(self):
        self.start({"lines": {"README.md": 10}})
        self.stage_config({"lines": {"README.md": 10}, "voice": False}, "docs/x.md")
        f = self.config_findings("--staged")
        self.assertIn("voice: rule turned off", f[0]["message"])

    def test_narrowing_coverage_beside_other_edits_fails(self):
        self.start({"lines": {"README.md": 10, "must_budget": ["README.md", "docs/**/*.md"]}})
        self.stage_config({"lines": {"README.md": 10, "must_budget": ["README.md"]}}, "docs/x.md")
        f = self.config_findings("--staged")
        self.assertIn("lines.must_budget: -1 (docs/**/*.md)", f[0]["message"])

    def test_base_mode_sees_a_relaxation_from_the_merge_base(self):
        self.start({"lines": {"README.md": 10}})
        self.git("checkout", "-qb", "work")
        self.config({"lines": {"README.md": 40}})
        self.write("docs/x.md", "x\n")
        self.commit(".prose-budgets.json", "docs/x.md")
        f = self.config_findings("--base", "main")
        self.assertEqual(len(f), 1)
        self.assertIn("lines.README.md: 10 -> 40", f[0]["message"])

    def test_an_untouched_config_is_never_a_finding(self):
        self.start({"lines": {"README.md": 10}})
        self.stage_config({"lines": {"README.md": 10}}, "docs/x.md")
        self.assertEqual(self.config_findings("--staged"), [])

    def test_enforce_already_false_at_the_base_disables_the_rule(self):
        self.start({"lines": {"README.md": 10}, "config": {"enforce": False}})
        self.stage_config({"lines": {"README.md": 40}, "config": {"enforce": False}}, "docs/x.md")
        self.assertEqual(self.config_findings("--staged"), [])

    def test_switching_enforce_off_in_the_same_diff_cannot_self_grant(self):
        self.start({"lines": {"README.md": 10}})
        self.stage_config({"lines": {"README.md": 999}, "config": {"enforce": False}}, "docs/x.md")
        f = self.config_findings("--staged")
        self.assertEqual(len(f), 1)
        self.assertIn("config.enforce: true -> false", f[0]["message"])
        self.assertIn("lines.README.md: 10 -> 999", f[0]["message"])

    def test_setting_the_whole_rule_to_false_cannot_self_grant(self):
        self.start({"lines": {"README.md": 10}})
        self.stage_config({"lines": {"README.md": 999}, "config": False}, "docs/x.md")
        f = self.config_findings("--staged")
        self.assertIn("config: rule turned off", f[0]["message"])
        self.assertIn("lines.README.md: 10 -> 999", f[0]["message"])

    def test_an_override_more_permissive_than_the_built_in_default_is_a_relaxation(self):
        self.start({"lines": {"README.md": 10}})
        self.stage_config({"lines": {"README.md": 10}, "sections": {"max_words": 5000}}, "docs/x.md")
        f = self.config_findings("--staged")
        self.assertIn("sections.max_words: 140 -> 5000", f[0]["message"])

    def test_a_new_per_file_section_cap_above_the_shared_cap_is_a_relaxation(self):
        self.start({"lines": {"README.md": 10}, "sections": {"max_words": 300}})
        self.stage_config({"lines": {"README.md": 10},
                           "sections": {"max_words": 300, "files": {"docs/design/x.md": 625}}}, "docs/x.md")
        f = self.config_findings("--staged")
        self.assertIn("sections.files.docs/design/x.md: 625 (new, above max_words 300)", f[0]["message"])

    def test_a_raised_per_file_section_cap_is_a_relaxation(self):
        self.start({"lines": {"README.md": 10}, "sections": {"files": {"docs/x.md": 200}}})
        self.stage_config({"lines": {"README.md": 10}, "sections": {"files": {"docs/x.md": 400}}}, "docs/x.md")
        self.assertIn("sections.files.docs/x.md: 200 -> 400", self.config_findings("--staged")[0]["message"])

    def test_an_earlier_key_that_raises_a_files_effective_cap_is_a_relaxation(self):
        self.start({"lines": {"README.md": 10}, "sections": {"max_words": 300, "files": {"docs/*.md": 100}}})
        self.stage_config({"lines": {"README.md": 10},
                           "sections": {"max_words": 300, "files": {"docs/x.md": 250, "docs/*.md": 100}}}, "docs/x.md")
        self.assertIn("docs/x.md cap 100 -> 250", self.config_findings("--staged")[0]["message"])

    def test_a_boolean_per_file_section_cap_is_rejected(self):
        with self.assertRaises(pb.ConfigError):
            pb.parse_config({"sections": {"files": {"docs/x.md": True}}})

    def test_a_per_file_section_cap_below_the_shared_cap_is_not_a_relaxation(self):
        self.start({"lines": {"README.md": 10}, "sections": {"max_words": 300}})
        self.stage_config({"lines": {"README.md": 10},
                           "sections": {"max_words": 300, "files": {"docs/x.md": 100}}}, "docs/x.md")
        self.assertEqual(self.config_findings("--staged"), [])

    def test_a_raised_cap_without_headroom_fails_even_alone(self):
        self.start({"lines": {"README.md": 10}})
        self.write("README.md", "a\n" * 418)
        self.commit("README.md")
        self.stage_config({"lines": {"README.md": 420}})
        f = self.config_findings("--staged")
        self.assertEqual(len(f), 1)
        self.assertIn("write at least 510", f[0]["message"])
        self.stage_config({"lines": {"README.md": 510}})
        self.assertEqual(self.config_findings("--staged"), [])

    def test_a_new_cap_without_headroom_fails(self):
        self.start({"lines": {"README.md": 10}})
        self.stage_config({"lines": {"README.md": 10, "docs/x.md": 1}}, "docs/x.md")
        self.assertIn("write at least 10", self.config_findings("--staged")[0]["message"])

    def test_a_lowered_cap_needs_no_headroom(self):
        self.start({"lines": {"README.md": 10}})
        self.stage_config({"lines": {"README.md": 1}})
        self.assertEqual(self.config_findings("--staged"), [])

    def test_headroom_is_checked_under_base_against_head(self):
        self.start({"lines": {"README.md": 10}})
        self.git("checkout", "-qb", "work")
        self.write("README.md", "a\n" * 418)
        self.config({"lines": {"README.md": 420}})
        self.commit("README.md", ".prose-budgets.json")
        self.assertIn("write at least 510", self.config_findings("--base", "main")[0]["message"])

    def test_narrowing_default_coverage_with_an_explicit_list_is_a_relaxation(self):
        self.start({"lines": {"README.md": 10}})
        self.stage_config({"lines": {"README.md": 10}, "voice": {"targets": ["README.md"]}}, "docs/x.md")
        f = self.config_findings("--staged")
        self.assertIn("voice.targets: -", f[0]["message"])


class RelaxationsTest(unittest.TestCase):
    def test_a_cap_introduced_above_the_built_in_default(self):
        """An on-by-default rule is already binding, so an explicit override loosens it."""
        self.assertEqual(pb.relaxations({}, {"sections": {"max_words": 5000}}),
                         ["sections.max_words: 140 -> 5000"])

    def test_switching_an_off_by_default_rule_on_is_a_tightening(self):
        self.assertEqual(pb.relaxations({}, {"json_prose": {"targets": ["x.json"], "max_chars": 9000}}), [])

    def test_a_raised_cap_and_a_grown_exemption(self):
        old = {"json_prose": {"max_chars": 300}, "narration": {"disable": []}}
        new = {"json_prose": {"max_chars": 900}, "narration": {"disable": ["issue"]}}
        self.assertEqual(pb.relaxations(old, new),
                         ["json_prose.max_chars: 300 -> 900", "narration.disable: +1 (issue)"])

    def test_voice_scope_narrowed_to_the_diff(self):
        self.assertEqual(pb.relaxations({"voice": {"scope": "tree"}}, {"voice": {"scope": "diff"}}),
                         ["voice.scope: tree -> diff"])

    def test_a_raised_grandfathered_value(self):
        old = {"headers": {"targets": ["src/**"], "grandfathered": {"a.ts": 30}}}
        new = {"headers": {"targets": ["src/**"], "grandfathered": {"a.ts": 48}}}
        self.assertEqual(pb.relaxations(old, new), ["headers.grandfathered.a.ts: 30 -> 48"])

    def test_identical_configs_are_silent(self):
        cfg = {"lines": {"README.md": 10}, "voice": {"allow": ["x"]}}
        self.assertEqual(pb.relaxations(cfg, json.loads(json.dumps(cfg))), [])


class JsonProseTest(RepoCase):
    def test_over_cap_and_grandfather_consumed(self):
        long = "x" * 20
        self.config({"json_prose": {"targets": ["data/*.json"], "max_chars": 10,
                                    "grandfathered": ["data/a.json#/items/0/note"]}})
        self.write("data/a.json", json.dumps({"items": [{"note": long}, {"why": long, "id": long}]}))
        f = self.findings("--tree")
        self.assertEqual([(x["file"], x["pointer"]) for x in f], [("data/a.json", "/items/1/why")])
        _, _, err = self.cli("--tree")
        self.assertIn("1 grandfathered field(s) still over 10 chars", err)

    def test_unused_grandfather_is_a_finding_only_on_a_full_scan(self):
        self.config({"json_prose": {"targets": ["data/*.json"], "max_chars": 10, "grandfathered": ["data/a.json#/note"]}})
        self.write("data/a.json", '{"note": "short"}')
        self.assertEqual(self.rules("--tree"), ["json_prose"])
        self.git("add", "data/a.json")
        self.assertEqual(self.findings("--staged"), [])

    def test_config_comment_is_subject_to_the_cap(self):
        self.config({"$comment": "y" * 30, "json_prose": {"max_chars": 10}})
        f = self.findings("--tree")
        self.assertEqual([(x["file"], x["pointer"]) for x in f], [(".prose-budgets.json", "/$comment")])

    def test_invalid_json_is_a_finding(self):
        self.config({"json_prose": {"targets": ["data/*.json"]}})
        self.write("data/a.json", "{oops")
        self.assertEqual(self.rules("--tree"), ["json_prose"])


class NarrationTest(RepoCase):
    def hits(self, text, cfg=None, name="README.md"):
        self.config({"narration": cfg or {}})
        self.write(name, text)
        return [f["message"].split('"')[1] for f in self.findings("--tree") if f["rule"] == "narration"]

    def test_builtins(self):
        self.assertEqual(self.hits("done in PR #12\n"), ["PR #12"])
        self.assertEqual(self.hits("see colregs#4\n"), ["colregs#4"])
        self.assertEqual(self.hits("during P2.1\n"), ["P2.1"])
        self.assertEqual(self.hits("earlier in this session\n"), ["this session"])
        self.assertEqual(self.hits("seeded 2026-01-01\n"), ["seeded 2026-"])
        self.assertEqual(self.hits("split out of the big one\n"), ["split out of"])
        self.assertEqual(self.hits("clean prose\n"), [])

    def test_refs_on_a_decisions_line_are_provenance(self):
        d = "docs/decisions.md"
        self.assertEqual(self.hits("- 2026-12-10 keep it, see PR #12 and colregs#4\n", name=d), [])
        self.assertEqual(self.hits("* 2026-12-10 keep it, mark-brannan/claude#12\n", name=d), [])
        self.assertEqual(self.hits("- 2026-12-10 keep it, see PR #12 and colregs#4\n"), ["PR #12", "colregs#4"])
        self.assertEqual(self.hits("keep it, see PR #12 and colregs#4\n"), ["PR #12", "colregs#4"])
        self.assertEqual(self.hits("- keep it, see PR #12\n"), ["PR #12"])
        self.assertEqual(self.hits("2026-12-10 keep it, see PR #12\n"), ["PR #12"])

    def test_other_narration_on_a_decisions_line_still_counts(self):
        self.assertEqual(self.hits("- 2026-12-10 agreed in this session, PR #12\n", name="docs/decisions.md"),
                         ["this session"])

    def test_disable_scope_and_extra_patterns(self):
        self.assertEqual(self.hits("PR #12\n", {"disable": ["pr"]}), [])
        self.assertEqual(self.hits("PR #12\n", {"scope": {"pr": ["docs/**"]}}), [])
        self.assertEqual(self.hits("PR #12\n", {"scope": {"pr": ["docs/**"]}, "targets": ["docs/*.md"]}, "docs/a.md"),
                         ["PR #12"])
        os.remove(self.root / "docs" / "a.md")
        self.assertEqual(self.hits("TODO later\n", {"patterns": {"todo": r"\bTODO\b"}}), ["TODO"])

    def test_grandfather_by_hash_and_by_match_and_unused(self):
        line = "done in PR #12 and PR #13"
        h = pb.hash12(line)
        self.assertEqual(self.hits(line + "\n", {"grandfathered": [{"file": "README.md", "hash": h}]}), ["PR #13"])
        self.assertEqual(self.hits(line + "\n", {"grandfathered": [{"file": "README.md", "match": "PR #12"},
                                                                    {"file": "README.md", "match": "PR #13"}]}), [])
        f = self.findings("--tree")
        self.config({"narration": {"grandfathered": [{"file": "README.md", "match": "PR #99"}]}})
        self.write("README.md", "clean\n")
        self.assertEqual(self.rules("--tree"), ["narration"])

    def test_grandfather_hash_is_printed_for_the_fix(self):
        self.config({})
        self.write("README.md", "  done in PR #12  \n")
        f = self.findings("--tree")
        self.assertEqual(f[0]["hash"], pb.hash12("done in PR #12"))
        self.assertIn(f[0]["hash"], f[0]["message"])

    def test_code_files_scan_titles_and_header_only(self):
        src = "// header mentions PR #1\nconst x = 'PR #2 in code is fine'\n    test('indented PR #3', () => {})\n"
        self.assertEqual(self.hits(src, {"targets": ["test/*.mjs"]}, "test/a.test.mjs"), ["PR #1", "PR #3"])

    def test_config_file_itself_is_not_scanned(self):
        self.config({"narration": {"targets": ["*.json"], "grandfathered": [{"file": "x.json", "match": "PR #1"}]}})
        self.write("x.json", '{"a": "PR #1"}')
        self.assertEqual(self.findings("--tree"), [])


class VoiceTest(RepoCase):
    def tree(self, text, cfg=None, name="README.md"):
        c = {"scope": "tree"}
        c.update(cfg or {})
        self.config({"voice": c})
        self.write(name, text)
        return [f["message"].split('"')[1] for f in self.findings("--tree") if f["rule"] == "voice"]

    def test_words_and_phrases(self):
        self.assertEqual(self.tree("a robust design\n"), ["robust"])
        self.assertEqual(self.tree("It's worth noting that\n"), ["It's worth noting"])
        self.assertEqual(self.tree("not just fast but correct\n"), ["not just fast but"])
        self.assertEqual(self.tree("whether you're new or old\n"), ["whether you're new or"])
        self.assertEqual(self.tree("Done. Moreover, more.\n"), [". Moreover"])
        self.assertEqual(self.tree("a plain sentence\n"), [])
        self.assertEqual(self.tree("we extrapolate\n", {"words": ["extrapolate"]}), ["extrapolate"])

    def test_hyphenated_identifier_is_not_prose(self):
        self.assertEqual(self.tree("see no-robust-policy-in-model and `foster-care`\n"), [])

    def test_allow_lets_a_citation_through(self):
        self.assertEqual(self.tree("per Foster/Gleirscher 2020\n"), ["Foster"])
        self.assertEqual(self.tree("per Foster/Gleirscher 2020\n", {"allow": ["Foster/Gleirscher"]}), [])

    def test_count_is_reported_never_failed(self):
        self.assertEqual(self.tree("this rather than that\n"), [])
        self.assertIn('"rather than": README.md 1', self.cli("--tree")[2])

    def test_json_prose_strings_are_checked_in_tree_scope(self):
        self.assertEqual(self.tree('{"note": "a seamless flow", "id": "seamless-id"}', {"targets": ["*.json"]}, "a.json"),
                         ["seamless"])

    def test_diff_scope_never_judges_the_config_file(self):
        self.config({"voice": {"targets": ["**/*.json"]}}, path="docs/budgets.json")
        self.git("add", "docs/budgets.json")
        self.assertEqual(self.findings("--staged"), [])
        self.config({"$comment": "a robust comment", "voice": {"targets": ["**/*.json"]}}, path="docs/budgets.json")
        self.git("add", "docs/budgets.json")
        self.assertEqual(self.findings("--staged"), [])

    def test_file_scope_is_scanned_even_under_default_diff_scope(self):
        # The edit hook runs `--tree --file <path>`; with the default voice.scope
        # ("diff") this used to hit the diff-only branch, see self.only is not
        # None, and bail without scanning the file at all.
        self.config({})
        self.write("README.md", "a robust design\n")
        f = self.findings("--tree", "--file", "README.md")
        self.assertEqual([x["rule"] for x in f], ["voice"])

    def test_malformed_json_reported_once_under_the_enabled_rule(self):
        self.config({"json_prose": {"targets": ["*.json"]}, "voice": {"targets": ["*.json"]}})
        self.write("a.json", "{oops")
        f = self.findings("--tree")
        self.assertEqual([(x["rule"], x["file"]) for x in f], [("json_prose", "a.json")])
        self.config({"voice": {"scope": "tree", "targets": ["*.json"]}})
        self.write("b.json", "{oops")
        f = [x for x in self.findings("--tree") if x["file"] == "b.json"]
        self.assertEqual([(x["rule"], x["file"]) for x in f], [("voice", "b.json")])

    def test_diff_scope_judges_only_added_lines(self):
        self.config({})
        self.write("README.md", "a robust line someone wrote\nkeep\n")
        self.commit("README.md", ".prose-budgets.json")
        self.assertEqual(self.findings("--tree"), [], "diff scope never judges the tree")
        self.write("README.md", "a robust line someone wrote\nkeep\nnew and comprehensive\n")
        self.git("add", "README.md")
        f = [x for x in self.findings("--staged") if x["rule"] == "voice"]
        self.assertEqual([(x["line"], x["message"].split('"')[1]) for x in f], [(3, "comprehensive")])
        self.git("commit", "-qm", "x")
        self.git("checkout", "-qb", "feature")
        self.write("README.md", "a robust line someone wrote\nkeep\nnew and comprehensive\nleverage it\n")
        self.commit("README.md")
        f = [x for x in self.findings("--base", "main") if x["rule"] == "voice"]
        self.assertEqual([x["message"].split('"')[1] for x in f], ["leverage"])

    def test_blockquote_line_is_exempt_from_voice_only(self):
        self.assertEqual(self.tree("> a robust quote\na robust line\n"), ["robust"])
        self.assertIn("voice: 1 quoted line(s) skipped", self.cli("--tree")[2])


class HeadersTest(RepoCase):
    def test_cap_grandfather_and_shebang(self):
        self.config({"headers": {"targets": ["src/*.ts", "bin/*"], "max_lines": 2, "grandfathered": {"src/old.ts": 3}}})
        self.write("src/a.ts", "// 1\n// 2\n// 3\nx\n")
        self.write("src/ok.ts", "/* 1\n 2 */\n// 3\nx\n")
        self.write("src/old.ts", "// 1\n// 2\n// 3\nx\n")
        self.write("bin/tool", "#!/bin/sh\n# 1\n# 2\necho\n")
        self.assertEqual([f["file"] for f in self.findings("--tree")], ["src/a.ts"])
        self.assertIn("src/a.ts: 3/4 comment lines (75%), header 3", self.cli("--tree")[2])


class UniqueIdsTest(RepoCase):
    def test_duplicate_id(self):
        self.config({"unique_ids": [{"file": "docs/r.md", "pattern": r"\*\*(Q-\d+|REQ-[A-Z]+-\d+)\*\*"}]})
        self.write("docs/r.md", "**Q-1** a\n**REQ-X-1** b\n**Q-1** again\n")
        f = self.findings("--tree")
        self.assertEqual([(x["rule"], x["message"]) for x in f], [("unique_ids", "Q-1 defined 2 times")])
        self.write("docs/r.md", "**Q-1** a\n**Q-2** b\n")
        self.assertEqual(self.findings("--tree"), [])


class DecisionVerbsTest(RepoCase):
    def hits(self, text, cfg=None):
        self.config({"decision_verbs": cfg or {}})
        self.write("docs/decisions.md", text)
        return [(f["line"], f["message"].split('"')[1]) for f in self.findings("--tree")]

    def test_deciding_verb_on_a_dated_line_fails(self):
        self.assertEqual(self.hits("- 2026-09-22 \u2014 base rule last. Ruled by #12.\n"), [(1, "Ruled")])
        self.assertEqual(self.hits("* 2026-09-22: approved and decided\n"), [(1, "approved"), (1, "decided")])

    def test_header_quotes_and_inline_code_are_exempt(self):
        text = ("One line per ruling, newest last.\n"
                '- 2026-09-22 \u2014 cites "ruled out" and \u201cdecided\u201d and `approved`.\n'
                "- 2026-09-23 \u2014 a plain statement ([#1](x)).\n")
        self.assertEqual(self.hits(text), [])

    def test_wrapped_lines_and_sub_items_of_a_dated_item_count(self):
        text = ("- 2026-09-22 \u2014 base rule last,\n"
                "  as approved in review.\n"
                "\n"
                "  - a sub-item, decided\n"
                "\n"
                "A paragraph after the list may say ruled.\n")
        self.assertEqual(self.hits(text), [(2, "approved"), (4, "decided")])

    def test_items_under_a_dated_heading_count(self):
        text = ("## Approved guards: 2026-12-12\n\n"
                "- A guard the maintainer\n  approved.\n\n"
                "## Undated\n\n"
                "- approved\n")
        self.assertEqual(self.hits(text), [(4, "approved")])

    def test_a_quote_may_wrap(self):
        text = '- 2026-09-22: "it was\n  decided", then ruled\n'
        self.assertEqual(self.hits(text), [(2, "ruled")])

    def test_off_unless_configured_and_targets_override(self):
        self.config({})
        self.write("docs/decisions.md", "- 2026-09-22 ruled\n")
        self.assertEqual(self.findings("--tree"), [])
        self.write("docs/d.md", "- 2026-09-22 ruled\n")
        self.assertEqual(self.hits("- 2026-09-22 fine\n", {"targets": ["docs/d.md"]}), [(1, "ruled")])

    def test_dropping_a_target_is_a_relaxation(self):
        old = {"decision_verbs": {"targets": ["docs/decisions.md", "docs/d.md"]}}
        new = {"decision_verbs": {"targets": ["docs/decisions.md"]}}
        self.assertTrue(any(r.startswith("decision_verbs.targets") for r in pb.relaxations(old, new)))
        self.assertIn("decision_verbs: rule turned off", pb.relaxations({"decision_verbs": {}}, {}))


class MissingLibTest(unittest.TestCase):
    def test_no_lib_exits_2_and_says_so(self):
        import shutil
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "bin").mkdir()
            shutil.copy(ENGINE, Path(t) / "bin" / "prose-budget")
            env = dict(os.environ, HOME=t)
            r = subprocess.run([sys.executable, str(Path(t) / "bin" / "prose-budget"), "--tree"],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 2)
            self.assertIn("lib/gitrun.py not found", r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=1)
