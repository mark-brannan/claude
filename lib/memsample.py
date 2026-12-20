"""One line per room check on a Mac, so its limits are set from readings and
a refusal can be judged afterwards. lib/memfloor.py's dispatch_room() calls
record() with what it read and what it said, when a launcher asks it to
(never the PreToolUse gate, which writes nothing); the line adds what the check
does not read: compressed memory, swap in use and the largest apps by
memory, so "who was holding it" has an answer. bin/mem-sample prints them.

The file is ~/.local/state/mem-sample/samples.jsonl ($CLAUDE_MEM_SAMPLES
names another, for tests; set empty, nothing is written). Past MAX_BYTES it
is renamed to samples.jsonl.1, one old file kept. A sample is taken when a
check is asked, never on a clock: a batch asks every 30 s, an idle box not
at all.

    {"t":"2026-12-20T10:14:02Z","room":false,"why":["memory pressure warning, at or over the warning ceiling"],
     "avail_gb":2.4,"free_gb":0.3,"cache_gb":2.0,"purgeable_gb":0.1,"pressure":2,"compressed_gb":4.1,
     "swap_used_gb":0.0,"load1":3.9,"cores":8,"top":[["Google Chrome",5.2],["Claude",3.6],["claude",2.4]]}

An app is every process under one .app bundle (Chrome and its helpers are
one), else the program's name; its memory is the kernel's footprint, which
counts compressed pages and leaves out what is shared. Everything is read
in-process: a forked ps can time out on the box this is asked about. A
reading that fails is left out of the line, and nothing here raises:
sampling never refuses or breaks a launch. Stdlib only.
"""
import os
import re
import struct
import sys
import time

import jsonl

MAX_BYTES = 5 * 1024 * 1024
GB = 1024 ** 3
TOP = 5
FOOTPRINT_AT = 72  # ri_phys_footprint in rusage_info_v0: a 16-byte uuid, then the eighth uint64


def path():
    """The samples file, or "" when sampling is switched off."""
    p = os.environ.get("CLAUDE_MEM_SAMPLES")
    return os.path.expanduser("~/.local/state/mem-sample/samples.jsonl") if p is None else p


def app_name(exe):
    """The app a program belongs to: its outermost .app bundle, else its own name."""
    m = re.search(r"/([^/]+)\.app/", exe)
    return m.group(1) if m else os.path.basename(exe)


def footprints():
    """{app: bytes} over every process this user may read; {} off a Mac."""
    if sys.platform != "darwin":
        return {}
    import ctypes
    lib = ctypes.CDLL(None)
    pids = (ctypes.c_int * (lib.proc_listallpids(None, 0) + 256))()
    n = lib.proc_listallpids(pids, ctypes.sizeof(pids))
    usage, exe, out = ctypes.create_string_buffer(1024), ctypes.create_string_buffer(4096), {}
    for pid in pids[:max(n, 0)]:
        if lib.proc_pid_rusage(pid, 0, usage) != 0 or lib.proc_pidpath(pid, exe, 4096) <= 0:
            continue
        name = app_name(exe.value.decode("utf-8", "replace"))
        out[name] = out.get(name, 0) + struct.unpack_from("Q", usage, FOOTPRINT_AT)[0]
    return out


def top_apps(n=TOP):
    """The n largest apps as [[name, GB]], largest first."""
    big = sorted(footprints().items(), key=lambda kv: -kv[1])[:n]
    return [[name, round(size / GB, 1)] for name, size in big]


def unread():
    """What the room check does not read, as {field: GB}: compressed memory
    and swap in use. {} off a Mac."""
    if sys.platform != "darwin":
        return {}
    import ctypes
    call, out = ctypes.CDLL(None).sysctlbyname, {}
    call.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
    buf, size = ctypes.create_string_buffer(32), ctypes.c_size_t(32)
    if call(b"vm.compressor_bytes_used", buf, ctypes.byref(size), None, 0) == 0:
        out["compressed_gb"] = round(struct.unpack_from("Q", buf)[0] / GB, 1)
    size = ctypes.c_size_t(32)  # struct xsw_usage: total, avail, used, then two 32-bit fields
    if call(b"vm.swapusage", buf, ctypes.byref(size), None, 0) == 0:
        out["swap_used_gb"] = round(struct.unpack_from("QQQ", buf)[2] / GB, 1)
    return out


def row(counters, loads, cores, why, now=None):
    """One sample from mac_counters(), loadavg() and mac_room()'s refusals."""
    out = {"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "room": not why, "why": list(why)}
    page = counters.get("vm.pagesize")
    parts = {"free_gb": "vm.page_free_count", "cache_gb": "vm.page_pageable_external_count",
             "purgeable_gb": "vm.page_purgeable_count"}
    if page and all(k in counters for k in parts.values()):
        out["avail_gb"] = round(sum(counters[k] for k in parts.values()) * page / GB, 1)
        out.update((field, round(counters[k] * page / GB, 1)) for field, k in parts.items())
    if counters.get("kern.memorystatus_vm_pressure_level"):
        out["pressure"] = counters["kern.memorystatus_vm_pressure_level"]
    out.update(unread())
    if loads:
        out["load1"] = round(loads[0], 2)
    out["cores"] = cores
    out["top"] = top_apps()
    return out


def record(counters, loads, cores, why):
    """Append one sample; the row, or None when off or anything fails."""
    try:
        p = path()
        if not p:
            return None
        r = row(counters, loads, cores, why)
        if os.path.exists(p) and os.path.getsize(p) > MAX_BYTES:
            os.replace(p, p + ".1")
        jsonl.append(p, r)
        return r
    except Exception:  # noqa: BLE001 a sample is never worth a refused or broken launch
        return None
