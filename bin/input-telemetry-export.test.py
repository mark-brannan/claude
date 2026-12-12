#!/usr/bin/env python3
# Tests for input-telemetry-export. Run: python3 bin/input-telemetry-export.test.py
#
# Offline and synthetic: a fake ActivityWatch server and a fake OTLP collector
# on loopback ports, a throwaway cursor file. No real events, apps or titles.
#
# What matters: counts land on their 5 s bucket; spans spread across the
# buckets they touch; a title picks a category and is never sent; the bucket in
# progress is left out; the cursor moves only when the collector took the
# points; a host with no ActivityWatch exits 0 and sends nothing.
import http.server
import importlib.machinery
import importlib.util
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path

sys.dont_write_bytecode = True
ENGINE = Path(__file__).resolve().parent / "input-telemetry-export"
spec = importlib.util.spec_from_loader("ite", importlib.machinery.SourceFileLoader("ite", str(ENGINE)))
ite = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ite)

T = 1792000000 // 5 * 5  # a fixed bucket start, well in the past
def at(sec):
    return ite.ie.iso(T + sec)

SECRET = "acme/private-roadmap - Pull request · GitHub"
BUCKETS = {
    "aw-watcher-input_FixtureBox": {"hostname": "FixtureBox"},
    "aw-watcher-afk_FixtureBox": {"hostname": "FixtureBox"},
    "aw-watcher-window_FixtureBox": {"hostname": "FixtureBox"},
}
EVENTS = {
    "aw-watcher-input_FixtureBox": [
        {"timestamp": at(0), "duration": 5, "data": {"presses": 30, "clicks": 1, "deltaX": 10, "deltaY": -5, "scrollX": 0, "scrollY": -3}},
        {"timestamp": at(2), "duration": 3, "data": {"presses": 12, "clicks": 0, "deltaX": 0, "deltaY": 0, "scrollX": 0, "scrollY": 0}},
        {"timestamp": at(5), "duration": 5, "data": {"presses": 2, "clicks": 3, "deltaX": 0, "deltaY": 0, "scrollX": 0, "scrollY": 0}},
    ],
    "aw-watcher-afk_FixtureBox": [
        {"timestamp": at(0), "duration": 7, "data": {"status": "not-afk"}},
        {"timestamp": at(7), "duration": 8, "data": {"status": "afk"}},
    ],
    "aw-watcher-window_FixtureBox": [
        {"timestamp": at(0), "duration": 7, "data": {"app": "chrome.exe", "title": SECRET}},
        {"timestamp": at(7), "duration": 8, "data": {"app": "claude.exe", "title": "Claude"}},
    ],
}

class FakeAW(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/0/buckets/":
            body = BUCKETS
        else:
            body = EVENTS.get(urllib.parse.unquote(u.path.split("/")[4]), [])
        data = json.dumps(body).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(data)
    def log_message(self, *a):
        pass

def collector(status, got):
    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            got.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(status); self.end_headers()
        def log_message(self, *a):
            pass
    return H

def serve(handler):
    srv = http.server.HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"

def points(bodies):
    """{(metric, bucket_start, category or None): value} from OTLP bodies."""
    out = {}
    for b in bodies:
        for rm in b["resourceMetrics"]:
            for sm in rm["scopeMetrics"]:
                for m in sm["metrics"]:
                    for p in m["gauge"]["dataPoints"]:
                        cat = next((a["value"]["stringValue"] for a in p.get("attributes", []) if a["key"] == "category"), None)
                        out[(m["name"], int(p["timeUnixNano"]) // 10**9, cat)] = int(p["asInt"])
    return out

class Aggregate(unittest.TestCase):
    def rows(self, **kw):
        return ite.aggregate(EVENTS["aw-watcher-input_FixtureBox"], EVENTS["aw-watcher-afk_FixtureBox"],
                             EVENTS["aw-watcher-window_FixtureBox"], before=T + 100, **kw)

    def test_counts_land_on_their_bucket(self):
        r = self.rows()
        self.assertEqual((r[T]["keys"], r[T]["clicks"], r[T]["scroll"], r[T]["move"]), (42, 1, 3, 15))
        self.assertEqual((r[T + 5]["keys"], r[T + 5]["clicks"]), (2, 3))

    def test_spans_spread_across_buckets(self):
        r = self.rows()
        self.assertEqual((r[T]["afk"], r[T + 5]["afk"], r[T + 10]["afk"]), (0, 3, 5))
        self.assertEqual(r[T]["win"], {"github": 5})
        self.assertEqual(r[T + 5]["win"], {"github": 2, "claude": 3})
        self.assertEqual(r[T + 10]["win"], {"claude": 5})

    def test_the_bucket_in_progress_and_the_past_are_left_out(self):
        r = ite.aggregate(EVENTS["aw-watcher-input_FixtureBox"], [], [], before=T + 5)
        self.assertEqual(list(r), [T])
        r = ite.aggregate(EVENTS["aw-watcher-input_FixtureBox"], [], [], before=T + 100, since=T + 5)
        self.assertEqual(list(r), [T + 5])

    def test_no_input_event_means_no_count_points(self):
        r = self.rows()
        self.assertNotIn("keys", r[T + 10])
        p = points(ite.payloads(self.rows(), "h"))
        self.assertNotIn(("desk.input.keys", T + 10, None), p)
        self.assertIn(("desk.input.window", T + 10, "claude"), p)

    def test_no_afk_coverage_means_no_afk_point(self):
        r = ite.aggregate(EVENTS["aw-watcher-input_FixtureBox"], [], EVENTS["aw-watcher-window_FixtureBox"], before=T + 100)
        self.assertTrue(all("afk" not in x for x in r.values()))
        self.assertFalse([k for k in points(ite.payloads(r, "h")) if k[0] == "desk.input.afk"])

    def test_overlap_reaches_past_the_afk_watchers_backdate(self):
        self.assertGreater(ite.OVERLAP, 180)

    def test_payload_has_only_counts_and_categories(self):
        bodies = ite.payloads(self.rows(), "fixturebox")
        p = points(bodies)
        self.assertEqual(p[("desk.input.keys", T, None)], 42)
        self.assertEqual(p[("desk.input.window", T + 5, "claude")], 3)
        self.assertEqual(p[("desk.input.afk", T + 10, None)], 5)
        self.assertNotIn("private-roadmap", json.dumps(bodies))
        self.assertIn("fixturebox", json.dumps(bodies))

    def test_payloads_split_at_the_batch_size(self):
        bodies = ite.payloads(self.rows(), "h", batch=4)
        n = [len(m["gauge"]["dataPoints"]) for b in bodies for m in b["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]]
        self.assertTrue(all(x <= 4 for x in n))
        self.assertEqual(points(bodies), points(ite.payloads(self.rows(), "h")))

class Export(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.aw, cls.url = serve(FakeAW)

    @classmethod
    def tearDownClass(cls):
        cls.aw.shutdown()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cursor = Path(self.tmp.name) / "cursor"

    def tearDown(self):
        self.tmp.cleanup()

    def run_export(self, otlp, url=None):
        return subprocess.run([sys.executable, str(ENGINE), "--url", url or self.url, "--otlp", otlp,
                               "--cursor", str(self.cursor), "--days", "10000"],
                              capture_output=True, text=True, timeout=30)

    def test_sends_to_the_collector_and_moves_the_cursor(self):
        got = []
        srv, otlp = serve(collector(200, got))
        try:
            p = self.run_export(otlp)
        finally:
            srv.shutdown()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual({path for path, _ in got}, {"/v1/metrics"})
        self.assertEqual(points([b for _, b in got])[("desk.input.keys", T, None)], 42)
        self.assertGreater(int(self.cursor.read_text()), T)

    def test_a_refusing_collector_exits_1_and_keeps_the_cursor(self):
        srv, otlp = serve(collector(500, []))
        try:
            p = self.run_export(otlp)
        finally:
            srv.shutdown()
        self.assertEqual(p.returncode, 1)
        self.assertFalse(self.cursor.exists())

    def test_no_activitywatch_exits_0_and_sends_nothing(self):
        got = []
        srv, otlp = serve(collector(200, got))
        try:
            p = self.run_export(otlp, url="http://127.0.0.1:9")
        finally:
            srv.shutdown()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(got, [])
        self.assertFalse(self.cursor.exists())

if __name__ == "__main__":
    unittest.main()
