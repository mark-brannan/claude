#!/usr/bin/env python3
# Tests for metrics-db. Run: python3 bin/metrics-db.test.py
#
# Offline and synthetic: a throwaway state repo, a throwaway transcript
# directory and a fake `gh` on PATH. Nothing here is a real prompt, session or
# repo; the repo is public and the real data is not.
#
# What matters: every source lands in its table; a typed prompt is what the
# user typed (a slash command counts, a harness-injected, relayed or headless
# machine prompt does not, a pasted block is counted apart); the transcript
# scan is incremental; a rebuild replaces rather than duplicates.
import importlib.machinery
import importlib.util
import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

sys.dont_write_bytecode = True
ENGINE = Path(__file__).resolve().parent / "metrics-db"
spec = importlib.util.spec_from_loader("metrics_db", importlib.machinery.SourceFileLoader("metrics_db", str(ENGINE)))
mdb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mdb)

FAKE_GH = """#!/usr/bin/env python3
import json, sys
a = sys.argv[1:]
if a[:2] == ["repo", "list"]:
    print(json.dumps([
        {"nameWithOwner": "acme/widgets", "isArchived": False, "isPrivate": False,
         "repositoryTopics": [{"name": "project-alpha"}, {"name": "python"}]},
        {"nameWithOwner": "acme/old", "isArchived": True, "isPrivate": True, "repositoryTopics": None}]))
elif a[:2] == ["api", "graphql"]:
    repo = next(x for x in a if x.startswith("name=")).split("=", 1)[1]
    page = {"hasNextPage": False, "endCursor": None}
    issues = {"pageInfo": page, "nodes": [
        {"number": 1, "title": "an issue", "createdAt": "2026-09-01T10:00:00Z", "closedAt": None,
         "state": "OPEN", "author": {"login": "someone"}}]}
    prs = {"pageInfo": page, "nodes": [
        {"number": 2, "title": "a pr", "createdAt": "2026-09-02T10:00:00Z", "closedAt": "2026-09-03T10:00:00Z",
         "mergedAt": "2026-09-03T10:00:00Z", "state": "MERGED", "isDraft": False,
         "headRefName": "claude/fixture", "author": None}]}
    print(json.dumps({"data": {"repository": {"issues": issues, "pullRequests": prs}}}))
else:
    sys.exit(1)
"""


def write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


def transcript_line(content, ts, session="sess-typed-1", sidechain=False, cwd="/fixture/cwd"):
    """One transcript record. Compact separators on purpose: the scanner's
    cheap pre-filter matches the exact bytes the harness writes."""
    rec = {"type": "user", "isSidechain": sidechain, "sessionId": session, "cwd": cwd, "timestamp": ts,
           "message": {"role": "user", "content": content}}
    return json.dumps(rec, separators=(",", ":"))


class Fixture:
    """A state repo, a projects dir and a bin dir holding a fake gh."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.repo = root / "state-repo"
        (self.repo / ".git").mkdir(parents=True)
        self.sd = self.repo / "state" / "global"
        self.projects = root / "projects"
        (self.projects / "-fixture-cwd").mkdir(parents=True)
        self.bin = root / "bin"
        self.bin.mkdir()
        gh = self.bin / "gh"
        gh.write_text(FAKE_GH)
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
        self.db = root / "out" / "metrics.db"
        self.home = root / "home"
        self.home.mkdir()
        self.populate()

    def close(self):
        self.tmp.cleanup()

    def populate(self):
        m = self.sd / "metrics"
        (m / "sessions").mkdir(parents=True)
        (m / "sessions" / "sess-typed-1.json").write_text(json.dumps({
            "session_id": "sess-typed-1", "ts": "2026-10-01T12:00:00Z", "started_at": "2026-10-01T10:00:00Z",
            "ended_at": "2026-10-01T12:00:00Z", "repo": "acme/widgets", "branch": "claude/fixture",
            "model": "model-x", "version": "9.9.9", "elapsed_seconds": 7200, "active_seconds": 3600,
            "human_seconds": 600, "agent_seconds": 3000, "idle_seconds": 3600, "user_turns": 4,
            "assistant_turns": 20, "tool_calls": 50, "output_tokens": 1000, "input_tokens": 200,
            "cache_creation_tokens": 30, "cache_read_tokens": 4000, "cost_usd": 1.5, "context_peak": 90000,
            "cost_usd_by_model": {"model-x": 1.2, "model-y": 0.3, "model-z": "n/a"},
            "files_written": 3, "commits": 2, "work_started": True,
            "decisions": {"total": 3, "scoping": 1, "inline": 1, "gate": 1},
            "blocked": {"total": 2, "classifier": 1, "rule": 1, "user": 0},
            "friction": {"total": 5, "correction": 2, "override": 1, "rebuke": 1, "repeat": 0, "pushback": 1},
            "verdict": "ok", "tools": {"Bash": 30, "Edit": 20}}))
        # Sessions may also sit one directory down.
        (m / "sessions" / "2026-10").mkdir()
        (m / "sessions" / "2026-10" / "sess-headless-2.json").write_text(json.dumps(
            {"session_id": "sess-headless-2", "started_at": "2026-10-02T03:00:00Z", "user_turns": 0, "commits": 1}))
        # Unusable files are skipped, not fatal.
        (m / "sessions" / "broken.json").write_text("{not json")
        (m / "sessions" / "no-id.json").write_text(json.dumps({"repo": "acme/widgets"}))

        write_jsonl(m / "decisions" / "sess-typed-1.jsonl", [
            {"ts": "2026-10-01T10:05:00Z", "session_id": "sess-typed-1", "repo": "acme/widgets", "seq": 1,
             "turn_index": 3, "mechanism": "question", "questions": 2, "before_first_write": True,
             "type": "inline", "question": "which fixture?"}])
        write_jsonl(m / "friction" / "sess-typed-1.jsonl", [
            {"ts": "2026-10-01T10:06:00Z", "session_id": "sess-typed-1", "repo": "acme/widgets", "seq": 1,
             "turn_index": 4, "type": "correction", "tags": ["a", "b"], "retracted": False, "repeat": True}])
        write_jsonl(m / "blocked" / "sess-typed-1.jsonl", [
            {"i": 1, "kind": "rule", "raw": "denied", "tool": "Bash"}])
        write_jsonl(m / "git-events" / "sess-typed-1.jsonl", [
            {"ts": "2026-10-01T11:00:00Z", "kind": "pr-create", "repo": "acme/widgets",
             "branch": "claude/fixture", "created_branch": "claude/fixture", "draft": False}])
        write_jsonl(m / "headless-runs" / "agent-decision.jsonl", [
            {"ts": "2026-10-01T10:07:00Z", "what": "agent-decision judge", "repo": "acme/widgets", "pr": 7,
             "model": "claude-sonnet-5-5", "total_cost_usd": 0.0123, "outcome": "success",
             "usage": {"input_tokens": 5, "output_tokens": 6, "cache_creation_input_tokens": 7, "cache_read_input_tokens": 8},
             "num_turns": 3},
            {"ts": "2026-10-01T10:08:00Z", "what": "claude-review", "usage": "junk", "total_cost_usd": {"x": 1}},
            ["not", "an", "object"]])
        write_jsonl(m / "crossings" / "sess-typed-1.jsonl", [
            {"ts": "2026-10-01T11:30:00Z", "kind": "sitting", "at": 90, "min": 30, "stay": True, "overrun": 0},
            {"ts": "2026-10-01T11:40:00Z", "kind": "sitting", "at": 100, "min": 40, "stay": False, "overrun": 1},
            {"ts": "2026-10-01T11:50:00Z", "kind": "sitting", "at": 110, "min": 50, "overrun": 2}])
        write_jsonl(m / "permission-requests" / "se" / "sess-typed-1.jsonl", [  # sharded, as the hook writes it
            {"ts": "2026-10-01T11:45:00Z", "session_id": "sess-typed-1", "cwd": "/w", "permission_mode": "auto",
             "tool": "Bash", "input": {"command": "git push"}, "masked": 0},
            {"ts": "2026-10-01T11:46:00Z", "session_id": "sess-typed-1", "cwd": "/w", "permission_mode": "auto",
             "tool": "Write", "input": None, "masked": None}])
        write_jsonl(self.sd / "commits.jsonl", [
            {"ts": "2026-10-01T11:00:00Z", "session_id": "sess-typed-1", "repo": "acme/widgets",
             "branch": "claude/fixture", "commit": "deadbeef"},
            {"ts": "2026-10-01T11:10:00Z", "session_id": "sess-typed-1", "repo": "acme/widgets",
             "branch": "claude/fixture", "commit": "cafef00d"}])

        items = self.sd / "items"
        items.mkdir()
        (items / "item-one.md").write_text(
            "# Fixture card\n\nstatus=open in the prose is ignored\n\n## Log\n"
            "2026-10-01T09:00:00Z abcd1234 status=open owner=human-ruling repo=acme/widgets parent=item-zero model=m effort=low home=board\n"
            "2026-10-02T09:00:00Z abcd1234 status=`done`, owner=human-ruling\n"
            "2026-10-02T09:30:00Z abcd1234 cost=0.5\n"
            "\n## Notes\n2026-10-03T09:00:00Z abcd1234 status=open owner=agent\n")

        t = self.projects / "-fixture-cwd"
        lines = [
            transcript_line("first typed prompt here", "2026-10-01T10:00:00Z"),
            transcript_line("second typed prompt", "2026-10-01T10:30:00Z"),
            transcript_line("<command-name>/fixture-cmd</command-name><command-args>x</command-args>",
                            "2026-10-01T10:40:00Z"),
            transcript_line("<system-reminder>machine text</system-reminder>", "2026-10-01T10:41:00Z"),
            transcript_line("<task-notification>done</task-notification>", "2026-10-01T10:42:00Z"),
            transcript_line("  <local-command-caveat>x</local-command-caveat>", "2026-10-01T10:43:00Z"),
            transcript_line("Another Claude session sent a message: hello", "2026-10-01T10:44:00Z"),
            transcript_line("Stop hook feedback: do the thing", "2026-10-01T10:45:00Z"),
            transcript_line("Review this change for security vulnerabilities in the diff", "2026-10-01T10:46:00Z"),
            transcript_line("You previously flagged these candidate vulnerabilities: none", "2026-10-01T10:47:00Z"),
            transcript_line("sidechain prompt", "2026-10-01T10:48:00Z", sidechain=True),
            transcript_line([{"type": "tool_result", "content": "not a string"}], "2026-10-01T10:49:00Z"),
            transcript_line("pasted <pasted_content size=9>0123456789</pasted_content> tail words",
                            "2026-10-01T10:50:00Z"),
            "this line is not json but mentions \"role\":\"user\",\"content\":\" anyway",
        ]
        (t / "sess-typed-1.jsonl").write_text("\n".join(lines) + "\n")
        # A transcript with only machine-written prompts is a headless run.
        (t / "sess-headless-2.jsonl").write_text(
            transcript_line("Review this change for security vulnerabilities", "2026-10-02T03:00:00Z",
                            session="sess-headless-2") + "\n")

    def run(self, *args, github=False, extra_env=None):
        env = {**os.environ, "CLAUDE_STATE_REPO": str(self.repo), "HOME": str(self.home),
               "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}
        env.update(extra_env or {})
        cmd = [sys.executable, str(ENGINE), "--db", str(self.db), "--projects", str(self.projects), *args]
        if github:
            cmd.append("--github")
        return subprocess.run(cmd, env=env, capture_output=True, text=True)

    def q(self, sql, *params):
        cx = sqlite3.connect(self.db)
        try:
            return cx.execute(sql, params).fetchall()
        finally:
            cx.close()


class FixtureTest(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture()
        self.addCleanup(self.fx.close)

    def build(self, *args, **kw):
        r = self.fx.run(*args, **kw)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r


class SourcesTest(FixtureTest):
    def test_sessions_map_nested_counters_and_skip_unusable_files(self):
        self.build("--quiet")
        self.assertEqual(self.fx.q("select count(*) from sessions"), [(2,)])
        row = self.fx.q("select repo, user_turns, dec_gate, blk_rule, fr_correction, fr_pushback, work_started, "
                        "cost_usd, tools_json from sessions where session_id='sess-typed-1'")[0]
        self.assertEqual(row[:7], ("acme/widgets", 4, 1, 1, 2, 1, 1))
        self.assertEqual(row[7], 1.5)
        self.assertEqual(json.loads(row[8]), {"Bash": 30, "Edit": 20})
        # one row per model with a numeric figure; a record without the field and with
        # no cost_usd has none
        self.assertEqual(self.fx.q("select model, cost_usd from session_cost order by model"),
                         [("model-x", 1.2), ("model-y", 0.3)])
        self.assertEqual(self.fx.q("select work_started, dec_total from sessions where session_id='sess-headless-2'"),
                         [(0, None)])

    def test_streams_land_one_table_each(self):
        self.build("--quiet")
        self.assertEqual(self.fx.q("select mechanism, questions, before_first_write, type from decisions"),
                         [("question", 2, 1, "inline")])
        self.assertEqual(self.fx.q("select type, tags, retracted, repeat from friction"),
                         [("correction", "a,b", 0, 1)])
        # blocked rows carry the file's session id, the record has none.
        self.assertEqual(self.fx.q("select session_id, kind, tool from blocked"),
                         [("sess-typed-1", "rule", "Bash")])
        self.assertEqual(self.fx.q("select kind, created_branch, draft from git_events"),
                         [("pr-create", "claude/fixture", 0)])
        self.assertEqual(self.fx.q("select what, repo, pr, cost_usd, input_tokens, cache_read_tokens, outcome,"
                                   " json_extract(raw, '$.num_turns') from headless_runs where ts is not null order by ts"),
                         [("agent-decision judge", "acme/widgets", 7, 0.0123, 5, 8, "success", 3),
                          ("claude-review", None, None, '{"x": 1}', None, None, None, None)])
        self.assertEqual(self.fx.q("select raw from headless_runs where ts is null"), [('["not", "an", "object"]',)])
        self.assertEqual(self.fx.q("select stay from crossings order by at"), [(1,), (0,), (None,)])
        self.assertEqual(self.fx.q("select count(*), count(distinct commit_sha) from commits"), [(2, 2)])
        self.assertEqual(self.fx.q("select tool, permission_mode, json_extract(input, '$.command') from"
                                   " permission_requests order by ts"),
                         [("Bash", "auto", "git push"), ("Write", "auto", None)])

    def test_dialogs_and_languettes_verdicts_outlive_their_sources(self):
        now = time.time()
        at = lambda ago: mdb.when.stamp(now - ago)
        write_jsonl(self.fx.sd / "metrics" / "permission-requests" / "di" / "dialog-s.jsonl", [
            {"ts": at(900), "session_id": "dialog-s", "cwd": "/w/alpha", "tool": "Bash", "input": {"command": "x"}},
            {"ts": at(60), "session_id": "dialog-s", "cwd": "/w/alpha", "tool": "Bash", "input": {"command": "y"}}])
        use = lambda ago, call, command: {"timestamp": at(ago), "message": {"content": [
            {"type": "tool_use", "id": call, "name": "Bash", "input": {"command": command}}]}}
        transcript = self.fx.projects / "-fixture-cwd" / "dialog-s.jsonl"
        write_jsonl(transcript, [
            use(900, "c1", "x"),
            {"timestamp": at(600), "permissionDecision": {"source": "user_temporary"},
             "message": {"content": [{"type": "tool_result", "tool_use_id": "c1"}]}},
            use(60, "c2", "y")])  # still open: no row until it is settled
        record = self.fx.home / ".local/state/languette/decisions.jsonl"
        env = {"XDG_STATE_HOME": str(self.fx.home / ".local/state")}
        verdict = lambda call, v, *guards: {"t": at(900), "session": "dialog-s", "tool": "Bash", "call": call, "verdict": v,
                                            "findings": [{"guard": g, "decision": v} for g in guards]}
        write_jsonl(record, [verdict("c1", "ask", "guard-a"), verdict("c0", "deny", "guard-b", "guard-c")])
        self.build("--quiet", extra_env=env)
        want = ([("c1", "alpha", "guard-a", 300.0, "hand")],
                [("c0", "deny", "guard-b"), ("c0", "deny", "guard-c"), ("c1", "ask", "guard-a")])
        got = lambda: (self.fx.q("select call, project, cause, wait_s, settled_by from dialogs"),
                       self.fx.q("select call, verdict, guard from languette_verdicts order by call, guard"))
        self.assertEqual(got(), want)
        self.build("--quiet", extra_env=env)
        self.assertEqual(got(), want)  # read twice, kept once
        record.unlink()
        transcript.unlink()
        self.build("--quiet", extra_env=env)
        self.assertEqual(got(), want)

    def test_item_events_come_only_from_the_log_section(self):
        self.build("--quiet")
        rows = self.fx.q("select item_id, ts, status, owner, repo, parent, title from item_events order by ts")
        self.assertEqual(rows, [
            ("item-one", "2026-10-01T09:00:00Z", "open", "human-ruling", "acme/widgets", "item-zero", "Fixture card"),
            ("item-one", "2026-10-02T09:00:00Z", "done", "human-ruling", None, None, "Fixture card")])

    def test_rebuild_replaces_instead_of_duplicating(self):
        self.build("--quiet")
        before = [self.fx.q(f"select count(*) from {t}") for t in
                  ("sessions", "decisions", "friction", "commits", "item_events", "typing")]
        self.build("--quiet")
        after = [self.fx.q(f"select count(*) from {t}") for t in
                 ("sessions", "decisions", "friction", "commits", "item_events", "typing")]
        self.assertEqual(before, after)

    def test_meta_records_the_build_time(self):
        self.build("--quiet")
        built = self.fx.q("select value from meta where key='built_at'")
        self.assertRegex(built[0][0], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_report_names_every_source_unless_quiet(self):
        r = self.build()
        for word in ("sessions", "decisions", "item_events", "typing"):
            self.assertIn(word, r.stdout)
        self.assertEqual(self.build("--quiet").stdout, "")


class InputTest(FixtureTest):
    def write_host(self, host, home, minutes):
        d = self.fx.sd / "metrics" / "input" / host
        d.mkdir(parents=True, exist_ok=True)
        (d / "host.json").write_text(json.dumps({"host": host, "home": home}))
        write_jsonl(d / "2026-10-20.jsonl", minutes)

    def test_minutes_and_categories_load_per_host(self):
        self.write_host("boxa", "/home/a", [
            {"minute": 100, "keys": 30, "clicks": 2, "scroll": 1, "move": 9, "afk": 0, "seen": 60,
             "win": {"claude": 40, "browser": 20}},
            {"minute": "bad"}])
        self.write_host("boxb", "/Users/b", [{"minute": 100, "keys": 5, "afk": 60, "seen": 60}])
        self.build("--quiet", "--no-typing")
        self.assertEqual(self.fx.q("select host, minute, keys, afk from input order by host"),
                         [("boxa", 100, 30, 0), ("boxb", 100, 5, 60)])
        self.assertEqual(self.fx.q("select category, seconds from input_win order by category"),
                         [("browser", 20), ("claude", 40)])

    def test_a_session_takes_the_host_whose_home_holds_its_cwd(self):
        self.write_host("boxa", "/fixture", [])
        self.write_host("boxb", "/fixture/cwd/deeper", [])
        self.build("--quiet", "--no-typing")
        self.assertEqual(mdb.host_for("/fixture/cwd", [("/fixture/cwd/deeper", "boxb"), ("/fixture", "boxa")]), "boxa")
        self.assertEqual(mdb.host_for("/fixturelike", [("/fixture", "boxa")]), None)
        self.assertEqual(mdb.host_for(None, [("/fixture", "boxa")]), None)
        self.assertEqual(mdb.host_for("c:\\Users\\x\\repo", [("C:\\Users\\x", "boxw")]), "boxw")

    def test_no_input_leaves_the_tables_as_they_were(self):
        self.write_host("boxa", "/home/a", [{"minute": 1, "keys": 1}])
        self.build("--quiet", "--no-typing")
        (self.fx.sd / "metrics" / "input" / "boxa" / "2026-10-20.jsonl").unlink()
        self.build("--quiet", "--no-typing", "--no-input")
        self.assertEqual(self.fx.q("select count(*) from input"), [(1,)])


class PresenceTest(FixtureTest):
    def write_device(self, dev, minutes, day="2026-10-20"):
        d = self.fx.sd / "metrics" / "presence" / dev
        d.mkdir(parents=True, exist_ok=True)
        write_jsonl(d / f"{day}.jsonl", minutes)
        return d / f"{day}.jsonl"

    def test_minutes_load_per_device_and_bad_rows_are_skipped(self):
        self.write_device("desk", [{"minute": 100, "present": 42, "seen": 60}, {"minute": "bad"}])
        self.write_device("sofa", [{"minute": 100, "present": 0, "seen": 60}])
        r = self.build("--no-typing")
        self.assertEqual(self.fx.q("select device, minute, present, seen from presence order by device"),
                         [("desk", 100, 42, 60), ("sofa", 100, 0, 60)])
        self.assertIn("2 minutes from 2 devices", r.stdout)

    def test_a_rebuild_drops_minutes_whose_file_is_gone(self):
        p = self.write_device("desk", [{"minute": 100, "present": 42, "seen": 60}])
        self.build("--quiet", "--no-typing")
        p.unlink()
        self.build("--quiet", "--no-typing")
        self.assertEqual(self.fx.q("select count(*) from presence"), [(0,)])

    def test_no_presence_leaves_the_table_as_it_was(self):
        p = self.write_device("desk", [{"minute": 100, "present": 42, "seen": 60}])
        self.build("--quiet", "--no-typing")
        p.unlink()
        self.build("--quiet", "--no-typing", "--no-presence")
        self.assertEqual(self.fx.q("select count(*) from presence"), [(1,)])


class TimeUseTest(FixtureTest):
    NIGHT = 1792540800  # 2026-10-21T00:00Z

    def write_spans(self, source, *rows):
        write_jsonl(self.fx.home / ".local/state/time-use" / f"{source}.jsonl", rows)

    def load(self):
        return self.build("--no-typing", extra_env={"TZ": "UTC", "TIME_USE_DIR": str(self.fx.home / ".local/state/time-use"),
                                                        "TIME_USE_PLACES": str(self.fx.home / "places")}).stdout

    def test_a_short_stop_does_not_split_a_drive(self):
        n = self.NIGHT
        self.write_spans("motion", {"start": n, "end": n + 600, "label": "in a vehicle"},
                         {"start": n + 660, "end": n + 1200, "label": "in a vehicle"},
                         {"start": n + 9000, "end": n + 9600, "label": "in a vehicle"})
        self.assertIn("motion 2", self.load())
        self.assertEqual(self.fx.q("select axis, label, known, start, end, source from time_use order by start"),
                         [("body", "in a vehicle", "measured", n, n + 1200, "motion"), ("body", "unknown", None, n + 1200, n + 9000, None),
                          ("body", "in a vehicle", "measured", n + 9000, n + 9600, "motion")])

    def test_a_night_the_tracker_measured_is_not_counted_twice(self):
        n = self.NIGHT
        self.write_spans("sleep-phone", {"start": n - 9000, "end": n + 9000, "label": "asleep"},
                         {"start": n + 86400, "end": n + 90000, "label": "asleep"})
        self.write_spans("sleep-tracker", {"start": n - 7200, "end": n + 7200, "label": "asleep"})
        self.load()
        self.assertEqual(self.fx.q("select source, known, start from time_use where label = 'asleep' order by start"),
                         [("sleep-tracker", "measured", n - 7200), ("sleep-phone", "inferred", n + 86400)])

    def test_the_day_view_cuts_at_midnight_and_holds_every_source(self):
        n = self.NIGHT
        self.write_spans("sleep-tracker", {"start": n - 7200, "end": n + 3600, "label": "asleep"})
        write_jsonl(self.fx.sd / "metrics/presence/desk/2026-10-21.jsonl", [{"minute": n // 60 + 720, "present": 30, "seen": 60}])
        write_jsonl(self.fx.sd / "metrics/input/box/2026-10-21.jsonl", [{"minute": n // 60 + 720, "afk": 15, "seen": 60}])
        self.load()
        self.assertEqual(self.fx.q("select day, axis, label, minutes from time_use_day where day >= '2026-10-20' "
                                   "and day < '2026-10-22' order by day, axis"),
                         [("2026-10-20", "body", "asleep", 120.0), ("2026-10-21", "body", "asleep", 60.0),
                          ("2026-10-21", "screen", "computer", 0.75)])
        self.assertEqual(self.fx.q("select label, detail, minutes from time_use_detail_day where day = '2026-10-21'"),
                         [("home", "desk", 0.5)])

    def test_a_workout_is_a_primary_activity_and_its_type_the_detail(self):
        self.write_spans("exercise", {"start": self.NIGHT, "end": self.NIGHT + 1800, "label": "running"})
        self.load()
        self.assertEqual(self.fx.q("select axis, label, detail, rank from time_use"), [("activity", "exercise", "running", "primary")])
        self.assertEqual(self.fx.q("select detail, minutes from time_use_detail_day"), [("running", 30.0)])

    def test_a_place_adds_up_under_the_class_the_user_gave_it(self):
        n = self.NIGHT
        self.write_spans("place", {"start": n, "end": n + 600, "label": "home"}, {"start": n + 600, "end": n + 1800, "label": "pub"},
                         {"start": n + 1800, "end": n + 2400, "label": "dock"}, {"start": n + 3000, "end": n + 3600, "label": "pub"})
        (self.fx.home / "places").write_text("Pub = social\ndock = nonsense\n")
        self.load()
        self.assertEqual(self.fx.q("select class, minutes from place_class_day order by class"),
                         [("home", 10.0), ("social", 30.0), ("unknown", 10.0)])
        self.assertEqual(self.fx.q("select minutes from time_use_day where axis = 'place' and label = 'unknown'"), [(10.0,)])

    def test_sedentary_is_the_waking_still_labels(self):
        n = self.NIGHT
        self.write_spans("motion", {"start": n, "end": n + 600, "label": "in a vehicle"}, {"start": n + 600, "end": n + 1200, "label": "walking"})
        self.write_spans("sleep-tracker", {"start": n + 1200, "end": n + 3000, "label": "asleep"})
        self.load()
        self.assertEqual(self.fx.q("select minutes from sedentary_day"), [(10.0,)])

    def test_phone_apps_load_by_category(self):
        self.write_spans("phone-apps", {"start": self.NIGHT, "secs": 900, "apps": {"chat": 3.3, "maps": 1.0}})
        self.load()
        self.assertEqual(self.fx.q("select category, minutes from phone_apps order by category"), [("chat", 3.3), ("maps", 1.0)])

    def test_no_record_is_no_error_and_a_rebuild_replaces(self):
        self.assertIn("no record", self.load())
        self.write_spans("place", {"start": self.NIGHT, "end": self.NIGHT + 60, "label": "home"}, {"start": "bad"})
        self.load()
        self.load()
        self.assertEqual(self.fx.q("select count(*) from time_use"), [(1,)])


class TypingTest(FixtureTest):
    def typing(self, sid):
        return self.fx.q("select prompts, chars, words, pasted_chars, cwd, first_ts, last_ts "
                         "from typing where session_id=?", sid)[0]

    def test_only_what_the_user_wrote_counts(self):
        self.build("--quiet")
        prompts, chars, words, pasted, cwd, first, last = self.typing("sess-typed-1")
        # two plain prompts, one slash command and the prompt with a paste in it
        self.assertEqual(prompts, 4)
        self.assertEqual(cwd, "/fixture/cwd")
        self.assertEqual(first, "2026-10-01T10:00:00Z")
        self.assertEqual(last, "2026-10-01T10:50:00Z")

    def test_a_typed_slash_command_counts_as_a_touch_of_its_name(self):
        self.build("--quiet")
        _, chars, words, _, _, _, _ = self.typing("sess-typed-1")
        plain = len("first typed prompt here") + len("second typed prompt") + len("/fixture-cmd")
        paste_rest = len("pasted  tail words")
        self.assertEqual(chars, plain + paste_rest)
        self.assertEqual(words, 4 + 3 + 1 + 3)

    def test_pasted_blocks_are_counted_apart_from_typing(self):
        self.build("--quiet")
        _, _, _, pasted, _, _, _ = self.typing("sess-typed-1")
        self.assertEqual(pasted, len("<pasted_content size=9>0123456789</pasted_content>"))

    def test_a_prompt_opening_with_a_paste_block_is_typed_but_a_tag_is_not(self):
        block = "<pasted_content size=9>0123456789</pasted_content>"
        lines = [
            transcript_line(block + " why does this fail", "2026-10-03T09:00:00Z", session="sess-paste-3"),
            transcript_line("  " + block + "\n" + block + "\nand this", "2026-10-03T09:01:00Z", session="sess-paste-3"),
            transcript_line(block + "<system-reminder>machine</system-reminder>", "2026-10-03T09:02:00Z",
                            session="sess-paste-3"),
            transcript_line("<system-reminder>machine</system-reminder>", "2026-10-03T09:03:00Z",
                            session="sess-paste-3"),
        ]
        (self.fx.projects / "-fixture-cwd" / "sess-paste-3.jsonl").write_text("\n".join(lines) + "\n")
        self.build("--quiet")
        prompts, chars, words, pasted, _, _, _ = self.typing("sess-paste-3")
        self.assertEqual(prompts, 2)
        self.assertEqual(pasted, 3 * len(block))
        self.assertEqual(chars, len(" why does this fail") + len("  \n\nand this"))
        self.assertEqual(words, 4 + 2)

    def test_headless_machine_prompts_leave_zero_typed(self):
        self.build("--quiet")
        self.assertEqual(self.typing("sess-headless-2")[:4], (0, 0, 0, 0))

    def test_injected_prefixes_are_machine_text(self):
        for text in ("<system-reminder>x", "  <anything-else>x", "Another Claude session sent a message: x",
                     "Stop hook feedback: x", "Review this change for security vulnerabilities x",
                     "You previously flagged these candidate vulnerabilities x"):
            self.assertTrue(mdb.INJECTED.match(text), text)
        for text in ("fix the <b> tag", "please review this change", "Stop the hook feedback loop"):
            self.assertFalse(mdb.INJECTED.match(text), text)

    def test_scan_is_incremental_and_rescan_forces_every_transcript(self):
        r = self.build()
        self.assertIn("2 of 2 transcripts rescanned", r.stdout)
        self.assertIn("0 of 2 transcripts rescanned", self.build().stdout)
        path = self.fx.projects / "-fixture-cwd" / "sess-typed-1.jsonl"
        with open(path, "a") as f:
            f.write(transcript_line("a late prompt", "2026-10-01T11:00:00Z") + "\n")
        self.assertIn("1 of 2 transcripts rescanned", self.build().stdout)
        self.assertEqual(self.typing("sess-typed-1")[0], 5)
        self.assertIn("2 of 2 transcripts rescanned", self.build("--rescan-typing").stdout)

    def test_each_typed_prompt_has_a_timed_row_that_sums_to_the_transcript(self):
        self.build("--quiet")
        rows = self.fx.q("select ts, words, chars, pasted_chars from typed_prompts "
                         "where session_id='sess-typed-1' order by ts")
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0][0], "2026-10-01T10:00:00Z")
        self.assertEqual(rows[-1][0], "2026-10-01T10:50:00Z")
        _, chars, words, pasted, _, _, _ = self.typing("sess-typed-1")
        self.assertEqual((sum(r[1] for r in rows), sum(r[2] for r in rows), sum(r[3] for r in rows)),
                         (words, chars, pasted))

    def test_sent_prompts_hold_what_a_person_sent_even_mid_turn(self):
        human, ts = {"kind": "human"}, "2026-10-05T10:0%d:00Z"
        rows = [{"type": "user", "origin": human, "timestamp": ts % 0, "message": {"role": "user", "content": "<system-reminder>x</system-reminder>hi"}},
                {"type": "user", "promptSource": "sdk", "timestamp": ts % 1, "message": {"role": "user", "content": "an agent wrote this"}},
                {"type": "attachment", "timestamp": ts % 2, "attachment": {"type": "queued_command", "origin": human, "prompt": "wait"}},
                {"type": "attachment", "timestamp": ts % 3, "attachment": {"type": "queued_command", "origin": {"kind": "peer"}, "prompt": "x"}},
                {"type": "user", "origin": human, "isSidechain": True, "timestamp": ts % 4, "message": {"role": "user", "content": "x"}}]
        t = self.fx.projects / "-fixture-cwd" / "sent.jsonl"
        t.write_text("".join(json.dumps({"sessionId": "sess-sent", **r}, separators=(",", ":")) + "\n" for r in rows))
        for _ in range(2):  # a rescan replaces the rows
            self.build("--quiet", "--rescan-typing")
            self.assertEqual(self.fx.q("select line, ts from sent_prompts where session_id='sess-sent' order by line"), [(0, ts % 0), (2, ts % 2)])

    def test_a_compaction_summary_and_harness_notes_are_not_typed(self):
        t = self.fx.projects / "-fixture-cwd" / "compacted.jsonl"
        lines = [transcript_line("really typed", "2026-10-05T10:00:00Z", session="sess-compacted")]
        for flag in ("isMeta", "isCompactSummary"):
            row = json.loads(transcript_line("a machine wrote this", "2026-10-05T10:01:00Z", session="sess-compacted"))
            lines.append(json.dumps({**row, flag: True}, separators=(",", ":")))
        t.write_text("\n".join(lines) + "\n")
        self.build("--quiet")
        self.assertEqual(self.typing("sess-compacted")[:3], (1, 12, 2))

    def test_machine_prompts_leave_no_timed_rows(self):
        self.build("--quiet")
        self.assertEqual(self.fx.q("select count(*) from typed_prompts where session_id='sess-headless-2'"), [(0,)])

    def test_a_rescan_replaces_timed_rows_and_never_duplicates_them(self):
        self.build("--quiet")
        before = self.fx.q("select count(*) from typed_prompts")
        self.build("--quiet", "--rescan-typing")
        self.assertEqual(self.fx.q("select count(*) from typed_prompts"), before)
        path = self.fx.projects / "-fixture-cwd" / "sess-typed-1.jsonl"
        with open(path, "a") as f:
            f.write(transcript_line("a late prompt", "2026-10-01T11:00:00Z") + "\n")
        self.build("--quiet")
        self.assertEqual(self.fx.q("select count(*) from typed_prompts where session_id='sess-typed-1'"), [(5,)])

    def test_a_prompt_with_no_timestamp_keeps_a_null_ts_row_so_the_sums_hold(self):
        t = self.fx.projects / "-fixture-cwd" / "untimed.jsonl"
        t.write_text(transcript_line("one untimed prompt", None, session="sess-untimed") + "\n")
        self.build("--quiet")
        self.assertEqual(self.fx.q("select ts, words, chars from typed_prompts where session_id='sess-untimed'"),
                         [(None, 3, 18)])
        self.assertEqual(self.fx.q("select words, chars from typing where session_id='sess-untimed'"), [(3, 18)])

    def test_a_database_counted_under_an_older_rule_is_recounted_once(self):
        self.build("--quiet")
        cx = sqlite3.connect(self.fx.db)
        cx.execute("pragma user_version = 0")
        cx.execute("update typing set words = 999")
        cx.commit()
        cx.close()
        self.assertIn("2 of 2 transcripts rescanned", self.build().stdout)
        self.assertEqual(self.fx.q("select count(*) from typing where words = 999"), [(0,)])
        self.assertIn("0 of 2 transcripts rescanned", self.build().stdout)

    def test_no_typing_on_an_old_database_leaves_the_typing_rows_alone(self):
        self.build("--quiet")
        cx = sqlite3.connect(self.fx.db)
        cx.execute("drop table typed_prompts")
        cx.commit()
        cx.close()
        self.build("--quiet", "--no-typing")
        self.assertEqual(self.fx.q("select count(*) from typing"), [(2,)])

    def test_no_typing_skips_the_scan(self):
        r = self.build("--no-typing")
        self.assertNotIn("typing", r.stdout)
        self.assertEqual(self.fx.q("select count(*) from typing"), [(0,)])


class SdkSessionsTest(FixtureTest):
    def transcript(self, name, entry, prompt, day="2026-10-05"):
        rows = [{"type": "queue-operation", "timestamp": f"{day}T01:00:00Z"},
                {"type": "user", "entrypoint": entry, "cwd": "/w", "timestamp": f"{day}T01:00:01Z",
                 "message": {"role": "user", "content": prompt}}]
        p = self.fx.projects / "-fixture-cwd" / f"{name}.jsonl"
        p.write_text("".join(json.dumps(r) + "\n" for r in rows))
        return p

    def test_only_sdk_sessions_count_grouped_by_what_started_them(self):
        self.transcript("a", "sdk-cli", "Grade answer 1.\nmore")
        self.transcript("b", "sdk-cli", "Grade answer 22.\nother")
        self.transcript("c", "sdk-cli", "<command-message>x</command-message> <command-name>/x</command-name>")
        self.transcript("d", "sdk-py", "<system-reminder>\nnoise\n</system-reminder>\nReview this change")
        self.transcript("e", "claude-desktop", "typed by a person")
        sub = self.fx.projects / "-fixture-cwd" / "a" / "subagents"
        sub.mkdir(parents=True)
        self.transcript("a/subagents/agent-1", "sdk-cli", "a sub-agent's prompt")
        self.build("--quiet")
        self.assertEqual(self.fx.q("select * from sdk_starts order by entrypoint, started_by"), [
            ("2026-10-05", "sdk-cli", "/x", 1), ("2026-10-05", "sdk-cli", "Grade answer N.", 2),
            ("2026-10-05", "sdk-py", "Review this change", 1)])

    def test_a_session_outlives_its_transcript_and_is_never_counted_twice(self):
        p = self.transcript("a", "sdk-cli", "Reply with: ok")
        self.build("--quiet")
        self.build("--quiet")
        p.unlink()
        self.build("--quiet")
        self.assertEqual(self.fx.q("select session_id, started_by from sdk_sessions"), [("a", "Reply with: ok")])


class TypingCacheTest(FixtureTest):
    """The cache is keyed by transcript path: two files can carry one session id."""

    def test_two_transcripts_of_one_session_are_two_rows_and_both_stay_cached(self):
        t = self.fx.projects / "-fixture-cwd"
        (t / "resumed.jsonl").write_text(transcript_line("a resumed prompt", "2026-10-03T10:00:00Z") + "\n")
        self.assertIn("3 of 3", self.build().stdout)
        self.assertEqual(self.fx.q("select count(*), count(distinct session_id) from typing"), [(3, 2)])
        self.assertEqual(self.fx.q("select sum(prompts) from typing where session_id='sess-typed-1'"), [(5,)])
        self.assertIn("0 of 3", self.build().stdout)

    def test_a_deleted_transcript_takes_its_row_with_it(self):
        self.build("--quiet")
        (self.fx.projects / "-fixture-cwd" / "sess-headless-2.jsonl").unlink()
        self.build("--quiet")
        self.assertEqual(self.fx.q("select session_id from typing"), [("sess-typed-1",)])

    def test_a_deleted_transcript_takes_its_timed_rows_with_it(self):
        extra = self.fx.projects / "-fixture-cwd" / "resumed.jsonl"
        extra.write_text(transcript_line("a resumed prompt", "2026-10-03T10:00:00Z", session="sess-resumed") + "\n")
        self.build("--quiet")
        self.assertEqual(self.fx.q("select count(*) from typed_prompts where session_id='sess-resumed'"), [(1,)])
        extra.unlink()
        self.build("--quiet")
        self.assertEqual(self.fx.q("select count(*) from typed_prompts where session_id='sess-resumed'"), [(0,)])

    def test_a_database_from_before_timed_rows_is_rescanned_to_fill_them(self):
        self.build("--quiet")
        cx = sqlite3.connect(self.fx.db)
        cx.execute("drop table typed_prompts")
        cx.commit()
        cx.close()
        self.assertIn("2 of 2", self.build().stdout)
        self.assertEqual(self.fx.q("select count(*) from typed_prompts where session_id='sess-typed-1'"), [(4,)])

    def test_a_cache_keyed_by_session_id_is_rebuilt(self):
        self.fx.db.parent.mkdir(parents=True)
        cx = sqlite3.connect(self.fx.db)
        cx.execute("create table typing(session_id text primary key, path text, mtime real, size int, cwd text, "
                   "first_ts text, last_ts text, prompts int, chars int, words int, pasted_chars int)")
        cx.execute("insert into typing values ('old','/gone',0,0,null,null,null,1,1,1,0)")
        cx.commit()
        cx.close()
        self.assertIn("2 of 2", self.build().stdout)
        self.assertEqual(self.fx.q("select count(*) from typing where session_id='old'"), [(0,)])
        self.assertEqual(self.fx.q("select name from pragma_table_info('typing') where pk=1"), [("path",)])


class TypedArchiveTest(FixtureTest):
    """Sessions with no transcript here are counted from the typed-words archive."""

    def archive(self, sid, *texts, **extra):
        d = self.fx.sd / "transcript-archive" / "typed"
        d.mkdir(parents=True, exist_ok=True)
        rows = [{"uuid": f"{sid}-{i}", "sessionId": sid, "timestamp": f"2026-10-04T10:0{i}:00Z",
                 "cwd": "/Users/me/repo", "text": t, **extra} for i, t in enumerate(texts)]
        with open(d / f"{sid}.jsonl", "a") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)
        return d / f"{sid}.jsonl"

    def counts(self, sid):
        return self.fx.q("select sum(prompts), sum(words), count(*) from typing where session_id=?", sid)[0]

    def test_a_session_from_another_machine_is_counted(self):
        self.archive("sess-mac", "two words", "three more words")
        self.assertIn("1 sessions from the archive", self.build().stdout)
        self.assertEqual(self.counts("sess-mac"), (2, 5, 1))
        self.assertEqual(self.fx.q("select count(*) from typed_prompts where session_id='sess-mac'"), [(2,)])

    def test_a_session_with_a_transcript_here_is_never_counted_twice(self):
        self.build("--quiet")
        before = self.counts("sess-typed-1")
        self.archive("sess-typed-1", "the same prompt again")
        self.build("--quiet")
        self.assertEqual(self.counts("sess-typed-1"), before)

    def test_what_the_transcript_scan_leaves_out_is_left_out_here_too(self):
        self.archive("sess-mac", "<system-reminder>machine text</system-reminder>", "typed")
        self.archive("sess-mac", "typed while it was busy", kind="queued")
        self.archive("sess-mac", "a dialog answer", kind="dialog")
        self.build("--quiet")
        self.assertEqual(self.counts("sess-mac"), (1, 1, 1))

    def test_typed_words_the_scan_does_not_count_leave_the_session_unknown_not_headless(self):
        self.archive("sess-queued", "typed while it was busy", kind="queued")
        self.archive("sess-command", "<command-message>go</command-message>\n<command-name>/go</command-name>")
        self.build("--quiet")
        for sid in ("sess-queued", "sess-command"):
            self.assertEqual(self.fx.q("select prompts from typing where session_id=?", sid), [(None,)])
        self.assertIn("2 sessions from the archive", self.build().stdout)

    def test_a_prompt_with_an_image_counts_the_same_from_both(self):
        def blocks(content, **extra):
            row = json.loads(transcript_line(content, "2026-10-05T10:00:00Z", session="sess-image"))
            return json.dumps({**row, **extra}, separators=(",", ":")) + "\n"
        human = {"origin": {"kind": "human"}}
        t = self.fx.projects / "-fixture-cwd" / "sess-image.jsonl"
        t.write_text(blocks([{"type": "image"}, {"type": "text", "text": "look at this"}], **human)
                     + blocks([{"type": "tool_result", "content": "machine output"}], **human)
                     + blocks([{"type": "text", "text": "[Request interrupted by user]"}]))
        self.archive("sess-image", "look at this")
        self.build("--quiet")
        self.assertEqual(self.counts("sess-image"), (1, 3, 1))
        t.unlink()
        self.build("--quiet")
        self.assertEqual(self.counts("sess-image"), (1, 3, 1))

    def test_a_deleted_transcript_falls_back_to_the_archive_and_back(self):
        self.archive("sess-typed-1", "archived words")
        t = self.fx.projects / "-fixture-cwd" / "sess-typed-1.jsonl"
        text = t.read_text()
        self.build("--quiet")
        live = self.counts("sess-typed-1")
        t.unlink()
        self.build("--quiet")
        self.assertEqual(self.counts("sess-typed-1"), (1, 2, 1))
        t.write_text(text)
        self.build("--quiet")
        self.assertEqual(self.counts("sess-typed-1"), live)


class PrivacyGuardTest(FixtureTest):
    """The database holds private titles; the Stop hook commits state/ wholesale."""

    def checkout(self, ignore=None, exclude=None):
        repo = Path(self.fx.tmp.name) / "tracked"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        if ignore:
            (repo / ".gitignore").write_text(ignore)
        if exclude:
            (repo / ".git" / "info").mkdir(exist_ok=True)
            (repo / ".git" / "info" / "exclude").write_text(exclude)
        self.fx.db = repo / "state" / "dashboard" / "metrics.db"

    def test_refuses_to_write_where_git_would_track_it(self):
        self.checkout()
        r = self.fx.run("--quiet")
        self.assertEqual(r.returncode, 4)
        self.assertIn("not gitignored", r.stderr)
        self.assertFalse(self.fx.db.exists())

    def test_writes_where_gitignore_covers_it(self):
        self.checkout(ignore="state/dashboard/\n")
        self.build("--quiet")
        self.assertTrue(self.fx.db.exists())

    def test_writes_where_the_local_exclude_covers_it(self):
        self.checkout(exclude="state/dashboard/\n")
        self.build("--quiet")
        self.assertTrue(self.fx.db.exists())

    def test_no_check_outside_a_checkout(self):
        self.assertTrue(mdb.ignored_by_git(str(self.fx.db)))


class SessionPrTest(FixtureTest):
    def test_pr_create_rows_load_and_cost_splits_over_merged_prs(self):
        d = self.fx.sd / "metrics" / "gh-writes"
        d.mkdir(parents=True)
        lines = [{"session_id": "sess-typed-1", "verb": "pr create", "target": "https://github.com/acme/widgets/pull/7"},
                 {"session_id": "sess-typed-1", "verb": "pr create", "target": "https://github.com/acme/widgets/pull/8"},
                 {"session_id": "sess-typed-1", "verb": "pr create", "target": "no url"},
                 {"session_id": "sess-typed-1", "verb": "pr merge", "target": "https://github.com/acme/widgets/pull/9"}]
        (d / "sess-typed-1.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")
        self.build("--quiet")
        self.assertEqual(self.fx.q("select session_id, repo, number from session_pr order by number"),
                         [("sess-typed-1", "acme/widgets", 7), ("sess-typed-1", "acme/widgets", 8)])
        cx = sqlite3.connect(self.fx.db)
        cx.execute("insert into gh_items(repo, number, kind, merged_at) values ('acme/widgets', 7, 'pr', '2026-10-02T00:00:00Z')")
        cx.execute("insert into gh_items(repo, number, kind) values ('acme/widgets', 8, 'pr')")
        cx.commit()
        cx.close()
        # session cost 1.5 over two PRs; only #7 is merged
        self.assertEqual(self.fx.q("select repo, number, cost_usd_guess, sessions from pr_cost_guess"),
                         [("acme/widgets", 7, 0.75, 1)])


class CardCostTest(FixtureTest):
    def test_session_cost_lands_once_on_its_first_claim_and_sums_up_the_tree(self):
        items = self.fx.sd / "items"
        items.mkdir(exist_ok=True)
        def card(name, *log):
            (items / (name + ".md")).write_text("# " + name + "\n\n## Log\n" + "\n".join(log) + "\n")
        # sess-typed-1 (cost 1.5) is the driver: claims the parent, then every child
        card("parent", "2026-10-01T09:00:00Z abcd1234 status=open owner=agent",
             "2026-10-01T09:01:00Z sess-typ status=claimed", "2026-10-01T09:02:00Z abcd1234 allocation=3usd",
             "2026-10-01T09:03:00Z abcd1234 allocation=2.5usd")
        card("kid", "2026-10-01T09:00:00Z abcd1234 status=open parent=parent",
             "2026-10-01T09:05:00Z sess-typ status=claimed",
             "2026-10-01T09:05:10Z abcd1234 actual=1.25usd", "2026-10-01T09:05:20Z abcd1234 actual=unknown (no meter)",
             "2026-10-01T09:05:30Z abcd1234 actual=0.5usd", "2026-10-01T09:05:40Z abcd1234 actual=9usd (guess)")
        card("grandkid", "2026-10-01T09:00:00Z abcd1234 status=open parent=kid",
             "2026-10-01T09:06:00Z sess-typ status=claimed", "2026-10-01T09:07:00Z abcd1234 actual=unmeasured")
        self.build("--quiet")
        self.assertEqual(self.fx.q("select session8, item_id from session_card"), [("sess-typ", "parent")])
        self.assertEqual(self.fx.q("select card, own_usd, subtree_usd from card_cost where card != 'item-one' order by card"),
                         [("grandkid", 0, 0), ("kid", 0, 0), ("parent", 1.5, 1.5)])
        # a worker session of its own, on the grandchild, rolls up through two levels
        cx = sqlite3.connect(self.fx.db)
        cx.execute("insert into sessions(session_id, cost_usd) values ('wrk12345-x', 0.25)")
        cx.execute("insert into item_events(item_id, ts, session8, status) values ('grandkid', '2026-10-01T10:00:00Z', 'wrk12345', 'claimed')")
        cx.commit()
        cx.close()
        self.assertEqual(self.fx.q("select card, own_usd, subtree_usd from card_cost where card != 'item-one' order by card"),
                         [("grandkid", 0.25, 0.25), ("kid", 0, 0.25), ("parent", 1.5, 1.75)])
        self.assertEqual(self.fx.q("select card, allocation_usd, subtree_usd from batch_cost order by card"),
                         [("kid", None, 0.25), ("parent", 2.5, 1.75)])
        # appended actuals sum; the non-numeric one and the guess are skipped
        self.assertEqual(self.fx.q("select card, actual_usd from batch_cost order by card"),
                         [("kid", 1.75), ("parent", None)])


PENCIL_LOG = """# Agent decisions

### 20261005t101500z
- The fixture default stands. Undo: revert it. ([#4](https://github.com/acme/widgets/pull/4))
- read-from 20261005t101500z
- A second call in the same second. Undo: drop it.

### 20261012t080000z
- A later call. Undo: revert. (no PR, branch claude/x)
"""


class DecisionFlowTest(FixtureTest):
    def clone(self, name, log, url="https://github.com/acme/widgets.git"):
        """A clone under the fixture home whose origin/decisions holds log."""
        d = self.fx.home / name
        git = lambda *a: subprocess.run(["git", "-C", str(d), *a], check=True, capture_output=True,
                                        env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                                             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
        (d / "docs").mkdir(parents=True)
        git("init", "-q", "-b", "decisions")
        (d / "docs" / "agent_decisions.md").write_text(log)
        git("add", "docs")
        git("commit", "-q", "--no-gpg-sign", "-m", "log")
        git("update-ref", "refs/remotes/origin/decisions", "HEAD")
        git("remote", "add", "origin", url)
        return d, git

    def test_github_flag_fetches_the_decisions_branch_before_reading_it(self):
        d, git = self.clone("widgets", PENCIL_LOG.split("### 20261012")[0])
        # origin moved on: a bare repo stands in for github.com, reached through insteadOf,
        # so the origin url still names the repo and no network is touched
        bare = self.fx.home / "remotes" / "widgets.git"
        bare.parent.mkdir()
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True, capture_output=True)
        (d / "docs" / "agent_decisions.md").write_text(PENCIL_LOG)
        git("commit", "-q", "--no-gpg-sign", "-am", "later call")
        git("push", "-q", str(bare), "HEAD:refs/heads/decisions")
        git("config", "url." + str(bare) + ".insteadOf", "https://github.com/acme/widgets.git")
        later = "select count(*) from pencil where ts = '2026-10-12T08:00:00Z'"
        self.build("--quiet")
        self.assertEqual(self.fx.q(later), [(0,)])  # the clone's own origin/decisions is still the stale one
        self.build("--github", "--quiet")
        self.assertEqual(self.fx.q(later), [(1,)])
        self.assertEqual(self.fx.q("select distinct repo from pencil"), [("acme/widgets",)])

    def test_pencil_calls_come_from_each_clones_decisions_branch(self):
        self.clone("widgets", PENCIL_LOG)
        # a staler second clone of the same repo: the longer, append-only log wins
        self.clone("widgets-wt-old", PENCIL_LOG.split("### 20261012")[0])
        self.clone("no-decisions", "", url="https://example.com/other.git")
        self.build("--quiet")
        self.assertEqual(self.fx.q("select ts, repo from pencil order by ts, call"), [
            ("2026-10-05T10:15:00Z", "acme/widgets"), ("2026-10-05T10:15:00Z", "acme/widgets"),
            ("2026-10-12T08:00:00Z", "acme/widgets")])
        self.assertEqual(self.fx.q("select count(*) from pencil where call like 'read-from%'"), [(0,)])

    def test_agora_sittings_name_their_cards_and_curia_rolls_count_stamps(self):
        log = self.fx.sd / "log"
        log.mkdir()
        (log / "2026-10-09-agora-widgets.md").write_text(
            "# Agora sitting\n\n## 1788912201d654192b (a card)\nruled. Also 1788912201d654192b again, and 1788912202d654192b.\n"
            "The longer 1788912204d654192b7a62; 1788912205d654192b7a is no id.\n")
        (log / "2026-10-10-agora.md").write_text("# Agora sitting, all\n")
        (log / "2026-10-10-checkpoint.md").write_text("1788912203d654192b is not a sitting\n")
        roll = self.fx.sd / "curia" / "one" / "roll.md"
        roll.parent.mkdir(parents=True)
        roll.write_text("# Roll\n\n### 20261003t120000z\nthe user's words\n\n### 20261004t090000z\nmore\n")
        self.build("--quiet")
        self.assertEqual(self.fx.q("select day, scope from agora order by day"),
                         [("2026-10-09", "widgets"), ("2026-10-10", "all")])
        self.assertEqual(self.fx.q("select day, item_id from agora_items order by item_id"),
                         [("2026-10-09", "1788912201d654192b"), ("2026-10-09", "1788912202d654192b"),
                          ("2026-10-09", "1788912204d654192b7a62")])
        self.assertEqual(self.fx.q("select ts, curia from curia_roll order by ts"),
                         [("2026-10-03T12:00:00Z", "one"), ("2026-10-04T09:00:00Z", "one")])


class FixerTest(unittest.TestCase):
    """load_fixer over a database of its own, the GraphQL read replaced."""
    def setUp(self):
        self.cx = sqlite3.connect(":memory:")
        self.cx.executescript(mdb.SCHEMA)
        self.fa, self.asked, self.pages = mdb.fixer_audit(), [], {}
        self.fa.gh_graphql = self.fetch
        real = mdb.fixer_audit
        mdb.fixer_audit = lambda: self.fa
        self.addCleanup(setattr, mdb, "fixer_audit", real)
        self.addCleanup(self.cx.close)

    def fetch(self, repo, after, first):
        self.asked.append((repo, first))
        if repo not in self.pages:
            raise RuntimeError("HTTP 502")
        return {"data": {"rateLimit": {"cost": 3}, "repository": {"pullRequests": {
            "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": self.pages[repo]}}}}

    def repo(self, name, touched, *prs, archived=0):
        self.cx.execute("insert or replace into gh_repos values (?, '', ?, 0)", (name, archived))
        self.cx.execute("insert or replace into gh_touched values (?, ?)", (name, touched))
        self.pages[name] = list(prs)

    def pr(self, n, updated, *said, resolved=True):
        sign = "\n\n🤖 claude-fixer · claude-haiku-5-5 · low · run 9"
        return {"number": n, "updatedAt": updated, "commits": {"nodes": []}, "reviewThreads": {"nodes": [
            {"isResolved": resolved, "comments": {"nodes": [
                {"url": "f", "body": "[nit] x", "createdAt": updated, "author": None},
                {"url": f"{n}-{i}", "body": f"🤖 {s}{sign}", "createdAt": updated,
                 "author": {"login": "github-actions", "__typename": "Bot"}}]}} for i, s in enumerate(said)]}}

    def rows(self):
        return self.cx.execute("select repo, pr, outcome from fixer_threads order by repo, pr, url").fetchall()

    def test_a_changed_pull_request_is_read_again_and_its_rows_replaced(self):
        self.repo("a/one", "2026-12-02T00:00:00Z", self.pr(2, "2026-12-02T00:00:00Z", "Left for the author: x.", "Deferred: y"),
                  self.pr(1, "2026-12-01T00:00:00Z", "Fixed in abc (agent edit)."), self.pr(0, "2026-10-01T00:00:00Z", "Left for the author: old."))
        self.assertEqual(mdb.load_fixer(self.cx), (3, [], []))
        self.assertEqual(self.rows(), [("a/one", 1, "fixed"), ("a/one", 2, "failed"), ("a/one", 2, "deferred")])
        self.assertEqual(mdb.load_fixer(self.cx), (0, [], []))  # nothing changed since: not asked
        self.repo("a/one", "2026-12-03T00:00:00Z", self.pr(2, "2026-12-03T00:00:00Z", "Fixed in def (agent edit)."), self.pr(1, "2026-12-01T00:00:00Z"))
        mdb.load_fixer(self.cx)
        self.assertEqual(self.rows(), [("a/one", 1, "fixed"), ("a/one", 2, "fixed")])
        self.assertEqual(self.asked, [("a/one", 50), ("a/one", 5)])

    def test_a_deferral_whose_thread_stayed_open_is_a_failure_until_it_is_resolved(self):
        self.repo("a/one", "2026-12-02T00:00:00Z", self.pr(2, "2026-12-02T00:00:00Z", "Deferred: y", resolved=False))
        mdb.load_fixer(self.cx)
        self.assertEqual(self.rows(), [("a/one", 2, "failed")])
        self.repo("a/one", "2026-12-03T00:00:00Z", self.pr(2, "2026-12-03T00:00:00Z", "Deferred: y"))
        mdb.load_fixer(self.cx)
        self.assertEqual(self.rows(), [("a/one", 2, "deferred")])

    def test_a_failed_read_keeps_its_rows_and_is_named(self):
        self.repo("a/one", "2026-12-02T00:00:00Z", self.pr(2, "2026-12-02T00:00:00Z", "Left for the author: x."))
        mdb.load_fixer(self.cx)
        self.repo("a/one", "2026-12-04T00:00:00Z")
        del self.pages["a/one"]
        self.assertEqual(mdb.load_fixer(self.cx)[1], ["a/one"])
        self.assertEqual(self.rows(), [("a/one", 2, "failed")])
        self.assertEqual(self.cx.execute("select value from meta where key='fixer_unread'").fetchone(), ("a/one",))
        self.assertEqual(self.cx.execute("select through from fixer_read").fetchone(), ("2026-12-02T00:00:00Z",))

    def test_out_of_time_leaves_the_rest_for_the_next_run(self):
        for name in ("a/one", "a/two"):
            self.repo(name, "2026-12-02T00:00:00Z", self.pr(2, "2026-12-02T00:00:00Z", "Left for the author: x."))
        self.assertEqual(mdb.load_fixer(self.cx, seconds=-1), (0, ["a/one", "a/two"], []))
        self.assertEqual(mdb.load_fixer(self.cx)[1], [])

    def test_an_archived_repo_is_not_read(self):
        self.repo("a/old", "2026-12-02T00:00:00Z", archived=1)
        mdb.load_fixer(self.cx)
        self.assertEqual(self.asked, [])


class GithubTest(FixtureTest):
    def test_github_flag_loads_repos_issues_and_prs(self):
        r = self.build("--github")
        self.assertRegex(r.stdout, r"gh_items +4 from ")  # the item count, not another loader's
        self.assertEqual(self.fx.q("select repo, topics, archived, private from gh_repos order by repo"),
                         [("acme/old", "", 1, 1), ("acme/widgets", "project-alpha,python", 0, 0)])
        self.assertEqual(self.fx.q("select count(*) from gh_items"), [(4,)])
        self.assertEqual(self.fx.q("select kind, state, head_ref, author from gh_items "
                                   "where repo='acme/widgets' order by kind"),
                         [("issue", "OPEN", None, "someone"), ("pr", "MERGED", "claude/fixture", None)])
        self.assertEqual(len(self.fx.q("select value from meta where key='gh_refreshed_at'")), 1)

    def test_without_the_flag_gh_is_never_called_and_rows_survive(self):
        self.build("--github", "--quiet")
        # A gh that fails every call would break the build if it were invoked.
        (self.fx.bin / "gh").write_text("#!/bin/sh\nexit 9\n")
        self.build("--quiet")
        self.assertEqual(self.fx.q("select count(*) from gh_items"), [(4,)])

    def test_ci_check_artifacts_land_once_per_check_and_a_refetch_adds_none(self):
        rows = [{"ts": "2026-10-20T10:00:00Z", "what": "claude-review", "repo": "evil/x", "pr": 2, "num_turns": 7,
                 "model": "claude-sonnet-5-5", "total_cost_usd": 0.5, "outcome": "success", "usage": {"input_tokens": 3, "output_tokens": 4}},
                {"ts": "2026-10-20T10:05:00Z", "what": "claude-maxims", "pr": 2, "model": "claude-opus-5-5", "total_cost_usd": 1.5, "head_sha": "rowsha", "tier": "deep"},
                {"ts": "n/a", "what": "claude-arete", "pr": 2, "total_cost_usd": 9},  # no usable date: left out
                {"ts": "2026-10-20T10:09:00Z", "pr": 2, "model": "claude-sonnet-5-5", "total_cost_usd": 0.25}]  # no `what`: a review
        # Run 42 is acme/widgets' own; run 43 is a fork's; run 44's file is junk; run 45 is expired.
        def art(aid, rid, own=True, expired=False):
            return {"id": aid, "expired": expired, "created_at": "2026-10-20T10:10:00Z",
                    "workflow_run": {"id": rid, "head_sha": "abc123", "repository_id": 1, "head_repository_id": 1 if own else 2}}
        listing = json.dumps({"artifacts": [art(142, 42), art(143, 43, own=False), art(144, 44), art(145, 45, expired=True)]})
        zipper = self.fx.bin / "mkzip.py"
        zipper.write_text("""import io, sys, zipfile
b = io.BytesIO()
with zipfile.ZipFile(b, "w") as z:
    z.writestr("headless-run.jsonl", sys.argv[1] if sys.argv[1:] else "")
    if sys.argv[2:]: z.writestr(".claude-arete.md", sys.argv[2])
sys.stdout.buffer.write(b.getvalue())
""")
        good = "\n".join(json.dumps(r) for r in rows) + "\n"
        (self.fx.bin / "good.jsonl").write_text(good)
        gh = self.fx.bin / "gh"
        gh.rename(self.fx.bin / "gh-real")
        # The fixture's PR is made recent so the item fetch is unchanged.
        gh.write_text(f"""#!/bin/sh
case "$1" in
  api) case "$2" in
         repos/acme/widgets/actions/artifacts/144/zip) python3 {zipper} '[1, "junk"';;
         repos/acme/widgets/actions/artifacts/*/zip) python3 {zipper} "$(cat {self.fx.bin}/good.jsonl)" 'arete brief';;
         repos/acme/widgets/actions/artifacts\?*) echo '{listing}';;
         repos/*) echo '{{"artifacts": []}}';;
         *) gh-real "$@";;
       esac;;
  *) exec gh-real "$@";;
esac
""")
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
        for _ in range(2):
            self.build("--github", "--quiet")
            self.assertEqual(self.fx.q("select what, repo, run, cost_usd, head_sha, tier from ci_checks order by what"),
                             [("claude-maxims", "acme/widgets", 42, 1.5, "rowsha", "deep"),
                              ("claude-review", "acme/widgets", 42, 0.5, "abc123", None)])  # falls back to the run's  # dedupe by repo, run and check
        runs = list((self.fx.sd / "metrics" / "headless-runs").glob("*/ci-*.jsonl"))  # sharded by run id
        self.assertEqual(sorted(p.name for p in runs), ["ci-42.jsonl", "ci-43.jsonl", "ci-44.jsonl"])
        got = {p.name: [json.loads(l) for l in p.read_text().splitlines()] for p in runs}
        self.assertEqual([r["what"] for r in got["ci-42.jsonl"]], ["claude-review", "claude-maxims", "claude-arete", "claude-review"])
        self.assertEqual({r["repo"] for r in got["ci-42.jsonl"]}, {"acme/widgets"})  # the artifact cannot name its repo
        self.assertEqual(got["ci-43.jsonl"][0]["trusted"], False)
        kept = sorted(p.name for p in (self.fx.sd / "metrics" / "headless-runs").glob("*/ci-*-arete.md"))
        self.assertEqual(kept, ["ci-42-arete.md", "ci-43-arete.md"])  # an artifact carrying a report no longer crashes the harvest
        self.assertEqual((got["ci-44.jsonl"][0]["unparsed"], got["ci-44.jsonl"][0]["text"]), (True, '[1, "junk"'))

    def test_a_failing_gh_is_a_failed_build(self):
        (self.fx.bin / "gh").write_text("#!/bin/sh\necho nope >&2\nexit 9\n")
        r = self.fx.run("--quiet", github=True)
        self.assertNotEqual(r.returncode, 0)


class WorkflowCoverageTest(FixtureTest):
    CASES = {
        "action": ("      - uses: anthropics/claude-code-action@v1\n", "unpriced"),
        "base-action": ("      - uses: anthropics/claude-code-base-action@v1\n", "unpriced"),
        "cli": ("      - run: claude -p 'hi' --output-format json\n", "unpriced"),
        "cli-print": ("      - run: |\n          claude --print 'hi'\n", "unpriced"),
        "commented": ("      # - uses: anthropics/claude-code-action@v1\n      - run: echo hi # claude -p\n", "none"),
        "review-caller": ("    uses: mark-brannan/.github/.github/workflows/claude-review.yml@main\n", "priced"),
        "priced-by-action": ("      - uses: anthropics/claude-code-action@v1\n"
                             "      - uses: mark-brannan/.github/.github/actions/headless-run-cost@main\n", "priced"),
        "priced-by-upload": ("      - run: claude -p hi\n      - uses: actions/upload-artifact@v4\n"
                             "        with:\n          name: headless-run\n", "priced"),
        "priced-by-suffix": ("      - run: claude -p hi\n      - uses: actions/upload-artifact@v4\n"
                             "        with:\n          name: headless-run-${{ matrix.n }}\n", "priced"),
        "comment-only-price": ("      - uses: anthropics/claude-code-action@v1\n      # name: headless-run\n", "unpriced"),
        "plain": ("      - run: make test\n", "none"),
    }

    def test_classifier(self):
        for name, (yaml, want) in self.CASES.items():
            self.assertEqual(mdb.classify_workflow("on: push\njobs:\n  j:\n    steps:\n" + yaml), want, name)

    def test_unpriced_workflows_are_tabled_warned_and_cached_by_sha(self):
        import base64
        wf = self.fx.bin / "wf"
        wf.mkdir()
        files = {"a.yml": ("sha-a", self.CASES["action"][0]), "b.yml": ("sha-b", self.CASES["priced-by-upload"][0]),
                 "c.yml": ("sha-c", "      - run: make\n"), "notes.md": ("sha-n", "claude -p")}
        listing = [{"name": n, "path": f".github/workflows/{n}", "sha": sh,
                    "html_url": f"https://github.com/acme/widgets/blob/main/.github/workflows/{n}"}
                   for n, (sh, _) in files.items()]
        (wf / "list.json").write_text(json.dumps(listing))
        for n, (_, body) in files.items():
            (wf / n).write_text(json.dumps({"content": base64.b64encode(body.encode()).decode()}))
        gh = self.fx.bin / "gh"
        gh.rename(self.fx.bin / "gh-real")
        log = self.fx.bin / "calls.log"
        gh.write_text(f"""#!/bin/sh
case "$2" in
  repos/acme/widgets/contents/.github/workflows) echo "$2" >> {log}; cat {wf}/list.json;;
  repos/acme/widgets/contents/.github/workflows/*) echo "$2" >> {log}; cat {wf}/"$(basename "$2")";;
  repos/*) echo '{{"artifacts": []}}';;
  *) exec gh-real "$@";;
esac
""")
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
        r = self.build("--github")
        self.assertEqual(self.fx.q("select repo, path, url from unpriced_workflows"),
                         [("acme/widgets", ".github/workflows/a.yml",
                           "https://github.com/acme/widgets/blob/main/.github/workflows/a.yml")])
        self.assertIn("records no cost: acme/widgets  .github/workflows/a.yml", r.stderr)
        self.assertRegex(r.stdout, r"workflows +1 run Claude with no cost recorded \(4 calls\)")  # 1 listing + 3 yml
        self.assertEqual(len(log.read_text().split()), 4)
        # Warm: the shas are cached, so only the listing is called; the verdict is the same.
        log.unlink()
        self.build("--github")
        self.assertEqual(log.read_text().split(), ["repos/acme/widgets/contents/.github/workflows"])
        self.assertEqual(len(self.fx.q("select * from unpriced_workflows")), 1)
        # A changed file has a new sha, so it is fetched again and reclassified.
        listing[0]["sha"] = "sha-a2"
        (wf / "list.json").write_text(json.dumps(listing))
        (wf / "a.yml").write_text(json.dumps({"content": base64.b64encode(self.CASES["priced-by-action"][0].encode()).decode()}))
        self.build("--github", "--quiet")
        self.assertEqual(self.fx.q("select * from unpriced_workflows"), [])

    def test_a_failed_listing_is_reported_and_keeps_old_rows(self):
        gh = self.fx.bin / "gh"
        gh.rename(self.fx.bin / "gh-real")
        gh.write_text("""#!/bin/sh
case "$2" in
  repos/acme/widgets/contents/.github/workflows) echo "HTTP 403: rate limit" >&2; exit 1;;
  repos/*) echo '{"artifacts": []}';;
  *) exec gh-real "$@";;
esac
""")
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
        self.build("--github", "--quiet")  # create the schema
        cx = sqlite3.connect(self.fx.db)
        cx.execute("insert into unpriced_workflows values ('acme/widgets', '.github/workflows/a.yml', 'u')")
        cx.commit()
        cx.close()
        r = self.build("--github")
        self.assertEqual(len(self.fx.q("select * from unpriced_workflows")), 1)
        self.assertRegex(r.stdout, r"1 repos not checked")
        self.assertIn("workflows not checked", r.stderr)


class StateRepoTest(unittest.TestCase):
    def test_env_override_wins_when_it_is_a_git_checkout(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".git").mkdir()
            old = os.environ.get("CLAUDE_STATE_REPO")
            os.environ["CLAUDE_STATE_REPO"] = d
            try:
                self.assertEqual(mdb.state.state_dir_or_none(), os.path.join(d, "state", "global"))
            finally:
                if old is None:
                    del os.environ["CLAUDE_STATE_REPO"]
                else:
                    os.environ["CLAUDE_STATE_REPO"] = old

    def test_missing_state_repo_exits_3(self):
        absolute = ["/home/user/claude_prompts_scratch", "/workspace/claude_prompts_scratch"]
        if any(os.path.isdir(os.path.join(p, ".git")) for p in absolute):
            self.skipTest("a fallback state repo exists on this machine")
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "CLAUDE_STATE_REPO": os.path.join(home, "nope")}
            r = subprocess.run([sys.executable, str(ENGINE), "--db", os.path.join(home, "x.db")],
                               env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 3)
        self.assertIn("state repo not found", r.stderr)


class Nits(unittest.TestCase):
    def test_the_threads_and_the_counts_are_loaded(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.dict(os.environ, {"XDG_STATE_HOME": t}):
            cx = sqlite3.connect(":memory:")
            cx.executescript(mdb.SCHEMA)
            self.assertEqual(mdb.load_nits(cx, t), 0)
            row = dict.fromkeys(("repo", "url", "tag", "at", "case", "deferred_at", "why", "ended", "ended_at", "swept", "swept_at"), "x")
            mdb.jsonl.append(f"{t}/nit-sweep/nits.jsonl", {"id": 1, **row})
            for ts, waiting in (("a", {"o/r": {"open": 2, "deferred": 1}}), ("b", {})):
                mdb.jsonl.append(f"{t}/metrics/nit-sweep/counts/h/2027-01.jsonl", {"ts": ts, "waiting": waiting})
            self.assertEqual(mdb.load_nits(cx, t), 1)
            self.assertEqual(cx.execute("select ts, sum(n) from nit_counts group by ts order by ts").fetchall(), [("a", 3), ("b", 0)])
            cx.close()


if __name__ == "__main__":
    unittest.main()
