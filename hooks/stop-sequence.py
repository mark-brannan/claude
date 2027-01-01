#!/usr/bin/env python3
"""Stop hook: run stop-continuity.py, then metrics-live.py's Stop readout.

First, input-export writes this host's new input minutes into the state repo,
and presence-export the desk radar's, so the commit stop-continuity.py makes
carries them. Each answers in well under a second; input-export exits at once
on a host with no ActivityWatch, presence-export at once with no Home
Assistant address or token and within two seconds off the home network.
time-use-export, at most every 15 minutes, copies what the phone told Home
Assistant into a local record no commit carries. The three share one
STOP_INPUT_SECS cap: each gets what the ones before it left, and is
skipped when under a second remains. An exporter that exits non-zero is
traced to metrics/hook-errors/ (lib/hooktrace.py), once a session, which the
next SessionStart reads out; one that is not installed is skipped.

Claude Code runs every matching hook in parallel. Run as two entries, the
📦 notice computed its own "archivable" while stop-continuity.py was still
salvaging and committing, so the checkpoint and the notice could answer the
same question two ways in one Stop. In sequence there is one verdict:
stop-continuity.py writes it to the metrics record, and metrics-live.py reads
it back, refusing one older than STOP_VERDICT_SINCE, the moment this started.

Last, once the readout is out, friction-shadow.py is started and left to run
on its own: it labels the turn's prompt with a model call no Stop waits for.
What it writes rides the next Stop's commit.

Fails open, like both hooks it runs: a timeout or crash in the first still
lets the second speak, and the second then reports that no verdict came.
Only metrics-live.py's stdout is passed through; it is the one that emits
the notice and the block.
"""
import json
import os
import signal
import subprocess
import sys
import time

sys.dont_write_bytecode = True
HOOK_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"),
                os.path.expanduser("~/.claude/lib")]  # lib/libpath.py
# Inside settings.json's 330s for the entry, so the readout always gets its turn.
CONTINUITY_SECS = int(os.environ.get("STOP_CONTINUITY_SECS", "290"))
READOUT_SECS = int(os.environ.get("STOP_READOUT_SECS", "30"))
INPUT_SECS = int(os.environ.get("STOP_INPUT_SECS", "10"))


def run(argv, payload, timeout, env=None, keep_stdout=False, on_fail=None):
    # Its own process group, killed whole on timeout: subprocess.run kills only
    # the hook, and a git push under it would outlive this hook holding the state
    # lock while the readout reports on a Stop still in flight.
    try:
        proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, env=env, start_new_session=True,
            stdout=subprocess.PIPE if keep_stdout else subprocess.DEVNULL,
            stderr=subprocess.PIPE if on_fail else subprocess.DEVNULL,
        )
    except OSError:
        return b""
    try:
        out, err = proc.communicate(payload, timeout=timeout)
        if on_fail and proc.returncode:
            on_fail(proc.returncode, err.decode("utf-8", "replace").strip())
        return out or b""
    except subprocess.TimeoutExpired:
        # SIGTERM first so the hook's handler can stop its timed children, which
        # run in sessions of their own and which a group SIGKILL does not reach.
        for sig, grace in ((signal.SIGTERM, 5), (signal.SIGKILL, None)):
            try:
                os.killpg(proc.pid, sig)
            except OSError:
                pass
            try:
                proc.communicate(timeout=grace)
                break
            except subprocess.TimeoutExpired:
                continue
        return b""


def export(name, payload, timeout):
    path = os.path.join(HOOK_DIR, "..", "bin", name)
    if not os.path.exists(path):  # not installed (a cloud VM has none): nothing to export
        return

    def failed(code, err):
        # stderr's last line: the exporters print one, a crash ends on its error.
        try:
            import hooktrace
            hooktrace.trace("stop-sequence", name,
                            RuntimeError(f"exit {code}: {err.splitlines()[-1] if err else 'no stderr'}"),
                            session_of(payload), "Stop", once=True)
        except Exception as e:  # noqa: BLE001 -- the readout still has to run
            print(f"stop-sequence: {name} exit {code}, not traced: {e}", file=sys.stderr)

    run(["python3", path, "--quiet"], b"", timeout, on_fail=failed)


def session_of(payload):
    try:
        return str(json.loads(payload).get("session_id") or "")
    except (ValueError, AttributeError):
        return ""


def shadow(payload):
    path = os.path.join(HOOK_DIR, "friction-shadow.py")
    off = os.path.join(os.environ.get("FRICTION_SHADOW_DIR") or os.path.expanduser("~/.local/state/friction-shadow"), "off")
    # its own model call; a cloud VM; switched off on this machine
    if os.environ.get("FRICTION_SHADOW") == "off" or not os.path.exists(path) or os.path.exists(off):
        return
    try:
        event = json.loads(payload)
        sid, transcript = event.get("session_id"), event.get("transcript_path")
        if sid and transcript:
            subprocess.Popen(["python3", path, "--session", str(sid), "--transcript", str(transcript)],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
    except (OSError, ValueError, AttributeError) as e:
        try:
            import hooktrace
            hooktrace.trace("stop-sequence", "friction-shadow", e, session_of(payload), "Stop", once=True)
        except Exception:  # noqa: BLE001 -- nothing left to say it with
            pass


def main():
    payload = sys.stdin.buffer.read()
    since = str(int(time.time()))
    started = time.monotonic()
    for name in ("input-export", "presence-export", "time-use-export"):
        left = INPUT_SECS - (time.monotonic() - started)
        if name == "input-export" or left >= 1:
            export(name, payload, left)
    # The cap it is killed at, so its own git deadline ends inside it.
    run(["python3", os.path.join(HOOK_DIR, "stop-continuity.py")], payload, CONTINUITY_SECS,
        env=dict(os.environ, STOP_CONTINUITY_SECS=str(CONTINUITY_SECS)))
    env = dict(os.environ, STOP_VERDICT_SINCE=since)
    out = run(["python3", os.path.join(HOOK_DIR, "metrics-live.py"), "stop", "0", "show"],
              payload, READOUT_SECS, env=env, keep_stdout=True)
    sys.stdout.buffer.write(out or b"")
    sys.stdout.flush()
    shadow(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
