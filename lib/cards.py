"""The board's cards as HTML, read from the board through work-item list each
time; nothing is stored. One renderer for every page that shows them:
metrics-dashboard's tab, bin/cards-page, and any local server that shells out
to it.

The page answers three questions, in this order: what is waiting on a
decision, what is waiting on a pair of hands, and what the agent has queued.
A card shows what its brief says, not only its title: the question, what
happens if nobody answers, by when, how long it takes. A link is never the
title: each one is listed under its card with what it points at (a pull
request, an issue, a named document, a session checkpoint), in the words the
card's writer gave it."""
import datetime as dt
import html
import re

# (owner, label). The label shows the owner as it is written in code beside it.
SECTIONS = (("human-ruling", "Agora queue"), ("human-click", "Click work"), ("agent", "Agent's work"))
OWNERS = {o for o, _ in SECTIONS}
ASK_CAP = 260      # characters of a card's question shown
OPEN_ROWS = 12     # cards a band shows before the rest fold under "N more"

# Labels a brief's writer puts before a field (skills/card-write). Matched at
# a word start; a field runs to the next label.
_FIELDS = ("default", "undo", "until", "risk", "judgment", "why you", "why this", "est", "id", "repo",
           "model", "effort", "kind", "read_at", "settle", "decide", "recommend", "gates", "checkpoint",
           "link", "shared brief", "read")
_LABEL = re.compile(r"(?:(?<=\s)|^)\*{0,2}(" + "|".join(_FIELDS) + r")\*{0,2}:\*{0,2}(?=\s|$)", re.I)
_MD = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+)\)")
_URL = re.compile(r"https?://[^\s)>\]]+")
_GH = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+)/(issues|pull)/(\d+)")
_BLOB = re.compile(r"https://github\.com/[\w.-]+/([\w.-]+)/(?:blob|tree)/[^/]+/([^#?]+)")
_EST = re.compile(r"~?\s*([0-9]+(?:\.[0-9]+)?)\s*(min|h|hr|hours?)\b")
_USD = re.compile(r"\bEstimate \$([0-9]+(?:\.[0-9]+)?)|\ballocation=\$?([0-9]+(?:\.[0-9]+)?)")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_PICKUP = re.compile(r"\bsession [0-9a-f]{8}\b")

# Colours fall back to a dark page when the host page sets no variables.
CSS = (".cards{max-width:68rem;font-size:14px;line-height:1.5}"
       ".cards h2{font-size:17px;font-weight:600;color:var(--ink,#e8e8e8);margin:1.8rem 0 .1rem}"
       ".cards h2 code,.cards .n{font-size:12px;font-weight:normal;color:var(--muted,#888)}"
       ".cards h3{font-size:12px;font-weight:600;text-transform:uppercase;letter-spacing:.05em;"
       "color:var(--ink2,#aaa);margin:1rem 0 .1rem}"
       ".cards .why{color:var(--muted,#888);font-size:12px;margin:0 0 .5rem}"
       ".cards .sum{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px;margin:.6rem 0}"
       ".cards .sum div{background:var(--surface,#1c1e23);border:1px solid var(--grid,#2c2f36);border-radius:6px;padding:8px 12px}"
       ".cards .sum b{display:block;font-size:22px;color:var(--ink,#fff)}.cards .sum span{font-size:12px;color:var(--ink2,#aaa)}"
       ".cards .c{background:var(--surface,#1c1e23);border:1px solid var(--grid,#2c2f36);border-left:3px solid var(--s1,#3987e5);"
       "border-radius:6px;padding:8px 12px;margin:0 0 8px}"
       ".cards .c.late{border-left-color:var(--s2,#d95926)}.cards .c.park{border-left-color:var(--base,#444)}"
       ".cards .t{font-weight:600;color:var(--ink,#f0f0f0)}"
       ".cards .chips{float:right;margin-left:.8rem;white-space:nowrap;font-size:12px;color:var(--muted,#888)}"
       ".cards .chip{border:1px solid var(--grid,#3a3d45);border-radius:10px;padding:0 .45rem;margin-left:.25rem}"
       ".cards .chip.est{border-color:var(--s3,#199e70);color:var(--s3,#3fbf8f)}"
       ".cards .chip.due{border-color:var(--s2,#d95926);color:var(--s2,#e9804f)}"
       ".cards .ask{margin:.15rem 0;color:var(--ink,#ddd)}"
       ".cards dl{margin:.2rem 0 0;display:grid;grid-template-columns:max-content 1fr;gap:.1rem .7rem;font-size:13px}"
       ".cards dt{color:var(--muted,#888)}.cards dd{margin:0;color:var(--ink2,#bbb)}"
       ".cards .links{margin:.35rem 0 0;padding:0;list-style:none;font-size:13px;display:flex;flex-wrap:wrap;gap:.1rem 1.1rem}"
       ".cards .links i{font-style:normal;color:var(--muted,#888);margin-right:.3rem}"
       ".cards a{color:var(--s1,#7cb7ff);text-decoration:none}.cards a:hover{text-decoration:underline}"
       ".cards details{margin:.2rem 0}.cards summary{cursor:pointer;color:var(--ink2,#aaa);font-size:13px}"
       ".cards .c details summary{font-size:12px;color:var(--muted,#888)}"
       ".cards table{border-collapse:collapse;font-size:13px;margin:.3rem 0 .8rem}"
       ".cards th{font-weight:normal;color:var(--muted,#888);text-align:right;padding:2px 10px;border-bottom:1px solid var(--grid,#2c2f36)}"
       ".cards td{padding:2px 10px;text-align:right;color:var(--ink2,#bbb)}.cards th:first-child,.cards td:first-child{text-align:left;color:var(--ink,#ddd)}"
       ".cards ul.q{margin:.2rem 0 .7rem;padding-left:1.2rem}.cards ul.q li{margin:.15rem 0}"
       ".cards .dim{color:var(--muted,#777);font-size:12px}.cards code{font-size:12px}")


def _plain(s, cap=None):
    """Brief text without its markdown: link text for a link, no bold, no
    heading marks, table rows dropped; cut at a sentence end near cap."""
    s = re.sub(r"\(\s*\[[^\]]*\]\([^)]*\)\s*\)", "", s)  # "(…[evidence](url))": the link is listed below
    s = _MD.sub(lambda m: m.group(1), s)
    s = _URL.sub(lambda m: re.sub(r"^https?://(www\.)?", "", m.group(0)).split("/", 1)[0], s)  # the host stands in the sentence
    s = re.sub(r"^\s*needs-a-hand:\w+:\s*", "", s)
    s = re.split(r"\s\|\s", s, maxsplit=1)[0]
    s = re.sub(r"\*\*|(?:^|\s)#+\s", " ", s)
    s = re.sub(r"\(\s*\)", "", s)
    s = re.sub(r"\s+", " ", s).strip(" \t—–-:;,(")
    if cap and len(s) > cap:
        cut = max(s.rfind(". ", 0, cap), s.rfind("? ", 0, cap))
        s = s[:cut + 1] if cut > cap // 2 else s[:cap].rsplit(" ", 1)[0] + "…"
    return s


def _link(url, text="", label=""):
    """(kind, name, url): what the link points at, named by the writer's own
    words where they gave some. kind says why a reader would follow it."""
    url = url.rstrip(".,;:")
    text = re.sub(r"\s+", " ", text).strip()
    m = _GH.match(url)
    if m:
        ref = f"{m.group(2)}#{m.group(4)}"
        kind = "pull request" if m.group(3) == "pull" else "issue"
        bare = not text or text.endswith("#" + m.group(4)) or text.lower() in ("pr", "issue", "link", "thread")
        return kind, ref if bare else f"{ref}: {text}", url
    if label.lower() == "checkpoint" or "/log/" in url:
        return "where the session left off", text or "checkpoint", url
    m = _BLOB.match(url)
    if m:
        name = m.group(2).rstrip("/").rsplit("/", 1)[-1]
        kind = {"shared brief": "brief", "read": "read first"}.get(label.lower(), "document")
        return kind, f"{text} ({name})" if text and text != name else name, url
    host = re.sub(r"^https?://(www\.)?", "", url).split("/", 1)[0]
    if host == "github.com":
        tail = "/".join(url.split("#")[0].split("?")[0].rstrip("/").split("/")[4:]) or url.rsplit("/", 1)[-1]
        return "on GitHub", f"{text} ({tail})" if text else tail, url
    where = re.sub(r"^https?://(www\.)?", "", url).split("?")[0].rstrip("/")
    where = where if len(where) <= 48 else where[:47] + "…"
    return "web", f"{text} ({host})" if text and host not in text else where, url


def _links(brief):
    """Every link in the brief, once each, in the order written."""
    marks = [(m.start(), m.group(1)) for m in _LABEL.finditer(brief)]
    spans = [(m.start(), m.end()) for m in _MD.finditer(brief)]
    found = [(m.start(), m.group(2), m.group(1)) for m in _MD.finditer(brief)]
    found += [(m.start(), m.group(0), "") for m in _URL.finditer(brief)
              if not any(a <= m.start() < b for a, b in spans)]
    out, seen = [], set()
    for pos, url, text in sorted(found):
        label = next((lb for p, lb in reversed(marks) if p < pos and pos - p < 40), "")
        kind, name, url = _link(url, text, label)
        if url not in seen:
            seen.add(url)
            out.append({"kind": kind, "name": name, "url": url})
    return out


def _waiting(brief):
    """True when the card's `until:` has not come: lib/state.py's
    ruling_readiness, the rule worklist counts by, from its cache alone so a
    page render never calls GitHub."""
    import os
    try:
        import state
    except ImportError:
        return False
    old = os.environ.get("RULING_REF_CACHE_ONLY")
    os.environ["RULING_REF_CACHE_ONLY"] = "1"
    try:
        return state.ruling_readiness(brief) == "waiting"
    finally:
        if old is None:
            del os.environ["RULING_REF_CACHE_ONLY"]
        else:
            os.environ["RULING_REF_CACHE_ONLY"] = old


def _minutes(est):
    m = _EST.search(est or "")
    return float(m.group(1)) * (1 if m.group(2) == "min" else 60) if m else None


def _span(mins):
    return f"{mins:.0f} min" if mins < 90 else f"{mins / 60:.1f} h"


def parse(rows):
    """work-item list rows (split on tabs) -> cards as dicts. `title` and the
    fields a brief labels; `ask` is the question or the action, `links` every
    link with what it points at, `link` the first of them."""
    out = []
    for f in rows:
        if len(f) < 7 or f[1] not in OWNERS:
            continue
        brief = f[6]
        t = re.search(r"\*\*(.+?)\*\*", brief)
        title = (t.group(1) if t else brief[:100]).rstrip(":")
        body = brief[t.end():] if t else ""
        marks = list(_LABEL.finditer(body))
        fields = {}
        for i, m in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
            fields.setdefault(m.group(1).lower(), body[m.end():end])
        lead = _plain(body[:marks[0].start()] if marks else body)
        if lead.lower().startswith(title.lower()):  # a brief that opens by repeating its title
            lead = lead[len(title):].strip(" :—-")
        links = _links(brief)
        est = _EST.search(fields.get("est", ""))
        usd = _USD.search(brief)
        until = _plain(fields.get("until", ""), 80)
        due = _DATE.search(until)
        try:
            made = dt.datetime.fromtimestamp(int(f[0][:10]), dt.timezone.utc).isoformat()
        except (ValueError, OverflowError, OSError):
            made = ""
        if not "2020" < made[:4] < "2100":  # an id that is not a timestamp
            made = f[4]
        out.append({
            "id": f[0], "owner": f[1], "status": f[2], "updated": f[4], "made": made,
            "repo": f[5] if f[5] not in ("", "-") else "",
            "title": title, "ask": _plain(fields.get("decide", ""), ASK_CAP) or _plain(lead, ASK_CAP),
            "links": links, "link": links[0]["url"] if links else "",
            "est": f"{est.group(1)} {est.group(2)}" if est else "",
            "usd": float(usd.group(1) or usd.group(2)) if usd else None,
            "until": until, "due": due.group(0) if due else "", "waiting": f[1] != "agent" and _waiting(brief),
            "recommend": _plain(fields.get("recommend", ""), 300), "default": _plain(fields.get("default", ""), 300),
            "undo": _plain(fields.get("undo", ""), 200), "risk": _plain(fields.get("risk", ""), 200),
            "judgment": _plain(fields.get("judgment", ""), 80), "gates": _plain(fields.get("gates", ""), 200),
            "why_you": _plain(fields.get("why you", ""), 240), "why_this": _plain(fields.get("why this", ""), 240),
            "model": _plain(fields.get("model", "")).split(" ")[0].strip(".,").lower(),
            "effort": _plain(fields.get("effort", "")).split(" ")[0].strip(".,").lower(),
            "pickup": f[1] == "agent" and bool(_PICKUP.search(title)),
        })
    return out


def load(repo=None):
    """(cards, err) from the live board; repo keeps only cards homed there."""
    import state
    rows, err = state.item_rows()
    cards = parse(rows)
    if repo:
        want = repo.rsplit("/", 1)[-1].lower()
        cards = [c for c in cards if _group(c).lower() == want]
    return cards, err


def _group(c):
    # Last segment, so "symphony" and "mark-brannan/symphony" are one group.
    return c["repo"].rsplit("/", 1)[-1] or "global"


def _days(ts, now):
    try:
        return (now - dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))).days
    except ValueError:
        return None


def _age(ts, now):
    d = _days(ts, now)
    return "" if d is None else "today" if d < 1 else f"{d} d" if d < 14 else f"{d // 7} w"


def _card(c, now, today, rows):
    """One card as a block: title, chips, the ask, the labelled rows, its links."""
    e = html.escape
    late = bool(c["due"]) and c["due"] <= today and c["status"] != "blocked" and not c["waiting"]
    cls = "c park" if c["status"] == "blocked" else "c late" if late else "c"
    chips = [f'<span class=chip>{e(_group(c))}</span>']
    if c["est"]:
        chips.append(f'<span class="chip est" title="the writer\'s estimate of your time">{e(c["est"])}</span>')
    if c["due"]:
        chips.append(f'<span class="chip{" due" if late else ""}" title="until: {e(c["until"])}">'
                     f'{"was due" if late else "due"} {e(c["due"])}</span>')
    chips.append(f'<span title="written {e(c["made"][:10])}"> {_age(c["made"], now)} old</span>')
    def dl(pairs):
        return "".join(f"<dt>{e(k)}</dt><dd>{e(c[f])}</dd>" for k, f in pairs if c[f])
    top = dl(rows)
    more = dl((("Undo", "undo"), ("Risk", "risk"), ("Gates", "gates"), ("Kind of call", "judgment")))
    links = "".join(f'<li><i>{e(k["kind"])}</i><a href="{e(k["url"])}">{e(k["name"])}</a></li>' for k in c["links"])
    return (f'<div class="{cls}"><span class=chips>{"".join(chips)}</span><span class=t>{e(c["title"])}</span>'
            + (f'<p class=ask>{e(c["ask"])}</p>' if c["ask"] else "")
            + (f"<dl>{top}</dl>" if top else "")
            + (f'<details><summary>undo, risk and the rest</summary><dl>{more}</dl></details>' if more else "")
            + (f"<ul class=links>{links}</ul>" if links else "")
            + f'<div class=dim><code>worklist card {e(c["id"])}</code></div></div>')


def _band(title, why, cs, now, today, rows, open_rows=OPEN_ROWS):
    if not cs:
        return ""
    blocks = [_card(c, now, today, rows) for c in cs]
    head, tail = blocks[:open_rows], blocks[open_rows:]
    mins = [m for m in (_minutes(c["est"]) for c in cs) if m is not None]
    total = f" · {_span(sum(mins))} estimated over {len(mins)} of them" if mins else ""
    return (f'<h3>{html.escape(title)} <span class=n>{len(cs)}{total}</span></h3><p class=why>{html.escape(why)}</p>'
            + "".join(head)
            + (f'<details><summary>{len(tail)} more</summary>{"".join(tail)}</details>' if tail else ""))


def _quick_first(c):
    m = _minutes(c["est"])
    return (m is None, m or 0, c["made"])


def _agent(cs, now, open_groups):
    """The agent's lane: a table of what is queued where, then each repo's
    cards one line apiece, folded; session pickups are counted apart."""
    e = html.escape
    if not cs:
        return "<p class=dim>None.</p>"
    groups = {}
    for c in cs:
        groups.setdefault(_group(c), []).append(c)
    ranked = sorted(groups.items(), key=lambda kv: (-sum(not c["pickup"] for c in kv[1]), kv[0]))
    trs = []
    for g, gs in ranked:
        work = [c for c in gs if not c["pickup"]]
        usd = sum(c["usd"] or 0 for c in work)
        oldest = max((_days(c["made"], now) or 0 for c in gs), default=0)
        trs.append(f"<tr><td>{e(g)}</td><td>{len(work)}</td><td>{len(gs) - len(work) or ''}</td>"
                   f"<td>{sum(c['status'] == 'blocked' for c in gs) or ''}</td>"
                   f"<td>{f'${usd:,.0f}' if usd else ''}</td><td>{oldest} d</td></tr>")
    parts = ["<table><tr><th>repo</th><th>work cards</th><th>session pickups</th><th>blocked</th>"
             f"<th>estimated</th><th>oldest</th></tr>{''.join(trs)}</table>"]
    for i, (g, gs) in enumerate(ranked):
        gs.sort(key=lambda c: c["made"], reverse=True)
        gs.sort(key=lambda c: (c["pickup"], c["status"] == "blocked"))
        li = []
        for c in gs:
            bits = [b for b in (" ".join(x for x in (c["model"], c["effort"]) if x),
                                f'${c["usd"]:,.2f}' if c["usd"] else "", _age(c["made"], now),
                                "blocked" if c["status"] == "blocked" else "",
                                "session pickup" if c["pickup"] else "") if b]
            links = " · ".join(f'<a href="{e(k["url"])}" title="{e(k["kind"])}">{e(k["name"])}</a>' for k in c["links"][:3])
            li.append(f'<li title="{e(c["id"])}">{e(c["title"])} <span class=dim>{e(" · ".join(bits))}</span> {links}</li>')
        n_work = sum(not c["pickup"] for c in gs)
        parts.append(f'<details{" open" if i < open_groups else ""}><summary>{e(g)} <span class=n>{n_work} work'
                     f'{f", {len(gs) - n_work} pickups" if len(gs) > n_work else ""}</span></summary>'
                     f'<ul class=q>{"".join(li)}</ul></details>')
    return "".join(parts)


def fragment(cards, open_groups=None, now=None):
    """The cards as one <div class=cards>: a count strip, then a section per
    owner. The user's two sections are bands by what can be done now, each
    card a block that carries its question; the agent's is a table and one
    line per card. open_groups: how many of the agent's repos start unfolded
    (default none)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.strftime("%Y-%m-%d")
    e = html.escape
    by = {o: [c for c in cards if c["owner"] == o] for o in OWNERS}

    def bands(cs):
        live = [c for c in cs if c["status"] != "blocked"]
        return ([c for c in live if not c["waiting"]],
                sorted((c for c in live if c["waiting"]), key=lambda c: (not c["due"], c["due"], c["made"])),
                [c for c in cs if c["status"] == "blocked"])
    r_now, r_later, r_park = bands(by["human-ruling"])
    k_now, k_later, k_park = bands(by["human-click"])
    both = r_now + k_now
    tiles = ((len(r_now), "decisions you can make now"), (len(k_now), "jobs for your hands now"),
             (sum(c["due"] != "" and c["due"] <= today for c in both), "past the date they name"),
             (sum((_minutes(c["est"]) or 99) <= 5 for c in both), "estimated at 5 min or less"),
             (f'{max((_days(c["made"], now) or 0 for c in r_now), default=0)} d', "oldest open decision"),
             (sum(not c["pickup"] for c in by["agent"]), "cards queued for the agent"))
    parts = [f"<style>{CSS}</style><div class=cards><div class=sum>"
             + "".join(f"<div><b>{v}</b><span>{e(k)}</span></div>" for v, k in tiles) + "</div>"]
    later, park = "Each waits on the date or the issue its `until` names.", "Blocked or deferred; nothing to do until that lifts."
    for owner, label in SECTIONS:
        parts.append(f'<h2>{e(label)} (<code>{owner}</code>) <span class=n>{len(by[owner])}</span></h2>')
        if owner == "human-ruling":
            rows = (("Recommended", "recommend"), ("If unanswered", "default"))
            wait = (("Waits until", "until"),) + rows
            body = (_band("Decide now", "Past the date they name first, then quickest by the writer's estimate, then oldest.",
                          sorted(r_now, key=lambda c: (not c["due"], c["due"], _quick_first(c))), now, today, rows)
                    + _band("Waiting", later, r_later, now, today, wait, 0)
                    + _band("Parked", park, r_park, now, today, rows, 0))
        elif owner == "human-click":
            rows = (("Why you", "why_you"), ("Why this", "why_this"), ("If unanswered", "default"))
            wait = (("Waits until", "until"),) + rows
            body = (_band("Do now", "Quickest first by the writer's estimate; unestimated last.",
                          sorted(k_now, key=_quick_first), now, today, rows)
                    + _band("Waiting", later, k_later, now, today, wait, 0)
                    + _band("Parked", park, k_park, now, today, rows, 0))
        else:
            body = _agent(by["agent"], now, open_groups or 0)
        parts.append(body or "<p class=dim>None.</p>")
    parts.append("</div>")
    return "".join(parts)


def page(cards, title="Cards", err=None, refresh=None):
    """A whole dark page around fragment(); refresh in seconds adds a reload."""
    stamp = dt.datetime.now().strftime("%H:%M")
    meta = f'<meta http-equiv="refresh" content="{int(refresh)}">' if refresh else ""
    note = f'<p style="color:#e0a050">Board not read: {html.escape(err)}</p>' if err else ""
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">{meta}'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>'
            '<style>body{background:#14161a;color:#ddd;font:15px/1.6 system-ui;margin:1.5rem}'
            'h1{font-weight:500;font-size:20px;margin:0}.top{color:#888;font-size:13px}</style></head><body>'
            f'<h1>{html.escape(title)}</h1><div class=top>the board as of {stamp}</div>{note}{fragment(cards)}</body></html>')
