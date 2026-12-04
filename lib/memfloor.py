"""The machine's memory headroom, read before a session starts: available RAM
plus free swap, against the floor in config.json (memory.floor_gb). A launch
that would push the box into swap-thrash is refused with the numbers, never
queued; driver-start and worker-start ask refusal(), self-check prints row().
refusal() also asks dispatch_room() below, so the RAM-only floor and the load
ceiling bind at every launch, not only where a runner asks.

GB here is GiB: /proc/meminfo counts in kB of 1024 bytes. $CLAUDE_PROC names
a directory laid out like /proc (meminfo, pressure/memory), for tests and
fixtures; it defaults to /proc.

dispatch_room() is the other question, asked each time a batch runner is
about to start one more worker or grind: is there room on this box now?
Available RAM alone (no swap: a box already swapping has no room) against
limits.dispatch.mem_available_floor_gb, and the 1-minute load per core
against limits.dispatch.load_per_core_ceiling. bin/dispatch-room prints
refusal(), the one launch check every launcher shares.

What cannot be read refuses nothing: a test whose reading fails (no
/proc/meminfo off Linux; no load average, though load1() falls back to
os.getloadavg() there) or whose limit is absent from config.json is
skipped, and refusal() is None when every test is skipped or passes; no
/proc/meminfo, and row() is None. Stdlib only.
"""
import os
import re

import config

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


def pressure_avg10(proc=None):
    """The `some avg10` share from /proc/pressure/memory, in percent, or None."""
    try:
        with open(os.path.join(proc or proc_dir(), "pressure", "memory"), encoding="utf-8") as f:
            m = re.search(r"^some\b.*\bavg10=([\d.]+)", f.read(), re.M)
    except OSError:
        return None
    return float(m.group(1)) if m else None


def floor_gb():
    """memory.floor_gb from config.json, or None when absent or not a number."""
    try:
        v = config.get("memory.floor_gb")
    except config.ConfigError:
        return None
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def gb(kb):
    return kb / KB_PER_GB


def check():
    """(why, line) from one reading: why a session launch is refused, or None
    when there is room or nothing could be read; line is what to print. Two
    tests, either refuses: available RAM plus free swap under memory.floor_gb
    (the box would thrash), then dispatch_room() (free RAM without swap, and
    load per core), so a box already deep in swap is refused at launch and
    not only by a runner that remembers to ask."""
    info, floor = meminfo(), floor_gb()
    if info is not None and floor is not None:
        avail, swap = info["MemAvailable"], info.get("SwapFree", 0)
        if gb(avail + swap) < floor:
            why = "%.1f GB available + %.1f GB swap, under the %.1f GB floor; not starting" % (
                gb(avail), gb(swap), floor)
            return why, why
    room, line = dispatch_room()
    return (None, line) if room else (line + "; not starting",) * 2


def refusal():
    """check()'s why: the refusal, or None."""
    return check()[0]


def row(proc=None, floor=None):
    """self-check's memory row: (status, value), or None when /proc/meminfo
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
    return ("warn" if floor is not None and gb(free) < floor else "ok", value)


def _limit(key):
    """A number at limits.dispatch.<key> in config.json, or None."""
    try:
        v = config.get("limits.dispatch." + key)
    except config.ConfigError:
        return None
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def load1(proc=None):
    """The 1-minute load average: <proc>/loadavg, else os.getloadavg() when
    reading the real /proc; None when neither can be read."""
    try:
        with open(os.path.join(proc or proc_dir(), "loadavg"), encoding="utf-8") as f:
            return float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        pass
    if (proc or proc_dir()) != "/proc":
        return None
    try:
        return os.getloadavg()[0]
    except OSError:
        return None


def dispatch_room(proc=None, cores=None):
    """(room, line): room is False when available RAM is under the floor or
    the load per core is at or over the ceiling, else True; the line gives
    the numbers. What cannot be read, or has no limit in config, refuses
    nothing and says so."""
    cores = cores or os.cpu_count() or 1
    floor, ceiling = _limit("mem_available_floor_gb"), _limit("load_per_core_ceiling")
    info, load = meminfo(proc), load1(proc)
    why, parts = [], []
    if info is None:
        parts.append("memory unread")
    else:
        avail = gb(info["MemAvailable"])
        if floor is not None and avail < floor:
            why.append("%.1f GB available, under the %.1f GB floor" % (avail, floor))
        else:
            parts.append("%.1f GB available (floor %s)" % (avail, "%.1f" % floor if floor is not None else "unset"))
    if load is None:
        parts.append("load unread")
    else:
        per = load / cores
        if ceiling is not None and per >= ceiling:
            why.append("load %.2f per core of %d, at or over the %.2f ceiling" % (per, cores, ceiling))
        else:
            parts.append("load %.2f per core of %d (ceiling %s)" % (
                per, cores, "%.2f" % ceiling if ceiling is not None else "unset"))
    if why:
        return False, "no room: " + "; ".join(why + parts)
    return True, "room: " + ", ".join(parts)
