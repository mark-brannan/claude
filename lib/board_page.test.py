#!/usr/bin/env python3
"""Tests for lib/board_page.py. Run: python3 lib/board_page.test.py

Made-up rows and a scratch state tree; a server on a free port answers real
HTTP requests. No network beyond 127.0.0.1. Cost per push: about a second.
"""
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import board_page as bp  # noqa: E402

TS = "2026-11-01T10:00:00Z"


def row(id_, owner, brief, status="ready", repo="-", ts=TS):
    return [id_, owner, status, "", ts, repo, brief]


ROWS = [
    row("1", "human-ruling", "**Pick a widget colour**: see [the PR](https://example.com/o/r/pull/1) "
        "and [other](https://example.com/2). default: blue, as the [mock](https://x.test/m) shows; "
        "undo: repaint until: soon", repo="o/widgets", ts="2026-11-03T00:00:00Z"),
    row("2", "human-ruling", "**Rename the gadget**: no default here", repo="widgets", ts="2026-11-05T00:00:00Z"),
    row("3", "human-ruling", "**Blocked one**: **Default:** wait. Risk: low", status="blocked",
        repo="o/widgets", ts="2026-11-09T00:00:00Z"),
    row("4", "human-click", "**Click the button** est: 20 min id: 4", repo="-"),
    row("5", "human-click", "a plain brief with no bold title and an est: ~1.5 h"),
    row("6", "agent", "**agent work**", status="open"),
    row("7", "agent", "**more agent work**", status="open"),
    row("8", "agent", "**claimed agent work**", status="claimed"),
    ["short", "row"],
]


class Parse(unittest.TestCase):
    def setUp(self):
        self.cards = {c["id"]: c for c in bp.parse(ROWS)}

    def test_only_the_users_cards(self):
        self.assertEqual(set(self.cards), {"1", "2", "3", "4", "5"})

    def test_title_link_est_default(self):
        c = self.cards["1"]
        self.assertEqual(c["title"], "Pick a widget colour")
        self.assertEqual(c["link"], "https://example.com/o/r/pull/1")
        self.assertEqual(c["default"], "blue, as the mock shows")
        self.assertEqual(self.cards["4"]["est"], "20 min")
        self.assertEqual(self.cards["5"]["est"], "~1.5 h")

    def test_no_bold_title_falls_back_to_the_brief(self):
        self.assertTrue(self.cards["5"]["title"].startswith("a plain brief"))

    def test_default_absent_bolded_and_click_cards(self):
        self.assertEqual(self.cards["2"]["default"], "")
        self.assertEqual(self.cards["3"]["default"], "wait")
        self.assertEqual(self.cards["4"]["default"], "")

    def test_default_is_capped(self):
        self.assertLessEqual(len(bp.default_of("default: " + "x" * 1000)), 280)

    def test_repo_groups_merge_on_the_last_segment(self):
        self.assertEqual({self.cards[i]["group"] for i in ("1", "2", "3")}, {"widgets"})
        self.assertEqual(self.cards["4"]["group"], "global")

    def test_blocked_last_then_newest_first(self):
        order = [c["id"] for c in bp.ordered(bp.parse(ROWS)) if c["owner"] == "human-ruling"]
        self.assertEqual(order, ["2", "1", "3"])

    def test_agent_items_are_counted_never_listed(self):
        self.assertEqual(bp.agent_counts(ROWS), {"open": 2, "claimed": 1})


class Tree(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name, "global")
        files = {"curia/alpha/decided.md": "a\nb\nc\n", "curia/alpha/digest.md": "# Alpha\n",
                 "curia/beta/decided.md": "x\n", "curia/nodecided/notes.md": "n\n",
                 "research/r1.md": "# First report\nbody\n", "research/sub/r2.md": "no heading\n",
                 "research/.hidden/r3.md": "# hidden\n", "digests/d1.md": "# A digest\n",
                 "security/s1.md": "# secret title\n", "private/p.md": "# private\n",
                 "research/notes.txt": "not markdown\n"}
        for i, (rel, text) in enumerate(files.items()):
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
            os.utime(p, (1_800_000_000 + i, 1_800_000_000 + i))
        Path(self.tmp.name, "outside.md").write_text("# outside\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_curia_folders_with_decided_md(self):
        c = {x["name"]: x for x in bp.curia(self.root)}
        self.assertEqual(set(c), {"alpha", "beta"})
        self.assertEqual(c["alpha"]["decided_lines"], 3)
        self.assertEqual(c["alpha"]["digest"], "curia/alpha/digest.md")
        self.assertEqual(c["beta"]["digest"], "")
        self.assertEqual([x["name"] for x in bp.curia(self.root)], ["beta", "alpha"])

    def test_reports_newest_first_without_hidden_or_security(self):
        r = bp.reports(self.root)
        self.assertEqual([x["path"] for x in r], ["digests/d1.md", "research/sub/r2.md", "research/r1.md"])
        self.assertEqual(r[2]["title"], "First report")
        self.assertEqual(r[1]["title"], "r2")
        self.assertEqual(bp.security_count(self.root), 1)

    def test_doc_allowlist(self):
        self.assertIsNotNone(bp.doc_path(self.root, "curia/alpha/decided.md"))
        self.assertIsNotNone(bp.doc_path(self.root, "research/sub/r2.md"))
        for bad in ("security/s1.md", "private/p.md", "research/.hidden/r3.md", "research/notes.txt",
                    "../outside.md", "research/../../outside.md", "/etc/passwd", "curia", "",
                    "items/x.md", "research/missing.md", "research\\r1.md"):
            self.assertIsNone(bp.doc_path(self.root, bad), bad)

    def test_doc_refuses_a_symlink_out_of_its_folder(self):
        (self.root / "research/leak.md").symlink_to(self.root / "security/s1.md")
        (self.root / "research/away.md").symlink_to(Path(self.tmp.name, "outside.md"))
        self.assertIsNone(bp.doc_path(self.root, "research/leak.md"))
        self.assertIsNone(bp.doc_path(self.root, "research/away.md"))

    def test_a_broken_symlink_leaves_the_rest_standing(self):
        (self.root / "research/dangling.md").symlink_to(self.root / "research/missing.md")
        (self.root / "curia/alpha/dangling.md").symlink_to(self.root / "curia/alpha/missing.md")
        paths = [x["path"] for x in bp.reports(self.root)]
        self.assertIn("research/r1.md", paths)
        self.assertEqual({x["name"] for x in bp.curia(self.root)}, {"alpha", "beta"})

    def test_build_reads_the_state_repo(self):
        repo = Path(self.tmp.name, "repo")
        (repo / ".git").mkdir(parents=True)
        (repo / "state").mkdir()
        self.root.rename(repo / "state/global")
        (repo / "state/global/items").mkdir()
        rows = repo / "rows.tsv"
        rows.write_text("".join("\t".join(r) + "\n" for r in ROWS[:-1]))
        env = {"CLAUDE_STATE_REPO": str(repo), "ITEM_ROWS_FILE": str(rows), "WORK_ITEM_DIR": ""}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            snap = bp.build()
        finally:
            for k, v in old.items():
                os.environ.pop(k) if v is None else os.environ.__setitem__(k, v)
        self.assertTrue(snap["state"])
        self.assertEqual((len(snap["decisions"]), len(snap["hands"])), (3, 2))
        self.assertEqual(snap["security"], 1)
        self.assertEqual(len(snap["curia"]), 2)


class StoreTest(unittest.TestCase):
    def test_get_never_waits_for_a_rebuild(self):
        gate = threading.Event()
        n = {"builds": 0}

        def builder():
            n["builds"] += 1
            if n["builds"] > 1:
                gate.wait(5)
            return {"built_epoch": time.time(), "n": n["builds"]}
        mtime = {"v": 1}
        s = bp.Store(builder, mtime=lambda: mtime["v"], max_age=60)
        s.refresh().join()
        self.assertEqual(s.get()["n"], 1)
        mtime["v"] = 2  # the items directory changed: stale
        t0 = time.time()
        self.assertEqual(s.get()["n"], 1)  # the old snapshot, at once
        self.assertLess(time.time() - t0, 1)
        self.assertTrue(s.building)
        self.assertEqual(s.get()["n"], 1)  # no second build while one runs
        gate.set()
        for _ in range(100):
            if not s.building:
                break
            time.sleep(0.02)
        self.assertEqual(s.get()["n"], 2)
        self.assertEqual(n["builds"], 2)

    def test_age_alone_makes_it_stale(self):
        now = {"t": 1000.0}
        s = bp.Store(lambda: {"built_epoch": now["t"]}, mtime=lambda: 1, max_age=60, clock=lambda: now["t"])
        s.refresh().join()
        self.assertFalse(s._stale())
        now["t"] += 61
        self.assertTrue(s._stale())

    def test_a_failed_build_keeps_the_last_snapshot(self):
        calls = {"n": 0}

        def builder():
            calls["n"] += 1
            if calls["n"] > 1:
                raise OSError("disk gone")
            return {"built_epoch": time.time(), "decisions": [1]}
        s = bp.Store(builder, mtime=lambda: 1)
        s.refresh().join()
        s.refresh().join()
        self.assertEqual(s.snap["decisions"], [1])
        self.assertIn("disk gone", s.snap["error"])


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        (cls.root / "research").mkdir()
        (cls.root / "research/r.md").write_text("# hi\n")
        (cls.root / "security").mkdir()
        (cls.root / "security/s.md").write_text("# no\n")
        cls.gate = threading.Event()
        store = bp.Store(lambda: (cls.gate.wait(5), {"built_epoch": time.time(), "decisions": []})[1],
                         mtime=lambda: 1)
        cls.srv = bp.make_server(0, store, lambda: str(cls.root))
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.gate.set()
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def get(self, path, host=None, method="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.putrequest(method, path, skip_host=True)
        c.putheader("Host", f"localhost:{self.port}" if host is None else host)
        c.endheaders()
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, r.getheader("Content-Type"), body

    def test_host_check_refuses_other_names(self):
        for host in ("evil.example", "evil.example:8741", "localhost.evil.example", "[::1]:8741", ""):
            self.assertEqual(self.get("/", host=host)[0], 403, host)
        self.assertEqual(self.get("/", host="127.0.0.1")[0], 200)
        self.assertEqual(self.get("/")[0], 200)

    def test_snapshot_answers_while_the_first_build_runs(self):
        t0 = time.time()
        status, kind, body = self.get("/api/board.json")
        self.assertLess(time.time() - t0, 2)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["building"])

    def test_doc_route(self):
        status, kind, body = self.get("/doc?path=research/r.md")
        self.assertEqual((status, body), (200, b"# hi\n"))
        self.assertTrue(kind.startswith("text/plain"))
        self.assertEqual(self.get("/doc?path=security/s.md")[0], 404)
        self.assertEqual(self.get("/doc?path=research/../security/s.md")[0], 404)
        self.assertEqual(self.get("/doc?path=research/r%00.md")[0], 404)

    def test_get_only(self):
        self.assertNotEqual(self.get("/api/board.json", method="POST")[0], 200)
        self.assertNotEqual(self.get("/api/board.json", method="PUT")[0], 200)

    def test_health_signature(self):
        self.assertEqual(self.get(bp.HEALTH)[2], bp.SIGNATURE)
        self.assertTrue(bp.running(self.port))


class Cli(unittest.TestCase):
    def test_url_honours_the_port_env(self):
        out = subprocess.run([sys.executable, str(HERE.parent / "bin/board-page"), "url"], capture_output=True,
                             text=True, env=dict(os.environ, BOARD_PAGE_PORT="9999"), check=True).stdout
        self.assertEqual(out.strip(), "http://localhost:9999/")

    def test_ensure_then_stop(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with tempfile.TemporaryDirectory() as tmp:
            old = bp.LOG_DIR
            bp.LOG_DIR = Path(tmp)
            try:
                self.assertFalse(bp.stop(port))  # no pid file: nothing to do
                bp.ensure(port, tool=str(HERE.parent / "bin/board-page"))
                self.assertTrue(bp.running(port))
                self.assertTrue(bp.stop(port))
                self.assertFalse(bp.running(port))
                self.assertFalse((Path(tmp) / "server.pid").exists())
            finally:
                bp.LOG_DIR = old

    def test_bad_usage_exits_2(self):
        p = subprocess.run([sys.executable, str(HERE.parent / "bin/board-page"), "nope"], capture_output=True)
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
