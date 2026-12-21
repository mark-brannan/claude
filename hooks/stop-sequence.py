#!/usr/bin/env python3
"""Stop hook: run stop-continuity.py, then metrics-live.py's Stop readout.

First, input-export writes this host's new input minutes into the state repo,
and presence-export the desk radar's, so the commit stop-continuity.py makes
carries them. Each answers in well under a second; input-export exits at once
on a host with no ActivityWatch, presence-export at once with no Home
Assistant token and within two seconds off the home network. The two share one
STOP_INPUT_SECS cap: presence-export gets what input-export left of it, and is
skipped when under a second remains.

Claude Code runs every matching hook in parallel. Run as two entries, the
📦 notice computed its own "archivable" while stop-continuity.py was still
salvaging and committing, so the checkpoint and the notice could answer the
same question two ways in one Stop. In sequence there is one verdict:
stop-continuity.py writes it to the metrics record, and metrics-live.py reads
it back, refusing one older than STOP_VERDICT_SINCE, the moment this started.

Fails open, like both hooks it runs: a timeout or crash in the first still
lets the second speak, and the second then reports that no verdict came.
Only metrics-live.py's stdout is passed through; it is the one that emits
the notice and the block.
"""
import os
import signal
import subprocess
import sys
import time

HOOK_DIR = os.path.dirname(os.path.abspath(__file__))
# Inside settings.json's 330s for the entry, so the readout always gets its turn.
CONTINUITY_SECS = int(os.environ.get("STOP_CONTINUITY_SECS", "290"))
READOUT_SECS = int(os.environ.get("STOP_READOUT_SECS", "30"))
INPUT_SECS = int(os.environ.get("STOP_INPUT_SECS", "10"))


def run(argv, payload, timeout, env=None, keep_stdout=False):
    # Its own process group, killed whole on timeout: subprocess.run kills only
    # the hook, and a git push under it would outlive this hook holding the state
    # lock while the readout reports on a Stop still in flight.
    try:
        proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, env=env, start_new_session=True,
            stdout=subprocess.PIPE if keep_stdout else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return b""
    try:
        out, _ = proc.communicate(payload, timeout=timeout)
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


def main():
    payload = sys.stdin.buffer.read()
    since = str(int(time.time()))
    started = time.monotonic()
    run(["python3", os.path.join(HOOK_DIR, "..", "bin", "input-export"), "--quiet"], b"", INPUT_SECS)
    left = INPUT_SECS - (time.monotonic() - started)
    if left >= 1:
        run(["python3", os.path.join(HOOK_DIR, "..", "bin", "presence-export"), "--quiet"], b"", left)
    # The cap it is killed at, so its own git deadline ends inside it.
    run(["python3", os.path.join(HOOK_DIR, "stop-continuity.py")], payload, CONTINUITY_SECS,
        env=dict(os.environ, STOP_CONTINUITY_SECS=str(CONTINUITY_SECS)))
    env = dict(os.environ, STOP_VERDICT_SINCE=since)
    out = run(["python3", os.path.join(HOOK_DIR, "metrics-live.py"), "stop", "0", "show"],
              payload, READOUT_SECS, env=env, keep_stdout=True)
    sys.stdout.buffer.write(out or b"")
    return 0


if __name__ == "__main__":
    sys.exit(main())
