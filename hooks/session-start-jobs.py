#!/usr/bin/env python3
"""SessionStart: one line counting what needs a hand on this machine, the
scratch directories prune-scratch will not delete (git work, or too big to
age), and the stored credentials that are broken.

  - the needs-a-hand list (lib/needs_a_hand.py, local collectors only, never
    --github: no network at session start): failed or stale jobs, lines a
    job that exited 10 printed, hook errors, state-repo rescue branches,
    clone backups. One line with the count, how many are new and the
    oldest, shown when an item is new since it was last shown, else at most
    once a day (stamped in ~/.local/state/needs-a-hand/shown.json). Running
    it also refreshes that list's first-seen store beside the stamp.
  - ~/.local/state/prune-scratch/held.json, written by bin/prune-scratch: a
    non-empty list is one line with the count and the oldest few, at most
    once a day per machine unless the count grew since it was last shown
    (stamped in ~/.local/state/prune-scratch/held-shown.json)

  - credentials, for each ~/secrets/*.sops.env (and on-demand/): a missing
    decrypted file (not for on-demand/), a `sops -d` that fails (output
    discarded unread), or a `fail` in the daily probe's
    ~/.local/state/credential-health/results. One line, every session while
    it lasts.

Reads local files, a few `git for-each-ref`s and runs `sops -d`; no network.
Silent when none has anything to say.

CONVENIENCE: never blocks a session, always exits 0; a crash is traced to
the state repo's metrics/hook-errors/ (lib/hooktrace.py).
"""
import json
import os
import sys
import time

sys.path[:0] = [os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"),
                os.path.expanduser("~/.claude/lib")]  # lib/libpath.py
sys.dont_write_bytecode = True

MAX_BYTES = 65536   # per file
OLDEST = 3          # held paths shown
QUIET_SECS = 86400  # between two showings of an unchanged list, either one
FIELD_CAP = 160     # chars per shown field: these land in every session's context
# settings.json kills this hook at 5 s, which would lose both lines untraced:
# the list gets HAND_SECS in all, each git call in it GIT_SECS.
HAND_SECS = 2.5
GIT_SECS = 1
CRED_SECS = 2  # for all the sops runs together; they run beside the list


def clean(v, cap=FIELD_CAP):
    """A field from a file as one short line: control characters become spaces."""
    text = "".join(" " if ord(c) < 32 or ord(c) == 127 else c for c in str(v))
    return text if len(text) <= cap else text[:cap - 1] + "…"


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return json.loads(f.read(MAX_BYTES))
    except (OSError, ValueError):
        return None


def hand_line(now=None, live=True):
    """The needs-a-hand line, or None when the list is empty or was shown
    within QUIET_SECS with nothing new on it since. live=False reads the
    stored list instead of running the collectors."""
    import atomic  # lib/, on sys.path above
    import needs_a_hand  # lib/
    now = time.time() if now is None else now
    items = (needs_a_hand.gather(now=now, github=False, wait=1, gt=GIT_SECS) if live
             else needs_a_hand.cached(now=now))
    if not items:
        return None
    ids = {i["id"] for i in items}
    stamp_path = os.path.join(needs_a_hand.store_dir(), "shown.json")
    stamp = read(stamp_path)
    shown = stamp.get("ids") if isinstance(stamp, dict) else None
    at = stamp.get("at") if isinstance(stamp, dict) else None
    new = ids - set(shown) if isinstance(shown, list) else ids
    if not new and isinstance(at, (int, float)) and now - at < QUIET_SECS:
        return None
    try:
        atomic.write(stamp_path, json.dumps({"at": now, "ids": sorted(ids)}) + "\n")
    except OSError:
        pass  # unstamped: shown again next session, never lost
    return needs_a_hand.headline(items, new=len(new), detail=True) + "; run `needs-a-hand`"


def bounded_hand_line():
    """hand_line, given HAND_SECS. Past that (a box under load: git calls
    across the clones stall) the stored list is read instead, with no trace:
    a slow box is no fault. On an error, None and a trace, so the held line
    still shows. The thread is a daemon, left behind when the hook exits."""
    import threading
    out = {}

    def work():
        try:
            out["line"] = hand_line()
        except Exception as e:  # noqa: BLE001 -- traced below
            out["error"] = e
    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(HAND_SECS)
    err = out.get("error")
    if t.is_alive() and not err:
        try:
            return hand_line(live=False)
        except Exception as e:  # noqa: BLE001 -- traced below
            err = e
    if err:
        import lib_state  # beside this file
        lib_state.trace_failure("session-start-jobs", "SessionStart", err, stage="needs-a-hand")
    return out.get("line")


def held_line(state):
    held = read(os.path.join(state, "prune-scratch", "held.json"))
    if not isinstance(held, list) or not held:
        return None
    stamp_path = os.path.join(state, "prune-scratch", "held-shown.json")
    stamp = read(stamp_path)
    now = time.time()
    if isinstance(stamp, dict):
        at, count = stamp.get("at"), stamp.get("count")
        if (isinstance(at, (int, float)) and isinstance(count, int)
                and now - at < QUIET_SECS and len(held) <= count):
            return None
    try:
        import atomic  # lib/, on sys.path above
        atomic.write(stamp_path, json.dumps({"at": now, "count": len(held)}) + "\n")
    except OSError:
        pass  # unstamped: shown again next session, never lost
    rows = sorted((h for h in held if isinstance(h, dict)),
                  key=lambda h: -(h.get("age_days") or 0))[:OLDEST]
    shown = "; ".join(f"{clean(h.get('path'))} ({clean(h.get('reason'))})" for h in rows)
    return (f"prune-scratch is holding {len(held)} old scratch dir(s) it will not delete "
            f"(~/.local/state/prune-scratch/held.json); oldest: {shown}")


def start_decrypts(home):
    """A `sops -d` per stored secret, all at once, their output discarded:
    (started, [(name, process or None)])."""
    import glob
    import subprocess
    root = os.path.join(home, "secrets")
    env = dict(os.environ)
    env.setdefault("SOPS_AGE_KEY_FILE", os.path.join(home, ".config", "sops", "age", "keys.txt"))
    runs = []
    for path in sorted(glob.glob(os.path.join(glob.escape(root), "*.sops.env"))
                       + glob.glob(os.path.join(glob.escape(root), "on-demand", "*.sops.env"))):
        try:
            p = subprocess.Popen(["sops", "-d", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, env=env, start_new_session=True)
        except OSError:
            p = None
        runs.append((path, p))
    return time.monotonic(), runs


def credential_line(home, decrypts):
    """The broken credentials as one line, or None. A sops still running at
    CRED_SECS is killed and not reported: a slow box is no fault."""
    import signal
    import subprocess
    started, runs = decrypts
    bad = {}
    for path, p in runs:
        name = os.path.basename(path)[:-len(".sops.env")]
        if os.path.basename(os.path.dirname(path)) != "on-demand" \
                and not os.path.isfile(os.path.join(home, ".config", "secrets", f"{name}.env")):
            bad[name] = "missing (run `yadm bootstrap`)"
        if p is None:
            bad.setdefault(name, "cannot run sops")
            continue
        try:
            if p.wait(max(0, started + CRED_SECS - time.monotonic())) != 0:
                bad[name] = "fails to decrypt"
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)  # sops and anything it started
            except OSError:
                pass  # gone in the meantime
            p.wait()
    try:
        with open(os.path.join(home, ".local", "state", "credential-health", "results"),
                  encoding="utf-8", errors="replace") as f:
            rows = [ln.split("\t") for ln in f.read(MAX_BYTES).splitlines()]
    except OSError:
        rows = []
    for row in rows:
        if len(row) >= 3 and row[1] == "fail":
            bad.setdefault(row[0], f"last probe failed ({row[2]})")
    if not bad:
        return None
    return clean("credentials: " + "; ".join(f"{n} {why}" for n, why in sorted(bad.items())), FIELD_CAP * 5)


def main():
    home = os.path.expanduser("~")
    decrypts = start_decrypts(home)
    state = os.path.join(os.path.expanduser("~"), ".local", "state")
    lines = []
    h = bounded_hand_line()
    if h:
        lines.append(h)
    h = held_line(state)
    if h:
        lines.append(h)
    h = credential_line(home, decrypts)
    if h:
        lines.append(h)
    if not lines:
        return
    text = "\n".join(lines)
    import hookio  # lib/, on sys.path above
    hookio.emit(hookio.context("SessionStart", text, system=text), ascii=False)


if __name__ == "__main__":
    import lib_state  # beside this file
    lib_state.run_hook("session-start-jobs", "SessionStart", main)
