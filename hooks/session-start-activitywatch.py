#!/usr/bin/env python3
"""SessionStart: one line when this machine's ActivityWatch has stopped
recording keystrokes, away status or windows; silent while all three record.

The exporters (bin/input-export, bin/input-telemetry-export) exit 0 when no
ActivityWatch answers, since some machines have none, so nothing else says
that one stopped. Each watcher writes every few seconds, at the keys or away,
so its bucket's last_updated going QUIET_SECS old means it stopped.

Speaks only on a machine that has recorded before: for a server that does not
answer, bin/input-telemetry-export's cursor file (delete it after uninstalling
ActivityWatch); for one watcher, its bucket. Silent for the first BOOT_SECS of
uptime, while ActivityWatch is still starting; not under WSL2, whose uptime is the VM's.

One request to AW_URL (default http://localhost:5600), for bucket names and
times, never events.

CONVENIENCE: never blocks a session, always exits 0; a crash is traced to
the state repo's metrics/hook-errors/ (lib/hooktrace.py).
"""
import json
import os
import sys
import time
import urllib.request

sys.path[:0] = [os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"),
                os.path.expanduser("~/.claude/lib")]  # lib/libpath.py
sys.dont_write_bytecode = True

import when  # noqa: E402  lib/, on sys.path above

# Measured over 30 days on the Windows host: outside two real outages, the
# longest gap in any watcher's data was 5.0 min, across a restart.
QUIET_SECS = 600
BOOT_SECS = 600
# From WSL2 a port with no Windows listener times out instead of refusing;
# settings.json kills this hook at 5 s.
HTTP_SECS = 2
WATCHERS = (("input", "keystrokes"), ("afk", "away status"), ("window", "windows"))


def cursor_path():
    home = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(home, "input-telemetry-export.cursor")


def last_export(path):
    """When the exporter last delivered this machine's data, or None if it never has."""
    try:
        with open(path, encoding="utf-8") as f:
            return float(f.read())
    except (OSError, ValueError):
        return None

def buckets(url):
    """ActivityWatch's buckets by name, or None when it does not answer."""
    import http.client
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/0/buckets/", timeout=HTTP_SECS) as r:
            got = json.load(r)
    except (OSError, ValueError, http.client.HTTPException):  # URLError and timeouts are OSErrors
        return None
    return got if isinstance(got, dict) else None


def last_seen(found, kind):
    """The newest data in any of a watcher's buckets (a renamed host leaves
    its old one behind), or None when it has never recorded here."""
    times = [when.epoch_or_none(b.get("last_updated")) for name, b in found.items()
             if name.startswith(f"aw-watcher-{kind}_") and isinstance(b, dict)]
    return max((t for t in times if t is not None), default=None)


def line(found, exported, now):
    """What to say, or None."""
    if found is None:
        if exported is None or now - exported < QUIET_SECS:
            return None
        return (f"ActivityWatch: not answering, last reached {when.age(now - exported)} ago. "
                "Keystrokes and activity are not being recorded. Start ActivityWatch on this machine.")
    seen = [(label, last_seen(found, kind)) for kind, label in WATCHERS]
    quiet = [f"{label} for {when.age(now - t)}" for label, t in seen if t is not None and now - t >= QUIET_SECS]
    if not quiet:
        if exported is not None and all(t is None for _, t in seen):
            return ("ActivityWatch: answering, but none of its buckets carries a last_updated time, "
                    "so whether it records cannot be told. Check this hook against the installed version.")
        return None
    return (f"ActivityWatch: running, but no new data on {', '.join(quiet)}. "
            "Quit it from its tray or menu-bar icon, then start it again.")


def booting():
    """True in the first BOOT_SECS after boot, while ActivityWatch starts. Not
    under WSL2, whose clock starts with the first shell, not with Windows."""
    return "WSL_DISTRO_NAME" not in os.environ and time.monotonic() < BOOT_SECS


def main():
    if booting():
        return
    url = os.environ.get("AW_URL", "http://localhost:5600")
    text = line(buckets(url), last_export(cursor_path()), time.time())
    if text:
        import hookio  # lib/, on sys.path above
        hookio.emit(hookio.context("SessionStart", text, system=text))


if __name__ == "__main__":
    import lib_state  # beside this file
    lib_state.run_hook("session-start-activitywatch", "SessionStart", main)
