"""The metrics dashboard's first page: what a day at the desk costs.
Desk: sittings from the desk radar, keys from ActivityWatch, friction from the
session logs, each day running 8am to 8am so a late night stays whole.
sittings_html draws today, the week and four weeks, each in the shape that
answers its own question; hours_html lines the days up by the clock; agents_html
and window_html are the machine's side: sessions running, dollars spent. Reads
metrics.db read-only, and presence-export's files for the live clock (radar,
sat_down); stdlib only; returns HTML fragments (inline SVG, no
scripts) coloured by the dashboard's CSS variables."""
import bisect, collections, datetime as dt, glob, html, json, math, os, sqlite3, time
try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("America/Los_Angeles")  # PST/PDT: the user's local time, whatever the host says
except Exception:
    TZ = None

BREAK = 5          # minutes: a gap over this ends a sitting
THERE = 30         # seconds: a minute counts toward a sitting when you were there this much of it
SHORT = 5          # minutes: a sitting under this counts in the hours and is not drawn
DAY_AT = 8         # the hour a day starts
COVERED = 0.8      # share of a window the radar must know before it is compared with another
UNSEEN = 3         # prompts sent with no key recorded before a sitting's keys are called incomplete
WEEK = 7 * 1440    # minutes
CAP = 2000.0       # API-priced dollars the weekly limit buys (measured with /usage, 2026-11-05)
RESET = (1, 14)    # the limit resets Tuesdays 14:00 UTC (weekday, hour)
W, L, R, T = 900, 44, 44, 10  # window_html's chart
VW = 880           # the width the other charts are drawn at

CSS = """.lanes svg.ch, .sit svg { width:100%; height:auto; display:block }
.lanes .g { stroke:var(--grid); stroke-width:1 } .lanes .g2 { stroke:var(--grid); stroke-width:1; opacity:.5 }
.lanes .t { font-size:12px; fill:var(--muted) } .lanes .ln { font-size:13px; fill:var(--ink); font-weight:600 }
.sit h2 { font-size:15px; margin:22px 0 2px } .sit .now { display:flex; flex-wrap:wrap; gap:4px 28px; align-items:baseline }
.sit .now b { font-size:32px; font-weight:600; margin-right:6px } .sit .now small { color:var(--muted) }
.sit text { font-size:13px; fill:var(--ink) } .sit text.d { font-size:12.5px; fill:var(--muted) }
.sit line { stroke:var(--grid); stroke-width:1 } .sit line.avg { stroke:var(--ink); stroke-width:1.5; stroke-dasharray:4 3 }
figure.sit svg { max-width:1000px }
.sit .hop { fill:none; stroke:var(--muted); stroke-width:.8; opacity:.55 }
.sit .down { fill:var(--ink2); opacity:.13 }
.sit .key i { display:inline-block; width:11px; height:11px; border-radius:2px; margin-right:5px; vertical-align:-1px } .sit .key span { margin-right:16px; white-space:nowrap }
""" + "".join(f".sit .{c} {{ fill:var(--{v}); stroke:none }} .sit i.{c} {{ background:var(--{v}) }} .sit path.o{c} {{ fill:none; stroke:var(--{v}); stroke-width:2; stroke-linejoin:round }}\n"
               for c, v in (("si", "s1"), ("ke", "key"), ("fr", "fr"), ("ga", "s8")))


def _local(t):
    return dt.datetime.fromtimestamp(t, TZ)


def _ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def _minutes(cx, sql):
    """The minute of every readable timestamp the query returns, sorted."""
    out = []
    for (t,) in cx.execute(sql):
        try:
            out.append(int(_ts(t) // 60))
        except (AttributeError, TypeError, ValueError):
            pass
    return sorted(out)


def runs(minutes, gap=0):
    """Join sorted minutes into [first, last] wherever at most gap empty ones lie between two of them."""
    out = []
    for m in minutes:
        if out and m - out[-1][1] - 1 <= gap: out[-1][1] = m
        else: out.append([m, m])
    return out


def stretches(at):
    """[first, last] minute of each sitting in at, {minute: seconds the radar saw you}."""
    return runs(sorted(m for m, s in at.items() if s >= THERE), BREAK)


def radar(metrics_dir, minute):
    """{minute: seconds seen at the desk} from presence-export's files for this minute's UTC day
    and the one before: the minutes Desk.at holds, without the database."""
    at = {}
    for m in (minute - 1440, minute):
        day = dt.datetime.fromtimestamp(m * 60, dt.timezone.utc).strftime("%Y-%m-%d")
        for path in glob.glob(os.path.join(glob.escape(metrics_dir), "presence", "*", day + ".jsonl")):
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    try: r = json.loads(line)
                    except ValueError: continue
                    if isinstance(r, dict) and isinstance(r.get("minute"), int) and (r.get("seen") or 0) >= THERE:
                        at[r["minute"]] = max(at.get(r["minute"], 0), r.get("present") or 0)
    return at


def sat_down(at, now):
    """When the sitting going on at now began, in unix seconds: now itself when over BREAK empty
    minutes came before it. None when the radar has been silent that long and can't say."""
    minute = int(now // 60)
    known = [m for m in at if m < minute]
    if not known or minute - max(known) - 1 > BREAK: return None
    past = stretches({m: at[m] for m in known})
    return past[-1][0] * 60 if past and minute - past[-1][1] - 1 <= BREAK else int(now)


def between(events, lo, hi):
    """The sorted events in [lo, hi)."""
    return events[bisect.bisect_left(events, lo):bisect.bisect_left(events, hi)]


Sitting = collections.namedtuple("Sitting", "a n keys friction game incomplete")  # first minute, minutes, keys by minute, friction minutes, mostly a game, keys missing


def _sent(cx):
    """[(minute, session, rebuked)] for each prompt sent, in order. A forked chat repeats its
    parent's prompts, so one time counts once. A rebuke names the transcript line it was queued
    on; the prompt is the first one sent from there."""
    if not cx.execute("select 1 from sqlite_master where name='sent_prompts'").fetchone(): return []
    rebuked = set()
    for sid, i in cx.execute("select session_id, turn_index from friction where type='rebuke' and retracted=0"):
        rebuked.add((sid, cx.execute("select min(line) from sent_prompts where session_id=? and line>=?", (sid, i)).fetchone()[0]))
    out = {}
    for sid, line, ts in cx.execute("select session_id, line, ts from sent_prompts order by ts, path"):
        try: out.setdefault(ts, (_ts(ts) / 60, sid, (sid, line) in rebuked))
        except (AttributeError, TypeError, ValueError): pass
    return sorted(out.values())


class Desk:
    """The desk by UTC minute: at {minute: seconds the radar saw you}, for minutes it knew;
    keys {minute: presses, every app and computer that exports them}; games, the minutes
    with a game in front; friction and decisions, sorted minutes."""
    def __init__(self, db_path):
        cx = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            self.at = dict(cx.execute("select minute, max(coalesce(present, 0)) from presence group by minute having max(coalesce(seen, 0)) >= ?", (THERE,)))
            self.keys = dict(cx.execute("select minute, sum(coalesce(keys, 0)) from input group by minute"))
            self.games = {m for (m,) in cx.execute("select minute from input_win where category='game' group by minute having sum(seconds) >= ?", (THERE,))}
            self.friction = _minutes(cx, "select ts from friction where retracted=0")
            self.decisions = _minutes(cx, "select ts from decisions")
            self.sent = _sent(cx)
            prompts = _minutes(cx, "select ts from typed_prompts")
        finally:
            cx.close()
        self.end = max([*self.at, *self.keys], default=None)
        self.first_key = min((m for m, k in self.keys.items() if k), default=math.inf)
        unseen = [p for p in prompts if not any(self.keys.get(p - i) for i in range(4))]  # nothing recorded the typing
        self.sittings = []
        for a, b in stretches(self.at):
            if b - a + 1 < SHORT: continue
            r = range(a, b + 1)
            self.sittings.append(Sitting(a, b - a + 1, [self.keys.get(m, 0) for m in r], between(self.friction, a, b + 1),
                                         2 * sum(m in self.games for m in r) > b - a + 1, len(between(unseen, a, b + 1)) >= UNSEEN))

    def known(self, lo, hi):
        """Share of the minutes in [lo, hi) the radar knew a state for."""
        return sum(m in self.at for m in range(lo, hi)) / max(hi - lo, 1)

    def hours(self, lo, hi, game=None):
        return sum(self.at.get(m, 0) for m in range(lo, hi) if game is None or (m in self.games) == game) / 3600

    def typed(self, lo, hi, game=None):
        return sum(self.keys.get(m, 0) for m in range(lo, hi) if game is None or (m in self.games) == game)

    def windows(self, fn, weeks=12, share=None):
        """fn(lo, hi) over the last weeks 7-day windows, oldest first. share(lo, hi) is how much of
        a window was recorded, by the radar unless given: None where nothing was, or, in an
        earlier window, too little to compare."""
        if self.end is None: return [None] * weeks
        share = share or self.known
        out = []
        for k in range(weeks - 1, -1, -1):
            hi = self.end + 1 - k * WEEK; got = share(hi - WEEK, hi)
            out.append(fn(hi - WEEK, hi) if got >= COVERED or (k == 0 and got) else None)
        return out

    def recorded(self, lo, hi):
        """Share of the minutes the radar saw you in [lo, hi) that some computer exported a row for.
        Where it saw nobody, as before there was a radar: the share of the days that hold a row,
        counted from the first key ever recorded (the rows are older than the key counter)."""
        seen = [m for m in range(lo, hi) if self.at.get(m, 0) >= THERE]
        if seen: return sum(m in self.keys for m in seen) / len(seen)
        days = [any(m in self.keys for m in range(d, min(d + 1440, hi)) if m >= self.first_key) for d in range(lo, hi, 1440)]
        return sum(days) / len(days)

    def per_hour(self, events):
        """A windows() function: events while the radar knew where you were, per hour at the desk outside games."""
        def rate(lo, hi):
            h = self.hours(lo, hi, game=False)
            return sum(m in self.at for m in between(events, lo, hi)) / h if h >= 1 else None
        return rate


def day_start(minute):
    """The minute the 8am-to-8am day holding this one began."""
    d = (_local(minute * 60).replace(tzinfo=None) - dt.timedelta(hours=DAY_AT)).date()
    return _start(d)


def _start(d):
    return int(dt.datetime(d.year, d.month, d.day, DAY_AT, tzinfo=TZ).timestamp() // 60)


def _days(end, n):
    """[(date, first minute, minute after the last)] for the n days ending with the one that holds end."""
    last = _local(day_start(end) * 60).date()
    return [(d, _start(d), _start(d + dt.timedelta(days=1))) for d in (last - dt.timedelta(days=i) for i in range(n - 1, -1, -1))]


def hm(n): return f"{n // 60}h{n % 60:02d}" if n >= 60 else f"{n}m"
def kk(n): return f"{n:.0f}" if n < 1000 else f"{n / 1000:.1f}k" if n < 10000 else f"{n / 1000:.0f}k"
def _name(d, today): return "Today" if d == today else d.strftime("%a %-d")
def _oclock(m): return _local(m * 60).strftime("%-I:%M %p").lower()

def _text(x, y, s, anchor="middle", cls=""):
    return f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}"{f' class="{cls}"' if cls else ""}>{html.escape(str(s))}</text>'

def _rect(x, y, w, h, cls, title="", extra=""):
    return f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{max(h, 0):.1f}" class="{cls}"{extra}>{f"<title>{html.escape(title)}</title>" if title else ""}</rect>'

def _line(x1, y1, x2, y2, cls=""):
    return f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}"{f' class="{cls}"' if cls else ""}/>'

def _path(points): return "M" + "L".join(f"{x:.1f},{y:.1f}" for x, y in points)
def _svg(h, label, parts): return f'<svg viewBox="0 0 {VW} {h}" role="img" aria-label="{html.escape(label)}">{"".join(parts)}</svg>'
def _key(*pairs): return "".join(f'<span><i class="{c}"></i>{n}</span>' for c, n in pairs)

def _climb(s):
    """A sitting's three lines, each climbing from zero: {class: [(minutes in, value so far)]}."""
    keys, n = [(0, 0)], 0
    for i, k in enumerate(s.keys, 1):
        n += k
        if i % 5 == 0 or i == s.n: keys.append((i, n))
    fr = [(0, 0)]
    for i, m in enumerate(s.friction): fr += [(m - s.a, i), (m - s.a, i + 1)]
    return {"si": [(0, 0), (s.n, s.n)], "ke": keys, "fr": fr + [(s.n, len(s.friction))]}

def _says(s):
    return (f"{_local(s.a * 60):%a} {_oclock(s.a)} to {_oclock(s.a + s.n)}\nsitting: {hm(s.n)}{', mostly a game' if s.game else ''}\n"
            f"keys: {kk(sum(s.keys))}{', and more on a computer that records none' if s.incomplete else ''}\nfriction: {len(s.friction)}")


def _today(desk):
    first = day_start(desk.end)
    sits = [s for s in desk.sittings if s.a + s.n > first]
    if not sits: return '<p class="note">No sitting yet today.</p>'
    lo, hi = sits[0].a // 60 * 60, -(-(desk.end + 1) // 60) * 60
    x = lambda m: 20 + (m - lo) * 840 / (hi - lo)
    base, top = 204, 140
    tops = {c: max(max(_climb(s)[c][-1][1] for s in sits), 1) for c in ("si", "ke", "fr")}
    out, step = [_line(20, base, 860, base)], max(1, math.ceil((hi - lo) / 60 / 12)) * 60
    for m in range(lo, hi + 1, step):
        out += [_line(x(m), 54, x(m), base), _text(x(m), base + 18, _local(m * 60).strftime("%-I%p").lower(), cls="d")]
    for s in sits:
        at = lambda c: [(x(s.a + m), base - v / tops[c] * top) for m, v in _climb(s)[c]]
        out.append(f'<path d="{_path(at("si"))}L{x(s.a + s.n):.1f},{base}Z" class="si" opacity=".28"><title>{html.escape(_says(s))}</title></path>')
        out += [f'<path d="{_path(at(c))}" class="o{c}"/>' for c in ("si", "ke", "fr")]
    placed = []  # labels go to the longest sittings first, and only where they fit
    for s in sorted(sits, key=lambda s: -s.n):
        e = max(x(s.a + s.n), 70)
        if s.n < 15 or any(abs(e - p) < 64 for p in placed): continue
        placed.append(e)
        for i, (c, v) in enumerate((("si", hm(s.n)), ("ke", kk(sum(s.keys)) + ("+?" if s.incomplete else "")), ("fr", len(s.friction)))):
            out += [_rect(e - 50, 8 + i * 15, 9, 9, c), _text(e - 36, 17 + i * 15, v, "start")]
    return _svg(230, "Today: time sitting, keys and friction since each time you sat down", out)


def _hops(desk):
    """Today's prompts, a row per session in the order you opened them, joined in the order you sent them."""
    sent = [p for p in desk.sent if p[0] >= day_start(desk.end)]
    if not sent: return '<p class="note">No prompts yet today.</p>'
    lo, hi = int(sent[0][0]) // 60 * 60, -(-int(max(desk.end, sent[-1][0]) + 1) // 60) * 60
    row = {s: i for i, s in enumerate(dict.fromkeys(s for _, s, _ in sent))}
    gap = min(12, 240 / len(row)); base = 14 + gap * len(row)
    x = lambda m: 20 + (m - lo) * 840 / (hi - lo)
    y = lambda s: 10 + gap * row[s]
    out, step = [], max(1, math.ceil((hi - lo) / 60 / 12)) * 60
    for m in range(lo, hi + 1, step):
        out += [_line(x(m), 4, x(m), base), _text(x(m), base + 18, _local(m * 60).strftime("%-I%p").lower(), cls="d")]
    out.append(f'<path d="{_path([(x(m), y(s)) for m, s, _ in sent])}" class="hop"/>')
    for m, s, bad in sorted(sent, key=lambda p: p[2]):  # rebukes on top
        tip = f"<title>{_oclock(m)}, session {row[s] + 1} of {len(row)}{', a rebuke' if bad else ''}</title>"
        out.append(f'<path d="M{x(m):.1f},{y(s) - 5:.1f}l5,5l-5,5l-5,-5Z" class="fr">{tip}</path>' if bad else
                   f'<circle cx="{x(m):.1f}" cy="{y(s):.1f}" r="3" class="si">{tip}</circle>')
    return _svg(round(base + 26), f"Today: {len(sent)} prompts across {len(row)} sessions", out)


def _week(desk):
    days = _days(desk.end, 7); today = days[-1][0]; lo, hi = days[0][1], days[-1][2]
    x = lambda m: 70 + (m - lo) * 800 / (hi - lo)
    sits = [s for s in desk.sittings if s.a >= lo]
    out = [_line(x(a), 14, x(a), 344) for _, a, _ in days] + [_line(870, 14, 870, 344)]
    out += [_text(x((a + b) / 2), 364, _name(d, today)) for d, a, b in days]
    down = [(a, b) for a, b in runs([m for m in range(lo, desk.end + 1) if m not in desk.at]) if b - a >= 20]
    for i, (name, c, fmt, least) in enumerate((("Sitting", "si", hm, 45), ("Keys", "ke", kk, 3000), ("Friction", "fr", str, 2))):
        base, top = 106 + i * 118, 78
        ends = [(s, _climb(s)[c]) for s in sits]
        # a game runs off the top of the keys lane rather than flatten everything typed
        full = max([p[-1][1] for s, p in ends if not (c == "ke" and s.game)], default=0) or max([p[-1][1] for _, p in ends], default=0) or 1
        out += [_text(0, base - 32, name, "start"), _line(70, base, VW, base)]
        out += [_rect(x(a), base - top, x(b + 1) - x(a), top, "down", "radar down") for a, b in down]
        for s, p in ends:
            v = p[-1][1]
            if not v: continue
            y = lambda v: base - min(v / full, 1) * top
            out.append(f'<path d="{_path([(x(s.a + m), y(n)) for m, n in p])}L{x(s.a + s.n):.1f},{base}Z" class="{"ga" if s.game and c != "fr" else c}" opacity=".85"><title>{html.escape(_says(s))}</title></path>')
            peers = [q[-1][1] for z, q in ends if day_start(z.a) == day_start(s.a)]
            if v >= least and v == max(peers):
                out.append(_text(min(x(s.a + s.n), 850), y(v) - 5, ("↑ " if v > full else "") + fmt(v) + ("+?" if c == "ke" and s.incomplete else "")))
    return _svg(372, "The last seven days: time sitting, keys and friction, one tooth per sitting", out)


def _month(desk):
    days = _days(desk.end, 28); today = days[-1][0]
    x = lambda i: 74 + i * 28.7
    out = []
    first = min(min(desk.keys, default=desk.end), min(desk.friction, default=desk.end))
    rows = (("Sitting", "si", lambda a, b, g: desk.hours(a, b, g), "{:.1f}h".format),
            ("Keys", "ke", lambda a, b, g: desk.typed(a, b, g), kk),
            ("Friction", "fr", lambda a, b, g: 0 if g else len(between(desk.friction, a, b)), "{:.0f}".format))
    for i, (name, c, fn, fmt) in enumerate(rows):
        base, top = 90 + i * 112, 70
        vals = []
        for d, a, b in days:
            b = min(b, desk.end + 1)
            ok = desk.known(a, b) >= COVERED if c == "si" else desk.recorded(a, b) >= COVERED if c == "ke" else a >= first
            vals.append((d, fn(a, b, False), fn(a, b, True), ok))
        full = max([w for _, w, _, _ in vals] + ([w + g for _, w, g, _ in vals] if c == "si" else [])) or max(w + g for _, w, g, _ in vals) or 1
        out += [_text(0, base - 30, name, "start"), _line(70, base, VW, base)]
        for j, (d, w, g, ok) in enumerate(vals):
            if not ok: out.append(_rect(x(j), base - top, 24, top, "down", f"{_name(d, today)}\n" + ("radar down for much of it" if c == "si" else "not recorded")))
            hw, hg = min(w / full, 1) * top, min((w + g) / full, 1) * top
            tip = f"{_name(d, today)}\n{name.lower()}: {fmt(w + g)}" + (f", {fmt(g)} in games" if g else "")
            out += [_rect(x(j), base - hw, 24, hw, c, tip), _rect(x(j), base - hg, 24, hg - hw, "ga", tip)]
        placed = []  # the tallest first; a neighbour's label would run into it
        for v, j in sorted(((w + g, j) for j, (_, w, g, _) in enumerate(vals) if w + g > full), reverse=True):
            if all(abs(j - k) > 2 for k in placed):
                placed.append(j); out.append(_text(x(j) + 12, base - top - 3, "↑ " + fmt(v)))
        for k in range(4):  # each block of seven: its average, over the days that were recorded
            got = [w + g for _, w, g, ok in vals[k * 7:k * 7 + 7] if ok]
            if len(got) < 4: continue
            avg = sum(got) / len(got); y = base - min(avg / full, 1) * top
            out += [_line(x(k * 7) - 1, y, x(k * 7 + 6) + 25, y, "avg"), _text(x(k * 7 + 3) + 12, base + 15, f"average {fmt(avg)}", cls="d")]
    out += [_text(x(j) + 12, 350, _name(d, today) if d == today else d.strftime("%b %-d"), cls="d") for j, (d, _, _) in enumerate(days) if (27 - j) % 7 == 0]
    return _svg(358, "The last four weeks: hours sitting, keys and friction each day", out)


def sittings_html(desk):
    """The first page's left side: this sitting, today, the week, four weeks."""
    if desk.end is None or not desk.at:
        return f'<div class="sit"><style>{CSS}</style><p class="note">No desk radar data yet.</p></div>'
    seen = max(desk.at); s = desk.sittings[-1] if desk.sittings else None
    head = f"as of {_oclock(seen)}" if time.time() / 60 - seen < 30 else f"radar silent since {_local(seen * 60):%a} {_oclock(seen)}"
    now = f"<small>{head}</small>"
    if s:
        live = seen - (s.a + s.n - 1) <= BREAK
        now = (f'<span><b>{hm(s.n)}</b>{"sitting now" if live else f"last sitting, until {_oclock(s.a + s.n)}"}</span>'
               f'<span><b>{kk(sum(s.keys))}{"+?" if s.incomplete else ""}</b>keys in it</span><span><b>{len(s.friction)}</b>friction in it</span>') + now
    return (f'<div class="sit"><style>{CSS}</style><div class="now">{now}</div>'
            f'<h2>Today: what each sitting costs</h2><p class="note key">{_key(("si", "time sitting"), ("ke", "keys"), ("fr", "friction"))}Each climbs from zero when you sit down, scaled to its own highest today.</p>{_today(desk)}'
            f'<h2>Today: every hop between sessions</h2><p class="note key"><span><i class="si" style="border-radius:50%"></i>prompt</span><span><i class="fr" style="transform:rotate(45deg) scale(.8)"></i>rebuke</span>A row per session, in the order you opened them.</p>{_hops(desk)}'
            f'<h2>This week: one tooth per sitting</h2><p class="note key">{_key(("ga", "game time"))}Each day\'s tallest is labelled. ↑ runs off the scale; grey is the radar down; +? is typing on a computer that records no keys.</p>{_week(desk)}'
            f'<h2>Four weeks: better or worse?</h2><p class="note">A bar per day, 8am to 8am. Dashed is the average of each seven days.</p>{_month(desk)}</div>')


def hours_html(desk, n=14):
    """The days lined up by the clock, so habits show: sittings, keys each half hour, friction."""
    if desk.end is None or not desk.at: return '<p class="note">No desk radar data yet.</p>'
    days = _days(desk.end, n); today = days[-1][0]; pitch, tall = 48, 30
    x = lambda m: 62 + m * 590 / 1440
    out = [_line(x(h * 60), 22, x(h * 60), 22 + n * pitch) for h in range(0, 25, 4)]
    out += [_text(x(h * 60), 14, l, cls="d") for h, l in zip(range(0, 25, 4), ("8am", "noon", "4pm", "8pm", "midnight", "4am", "8am"))]
    out += [_text(728, 14, "sitting", "end", "d"), _text(800, 14, "keys", "end", "d"), _text(876, 14, "friction", "end", "d")]
    full = max([desk.typed(m, m + 30) for _, a, b in days for m in range(a, b, 30)], default=0) or 1
    for j, (d, a, b) in enumerate(days):
        base, stop = 62 + j * pitch, min(b, desk.end + 1); wide = 590 / 1440
        out.append(_text(0, base - 10, _name(d, today), "start"))
        out += [_rect(x(p - a), base - tall, (q - p + 1) * wide, tall, "down", "radar down") for p, q in runs([m for m in range(a, stop) if m not in desk.at]) if q - p >= 20]
        for game in (False, True):
            here = [m for m in range(a, stop) if desk.at.get(m, 0) >= THERE and (m in desk.games) == game]
            out += [_rect(x(p - a), base - tall, (q - p + 1) * wide, tall, "ga" if game else "si", extra=' opacity=".4" rx="2"') for p, q in runs(here, BREAK)]
        for m in range(a, stop, 30):
            w, g = desk.typed(m, m + 30, False) / full * tall, desk.typed(m, m + 30, True) / full * tall
            tip = f"{_name(d, today)} {_oclock(m)}\n{kk(desk.typed(m, m + 30))} keys in 30 min"
            if w: out.append(_rect(x(m - a) + 1, base - w, 10.3, w, "ke", tip))
            if g: out.append(_rect(x(m - a) + 1, base - w - g, 10.3, g, "ga", tip))
        fr = between(desk.friction, a, stop)
        out += [f'<circle cx="{x(m - a):.1f}" cy="{base - tall - 5}" r="2.6" class="fr"/>' for m in fr]
        more = "+?" if any(s.incomplete for s in desk.sittings if a <= s.a < b) else ""
        out += [_text(728, base - 10, f"{desk.hours(a, stop):.1f}h", "end") if desk.known(a, stop) else _text(728, base - 10, "–", "end"),
                _text(800, base - 10, kk(desk.typed(a, stop)) + more, "end"), _text(876, base - 10, len(fr), "end")]
    return (f'<figure class="wide sit"><figcaption>When you were at the desk, Pacific time</figcaption><p class="note key">{_key(("si", "sitting"), ("ke", "keys, each half hour"), ("ga", "game time"), ("fr", "friction"))}</p>'
            + _svg(30 + n * pitch, "Each day by the clock: sittings, keys and friction", out) + "</figure>")


def agents_html(db_path, end):
    """Sessions running at once over the last seven days, the most in each hour."""
    if end is None: return ""
    days = _days(end, 7); lo, hi = days[0][1], days[-1][2]; step = [0] * (hi - lo + 1)
    cx = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = cx.execute("select coalesce(started_at, ts), ended_at from sessions").fetchall()
    finally:
        cx.close()
    for a, b in rows:
        try:
            a = int(_ts(a) // 60); b = max(int(_ts(b) // 60) if b else a, a)
        except (AttributeError, TypeError, ValueError):
            continue
        if b >= lo and a < hi: step[max(a, lo) - lo] += 1; step[min(b + 1, hi) - lo] -= 1
    on, n = [], 0
    for s in step[:-1]: n += s; on.append(n)
    most = [max(on[i:i + 60]) for i in range(0, len(on), 60)]; full = max(most) or 1
    w = 800 / len(most); out = [_line(70, 92, VW, 92), _text(62, 26, full, "end", "d"), _text(62, 96, 0, "end", "d")]
    for i, v in enumerate(most):
        t = lo + i * 60
        if v: out.append(_rect(70 + i * w, 92 - v / full * 70, max(w - .6, .5), v / full * 70, "si", f"{_local(t * 60):%a} {_oclock(t)}\n{v} running"))
    out += [_text(70 + ((a + b) / 2 - lo) * 800 / (hi - lo), 110, _name(d, days[-1][0]), cls="d") for d, a, b in days]
    return f'<figure class="wide sit"><figcaption>Agent sessions running at once, this week</figcaption>{_svg(116, "Agent sessions running at once", out)}</figure>'


def window_html(db_path, name=lambda m: m, now=None):
    """The current usage-limit window: cumulative API-priced dollars since the last reset,
    stacked by model, with a dotted projection to the reset and the cap line. Read-only.
    A session's dollars are spread evenly over its run, as in the lanes (an assumption)."""
    now = now or time.time()
    nd = dt.datetime.fromtimestamp(now, dt.timezone.utc)
    back = (nd.weekday() - RESET[0]) % 7
    r0 = nd.replace(hour=RESET[1], minute=0, second=0, microsecond=0) - dt.timedelta(days=back)
    if r0 > nd: r0 -= dt.timedelta(days=7)
    start = r0.timestamp(); end = start + 7 * 86400; nb = 7 * 24; used = min(now, end)
    cx = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = cx.execute("select s.started_at, s.ts, s.ended_at, c.model, c.cost_usd from sessions s "
                          "join session_cost c on c.session_id = s.session_id").fetchall()
    finally:
        cx.close()
    per = collections.defaultdict(lambda: [0.0] * nb)
    for sa, ts, ea, m, usd in rows:
        try:
            a = _ts(sa or ts); b = max(_ts(ea) if ea else a + 60, a + 60)
        except Exception:
            continue
        lo, hi = max(a, start), min(b, used)
        if hi <= lo or not usd: continue
        for i in range(int((lo - start) // 3600), min(nb, int((hi - start) // 3600) + 1)):
            bs = start + i * 3600; ov = min(hi, bs + 3600) - max(lo, bs)
            if ov > 0: per[name(m)][i] += usd * ov / (b - a)
    order = sorted(per, key=lambda m: -sum(per[m]))
    if len(order) > 5:
        for m in order[4:]:
            for i, v in enumerate(per[m]): per["other"][i] += v
            if m != "other": del per[m]
        order = sorted(per, key=lambda m: -sum(per[m]))
    nu = min(nb, int((used - start) // 3600) + 1)
    cum = {m: [] for m in order}; tot = []
    for m in order:
        acc = 0.0
        for i in range(nu): acc += per[m][i]; cum[m].append(acc)
    tot = [sum(cum[m][i] for m in order) for i in range(nu)]
    spent = tot[-1] if tot else 0.0
    el = max(used - start, 1); rate = spent / el  # dollars per second so far
    proj = spent + rate * (end - used)
    runout = start + CAP / rate if rate and proj > CAP else None
    ymax = max(CAP, proj, 1) * 1.08; Wd, Hd = 900, 300
    X = lambda t: L + (W - L - R) * (t - start) / (end - start)
    Y = lambda v: T + (Hd - 34 - T) * (1 - v / ymax)
    g = []
    for v in range(0, int(ymax) + 1, 500):
        g.append(f'<line x1="{L}" x2="{W-R}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" class="g"/><text x="{L-5}" y="{Y(v)+4:.1f}" class="t" text-anchor="end">${v:,}</text>')
    for k in range(8):
        t = start + k * 86400; d = _local(t)
        g.append(f'<line x1="{X(t):.1f}" x2="{X(t):.1f}" y1="{T}" y2="{Hd-34}" class="g2"/>'
                 f'<text x="{X(t)+(0 if k < 7 else -2):.1f}" y="{Hd-18}" class="t" text-anchor="{"start" if k < 7 else "end"}">{d.strftime("%a %-d")}</text>')
    base = [0.0] * nu
    for si, m in enumerate(order):
        up = [base[i] + cum[m][i] for i in range(nu)]
        if nu > 1:
            xs = [X(start + (i + 1) * 3600 if i < nu - 1 else used) for i in range(nu)]
            d = "M" + " L".join(f"{xs[i]:.1f},{Y(up[i]):.1f}" for i in range(nu)) + " L" + " L".join(f"{xs[i]:.1f},{Y(base[i]):.1f}" for i in range(nu - 1, -1, -1)) + "Z"
            g.append(f'<path class="wa{si+1}" d="{d}"/>')
        base = up
    g.append(f'<line x1="{L}" x2="{W-R}" y1="{Y(CAP):.1f}" y2="{Y(CAP):.1f}" class="cap"/><text x="{L+4}" y="{Y(CAP)-4:.1f}" class="t">cap ≈ ${CAP:,.0f}</text>')
    g.append(f'<line x1="{X(used):.1f}" y1="{Y(spent):.1f}" x2="{X(end):.1f}" y2="{Y(proj):.1f}" class="pj"/>')
    g.append(f'<text x="{W-R-4}" y="{Y(proj)-6:.1f}" class="ln" text-anchor="end">on pace for ${proj:,.0f}</text>')
    if runout and runout < end:
        g.append(f'<line x1="{X(runout):.1f}" x2="{X(runout):.1f}" y1="{T}" y2="{Hd-34}" class="ro"/>')
    leg = "".join(f'<span><i class="w{i+1}"></i>{html.escape(m)}</span>' for i, m in enumerate(order))
    when = f" At this pace the limit runs out {_local(runout).strftime('%a %-d %H:%M')} PST, {max(0, (end - runout) / 3600):.0f} hours before the reset." if runout and runout < end else ""
    note = (f"Spent ${spent:,.0f} since the reset {_local(start).strftime('%a %-d %H:%M')} PST; projected ${proj:,.0f} at the pace so far "
            f"(a straight line, measured spend over elapsed time).{when} The cap and reset day are the figures last read from /usage; API-priced, not what the plan charges.")
    return (f'<div class="lanes" style="grid-column:1/-1"><style>.lanes .cap {{ stroke:var(--bad); stroke-dasharray:6 4; stroke-width:1.2 }} '
            f'.lanes .pj {{ stroke:var(--ink2); stroke-dasharray:2 4; stroke-width:2 }} .lanes .ro {{ stroke:var(--bad); stroke-width:1; stroke-dasharray:3 3 }} '
            + "".join(f'.lanes .wa{i} {{ fill:var(--{c}); fill-opacity:.72 }} .lanes .w{i} {{ background:var(--{c}) }} ' for i, c in enumerate(["s1", "s2", "s3", "s4", "muted"], 1))
            + '.lanes .leg i { display:inline-block; width:10px; height:10px; border-radius:2px; margin-right:4px }</style>'
            f'<figure class="wide"><figcaption>API-equivalent $ in this usage-limit window, by model</figcaption>'
            f'<svg viewBox="0 0 {Wd} {Hd}" class="ch">{"".join(g)}</svg><div class="leg">{leg}</div></figure><p class="note">{html.escape(note)}</p></div>')
