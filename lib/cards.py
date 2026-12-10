"""The board's cards, one section per owner, as HTML, read from the board
through work-item list each time; nothing is stored. One renderer for every
page that shows them: metrics-dashboard's tab, bin/cards-page, and any local
server that shells out to it."""
import datetime as dt
import html
import re

# (owner, label, groups open by default). The label shows the owner as it is
# written in code beside its name; the agent's lane is long, so it starts folded.
SECTIONS = (("human-ruling", "Agora queue", 3), ("human-click", "Click work", 3),
            ("agent", "Agent's work", 0))
OWNERS = {o for o, _, _ in SECTIONS}

# Colours fall back to a dark page when the host page sets no variables.
CSS = (".cards{max-width:60rem;font-size:15px;line-height:1.6}"
       ".cards h2{font-weight:500;color:var(--ink2,#aaa);margin:1.4rem 0 .3rem}"
       ".cards h2 code{font-size:13px;color:var(--muted,#888)}"
       ".cards .n{color:var(--muted,#888);font-size:13px;font-weight:normal}"
       ".cards summary{cursor:pointer;color:var(--ink,#cfd8e3);padding:.1rem 0}"
       ".cards ul{margin:.2rem 0 .6rem;padding-left:1.4rem}.cards li{margin:.1rem 0}"
       ".cards a{color:var(--s1,#7cb7ff);text-decoration:none}.cards a:hover{text-decoration:underline}"
       ".cards .est{background:#24382a;color:#8fd19e;border-radius:4px;padding:0 .35rem;font-size:13px;white-space:nowrap}"
       ".cards .dim{color:var(--muted,#777);font-size:13px}.cards .blk,.cards .blk a{color:var(--muted,#777)}")


def parse(rows):
    """work-item list rows (split on tabs) -> cards as dicts."""
    out = []
    for f in rows:
        if len(f) < 7 or f[1] not in OWNERS:
            continue
        brief = f[6]
        title = re.search(r"\*\*(.+?)\*\*", brief)
        link = re.search(r"\]\((https?://[^)\s]+)\)", brief)
        est = re.search(r"\best:\s*(~?[0-9.]+\s*(?:min|h|hr|hours?)\b)", brief)
        repo = f[5] if f[5] not in ("", "-") else ""
        out.append({"id": f[0], "owner": f[1], "status": f[2], "updated": f[4], "repo": repo,
                    "title": (title.group(1) if title else brief[:100]).rstrip(":"),
                    "link": link.group(1) if link else "", "est": est.group(1) if est else ""})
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


def _age(ts, now):
    try:
        d = (now - dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))).days
    except ValueError:
        return ""
    return "today" if d < 1 else f"{d} d" if d < 14 else f"{d // 7} w"


def fragment(cards, open_groups=None, now=None):
    """The cards as one <div class=cards>: a section per owner, a folding
    group per repo, biggest first; blocked cards last and greyed.
    open_groups overrides every section's count of groups open."""
    now = now or dt.datetime.now(dt.timezone.utc)
    e = html.escape
    parts = [f"<style>{CSS}</style><div class=cards>"]
    for owner, label, n_open in SECTIONS:
        n_open = n_open if open_groups is None else open_groups
        mine = [c for c in cards if c["owner"] == owner]
        parts.append(f'<h2>{e(label)} (<code>{owner}</code>) <span class=n>{len(mine)}</span></h2>')
        if not mine:
            parts.append('<p class=dim>None.</p>')
        groups = {}
        for c in mine:
            groups.setdefault(_group(c), []).append(c)
        ranked = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        for i, (g, cs) in enumerate(ranked):
            cs.sort(key=lambda c: c["updated"], reverse=True)
            cs.sort(key=lambda c: c["status"] == "blocked")
            li = []
            for c in cs:
                blk = c["status"] == "blocked"
                t = f'<a href="{e(c["link"])}">{e(c["title"])}</a>' if c["link"] else e(c["title"])
                est = f' <span class=est>{e(c["est"])}</span>' if c["est"] else ""
                li.append(f'<li{" class=blk" if blk else ""} title="{e(c["id"])}">{t}{est} '
                          f'<span class=dim>{_age(c["updated"], now)}{" · blocked" if blk else ""}</span></li>')
            parts.append(f'<details{" open" if i < n_open else ""}><summary>{e(g)} '
                         f'<span class=n>{len(cs)}</span></summary><ul>{"".join(li)}</ul></details>')
    parts.append("</div>")
    return "".join(parts)


def page(cards, title="Cards", err=None, refresh=None):
    """A whole dark page around fragment(); refresh in seconds adds a reload."""
    stamp = dt.datetime.now().strftime("%H:%M")
    meta = f'<meta http-equiv="refresh" content="{int(refresh)}">' if refresh else ""
    note = f'<p style="color:#e0a050">Board not read: {html.escape(err)}</p>' if err else ""
    counts = " · ".join(f'{sum(c["owner"] == o for c in cards)} {html.escape(lb)}' for o, lb, _ in SECTIONS)
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">{meta}'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>'
            '<style>body{background:#14161a;color:#ddd;font:15px/1.6 system-ui;margin:1.5rem}'
            'h1{font-weight:500;font-size:20px;margin:0}.top{color:#888;font-size:13px}</style></head><body>'
            f'<h1>{html.escape(title)}</h1><div class=top>as of {stamp} · {counts}</div>{note}{fragment(cards)}</body></html>')
