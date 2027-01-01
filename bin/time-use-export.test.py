#!/usr/bin/env python3
# Tests for time-use-export. Run: python3 bin/time-use-export.test.py
#
# Offline and synthetic: a fake Home Assistant on a loopback port, shaped like
# the real history, state and action answers, and a throwaway record. The
# places, nights and workouts are made up.
#
# What matters: each source becomes spans with the right start and end; unknown
# and unavailable are gaps; no coordinate and no app name is ever written; what
# Home Assistant has forgotten stays in the record; a corrected workout replaces
# the old one; one source that is missing costs nobody else theirs; nothing is
# written inside a git checkout; no message holds the token.
import http.server
import importlib.machinery
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path

sys.dont_write_bytecode = True
ENGINE = Path(__file__).resolve().parent / "time-use-export"
spec = importlib.util.spec_from_loader("time_use_export", importlib.machinery.SourceFileLoader("time_use_export", str(ENGINE)))
tue = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tue)

TOKEN = "fixture-token"
NOW = int(time.time())
T = NOW - 2 * 86400  # inside what Home Assistant remembers


def at(t):
    return tue.pe.iso(t)


def changes(entity, *states):
    """(offset from T, state) pairs as history's minimal_response gives them."""
    rows = [{"state": s, "last_changed": at(T + off)} for off, s in states]
    rows[0].update(entity_id=entity, attributes={})
    return rows


def world():
    """What the fake phone did, by path; a test changes its own copy."""
    return {
        "history": {
            "device_tracker.pixel": changes("device_tracker.pixel", (0, "home"), (3600, "not_home"), (5400, "Boat"),
                                            (9000, "unavailable"), (9600, "Boat"), (12000, "unknown")),
            "sensor.pixel_detected_activity": changes("sensor.pixel_detected_activity", (0, "still"), (3600, "in_vehicle"),
                                                      (4200, "tilting"), (4260, "in_vehicle"), (5400, "on_foot"),
                                                      (5700, "walking"), (6000, "still")),
            "binary_sensor.pixel_interactive": changes("binary_sensor.pixel_interactive", (100, "on"), (400, "off")),
            "sensor.pixel_sleep_segment": [{
                "entity_id": "sensor.pixel_sleep_segment", "state": "27000000", "last_changed": at(T),
                "attributes": {"start": (T - 30000) * 1000, "end": (T - 3000) * 1000, "status": "successful"}}],
        },
        "nights": [{"night": "x", "start": at(T - 29000), "end": at(T - 4000), "source": "fixture"}],
        "workouts": [{"type": "running", "start": at(T + 20000), "end": at(T + 21800), "minutes": 30}],
        "timeline": {"slot_minutes": 15, "slots": [
            {"start": at(T - 86400 * 20), "minutes": 5},
            {"start": at(T + 900), "minutes": 12.4, "apps": [
                {"package": "com.whatsapp", "name": "WhatsApp", "minutes": 3.3},
                {"package": "com.example.secret", "name": "Secret App", "minutes": 6.1}]}]},
        "status": {}, "components": ["history", "life_dashboard"],
    }


class FakeHA(http.server.BaseHTTPRequestHandler):
    world, asked = {}, []

    def answer(self, name, body):
        code = FakeHA.world["status"].get(name, 200)
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode() if code == 200 else b"no")

    def handle_any(self, body=None):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query, keep_blank_values=True)
        FakeHA.asked.append((u.path, q, body))
        if u.path.startswith("/as-page/"):
            self.send_response(200); self.end_headers(); self.wfile.write(b"<html>sign in</html>"); return
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            self.send_response(401); self.end_headers(); return
        if u.path.startswith("/api/history/period/"):
            names = q["filter_entity_id"][0].split(",")
            self.answer("history", [FakeHA.world["history"][n] for n in names if FakeHA.world["history"].get(n)])
        elif u.path == "/api/services/life_dashboard/get_sleep_nights":
            self.answer("nights", {"changed_states": [], "service_response": {"nights": FakeHA.world["nights"]}})
        elif u.path == "/api/services/life_dashboard/get_workouts":
            self.answer("workouts", {"changed_states": [], "service_response": {"workouts": FakeHA.world["workouts"]}})
        elif u.path == "/api/components":
            self.answer("components", FakeHA.world["components"])
        elif u.path == "/api/states/sensor.pixel_screen_time_timeline":
            self.answer("timeline", {"state": at(T), "attributes": FakeHA.world["timeline"]})
        else:
            self.send_response(404); self.end_headers()

    def do_GET(self):
        self.handle_any()

    def do_POST(self):
        self.handle_any(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

    def log_message(self, *a):
        pass


class Export(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.HTTPServer(("127.0.0.1", 0), FakeHA)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "time-use"
        FakeHA.world, FakeHA.asked = world(), []

    def export(self, *args, url=None, token=TOKEN, phone="pixel"):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("TIME_USE", "HA_", "HOME_ASSISTANT"))}
        env.update(PRESENCE_ENV_FILE=str(self.root / "none"), HA_TOKEN_ENV_FILE=str(self.root / "none"),
                   TIME_USE_DIR=str(self.out), HOME_ASSISTANT_TOKEN=token, TIME_USE_PHONE=phone)
        p = subprocess.run([sys.executable, str(ENGINE), "--url", url or self.url, *args],
                           capture_output=True, text=True, timeout=30, env=env)
        self.assertNotIn(TOKEN, p.stdout + p.stderr)
        return p

    def spans(self, source):
        """(start from T, end from T, label) for each span of the source."""
        f = self.out / f"{source}.jsonl"
        rows = [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []
        return [(r["start"] - T, r["end"] - T, r["label"]) for r in rows]

    def test_every_source_becomes_spans(self):
        p = self.export()
        self.assertEqual((p.returncode, p.stderr), (0, ""))
        self.assertEqual(self.spans("place"), [(0, 3600, "home"), (3600, 5400, "away"), (5400, 9000, "boat"),
                                               (9600, 12000, "boat")])
        self.assertEqual(self.spans("motion"), [(3600, 4200, "in a vehicle"), (4260, 5400, "in a vehicle"), (5400, 6000, "walking")])
        self.assertEqual(self.spans("screen"), [(100, 400, "in use")])
        self.assertEqual(self.spans("sleep-phone"), [(-30000, -3000, "asleep")])
        self.assertEqual(self.spans("sleep-tracker"), [(-29000, -4000, "asleep")])
        self.assertEqual(self.spans("exercise"), [(20000, 21800, "running")])
        self.assertEqual([json.loads(x) for x in (self.out / "phone-apps.jsonl").read_text().splitlines()],
                         [{"start": T + 900, "secs": 900, "apps": {"chat": 3.3, "other": 9.1}}])

    def test_no_coordinate_is_asked_for_and_no_app_is_named(self):
        self.export()
        tracked = [q for path, q, _ in FakeHA.asked if "device_tracker.pixel" in q.get("filter_entity_id", [""])[0]]
        self.assertTrue(tracked and all("no_attributes" in q for q in tracked))
        self.assertFalse([p for p, _, _ in FakeHA.asked if p.startswith("/api/states/device_tracker")])
        written = "".join(f.read_text() for f in self.out.iterdir())
        for private in ("Secret", "secret", "whatsapp", "latitude"):
            self.assertNotIn(private, written)

    def test_only_the_user_can_read_the_record(self):
        self.export()
        self.assertEqual({stat.S_IMODE(f.stat().st_mode) for f in [self.out, *self.out.iterdir()]}, {0o700, 0o600})

    def test_a_rerun_changes_no_span(self):
        self.export()
        before = {f.name: f.read_text() for f in self.out.glob("*.jsonl")}
        self.assertEqual(self.export().returncode, 0)
        self.assertEqual({f.name: f.read_text() for f in self.out.glob("*.jsonl")}, before)

    def test_what_home_assistant_forgot_stays(self):
        self.export()
        (self.out / "last-run.json").write_text(json.dumps({"tried": T + 12000, "covered": T + 12000}))
        FakeHA.world["history"] = {"device_tracker.pixel": changes("device_tracker.pixel", (100000, "not_home"), (101000, "home"), (102000, "unknown"))}
        self.export()
        self.assertEqual(self.spans("place")[0], (0, 3600, "home"))
        self.assertEqual(self.spans("place")[-2:], [(100000, 101000, "away"), (101000, 102000, "home")])
        self.assertEqual(self.spans("screen"), [(100, 400, "in use")])

    def test_a_state_still_going_grows_instead_of_repeating(self):
        FakeHA.world["history"]["device_tracker.pixel"] = changes("device_tracker.pixel", (0, "home"))
        self.export()
        self.export()
        self.assertEqual([(s, label) for s, _, label in self.spans("place")], [(0, "home")])

    def test_a_corrected_workout_replaces_the_old_one_and_a_deleted_one_goes(self):
        FakeHA.world["workouts"].append({"type": "yoga", "start": at(T + 40000), "end": at(T + 43000)})
        self.export()
        FakeHA.world["workouts"] = [{"type": "running", "start": at(T + 20300), "end": at(T + 21500)}]
        self.export()
        self.assertEqual(self.spans("exercise"), [(20300, 21500, "running")])

    def test_an_empty_answer_erases_nothing(self):
        self.export()
        FakeHA.world.update(workouts=[], nights=[], timeline={})
        self.assertEqual(self.export().returncode, 0)
        self.assertEqual(self.spans("exercise"), [(20000, 21800, "running")])
        self.assertEqual(self.spans("sleep-tracker"), [(-29000, -4000, "asleep")])

    def test_without_life_dashboard_the_phones_own_sensors_still_land(self):
        FakeHA.world.update(status={"nights": 400, "workouts": 400, "timeline": 404}, components=["history"])
        p = self.export()
        self.assertEqual((p.returncode, p.stderr), (0, ""))
        self.assertIn("exercise (Life Dashboard is not set up)", p.stdout)
        self.assertEqual(self.spans("sleep-phone"), [(-30000, -3000, "asleep")])

    def test_one_source_failing_is_said_and_costs_no_other(self):
        FakeHA.world["status"] = {"nights": 500}
        p = self.export()
        self.assertEqual((p.returncode, p.stderr), (1, "time-use-export: Home Assistant failed on sleep-tracker: 500\n"))
        self.assertEqual(self.spans("exercise"), [(20000, 21800, "running")])

    def test_a_request_life_dashboard_refuses_is_not_called_missing(self):
        FakeHA.world["status"] = {"workouts": 400}
        p = self.export("--quiet")
        self.assertEqual((p.returncode, p.stdout, p.stderr),
                         (1, "", "time-use-export: Home Assistant failed on exercise: 400 no\n"))
        self.assertEqual(self.spans("sleep-tracker"), [(-29000, -4000, "asleep")])

    def test_a_damaged_line_costs_only_itself(self):
        self.export()
        f = self.out / "exercise.jsonl"
        f.write_bytes(b'{"start":1,"end":2,"label":"old"}\n\xff\xfe broken\n' + f.read_bytes())
        FakeHA.world["workouts"] = []
        self.assertEqual(self.export().returncode, 0)
        self.assertEqual([label for _, _, label in self.spans("exercise")], ["old", "running"])

    def test_quiet_runs_wait_a_quarter_of_an_hour(self):
        self.export("--quiet")
        asked = len(FakeHA.asked)
        self.assertEqual(self.export("--quiet").stdout, "")
        self.assertEqual(len(FakeHA.asked), asked)
        self.export()
        self.assertGreater(len(FakeHA.asked), asked)

    def test_no_phone_named_sends_nothing(self):
        p = self.export(phone="")
        self.assertEqual((p.returncode, FakeHA.asked, self.out.exists()), (0, [], False))
        self.assertIn("no TIME_USE_PHONE", p.stdout)

    def test_no_home_assistant_or_another_device_in_its_place_exits_0(self):
        for url in ("http://127.0.0.1:9", f"{self.url}/as-page"):
            p = self.export(url=url)
            self.assertEqual((p.returncode, p.stderr), (0, ""), url)
        self.assertEqual(list(self.out.glob("*.jsonl")), [])

    def test_a_refused_token_and_a_malformed_setting_exit_1_unprinted(self):
        p = self.export(token="wrong")
        self.assertEqual((p.returncode, p.stderr), (1, f"time-use-export: Home Assistant at {self.url} answered 401\n"))
        for kw in ({"url": "192.168.0.1"}, {"url": "http://127.0.0.1:99999"}, {"token": "made-up\ntoken"}):
            p = self.export(**kw)
            self.assertEqual((p.returncode, p.stdout, p.stderr),
                             (1, "", "time-use-export: HA_URL or HOME_ASSISTANT_TOKEN is malformed\n"))

    def test_a_record_inside_a_git_checkout_is_refused(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        p = self.export()
        self.assertEqual((p.returncode, FakeHA.asked), (4, []))
        self.assertEqual(list(self.out.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
