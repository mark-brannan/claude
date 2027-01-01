#!/usr/bin/env python3
"""Tests for worklist. Run: python3 bin/worklist.test.py [Class[.test_case]]

Set AWK_PATH to a directory whose `awk` is another implementation (mawk,
gawk, original-awk) to run the same cases under it.

What matters: every PR and issue lands in the bucket the routing table says,
failing checks are named, a cached view is served at once and refreshed
behind the caller, --brief never waits on a hung GitHub, and every failure
is named by cause rather than swallowed. gh is faked; GH_MODE picks a reply.

A class is one scene: play() does its runs of worklist, in order, in a
scratch home, cache and item store of its own, and each test reads what those
runs printed. The scenes share nothing they write, so a few play at a time.
The two that measure seconds play first, while the rest wait. Runs that would
start from the same state with the same arguments are one run, read by both.
"""
import concurrent.futures
import datetime
import functools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
WL = HERE / "worklist"
AT_ONCE = 4
# A time limit is on worklist, not on how busy the machine is: a run over its
# limit is timed again, and one that is always over it fails.
TRIES = 3
TIMED = {"COVERAGE_ROOT": ""}  # the limits are the tool's own, without coverage's start in each process
PATH = os.pathsep.join(p for p in (os.environ.get("AWK_PATH"), os.environ["PATH"]) if p)

# --- the board ---------------------------------------------------------------
# The cards are written in the old kanban.md line format and moved into the
# store the way the cutover did: one item per card, the line its brief
# verbatim (an id: is appended where a card has none), the section its owner,
# a `### group` its repo. kanban.md itself is never written.
BOARD = """\
# Board

## Needs ruling
### demo
- [ ] **Board sections** — decide whether a question is a card or an issue ([o/r#90](https://github.com/o/r/pull/90))
- [ ] **Later** — decide after the migration ([o/r#95](https://github.com/o/r/pull/95))
      default: keep undo: revert until: the next migration risk: low judgment: direction
### global
- [ ] **Engine pin** — decide whether to pin the engine by tag ([o/r#93](https://github.com/o/r/pull/93)) id: 1790836842077c62eb
### colregs
- [ ] **Give-way rule** — decide whether rule 15 wins ([o/r#94](https://github.com/o/r/pull/94))

## Human's
- [ ] **Not an agent card** — pointed-by-board names a pushed branch ([x](https://example.invalid))

## Claude's
- [ ] **Card 0** — linked to its evidence, worked elsewhere ([o/beta#5](https://github.com/o/beta/pull/5)) repo: o/alpha id: 1790836843077c62eb
""" + "".join(
    f"- [ ] **Card {i}** — a card body long enough to be cut at eighty characters when brief is asked for "
    f"([link](https://example.invalid/{i}))\n" for i in range(1, 8)
    # Two more id'd cards so the side task's ordering is exercised: Card 8 is
    # newer and in the cwd repo (never beats Card 0); Card 9 is the oldest of
    # all but has no repo (wins only outside a repo).
) + """\
- [ ] **Card 8** — newer, same repo ([link](https://example.invalid/8)) repo: o/alpha id: 1790836844077c62eb
- [ ] **Card 9** — oldest, no repo ([link](https://example.invalid/9)) id: 1790836840077c62eb
- [x] **Ticked card** — done ([link](https://example.invalid/t))
"""


def cards(board):
    """(owner, repo, line) for each open card of a board text."""
    found, owner, repo, taking = [], "agent", "-", False
    for line in board.splitlines():
        if line.startswith("## "):
            owner = ("human-ruling" if "Needs ruling" in line else "human-click" if "Human" in line else "agent")
            repo, taking = "-", False
        elif line.startswith("### "):
            repo, taking = "-" if line[4:] == "global" else "o/" + line[4:], False
        elif line.startswith("- [ ] "):
            found.append([owner, repo, line[6:]])
            taking = True
        elif taking and re.match(r"[ \t]+[^ \t]", line):
            found[-1][2] += " " + line.strip()
        else:
            taking = False
    return found


# --- canned GitHub -----------------------------------------------------------
GREEN = [{"name": "ci-gate / gate", "conclusion": "SUCCESS"}]
RED = [{"name": "ci-gate / gate", "conclusion": "FAILURE"}, {"context": "coverage", "state": "FAILURE"},
       {"name": "lint", "conclusion": "SUCCESS"}]
LONG_TITLE = ("A title that runs well past the eighty character mark so that brief output has to cut it short "
              "somewhere")


def pr(number, title, rollup, checks, automerge=False, unresolved=0, author="o"):
    return {"number": number, "title": title, "url": f"https://github.com/o/alpha/pull/{number}",
            "isDraft": False, "mergeable": "MERGEABLE",
            "autoMergeRequest": {"enabledAt": "2026-09-08T00:00:00Z"} if automerge else None,
            "author": {"login": author},
            "reviewThreads": {"nodes": [{"isResolved": False}] * unresolved + [{"isResolved": True}]},
            "commits": {"nodes": [{"commit": {"statusCheckRollup": rollup and {
                "state": rollup, "contexts": {"nodes": checks}}}}]}}


def issue(number, title, labels=(), milestone=None, body="", **more):
    return {"number": number, "title": title, "url": f"https://github.com/o/alpha/issues/{number}",
            "labels": {"nodes": [{"name": n} for n in labels]},
            "milestone": milestone and {"title": milestone}, "body": body, **more}


def ref(name, prs=0):
    return {"name": name, "associatedPullRequests": {"totalCount": prs}}


def wip(name, **ago):
    # a fixed date well in the past is not stable, so compute it
    when = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(**ago)
    return {"name": name, "target": {"committedDate": when.strftime("%Y-%m-%dT%H:%M:%SZ")}}


def alpha(more_issues=(), **wip_more):
    return {"data": {"repository": {
        "defaultBranchRef": {"name": "main"},
        "pullRequests": {"nodes": [
            pr(10, "Ready PR", "SUCCESS", GREEN),
            pr(11, "Queued PR", "SUCCESS", GREEN, automerge=True),
            pr(12, "Threaded PR", "SUCCESS", GREEN, unresolved=1),
            pr(13, "Red PR", "FAILURE", RED),
            pr(14, "Release PR", None, [], author="release-please[bot]")]},
        "issues": {"nodes": [
            issue(23, "Ready issue", ["ready"]),
            issue(24, "Blocked issue", ["blocked", "ready"]),
            issue(25, "Unlabelled"),
            issue(26, "Deferred", milestone="1.0"),
            issue(27, "Formerly assigned"),
            issue(28, LONG_TITLE, ["ready"]),
            issue(40, "Milestone ready", ["ready"], "1.0"),
            issue(41, "Milestone blocked", ["blocked"], "1.0"),
            issue(42, "Points at a branch", body="see the pointed-by-issue branch for the change"),
            *more_issues]},
        "refs": {"nodes": [
            ref("main"), ref("release-please--branches--main"), ref("feature-x"), ref("pr-branch", prs=1),
            ref("pointed-by-board"), ref("pointed-by-issue"),
            # five more unpointed branches, for the stranded bucket's own +N more line
            *(ref(f"stray-{i}") for i in range(1, 6)),
            # a salvage ref also shows up in the plain refs page, where it must not read as stranded
            ref("wip/aaaa1111-0000-0000-0000-000000000001")]},
        "wip": {"nodes": [wip("aaaa1111-0000-0000-0000-000000000001", days=3),
                          wip("bbbb2222-0000-0000-0000-000000000002", hours=5)], **wip_more}}}}


def alpha_many():
    """Seven more ready issues, for the +N more line. No salvage refs in this
    one: the brief view's 3 KB cut would otherwise land on the board tail the
    cut-card assertions read."""
    return alpha([{"number": n, "title": f"Ready {n}", "url": f"https://github.com/o/alpha/issues/{n}",
                   "labels": {"nodes": [{"name": "ready"}]}, "assignees": {"nodes": []}, "milestone": None,
                   "comments": {"nodes": []}} for n in range(30, 37)], nodes=[])


BETA = {"data": {"repository": {
    "defaultBranchRef": {"name": "main"},
    "pullRequests": {"nodes": [{
        "number": 5, "title": "Draft PR", "url": "https://github.com/o/beta/pull/5", "isDraft": True,
        "mergeable": "MERGEABLE", "autoMergeRequest": None, "author": {"login": "o"},
        "reviewThreads": {"nodes": []}, "commits": {"nodes": [{"commit": {"statusCheckRollup": None}}]}}]},
    "issues": {"nodes": []},
    "refs": {"nodes": [ref("main")]}}}}

GH = r"""#!/bin/sh
echo "$*" >> "$GH_LOG"
mode=${GH_MODE:-ok}
case $mode in
  hang) sleep 30; exit 1 ;;
  unauth) echo "To get started with GitHub CLI, please run:  gh auth login" >&2; exit 4 ;;
  network) echo "error connecting to api.github.com" >&2; exit 1 ;;
esac
case "$1 $2" in
  "repo view") printf '{"repositoryTopics":[{"name":"other"},{"name":"project-demo"}]}\n' ;;
  "repo list") printf '[{"name":"alpha"},{"name":"beta"}]\n' ;;
  "search prs") printf '[{"number":1},{"number":2},{"number":3}]\n' ;;
  "search issues") printf '[{"number":1},{"number":2}]\n' ;;
  "api repos/"*)
    # sub_issues: a fixture named for the parent, else none
    k=$(printf '%s' "$2" | sed -e 's#^repos/##' -e 's#/issues/#-#' -e 's#/sub_issues.*##' -e 's#/#-#g')
    if [ -f "$FIXTURES/subs-$k.json" ]; then cat "$FIXTURES/subs-$k.json"; else echo '[]'; fi ;;
  "api graphql")
    case " $* " in *issueOrPullRequest*) echo issue-open; exit 0 ;; esac
    name=""; for a in "$@"; do case $a in name=*) name=${a#name=} ;; esac; done
    # pickup-list's fixup-hard search: no name=, a q= instead.
    case " $* " in *" q=is:pr "*) printf '{"data":{"search":{"nodes":[]}}}\n'; exit 0 ;; esac
    if [ "$mode" = 403 ] && [ "$name" = beta ]; then echo "gh: Resource not accessible by integration (HTTP 403)" >&2; exit 1; fi
    if [ "$mode" = many ] && [ "$name" = alpha ]; then name=alpha-many; fi
    cat "$FIXTURES/$name.json" ;;
  *) echo "gh shim: unexpected $*" >&2; exit 1 ;;
esac
"""


# --- one scene's world -------------------------------------------------------
class Run:
    """What one run of worklist printed, both streams, and its exit code."""

    def __init__(self, out, rc, secs):
        self.out, self.rc, self.secs = out.rstrip("\n"), rc, secs

    def json(self):
        return json.loads(self.out)

    def section(self, heading):
        """The lines between a bucket heading and the next real heading. A
        bucket body is bullets ("- ", board sections) or a table (blank or
        "| ..." rows, GitHub buckets), so only an unmarked, non-blank line
        ends it."""
        body, on = [], False
        for line in self.out.split("\n"):
            if on and line.strip() and line[0] not in "-|":
                break
            if on:
                body.append(line)
            on = on or line.startswith(heading)
        return "\n".join(body).rstrip("\n")

    def line_of(self, pattern):
        """The index of the first line that matches; an error when none does."""
        return next(i for i, line in enumerate(self.out.split("\n")) if re.search(pattern, line))


class World:
    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="worklist-test-"))
        for d in ("bin", "home", "cache/pickup-list", "tmp", "fx", "repo", "nogit", "state/.git", "state/state/global"):
            (self.root / d).mkdir(parents=True)
        self.items = self.root / "state/state/global/items"
        self.cache = self.root / "cache/worklist"
        self.log = self.root / "gh.log"
        self.log.touch()
        # The resume section is pickup-list's, and pickup-list looks up the PRs
        # a fixer gave up on, once an hour, cached. Seed that cache fresh and
        # empty so the counts stay a measurement of worklist's own fetching.
        (self.root / "cache/pickup-list/fixup-hard").touch()
        (self.root / "bin/gh").write_text(GH)
        (self.root / "bin/gh").chmod(0o755)
        self.env = dict(os.environ, HOME=str(self.root / "home"), XDG_CACHE_HOME=str(self.root / "cache"),
                        TMPDIR=str(self.root / "tmp"), CLAUDE_STATE_REPO=str(self.root / "state"),
                        FIXTURES=str(self.root / "fx"), GH_LOG=str(self.log),
                        PATH=f"{self.root / 'bin'}{os.pathsep}{PATH}")
        self.env.pop("CLAUDE_CODE_SESSION_ATTENDED", None)
        for args in (["init", "-q"], ["remote", "add", "origin", "https://github.com/o/alpha.git"]):
            subprocess.run(["git", "-C", self.root / "repo", *args], check=True, env=self.env)
        self.fixture("alpha", alpha())
        self.fixture("beta", BETA)
        self.migrate(BOARD)

    def fixture(self, name, data):
        (self.root / f"fx/{name}.json").write_text(json.dumps(data))

    def migrate(self, board, n=0):
        self.items.mkdir(exist_ok=True)
        for n, (owner, repo, line) in enumerate(cards(board), n + 1):
            has_id = re.search(r"id: ([0-9]{10}[0-9a-f]{8})", line)
            card = has_id[1] if has_id else f"1790837{n:03d}{n:08x}"
            title = re.match(r"\*\*([^*]+)\*\*", line)[1]
            self.write(card, title, line if has_id else f"{line} id: {card}", owner, repo)

    def write(self, card, title, brief, owner, repo, status="ready", model="-", effort="-", briefed=True):
        at = "2026-09-01T05:00:00Z 1d68120b"
        (self.items / f"{card}.md").write_text(
            f"# {title}\n\n## Brief\n{brief}\n\n## Log\n"
            f"{at} status=open owner={owner} repo={repo} parent=- model={model} effort={effort}\n"
            + (f"{at} briefed\n" if briefed else "") + f"{at} status={status}\n")

    def remove(self, *ids):
        for i in ids:
            (self.items / f"{i}.md").unlink()

    def run(self, *args, cwd="repo", **env):
        # whole seconds of the clock, as the limits below were always measured
        start = int(time.time())
        p = subprocess.run(["sh", WL, *args], cwd=self.root / cwd, env={**self.env, **env}, text=True,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return Run(p.stdout, p.returncode, int(time.time()) - start)

    def path_without_gh(self):
        nogh = self.root / "nogh"
        nogh.mkdir(exist_ok=True)
        for tool in ("sh jq awk sed grep head cut tr date sleep cat mktemp mv rm mkdir git wc dirname nohup setsid "
                     "python3 tail").split():
            found = shutil.which(tool, path=PATH)
            if found and not (nogh / tool).exists():
                (nogh / tool).symlink_to(found)
        return str(nogh)

    def cache_view(self, age=0):
        """Put the first view's cache in place, written `age` seconds ago."""
        self.cache.mkdir(exist_ok=True)
        at = int(time.time()) - age
        (self.cache / "o-demo.json").write_text(json.dumps({**first_view()[2], "written_at": at}))
        return at

    def calls(self, pattern=""):
        return sum(pattern in line for line in self.log.read_text().splitlines())

    def forget_calls(self):
        self.log.write_text("")

    def written_at(self):
        return json.loads((self.cache / "o-demo.json").read_text())["written_at"]

    def stop_strays(self):
        for left in ("tmp/worklist-marker", "bin/gh"):
            subprocess.run(["pkill", "-f", self.root / left], stderr=subprocess.DEVNULL)

    def close(self):
        self.stop_strays()
        shutil.rmtree(self.root, ignore_errors=True)


def once(f):
    """f runs once for each set of arguments, however many scenes ask at a time."""
    guard, locks, kept = threading.Lock(), {}, functools.cache(f)

    def ask(*args):
        with guard:
            lock = locks.setdefault(args, threading.Lock())
        with lock:
            return kept(*args)
    return ask


@once
def first_view():
    """A run with no cache yet: what it printed, its gh calls and the cache it wrote."""
    w = World()
    try:
        view = w.run()
        cache = w.cache / "o-demo.json"
        return view, w.log.read_text(), json.loads(cache.read_text()) if cache.is_file() else None
    finally:
        w.close()


@once
def cached_view(*args):
    """A run over the board and the cache as they first are."""
    w = World()
    try:
        w.cache_view()
        return w.run(*args)
    finally:
        w.close()


class Scene(unittest.TestCase):
    timed = False   # it measures seconds: play before the scenes that keep the processors busy
    cached = False  # start from a cached view, so a plain run fetches nothing
    playing = None

    @classmethod
    def play(cls, w):
        raise NotImplementedError

    @classmethod
    def perform(cls):
        w = World()
        try:
            if cls.cached:
                w.cache_view()
            cls.play(w)
        finally:
            w.close()

    @classmethod
    def setUpClass(cls):
        if cls.playing:
            cls.playing.result()
        else:
            cls.perform()

    def has(self, text, pattern):
        self.assertRegex(text, re.compile(pattern, re.M))

    def lacks(self, text, pattern):
        self.assertNotRegex(text, re.compile(pattern, re.M))


def load_tests(loader, tests, pattern):
    """Every scene at once when the whole file runs; a named test plays only its own."""
    # The two timed scenes overlap: the hung one sleeps through the 5 s the stale one works in.
    first, pool = concurrent.futures.ThreadPoolExecutor(2), concurrent.futures.ThreadPoolExecutor(AT_ONCE)
    scenes = Scene.__subclasses__()
    timed = [s for s in scenes if s.timed]
    for s in timed:
        s.playing = first.submit(s.perform)

    def after_timed(scene):
        concurrent.futures.wait([t.playing for t in timed])
        scene.perform()
    for s in scenes:
        if not s.timed:
            s.playing = pool.submit(after_timed, s)
    return tests


class View(Scene):
    """No cache yet: two repos, every bucket."""

    @classmethod
    def play(cls, w):
        cls.view, calls, _ = first_view()
        cls.calls = {c: calls.count(c) for c in ("api graphql", "repo view o/alpha --json repositoryTopics",
                                                 "repo list o --topic project-demo", "search ")}
        cls.turn, cls.decision = cls.view.section("Human's turn"), cls.view.section("Needs decision")

    def test_exit_0(self):
        self.assertEqual(self.view.rc, 0)

    def test_stamp_without_cache_note(self):
        self.has(self.view.out, r"^as of [0-9]{2}:[0-9]{2}Z$")

    def test_scope_names_the_project_and_repos(self):
        self.has(self.view.out, r"^project demo \(o\): alpha, beta$")

    def test_scoped_counts_first_account_wide_after(self):
        self.has(self.view.out, r"^counts: 6 open PRs, 9 open issues in scope; 3 open PRs, 2 open issues across o$")

    def test_one_graphql_call_per_repo(self):
        self.assertEqual(self.calls["api graphql"], 2)

    def test_topic_looked_up_once(self):
        self.assertEqual(self.calls["repo view o/alpha --json repositoryTopics"], 1)

    def test_repo_set_from_the_topic(self):
        self.assertEqual(self.calls["repo list o --topic project-demo"], 1)

    def test_two_account_wide_searches(self):
        self.assertEqual(self.calls["search "], 2)

    def test_ready_pr_is_humans_turn(self):
        self.has(self.turn, r"^\| \[alpha#10\]\(https://github.com/o/alpha/pull/10\) \| Ready PR \|  \|$")

    def test_release_pr_no_checks_bot_author_is_humans_turn_author_named(self):
        self.has(self.turn, r"^\| \[alpha#14\].* \| Release PR \| by release-please\[bot\]")

    def test_no_issue_reaches_humans_turn(self):
        self.lacks(self.turn, r"alpha#2[0-9]")

    def test_the_assigned_suffix_is_gone(self):
        self.lacks(self.turn, r"\(assigned\)")

    def test_queued_pr_not_humans_turn(self):
        self.lacks(self.turn, r"alpha#11")

    def test_threaded_pr_not_humans_turn(self):
        self.lacks(self.turn, r"alpha#12")

    def test_red_pr_not_humans_turn(self):
        self.lacks(self.turn, r"alpha#13")

    def test_draft_pr_not_humans_turn(self):
        self.lacks(self.turn, r"beta#5")

    def test_queued_pr_listed_separately(self):
        self.has(self.view.section("Queued (auto-merge)"), r"^\| \[alpha#11\].* \| Queued PR \|")

    def test_needs_ruling_lists_the_ready_cards_by_default(self):
        self.has(self.view.out, r"^Needs decision \(ready\), showing 2 of 2$")

    def test_the_counts_line_in_scope_ready_waiting_other_projects_each_section(self):
        self.has(self.view.out,
                 r"^Board: Needs decision 3 \(2 ready, 1 waiting: --waiting, all: --all\), \+1 in other projects "
                 r"\(--all-rulings\); Human's 1; Claude's 10$")

    def test_the_board_counts_print_before_every_github_bucket(self):
        first = self.view.line_of(r"^(Board:|Needs decision|Human's turn|Queued|Ready:|Board \()")
        self.assertRegex(self.view.out.split("\n")[first], r"^Board: ")

    def test_and_after_the_counts_header(self):
        self.assertLess(self.view.line_of(r"^(counts:|Needs decision)"), self.view.line_of(r"^Needs decision"))

    def test_a_ruling_card_renders_unprefixed_in_its_own_project(self):
        self.has(self.decision,
                 r"^- ([0-9a-f]{18} )?\*\*Board sections\*\* — decide whether a question is a card or an issue")

    def test_global_is_in_scope_everywhere(self):
        self.has(self.decision, r"^- 1790836842077c62eb \*\*Engine pin\*\*")

    def test_another_projects_group_is_out_of_scope(self):
        self.lacks(self.decision, r"Give-way rule")

    def test_a_waiting_card_is_hidden_by_default(self):
        self.lacks(self.decision, r"Later")

    def test_the_hidden_groups_are_counted(self):
        self.has(self.decision, r"^- \+1 in other projects \(worklist --all-rulings\)$")

    def test_no_issue_reaches_needs_ruling(self):
        self.lacks(self.decision, r"alpha#")


class BoardViews(Scene):
    """The drill paths behind the counts line, over a cached view."""
    cached = True

    @classmethod
    def play(cls, w):
        # every group, each card named by its group
        cls.all_rulings = cached_view("--all-rulings")
        cls.waiting = w.run("--waiting").section("Needs decision")
        cls.brief = cached_view("--brief")
        cls.all = w.run("--all")

    def test_all_rulings_shows_every_group(self):
        self.has(self.all_rulings.out, r"^Needs decision \(ready\), showing 3 of 3$")

    def test_a_card_carries_its_group(self):
        self.has(self.all_rulings.section("Needs decision"), r"^- demo: ([0-9a-f]{18} )?\*\*Board sections\*\*")

    def test_the_other_project_is_listed(self):
        self.has(self.all_rulings.section("Needs decision"), r"^- colregs: ([0-9a-f]{18} )?\*\*Give-way rule\*\*")

    def test_nothing_is_hidden(self):
        self.lacks(self.all_rulings.section("Needs decision"), r"in other projects")

    def test_waiting_lists_the_card_whose_until_is_words(self):
        self.has(self.waiting, r"^- ([0-9a-f]{18} )?\*\*Later\*\* — decide after the migration")

    def test_waiting_hides_the_ready_cards(self):
        self.lacks(self.waiting, r"Board sections|Engine pin")

    def test_brief_carries_the_counts_line_too(self):
        self.has(self.brief.out, r"^Board: Needs decision 3 \(2 ready, 1 waiting")

    def test_all_lists_every_in_scope_ruling_card(self):
        self.has(self.all.out, r"^Needs decision \(all\), showing 3 of 3$")

    def test_all_marks_the_waiting_card(self):
        self.has(self.all.section("Needs decision"), r"^- \[waiting\] ([0-9a-f]{18} )?\*\*Later\*\*")

    def test_all_leaves_a_ready_card_unmarked(self):
        self.has(self.all.section("Needs decision"), r"^- 1790836842077c62eb \*\*Engine pin\*\*")

    def test_all_lifts_the_8_card_cap_on_a_board_section(self):
        self.has(self.all.out, r"^Board \(## Claude's, showing 10 of 10\)$")


class CachedView(Scene):
    """A fresh cache: served at once, nothing fetched, every bucket still whole."""
    cached = True

    @classmethod
    def play(cls, w):
        cls.view = w.run()
        cls.calls = w.calls()
        cls.cache_written = first_view()[2] is not None
        cls.refreshing = (w.cache / "o-demo.lock").exists()
        cls.stray = cls.view.section("Stranded branches (no PR)")
        cls.wip = cls.view.section("Salvaged edits (wip refs)")
        cls.not_ready = cls.view.section("Not ready (agent's turn)")

    def test_the_ruled_unlanded_bucket_is_gone(self):
        self.lacks(self.view.out, r"Ruled, unlanded")

    def test_ready_label(self):
        self.has(self.view.section("Ready"), r"^\| \[alpha#23\].* \| Ready issue \|")

    def test_blocked_beats_ready(self):
        self.lacks(self.view.section("Ready"), r"alpha#24")

    def test_blocked_label(self):
        self.has(self.view.section("Blocked"), r"^\| \[alpha#24\].* \| Blocked issue \|")

    def test_unresolved_thread_named_as_a_count(self):
        self.has(self.not_ready, r"^\| \[alpha#12\].* \| Threaded PR \| 1 unresolved thread\(s\)")

    def test_failing_checks_named_never_a_boolean(self):
        self.has(self.not_ready, r"^\| \[alpha#13\].* \| Red PR \| failing: ci-gate / gate, coverage")

    def test_a_green_check_is_not_listed_as_failing(self):
        self.lacks(self.not_ready, r"lint")

    def test_draft_noted(self):
        self.has(self.not_ready, r"^\| \[beta#5\].* \| Draft PR \| draft \|")

    def test_untriaged_is_a_count_deferred_separately(self):
        self.has(self.view.out, r"^Untriaged: 3 \(deferred to a milestone: 1\)$")

    def test_stranded_branches_sits_after_queued(self):
        self.assertLess(self.view.line_of(r"^Queued \(auto-merge\)"),
                        self.view.line_of(r"^Stranded branches \(no PR\)"))

    def test_stranded_branches_sits_before_ready(self):
        self.assertLess(self.view.line_of(r"^Stranded branches \(no PR\)"), self.view.line_of(r"^Ready($|:)"))

    def test_branch_with_no_pr(self):
        self.has(self.stray, r"^\| alpha \| feature-x \|  \|$")

    def test_each_stray_branch_is_its_own_row(self):
        self.has(self.stray, r"^\| alpha \| stray-3 \|  \|$")

    def test_one_row_per_branch_all_six_shown_full_mode_cap_is_eight(self):
        self.assertEqual(len(re.findall(r"^\| alpha \|", self.stray, re.M)), 6)

    def test_no_overflow_line_under_the_cap(self):
        self.lacks(self.stray, r"\+.* more")

    def test_main_is_not_stranded(self):
        self.lacks(self.stray, r"main")

    def test_release_please_branch_is_not_stranded(self):
        self.lacks(self.stray, r"release-please")

    def test_branch_with_a_pr_is_not_stranded(self):
        self.lacks(self.stray, r"pr-branch")

    def test_branch_pointed_at_by_a_board_card_is_not_stranded(self):
        self.lacks(self.stray, r"pointed-by-board")

    def test_branch_pointed_at_by_an_open_issue_is_not_stranded(self):
        self.lacks(self.stray, r"pointed-by-issue")

    def test_a_wip_salvage_ref_is_not_a_stranded_branch(self):
        self.lacks(self.stray, r"wip/")

    def test_salvaged_edits_sits_after_stranded_branches(self):
        self.assertLess(self.view.line_of(r"^Stranded branches \(no PR\)"),
                        self.view.line_of(r"^Salvaged edits \(wip refs\)"))

    def test_salvaged_edits_sits_before_ready(self):
        self.assertLess(self.view.line_of(r"^Salvaged edits \(wip refs\)"), self.view.line_of(r"^Ready($|:)"))

    def test_salvage_ref_listed_whole_in_the_form_git_fetch_takes_with_its_age(self):
        self.has(self.wip, r"^\| alpha \| wip/aaaa1111-0000-0000-0000-000000000001 \| 3d old \|$")

    def test_a_fresh_salvage_ref_is_aged_in_hours(self):
        self.has(self.wip, r"^\| alpha \| wip/bbbb2222-0000-0000-0000-000000000002 \| [0-9]+h old \|$")

    def test_oldest_salvage_ref_first(self):
        self.assertLess(self.wip.index("aaaa1111"), self.wip.index("bbbb2222"))

    def test_beta_has_none_so_only_alpha_rows(self):
        self.assertEqual(len(re.findall(r"^\| alpha \|", self.wip, re.M)), 2)

    def test_board_heading_with_counts(self):
        self.has(self.view.out, r"^Board \(## Claude's, showing 8 of 10\)$")

    def test_at_most_eight_cards(self):
        self.assertEqual(len(re.findall(r"^- (?:[0-9a-f]{18} )?\*\*Card ", self.view.out, re.M)), 8)

    def test_ticked_card_dropped(self):
        self.lacks(self.view.out, r"Ticked card")

    def test_humans_section_shown_with_its_count(self):
        self.has(self.view.out, r"^Board \(## Human's, showing 1 of 1\)$")

    def test_click_work_card_shown(self):
        self.has(self.view.section("Board (## Human's"), r"Not an agent card")

    def test_full_mode_keeps_the_whole_card(self):
        self.has(self.view.out, r"eighty characters when brief is asked for \(\[link\]")

    def test_long_title_uncut_in_full_mode(self):
        self.assertIn(LONG_TITLE, self.view.out)

    def test_cache_written_under_owner_project_key(self):
        self.assertTrue(self.cache_written)

    def test_stamp_says_cached(self):
        self.has(self.view.out, r"^as of [0-9]{2}:[0-9]{2}Z \(cached <1 min\)$")

    def test_content_from_cache(self):
        self.has(self.view.out, r"alpha#10\].* \| Ready PR \|")

    def test_no_gh_call_on_a_fresh_cache(self):
        self.assertEqual(self.calls, 0)

    def test_no_refresh_spawned_on_a_fresh_cache(self):
        self.assertFalse(self.refreshing)


class StaleCache(Scene):
    """A stale cache: served at once, refreshed behind the caller."""
    timed = True
    cached = True

    @classmethod
    def play(cls, w):
        for _ in range(TRIES):
            old = w.cache_view(age=1800)
            w.forget_calls()
            cls.view = w.run(**TIMED)
            until = time.monotonic() + 15
            while w.written_at() <= old and time.monotonic() < until:
                time.sleep(0.05)
            if cls.view.secs <= 2:
                break
        cls.old, cls.written_at, cls.calls = old, w.written_at(), w.calls("api graphql")

    def test_stamp_says_how_stale(self):
        self.has(self.view.out, r"^as of [0-9]{2}:[0-9]{2}Z \(cached 30 min\)$")

    def test_stale_cache_served_immediately(self):
        self.assertLessEqual(self.view.secs, 2)

    def test_background_refresh_rewrote_the_cache(self):
        self.assertGreater(self.written_at, self.old)

    def test_refresh_fetched_both_repos(self):
        self.assertEqual(self.calls, 2)


class FreshFlag(Scene):
    """--fresh bypasses the cache."""
    cached = True

    @classmethod
    def play(cls, w):
        cls.view = w.run("--fresh")
        cls.calls = w.calls("api graphql")

    def test_fresh_stamp_has_no_cache_note(self):
        self.has(self.view.out, r"^as of [0-9]{2}:[0-9]{2}Z$")

    def test_fresh_fetches(self):
        self.assertEqual(self.calls, 2)


class Brief(Scene):
    """--brief with more than fits, then --json and --milestone over the cache it wrote."""

    @classmethod
    def play(cls, w):
        w.fixture("alpha-many", alpha_many())
        cls.brief = w.run("--fresh", "--brief", GH_MODE="many")
        cls.ready, cls.stray = cls.brief.section("Ready"), cls.brief.section("Stranded branches (no PR)")
        cls.json = w.run("--json")
        cls.milestone = w.run("--milestone", "1.0")
        cls.milestone_json = w.run("--milestone", "1.0", "--json")
        cls.bare_milestone = w.run("--milestone")

    def card(self, section, name):
        return next(c for c in self.json.json()["buckets"][section] if c["name"] == name)

    def test_brief_exit_0(self):
        self.assertEqual(self.brief.rc, 0)

    def test_brief_is_at_most_3_kb(self):
        self.assertLessEqual(len(self.brief.out.encode()), 3072)

    def test_bucket_capped_at_five_lines_plus_header_separator_and_overflow_line(self):
        self.assertEqual(len([x for x in self.ready.split("\n") if x]), 8)

    def test_overflow_line(self):
        self.has(self.ready, r"^\| \+5 more \| \| run `worklist` \|$")

    def test_stranded_branches_capped_at_five_rows_too_one_row_per_branch(self):
        self.assertEqual(len([x for x in self.stray.split("\n") if x]), 8)

    def test_stranded_overflow_line(self):
        self.has(self.stray, r"^\| \+1 more \| \| run `worklist` \|$")

    def test_no_urls_in_brief(self):
        self.lacks(self.brief.out, r"https://github.com/o/alpha/pull/10")

    def test_long_title_cut_to_80_chars_ending_in(self):
        self.has(self.brief.out, r"^\| alpha#28 \| .{77}\.\.\. \|  \|$")

    def test_long_title_not_whole(self):
        self.lacks(self.brief.out, r"cut it short somewhere")

    def test_card_cut_to_80_chars_ending_in(self):
        card = re.search(r"^- (.*\*\*Card 9\*\*.*)$", self.brief.out, re.M)[1]
        self.assertEqual((len(card), card[-3:]), (80, "..."))

    def test_brief_keeps_the_failing_check_names(self):
        self.has(self.brief.out, r"failing: ci-gate / gate, coverage")

    def test_json_exit_0(self):
        self.assertEqual(self.json.rc, 0)

    def test_json_carries_both_repos(self):
        self.assertEqual(len(self.json.json()["records"]), 2)

    def test_a_cards_repo_field_routes_it_not_its_link(self):
        self.assertEqual(self.card("claudes", "Card 0")["repo"], "o/alpha")

    def test_a_card_without_repo_routes_on_its_github_link(self):
        self.assertEqual(self.card("rulings", "Give-way rule")["repo"], "o/r")

    def test_a_card_with_neither_repo_nor_a_github_link_has_no_repo(self):
        self.assertIsNone(self.card("claudes", "Card 1")["repo"])

    def test_json_carries_the_raw_prs(self):
        self.assertEqual(len(self.json.json()["records"][0]["data"]["pullRequests"]["nodes"]), 5)

    def test_milestone_exit_0(self):
        self.assertEqual(self.milestone.rc, 0)

    def test_heading_names_the_milestone(self):
        self.has(self.milestone.out, r"^## Project 'demo' worklist \(milestone: 1.0\)$")

    def test_milestone_ready_issue(self):
        self.has(self.milestone.section("Ready"), r"alpha#40\].* \| Milestone ready \|")

    def test_unscoped_ready_issue_gone(self):
        self.lacks(self.milestone.section("Ready"), r"alpha#23")

    def test_milestone_blocked_issue(self):
        self.has(self.milestone.section("Blocked"), r"alpha#41\].* \| Milestone blocked \|")

    def test_unscoped_blocked_issue_gone(self):
        self.lacks(self.milestone.section("Blocked"), r"alpha#24")

    def test_milestone_issues_are_untriaged_not_deferred(self):
        self.has(self.milestone.out, r"^Untriaged: 1$")

    def test_no_deferred_suffix_in_milestone_mode(self):
        self.lacks(self.milestone.out, r"deferred to a milestone")

    def test_pr_buckets_untouched(self):
        self.has(self.milestone.out, r"alpha#10\].* \| Ready PR \|")

    def test_milestone_json_exit_0(self):
        self.assertEqual(self.milestone_json.rc, 0)

    def test_json_keeps_the_record_shape(self):
        self.assertEqual(len(self.milestone_json.json()["records"]), 2)

    def test_json_issues_scoped_to_the_milestone(self):
        issues = [i for r in self.milestone_json.json()["records"] for i in r["data"]["issues"]["nodes"]]
        self.assertEqual({i["milestone"]["title"] for i in issues}, {"1.0"})

    def test_json_prs_untouched(self):
        self.assertEqual(len(self.milestone_json.json()["records"][0]["data"]["pullRequests"]["nodes"]), 5)

    def test_bare_milestone_is_a_usage_error(self):
        self.assertEqual(self.bare_milestone.rc, 2)


class SubIssues(Scene):
    """Ready: parents, sub-issues, two repos. alpha#50 is a Ready parent with
    children in alpha and beta; alpha#51 a Ready parent, all children closed or
    unready; alpha#52 is not Ready, with a Ready child alpha#53."""

    @classmethod
    def play(cls, w):
        def sub(repo, number, title, labels=("ready",), state="open"):
            return {"number": number, "title": title, "state": state,
                    "html_url": f"https://github.com/o/{repo}/issues/{number}",
                    "repository_url": f"https://api.github.com/repos/o/{repo}",
                    "labels": [{"name": n} for n in labels], "body": "", "updated_at": "2026-09-20T00:00:00Z"}

        def parent(number, title):
            return {"number": number, "title": title, "url": f"https://github.com/o/alpha/issues/{number}",
                    "repository": {"nameWithOwner": "o/alpha"}}
        w.fixture("subs-o-alpha-50", [
            sub("alpha", 60, "Child in alpha"), sub("beta", 61, "Child in beta"),
            sub("alpha", 62, "Child blocked", ["ready", "blocked"]), sub("alpha", 63, "Child closed", state="closed")])
        w.fixture("subs-o-alpha-51", [sub("alpha", 64, "Child not ready", [])])
        w.fixture("alpha", alpha([
            issue(50, "Parent two repos", ["ready"]), issue(51, "Parent nothing ready", ["ready"]),
            issue(53, "Orphan-ish child", ["ready"], parent=parent(52, "Unlabelled parent")),
            issue(60, "Child in alpha", ["ready"], parent=parent(50, "Parent two repos"))]))
        cls.ready = w.run("--fresh").section("Ready")
        cls.calls = w.calls("sub_issues")
        cls.json_ready = w.run("--json").json()["buckets"]["ready"]

    def test_a_parent_is_a_parent_line_with_its_ready_count(self):
        self.has(self.ready, r"^\| \[alpha#50\].* \| Parent two repos \| parent, 2 Ready \|$")

    def test_its_same_repo_ready_child_is_indented_under_it(self):
        self.has(self.ready, r"^\| \[alpha#60\].* \|   ↳ Child in alpha \|")

    def test_its_other_repo_ready_child_carries_its_own_repo(self):
        self.has(self.ready, r"^\| \[beta#61\]\(https://github.com/o/beta/issues/61\) \|   ↳ Child in beta \|")

    def test_a_blocked_child_is_not_ready(self):
        self.lacks(self.ready, r"alpha#62")

    def test_a_closed_child_is_not_ready(self):
        self.lacks(self.ready, r"alpha#63")

    def test_a_parent_with_no_ready_children_is_still_a_parent_line(self):
        self.has(self.ready, r"^\| \[alpha#51\].* \| Parent nothing ready \| parent, none Ready \|$")

    def test_its_unready_child_is_not_listed(self):
        self.lacks(self.ready, r"alpha#64")

    def test_a_ready_child_of_a_non_ready_parent_shows_under_the_parent(self):
        self.has(self.ready, r"^\| \[alpha#52\].* \| Unlabelled parent \| parent \(not Ready\), 1 Ready \|$")

    def test_and_is_indented_under_it(self):
        self.has(self.ready, r"^\| \[alpha#53\].* \|   ↳ Orphan-ish child \|")

    def test_no_child_is_also_a_top_level_ready_row(self):
        self.assertEqual(len(re.findall(r"^.*alpha#60", self.ready, re.M)), 1)

    def test_a_childless_ready_issue_is_still_a_plain_row(self):
        self.has(self.ready, r"^\| \[alpha#23\].* \| Ready issue \|")

    def test_the_child_follows_its_parent(self):
        rows = [i for i, x in enumerate(self.ready.split("\n")) if re.search(r"alpha#50|alpha#60|beta#61", x)]
        at = next(i for i, x in enumerate(self.ready.split("\n")) if "alpha#50" in x)
        self.assertEqual(rows, [at, at + 1, at + 2])

    def test_one_sub_issues_call_per_ready_unblocked_issue(self):
        self.assertEqual(self.calls, 7)

    def test_json_ready_holds_leaves_never_a_parent(self):
        self.assertEqual([i for i in self.json_ready if i["number"] in (50, 51, 52)], [])

    def test_json_child_names_its_parent(self):
        self.assertEqual([i["parent"] for i in self.json_ready if i["repo"] == "o/beta"], ["o/alpha#50"])


class WipPage(Scene):
    """More than 100 wip refs: the page is cut by name, so say so."""

    @classmethod
    def play(cls, w):
        w.fixture("alpha", alpha(pageInfo={"hasNextPage": True}))
        cls.cut = w.run("--fresh")
        cls.whole = first_view()[0]

    def test_a_truncated_wip_page_is_named(self):
        self.has(self.cut.out, r"^alpha: more than 100 wip refs -- Salvaged edits truncated \(by name, not age\)$")

    def test_no_wip_truncation_line_under_the_cap(self):
        self.lacks(self.whole.out, r"more than 100 wip refs")


class OneRepo403(Scene):
    @classmethod
    def play(cls, w):
        cls.view = w.run("--fresh", GH_MODE="403")
        cls.json = w.run("--fresh", "--json", GH_MODE="403")

    def test_one_repo_403_exit_0(self):
        self.assertEqual(self.view.rc, 0)

    def test_the_403_repo_named_with_the_fix(self):
        self.has(self.view.out, r"^o/beta: 403 -- attach the repo$")

    def test_the_other_repo_still_rendered(self):
        self.has(self.view.out, r"alpha#10\].* \| Ready PR \|")

    def test_json_exit_0_when_something_was_fetched(self):
        self.assertEqual(self.json.rc, 0)


class NoGh(Scene):
    @classmethod
    def play(cls, w):
        cls.view = w.run(PATH=w.path_without_gh())
        cls.json = w.run("--json", PATH=w.path_without_gh())

    def test_exit_0_without_gh(self):
        self.assertEqual(self.view.rc, 0)

    def test_says_no_gh(self):
        self.has(self.view.out, r"^no gh")

    def test_board_still_printed_without_gh(self):
        self.has(self.view.out, r"^Board \(## Claude's")

    def test_json_exits_1_with_nothing_fetched(self):
        self.assertEqual(self.json.rc, 1)


class NothingFetched(Scene):
    """Unauthenticated, or no network: one line, not one per repo."""

    @classmethod
    def play(cls, w):
        cls.unauth = w.run("--fresh", GH_MODE="unauth")
        cls.network = w.run("--fresh", GH_MODE="network")
        cls.network_json = w.run("--fresh", "--json", GH_MODE="network")

    def test_unauthenticated_exit_0(self):
        self.assertEqual(self.unauth.rc, 0)

    def test_unauthenticated_named_once(self):
        self.has(self.unauth.out, r"^gh unauthenticated$")

    def test_not_repeated_per_repo(self):
        self.assertEqual(self.unauth.out.split("\n").count("gh unauthenticated"), 1)

    def test_counts_named_unavailable(self):
        self.has(self.unauth.out, r"^counts: unavailable")

    def test_network_named(self):
        self.has(self.network.out, r"^network$")

    def test_json_exits_1_when_nothing_fetched(self):
        self.assertEqual(self.network_json.rc, 1)


class Hang(Scene):
    """GitHub never answers: --brief returns inside 6 s."""
    timed = True

    @classmethod
    def play(cls, w):
        for _ in range(TRIES):
            cls.brief = w.run("--fresh", "--brief", GH_MODE="hang", **TIMED)
            w.stop_strays()
            if cls.brief.secs <= 6:
                break

    def test_hang_exit_0(self):
        self.assertEqual(self.brief.rc, 0)

    def test_brief_returned_in_6_s(self):
        self.assertLessEqual(self.brief.secs, 6)

    def test_says_github_has_not_answered(self):
        self.has(self.brief.out, r"has not answered in 5 s")

    def test_board_still_printed(self):
        self.has(self.brief.out, r"^Board \(## Claude's")


class NamedScope(Scene):
    """--here and an explicit project skip the topic lookup."""

    @classmethod
    def play(cls, w):
        cls.here = w.run("--here", "--fresh")
        cls.here_calls = {c: w.calls(c) for c in ("repo view", "repo list")}
        cls.here_cached = (w.cache / "o-alpha.json").is_file()
        w.forget_calls()
        cls.named = w.run("demo", "--fresh")
        cls.named_calls = {c: w.calls(c) for c in ("repo view", "repo list o --topic project-demo")}

    def test_scope_is_the_cwd_repo(self):
        self.has(self.here.out, r"^repo o/alpha alpha$")

    def test_no_topic_lookup(self):
        self.assertEqual(self.here_calls["repo view"], 0)

    def test_no_repo_list(self):
        self.assertEqual(self.here_calls["repo list"], 0)

    def test_here_cache_keyed_by_repo(self):
        self.assertTrue(self.here_cached)

    def test_explicit_project(self):
        self.has(self.named.out, r"^project demo \(o\): alpha, beta$")

    def test_no_topic_lookup_with_a_project_name(self):
        self.assertEqual(self.named_calls["repo view"], 0)

    def test_repo_set_from_the_named_topic(self):
        self.assertEqual(self.named_calls["repo list o --topic project-demo"], 1)


class NotInARepo(Scene):
    cached = True

    @classmethod
    def play(cls, w):
        cls.view = w.run(cwd="nogit")

    def test_exit_0_outside_a_repo(self):
        self.assertEqual(self.view.rc, 0)

    def test_says_so(self):
        self.has(self.view.out, r"^not in a GitHub repo")


class NoItems(Scene):
    """A kanban.md beside the store is not a fallback: with no items/ the board
    is unavailable, whatever the file holds."""
    cached = True

    @classmethod
    def play(cls, w):
        (w.items.parent / "kanban.md").write_text(BOARD)
        shutil.rmtree(w.items)
        cls.view = w.run()

    def test_missing_store_named(self):
        self.has(self.view.out, r"^Board: no items/ at")

    def test_a_kanban_md_is_not_read(self):
        self.lacks(self.view.out, r"Engine pin")


class Pickup(Scene):
    """The pickup bucket is first (dotfiles#110)."""
    cached = True

    @classmethod
    def play(cls, w):
        cls.cards = cached_view()
        subprocess.run([sys.executable, HERE.parent / "lib/handoff.py", "write"], check=True, text=True,
                       input="Finish the thing\nlink: o/alpha#10\nmodel: opus\neffort: high\n",
                       stdout=subprocess.DEVNULL, cwd=w.root / "repo",
                       env={**w.env, "CLAUDE_CODE_SESSION_ID": "abcd1234-0000", "WORK_ITEM_DIR": str(w.items)})
        cls.handoff = w.run()

    def shared_shape(self, pattern):
        """One line shape for both kinds: marker, title, age, model, effort, until, link."""
        line = self.handoff.out.split("\n")[self.handoff.line_of(pattern)]
        self.assertRegex(line, r"^  (.) .{56}  (.{4})  (.{6})  (.{6})  (.{12})  [^ ]+.*$")

    def test_the_boards_claude_cards_are_pickup_candidates(self):
        self.has(self.cards.out, r"^Pickup, newest first$")

    def test_pickup_is_the_first_bucket(self):
        first = self.cards.line_of(r"^(Pickup|Needs decision|Human|Queued|Ready|Blocked|Untriaged|Stranded)")
        self.assertEqual(self.cards.out.split("\n")[first], "Pickup, newest first")

    def test_a_hand_off_shows_in_worklist(self):
        self.has(self.handoff.out, r"Finish the thing")

    def test_a_hand_off_renders_in_the_shared_shape(self):
        self.shared_shape(r"Finish the thing")

    def test_a_card_renders_in_the_same_shape(self):
        self.shared_shape(r"^  ◆ ")


class RulingLinks(Scene):
    """The background refresh warms the ruling-link cache --brief reads."""
    cached = True

    @classmethod
    def play(cls, w):
        w.migrate("## Needs ruling\n### global\n- [ ] **Linked** — wait on it "
                  "([o/r#7](https://github.com/o/r/issues/7)) default: a undo: revert until: o/r#7 "
                  "risk: low judgment: direction\n", 500)
        w.run("--_refresh")
        cls.state = (w.root / "cache/ruling-refs/o_r_7").read_text().split("\n")[0].split(" ")[1]
        cls.brief = w.run("--brief")

    def test_refresh_caches_the_state_of_an_until_link(self):
        self.assertEqual(self.state, "issue-open")

    def test_brief_reads_the_warmed_cache_the_linked_card_waits(self):
        self.has(self.brief.out, r"^Board: Needs decision 4 \(2 ready, 2 waiting")


class CardIds(Scene):
    """A card id is a handle."""
    cached = True

    @classmethod
    def play(cls, w):
        cls.card = w.run("card", "1790836842077c62eb")
        cls.unknown = w.run("card", "1790836842077c62ec")
        cls.malformed = w.run("card", "179083684")
        cls.all_rulings = cached_view("--all-rulings")

    def test_card_id_names_the_section_and_group(self):
        self.has(self.card.out, r"^## Needs ruling / global$")

    def test_card_id_prints_the_card(self):
        self.has(self.card.out, r"Engine pin")

    def test_an_unknown_id_exits_1(self):
        self.assertEqual(self.unknown.rc, 1)

    def test_a_malformed_id_exits_2(self):
        self.assertEqual(self.malformed.rc, 2)

    def test_a_ruling_card_leads_with_its_id(self):
        self.has(self.all_rulings.out, r"^- global: 1790836842077c62eb \*\*Engine pin")

    def test_a_claude_card_leads_with_its_id(self):
        self.has(self.all_rulings.out, r"^- 1790836843077c62eb \*\*Card 0")

    def test_the_trailing_id_field_is_not_repeated(self):
        self.lacks(self.all_rulings.out, r"alpha id:")


class SideTask(Scene):
    """One Claude card for an attended session."""
    cached = True

    @classmethod
    def play(cls, w):
        cls.attended = w.run("--brief", CLAUDE_CODE_SESSION_ATTENDED="1")
        cls.offer = re.search(r"^Side task(?:.+\n?)*", cls.attended.out, re.M)[0]
        cls.headless = cached_view("--brief")
        cls.outside = w.run("--brief", cwd=".", CLAUDE_CODE_SESSION_ATTENDED="1")

    def test_attended_brief_offers_a_side_task(self):
        self.has(self.attended.out, r"^Side task \(Claude's queue, oldest in this repo\):$")

    def test_side_task_names_the_cwd_repo_card_by_id(self):
        self.has(self.attended.out, r"^  1790836843077c62eb Card 0$")

    def test_a_newer_card_in_the_same_repo_does_not_beat_the_oldest(self):
        self.lacks(self.offer, r"Card 8")

    def test_an_older_card_outside_the_repo_does_not_beat_the_cwd_repo_card(self):
        self.lacks(self.offer, r"Card 9")

    def test_side_task_says_land_it_or_re_card_it(self):
        self.has(self.offer, r"^  -> do it after the main work, or leave a one-line reason on the card$")

    def test_headless_brief_has_no_side_task(self):
        self.lacks(self.headless.out, r"Side task")

    def test_outside_a_repo_the_side_task_falls_back_to_oldest_overall(self):
        self.has(self.outside.out, r"^Side task \(Claude's queue, oldest overall\):$")

    def test_oldest_overall_is_the_oldest_id_not_the_first_line_or_the_cwd_repo_card(self):
        self.has(self.outside.out, r"^  1790836840077c62eb Card 9$")


class LongIds(Scene):
    """A 22-character id. Oldest in the cwd repo, so the side task must read its
    id out of the card line."""
    cached = True

    @classmethod
    def play(cls, w):
        link = "See [link](https://example.invalid/l)"
        w.write("1790836841077c62eb7a62", "Long one", link, "agent", "o/alpha", briefed=False)
        w.write("1790836839077c62eb7a62", "Long ruling", link, "human-ruling", "o/alpha", briefed=False)
        cls.attended = w.run("--brief", CLAUDE_CODE_SESSION_ATTENDED="1")
        cls.all_rulings = w.run("--all-rulings")
        cls.card = w.run("card", "1790836841077c62eb7a62")
        cls.twenty = w.run("card", "1790836841077c62eb7a")
        w.remove("1790836841077c62eb7a62", "1790836839077c62eb7a62")
        # 20 characters in a card's text is no id, not the first 18 of one
        w.write("1790836838077c62eb", "Twenty id: 1790836837077c62eb7a", link, "agent", "o/alpha", briefed=False)
        cls.twenty_in_text = w.run("--brief", CLAUDE_CODE_SESSION_ATTENDED="1")

    def test_the_side_task_names_the_longer_id_whole(self):
        self.has(self.attended.out, r"^  1790836841077c62eb7a62 Long one")

    def test_a_ruling_card_leads_with_its_longer_id(self):
        self.has(self.all_rulings.out, r"1790836839077c62eb7a62 \*\*Long ruling")

    def test_card_takes_the_longer_id(self):
        self.assertEqual(self.card.rc, 0)

    def test_card_refuses_20_characters(self):
        self.assertEqual(self.twenty.rc, 2)

    def test_a_20_character_id_is_never_cut_to_18(self):
        self.lacks(self.twenty_in_text.out, r"^  1790836837077c62eb ")


def stored_items(w):
    w.write("1790836845aaaaaaaa", "Item task", "Do the stored thing.", "agent", "o/alpha", "ready", "opus", "high")
    w.write("1790836846aaaaaaaa", "Stored ruling", "Decide the stored thing.", "human-ruling", "o/colregs", "ready",
            "opus", "high")
    w.write("1790836847aaaaaaaa", "Finished item", "Already done.", "agent", "o/alpha", "done", "opus", "high")


class Items(Scene):
    """An item renders as a card under its owner's section; a done item is not on
    the board."""
    cached = True

    @classmethod
    def play(cls, w):
        stored_items(w)
        cls.all = w.run("--all")
        cls.all_rulings = w.run("--all-rulings")
        cls.card = w.run("card", "1790836845aaaaaaaa")
        cls.done_card = w.run("card", "1790836847aaaaaaaa")
        cls.json = w.run("--fresh", "--json")

    def test_an_item_is_a_claude_card_drawn_with_its_title_and_id(self):
        self.has(self.all.out,
                 r"^- 1790836845aaaaaaaa \*\*Item task\*\*: Do the stored thing\. repo: o/alpha model: opus effort: "
                 r"high$")

    def test_a_done_item_is_in_the_done_queue(self):
        self.has(self.all.out, r"^Done \(awaiting your acceptance, showing 1 of 1\)$")

    def test_the_done_queue_draws_it_with_its_title_and_id(self):
        self.has(self.all.out, r"^- 1790836847aaaaaaaa \*\*Finished item\*\*: Already done\. repo: o/alpha")

    def test_a_done_item_is_not_a_claude_card(self):
        self.assertNotIn("Finished item", self.all.section("Board (## Claude's"))

    def test_the_claude_count_is_every_agent_item(self):
        self.has(self.all.out, r"^Board \(## Claude's, showing 11 of 11\)$")

    def test_a_ruling_item_is_grouped_by_its_repo(self):
        self.has(self.all_rulings.out, r"^- colregs: 1790836846aaaaaaaa \*\*Stored ruling\*\*")

    def test_card_id_finds_an_item(self):
        self.has(self.card.out, r"^## Claude's$")

    def test_card_id_finds_a_done_item_the_done_queue_shows(self):
        self.has(self.done_card.out, r"^## Done$")

    def test_json_carries_the_item(self):
        self.assertIn("1790836845aaaaaaaa", json.dumps(self.json.json()))


class OneListing(Scene):
    """Every session start waits on --brief, and a listing reads every item
    file: one run lists the store once, pickup-list's section included."""
    cached = True

    @classmethod
    def play(cls, w):
        stored_items(w)
        log = w.root / "listings"
        counting = w.root / "counting-work-item"
        counting.write_text(f"import runpy, sys\nopen({str(log)!r}, 'a').write(' '.join(sys.argv[1:]) + chr(10))\n"
                            f"sys.argv[0] = {str(HERE / "work-item")!r}\nrunpy.run_path({str(HERE / "work-item")!r}, run_name='__main__')\n")
        cls.brief = w.run("--brief", WORK_ITEM_BIN=str(counting))
        cls.full = w.run(WORK_ITEM_BIN=str(counting))
        cls.listings = log.read_text().splitlines()

    def test_each_run_lists_the_store_once(self):
        self.assertEqual(self.listings, ["list --all"] * 2)

    def test_and_still_shows_the_resume_list_and_the_done_queue(self):
        self.has(self.brief.out, r"^Pickup, newest first$")
        self.has(self.full.out, r"^- 1790836847aaaaaaaa ")


class BrokenStore(Scene):
    """A broken store is an error, never an empty board: work-item failing must
    be named and exit non-zero, in the output a hook captures, and not render as
    "nothing outstanding"."""
    cached = True

    @classmethod
    def play(cls, w):
        stored_items(w)
        broken = w.root / "broken-work-item"
        broken.write_text('import sys\nprint("python exploded", file=sys.stderr)\nsys.exit(4)\n')
        env = {"WORK_ITEM_BIN": str(broken)}
        cls.view = w.run(**env)
        cls.brief = w.run("--brief", **env)
        cls.json = w.run("--fresh", "--json", **env)
        cls.card = w.run("card", "1790836845aaaaaaaa", **env)
        cls.no_gh = w.run("--json", **env, PATH=w.path_without_gh())
        cls.mended = w.run()
        w.remove("1790836845aaaaaaaa", "1790836846aaaaaaaa", "1790836847aaaaaaaa")
        cls.none_done = w.run()

    def test_a_failing_work_item_is_named_in_the_output(self):
        self.has(self.view.out, r"Board: BROKEN STORE -- work-item list failed \(exit 4\): python exploded")

    def test_and_the_view_exits_non_zero(self):
        self.assertEqual(self.view.rc, 3)

    def test_and_shows_no_cards_as_if_the_board_were_empty(self):
        self.lacks(self.view.out, r"^Board \(## Claude's")

    def test_and_does_not_claim_an_empty_board(self):
        self.lacks(self.view.out, r"^Board: none")

    def test_brief_names_it_too_for_the_hook_that_keeps_the_output(self):
        self.has(self.brief.out, r"BROKEN STORE -- work-item list failed")

    def test_brief_exits_non_zero(self):
        self.assertEqual(self.brief.rc, 3)

    def test_json_exits_non_zero_on_a_broken_store(self):
        self.assertEqual(self.json.rc, 3)

    def test_card_id_exits_3_on_a_broken_store(self):
        self.assertEqual(self.card.rc, 3)

    def test_and_names_it_never_no_item(self):
        self.has(self.card.out, r"^worklist card: BROKEN STORE -- work-item list failed")

    def test_json_without_gh_exits_3_on_a_broken_store(self):
        self.assertEqual(self.no_gh.rc, 3)

    def test_and_does_not_blame_gh(self):
        self.lacks(self.no_gh.out, r"no gh")

    def test_a_readable_store_exits_0_again(self):
        self.assertEqual(self.mended.rc, 0)

    def test_and_does_not_name_a_broken_store(self):
        self.lacks(self.mended.out, r"BROKEN STORE")

    def test_with_no_done_item_the_queue_says_so(self):
        self.has(self.none_done.out, r"^Done \(awaiting your acceptance\): none$")


class OversizedBoard(Scene):
    """A store past the argv limit (one arg is capped near 128KB)."""

    @classmethod
    def play(cls, w):
        w.migrate("## Human's\n" + "".join(
            f"- [ ] **Bulk card {i}** — {' '.join(['padding'] * 10)} ([o/r#{i}](https://github.com/o/r/issues/{i})) "
            f"id: 17908{i:013d}\n" for i in range(1500)))
        cls.json = w.run("--fresh", "--json")

    def test_oversized_board_json_exit_0(self):
        self.assertEqual(self.json.rc, 0)

    def test_oversized_board_no_argv_overflow(self):
        self.lacks(self.json.out, r"Argument list too long")


if __name__ == "__main__":
    unittest.main()
