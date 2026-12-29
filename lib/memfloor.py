"""The machine's memory headroom, read before a session starts: available RAM
plus free swap, against the floor in config.json (memory.floor_gb). A launch
that would push the box into swap-thrash is refused with the numbers, never
queued; driver-start and worker-start ask refusal(), self-check prints row().
refusal() also asks dispatch_room() below, so the admission test binds at
every launch, not only where a runner asks; refusal(room=False) asks the
floor alone, for a start that replaces a session rather than adding one.

GB here is GiB: /proc/meminfo counts in kB of 1024 bytes. $CLAUDE_PROC names
a directory laid out like /proc (meminfo, pressure/memory, loadavg), for
tests and fixtures; a file named sysctl there, in sysctl(8)'s `name: value`
lines, makes it a Mac's. It defaults to /proc.

dispatch_room() is the other question, asked each time a batch runner is
about to start one more worker: is there room on this box now? This box
runs out of memory long before it runs out of CPU, and its load average is
mostly tasks stalled on swap, so the test is memory first, all limits in
config.json's limits.dispatch: available RAM, swap not counted
(mem_available_floor_gb), and the share of the last minute in which every
runnable task stalled on memory, /proc/pressure/memory `full avg60`
(psi_full_avg60_ceiling, percent). The 5-minute load per core
(load5_per_core_ceiling) is a backstop for CPU, set well above what swap
stalls alone push it to. A one-minute load is never read on Linux: on a
thrashing box it swings from 3 to 97 between two starts, which made admission a coin
toss. bin/dispatch-room prints refusal(), the one launch check every
launcher shares.

On a Mac, which has no /proc, the same question is asked of the kernel's own
counters (mac_counters()), against limits.dispatch.mac: available RAM is free
pages plus the file cache and purgeable pages, what Activity Monitor calls
free and Cached Files; pressure is the kernel's level, 1 normal, 2 warning, 4
critical (pressure_level_ceiling); and the load is the one-minute figure
(load1_per_core_ceiling; unset, load5_per_core_ceiling stands), since a
Mac here is short of CPU before it swaps. The RAM-plus-swap floor is not asked
there: macOS grows its swap files on demand, so free swap says nothing.
A launcher that asks with record=True (bin/dispatch-room, driver-start,
worker-start) also has this Mac's reading written down, with what the test
does not read (lib/memsample.py), so the limits can be set from it. The
default writes nothing: hooks/dispatch-room-gate.py is a gate, and a gate
reads only.

What cannot be read refuses nothing: a test whose reading fails (no
/proc/meminfo or no /proc/pressure; no load average, though
loadavg() falls back to os.getloadavg() there) or whose limit is absent from
config.json is skipped, and refusal() is None when every test is skipped or
passes; no /proc/meminfo, and row() is None. Stdlib only.
"""
import os
import re
import sys
import time

import config
import memsample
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


def check(room=True, record=False):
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
    room, line = dispatch_room(record=record)
    return (None, line) if room else (line + "; not starting",) * 2


def wait(deadline, every, record=False):
    """check()'s (why, line) once there is room, or at the last look that fits
    before the deadline (time.monotonic()), one look each `every` seconds."""
    while True:
        why, line = check(record=record)
        if not why or time.monotonic() + every > deadline:
            return why, line
        time.sleep(every)


def refusal(room=True, record=False):
    """check()'s why: the refusal, or None."""
    return check(room, record)[0]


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


MAC_PAGES = ("vm.page_free_count", "vm.page_pageable_external_count", "vm.page_purgeable_count")
MAC_PRESSURE = "kern.memorystatus_vm_pressure_level"
MAC_LEVELS = {1: "normal", 2: "warning", 4: "critical"}


def _sysctl(names):
    """{name: int} for the integer sysctls this Mac knows, read in-process: a
    forked sysctl(8) can time out on the overloaded box this is asked about."""
    import ctypes
    call = ctypes.CDLL(None).sysctlbyname
    call.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
    out = {}
    for name in names:
        v, size = ctypes.c_uint64(0), ctypes.c_size_t(8)
        if call(name.encode(), ctypes.byref(v), ctypes.byref(size), None, 0) == 0:
            out[name] = v.value
    return out


def mac_counters(proc=None):
    """A Mac's memory counters as {sysctl name: int}, those that read; None
    when this is not a Mac (or the fixture directory is not one's)."""
    root = proc or proc_dir()
    if root == "/proc":
        return _sysctl(MAC_PAGES + ("vm.pagesize", MAC_PRESSURE)) if sys.platform == "darwin" else None
    try:
        with open(os.path.join(root, "sysctl"), encoding="utf-8") as f:
            return {k: int(v) for k, v in re.findall(r"^([\w.]+): (\d+)$", f.read(), re.M)}
    except OSError:
        return None


def mac_room(counters, loads, cores):
    """dispatch_room() for a Mac, from mac_counters() and loadavg()."""
    why, parts = [], []

    def test(value, limit, under, text, over):
        """One reading into why or parts; `under` marks a floor, not a ceiling."""
        hit = limit is not None and (value < limit if under else value >= limit)
        (why if hit else parts).append(over if hit else text)

    if all(k in counters for k in MAC_PAGES + ("vm.pagesize",)):
        avail = sum(counters[k] for k in MAC_PAGES) * counters["vm.pagesize"] / 1024 ** 3
        floor = _limit("mac.mem_available_floor_gb")
        test(avail, floor, True, "%.1f GB available (floor %s)" % (avail, "unset" if floor is None else "%.1f" % floor),
             "%.1f GB available, under the %.1f GB floor" % (avail, floor or 0))
    else:
        parts.append("memory unread")
    level = counters.get(MAC_PRESSURE)
    if level:
        ceiling = _limit("mac.pressure_level_ceiling")
        name, top = MAC_LEVELS.get(level, level), "unset" if ceiling is None else MAC_LEVELS.get(ceiling, ceiling)
        test(level, ceiling, False, "memory pressure %s (ceiling %s)" % (name, top),
             "memory pressure %s, at or over the %s ceiling" % (name, top))
    else:
        parts.append("memory pressure unread")
    if loads:
        ceiling, minutes = _limit("mac.load1_per_core_ceiling"), 1
        if ceiling is None:
            ceiling, minutes = _limit("load5_per_core_ceiling"), 5
        per = loads[0 if minutes == 1 else 1] / cores
        text = "load%d %.2f per core of %d" % (minutes, per, cores)
        test(per, ceiling, False, "%s (ceiling %s)" % (text, "unset" if ceiling is None else "%.2f" % ceiling),
             "%s, at or over the %.2f ceiling" % (text, ceiling or 0))
    else:
        parts.append("load unread")
    return why, parts


def dispatch_room(proc=None, cores=None, record=False):
    """(room, line): room is False when available RAM is under its floor, the
    memory pressure is at or over its ceiling, or the 5-minute load per core
    (one-minute on a Mac) is at or over its ceiling, else True; the line gives
    the numbers. What cannot be read, or has no limit in config, refuses
    nothing and says so."""
    cores = cores or os.cpu_count() or 1
    counters = mac_counters(proc)
    if counters is not None:
        loads = loadavg(proc)
        why, parts = mac_room(counters, loads, cores)
        if record and (proc or proc_dir()) == "/proc":  # this Mac's own reading, never a fixture's
            memsample.record(counters, loads, cores, why)
        return _verdict(why, parts)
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
    return _verdict(why, parts)


def _verdict(why, parts):
    if why:
        return False, "no room: " + "; ".join(why + parts)
    return True, "room: " + ", ".join(parts)
