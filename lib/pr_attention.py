"""Whether each pull request needed the owner: the rows, and the audit page
built from them. Imported by bin/pr-attention, which scores, and by
lib/board_page.py, which serves the page at /attention. Stdlib only.

Rows are JSON lines under <state>/metrics/pr-attention/<host>/<yyyy-mm>.jsonl.
A machine appends only to its own folder, so two machines never write one
file. Nothing is rewritten: a later row of the same kind supersedes.

  score    one head's score, by the scorer or by rule (a release, a bump)
  outcome  what became of that head: merged or closed, when, by whom
  mark     the owner's right, wrong or clear on a score

Nothing here holds or merges a PR.
"""
import base64
import collections
import hashlib
import html
import os
import re
import socket
import subprocess
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import config
import jsonl
import lock
import state
import when

KINDS = {0: "", 1: "a choice your words do not settle", 2: "changes what a rule requires",
         3: "a guard getting looser", 4: "a release"}
MARKS = ("right", "wrong", "clear")
BANDS = ((0, 49), (50, 64), (65, 79), (80, 100))
SAME_CHANGE = 0.8  # share of changed lines two repos' PRs hold in common to be one change
PICTURE_BYTES = 3_500_000
MAGIC = ((b"\x89PNG", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"))


def limits():
    return config.get("limits.pr_attention")


def store_dir():
    """PR_ATTENTION_DIR for a trial run or a test, else the state repo's folder;
    None where no state repo is checked out."""
    d = os.environ.get("PR_ATTENTION_DIR")
    root = d or state.state_dir_or_none()
    return d or (root and f"{root}/metrics/pr-attention")


# ------------------------------------------------------------------ the rows
def append(row, store=None):
    d = Path(store or store_dir()) / re.sub(r"[^\w-]", "-", socket.gethostname().split(".")[0].lower())
    d.mkdir(parents=True, exist_ok=True)
    row = {"ts": when.stamp(), **row}
    with lock.locked(d / f"{row['ts'][:7]}.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND) as fd:
        data = (jsonl.dumps(row) + "\n").encode()
        while data:
            data = data[os.write(fd, data):]
    return row


def judged(pr):
    """The head the scorer read: a score carried to a moved head keeps its marks."""
    return pr.get("judged_head") or pr["head"]


def load(store=None):
    """{ref: its newest score, with "outcome" and "mark" joined on}."""
    rows = [r for p in sorted(Path(store or store_dir()).glob("*/*.jsonl"))
            for r in jsonl.read(p) if isinstance(r, dict) and r.get("ref")]
    rows.sort(key=lambda r: r.get("ts") or "")
    prs = {}
    for r in rows:
        if r.get("kind_of_row") == "score":
            prs[r["ref"]] = {**r, "outcome": None, "mark": None}
    for r in rows:
        pr = prs.get(r["ref"])
        if pr and (r.get("kind_of_row"), r.get("head")) in (("outcome", pr["head"]), ("mark", judged(pr))):
            pr[r["kind_of_row"]] = r
    for pr in prs.values():
        if (pr["mark"] or {}).get("mark") == "clear":
            pr["mark"] = None
    return prs


def mark(ref, word, head=None, store=None):
    """Record the owner's word on a PR's current score. ValueError says why not."""
    prs = load(store)
    pr = prs.get(ref)
    if word not in MARKS:
        raise ValueError(f"{word} is not one of " + ", ".join(MARKS))
    if not pr:
        raise ValueError(f"{ref} has no score")
    if head and head != judged(pr):
        raise ValueError(f"{ref} was scored again since this page was built; reload it")
    shown = next((k for k, gs in audit(prs, limits()).items() for g in gs if pr in g), None)
    if shown == "marked":  # a changed mind keeps where the score was first judged
        shown = pr["mark"].get("shown") if pr["mark"] else None
    return append({"kind_of_row": "mark", "ref": ref, "head": judged(pr), "mark": word, "shown": shown,
                   "attention": pr["attention"], "confidence": pr["confidence"]}, store)


# ------------------------------------------------------------------ the audit
def unmet(pr):
    return [c for c in pr.get("conditions") or [] if c.get("met") != "yes"]


def same_change(a, b):
    """Two repos' PRs that make one change: most changed lines in common."""
    x, y = set(a.get("lines") or ()), set(b.get("lines") or ())
    return (a["ref"].split("#")[0] != b["ref"].split("#")[0] and bool(x and y)
            and len(x & y) / len(x | y) >= SAME_CHANGE)


def grouped(prs):
    """[[the copy that needs the owner most, the other copies...]]"""
    out = []
    for pr in sorted(prs, key=lambda p: (-bool(unmet(p)), -p["attention"], p["ref"])):
        home = next((g for g in out if any(same_change(pr, o) for o in g)), None)
        home.append(pr) if home else out.append([pr])
    return out


def state_of(pr):
    return (pr["outcome"] or {}).get("state") or "open"


def audit(prs, lim, now=None):
    """{section: [group, ...]}, each group in the first section that fits it."""
    now = now or time.time()
    fresh = [p for p in prs.values()
             if now - when.epoch((p["outcome"] or p)["ts"]) < lim["page_days"] * 86400 or state_of(p) == "open"]
    out = collections.OrderedDict((k, []) for k in ("broken", "missed", "overheld", "unsure", "waiting", "sample",
                                                   "marked", "rest"))
    calm = []
    for g in grouped(p for p in fresh if state_of(p) != "closed"):
        top = g[0]
        merged = [p for p in g if state_of(p) == "merged"]
        if any(p["mark"] for p in g):
            out["marked"].append(g)
        elif any(unmet(p) for p in merged):
            out["broken"].append(g)
        elif any(p["attention"] >= lim["high"] for p in merged):
            out["missed"].append(g)
        elif unmet(top):
            out["waiting"].append(g)
        elif not merged and top["attention"] < lim["low"]:
            out["overheld"].append(g)
        elif top["confidence"] < lim["low_confidence"] and top["attention"] >= lim["low"]:
            out["unsure"].append(g)
        elif merged and top["attention"] < lim["low"]:
            calm.append(g)
        else:
            out["rest"].append(g)
    # A fixed draw: the hash of the head picks, so a reload shows the same ones.
    calm.sort(key=lambda g: hashlib.sha256(g[0]["head"].encode()).hexdigest())
    scored = [g for g in calm if g[0].get("by") != "rule"]
    out["sample"], out["rest"] = scored[:lim["sample"]], out["rest"] + scored[lim["sample"]:] + [
        g for g in calm if g[0].get("by") == "rule"]
    # Yours on record sinks below what nobody's yes covers.
    out["missed"].sort(key=lambda g: (any((p["outcome"] or {}).get("yes") for p in g), -g[0]["attention"]))
    out["overheld"].sort(key=lambda g: g[0]["attention"])
    return out


def marked_once(prs):
    """One marked score per change; copies of one change count once."""
    return [next(p for p in g if p["mark"]) for g in grouped(prs.values()) if any(p["mark"] for p in g)]


def hit_rate(prs):
    """[(band, marked, right, mean confidence given)] over every marked score."""
    out, marked = [], marked_once(prs)
    for lo, hi in BANDS:
        rows = [p["mark"] for p in marked if lo <= p["mark"]["confidence"] <= hi]
        out.append((f"{lo}–{hi}", len(rows), sum(r["mark"] == "right" for r in rows),
                    round(sum(r["confidence"] for r in rows) / len(rows)) if rows else None))
    return out


# ------------------------------------------------------------------ pictures
def picture(src):
    """(media type, bytes) of a picture source, or None: "owner/repo:ref:path"
    through gh, or a github.com/user-attachments URL. Kept in a local cache."""
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "pr-attention"
    f = cache / hashlib.sha256(src.encode()).hexdigest()[:32]
    if f.is_file():
        data = f.read_bytes()
    else:
        try:
            if src.startswith("https://github.com/user-attachments/assets/"):
                with urllib.request.urlopen(src, timeout=15) as r:
                    data = r.read(PICTURE_BYTES + 1)
            else:
                repo, ref, path = src.split(":", 2)
                data = subprocess.run(["gh", "api", "-H", "Accept: application/vnd.github.raw", "--method", "GET",
                                       f"repos/{repo}/contents/{urllib.request.quote(path)}", "-f", f"ref={ref}"],
                                      capture_output=True, timeout=30, check=True).stdout
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
    kind = next((k for m, k in MAGIC if data.startswith(m)),
                "image/webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else None)
    if not kind or len(data) > PICTURE_BYTES:
        return None
    if not f.is_file():
        cache.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
    return kind, data


# ------------------------------------------------------------------ the page
SECTIONS = {
    "broken": ("Merged before your condition was met", "You set it in your own comment; nothing on the PR shows it done."),
    "missed": ("Merged, but scored as needing you", "Should these have come to you first?"),
    "overheld": ("Waiting, but scored as not needing you", "Could these have merged without you?"),
    "unsure": ("The scorer was not sure", "It could be argued either way, or something could not be read."),
    "waiting": ("Open, with a condition you set", "Held for a reason of yours, whatever the score."),
    "sample": ("Spot check: merged, scored low", "Drawn at random, to catch what the scorer misses quietly."),
    "marked": ("Marked", ""),
    "rest": ("Everything else", "Score and outcome agree."),
}
FOLDED = ("marked", "rest")

STYLE = """
:root{--bg:#fbfbfa;--fg:#1d1f22;--mute:#6b7078;--line:#e4e4e0;--card:#fff;--acc:#2f6fc0;--warn:#a65a00;--ok:#2f7a45;--tint:#f2f2ef}
@media (prefers-color-scheme:dark){:root{--bg:#15171a;--fg:#e2e4e8;--mute:#8b9099;--line:#2a2e34;--card:#1c1f23;--acc:#7cb7ff;--warn:#e0a050;--ok:#6cc48a;--tint:#23272c}}
*{box-sizing:border-box}body{margin:0 auto;max-width:66rem;padding:1.8rem 2rem 5rem;background:var(--bg);color:var(--fg);font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
h1{font-size:22px;margin:0}h2{font-size:17px;margin:2.4rem 0 .1rem}h2 .n,summary .n{color:var(--mute);font-weight:400}
a{color:var(--acc);text-decoration:none}.m{color:var(--mute);font-size:13.5px}.sub{margin:0 0 .9rem}
.card{display:grid;grid-template-columns:5.2rem 1fr auto;gap:0 1.2rem;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:.9rem 1.1rem;margin:0 0 .7rem}
.att{font-size:27px;font-weight:600;line-height:1.1;font-variant-numeric:tabular-nums}.att+.m{font-size:12px;line-height:1.35}
.q{font-size:16px;font-weight:600;margin:0 0 .15rem}.said{border-left:3px solid var(--ok);padding-left:.7rem;margin:.5rem 0}
.cond{border-left:3px solid var(--warn);padding-left:.7rem;margin:.5rem 0}.warn{color:var(--warn)}
img{display:block;max-width:100%;max-height:260px;border:1px solid var(--line);border-radius:6px;margin:.6rem 0 .2rem}
.btn{display:flex;flex-direction:column;gap:.4rem}button{font:inherit;font-size:13.5px;min-width:4.6rem;padding:.25rem .8rem;border:1px solid var(--line);border-radius:6px;background:var(--tint);color:var(--fg);cursor:pointer}
button:hover{border-color:var(--acc)}button.on{background:var(--acc);border-color:var(--acc);color:var(--bg)}
table{border-collapse:collapse;margin:.6rem 0}td,th{text-align:left;padding:.3rem 1.8rem .3rem 0;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums}th{font-weight:500;color:var(--mute);font-size:13px}
details{margin-top:2rem}summary{cursor:pointer;font-size:17px;font-weight:600}details .card{margin-top:.7rem}
@media (max-width:640px){body{padding:1rem}.card{grid-template-columns:4rem 1fr}.btn{grid-column:2;flex-direction:row;margin-top:.6rem}}
"""
SCRIPT = """
document.addEventListener("click",async e=>{const b=e.target.closest("button[data-w]");if(!b)return;
 const c=b.closest(".card"),w=b.classList.contains("on")?"clear":b.dataset.w;
 let r;try{r=await fetch("/attention/mark",{method:"POST",headers:{"Content-Type":"application/json"},
  body:JSON.stringify({ref:c.dataset.ref,head:c.dataset.head,mark:w})})}catch(_){}
 const note=c.querySelector(".err");
 if(!r||!r.ok){note.textContent="Not saved: "+(r?await r.text():"the board page server is not answering");return}
 note.textContent="";for(const x of c.querySelectorAll("button"))x.classList.toggle("on",x===b&&w!=="clear")});
"""
esc = html.escape


def link(ref):
    repo, n = ref.split("#")
    return f'<a href="https://github.com/{esc(repo)}/pull/{esc(n)}" target="_blank" rel="noopener">{esc(repo.split("/")[-1])}#{esc(n)}</a>'


def outcome_text(pr):
    o = pr["outcome"]
    if not o:
        return "open at the last pass"
    by, mine = o.get("by") or "?", pr["ref"].split("/")[0]
    return f"{o['state']} {(o.get('at') or '')[:10]} " + (
        "on your approval or label" if o.get("yes") else
        "from your login, by you or an agent using it" if by == mine else f"by {by}, with no yes of yours")


def card(g, pics):
    pr, rest = g[0], g[1:]
    marked = next((p["mark"]["mark"] for p in g if p["mark"]), "")
    b = [f'<p class="q">{esc(pr.get("question") or pr["title"])}</p>',
         f'<div>{link(pr["ref"])} {esc(pr["title"]) if pr.get("question") else ""}</div>']
    if rest:
        b.append(f'<div class="m">The same change in {len(rest)} more: {", ".join(link(p["ref"]) for p in rest)}</div>')
    for c in {c["quote"]: c for p in g for c in unmet(p)}.values():
        b.append(f'<div class="cond">Your condition: “{esc(c["quote"])}”<br><span class="m">'
                 f'{"Not met" if c.get("met") == "no" else "Nothing shows it met"}. {esc(c.get("evidence") or "")}</span></div>')
    if pr.get("settled") and pr["settled"] not in [c["quote"] for c in unmet(pr)]:
        b.append(f'<div class="said">“{esc(pr["settled"])}”<br><span class="m">' + (
            esc(pr["settled_in"]) if pr.get("settled_in") else
            '<span class="warn">the scorer’s quote is not in anything it was given</span>') + "</span></div>")
    if pr.get("picture") in pics:
        kind, data = pics[pr["picture"]]
        b.append(f'<img alt="Picture from the PR" src="data:{kind};base64,{base64.b64encode(data).decode()}">')
    facts = [KINDS.get(pr.get("kind")) or "", esc(pr.get("where") or ""), outcome_text(pr)]
    b.append(f'<div class="m">{" · ".join(f for f in facts if f)}</div>')
    if pr.get("why"):
        b.append(f'<div class="m">Scorer: {esc(pr["why"])}</div>')
    if pr.get("unread"):
        b.append(f'<div class="m warn">Not read: {esc("; ".join(pr["unread"]))}</div>')
    buttons = "".join(f'<button data-w="{w}" title="{t}"{" class=on" if marked == w else ""}>{w.title()}</button>'
                      for w, t in (("right", "The score is right"), ("wrong", "The score is wrong")))
    return (f'<div class="card" data-ref="{esc(pr["ref"])}" data-head="{esc(judged(pr))}">'
            f'<div><div class="att">{pr["attention"]}</div><div class="m">needs you<br>{pr["confidence"]} sure</div></div>'
            f'<div>{"".join(b)}<div class="warn err"></div></div><div class="btn">{buttons}</div></div>')


def page(store=None, lim=None, now=None):
    lim = lim or limits()
    d = store or store_dir()
    prs = load(d) if d else {}
    got = audit(prs, lim, now)
    shown = [g[0].get("picture") for k, gs in got.items() if k not in FOLDED for g in gs]
    with ThreadPoolExecutor(8) as pool:
        srcs = sorted({s for s in shown if s})
        pics = {s: p for s, p in zip(srcs, pool.map(picture, srcs)) if p}
    last = max((p["ts"] for p in prs.values()), default="")
    out = [f"<h1>Did these pull requests need you?</h1><p class=m>{len(prs)} scored"
           + (f", the last {esc(last[:16].replace('T', ' '))} UTC" if last else "; no scores yet") + ". Right or wrong is about "
           "the score. Each number runs 0 to 100. "
           + ("No cutoff is set: no score holds or merges anything." if lim["cutoff"] is None else f"Cutoff {lim['cutoff']}.")
           + "</p>"]
    for k, (title, sub) in SECTIONS.items():
        gs = got[k]
        if not gs:
            continue
        cards = "".join(card(g, pics) for g in gs)
        n = f'<span class="n">· {len(gs)}</span>'
        out.append(f"<details><summary>{title} {n}</summary>{cards}</details>" if k in FOLDED else
                   f'<h2>{title} {n}</h2><p class="m sub">{sub}</p>{cards}')
    rates = "".join(f"<tr><td>{b}</td><td>{n or '–'}</td><td>{f'{r} ({round(100 * r / n)}%)' if n else '–'}</td>"
                    f"<td>{'–' if c is None else f'{c}%'}</td></tr>" for b, n, r, c in hit_rate(prs))
    spot = [p["mark"]["mark"] == "right" for p in marked_once(prs) if p["mark"].get("shown") == "sample"]
    out.append("<h2>Is its confidence worth anything?</h2><p class='m sub'>If it is, the two right-hand columns agree. "
               "Your marks lean to the mismatches above; the spot check is the fair sample: "
               + (f"{sum(spot)} of {len(spot)} right" if spot else "none marked yet") + ".</p>"
               f"<table><tr><th>Confidence</th><th>You marked</th><th>Right</th><th>It claimed</th></tr>{rates}</table>")
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,'
            f'initial-scale=1"><title>PR attention</title><style>{STYLE}</style></head><body>{"".join(out)}'
            f"<script>{SCRIPT}</script></body></html>")
