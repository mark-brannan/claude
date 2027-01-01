#!/usr/bin/env python3
"""Tests for session-start-activitywatch.py. Run: python3 hooks/session-start-activitywatch.test.py

Silent while every watcher records, on a machine that never recorded, and just
after boot; one line when the server is gone or a watcher went quiet. A fake
ActivityWatch on a loopback port, a scratch state directory.
"""
import contextlib
import http.server
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HOOK = Path(__file__).resolve().parent / "session-start-activitywatch.py"
spec = importlib.util.spec_from_file_location("aw_hook", HOOK)
aw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(aw)

MIN = 60


class Line(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.body = b"{}"
        test = self

        class FakeAW(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200 if self.path == "/api/0/buckets/" else 404)
                self.end_headers()
                self.wfile.write(test.body)

            def log_message(self, *a):
                pass

        self.srv = http.server.HTTPServer(("127.0.0.1", 0), FakeAW)
        threading.Thread(target=self.srv.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"

    def record(self, **ages):
        """Buckets whose last data is that many seconds old; kind__host names a host."""
        out = {}
        for k, ago in ages.items():
            kind, _, host = k.partition("__")
            at = datetime.fromtimestamp(time.time() - ago, timezone.utc).isoformat()
            out[f"aw-watcher-{kind}_{host or 'Box'}"] = {"last_updated": at}
        self.body = json.dumps(out).encode()

    def exported(self, ago):
        (self.state / "input-telemetry-export.cursor").write_text(f"{int(time.time() - ago)}\n")

    def say(self, uptime=86400, down=False, wsl=False):
        out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        fail = mock.patch.object(aw.urllib.request, "urlopen", side_effect=TimeoutError) if down else contextlib.nullcontext()
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.state), "AW_URL": self.url}), \
             mock.patch.object(aw.time, "monotonic", return_value=uptime), fail, contextlib.redirect_stdout(out):
            os.environ.pop("WSL_DISTRO_NAME", None)
            if wsl:
                os.environ["WSL_DISTRO_NAME"] = "Ubuntu"
            aw.main()
        said = out.buffer.getvalue()
        return json.loads(said)["systemMessage"] if said else None

    def test_all_recording_is_silent(self):
        self.record(input=8, afk=3, window=2)
        self.exported(MIN)
        self.assertIsNone(self.say())

    def test_a_gap_as_long_as_a_restart_is_silent(self):
        self.record(input=5 * MIN, afk=5 * MIN, window=5 * MIN)
        self.assertIsNone(self.say())

    def test_one_quiet_watcher_is_named_alone(self):
        self.record(input=23 * MIN, afk=3, window=2)
        self.assertEqual(self.say(), "ActivityWatch: running, but no new data on keystrokes for 23m. "
                                     "Quit it from its tray or menu-bar icon, then start it again.")

    def test_every_quiet_watcher_is_named(self):
        self.record(input=3 * 3600, afk=3 * 3600, window=11 * MIN)
        self.assertIn("keystrokes for 3h, away status for 3h, windows for 11m.", self.say())

    def test_no_server_speaks_where_it_recorded_before(self):
        self.exported(2 * 3600)
        self.assertEqual(self.say(down=True), "ActivityWatch: not answering, last reached 2h ago. Keystrokes and "
                                              "activity are not being recorded. Start ActivityWatch on this machine.")

    def test_no_server_is_silent_where_it_never_recorded(self):
        self.assertIsNone(self.say(down=True))

    def test_no_server_is_silent_while_the_last_export_is_fresh(self):
        self.exported(5 * MIN)
        self.assertIsNone(self.say(down=True))

    def test_just_after_boot_is_silent(self):
        self.record(input=8 * 3600, afk=8 * 3600, window=8 * 3600)
        self.exported(8 * 3600)
        self.assertIsNone(self.say(uptime=4 * MIN))
        self.assertIsNone(self.say(uptime=4 * MIN, down=True))

    def test_under_wsl2_boot_is_not_silent(self):
        self.record(input=8 * 3600, afk=3, window=2)
        self.assertIn("keystrokes for 8h", self.say(uptime=4 * MIN, wsl=True))

    def test_a_watcher_never_installed_is_not_missed(self):
        self.record(afk=3, window=2)
        self.assertIsNone(self.say())

    def test_an_old_hostname_s_bucket_is_ignored(self):
        self.record(input__Old=90 * 86400, input__New=8, afk=3, window=2)
        self.assertIsNone(self.say())

    def test_garbage_is_survived(self):
        (self.state / "input-telemetry-export.cursor").write_text("soon\n")
        for body in (b"not json", b"[1]", b'{"aw-watcher-input_Box": 3}', b'{"aw-watcher-input_Box": {}}'):
            self.body = body
            self.assertIsNone(self.say(), body)

    def test_no_time_on_any_bucket_is_said_where_it_recorded_before(self):
        self.body = json.dumps({"aw-watcher-input_Box": {}, "aw-watcher-afk_Box": {}}).encode()
        self.exported(MIN)
        self.assertIn("none of its buckets carries a last_updated time", self.say())


if __name__ == "__main__":
    unittest.main()
