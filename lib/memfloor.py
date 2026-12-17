"""The machine's memory headroom, read before a session starts: available RAM
plus free swap, against the floor in config.json (memory.floor_gb). A launch
that would push the box into swap-thrash is refused with the numbers, never
queued; driver-start and worker-start ask refusal(), self-check prints row().
refusal() also asks dispatch_room() below, so the admission test binds at
every launch, not only where a runner asks; refusal(room=False) asks the
floor alone, for a start that replaces a session rather than adding one.

GB here is GiB: /proc/meminfo counts in kB of 1024 bytes. $CLAUDE_PROC names
a directory laid out like /proc (meminfo, pressure/memory, loadavg), for
tests and fixtures; it defaults to /proc.

dispatch_room() is the other question, asked each time a batch runner is
about to start one more worker: is there room on this box now? This box
runs out of memory long before it runs out of CPU, and its load average is
mostly tasks stalled on swap, so the test is memory first, all limits in
config.json's limits.dispatch: available RAM, swap not counted
(mem_available_floor_gb), and the share of the last minute in which every
runnable task stalled on memory, /proc/pressure/memory `full avg60`
(psi_full_avg60_ceiling, percent). The 5-minute load per core
(load5_per_core_ceiling) is a backstop for CPU, set well above what swap
stalls alone push it to. A one-minute load is never read: on a thrashing
box it swings from 3 to 97 between two starts, which made admission a coin
toss. bin/dispatch-room prints refusal(), the one launch check every
launcher shares.

What cannot be read refuses nothing: a test whose reading fails (no
/proc/meminfo or no /proc/pressure off Linux; no load average, though
loadavg() falls back to os.getloadavg() there) or whose limit is absent from
config.json is skipped, and refusal() is None when every test is skipped or
passes; no /proc/meminfo, and row() is None. Stdlib only.
"""
import os
import re

import config
from status import OK, WARN

KB_PER_GB = 1024 * 1024


def proc_dir():
    return os.environ.get("CLAUDE_PROC") or "/proc"


def meminfo(proc=None):
    """/proc/meminfo as {field: kB}, or None when unreadable."""
    try:
        with open(os.path.join(proc or proc_dir(), "meminfo"), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    out = {}
    for m in re.finditer(r"^(\w+):\s+(\d+)", text, re.M):
        out[m.group(1)] = int(m.group(2))
    return out if "MemAvailable" in out else None


def pressure(kind="some", window="avg10", proc=None):
    """One share from /proc/pressure/memory, in percent: `kind` is some or
    full, `window` avg10, avg60 or avg300. None when unreadable."""
    try:
        with open(os.path.join(proc or proc_dir(), "pressure", "memory"), encoding="utf-8") as f:
            m = re.search(r"^%s\b.*\b%s=([\d.]+)" % (kind, window), f.read(), re.M)
    except OSError:
        return None
    return float(m.group(1)) if m else None


def pressure_avg10(proc=None):
    """The `some avg10` share, self-check's pressure reading."""
    return pressure("some", "avg10", proc)


def floor_gb():
    """memory.floor_gb from config.json, or None when absent or not a number."""
    try:
        v = config.get("memory.floor_gb")
    except config.ConfigError:
        return None
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def gb(kb):
    return kb / KB_PER_GB


def check(room=True):
    """(why, line) from one reading: why a session launch is refused, or None
    when there is room or nothing could be read; line is what to print. Two
    tests, either refuses: available RAM plus free swap under memory.floor_gb
    (the box would thrash), then, with `room`, dispatch_room() (free RAM
    without swap, memory pressure, the CPU backstop), so a box already deep
    in swap is refused at launch and not only by a runner that remembers to
    ask. room=False is for a start that replaces a session (a driver's
    relay or a dead driver's successor): it adds no net load, so only the
    floor, the edge of the box falling over, refuses it."""
    info, floor = meminfo(), floor_gb()
    if info is not None and floor is not None:
        avail, swap = info["MemAvailable"], info.get("SwapFree", 0)
        if gb(avail + swap) < floor:
            why = "%.1f GB available + %.1f GB swap, under the %.1f GB floor; not starting" % (
                gb(avail), gb(swap), floor)
            return why, why
    if not room:
        return None, "room not asked: this start replaces a session"
    room, line = dispatch_room()
    return (None, line) if room else (line + "; not starting",) * 2


def refusal(room=True):
    """check()'s why: the refusal, or None."""
    return check(room)[0]


def row(proc=None, floor=None):
    """self-check's memory row: (lib/status.py status, value), or None when /proc/meminfo
    is unreadable (not Linux), so the row is left out rather than warned."""
    info = meminfo(proc)
    if info is None:
        return None
    free = info["MemAvailable"] + info.get("SwapFree", 0)
    total = info.get("MemTotal", 0) + info.get("SwapTotal", 0)
    p = pressure_avg10(proc)
    value = "%.1f GB free of %.0f GB (RAM+swap) · pressure %s" % (
        gb(free), gb(total), "%.0f%% avg10" % p if p is not None else "unread")
    floor = floor_gb() if floor is None else floor
    return (WARN if floor is not None and gb(free) < floor else OK, value)


def _limit(key):
    """A number at limits.dispatch.<key> in config.json, or None."""
    try:
        v = config.get("limits.dispatch." + key)
    except config.ConfigError:
        return None
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def loadavg(proc=None):
    """The 1-, 5- and 15-minute load averages: <proc>/loadavg, else
    os.getloadavg() when reading the real /proc; None when neither can be read."""
    try:
        with open(os.path.join(proc or proc_dir(), "loadavg"), encoding="utf-8") as f:
            return tuple(float(x) for x in f.read().split()[:3])
    except (OSError, ValueError):
        pass
    if (proc or proc_dir()) != "/proc":
        return None
    try:
        return os.getloadavg()
    except OSError:
        return None


def dispatch_room(proc=None, cores=None):
    """(room, line): room is False when available RAM is under its floor, the
    memory pressure is at or over its ceiling, or the 5-minute load per core
    is at or over its ceiling, else True; the line gives the numbers. What
    cannot be read, or has no limit in config, refuses nothing and says so."""
    cores = cores or os.cpu_count() or 1
    floor = _limit("mem_available_floor_gb")
    psi_ceiling = _limit("psi_full_avg60_ceiling")
    load_ceiling = _limit("load5_per_core_ceiling")
    info, full, loads = meminfo(proc), pressure("full", "avg60", proc), loadavg(proc)
    why, parts = [], []

    def unset(v, fmt):
        return fmt % v if v is not None else "unset"

    if info is None:
        parts.append("memory unread")
    else:
        avail = gb(info["MemAvailable"])
        if floor is not None and avail < floor:
            why.append("%.1f GB available, under the %.1f GB floor" % (avail, floor))
        else:
            parts.append("%.1f GB available (floor %s)" % (avail, unset(floor, "%.1f")))
    if full is None:
        parts.append("memory pressure unread")
    elif psi_ceiling is not None and full >= psi_ceiling:
        why.append("memory pressure %.0f%% full avg60, at or over the %.0f%% ceiling" % (full, psi_ceiling))
    else:
        parts.append("memory pressure %.0f%% full avg60 (ceiling %s)" % (full, unset(psi_ceiling, "%.0f%%")))
    if loads is None:
        parts.append("load unread")
    else:
        per = loads[1] / cores
        if load_ceiling is not None and per >= load_ceiling:
            why.append("load5 %.2f per core of %d, at or over the %.2f ceiling" % (per, cores, load_ceiling))
        else:
            parts.append("load5 %.2f per core of %d (ceiling %s)" % (per, cores, unset(load_ceiling, "%.2f")))
    if why:
        return False, "no room: " + "; ".join(why + parts)
    return True, "room: " + ", ".join(parts)
