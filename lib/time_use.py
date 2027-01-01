"""Where the user's time went, as spans: the local record bin/time-use-export
keeps and bin/metrics-db loads. Imported, never run directly; stdlib only.

The record holds health and whereabouts, so it lives outside every git checkout
($TIME_USE_DIR, default ~/.local/state/time-use) and is never synced. One
<source>.jsonl per source, one span per line, oldest first:
  {"start":1792521780,"end":1792525380,"label":"driving"}
phone-apps.jsonl holds quarter hours instead, minutes per app category:
  {"start":1792521900,"secs":900,"apps":{"chat":3.3,"browser":9.1}}
A time with no span is no data, never "nothing happened". The axes, labels and
columns the loader sorts these into are defined in docs/time-use-spec.md.
"""
import datetime
import json
import os

import atomic
import jsonl

# docs/time-use-spec.md defines these; lib/time_use.test.py holds the two together.
LABELS = {
    "place": ("home", "away", "unknown"),  # and any zone's name
    "body": ("asleep", "lying", "sitting", "standing", "walking", "running", "cycling", "in a vehicle", "unknown"),
    "screen": ("phone", "tablet", "television", "console", "computer"),
    "activity": ("work", "claude", "eating", "cooking", "cleaning", "laundry", "organizing", "errands", "personal care",
                 "caring for others", "socializing", "reading", "listening", "watching", "gaming", "learning", "making",
                 "sailing", "exercise", "rest", "travel"),
    "company": ("alone", "with others"),
}
DETAILS = {
    "place": ("bed", "couch", "desk", "kitchen"),
    "screen": ("claude", "github", "browser", "chat", "email", "social", "video", "audio", "audiobook", "reading",
               "games", "news", "shopping", "maps", "notes", "health", "system", "other"),
}
CLASSES = ("home", "work", "social", "errand", "outdoors", "unknown")
WHOLE = ("place", "body")  # one answer at every moment: a gap is an 'unknown' span


class Source:
    """One file of the record and where its spans go. label: the axis label when
    the record's own is the detail instead. gap: seconds over which two spans of
    one label are one block (a red light ends a drive in the record, not in the day)."""

    def __init__(self, axis, gap, known="measured", label=None, as_detail=False, rank=None):
        self.axis, self.gap, self.known, self.label, self.as_detail, self.rank = axis, gap, known, label, as_detail, rank

    def row(self, r, name):
        return (self.axis, self.label or r["label"], r["label"] if self.as_detail else None, self.rank, self.known,
                r["start"], r["end"], name)


SOURCES = {
    "place": Source("place", 900),
    "motion": Source("body", 300),
    "screen": Source("screen", 60, label="phone"),
    "sleep-tracker": Source("body", 0),
    "sleep-phone": Source("body", 0, known="inferred"),
    "exercise": Source("activity", 0, label="exercise", as_detail=True, rank="primary"),
}
APPS = "phone-apps"


def places_file():
    return os.environ.get("TIME_USE_PLACES") or os.path.expanduser("~/.config/time-use-places")


def folder():
    return os.environ.get("TIME_USE_DIR") or os.path.expanduser("~/.local/state/time-use")


def read(source, base=None):
    """The source's rows, oldest first; a damaged line is skipped. Only a missing
    file is an empty source: the exporter writes back what it read."""
    try:
        rows = [r for r in jsonl.read(os.path.join(base or folder(), source + ".jsonl"))
                if isinstance(r, dict) and isinstance(r.get("start"), int)]
    except FileNotFoundError:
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


def unknown(rows):
    """An 'unknown' row for each gap between the rows of one axis, oldest first."""
    out, upto = [], None
    for r in sorted(rows, key=lambda r: r[5]):
        if upto is not None and r[5] > upto:
            out.append((r[0], "unknown", None, None, None, upto, r[5], None))
        upto = r[6] if upto is None else max(upto, r[6])
    return out


def place_classes(path=None):
    """{place: class} from the user's 'place = class' lines; home is home."""
    out = {"home": "home"}
    try:
        with open(path or places_file(), encoding="utf-8", errors="replace") as f:
            for line in f:
                name, _, cls = line.partition("=")
                if cls.strip().lower() in CLASSES and name.strip():
                    out[name.strip().lower()] = cls.strip().lower()
    except OSError:
        pass
    return out


def load(cx, base=None):
    """Fill time_use, time_use_split, phone_apps and place_class, reloaded whole.
    Returns {source: (spans, end of the last one or None)}."""
    got = {s: [r for r in read(s, base) if isinstance(r.get("end"), int) and isinstance(r.get("label"), str)]
           for s in SOURCES}
    # One night told twice counts once; the tracker measured it, the phone guessed.
    got["sleep-phone"] = [r for r in got["sleep-phone"] if not overlaps(r, got["sleep-tracker"])]
    spans, said = [], {}
    for name, source in SOURCES.items():
        rows = joined(got[name], source.gap)
        said[name] = (len(rows), max((r["end"] for r in rows), default=None))
        spans += [source.row(r, name) for r in rows]
    for axis in WHOLE:
        spans += unknown([s for s in spans if s[0] == axis])
    split = [(day, s[0], s[1], s[2], secs / 60) for s in spans for day, secs in by_day(s[5], s[6])]
    apps = [(r["start"], r.get("secs"), c, m) for r in read(APPS, base) for c, m in (r.get("apps") or {}).items()]
    said[APPS] = (len({a[0] for a in apps}), max((a[0] + (a[1] or 0) for a in apps), default=None))
    for t in ("time_use", "time_use_split", "phone_apps", "place_class"):
        cx.execute(f"delete from {t}")
    cx.executemany("insert into time_use values (?,?,?,?,?,?,?,?)", spans)
    cx.executemany("insert into time_use_split values (?,?,?,?,?)", split)
    cx.executemany("insert into phone_apps values (?,?,?,?)", apps)
    cx.executemany("insert into place_class values (?,?)", place_classes().items())
    return said
