#!/usr/bin/env python3
# Tests for announce. Run: python3 bin/announce.test.py
#
# A local HTTP server stands in for Home Assistant; nothing is spoken.
#
# What matters: the guidelines' screen refuses what a guest must not hear and
# what is too long, and passes a plain sentence; an alarm posts one announce
# call to every configured Echo with the token as a bearer header; a nudge
# speaks only after its wait, and a cancel before then keeps it silent; HA
# down is exit 1, a refused text exit 2.
#
# Cost per push: about 5 seconds (two nudges wait ~1 s each).
import http.server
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
TOOL = Path(__file__).resolve().parent / "announce"


class FakeHA(http.server.BaseHTTPRequestHandler):
    calls = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeHA.calls.append((self.path, self.headers["Authorization"], body))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"[]")

    def log_message(self, *a):
        pass


class AnnounceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), FakeHA)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        FakeHA.calls.clear()
        self.tmp = tempfile.TemporaryDirectory()
        cfg = Path(self.tmp.name) / "config.json"
        cfg.write_text(json.dumps({"announce": {
            "ha_url": f"http://127.0.0.1:{self.server.server_port}",
            "targets": ["media_player.a", "media_player.b"]}}))
        self.env = {**os.environ, "ANNOUNCE_CONFIG": str(cfg), "HOME_ASSISTANT_TOKEN": "t0k",
                    "ANNOUNCE_STATE": str(Path(self.tmp.name) / "state")}

    def tearDown(self):
        self.run_tool("cancel", "--quiet")
        self.tmp.cleanup()

    def run_tool(self, *args, env=None):
        return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True,
                              env=env or self.env, timeout=20)

    def test_screen_refuses_what_a_guest_must_not_hear(self):
        for text in ["The password is hunter2.", "See https://example.com now.",
                     "Mail me at a@b.co please.", "Key ghp_abcdefghijklmnopqrstuvwxyz12 leaked.",
                     "Card 4111 1111 1111 1111 declined.", "Check ~/.claude/state now.",
                     "**Bold** text.", "word " * 31, "x" * 201, " "]:
            r = self.run_tool("check", text)
            self.assertEqual(r.returncode, 2, text)
            self.assertIn("not spoken", r.stderr)

    def test_screen_passes_a_plain_sentence(self):
        r = self.run_tool("check", "The printer bed is over temperature. Check the workshop now.")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok"))

    def test_alarm_posts_one_announce_to_every_target(self):
        r = self.run_tool("alarm", "Smoke reading rising in the workshop. Go look now.")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(FakeHA.calls), 1)
        path, auth, body = FakeHA.calls[0]
        self.assertEqual(path, "/api/services/notify/alexa_media")
        self.assertEqual(auth, "Bearer t0k")
        self.assertEqual(body["target"], ["media_player.a", "media_player.b"])
        self.assertEqual(body["data"], {"type": "announce"})
        self.assertTrue(body["message"].startswith("Alert from Claude. Smoke"))
        self.assertNotIn("t0k", r.stdout + r.stderr)

    def test_to_overrides_targets_and_dry_run_sends_nothing(self):
        r = self.run_tool("alarm", "Test.", "--to", "media_player.c", "--dry-run")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["target"], ["media_player.c"])
        self.assertEqual(FakeHA.calls, [])

    def test_refused_text_sends_nothing(self):
        r = self.run_tool("alarm", "The token is abc.")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(FakeHA.calls, [])

    def test_nudge_speaks_after_its_wait(self):
        r = self.run_tool("nudge", "A session is waiting on you.", "--after", "0.01")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(FakeHA.calls, [])
        deadline = time.time() + 8
        while not FakeHA.calls and time.time() < deadline:
            time.sleep(0.1)
        self.assertEqual(len(FakeHA.calls), 1)
        self.assertTrue(FakeHA.calls[0][2]["message"].startswith("Claude here. "))
        self.assertEqual(self.run_tool("pending").stdout, "")

    def test_cancel_before_the_wait_keeps_it_silent(self):
        self.run_tool("nudge", "A session is waiting on you.", "--after", "0.02")
        self.assertEqual(len(self.run_tool("pending").stdout.splitlines()), 1)
        r = self.run_tool("cancel")
        self.assertIn("cancelled 1", r.stdout)
        time.sleep(2)
        self.assertEqual(FakeHA.calls, [])

    def test_ha_down_is_exit_1(self):
        cfg = Path(self.tmp.name) / "down.json"
        with socket.socket() as sk:  # a port just freed refuses at once
            sk.bind(("127.0.0.1", 0))
            port = sk.getsockname()[1]
        cfg.write_text(json.dumps({"announce": {"ha_url": f"http://127.0.0.1:{port}", "targets": ["x"]}}))
        r = self.run_tool("alarm", "Test.", env={**self.env, "ANNOUNCE_CONFIG": str(cfg)})
        self.assertEqual(r.returncode, 1)
        self.assertIn("unreachable", r.stderr)


if __name__ == "__main__":
    unittest.main()
