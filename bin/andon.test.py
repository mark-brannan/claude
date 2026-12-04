#!/usr/bin/env python3
# Tests for andon. Run: python3 bin/andon.test.py
#
# What matters: a pull stops the machine by the first path that answers and
# exits 0 only when the machine itself says shutdown; a dropped call on one
# path moves on to the next; no path at all exits 1 and says to stop it by
# hand; a stop the machine does not confirm exits 2; a dry run sends no stop;
# a pull leaves the pulled mark and reset clears it. A fake Moonraker serves.
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent / "andon"


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self):
        srv = self.server
        srv.calls.append((self.command, self.path, self.headers.get("X-Api-Key")))
        if srv.need_key and self.headers.get("X-Api-Key") != "k":
            self.send_response(401); self.end_headers(); return
        if srv.drop > 0:
            srv.drop -= 1
            self.send_response(503); self.end_headers(); return
        if self.path == "/printer/emergency_stop" and self.command == "POST":
            if srv.obeys:
                srv.state = "shutdown"
            body = {"result": "ok"}
        else:
            body = {"result": {"status": {"webhooks": {"state": srv.state, "state_message": "msg\nmore"}}}}
        data = json.dumps(body).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = reply


def server(need_key=False, drop=0, obeys=True):
    s = http.server.HTTPServer(("127.0.0.1", 0), Fake)
    s.calls, s.need_key, s.drop, s.obeys, s.state = [], need_key, drop, obeys, "ready"
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


class Andon(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        Path(self.tmp, "key").write_text("K2PLUS_API_KEY=k\n")
        import socket
        sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
        self.dead = f"http://127.0.0.1:{port}"  # nothing listens: refused at once

    def run_(self, *args, direct=None, proxy=None):
        env = dict(os.environ, ANDON_STATE=self.tmp + "/state", ANDON_K2_SSH="",
                   ANDON_K2_KEYFILE=self.tmp + "/key",
                   ANDON_K2_DIRECT=direct or self.dead, ANDON_K2_PROXY=proxy or self.dead)
        return subprocess.run([sys.executable, str(TOOL), *args], env=env, capture_output=True, text=True)

    def url(self, s):
        return f"http://127.0.0.1:{s.server_address[1]}"

    def test_direct_stop_confirmed(self):
        s = server()
        r = self.run_("pull", "k2", direct=self.url(s))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("STOPPED by moonraker direct", r.stdout)
        self.assertIn(("POST", "/printer/emergency_stop", None), s.calls)
        self.assertTrue(Path(self.tmp, "state/k2").exists())

    def test_dropped_call_retried(self):
        s = server(drop=1)
        r = self.run_("pull", "k2", direct=self.url(s))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("try 1 failed", r.stderr)

    def test_falls_to_proxy_with_key(self):
        s = server(need_key=True)
        r = self.run_("pull", "k2", proxy=self.url(s))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("STOPPED by web proxy", r.stdout)

    def test_no_path(self):
        r = self.run_("pull", "k2")
        self.assertEqual(r.returncode, 1)
        self.assertIn("NOT STOPPED", r.stdout)
        self.assertFalse(Path(self.tmp, "state/k2").exists())

    def test_unconfirmed(self):
        s = server(obeys=False)
        r = self.run_("pull", "k2", direct=self.url(s))
        self.assertEqual(r.returncode, 2)
        self.assertIn("NOT CONFIRMED", r.stdout)

    def test_dry_run_sends_nothing(self):
        s = server()
        r = self.run_("pull", "k2", "--dry-run", direct=self.url(s))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("POST", [c[0] for c in s.calls])
        self.assertFalse(Path(self.tmp, "state/k2").exists())

    def test_list_and_reset(self):
        s = server()
        self.run_("pull", "k2", direct=self.url(s))
        self.assertIn("PULLED", self.run_().stdout)
        self.assertEqual(self.run_("reset", "k2").returncode, 0)
        self.assertIn("not pulled", self.run_().stdout)

    def test_unknown_cord(self):
        self.assertEqual(self.run_("pull", "nope").returncode, 64)


if __name__ == "__main__":
    unittest.main()
