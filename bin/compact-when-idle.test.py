#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import tempfile

T = os.path.join(os.path.dirname(os.path.realpath(__file__)), "compact-when-idle")
fails = 0
with tempfile.TemporaryDirectory() as S:
    proc, sess, calls = (os.path.join(S, n) for n in ("proc", "sess", "calls"))
    os.makedirs(proc); os.makedirs(sess)
    fake = os.path.join(S, "schtasks")
    ENV = dict(os.environ, CLAUDE_PROC_ROOT=proc, CLAUDE_SESSIONS_DIR=sess, COMPACT_SCHTASKS=fake,
               COMPACT_DISKS=os.path.join(S, "none"), COMPACT_INTERVAL="0.05")

    def stub(rc=0):
        with open(fake, "w") as f:
            f.write(f'#!/bin/sh\necho "$1" >> {calls}\nexit {rc}\n')
        os.chmod(fake, 0o755)
        if os.path.exists(calls):
            os.remove(calls)

    def ran():
        return open(calls).read().split() if os.path.exists(calls) else []

    def session(pid, status, live=True, start="77"):
        with open(os.path.join(sess, f"{pid}.json"), "w") as f:
            json.dump({"pid": pid, "sessionId": f"s{pid}", "status": status, "cwd": "/x", "procStart": "77"}, f)
        if live:
            os.makedirs(os.path.join(proc, str(pid)), exist_ok=True)
            with open(os.path.join(proc, str(pid), "stat"), "w") as f:
                f.write(f"{pid} (a ) b) S " + "0 " * 18 + f"{start} 0 0\n")

    def run(*a, **env):
        return subprocess.run([sys.executable, T, *a], env=dict(ENV, **env), capture_output=True, text=True, timeout=20)

    def check(ok, what, r):
        global fails
        if not ok:
            fails += 1
            print(f"FAIL {what}: {r.returncode} {r.stdout}{r.stderr}")

    stub()
    session(1, "idle"); session(2, "busy", live=False)
    r = run("--check"); check(r.returncode == 0, "idle, and a dead busy session", r)
    r = run("--quiet-minutes", "0.002")
    check(r.returncode == 0 and ran() == ["/Query", "/Run"], "idle starts the task once", r)
    check("skipping the --min-gb check" in r.stderr, "says when it cannot tell the gain", r)
    for status in ("busy", "waiting", "shell", None):
        session(3, status); stub()
        r = run("--quiet-minutes", "0", "--max-hours", "0.0001")
        check(r.returncode == 4 and "/Run" not in ran(), f"{status} holds it", r)
    session(3, None, start="99")
    r = run("--check"); check(r.returncode == 0, "a record whose pid was reused", r)
    with open(os.path.join(sess, "torn.json"), "w") as f:
        f.write('{"pid": 3, "sta')
    session(3, "idle")
    r = run("--check"); check(r.returncode == 0, "a torn record is skipped", r)
    os.makedirs(os.path.join(proc, "9"))
    with open(os.path.join(proc, "9", "cmdline"), "wb") as f:
        f.write(b"python3\0/h/bin/grind-watch\0driver\0")
    r = run("--check"); check(r.returncode == 1 and "grind-watch 9" in r.stdout, "a driver's watch holds it", r)
    with open(os.path.join(proc, "9", "cmdline"), "wb") as f:
        f.write(b"python3\0/h/.local/bin/cron-jobs\0run\0state-push\0")
    r = run("--check"); check(r.returncode == 0, "a scheduled job is not somebody working", r)
    stub(); r = run("--quiet-minutes", "0", "--max-hours", "0.0001")
    check(r.returncode == 4 and "/Run" not in ran(), "but the shutdown waits for it", r)
    with open(os.path.join(proc, "9", "cmdline"), "wb") as f:
        f.write(b"git\0fsmonitor--daemon\0run\0")
    stub(); r = run("--quiet-minutes", "0", COMPACT_JOB_WAIT="0.2")
    check(r.returncode == 0 and "/Run" in ran(), "a git daemon does not block it for good", r)
    os.remove(os.path.join(proc, "9", "cmdline"))
    stub(1); r = run("--quiet-minutes", "0"); check(r.returncode == 2 and ran() == ["/Query"], "task missing", r)
    small = os.path.join(S, "small"); open(small, "w").close(); stub()
    r = run("--quiet-minutes", "0", COMPACT_DISKS=small)
    check(r.returncode == 3 and not ran(), "little to gain", r)
    big = os.path.join(S, "big"); st = os.statvfs("/")
    with open(big, "w") as f:
        f.truncate((st.f_blocks - st.f_bfree) * st.f_frsize + 160 * 2**30)
    with open(fake, "w") as f:  # the gain is gone by the time it is idle
        f.write(f'#!/bin/sh\necho "$1" >> {calls}\n[ "$1" = /Query ] && : > {big}\nexit 0\n')
    r = run("--quiet-minutes", "0", COMPACT_DISKS=big)
    check(r.returncode == 3 and ran() == ["/Query"], "the gain is measured again before the shutdown", r)
print(f"compact-when-idle: {'FAIL' if fails else 'ok'} ({fails} failure(s))")
sys.exit(1 if fails else 0)
