"""Where the user's time went, as spans: the local record bin/time-use-export
keeps and bin/metrics-db loads. Imported, never run directly; stdlib only.

The record holds health and whereabouts, so it lives outside every git checkout
($TIME_USE_DIR, default ~/.local/state/time-use) and is never synced. One
<source>.jsonl per source, one span per line, oldest first:
  {"start":1792521780,"end":1792525380,"label":"driving"}
phone-apps.jsonl holds quarter hours instead, minutes per app category:
  {"start":1792521900,"secs":900,"apps":{"chat":3.3,"browser":9.1}}
A time with no span is no data, never "nothing happened".
"""
import datetime
import json
import os

import atomic
import jsonl

# source (its file) -> (kind, gap in seconds over which two spans of one label are one block:
# a red light ends a drive in the record, not in the day)
SOURCES = {
    "place": ("place", 900),
    "motion": ("motion", 300),
    "screen": ("phone", 60),
    "sleep-tracker": ("sleep", 0),
    "sleep-phone": ("sleep", 0),
    "exercise": ("exercise", 0),
}
APPS = "phone-apps"


def folder():
    return os.environ.get("TIME_USE_DIR") or os.path.expanduser("~/.local/state/time-use")


def read(source, base=None):
    """The source's rows, oldest first; one without a whole start is skipped."""
    try:
        rows = [r for r in jsonl.read(os.path.join(base or folder(), source + ".jsonl"), errors="strict")
                if isinstance(r, dict) and isinstance(r.get("start"), int)]
    except (OSError, ValueError):  # unreadable or undecodable: an empty source, never a crash
        return []
    return sorted(rows, key=lambda r: r["start"])


def write(source, rows, base=None):
    """Replace the source's file; one row per start, the last given wins."""
    by_start = {r["start"]: r for r in rows}
    text = "".join(json.dumps(by_start[s], separators=(",", ":")) + "\n" for s in sorted(by_start))
    atomic.write(os.path.join(base or folder(), source + ".jsonl"), text)


def joined(spans, gap):
    """Neighbours of one label no more than gap seconds apart, as one span."""
    out = []
    for s in spans:
        if out and out[-1]["label"] == s["label"] and s["start"] - out[-1]["end"] <= gap:
            out[-1] = dict(out[-1], end=max(out[-1]["end"], s["end"]))
        else:
            out.append(s)
    return out


def overlaps(a, others):
    return any(a["start"] < b["end"] and b["start"] < a["end"] for b in others)


def by_day(start, end):
    """(local day, seconds) for each day [start, end) touches."""
    while start < end:
        day = datetime.datetime.fromtimestamp(start).date()
        midnight = datetime.datetime.combine(day + datetime.timedelta(days=1), datetime.time()).timestamp()
        edge = min(end, midnight)
        yield day.isoformat(), edge - start
        start = edge


def load(cx, base=None):
    """Fill time_use, time_use_split and phone_apps, reloaded whole. Returns
    {source: (spans, end of the last one or None)}."""
    got = {s: [r for r in read(s, base) if isinstance(r.get("end"), int) and isinstance(r.get("label"), str)]
           for s in SOURCES}
    # One night told twice counts once; the tracker measured it, the phone guessed.
    got["sleep-phone"] = [r for r in got["sleep-phone"] if not overlaps(r, got["sleep-tracker"])]
    spans, split, said = [], [], {}
    for source, (kind, gap) in SOURCES.items():
        rows = joined(got[source], gap)
        said[source] = (len(rows), max((r["end"] for r in rows), default=None))
        for r in rows:
            spans.append((kind, r["label"], r["start"], r["end"], source))
            split += [(day, kind, r["label"], secs / 60) for day, secs in by_day(r["start"], r["end"])]
    apps = [(r["start"], r.get("secs"), c, m) for r in read(APPS, base) for c, m in (r.get("apps") or {}).items()]
    said[APPS] = (len({a[0] for a in apps}), max((a[0] + (a[1] or 0) for a in apps), default=None))
    for t in ("time_use", "time_use_split", "phone_apps"):
        cx.execute(f"delete from {t}")
    cx.executemany("insert into time_use values (?,?,?,?,?)", spans)
    cx.executemany("insert into time_use_split values (?,?,?,?)", split)
    cx.executemany("insert into phone_apps values (?,?,?,?)", apps)
    return said
