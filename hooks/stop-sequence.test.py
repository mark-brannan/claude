#!/usr/bin/env python3
# Tests for stop-sequence.py. Run: python3 hooks/stop-sequence.test.py
#
# Cost per push: about 14 seconds (deliberate 2-3s timeouts), a step in
# CI's existing tool-tests job, so no new job and nothing drawn from the
# account's concurrent-job cap. stop-continuity.test.py runs the sequence
# against the real hooks; these cases stub both hooks to pin the sequencing
# itself: order, the STOP_VERDICT_SINCE handoff, whose stdout passes, and
# fail-open on a hung first hook.
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HOOK = Path(__file__).resolve().parent / "stop-sequence.py"


class StopSequenceTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.dir = self.root / "hooks"  # beside bin/, where the exporters are looked for
        self.dir.mkdir()
        (self.root / "bin").mkdir()
        for name in ("input-export", "presence-export", "time-use-export"):  # exit 0: no case traces into the live state repo
            (self.root / "bin" / name).write_text("")
        shutil.copy(HOOK, self.dir / "stop-sequence.py")
        self.log = self.dir / "log"

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def stub_py(self, name, body):
        (self.dir / name).write_text("import os, subprocess, sys\n" + body + "\n")

    def run_seq(self, **env):
        e = dict(os.environ, LOG=str(self.log), **env)
        return subprocess.run(
            [sys.executable, str(self.dir / "stop-sequence.py")],
            input=b'{"session_id":"s"}', capture_output=True, env=e, timeout=30,
        )

    def test_order_payload_and_stdout(self):
        self.stub_py("stop-continuity.py",
                     'open(os.environ["LOG"], "a").write("continuity " + sys.stdin.read() + "\\n")\n'
                     'print("noise")')
        self.stub_py("metrics-live.py",
                     'line = " ".join(["readout", *sys.argv[1:], "since=" + os.environ["STOP_VERDICT_SINCE"],'
                     ' sys.stdin.read()])\n'
                     'open(os.environ["LOG"], "a").write(line + "\\n")\n'
                     'print(\'{"systemMessage":"📦"}\')')
        before = int(time.time())
        r = self.run_seq()
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.decode().strip(), '{"systemMessage":"📦"}')
        lines = self.log.read_text().splitlines()
        self.assertEqual(lines[0], 'continuity {"session_id":"s"}')
        self.assertTrue(lines[1].startswith("readout stop 0 show since="))
        since = int(lines[1].split("since=")[1].split()[0])
        self.assertGreaterEqual(since, before)
        self.assertTrue(lines[1].endswith('{"session_id":"s"}'))

    def test_continuity_is_told_the_cap_it_is_killed_at(self):
        # Its git deadline ends inside this cap; one owner, so they cannot drift.
        self.stub_py("stop-continuity.py",
                     'open(os.environ["LOG"], "a").write(os.environ.get("STOP_CONTINUITY_SECS", "unset") + "\\n")')
        self.stub_py("metrics-live.py", "")
        env = {k: v for k, v in os.environ.items() if k != "STOP_CONTINUITY_SECS"}
        subprocess.run([sys.executable, str(self.dir / "stop-sequence.py")], input=b"{}",
                       env=dict(env, LOG=str(self.log)), timeout=30, check=True)
        self.assertEqual(self.log.read_text().splitlines()[0], "290")

    def test_hung_continuity_is_killed_whole_and_readout_still_runs(self):
        pidfile = self.dir / "child.pid"
        self.stub_py("stop-continuity.py",
                     'p = subprocess.Popen(["sleep", "60"])\n'
                     f'open({str(pidfile)!r}, "w").write(str(p.pid))\n'
                     'p.wait()')
        self.stub_py("metrics-live.py", 'open(os.environ["LOG"], "a").write("readout\\n")\nprint("out")')
        t0 = time.time()
        r = self.run_seq(STOP_CONTINUITY_SECS="2")
        self.assertLess(time.time() - t0, 15)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.decode().strip(), "out")
        self.assertEqual(self.log.read_text().strip(), "readout")
        child = int(pidfile.read_text())
        time.sleep(0.2)
        with self.assertRaises(ProcessLookupError):
            os.kill(child, 0)

    def test_timeout_sends_sigterm_first_so_a_separate_session_child_is_stopped(self):
        pidfile = self.dir / "child.pid"
        self.stub_py("stop-continuity.py",
                     'import signal, time\n'
                     'p = subprocess.Popen(["sleep", "60"], start_new_session=True)\n'
                     f'open({str(pidfile)!r}, "w").write(str(p.pid))\n'
                     'def bye(*a):\n'
                     '    p.kill(); os._exit(0)\n'
                     'signal.signal(signal.SIGTERM, bye)\n'
                     'time.sleep(60)')
        self.stub_py("metrics-live.py", 'print("out")')
        r = self.run_seq(STOP_CONTINUITY_SECS="2")
        self.assertEqual(r.returncode, 0)
        child = int(pidfile.read_text())
        time.sleep(0.2)
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        os.kill(child, 9)
        self.fail("the separate-session child outlived the timeout")

    def stub_exporters(self, input_secs, presence_secs):
        for name, secs in (("input-export", input_secs), ("presence-export", presence_secs)):
            self.stub_py(f"../bin/{name}",
                         "import time\n"
                         f'open(os.environ["LOG"], "a").write("{name} start\\n")\n'
                         f"time.sleep({secs})\n"
                         f'open(os.environ["LOG"], "a").write("{name} end\\n")')

    def test_presence_export_gets_only_what_input_export_left(self):
        # 2.5s fits a cap of its own (3s), not the under-2s left of a shared one.
        self.stub_exporters(1, 2.5)
        self.assertEqual(self.run_seq(STOP_INPUT_SECS="3").returncode, 0)
        self.assertEqual(self.log.read_text().splitlines(),
                         ["input-export start", "input-export end", "presence-export start"])

    def test_presence_export_is_skipped_with_under_a_second_left(self):
        self.stub_exporters(0, 0)
        self.assertEqual(self.run_seq(STOP_INPUT_SECS="1").returncode, 0)
        self.assertEqual(self.log.read_text().splitlines(), ["input-export start", "input-export end"])

    def test_time_use_export_runs_last_of_the_three(self):
        self.stub_exporters(0, 0)
        self.stub_py("../bin/time-use-export", 'open(os.environ["LOG"], "a").write(" ".join(sys.argv[1:]) + "\\n")')
        self.assertEqual(self.run_seq().returncode, 0)
        self.assertEqual(self.log.read_text().splitlines()[-2:], ["presence-export end", "--quiet"])

    def test_a_failed_export_is_traced_where_the_next_session_reads_it(self):
        shutil.copytree(HOOK.parent.parent / "lib", self.root / "lib")
        state = self.root / "state-repo"
        (state / ".git").mkdir(parents=True)
        self.stub_py("../bin/input-export", "")
        self.stub_py("../bin/presence-export",
                     'print("presence-export: Home Assistant answered 401", file=sys.stderr)\nsys.exit(1)')
        for _ in range(2):  # once a session, however many Stops
            self.assertEqual(self.run_seq(CLAUDE_STATE_REPO=str(state)).returncode, 0)
        rows = [json.loads(line) for f in (state / "state/global/metrics/hook-errors").rglob("*.jsonl")
                for line in f.read_text().splitlines()]
        self.assertEqual([(r["hook"], r["stage"], r["session_id"], r["error"]) for r in rows],
                         [("stop-sequence", "presence-export", "s",
                           "RuntimeError: exit 1: presence-export: Home Assistant answered 401")])

    def test_an_exporter_that_is_not_installed_is_not_an_error(self):
        shutil.copytree(HOOK.parent.parent / "lib", self.root / "lib")
        state = self.root / "state-repo"
        (state / ".git").mkdir(parents=True)
        for name in ("input-export", "presence-export", "time-use-export"):
            (self.root / "bin" / name).unlink()
        r = self.run_seq(CLAUDE_STATE_REPO=str(state))
        self.assertEqual((r.returncode, r.stderr), (0, b""))
        self.assertEqual(list(state.rglob("*.jsonl")), [])

    def shadow_stub(self):
        self.stub_py("friction-shadow.py",
                     f'import time\nend = time.time() + 30\nwhile not os.path.exists({str(self.dir / "go")!r}):\n'
                     '    if time.time() > end: sys.exit()\n    time.sleep(0.05)\n'
                     'open(os.environ["LOG"], "a").write(" ".join(sys.argv[1:]) + "\\n")')
        return b'{"session_id":"s","transcript_path":"/t.jsonl"}'

    def test_the_shadow_outlives_the_stop_and_holds_nothing_of_it(self):
        payload = self.shadow_stub()  # logs only once told to, after the Stop has returned
        # capture_output reads to end of file, so a child holding a pipe would be waited for
        r = subprocess.run([sys.executable, str(self.dir / "stop-sequence.py")], input=payload, capture_output=True,
                           env=dict(os.environ, LOG=str(self.log), FRICTION_SHADOW="",
                                    FRICTION_SHADOW_DIR=str(self.root / "local")), timeout=20)
        self.assertEqual((r.returncode, r.stdout), (0, b""))
        (self.dir / "go").touch()
        t0 = time.time()
        while not (self.log.exists() and self.log.read_text()) and time.time() - t0 < 10:
            time.sleep(0.1)
        self.assertEqual(self.log.read_text(), "--session s --transcript /t.jsonl\n")

    def test_the_shadow_is_not_started_when_switched_off(self):
        # In process, so "not started" is read off the call and not off a wait.
        shutil.copytree(HOOK.parent.parent / "lib", self.root / "lib")
        payload = self.shadow_stub()
        spec = importlib.util.spec_from_file_location("stop_sequence", self.dir / "stop-sequence.py")
        seq = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(seq)
        local = self.root / "local"
        local.mkdir()

        def starts(switch=""):
            env = {"FRICTION_SHADOW": switch, "FRICTION_SHADOW_DIR": str(local)}
            with mock.patch.dict(os.environ, env), mock.patch.object(seq.subprocess, "Popen") as popen:
                seq.shadow(payload)
            return popen.call_count

        self.assertEqual(starts(), 1)
        self.assertEqual(starts("off"), 0)  # its own model call
        (local / "off").touch()
        self.assertEqual(starts(), 0)

    def test_missing_hooks_fail_open(self):
        r = self.run_seq()
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, b"")


if __name__ == "__main__":
    unittest.main()
